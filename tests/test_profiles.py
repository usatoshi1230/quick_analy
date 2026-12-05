"""プロファイル（構成の切替）の試験：簡易版はこれまでどおり、俯瞰版は分析を足して問いの連鎖で書く。PDF は作らない。"""

import pytest

from qa.check import run_check
from qa.common import QaError, Run, list_profiles, load_profile, read_json, write_json
from qa.demo import build
from qa.render import render

PHASES = ("P0", "P1", "P2", "P3", "P4", "P5")
NEW = [f"P-{i}" for i in range(17, 26)]


def _fails(results):
    return [r["check"] for r in results if r["status"] == "fail"]


@pytest.fixture(scope="module")
def overview(tmp_path_factory):
    out = build(tmp_path_factory.mktemp("runs") / "ov", patentsight=True, pdf=False, profile="overview")
    return Run(out["run"]), out


@pytest.fixture(scope="module")
def simple(tmp_path_factory):
    out = build(tmp_path_factory.mktemp("runs") / "sp", patentsight=True, pdf=False, profile="simple")
    return Run(out["run"]), out


def _steps(report):
    return [b for ch in report["chapters"] for b in ch["blocks"] if b["type"] == "step"]


def test_profiles_are_defined_and_named():
    by_id = {p["id"]: p for p in list_profiles()}
    assert by_id["simple"]["name"] == "簡易版" and by_id["overview"]["name"] == "俯瞰版"
    assert not load_profile("simple")["report"]["storyline"] and load_profile("overview")["report"]["storyline"]
    with pytest.raises(QaError):
        load_profile("no-such-profile")


def test_simple_runs_only_the_original_analyses(simple):
    run, out = simple
    items = out["manifest"]["analyses"]
    assert out["manifest"]["profile"]["id"] == "simple"
    assert list(items) == [f"P-{i:02d}" for i in range(1, 17)]
    assert not list((run.patent / "tables").glob("T-P1[7-9]*")) and not list((run.patent / "tables").glob("T-P2*"))
    assert not _steps(read_json(run.report / "report.json"))


def test_overview_passes_all_phases_and_adds_analyses(overview):
    run, out = overview
    for ph in PHASES:
        fails = [c for c in _fails(out[ph]) if c != "PDF の出力"]
        assert fails == [], f"{ph}: {fails}"
    items = out["manifest"]["analyses"]
    assert out["manifest"]["profile"]["id"] == "overview"
    assert all(items[p]["run"] for p in NEW), {p: items[p]["note"] for p in NEW if not items[p]["run"]}
    figs = {f["id"] for i in items.values() for f in i["figures"]}
    assert {"F-P17", "F-P18-problem", "F-P18-solution", "F-P18-custom", "F-P18-cross", "F-P19", "F-P20-focus", "F-P21",
            "F-P22", "F-P22-rank", "F-P23-problem", "F-P24", "F-P25-slope"} <= figs
    cross = next(f for f in items["P-18"]["figures"] if f["id"] == "F-P18-cross")
    assert cross["key"] and cross["key"][0][0] == 1          # 点の多い図は、番号と名前の対応を持つ


def test_overview_keeps_original_tables_unchanged(simple, overview):
    for tid in ("T-P01", "T-P03", "T-P04", "T-P07-problem", "T-P08", "T-P09-problem", "T-P16"):
        a = (simple[0].patent / "tables" / f"{tid}.csv").read_text(encoding="utf-8-sig")
        b = (overview[0].patent / "tables" / f"{tid}.csv").read_text(encoding="utf-8-sig")
        assert a == b, tid


def test_overview_report_is_a_chain_of_five_questions(overview):
    run, _ = overview
    report = read_json(run.report / "report.json")
    steps = _steps(report)
    assert [s["no"] for s in steps] == [1, 2, 3, 4, 5]
    assert all(s["next"] for s in steps[:4]) and all(s["supports"] for s in steps)
    assert steps[2]["main"] == "F-P19"                        # 課題 × 解決手段のヒートマップ（直近比率つき）が主図
    html = (run.report / "report.html").read_text(encoding="utf-8")
    assert "特許分析の筋" in html and "俯瞰版（overview）" in html and 'id="step-5"' in html
    shown = {b["id"] for ch in report["chapters"] for b in ch["blocks"] if b["type"] == "figure"}
    shown |= {s["main"] for s in steps} | {x["id"] for s in steps for x in s["supports"]}
    old = {f["id"] for p, i in read_json(run.patent / "analysis_manifest.json")["analyses"].items()
           if p <= "P-16" for f in i["figures"]}
    assert old - shown == {"F-P08"}                           # 既存の図はすべて本文にある（F-P08 は F-P19 に置き換え）


def _broken(run, edit):
    path = run.report / "report.json"
    original = read_json(path)
    broken = read_json(path)
    edit(broken)
    write_json(path, broken)
    try:
        return _fails(run_check(run, "P5"))
    finally:
        write_json(path, original)
        run_check(run, "P5")


def test_check_catches_broken_chain(overview):
    run, _ = overview

    def drop_step(r):
        ch = next(c for c in r["chapters"] if c["q"] == "Q6")
        ch["blocks"] = [b for b in ch["blocks"] if not (b["type"] == "step" and b["no"] == 5)]

    assert "問いの連鎖" in _broken(run, drop_step)

    def empty_step(r):
        s = _steps(r)[1]
        s["next"], s["paras"] = "", [p for p in s["paras"] if p.get("layer") != "interpretation"]

    assert "ステップの中身" in _broken(run, empty_step)


def test_check_catches_missing_and_duplicated_figures(overview):
    run, _ = overview

    def drop_old_figure(r):
        s = _steps(r)[3]
        s["supports"] = [x for x in s["supports"] if x["id"] != "F-P16"]

    assert "本文に置く図" in _broken(run, drop_old_figure)

    def duplicate(r):
        _steps(r)[0]["supports"].append({"id": "F-P22", "role": "裏づけ", "text": "（デモ）同じ図をもう一度置く [T-P22]。"})

    assert "図の重複" in _broken(run, duplicate)


def test_overview_run_can_be_rendered_as_simple(overview):
    """同じ実行フォルダを、指定で別の構成として出せる（付録の一覧は、その構成の分析だけになる）。"""
    run, _ = overview
    try:
        info = render(run, pdf=False, profile="simple")
        assert info["profile_id"] == "simple"
        html = (run.report / "report.html").read_text(encoding="utf-8")
        assert "簡易版（simple）" in html and 'id="tbl-T-P19"' not in html and 'id="tbl-T-P08"' in html
    finally:
        render(run, pdf=False, profile="overview")
