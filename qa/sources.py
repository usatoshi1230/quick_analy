"""情報源の基準（仕様書 2.8、8.2）。

- classify()：URL のドメインを config/source_policy.yaml の一覧に当てる。
- grade_candidates()：エージェントが記録した出典の候補を、出典（A・B）／手がかり（C）／除外に振り分ける。
- hook()：Claude Code のフックとして、対象外のサイトの取得と、除外指定の無い Web 検索を拒否する。
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

from .common import CONFIG, SCHEMA_VERSION, QaError, Run, read_json, read_yaml, write_json
from .models import A_TYPES, B_TYPES, PUBLISHER_TYPES, SourceCandidate, validate


@dataclass
class Policy:
    version: int = 1
    blocked: list[str] = field(default_factory=list)
    leads: list[str] = field(default_factory=list)
    preprint: list[str] = field(default_factory=list)
    grade_a: list[str] = field(default_factory=list)
    grade_b: list[str] = field(default_factory=list)
    release_wires: list[str] = field(default_factory=list)
    enforce_fetch: bool = True
    enforce_search: bool = True
    undated_types: list[str] = field(default_factory=list)


def load_policy(path: Path | None = None) -> Policy:
    raw = read_yaml(path or CONFIG / "source_policy.yaml")
    if not raw:
        raise QaError("config/source_policy.yaml が読めない")
    hook = raw.get("hook") or {}

    def lst(key: str) -> list[str]:
        return [str(d).lower().strip() for d in (raw.get(key) or [])]

    return Policy(
        version=int(raw.get("version", 1)),
        blocked=lst("blocked"), leads=lst("leads"), preprint=lst("preprint"),
        grade_a=lst("grade_a"), grade_b=lst("grade_b"), release_wires=lst("release_wires"),
        enforce_fetch=bool(hook.get("enforce_fetch", True)),
        enforce_search=bool(hook.get("enforce_search", True)),
        undated_types=[str(t) for t in ((raw.get("undated_claim") or {}).get("publisher_types") or [])],
    )


def host_of(url: str) -> str:
    """URL からホスト名を取り出す（小文字、先頭の www. を除く）。"""
    u = url.strip()
    if "://" not in u:
        u = "https://" + u
    host = (urlparse(u).hostname or "").lower().rstrip(".")
    return host[4:] if host.startswith("www.") else host


def _match(host: str, domains: list[str]) -> str | None:
    """後方一致で最も長く一致したドメインを返す。"""
    best = None
    for d in domains:
        if host == d or host.endswith("." + d):
            if best is None or len(d) > len(best):
                best = d
    return best


def classify(url: str, policy: Policy, preprint_as_source: bool = False) -> tuple[str, str]:
    """（区分、当たった規則）を返す。区分は blocked / leads / A / B / wire / unknown。"""
    host = host_of(url)
    if not host:
        return "blocked", "URL からサイトを判別できない"
    hits: list[tuple[int, str, str]] = []
    for cat, domains in (("blocked", policy.blocked), ("leads", policy.leads), ("A", policy.grade_a),
                         ("B", policy.grade_b), ("wire", policy.release_wires)):
        m = _match(host, domains)
        if m:
            hits.append((len(m), cat, m))
    if not hits:
        return "unknown", host
    # 対象外は長さにかかわらず最優先。それ以外は最も長く一致したもの
    for _, cat, m in hits:
        if cat == "blocked":
            return "blocked", m
    _, cat, m = max(hits)
    if cat == "leads" and preprint_as_source and _match(host, policy.preprint):
        return "B", f"{m}（査読前論文を出典にできる依頼）"
    return cat, m


def grade_candidates(run: Run, policy: Policy | None = None) -> dict:
    """10_nonpatent/source_candidates.json を読み、sources.json・leads.json・excluded.json に振り分ける。"""
    policy = policy or load_policy()
    cand_path = run.nonpatent / "source_candidates.json"
    raw = read_json(cand_path)
    if raw is None:
        raise QaError(f"{cand_path} が無い。読んだページを出典の候補として記録してから実行する")
    items = raw.get("candidates", raw) if isinstance(raw, dict) else raw
    brief = read_json(run.request / "brief.json", {}) or {}
    preprint_ok = bool((brief.get("source_options") or {}).get("preprint_as_source", False))

    # ID は URL ごとに固定する（やり直しても変わらない）
    old_s = {s["url"]: s["id"] for s in (read_json(run.nonpatent / "sources.json", {}) or {}).get("sources", [])}
    old_l = {s["url"]: s["id"] for s in (read_json(run.nonpatent / "leads.json", {}) or {}).get("leads", [])}

    def next_id(prefix: str, used: dict[str, str]) -> str:
        n = max([int(v.split("-")[1]) for v in used.values()] or [0]) + 1
        return f"{prefix}-{n:03d}"

    sources, leads, excluded, problems = [], [], [], []
    seen: set[str] = set()
    today = date.today().isoformat()
    archived = read_json(run.nonpatent / "wayback.json", {}) or {}      # qa wayback が控えた最古の保存日
    for i, item in enumerate(items):
        cand, errs = validate(SourceCandidate, item)
        if errs:
            problems.append(f"候補 {i + 1}（{item.get('url', '?')}）：" + "；".join(errs))
            continue
        if cand.url in seen:
            continue
        seen.add(cand.url)
        rec = cand.model_dump()
        rec["first_archived"] = cand.first_archived or (archived.get(cand.url) or {}).get("first_archived")
        rec["domain"] = host_of(cand.url)
        rec["accessed"] = cand.accessed or today
        cat, rule = classify(cand.url, policy, preprint_ok)

        if cand.publisher_type not in PUBLISHER_TYPES:
            problems.append(f"候補 {i + 1}（{cand.url}）：発信者の種別が選択肢に無い「{cand.publisher_type}」")
            continue
        if cat == "blocked":
            excluded.append({"url": cand.url, "domain": rec["domain"], "title": cand.title,
                             "reason": f"対象外のサイト（{rule}）"})
            continue

        grade, by, basis = None, "rule", ""
        undated = False
        # 掲載日不明でも、当事者自身のページは「主張」としてだけ使える（仕様書 2.8）。それ以外は手がかり
        if not cand.published and not (cand.publisher_type in policy.undated_types and cat != "leads"):
            grade, basis = "C", "発行日が分からない"
        elif not cand.published:
            undated = True
        if grade is not None:
            pass
        elif cat == "leads":
            grade, basis = "C", f"手がかりの一覧（{rule}）"
        elif cat == "A":
            grade, basis = "A", f"一覧（{rule}）"
        elif cat == "B":
            grade, basis = "B", f"一覧（{rule}）"
        elif cat == "wire":
            if cand.publisher_type == "当事者":
                grade, basis = "A", f"配信サイト（{rule}）上の当事者の発表"
            else:
                grade, basis = "B", f"配信サイト（{rule}）"
        else:  # 一覧に無い：エージェントの判定を、発信者の種別と矛盾しない範囲で採る
            by = "llm"
            if cand.llm_grade is None or not cand.llm_reason.strip():
                problems.append(f"候補 {i + 1}（{cand.url}）：一覧に無いサイトなので llm_grade と llm_reason が要る")
                continue
            grade = cand.llm_grade
            if grade == "A" and cand.publisher_type not in A_TYPES:
                grade = "B" if cand.publisher_type in B_TYPES else "C"
            basis = cand.llm_reason.strip()
            if grade != cand.llm_grade:
                basis += f"（種別「{cand.publisher_type}」に合わせて {cand.llm_grade} から {grade} に変更）"

        if undated:
            basis += "（掲載日不明。当事者の主張にだけ使う）"
        rec.update(grade=grade, graded_by=by, grade_basis=basis, undated=undated)
        rec.pop("llm_grade", None)
        rec.pop("llm_reason", None)
        if grade == "C":
            rec["id"] = old_l.get(cand.url) or next_id("L", old_l)
            old_l[cand.url] = rec["id"]
            leads.append(rec)
        else:
            rec["id"] = old_s.get(cand.url) or next_id("S", old_s)
            old_s[cand.url] = rec["id"]
            sources.append(rec)

    # 元になった発表（origin）。同じ origin を持つ出典は独立した出典として数えない
    by_url = {s["url"]: s["id"] for s in sources}
    for s in sources:
        s["origin"] = by_url.get(s.pop("origin_url", None) or "", s["id"])
    for s in leads:
        s.pop("origin_url", None)

    run.archive([run.nonpatent / n for n in ("sources.json", "leads.json", "excluded.json")])
    head = {"schema_version": SCHEMA_VERSION, "policy_version": policy.version}
    write_json(run.nonpatent / "sources.json", {**head, "sources": sorted(sources, key=lambda s: s["id"])})
    write_json(run.nonpatent / "leads.json", {**head, "leads": sorted(leads, key=lambda s: s["id"])})
    write_json(run.nonpatent / "excluded.json", {**head, "excluded": excluded})
    summary = {
        "sources": len(sources),
        "A": sum(s["grade"] == "A" for s in sources),
        "B": sum(s["grade"] == "B" for s in sources),
        "undated": sum(bool(s.get("undated")) for s in sources),
        "leads": len(leads),
        "excluded": len(excluded),
        "llm_graded": [{"id": s["id"], "grade": s["grade"], "publisher": s["publisher"], "domain": s["domain"],
                        "basis": s["grade_basis"]} for s in sources if s["graded_by"] == "llm"],
        "problems": problems,
    }
    run.log("sources", **{k: v for k, v in summary.items() if k not in ("llm_graded", "problems")},
            problems=len(problems))
    return summary


def hook(stdin_text: str, policy: Policy | None = None) -> tuple[int, str]:
    """Claude Code の PreToolUse フック。（終了コード、エージェントに返すメッセージ）を返す。

    終了コード 2 でツールの実行を拒否する。判断できない入力は通す（0）。
    """
    try:
        data = json.loads(stdin_text or "{}")
    except json.JSONDecodeError:
        return 0, ""
    policy = policy or load_policy()
    tool = data.get("tool_name", "")
    args = data.get("tool_input") or {}

    if tool == "WebFetch" and policy.enforce_fetch:
        url = str(args.get("url", ""))
        cat, rule = classify(url, policy)
        if cat == "blocked":
            return 2, (f"このサイト（{rule}）は情報源の基準で対象外なので取得しない。"
                       "同じ内容の公式発表（プレスリリース、IR 資料）や、報道・公的機関の資料を探すこと。")
    if tool == "WebSearch" and policy.enforce_search:
        allowed = [str(d).lower() for d in (args.get("allowed_domains") or [])]
        blocked = {str(d).lower() for d in (args.get("blocked_domains") or [])}
        if allowed:
            bad = [d for d in allowed if classify(d, policy)[0] == "blocked"]
            if bad:
                return 2, f"allowed_domains に対象外のサイトがある：{', '.join(bad)}"
            return 0, ""
        missing = [d for d in policy.blocked if d not in blocked]
        if missing:
            return 2, ("Web 検索には、対象外のサイトを除く指定が要る。blocked_domains に次の一覧をそのまま渡すこと"
                       "（`qa blocked` でも表示できる）：\n" + json.dumps(policy.blocked, ensure_ascii=False))
    return 0, ""


def main_hook() -> None:
    code, msg = hook(sys.stdin.read())
    if msg:
        print(msg, file=sys.stderr)
    sys.exit(code)
