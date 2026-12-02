"""調査結果の統合（qa merge）、最古の保存日（qa wayback）、所見の照合（qa verify）の試験。出典と社名はすべて架空。"""

import io
import json

import pytest

from qa import research, verify
from qa.check import run_check
from qa.common import QaError, Run, read_json, write_json

GOV = "https://www.meti.go.jp/demo/strategy.html"
PRODUCT = "https://www.kakuu-chem.example.co.jp/products/item"          # 当事者の製品ページ（発行日なし）
WIKI = "https://ja.wikipedia.org/wiki/demo"
PRESS = "https://prtimes.jp/main/html/rd/p/demo-1.html"
NEWS = "https://www.nikkei.com/article/demo-1"


def _cand(url, ptype, published="2026-05", **kw):
    return {"url": url, "title": "題", "publisher": "発信者", "publisher_type": ptype, "published": published,
            "accessed": "2026-11-24", "excerpt": "抜粋", **kw}


def _finding(item, statement, sources, **kw):
    return {"item": item, "statement": statement, "layer": "fact", "kind": "other", "sources": sources,
            "confidence": "medium", "as_of": "2026-10", "attributed": False, **kw}


@pytest.fixture
def run(tmp_path):
    r = Run(tmp_path / "run")
    r.ensure()
    work = r.nonpatent / "_work"
    work.mkdir()
    write_json(work / "A.json", {
        "group": "A",
        "candidates": [
            _cand(GOV, "公的機関"),
            _cand(PRODUCT, "当事者", None, llm_grade="A", llm_reason="企業の公式サイトの製品ページ"),
            _cand(WIKI, "専門誌"),
            _cand("https://note.com/someone/n/x", "専門誌"),
        ],
        "findings": [
            _finding("N1-1", "政府の戦略は、この技術を重点分野に挙げている。", [GOV]),
            _finding("N1-3", "架空化学の部材は寿命が長い。", [PRODUCT]),
            _finding("N1-4", "代替技術は 3 種類ある。", [WIKI]),
            _finding("N2-1", "需要は増えている。普及率は 40% である。", [GOV, WIKI]),
        ],
        "not_obtained": [{"item": "N1-1", "searched": "規格の本文"}, {"item": "N3-2", "searched": "官公庁の統計"}],
        "entities": {"players": [{"name": "架空化学", "aliases": ["架空化学株式会社"], "layer": "材料", "region": "JP"}],
                     "terms": [{"term": "部材", "synonyms": ["part"]}], "problems": ["寿命"]},
        "notes": "ある公的機関のサイトは開けなかった",
    })
    write_json(work / "B.json", {
        "group": "B",
        "candidates": [
            _cand("http://www.meti.go.jp/demo/strategy.html/", "公的機関"),          # A と同じページ（表記ちがい）
            _cand(PRESS, "当事者", "2026-04"),
            _cand(NEWS, "報道", "2026-04", origin_url=PRESS),
        ],
        "findings": [_finding("N4-3", "架空化学は 2026 年 4 月、新工場の建設を発表した。", [PRESS, NEWS], kind="event")],
        "not_obtained": [{"item": "N3-2", "searched": "業界団体の統計"}],
        "entities": {"players": [{"name": "架空化学", "aliases": ["Kakuu Chemical"]}], "problems": ["寿命", "コスト"]},
    })
    return r


# --- 統合 ---------------------------------------------------------------------------------------
def test_merge_builds_ledgers_and_findings(run):
    m = research.merge(run)
    assert not m["stopped"] and m["candidates"] == 6                      # 同じページは 1 件にまとまる
    src = read_json(run.nonpatent / "sources.json")["sources"]
    assert len(src) == 4 and sum(bool(s["undated"]) for s in src) == 1    # 政府、製品ページ（掲載日不明）、発表、報道
    assert len(read_json(run.nonpatent / "leads.json")["leads"]) == 1
    assert len(read_json(run.nonpatent / "excluded.json")["excluded"]) == 1
    by_url = {s["url"]: s for s in src}
    assert by_url[NEWS]["origin"] == by_url[PRESS]["id"]

    fj = read_json(run.nonpatent / "findings.json")
    fs = {f["id"]: f for f in fj["findings"]}
    assert set(fs) == {"N1-1-01", "N1-3-01", "N2-1-01", "N4-3-01"}
    assert all(s.startswith("S-") for f in fs.values() for s in f["sources"])
    assert fs["N1-3-01"]["kind"] == "claim" and fs["N1-3-01"]["attributed"]       # 掲載日不明の出典は主張に直す
    assert fs["N2-1-01"]["dropped_sources"] == 1 and m["lossy"] == ["N2-1-01"]   # 出典の一部が落ちた印
    assert m["claims"] == ["N1-3-01"]
    assert [d["item"] for d in m["dropped"]] == ["N1-4"]                         # 手がかりだけを引く所見は落ちる
    assert read_json(run.nonpatent / "dropped_findings.json")["dropped"][0]["statement"].startswith("代替技術")

    nots = {n["item"]: n for n in fj["not_obtained"]}
    assert nots["N1-1"]["note"] == research.PARTIAL_NOTE and nots["N3-2"]["note"] == ""
    assert "官公庁の統計" in nots["N3-2"]["searched"] and "業界団体の統計" in nots["N3-2"]["searched"]
    ent = read_json(run.nonpatent / "entities.json")
    assert ent["players"][0]["aliases"] == ["架空化学株式会社", "Kakuu Chemical"] and ent["problems"] == ["寿命", "コスト"]
    assert "開けなかった" in m["notes"]["A"]


def test_merge_does_not_overwrite_hand_edits(run):
    research.merge(run)
    research.merge(run)                                                   # 直していなければ、やり直せる
    path = run.nonpatent / "findings.json"
    fj = read_json(path)
    fj["findings"][0]["statement"] = "手で直した文。"
    write_json(path, fj)
    with pytest.raises(QaError, match="直されたファイル"):
        research.merge(run)
    assert read_json(path)["findings"][0]["statement"] == "手で直した文。"
    research.merge(run, force=True)
    assert read_json(path)["findings"][0]["statement"] != "手で直した文。"
    assert list((run.dir / "_history").rglob("findings.json"))            # 直前の版は退避される


def test_merge_stops_when_candidates_need_fixing(run):
    work = run.nonpatent / "_work" / "B.json"
    d = read_json(work)
    d["candidates"].append(_cand("https://unknown.example.com/page", "報道"))          # 一覧に無いのに判定が無い
    write_json(work, d)
    m = research.merge(run)
    assert m["stopped"] and any("llm_grade" in p for p in m["problems"])
    assert not (run.nonpatent / "findings.json").exists()


# --- 最古の保存日 -------------------------------------------------------------------------------
def test_wayback_fills_first_archived_and_caches(run):
    research.merge(run)
    calls = []

    def fake(url):
        calls.append(url)
        return "2019-08-24"

    w = research.wayback(run, fetch=fake, pause=0)
    assert w["targets"] == 1 and w["found"] == 1 and calls == [PRODUCT]              # 掲載日不明の当事者だけを聞く
    src = {s["url"]: s for s in read_json(run.nonpatent / "sources.json")["sources"]}
    assert src[PRODUCT]["first_archived"] == "2019-08-24" and src[GOV]["first_archived"] is None
    research.wayback(run, fetch=fake, pause=0)
    assert len(calls) == 1                                                           # 聞いた結果は控えてあり、聞き直さない
    research.merge(run)                                                              # 統合をやり直しても残る
    src = {s["url"]: s for s in read_json(run.nonpatent / "sources.json")["sources"]}
    assert src[PRODUCT]["first_archived"] == "2019-08-24"


def test_wayback_retries_failures_next_time(run):
    research.merge(run)

    def boom(url):
        raise OSError("network down")

    w = research.wayback(run, fetch=boom, pause=0)
    assert w["failed"] == [PRODUCT] and w["found"] == 0
    w = research.wayback(run, fetch=lambda url: None, pause=0)                       # 保存なし
    assert w["none"] == [PRODUCT] and w["failed"] == []


def test_fetch_first_archived_parses_api(monkeypatch):
    def fake_open(req, timeout=0):
        assert req.full_url.startswith("https://archive.org/wayback/available?") and "timestamp=19960101" in req.full_url
        return io.BytesIO(json.dumps({"archived_snapshots": {"closest": {"timestamp": "20190824101010", "available": True}}}).encode())

    monkeypatch.setattr(research.urllib.request, "urlopen", fake_open)
    assert research.fetch_first_archived(PRODUCT) == "2019-08-24"
    monkeypatch.setattr(research.urllib.request, "urlopen", lambda req, timeout=0: io.BytesIO(b'{"archived_snapshots": {}}'))
    assert research.fetch_first_archived(PRODUCT) is None


# --- 照合 ---------------------------------------------------------------------------------------
def _status(run, name):
    return next(r["status"] for r in run_check(run, "P1") if r["check"] == name)


def _answer(run, verdicts):
    """照合の担当の代わりに結果を書く。verdicts に無い所見は supported。"""
    for g in read_json(run.nonpatent / "verify" / "plan.json")["groups"]:
        assign = read_json(run.nonpatent / "verify" / f"assign_{g['name']}.json")
        write_json(run.nonpatent / "verify" / f"result_{g['name']}.json", {
            "group": g["name"], "fetch": {s: {"ok": True, "page_date": None} for s in assign["sources"]},
            "results": [{"id": it["id"], "verdict": verdicts.get(it["id"], "supported"),
                         "note": "ずれている" if it["id"] in verdicts else "", "quote": ""} for it in assign["items"]]})


def test_verify_plan_assigns_each_source_to_one_group(run):
    research.merge(run)
    p = verify.plan(run, groups=2)
    assert p["targets"] == 4 and len(p["groups"]) == 2 and p["pairs"] == 5
    owned = [s for g in p["groups"] for s in g["sources"]]
    assert len(owned) == len(set(owned)) == 4                                       # 1 つの出典は 1 つの担当
    a = read_json(run.nonpatent / "verify" / "assign_V1.json")
    assert a["result_path"].endswith("result_V1.json")
    for it in a["items"]:                                                           # 担当には、文と出典だけを渡す
        assert set(it) == {"id", "statement", "check_sources", "other_cited"}
        assert all(c["id"] in a["sources"] for c in it["check_sources"])


def test_verify_apply_fix_and_drop(run):
    research.merge(run)
    assert _status(run, "照合の実施") == "warn"                                       # まだ照合していない
    verify.plan(run, groups=2)
    _answer(run, {"N2-1-01": "partly", "N1-3-01": "unsupported"})
    a = verify.apply(run)
    assert a["applied"] == 4 and a["supported"] == 2
    assert [x["id"] for x in a["partly"]] == ["N2-1-01"] and [x["id"] for x in a["unsupported"]] == ["N1-3-01"]
    assert _status(run, "照合の実施") == "pass" and _status(run, "照合の結果") == "fail"   # ずれを残すと不合格

    verify.fix(run, "N2-1-01", "需要は増えている。", note="普及率は落ちた出典の記述だった")
    assert _status(run, "照合の結果") == "fail"                                       # 不支持がまだ残っている
    verify.drop(run, "N1-3-01", "出典に書かれていない")
    assert _status(run, "照合の結果") == "pass" and _status(run, "照合のあとの変更") == "pass"
    fj = read_json(run.nonpatent / "findings.json")
    fixed = next(f for f in fj["findings"] if f["id"] == "N2-1-01")
    assert fixed["statement"] == "需要は増えている。" and fixed["verify"]["fixed"] and "40%" in fixed["verify"]["previous"]
    assert "N1-3-01" not in {f["id"] for f in fj["findings"]}
    assert read_json(run.nonpatent / "dropped_findings.json")["dropped"][-1]["id"] == "N1-3-01"
    assert fj["verification"]["counts"] == {"findings": 3, "none": 0, "ok": 2, "fixed": 1, "open": 0, "unreadable": 0, "changed": 0}
    with pytest.raises(QaError, match="直されたファイル"):                           # 照合の記録を、統合のやり直しで消さない
        research.merge(run)


def test_verify_waits_for_all_groups_and_detects_later_edits(run):
    research.merge(run)
    verify.plan(run, groups=2)
    _answer(run, {})
    (run.nonpatent / "verify" / "result_V2.json").unlink()                           # 1 担当の結果がまだ無い
    a = verify.apply(run)
    assert a["waiting_groups"] == ["V2"] and a["pending"] and a["applied"] < 4
    _answer(run, {})
    assert verify.apply(run)["applied"] == 4 and _status(run, "照合の実施") == "pass"

    path = run.nonpatent / "findings.json"
    fj = read_json(path)
    fj["findings"][0]["statement"] += "なお、予算は 100 億円である。"                   # 照合のあとに手で書き足した
    write_json(path, fj)
    assert _status(run, "照合のあとの変更") == "warn"
    p = verify.plan(run)                                                             # 変わった所見だけが、もう一度対象になる
    assert p["targets"] == 1 and list(read_json(run.nonpatent / "verify" / "plan.json")["targets"]) == [fj["findings"][0]["id"]]


def test_verify_unreadable_is_reported_and_legacy_flag_counts(run):
    research.merge(run)
    verify.plan(run, groups=1)
    _answer(run, {"N4-3-01": "unreadable"})
    verify.apply(run)
    assert _status(run, "出典を開けなかった所見") == "warn" and _status(run, "照合の結果") == "pass"
    assert verify.status_of({"statement": "x", "sources": ["S-001"], "verified": True}) == "ok"   # 仕組みを入れる前の記録
    assert verify.status_of({"statement": "x", "sources": ["S-001"]}) == "none"
