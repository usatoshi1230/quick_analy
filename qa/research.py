"""非特許調査の統合と、掲載日不明のページの最古の保存日の取得（仕様書 4.2）。

- merge()：並行で調べた担当（サブエージェント）の出力 10_nonpatent/_work/*.json を 1 つにまとめる。
  出典の候補 → 等級付け → 所見・エンティティの順に作る。出典の台帳に残らなかった出典しか持たない所見は落とす。
- wayback()：掲載日不明の当事者のページについて、Wayback Machine の最も古い保存日を取り、控えておく。

統合のあとに手で直した所見を、やり直しで上書きしないよう、統合の結果の指紋を控えておく。
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path
from typing import Callable

from .common import N_ITEMS, SCHEMA_VERSION, QaError, Run, read_json, write_json
from .sources import classify, grade_candidates, load_policy

STATE = ".merge_state.json"
PARTIAL_NOTE = "一部のみ未取得（所見はある）"
_FILL_KEYS = ("published", "excerpt", "origin_url", "first_archived", "llm_grade", "llm_reason", "publisher", "title",
              "accessed")


def norm_url(url: str) -> str:
    """同じページを指す URL をそろえる（http→https、末尾の / と # 以降を落とす）。"""
    u = str(url).strip().split("#")[0]
    u = re.sub(r"^http://", "https://", u)
    return u.rstrip("/")


def _sha(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


def _load_work(run: Run) -> dict[str, dict]:
    work = run.nonpatent / "_work"
    files = sorted(p for p in work.glob("*.json") if not p.name.startswith(".")) if work.exists() else []
    if not files:
        raise QaError(f"{work} に調査の出力（<担当名>.json）が無い")
    data: dict[str, dict] = {}
    for f in files:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            raise QaError(f"{f.name} が JSON として読めない：{e}") from e
        if not isinstance(d, dict) or not isinstance(d.get("candidates"), list) or not isinstance(d.get("findings"), list):
            raise QaError(f"{f.name} の形が正しくない（candidates と findings が要る）")
        data[f.stem] = d
    return data


def merge(run: Run, force: bool = False) -> dict:
    data = _load_work(run)
    np_dir = run.nonpatent
    targets = [np_dir / n for n in ("source_candidates.json", "findings.json", "entities.json", "dropped_findings.json")]

    # 統合のあとに手で直されていたら、上書きしない
    state = read_json(np_dir / "_work" / STATE, {}) or {}
    edited = [p.name for p in targets[:3] if p.exists() and state.get(p.name) != _sha(p)]
    if edited and not force:
        raise QaError("統合のあとに直されたファイルがある：" + "、".join(edited)
                      + "。やり直すと上書きされる。上書きしてよければ --force を付ける（直前の版は _history/ に退避する）")
    run.archive(targets)

    # --- 1. 出典の候補：URL で重複を除き、欠けている項目は他の担当の記録で補う
    cands: dict[str, dict] = {}
    for d in data.values():
        for c in d["candidates"]:
            if not isinstance(c, dict) or not c.get("url"):
                continue
            k = norm_url(c["url"])
            c = {**c, "url": k}
            if c.get("origin_url"):
                c["origin_url"] = norm_url(c["origin_url"])
            if k not in cands:
                cands[k] = c
                continue
            for key in _FILL_KEYS:
                if not cands[k].get(key) and c.get(key):
                    cands[k][key] = c[key]
    write_json(targets[0], {"candidates": list(cands.values())})

    # --- 2. 等級付け。候補に直す点があれば、所見の統合に進まない
    graded = grade_candidates(run)
    out: dict = {"groups": {g: {"candidates": len(d["candidates"]), "findings": len(d["findings"])} for g, d in data.items()},
                 "candidates": len(cands), "sources": graded, "problems": list(graded["problems"]), "stopped": False}
    bad_items = sorted({f"{g}：{f.get('item')}" for g, d in data.items() for f in d["findings"]
                        if not isinstance(f, dict) or f.get("item") not in N_ITEMS or not str(f.get("statement", "")).strip()})
    if bad_items:
        out["problems"].append("所見の項目の番号か文が正しくない：" + "、".join(bad_items[:8]))
    if out["problems"]:
        out["stopped"] = True
        return out

    # --- 3. 所見：出典を URL から ID に直す。台帳に無い出典しか持たない所見は落とす
    by_url = {norm_url(s["url"]): s for s in (read_json(np_dir / "sources.json") or {}).get("sources", [])}
    findings, dropped, claims, lossy = [], [], [], []
    counter: dict[str, int] = {}
    for g, d in data.items():
        for f in d["findings"]:
            urls = [norm_url(u) for u in f.get("sources") or []]
            mapped = [by_url[u] for u in urls if u in by_url]
            ids = list(dict.fromkeys(s["id"] for s in mapped))
            if not ids:
                dropped.append({"group": g, "item": f["item"], "statement": f["statement"], "sources": urls,
                                "reason": "出典が台帳に無い（手がかり、対象外、または候補に記録が無い）"})
                continue
            n = counter[f["item"]] = counter.get(f["item"], 0) + 1
            rec = {"id": f"{f['item']}-{n:02d}", "item": f["item"], "statement": f["statement"],
                   "layer": f.get("layer") or "fact", "kind": f.get("kind") or "other", "sources": ids,
                   "confidence": f.get("confidence") or "medium", "as_of": str(f.get("as_of") or ""),
                   "attributed": bool(f.get("attributed", False)), "group": g}
            if f.get("basis"):
                rec["basis"] = f["basis"]
            if len(urls) > len(mapped):
                rec["dropped_sources"] = len(urls) - len(mapped)     # 落ちた出典の記述が文に残っていないか、照合で確かめる
                lossy.append(rec["id"])
            if any(s.get("undated") for s in mapped):                # 掲載日不明の出典は、当事者の主張としてだけ使える
                rec["kind"], rec["attributed"] = "claim", True
                claims.append(rec["id"])
            findings.append(rec)

    searched: dict[str, list[str]] = {}
    for d in data.values():
        for n in d.get("not_obtained") or []:
            if isinstance(n, dict) and n.get("item") in N_ITEMS and str(n.get("searched", "")).strip():
                searched.setdefault(n["item"], []).append(str(n["searched"]).strip())
    nots = [{"item": item, "searched": "；".join(dict.fromkeys(texts)), "note": PARTIAL_NOTE if item in counter else ""}
            for item, texts in sorted(searched.items())]
    write_json(targets[1], {"schema_version": SCHEMA_VERSION, "findings": findings, "not_obtained": nots})
    write_json(targets[3], {"schema_version": SCHEMA_VERSION, "dropped": dropped})

    # --- 4. エンティティ：名前でまとめ、別名を合わせる
    players: dict[str, dict] = {}
    terms: dict[str, dict] = {}
    lists: dict[str, list] = {k: [] for k in ("applications", "problems", "solutions", "competition_axes")}
    for d in data.values():
        e = d.get("entities") or {}
        for p in e.get("players") or []:
            if not isinstance(p, dict) or not p.get("name"):
                continue
            cur = players.setdefault(re.sub(r"\s+", "", p["name"]).lower(),
                                     {"name": p["name"], "aliases": [], "layer": p.get("layer", ""), "region": p.get("region", "")})
            cur["aliases"] = list(dict.fromkeys(cur["aliases"] + [a for a in p.get("aliases") or [] if a]))
            for key in ("layer", "region"):
                if not cur[key] and p.get(key):
                    cur[key] = p[key]
        for t in e.get("terms") or []:
            if not isinstance(t, dict) or not t.get("term"):
                continue
            cur = terms.setdefault(t["term"].strip().lower(), {"term": t["term"], "synonyms": []})
            cur["synonyms"] = list(dict.fromkeys(cur["synonyms"] + [s for s in t.get("synonyms") or [] if s]))
        for k in lists:
            for v in e.get(k) or []:
                v = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
                if v not in lists[k]:
                    lists[k].append(v)
    write_json(targets[2], {"schema_version": SCHEMA_VERSION, "players": list(players.values()),
                            "terms": list(terms.values()), **lists})

    write_json(np_dir / "_work" / STATE, {p.name: _sha(p) for p in targets[:3]})
    out.update(findings=len(findings), dropped=dropped, claims=claims, lossy=lossy, not_obtained=len(nots),
               partial=sum(1 for n in nots if n["note"]), players=len(players), terms=len(terms),
               notes={g: str(d.get("notes") or "") for g, d in data.items() if d.get("notes")})
    run.log("merge", groups=list(data), findings=len(findings), dropped=len(dropped))
    return out


# --------------------------------------------------------------------------- 最古の保存日
def fetch_first_archived(url: str, timeout: float = 20.0) -> str | None:
    """Wayback Machine に、その URL の最も古い保存日を聞く（YYYY-MM-DD。保存が無ければ None）。"""
    api = "https://archive.org/wayback/available?" + urllib.parse.urlencode({"url": url, "timestamp": "19960101"})
    req = urllib.request.Request(api, headers={"User-Agent": "quick-analy/0.1"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:      # noqa: S310  固定の https の宛先だけに送る
        data = json.loads(resp.read().decode("utf-8"))
    ts = str(((data.get("archived_snapshots") or {}).get("closest") or {}).get("timestamp") or "")
    return f"{ts[:4]}-{ts[4:6]}-{ts[6:8]}" if re.fullmatch(r"\d{8,14}", ts) else None


def wayback(run: Run, fetch: Callable[[str], str | None] = fetch_first_archived, refresh: bool = False,
            pause: float = 0.6) -> dict:
    """掲載日不明の当事者の候補について最古の保存日を取り、wayback.json に控えて、等級付けをやり直す。"""
    raw = read_json(run.nonpatent / "source_candidates.json")
    if raw is None:
        raise QaError("source_candidates.json が無い")
    items = raw.get("candidates", raw) if isinstance(raw, dict) else raw
    policy = load_policy()
    cache_path = run.nonpatent / "wayback.json"
    cache: dict[str, dict] = read_json(cache_path, {}) or {}
    targets = [c["url"] for c in items if isinstance(c, dict) and c.get("url") and not c.get("published")
               and not c.get("first_archived") and c.get("publisher_type") in policy.undated_types
               and classify(c["url"], policy)[0] not in ("blocked", "leads")]
    done, failed = [], []
    for url in targets:
        hit = cache.get(url)
        if hit and not refresh and not hit.get("error"):      # 聞いた結果がある（保存なしも含む）ものは聞き直さない
            continue
        try:
            value = fetch(url)
            if value is None:                                   # 一時的に空が返ることがあるので、1 回だけ聞き直す
                time.sleep(pause)
                value = fetch(url)
            cache[url] = {"first_archived": value, "checked": date.today().isoformat()}
            done.append(url)
        except Exception as e:  # noqa: BLE001  通信の失敗は記録して次へ進む（次の実行で聞き直す）
            cache[url] = {"first_archived": None, "checked": date.today().isoformat(), "error": str(e)[:200]}
            failed.append(url)
        time.sleep(pause)
    write_json(cache_path, cache)
    graded = grade_candidates(run)
    found = sum(1 for u in targets if (cache.get(u) or {}).get("first_archived"))
    run.log("wayback", targets=len(targets), asked=len(done), failed=len(failed), found=found)
    return {"targets": len(targets), "asked": len(done), "found": found,
            "none": [u for u in targets if u in cache and not cache[u].get("first_archived") and not cache[u].get("error")],
            "failed": failed, "sources": graded}
