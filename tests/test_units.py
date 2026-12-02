"""部品ごとの試験：情報源の基準、列の判別、値の正規化、数値の照合。"""

import json
from datetime import date

from qa.check import _sentences, check_numbers
from qa.common import CONFIG, load_settings, read_yaml
from qa.ingest import ApplicantNormalizer, doc_key, legal_status, parse_date, resolve_columns
from qa.sources import classify, hook, load_policy

POLICY = load_policy()


# --- 情報源の基準 -------------------------------------------------------------------------------
def test_blocked_sites_are_excluded():
    for url in ("https://note.com/someone/n/abc", "https://qiita.com/x/items/y", "https://foo.hatenablog.com/entry/1",
                "https://x.com/someone/status/1", "https://zenn.dev/a/articles/b"):
        assert classify(url, POLICY)[0] == "blocked", url


def test_grades_by_domain():
    assert classify("https://www.meti.go.jp/report.html", POLICY)[0] == "A"
    assert classify("https://www.nikkei.com/article/x", POLICY)[0] == "B"
    assert classify("https://ja.wikipedia.org/wiki/x", POLICY)[0] == "leads"
    assert classify("https://prtimes.jp/main/html/rd/p/1.html", POLICY)[0] == "wire"
    assert classify("https://www.some-company.example.co.jp/news", POLICY)[0] == "unknown"


def test_longest_match_wins():
    # ieee.org は A の一覧、spectrum.ieee.org（媒体）は B の一覧にある
    assert classify("https://ieeexplore.ieee.org/document/1", POLICY)[0] == "A"
    assert classify("https://spectrum.ieee.org/some-article", POLICY)[0] == "B"


def test_preprint_only_when_allowed():
    assert classify("https://arxiv.org/abs/1", POLICY)[0] == "leads"
    assert classify("https://arxiv.org/abs/1", POLICY, preprint_as_source=True)[0] == "B"


def _hook(tool, **args):
    return hook(json.dumps({"tool_name": tool, "tool_input": args}), POLICY)[0]


def test_hook_blocks_fetch_of_excluded_site():
    assert _hook("WebFetch", url="https://note.com/a/n/b") == 2
    assert _hook("WebFetch", url="https://www.nedo.go.jp/x") == 0


def test_hook_requires_exclusion_list_on_search():
    assert _hook("WebSearch", query="x") == 2
    assert _hook("WebSearch", query="x", blocked_domains=POLICY.blocked) == 0
    assert _hook("WebSearch", query="x", blocked_domains=POLICY.blocked[:-1]) == 2
    assert _hook("WebSearch", query="x", allowed_domains=["go.jp"]) == 0
    assert _hook("WebSearch", query="x", allowed_domains=["note.com"]) == 2
    assert _hook("Bash", command="ls") == 0


# --- 列の判別 -----------------------------------------------------------------------------------
COLCFG = read_yaml(CONFIG / "patent_columns.yaml")


def test_patentfield_columns_as_exported():
    cols = ["出願番号", "出願日", "公開番号", "公開日", "登録番号", "IPC", "リーガルステータス (JP|INPADOC)",
            "権利者/出願人横断 原語", "発明者横断", "要約", "名称", "AIサマリー 名称", "AIサマリー 一文要約",
            "請求の範囲 トップクレーム (付与優先)", "優先日 (DOCDB)", "被引用数"]
    m, unused = resolve_columns(cols, COLCFG)
    assert m["title"] == "名称" and m["abstract"] == "要約"
    assert m["applicants"] == "権利者/出願人横断 原語"
    assert m["priority_date"] == "優先日 (DOCDB)" and m["legal_status"] == "リーガルステータス (JP|INPADOC)"
    assert m["cited_by"] == "被引用数" and m["ai_summary"] == "AIサマリー 一文要約"
    assert "AIサマリー 名称" in unused          # 「名称」と取り違えない


def test_prefixed_and_patentsight_columns():
    cols = ["Patent Family", "PF data", "Legal Status", "Competitive Impact", "Owners", "Inventors",
            "pf_出願日", "pf_要約", "pf_名称", "pf_権利者/出願人横断 原語", "pf_優先日 (DOCDB)"]
    m, _ = resolve_columns(cols, COLCFG)
    assert m["family_key"] == "Patent Family" and m["owners"] == "Owners"
    assert m["title"] == "pf_名称" and m["abstract"] == "pf_要約"
    assert m["competitive_impact"] == "Competitive Impact" and m["legal_status"] == "Legal Status"


def test_same_field_from_two_columns_is_coalesced(tmp_path):
    # 結合済みのリスト：権利状態が Patentfield の列に無い行は、PatentSight の列で補う
    from qa.ingest import _frame
    f = tmp_path / "merged.csv"
    f.write_text("pf_公開番号,pf_名称,pf_要約,pf_リーガルステータス (JP|INPADOC),Legal Status\n"
                 "JP2020000001,a,b,権利維持,In Force\nJP2020000002,c,d,,Inactive\n", encoding="utf-8")
    out, info = _frame(f, COLCFG)
    assert out["legal_status"].tolist() == ["権利維持", "Inactive"]
    assert "Legal Status" not in info["unused_columns"]


# --- 値の正規化 ---------------------------------------------------------------------------------
def test_doc_key_matches_across_databases():
    assert doc_key("JP7323541.B2") == doc_key("JP7323541B") == "JP7323541"
    assert doc_key("JP2021515987") == "JP2021515987"
    assert doc_key("特開2020-123456") == doc_key("JP2020123456A") == "JP2020123456"
    assert doc_key("WO2018/900000") == "WO2018900000"
    assert doc_key("US2020/0123456A1") == "US20200123456"
    assert doc_key('=HYPERLINK("https://example.com")') == ""


def test_parse_date_takes_earliest():
    assert parse_date("2018-03-13 | 2019-03-08") == date(2018, 3, 13)
    assert parse_date("2017/07/21") == date(2017, 7, 21)
    assert parse_date("") is None


def test_legal_status():
    rules = load_settings()["legal_status"]
    assert legal_status("権利維持", rules) == "存続"
    assert legal_status("In Force", rules) == "存続"
    assert legal_status("Not In Force", rules) == "消滅"
    assert legal_status("権利消滅", rules) == "消滅"
    assert legal_status("審査中", rules) == "係属"
    assert legal_status("", rules) == "不明"
    # 実際の Patentfield の出力にある値
    assert legal_status("権利抹消済", rules) == "消滅"
    assert legal_status("出願中断", rules) == "消滅"
    assert legal_status("取下・放棄等", rules) == "消滅"
    assert legal_status("調査/審査", rules) == "係属"
    assert legal_status("権利維持/係属中(INPADOC)", rules) == "存続"
    assert legal_status("Inactive", rules) == "消滅" and legal_status("Pending", rules) == "係属"


def test_applicant_normalizer():
    n = ApplicantNormalizer(load_settings(), {"Acme Devices": ["アクメ デバイシズ インコーポレイテッド"]})
    assert n.canonical("架空化学株式会社") == "架空化学"
    assert n.canonical("株式会社ネクスト素材") == "ネクスト素材"
    assert n.canonical("国立大学法人架空大学") == "架空大学"
    assert n.canonical("Acme Devices, Inc.") == "Acme Devices"
    assert n.canonical("アクメ デバイシズ インコーポレイテッド") == "Acme Devices"
    assert n.canonical("Hansung Electronics Co., Ltd.") == "Hansung Electronics"
    assert n.org_type("架空大学") == "大学・公的機関" and n.org_type("架空化学") == "企業"


# --- 検査の部品 ---------------------------------------------------------------------------------
def test_check_numbers_against_table():
    allowed = {46.3, 94.0, 2024.0, 12.0}
    assert check_numbers("上位 3 社の割合は 46.3% である。", allowed) == []
    assert check_numbers("件数は 94 件である [T-P03]。", allowed) == []
    assert check_numbers("割合は約 46% である。", allowed) == []          # 四捨五入した値は認める
    assert check_numbers("割合は 51.2% である。", allowed) == ["51.2%"]
    assert check_numbers("件数は 95 件である。", allowed) == ["95件"]
    assert check_numbers("2024 年に上位 3 社が占めた。", allowed) == []     # 単位の無い数は照合しない


def test_sentences_attach_trailing_evidence():
    s = _sentences("件数は 94 件である。[T-P03] 次の文。")
    assert s[0].endswith("[T-P03] ") and len(s) == 2


def test_undated_grading_rules(tmp_path):
    from qa.common import Run, write_json
    from qa.sources import grade_candidates
    run = Run(tmp_path / "r"); run.ensure()
    base = {"title": "題", "accessed": "2026-11-24", "excerpt": "抜粋", "published": None}
    write_json(run.nonpatent / "source_candidates.json", {"candidates": [
        {**base, "url": "https://www.company-a.example.com/product", "publisher": "A 社", "publisher_type": "当事者",
         "llm_grade": "A", "llm_reason": "公式サイト"},                                                    # 掲載日不明の当事者 → 出典（印付き）
        {**base, "url": "https://news.example.com/article", "publisher": "媒体", "publisher_type": "報道",
         "llm_grade": "B", "llm_reason": "報道"},                                                           # 当事者でない → 手がかり
        {**base, "url": "https://ja.wikipedia.org/wiki/x", "publisher": "Wikipedia", "publisher_type": "当事者"},  # 手がかりの一覧のサイト
        {**base, "url": "https://note.com/corp/n/x", "publisher": "A 社", "publisher_type": "当事者",
         "llm_grade": "A", "llm_reason": "公式"},                                                           # 対象外のサイト
    ]})
    s = grade_candidates(run)
    assert s["sources"] == 1 and s["undated"] == 1 and s["leads"] == 2 and s["excluded"] == 1
    src = read_json_path(run.nonpatent / "sources.json")["sources"][0]
    assert src["undated"] is True and src["grade"] == "A" and "掲載日不明" in src["grade_basis"]


def read_json_path(path):
    import json
    return json.loads(path.read_text(encoding="utf-8"))
