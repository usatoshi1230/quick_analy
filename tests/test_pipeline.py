"""通し試験：架空のデータで全工程を通し、検査が違反を実際に見つけることも確かめる。PDF は作らない。"""

import pytest

from qa.check import run_check
from qa.common import Run, read_json, write_json
from qa.demo import build
from qa.sources import grade_candidates

PHASES = ("P0", "P1", "P2", "P3", "P4", "P5")


def _fails(results):
    return [r["check"] for r in results if r["status"] == "fail"]


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    out = build(tmp_path_factory.mktemp("runs") / "demo", patentsight=True, pdf=False, profile="simple")
    return Run(out["run"]), out


def test_all_phases_pass(demo):
    _, out = demo
    for ph in PHASES:
        fails = [c for c in _fails(out[ph]) if c != "PDF の出力"]      # PDF はこの試験では作らない
        assert fails == [], f"{ph}: {fails}"


def test_sources_are_sorted_into_three_ledgers(demo):
    run, out = demo
    s = out["sources"]
    assert s["excluded"] == 2 and s["leads"] == 3 and s["sources"] == s["A"] + s["B"]
    urls = {x["url"] for x in read_json(run.nonpatent / "sources.json")["sources"]}
    assert not any("note.com" in u or "qiita.com" in u or "wikipedia" in u for u in urls)
    # 種別と合わない A 判定は引き下げられる
    downgraded = [x for x in read_json(run.nonpatent / "sources.json")["sources"] if "techmedia" in x["url"]]
    assert downgraded and downgraded[0]["grade"] == "B"
    # 同じ発表を元にする報道は、元の発表と同じ origin を持つ
    by_url = {x["url"]: x for x in read_json(run.nonpatent / "sources.json")["sources"]}
    press = by_url["https://prtimes.jp/main/html/rd/p/demo-0001.html"]
    assert by_url["https://www.nikkei.com/article/demo-0001"]["origin"] == press["id"]


def test_lists_are_merged_and_fields_detected(demo):
    run, out = demo
    st = out["ingest"]
    assert st["merge_rate"]["patentsight_export.csv"] == 1.0
    assert st["usable"]["applicant_country"] and st["usable"]["cited_by"] and st["usable"]["legal_status"]
    assert st["applicant_source"].startswith("現在の権利者")
    assert st["anchors"]["missing"] == []
    names = {a["applicant"] for a in st["top_applicants"]}
    assert {"架空化学", "Acme Devices", "華東新材料"} <= names        # 英語の権利者名が別名で寄せられている


def test_required_analyses_ran(demo):
    _, out = demo
    items = out["manifest"]["analyses"]
    assert all(i["run"] for i in items.values() if i["required"])
    assert not items["P-14"]["run"] and items["P-14"]["note"]          # 自社名の指定が無い
    assert items["P-15"]["run"] and items["P-16"]["run"]


def test_patentfield_only_falls_back(tmp_path):
    out = build(tmp_path / "pf", patentsight=False, pdf=False, profile="simple")
    st = out["ingest"]
    assert not st["usable"]["applicant_country"] and st["count_unit"].startswith("公報")
    assert "推定" in out["manifest"]["analyses"]["P-05"]["note"]
    for ph in PHASES:
        assert [c for c in _fails(out[ph]) if c != "PDF の出力"] == [], ph


def test_check_catches_lead_cited_as_source(demo):
    run, _ = demo
    path = run.nonpatent / "findings.json"
    original = read_json(path)
    broken = read_json(path)
    lead = read_json(run.nonpatent / "leads.json")["leads"][0]["id"]
    broken["findings"][0]["sources"] = [lead]
    write_json(path, broken)
    try:
        assert "情報源の除外（所見）" in _fails(run_check(run, "P1"))
    finally:
        write_json(path, original)
        run_check(run, "P1")


def test_check_catches_number_not_in_table(demo):
    run, _ = demo
    path = run.patent / "patent_findings.json"
    original = read_json(path)
    broken = read_json(path)
    broken["findings"][0]["observation"] = "件数が最も多いのは 2024 年の 9999 件である。"
    write_json(path, broken)
    try:
        assert "所見の数値" in _fails(run_check(run, "P3"))
    finally:
        write_json(path, original)
        run_check(run, "P3")


def test_check_catches_unsupported_summary_and_missing_evidence(demo):
    run, _ = demo
    path = run.report / "report.json"
    original = read_json(path)
    broken = read_json(path)
    broken["summary"]["pillars"][1]["evidence"] = broken["summary"]["pillars"][1]["evidence"][:1]   # 出典 1 件だけ
    broken["chapters"][3]["blocks"][0]["text"] = "架空化学は 2027 年に 100 件の出願を計画している。"      # 根拠 ID なし
    broken["chapters"][0]["blocks"][0]["text"] += " [S-999]"                                          # 無い出典
    write_json(path, broken)
    try:
        fails = _fails(run_check(run, "P5"))
        assert "サマリーの裏付け" in fails and "根拠 ID の参照先" in fails
    finally:
        write_json(path, original)
        run_check(run, "P5")


def test_blocked_candidate_never_becomes_source(demo):
    run, _ = demo
    path = run.nonpatent / "source_candidates.json"
    original = read_json(path)
    cands = read_json(path)
    cands["candidates"].append({"url": "https://note.com/corp/n/official", "title": "公式 note", "publisher": "ある企業",
                                "publisher_type": "当事者", "published": "2026-10", "llm_grade": "A", "llm_reason": "公式"})
    write_json(path, cands)
    try:
        grade_candidates(run)
        assert not any("note.com" in s["url"] for s in read_json(run.nonpatent / "sources.json")["sources"])
        assert any("note.com/corp" in e["url"] for e in read_json(run.nonpatent / "excluded.json")["excluded"])
    finally:
        write_json(path, original)
        grade_candidates(run)


# --- 掲載日不明の当事者の出典（仕様書 2.8） -----------------------------------------------------
def test_undated_party_page_is_graded_but_marked(demo):
    run, out = demo
    srcs = read_json(run.nonpatent / "sources.json")["sources"]
    undated = [x for x in srcs if x.get("undated")]
    assert len(undated) == 1 and undated[0]["grade"] == "A" and undated[0]["first_archived"] == "2024-02-23"
    assert out["sources"]["undated"] == 1
    # 発行日の無い、当事者でない出典は手がかりのまま
    leads = read_json(run.nonpatent / "leads.json")["leads"]
    assert any("unknown-site" in x["url"] for x in leads)


def test_undated_source_only_as_attributed_claim(demo):
    run, _ = demo
    path = run.nonpatent / "findings.json"
    original = read_json(path)
    undated = next(x["id"] for x in read_json(run.nonpatent / "sources.json")["sources"] if x.get("undated"))
    broken = read_json(path)
    f = next(x for x in broken["findings"] if undated in x["sources"])
    f["kind"] = "other"                                              # 主張でない種類で使う
    write_json(path, broken)
    try:
        assert "掲載日不明の出典の使い方" in _fails(run_check(run, "P1"))
    finally:
        write_json(path, original)
    broken = read_json(path)
    f = next(x for x in broken["findings"] if undated in x["sources"])
    f["attributed"], f["statement"] = False, "東亜マテリアルの固体電解質は耐湿性が高い。"      # 主語が無い
    write_json(path, broken)
    try:
        assert "掲載日不明の出典の使い方" in _fails(run_check(run, "P1"))
    finally:
        write_json(path, original)
        run_check(run, "P1")


def test_undated_source_not_allowed_in_summary_or_without_subject(demo):
    run, _ = demo
    path = run.report / "report.json"
    original = read_json(path)
    undated = next(x["id"] for x in read_json(run.nonpatent / "sources.json")["sources"] if x.get("undated"))
    broken = read_json(path)
    broken["summary"]["pillars"][1]["evidence"].append(undated)       # サマリーの根拠に使う
    write_json(path, broken)
    try:
        assert "サマリーの裏付け" in _fails(run_check(run, "P5"))
    finally:
        write_json(path, original)
    broken = read_json(path)
    for ch in broken["chapters"]:
        for b in ch["blocks"]:
            if b["type"] == "p" and undated in b.get("text", ""):
                b["text"] = "東亜マテリアルの固体電解質は耐湿性が高い [" + undated + "]。"   # 主語が無い
    write_json(path, broken)
    try:
        assert "掲載日不明の出典の引用" in _fails(run_check(run, "P5"))
    finally:
        write_json(path, original)
        run_check(run, "P5")
