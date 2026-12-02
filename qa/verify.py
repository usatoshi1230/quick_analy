"""所見の照合（仕様書 4.2）。

所見の文と出典の URL だけを、調べた担当とは別の担当（サブエージェント）に渡し、出典の本文と 1 件ずつ照合させる。
このモジュールは、その前後の機械的な部分を受け持つ。

- plan()：出典を担当（V1、V2、…）に割り振り、担当ごとの割当ファイルを書く。
- apply()：担当が書いた結果を読み、所見ごとに判定を記録する。
- fix()／drop()：一部ずれ・不支持の所見を、直すか、落とす。

判定は supported（本文にある）／partly（一部だけ）／unsupported（無い、または食い違う）／unreadable（開けなかった）。
"""

from __future__ import annotations

import hashlib
import math
import unicodedata
from datetime import date

from .common import SCHEMA_VERSION, QaError, Run, read_json, write_json

VERDICTS = {"supported": 0, "unreadable": 1, "partly": 2, "unsupported": 3}     # 数が大きいほど重い
JA = {"supported": "支持", "partly": "一部ずれ", "unsupported": "不支持", "unreadable": "開けず"}
PAIRS_PER_GROUP = 25        # 1 担当が照合する（所見、出典）の組の目安
MAX_GROUPS = 6


def fingerprint(statement: str) -> str:
    """文の指紋。照合のあとに文が変わったかどうかを見分けるのに使う。"""
    text = unicodedata.normalize("NFKC", str(statement)).strip()
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]      # noqa: S324  改ざん対策ではなく変更の検出


def status_of(finding: dict) -> str:
    """所見の照合の状態：none（未照合）／ok／fixed（直した）／open（ずれが残る）／unreadable／changed（照合後に文が変わった）。"""
    v = finding.get("verify")
    if not v:
        return "ok" if finding.get("verified") is True else "none"       # verified は、仕組みを入れる前の試行の記録
    if v.get("hash") and v["hash"] != fingerprint(finding.get("statement", "")):
        return "changed"
    if v.get("fixed"):
        return "fixed"
    verdict = v.get("verdict")
    if verdict in ("partly", "unsupported"):
        return "open"
    return "unreadable" if verdict == "unreadable" else "ok"


def summarize(findings: list[dict]) -> dict:
    cited = [f for f in findings if f.get("sources")]
    counts = {k: 0 for k in ("none", "ok", "fixed", "open", "unreadable", "changed")}
    for f in cited:
        counts[status_of(f)] += 1
    return {"findings": len(cited), **counts}


def _load(run: Run) -> tuple[dict, dict[str, dict]]:
    fj = read_json(run.nonpatent / "findings.json")
    src = read_json(run.nonpatent / "sources.json")
    if fj is None or src is None:
        raise QaError("findings.json と sources.json が要る")
    return fj, {s["id"]: s for s in src.get("sources", [])}


def plan(run: Run, groups: int | None = None, redo_all: bool = False) -> dict:
    """照合する所見を選び、出典を担当に割り振って、割当ファイル（verify/assign_V*.json）を書く。"""
    fj, sources = _load(run)
    targets = [f for f in fj.get("findings", []) if [s for s in f.get("sources", []) if s in sources]
               and (redo_all or status_of(f) in ("none", "changed"))]
    vdir = run.nonpatent / "verify"
    run.archive([vdir])
    vdir.mkdir(parents=True, exist_ok=True)
    for old in list(vdir.glob("assign_*.json")) + list(vdir.glob("result_*.json")):
        old.unlink()                                     # 前回の割当と結果が混ざらないようにする
    if not targets:
        write_json(vdir / "plan.json", {"schema_version": SCHEMA_VERSION, "created": date.today().isoformat(),
                                        "groups": [], "targets": {}})
        return {"targets": 0, "groups": []}

    cites: dict[str, list[str]] = {}
    for f in targets:
        for s in f["sources"]:
            if s in sources:
                cites.setdefault(s, []).append(f["id"])
    pairs = sum(len(v) for v in cites.values())
    n = groups or min(MAX_GROUPS, max(1, math.ceil(pairs / PAIRS_PER_GROUP)))
    n = max(1, min(n, len(cites)))
    bins: list[dict] = [{"name": f"V{i + 1}", "sources": [], "load": 0} for i in range(n)]
    for sid in sorted(cites, key=lambda s: (-len(cites[s]), s)):       # 引用の多い出典から、軽い担当に入れる
        b = min(bins, key=lambda x: (x["load"], x["name"]))
        b["sources"].append(sid)
        b["load"] += len(cites[sid])

    by_id = {f["id"]: f for f in targets}
    target_groups: dict[str, list[str]] = {fid: [] for fid in by_id}
    out_groups = []
    for b in bins:
        mine = set(b["sources"])
        items = []
        for fid in sorted({fid for s in b["sources"] for fid in cites[s]}):
            f = by_id[fid]
            items.append({"id": fid, "statement": f["statement"],
                          "check_sources": [{"id": s, "url": sources[s]["url"]} for s in f["sources"] if s in mine],
                          "other_cited": [s for s in f["sources"] if s not in mine]})
            target_groups[fid].append(b["name"])
        assign, result = f"assign_{b['name']}.json", f"result_{b['name']}.json"
        write_json(vdir / assign, {"group": b["name"], "result_path": str(vdir / result),
                                   "sources": {s: {"url": sources[s]["url"], "title": sources[s].get("title", "")}
                                               for s in sorted(mine)}, "items": items})
        out_groups.append({"name": b["name"], "assign": str(vdir / assign), "result": str(vdir / result),
                           "sources": sorted(mine), "items": len(items), "pairs": b["load"]})
    write_json(vdir / "plan.json", {
        "schema_version": SCHEMA_VERSION, "created": date.today().isoformat(), "groups": out_groups,
        "targets": {fid: {"hash": fingerprint(by_id[fid]["statement"]), "groups": gs} for fid, gs in target_groups.items()}})
    run.log("verify_plan", targets=len(targets), groups=len(out_groups), pairs=pairs)
    return {"targets": len(targets), "pairs": pairs, "groups": out_groups}


def apply(run: Run) -> dict:
    """担当が書いた結果（verify/result_V*.json）を読み、所見ごとの判定を findings.json に記録する。"""
    fj, sources = _load(run)
    vdir = run.nonpatent / "verify"
    plan_ = read_json(vdir / "plan.json")
    if plan_ is None:
        raise QaError("照合の割当が無い。先に qa verify plan を実行する")
    results: dict[str, dict[str, dict]] = {}
    fetch: dict[str, dict] = {}
    problems, waiting = [], []
    for g in plan_.get("groups", []):
        raw = read_json(vdir / f"result_{g['name']}.json")
        if raw is None:
            waiting.append(g["name"])
            continue
        rows = raw.get("results") if isinstance(raw, dict) else None
        if not isinstance(rows, list):
            problems.append(f"{g['name']}：results が無い")
            continue
        results[g["name"]] = {}
        for r in rows:
            if not isinstance(r, dict) or r.get("verdict") not in VERDICTS or not r.get("id"):
                problems.append(f"{g['name']}：判定の形が正しくない（{str(r)[:60]}）")
                continue
            results[g["name"]][r["id"]] = r
        for sid, info in (raw.get("fetch") or {}).items():
            if isinstance(info, dict):
                fetch[sid] = info

    by_id = {f["id"]: f for f in fj.get("findings", [])}
    applied, pending, changed = [], [], []
    for fid, t in plan_.get("targets", {}).items():
        f = by_id.get(fid)
        if f is None:
            continue
        if fingerprint(f["statement"]) != t["hash"]:
            changed.append(fid)                          # 割当のあとに文が変わった。もう一度割り当てる
            continue
        got = [(g, results[g][fid]) for g in t["groups"] if fid in results.get(g, {})]
        if len(got) < len(t["groups"]):
            pending.append(fid)
            continue
        verdict = max((r["verdict"] for _, r in got), key=VERDICTS.get)
        notes = [f"{g}：{r['note']}" for g, r in got if str(r.get("note") or "").strip()]
        f["verify"] = {"verdict": verdict, "note": "；".join(notes), "checked": [s for s in f["sources"] if s in sources],
                       "hash": t["hash"], "date": date.today().isoformat(), "fixed": False}
        f.pop("verified", None)
        applied.append(fid)

    counts = summarize(fj.get("findings", []))
    fj["verification"] = {**(fj.get("verification") or {}), "date": date.today().isoformat(), "counts": counts,
                          "how": "所見の文と出典の URL だけを別の担当に渡し、出典の本文と 1 件ずつ照合した"}
    run.archive([run.nonpatent / "findings.json"])
    write_json(run.nonpatent / "findings.json", fj)
    listing = {k: [{"id": fid, "note": by_id[fid]["verify"]["note"], "statement": by_id[fid]["statement"]}
                   for fid in applied if by_id[fid]["verify"]["verdict"] == k] for k in ("unsupported", "partly", "unreadable")}
    dates = [{"id": sid, "page_date": info.get("page_date")} for sid, info in sorted(fetch.items())
             if info.get("page_date") and sources.get(sid, {}).get("undated")]
    unopened = sorted(sid for sid, info in fetch.items() if info.get("ok") is False)
    run.log("verify_apply", applied=len(applied), pending=len(pending), **{k: len(v) for k, v in listing.items()})
    return {"applied": len(applied), "supported": sum(1 for fid in applied if by_id[fid]["verify"]["verdict"] == "supported"),
            "pending": pending, "waiting_groups": waiting, "changed": changed, "problems": problems, "counts": counts,
            "page_dates": dates, "unopened_sources": unopened, **listing}


def _find(fj: dict, fid: str) -> dict:
    f = next((x for x in fj.get("findings", []) if x.get("id") == fid), None)
    if f is None:
        raise QaError(f"所見 {fid} が無い")
    return f


def fix(run: Run, fid: str, statement: str, note: str = "") -> dict:
    """照合でずれが見つかった所見の文を、出典の範囲に直す。"""
    fj, _ = _load(run)
    f = _find(fj, fid)
    if not f.get("verify"):
        raise QaError(f"{fid} には照合の結果が無い。照合の前の修正は、findings.json を直接直す")
    statement = statement.strip()
    if not statement:
        raise QaError("直した文が空")
    f["verify"] = {**f["verify"], "fixed": True, "fix_note": note, "previous": f["statement"], "hash": fingerprint(statement)}
    f["statement"] = statement
    fj["verification"] = {**(fj.get("verification") or {}), "counts": summarize(fj["findings"])}
    write_json(run.nonpatent / "findings.json", fj)
    run.log("verify_fix", id=fid)
    return {"id": fid, "counts": fj["verification"]["counts"]}


def drop(run: Run, fid: str, reason: str) -> dict:
    """出典が支えていない所見を落とし、dropped_findings.json に残す。"""
    fj, _ = _load(run)
    f = _find(fj, fid)
    fj["findings"] = [x for x in fj["findings"] if x.get("id") != fid]
    path = run.nonpatent / "dropped_findings.json"
    old = read_json(path, {}) or {}
    dropped = old if isinstance(old, list) else old.get("dropped", [])
    dropped.append({"id": fid, "item": f.get("item"), "statement": f.get("statement"), "sources": f.get("sources", []),
                    "reason": reason or "照合で、出典が支えていないと分かった", "verify": f.get("verify")})
    write_json(path, {"schema_version": SCHEMA_VERSION, "dropped": dropped})
    fj["verification"] = {**(fj.get("verification") or {}), "counts": summarize(fj["findings"])}
    write_json(run.nonpatent / "findings.json", fj)
    run.log("verify_drop", id=fid)
    return {"id": fid, "counts": fj["verification"]["counts"]}
