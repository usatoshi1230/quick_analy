"""架空のテーマで全工程を通すデモ（`qa demo`）。

エージェントが書く成果物（問いの定義、所見、分類、ラベル、レポートなど）を規則で作り、コードの工程
（等級付け、取込、集計、検査、出力）を実際に動かす。成果物の形の見本と、通し試験を兼ねる。
社名・文献・出典はすべて架空で、URL は実在のページを指さない。
"""

from __future__ import annotations

import csv
import random
from pathlib import Path

import yaml

from .analyze import analyze
from .check import run_check
from .common import N_ITEMS, REQUIRED_N, Run, load_profile, load_settings, read_json, read_jsonl, write_json, write_jsonl
from .ingest import doc_key, ingest
from .render import render, render_brief
from .sample import sample
from .sources import grade_candidates

THEME = "デモ：硫化物系固体電解質（架空データ）"
# （表示名、Patentfield 上の表記、PatentSight 上の表記、国、種別、前期の重み、後期の重み、得意な解決手段）
PLAYERS = [
    ("架空化学", "架空化学株式会社", "Kakuu Chemical", "JP", "企業", 30, 16, 0),
    ("東亜マテリアル", "東亜マテリアル株式会社", "Toa Materials", "JP", "企業", 20, 12, 1),
    ("Acme Devices", "アクメ デバイシズ インコーポレイテッド", "Acme Devices", "US", "企業", 14, 10, 2),
    ("華東新材料", "華東新材料股份有限公司", "Huadong New Materials", "CN", "企業", 2, 18, 0),
    ("韓星電子", "ハンソン エレクトロニクス カンパニー リミテッド", "Hansung Electronics", "KR", "企業", 4, 12, 3),
    ("Borealis Energy", "ボレアリス エナジー ゲーエムベーハー", "Borealis Energy", "DE", "企業", 5, 6, 4),
    ("架空大学", "国立大学法人架空大学", "Kakuu University", "JP", "大学・公的機関", 8, 4, 1),
    ("ミナト精機", "ミナト精機株式会社", "Minato Seiki", "JP", "企業", 5, 5, 5),
    ("北斗工業", "北斗工業株式会社", "Hokuto Industries", "JP", "企業", 6, 3, 2),
    ("ネクスト素材", "株式会社ネクスト素材", "Next Materials", "JP", "企業", 0, 7, 3),
]
PROBLEMS = ["イオン伝導度の向上", "界面抵抗の低減", "耐湿性・安全性の確保", "量産性の向上", "コストの低減"]
SOLUTIONS = ["組成の最適化", "粒子の微細化", "被覆層の形成", "湿式合成プロセス", "成形・積層の工夫", "製造装置の改良"]
APPS = ["車載用電池", "民生機器用電池", "定置用蓄電", "ウェアラブル・小型機器"]
# 俯瞰版で使う：課題の種類と、テーマ固有の軸（工程）。工程は、解決手段ごとの重みと年から割り当てる
PROBLEM_GROUP = {"イオン伝導度の向上": "性能", "界面抵抗の低減": "性能", "耐湿性・安全性の確保": "信頼性・安全",
                 "量産性の向上": "量産性", "コストの低減": "コスト"}
PROCESSES = ["原料合成", "粉砕・分級", "表面処理", "成形・シート化", "セル組立", "評価・検査"]
PROCESS_WEIGHT = {"組成の最適化": [6, 1, 1, 1, 0.5, 1], "粒子の微細化": [1, 6, 1, 1, 0.5, 0.5], "被覆層の形成": [1, 1, 6, 1, 1, 0.5],
                  "湿式合成プロセス": [5, 2, 1, 1, 0.5, 0.5], "成形・積層の工夫": [0.5, 0.5, 1, 5, 3, 0.5],
                  "製造装置の改良": [1, 1.5, 1, 3, 2, 2]}


def _process(d: dict) -> str:
    """文献ごとの工程（架空）。文献の通し番号だけで決まるので、何度作っても同じになる。"""
    w = list(PROCESS_WEIGHT[d["solution"]])
    if d["year"] >= 2019:
        w = [w[0], w[1], w[2], w[3] * 1.6, w[4] * 2.2, w[5] * 1.5]
    return random.Random(f"proc-{d['pub']}").choices(PROCESSES, weights=w)[0]
Y0, Y1, SEARCHED = 2008, 2026, "2026-11-20"


def _patents(rng: random.Random) -> list[dict]:
    docs, serial = [], 0
    for year in range(Y0, Y1 + 1):
        late = year >= 2017
        n = int(8 + (year - Y0) * 2.4) if year <= 2024 else (18 if year == 2025 else 5)
        for _ in range(n):
            serial += 1
            pool = [(p, p[6] if late else p[5]) for p in PLAYERS if (p[6] if late else p[5]) > 0 and not (p[0] == "ネクスト素材" and year < 2022)]
            if rng.random() < 0.16:
                k = rng.randint(1, 26)
                player = (f"個社{k:02d}", f"個社{k:02d}株式会社", f"Company {k:02d}", "JP", "企業", 0, 0, k % 6)
            else:
                player = rng.choices([p for p, _ in pool], weights=[w for _, w in pool])[0]
            pw = [30, 18, 14, 10, 8] if not late else [14, 30, 16, 20, 12]
            problem = rng.choices(PROBLEMS, weights=pw)[0]
            sol = SOLUTIONS[player[7]] if rng.random() < 0.6 else rng.choice(SOLUTIONS)
            app = rng.choices(APPS, weights=[50, 22, 14, 14] if late else [30, 40, 15, 15])[0]
            noise = rng.random() < 0.06
            co = rng.random() < 0.05 and player[0] != "架空大学"
            cc = player[3] if player[3] in ("JP", "US") else rng.choice(["JP", "WO", player[3]])
            pub = {"JP": f"JP{year + 1}{serial:06d}", "US": f"US{year + 1}0{serial:06d}A1", "WO": f"WO{year + 1}/{serial:06d}",
                   "CN": f"CN1{serial:08d}A", "KR": f"KR{year + 1}00{serial:05d}A", "DE": f"DE10{year + 1}{serial:06d}A1"}[cc]
            granted = year <= 2021 and rng.random() < 0.6
            status = ("権利消滅" if year <= 2011 or rng.random() < 0.15 else "権利維持") if granted else ("審査中" if year >= 2020 else "拒絶")
            title = "樹脂組成物およびその成形体" if noise else f"{problem.split('の')[0]}に優れた硫化物固体電解質およびその製造方法"
            abstract = ("【課題】成形性に優れた樹脂組成物を提供する。【解決手段】特定の樹脂を配合する。（デモ用の架空の文献）" if noise else
                        f"【課題】{problem}を図る。【解決手段】{sol}により、硫化物系固体電解質の特性を改善する。{app}に適する。（デモ用の架空の文献）")
            docs.append({
                "pub": pub, "reg": f"JP{7000000 + serial}B" if granted and cc == "JP" else "", "app_no": f"{cc}{year}{500000 + serial}A",
                "year": year, "player": player, "co": "架空大学" if co else "", "problem": problem, "solution": sol, "application": app,
                "noise": noise, "title": title, "abstract": abstract, "status": status, "cc": cc,
                "cited": max(0, int(rng.gauss((Y1 - year) * 0.9, 3))), "ci": round(max(0.1, rng.gauss(1.4 if player[5] >= 14 else 0.9, 0.6)), 2),
                "inventors": " | ".join(f"{player[0]} 研究者{rng.randint(1, 6)}" for _ in range(rng.randint(1, 3))),
            })
    return docs


def write_lists(run: Run, docs: list[dict], patentsight: bool) -> None:
    """Patentfield と PatentSight の出力に似せた出願リストを inbox/ に置く。"""
    run.inbox.mkdir(parents=True, exist_ok=True)
    with (run.inbox / "patentfield_export.csv").open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["出願番号", "出願日", "公開番号", "公開日", "登録番号", "IPC", "リーガルステータス (JP|INPADOC)",
                    "権利者/出願人横断 原語", "発明者横断", "要約", "名称", "AIサマリー 一文要約", "優先日 (DOCDB)", "被引用数"])
        for d in docs:
            names = " | ".join(n for n in (d["player"][1], "国立大学法人架空大学" if d["co"] else "") if n)
            w.writerow([d["app_no"], f"{d['year']}-06-15", d["pub"], f"{d['year'] + 1}-12-20", d["reg"], "H01M10/0562 | H01B1/10",
                        d["status"], names, d["inventors"], d["abstract"], d["title"], d["abstract"][:40],
                        f"{d['year']}-03-01 | {d['year']}-06-15", d["cited"]])
    if patentsight:
        with (run.inbox / "patentsight_export.csv").open("w", encoding="utf-8-sig", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["Patent Family", "Owners", "Owner Country", "Legal Status", "Competitive Impact", "Technology Relevance", "Market Coverage"])
            for d in docs:
                key = (d["reg"][:-1] + ".B2") if d["reg"] else d["pub"]
                st = {"権利維持": "In Force", "権利消滅": "Expired", "審査中": "Pending", "拒絶": "Inactive"}[d["status"]]
                w.writerow([key, d["player"][2], d["player"][3], st, d["ci"], round(d["ci"] * 0.8, 2), round(d["ci"] * 0.5, 2)])
    (run.inbox / "search_log.yaml").write_text(yaml.safe_dump({
        "db": "Patentfield", "searched_on": SEARCHED, "hits": len(docs), "family_setting": "ファミリーごとに 1 件",
        "query_used": "(硫化物 固体電解質) AND (電池) （デモ用の式）"}, allow_unicode=True, sort_keys=False), encoding="utf-8")


def _src(url: str, title: str, publisher: str, ptype: str, published: str | None = "2026-05", **kw) -> dict:
    return {"url": url, "title": title, "publisher": publisher, "publisher_type": ptype, "published": published,
            "accessed": "2026-11-20", "excerpt": "（デモ用の架空の抜粋）", **kw}


def write_nonpatent(run: Run, profile: str = "simple") -> None:
    write_json(run.request / "brief.json", {
        "profile": profile,
        "schema_version": 1, "theme": THEME, "interpretation": "全固体電池に使う硫化物系の固体電解質（材料と製造方法）",
        "requester_type": "研究開発", "readers": "技術企画の管理職", "background": "次期テーマの候補として検討している（架空）",
        "decision": "探索テーマとして取り上げるかどうか", "core_question": "硫化物系固体電解質は、いま探索テーマとして取り組む価値があるか",
        "sub_questions": ["未解決の課題はどこか", "誰が先行しているか"], "focus": ["Q5", "Q6", "Q7"], "relation": "周辺技術を持つ",
        "own_company": None, "scope": {"period": [Y0, Y1], "regions": [], "applications": [], "exclude": ["酸化物系"]},
        "assumptions": ["依頼文に期限の指定が無いため、1 営業日で返す前提にした"], "source_options": {"preprint_as_source": False}})
    (run.request / "request.md").write_text(f"# 依頼\n\nテーマ：{THEME}\n\n（デモ用の架空の依頼文）\n", encoding="utf-8")

    cands = [
        _src("https://www.meti.go.jp/demo/battery_strategy.html", "蓄電池産業戦略（架空）", "経済産業省", "公的機関"),
        _src("https://www.nedo.go.jp/demo/roadmap.html", "次世代電池の技術ロードマップ（架空）", "NEDO", "公的機関"),
        _src("https://www.jpo.go.jp/demo/trend.html", "特許出願技術動向調査（架空）", "特許庁", "公的機関", "2025-03"),
        _src("https://www.nature.com/articles/demo-0001", "硫化物固体電解質のレビュー（架空）", "Nature Energy", "学術", "2024-09"),
        _src("https://www.sciencedirect.com/science/article/demo-0002", "界面抵抗に関する研究（架空）", "Journal of Power Sources", "学術", "2025-01"),
        _src("https://www.iec.ch/demo/standard", "二次電池の安全規格の動向（架空）", "IEC", "標準化団体・業界団体", "2025-06"),
        _src("https://prtimes.jp/main/html/rd/p/demo-0001.html", "架空化学、量産ラインの建設を発表（架空）", "架空化学", "当事者", "2026-04"),
        _src("https://prtimes.jp/main/html/rd/p/demo-0002.html", "東亜マテリアル、新工場を公表（架空）", "東亜マテリアル", "当事者", "2025-11"),
        _src("https://www.nikkei.com/article/demo-0001", "架空化学が量産ライン、27 年稼働へ（架空）", "日本経済新聞", "報道", "2026-04",
             origin_url="https://prtimes.jp/main/html/rd/p/demo-0001.html"),
        _src("https://www.nikkei.com/article/demo-0002", "固体電解質、海外勢が相次ぎ参入（架空）", "日本経済新聞", "報道", "2026-02"),
        _src("https://xtech.nikkei.com/atcl/demo-0003", "硫化物系の製造プロセスの課題（架空）", "日経クロステック", "専門誌", "2025-10"),
        _src("https://www.reuters.com/technology/demo-0004", "Huadong to expand electrolyte output (demo)", "Reuters", "報道", "2026-01"),
        _src("https://eetimes.itmedia.co.jp/ee/articles/demo-0005.html", "全固体電池の実用化時期（架空）", "EE Times Japan", "専門誌", "2025-08"),
        _src("https://www.fuji-keizai.co.jp/press/demo-0001.html", "次世代電池の市場調査の結果（架空）", "富士経済", "調査会社", "2025-07"),
        _src("https://www.kakuu-chem.example.co.jp/ir/plan2026.pdf", "中期経営計画（架空）", "架空化学", "当事者", "2026-05",
             llm_grade="A", llm_reason="企業の公式サイトに掲載された IR 資料"),
        _src("https://www.toa-materials.example.co.jp/tech/electrolyte.html", "固体電解質の技術紹介（架空）", "東亜マテリアル", "当事者",
             "2025-09", llm_grade="A", llm_reason="企業の公式サイトの技術資料"),
        _src("https://www.acme-devices.example.com/news/2026-pilot", "Pilot line announcement (demo)", "Acme Devices", "当事者",
             "2026-03", llm_grade="A", llm_reason="企業の公式サイトのニュースリリース"),
        _src("https://www.huadong-materials.example.cn/en/news/1", "Capacity expansion plan (demo)", "華東新材料", "当事者", "2026-01",
             llm_grade="A", llm_reason="企業の公式サイトのニュースリリース"),
        _src("https://www.hansung-elec.example.kr/ir/2025", "Annual report (demo)", "韓星電子", "当事者", "2026-03",
             llm_grade="A", llm_reason="企業の公式サイトの年次報告書"),
        _src("https://www.kakuu-u.example.ac.jp/research/news/1", "研究成果の解説（架空）", "架空大学", "大学・研究機関", "2025-12",
             llm_grade="B", llm_reason="大学の公式サイトの解説記事"),
        _src("https://www.battery-assoc.example.or.jp/stat/2025", "電池の生産統計（架空）", "電池工業会（架空）", "標準化団体・業界団体",
             "2026-02", llm_grade="A", llm_reason="業界団体が公表する統計"),
        _src("https://techmedia.example.com/solid-state-overview", "全固体電池の解説（架空）", "ある部品メーカー", "専門誌", "2025-05",
             llm_grade="A", llm_reason="当事者でない企業の解説だが、内容は詳しい"),
        _src("https://www.europa.eu/demo/battery-regulation", "電池規則の概要（架空）", "欧州委員会", "公的機関", "2025-02"),
        _src("https://www.semi.org/demo/materials-report", "材料市場の統計（架空）", "SEMI", "標準化団体・業界団体", "2025-10"),
        _src("https://www.acs.org/demo/paper-3", "被覆による耐湿性の改善（架空）", "ACS Energy Letters", "学術", "2025-04"),
        _src("https://www.bloomberg.co.jp/news/demo-0006", "電池材料への投資が拡大（架空）", "Bloomberg", "報道", "2026-06"),
        _src("https://www.nikkan.co.jp/articles/demo-0007", "ネクスト素材が資金調達（架空）", "日刊工業新聞", "報道", "2025-09"),
        _src("https://www.go.kr/demo/battery-policy", "二次電池の産業政策（架空）", "韓国政府", "公的機関", "2025-05"),
        _src("https://www.toa-materials.example.co.jp/products/solid-electrolyte", "固体電解質の製品ページ（架空）", "東亜マテリアル", "当事者",
             None, llm_grade="A", llm_reason="企業の公式サイトの製品ページ（発行日なし）", first_archived="2024-02-23"),
        # ここから下は、出典にならない例
        _src("https://ja.wikipedia.org/wiki/demo", "固体電解質（架空）", "Wikipedia", "専門誌"),
        _src("https://arxiv.org/abs/demo.00001", "新しい組成の報告（架空）", "arXiv", "学術"),
        _src("https://note.com/someone/n/demo", "全固体電池まとめ（架空）", "個人", "専門誌"),
        _src("https://qiita.com/someone/items/demo", "電池のしくみ（架空）", "個人", "専門誌"),
        _src("https://www.unknown-site.example.net/page", "発行日の分からない記事（架空）", "不明", "専門誌", None,
             llm_grade="B", llm_reason="発行元は媒体"),
    ]
    write_json(run.nonpatent / "source_candidates.json", {"candidates": cands})


def write_findings(run: Run) -> None:
    srcs = {s["url"]: s["id"] for s in read_json(run.nonpatent / "sources.json")["sources"]}
    ids = sorted(srcs.values())

    def pick(*ptype: str) -> list[str]:
        allowed = [s["id"] for s in read_json(run.nonpatent / "sources.json")["sources"] if s["publisher_type"] in ptype]
        return allowed[:2] or ids[:2]

    findings, missing = [], [("N3-2", "官公庁の統計、業界団体の統計、調査会社の公開資料、上場企業の決算資料"),
                             ("N6-2", "調査会社の公開資料、上場企業の有価証券報告書")]
    skip = {m[0] for m in missing}
    for item in N_ITEMS:
        if item in skip or item not in REQUIRED_N and item != "N4-4":
            continue
        kind = "event" if item == "N4-3" else ("outlook" if item.startswith("N7") else "definition" if item.startswith("N1") else "other")
        src = pick("当事者", "報道") if kind == "event" else (pick("公的機関", "学術") if item[1] in "127" else pick("当事者", "専門誌", "報道"))
        findings.append({"id": f"{item}-01", "item": item, "layer": "fact", "kind": kind, "sources": src, "confidence": "medium",
                         "as_of": "2026-10", "statement": f"（デモ）{N_ITEMS[item][0]}について、公開情報から確認できた内容をここに書く。"})
    undated = next(s["id"] for s in read_json(run.nonpatent / "sources.json")["sources"] if s.get("undated"))
    findings.append({"id": "N6-3-09", "item": "N6-3", "layer": "fact", "kind": "claim", "sources": [undated], "confidence": "low",
                     "as_of": "2026-11", "attributed": True,
                     "statement": "東亜マテリアルは、自社の製品ページで、固体電解質の耐湿性が従来品より高いとしている。"})
    findings.append({"id": "N5-1-02", "item": "N5-1", "layer": "interpretation", "kind": "other", "sources": pick("専門誌", "学術"),
                     "confidence": "medium", "as_of": "2026-10",
                     "statement": "（デモ）課題の重心は、イオン伝導度から界面抵抗と量産性に移っているとみられる。"})
    findings.append({"id": "N4-3-02", "item": "N4-3", "layer": "fact", "kind": "event", "sources": pick("当事者"), "confidence": "high",
                     "as_of": "2026-04", "attributed": True, "statement": "（デモ）架空化学は、量産ラインを 2027 年に稼働させるとしている。"})
    write_json(run.nonpatent / "findings.json", {
        "schema_version": 1, "findings": findings,
        "not_obtained": [{"item": i, "searched": s, "note": "基準を満たす出典が見つからなかった"} for i, s in missing]})
    write_json(run.nonpatent / "entities.json", {
        "schema_version": 1,
        "players": [{"name": p[0], "aliases": [p[1], p[2]], "layer": "材料", "region": p[3]} for p in PLAYERS],
        "terms": [{"term": "硫化物系固体電解質", "synonyms": ["硫化物固体電解質", "sulfide solid electrolyte"]}],
        "applications": APPS, "problems": PROBLEMS, "solutions": SOLUTIONS, "competition_axes": ["イオン伝導度", "量産能力", "コスト"]})
    hyps = [("H-01", "出願は増加が続いている", "Q2", ["P-01"], "件数が後期に増える"),
            ("H-02", "課題の重心はイオン伝導度から界面抵抗に移っている", "Q5", ["P-07"], "界面抵抗の構成比が後期に上がる"),
            ("H-03", "用途は車載に集まってきている", "Q3", ["P-07"], "車載用電池の構成比が後期に上がる"),
            ("H-04", "上位の寡占は崩れつつある", "Q6", ["P-04", "P-02"], "上位 3 社の割合が後期に下がり、新規参入が増える"),
            ("H-05", "海外勢が直近で存在感を増している", "Q4", ["P-03", "P-05"], "海外の出願人の割合が後期に上がる"),
            ("H-06", "上位の出願人は同じ課題で正面から競っている", "Q6", ["P-16"], "上位の出願人どうしの類似度が高い")]
    write_json(run.nonpatent / "hypotheses.json", {"schema_version": 1, "hypotheses": [
        {"id": i, "statement": s, "topic": t, "basis": ["N5-1-02"], "test": test, "expect": e, "verdict": None, "evidence": []}
        for i, s, t, test, e in hyps]})
    write_json(run.query / "query.json", {
        "schema_version": 1, "main": {"expr": "(硫化物 固体電解質) AND (電池)", "lines": [{"expr": "硫化物 固体電解質", "role": "中心概念"}]},
        "broaden": [{"expr": "(固体電解質) AND (硫黄 OR 硫化物)", "note": "構成語を広げる"}],
        "narrow": [{"expr": "(硫化物 固体電解質) AND (電池) AND (製造方法)", "note": "製造に限る"}],
        "anchors": ["架空化学", "東亜マテリアル", "Acme Devices"], "target_range": [300, 1500]})
    (run.query / "query_package.md").write_text("# 検索式（デモ）\n\n本命：(硫化物 固体電解質) AND (電池)\n", encoding="utf-8")


def write_verification(run: Run) -> dict:
    """照合の見本：割当を作り、担当の結果（1 件だけ「一部ずれ」）を書いて適用し、ずれた所見を直す。"""
    from . import verify
    plan = verify.plan(run)
    for g in plan["groups"]:
        assign = read_json(Path(g["assign"]))
        rows = [{"id": it["id"], "verdict": "partly" if it["id"] == "N4-3-02" else "supported",
                 "note": "（デモ）「稼働させる」ではなく「稼働を目指す」と書かれている" if it["id"] == "N4-3-02" else "",
                 "quote": "（デモ用の架空の引用）"} for it in assign["items"]]
        write_json(Path(g["result"]), {"group": g["name"], "fetch": {sid: {"ok": True, "page_date": None} for sid in assign["sources"]},
                                       "results": rows})
    result = verify.apply(run)
    verify.fix(run, "N4-3-02", "（デモ）架空化学は、量産ラインの 2027 年の稼働を目指すとしている。", note="（デモ）出典の言い方に合わせた")
    return result


def write_patent_side(run: Run, docs: list[dict], overview: bool = False) -> None:
    by_key = {doc_key(d["pub"]): d for d in docs}
    scr = read_jsonl(run.patent / "screening_sample.jsonl")
    write_json(run.patent / "screening.json", {"judgements": [
        {"doc_id": r["doc_id"], "relevant": "no" if by_key[r["doc_id"]]["noise"] else "yes", "reason": "（デモ）"} for r in scr]})

    def labs(names: list[str], prefix: str) -> list[dict]:
        return [{"name": n, "definition": f"{n}を主な{prefix}とする出願", "include": "（例）", "exclude": "（例）"} for n in names] \
            + [{"name": "その他", "definition": "上のどれにも当たらないもの"}]

    tax = {"schema_version": 1, "axes": {
        "problem": labs(PROBLEMS, "課題"), "solution": labs(SOLUTIONS, "解決手段"), "application": labs(APPS, "用途")}}
    if overview:
        for lab_ in tax["axes"]["problem"]:
            if lab_["name"] in PROBLEM_GROUP:
                lab_["group"] = PROBLEM_GROUP[lab_["name"]]
        tax["custom_axis"] = "工程"
        tax["axes"]["custom"] = [{"name": n, "definition": f"{n}の工程に関する出願", "include": "（例）", "exclude": "（例）"}
                                 for n in PROCESSES] + [{"name": "その他", "definition": "上のどれにも当たらないもの"}]
    write_json(run.patent / "taxonomy.json", tax)
    plan = sample(run, "labeling")
    for i in range(plan["batches"]):
        name = f"batch_{i + 1:03d}.jsonl"
        rows = read_jsonl(run.patent / "batches" / name)
        out = []
        for r in rows:
            d = by_key[r["doc_id"]]
            out.append({"doc_id": r["doc_id"], "relevant": "no" if d["noise"] else "yes", "problem": [d["problem"]],
                        "solution": [d["solution"]], "application": [d["application"]], "confidence": 0.8,
                        **({"custom": [_process(d)]} if overview else {})})
        write_jsonl(run.patent / "labels" / name, out)
    stats = read_json(run.patent / "corpus_stats.json")
    known = {p[0]: p for p in PLAYERS}
    write_json(run.patent / "applicant_profile.json", {"profiles": [
        {"applicant": a["applicant"], "type": known[a["applicant"]][4] if a["applicant"] in known else "企業",
         "country": known[a["applicant"]][3] if a["applicant"] in known else "JP", "basis": "（デモ）公式サイトで確認"}
        for a in stats["top_applicants"]]})


def _rows(run: Run, tid: str) -> list[dict]:
    path = run.patent / "tables" / f"{tid}.csv"
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def write_patent_findings(run: Run) -> None:
    """表の数値だけを使って観察を書く（qa check P3 が表と照合する）。"""
    m = read_json(run.patent / "analysis_manifest.json")
    t01, t03, t04 = _rows(run, "T-P01"), _rows(run, "T-P03"), _rows(run, "T-P04")
    peak = max((r for r in t01 if r["未公開分を含む"] == "False"), key=lambda r: int(r["件数"]))
    obs = {
        "P-01": f"件数が最も多いのは {peak['年']} 年の {peak['件数']} 件である。",
        "P-03": f"件数が最も多い出願人は{t03[0]['出願人']}で {t03[0]['件数']} 件、割合は {t03[0]['割合(%)']}% である。",
        "P-04": f"上位 3 社の割合は、{t04[1]['期間']} 年の {t04[1]['上位3社の割合(%)']}% から {t04[-1]['期間']} 年の {t04[-1]['上位3社の割合(%)']}% に変わった。",
    }
    p7 = {r["ラベル"]: r for r in _rows(run, "T-P07-problem")}
    if p7:
        r = p7["界面抵抗の低減"]
        obs["P-07"] = f"課題「界面抵抗の低減」の構成比は、前期の {r['前期の構成比(%)']}% から後期の {r['後期の構成比(%)']}% に上がった。"
    findings = []
    for pid, item in m["analyses"].items():
        if not item["run"]:
            continue
        ev = [item["tables"][0]["id"]] + [f["id"] for f in item["figures"][:1]]
        findings.append({"id": f"PF-{pid[2:]}-01", "analysis": pid, "evidence": ev,
                         "observation": obs.get(pid, f"（デモ）{item['name']}の結果は表のとおりである。"),
                         "interpretation": "（デモ）ここに解釈を書く。", "caveat": item["note"] or "（デモ）留意点"})
    write_json(run.patent / "patent_findings.json", {"schema_version": 1, "findings": findings})
    hyp = read_json(run.nonpatent / "hypotheses.json")
    table_of = {"P-01": "T-P01", "P-02": "T-P02", "P-03": "T-P03", "P-04": "T-P04", "P-05": "T-P05-country",
                "P-07": "T-P07-problem", "P-16": "T-P16"}
    for h in hyp["hypotheses"]:
        h["verdict"], h["evidence"] = "支持", [table_of[t] for t in h["test"]]
    hyp["hypotheses"][5]["verdict"] = "判定不能"
    write_json(run.nonpatent / "hypotheses.json", hyp)


def write_integration(run: Run) -> None:
    t03 = _rows(run, "T-P03")
    write_json(run.integrated / "integration.json", {
        "schema_version": 1,
        "X-1": {"verdict": "成長", "confidence": "中", "reasoning": "（デモ）出願と参入がともに増えている。", "evidence": ["T-P01", "T-P02"]},
        "X-2": {"players": [{"name": r["出願人"], "web": True, "patent": True, "class": "本命"} for r in t03[:5]], "notes": "（デモ）"},
        "X-3": {"items": [{"label": p, "nonpatent": "大", "patent": "大", "class": "一致", "reading": "（デモ）"} for p in PROBLEMS[:3]]},
        "X-4": {"items": [{"label": a, "nonpatent": "大", "patent": "大", "class": "一致", "reading": "（デモ）"} for a in APPS[:2]]},
        "X-5": {"results": [{"id": f"H-0{i}", "verdict": "支持"} for i in range(1, 6)] + [{"id": "H-06", "verdict": "判定不能"}]},
        "X-6": {"intensity": {"class": "挑戦者が現れている", "concentration": "高", "entry": "多", "confidence": "低",
                              "basis": ["T-P04", "T-P02"], "note": "公表されたシェアが未取得のため、根拠は特許だけ"},
                "success_factors": [{"factor": "量産能力", "nonpatent": True, "patent": True, "evidence": ["T-P09-solution"]}],
                "positions": [{"applicant": r["出願人"], "class": r["位置づけ"] or "—", "note": "（デモ）"} for r in t03[:6]],
                "room": "（デモ）被覆層と製造装置の組み合わせは出願が少ない。"},
        "X-7": {"answer": "（デモ）探索テーマとして取り上げる価値はあるが、量産性の見通しを先に確かめる。",
                "preconditions": [{"condition": "主要な用途で量産採用が始まっている", "status": "一部", "evidence": ["S-001"]},
                                  {"condition": "中心的な技術課題に解決の見通しがある", "status": "未確認", "evidence": []},
                                  {"condition": "上位出願人が押さえていない領域がある", "status": "確認できた", "evidence": ["T-P08"]}],
                "opportunities": ["（デモ）手薄な領域"], "threats": ["（デモ）海外勢の参入"],
                "next_steps": [{"option": "特定の課題・領域の深掘り", "what_we_learn": "（デモ）", "go_if": "（デモ）", "stop_if": "（デモ）"},
                               {"option": "有識者への聞き取り", "what_we_learn": "（デモ）", "go_if": "（デモ）", "stop_if": "（デモ）"}],
                "open_questions": ["（デモ）市場規模"]}})


def _overview_blocks(run: Run, m: dict, fig, p) -> dict[str, list[dict]]:
    """俯瞰版の本文：特許分析を 5 つの問いの連鎖（主図＋補助の図）で書く。数値は集計表から取る。"""
    T = lambda tid: _rows(run, tid)                                           # noqa: E731
    per, feat = m["period"], m["period"]["recent_feature_from"]
    t01 = [r for r in T("T-P01") if r["未公開分を含む"] == "False"]
    t02 = [r for r in T("T-P02") if r["未公開分を含む"] == "False"]
    t17, t07p, t07s, t07a = T("T-P17"), T("T-P07-problem"), T("T-P07-solution"), T("T-P07-application")
    t18p, t18s, t18c, t18x, t18cp = (T(f"T-P18-{k}") for k in ("problem", "solution", "custom", "cross", "custom-problem"))
    t19, t20h, t21, t21r, t22, t22r = T("T-P19"), T("T-P20-hhi"), T("T-P21"), T("T-P21-recent"), T("T-P22"), T("T-P22-rank")
    t23p, t23c, t24, t25 = T("T-P23-problem"), T("T-P23-custom"), T("T-P24"), T("T-P25")
    t03, t04, t05t, t05c, t06 = T("T-P03"), T("T-P04"), T("T-P05-type"), T("T-P05-country"), T("T-P06")
    t09p, t09s, t15, t16 = T("T-P09-problem"), T("T-P09-solution"), T("T-P15-applicants"), T("T-P16")
    fnum = lambda r, k: float(r[k] or 0)                                      # noqa: E731

    def share17(i: int, typ: str) -> str:
        w = list(dict.fromkeys(r["区間"] for r in t17))[i]
        return next(r["構成比(%)"] for r in t17 if r["区間"] == w and r["種類"] == typ)

    w17 = list(dict.fromkeys(r["区間"] for r in t17))
    up7 = lambda t: max((r for r in t if r["ラベル"] != "その他"), key=lambda r: fnum(r, "増減(pt)"))   # noqa: E731
    focus = max((r for r in t20h if int(r["件数"]) >= 20), key=lambda r: fnum(r, "構成比の増減(pt)"))
    big19 = max(t19, key=lambda r: int(r["件数"]))
    hot19 = max((r for r in t19 if int(r["件数"]) >= 8), key=lambda r: fnum(r, "直近比率(%)"))
    leader, gainer = t22[0], max(t22, key=lambda r: fnum(r, "増減(pt)"))
    g23 = [r for r in t23p if r["出願人"] == gainer["出願人"]]
    g_hi, g_lo = max(g23, key=lambda r: fnum(r, "特化係数")), min(g23, key=lambda r: fnum(r, "特化係数"))
    rank_g = next((r for r in t22r if r["出願人"] == gainer["出願人"]), None)
    rank_cols = [k for k in (t22r[0] if t22r else {}) if k != "出願人"]
    seq = [(k, rank_g[k]) for k in rank_cols if rank_g and rank_g[k]]
    top_of = lambda t, who: max((r for r in t if r["出願人"] == who and r["ラベル"] != "その他"), key=lambda r: fnum(r, "構成比(%)"))  # noqa: E731
    l23c = max((r for r in t23c if r["出願人"] == leader["出願人"]), key=lambda r: fnum(r, "特化係数"))
    cc = max((r for r in t05c if r["期間"] == "後期" and r["国"] not in ("不明", "その他")), key=lambda r: fnum(r, "割合(%)"))
    ent = lambda per_: next(r["割合(%)"] for r in t05t if r["期間"] == per_ and r["種別"] == "企業")  # noqa: E731
    open_x = [r for r in t18x if r["区分"] == "参入余地"]
    held_x = [r for r in t18x if r["区分"] == "先行者の牙城"]
    open_cp = [r for r in t18cp if r["区分"] == "参入余地"]
    up25, dn25, big25 = max(t25, key=lambda r: fnum(r, "増減(pt)")), min(t25, key=lambda r: fnum(r, "増減(pt)")), t25[0]
    cit = [fnum(r, "被引用（年次補正）") for r in t24]
    hi21 = max(t21, key=lambda r: fnum(r, "増減(pt)"))
    last02 = t02[-1]
    fp = focus["課題"]
    foc19 = max((r for r in t19 if r["課題"] == fp and int(r["件数"]) >= 8), key=lambda r: fnum(r, "直近比率(%)"))
    note = f"母集団 {m['population']['families']} 件、{per['from']}〜{per['to']} 年"

    def step(no, question, claim, main, paras, supports, nxt=""):
        return {"type": "step", "no": no, "question": question, "title": claim, "main": main, "note": note, "paras": paras,
                "supports": [{"id": i, "role": r, "text": t} for i, r, t in supports], "next": nxt}

    s1 = step(1, "どの段階にあるか", "出願は増え続け、競争の焦点は性能から量産性へ移り始めている（デモ）", "F-P01",
              [p(f"出願は {t01[0]['年']} 年の {t01[0]['件数']} 件から {t01[-1]['年']} 年の {t01[-1]['件数']} 件に増えた [T-P01]。"),
               p("（デモ）技術の骨格が固まり、作り方の競争に入りつつあるとみられる [T-P17]。", "interpretation")],
              [("F-P02b", "裏づけ", f"出願人の数も {t02[0]['出願人数']} から {last02['出願人数']} に増え、参入が続いている [T-P02]。"),
               ("F-P17", "内訳", f"課題のうち「性能」の比率は {w17[0]} 年の {share17(0, '性能')}% から {w17[-1]} 年の {share17(-1, '性能')}% に下がり、"
                                 f"「量産性」は {share17(0, '量産性')}% から {share17(-1, '量産性')}% に上がった [T-P17]。"),
               ("F-P02a", "裏づけ", f"{last02['年']} 年に出願した {last02['出願人数']} 者のうち、{last02['新規参入']} 者が新規参入だった [T-P02]。"),
               ("F-P05-type", "裏づけ", f"企業が占める割合は、前期が {ent('前期')}%、後期が {ent('後期')}% である [T-P05-type]。")],
              "では、いま出願が寄っているのは、どの課題か。")
    s2 = step(2, "いま、どの課題に出願が寄っているか",
              f"出願は「{t18p[0]['領域']}」などに寄り、「{t18p[-1]['領域']}」は一巡した（デモ）", "F-P18-problem",
              [p(f"{feat} 年以降の出願が占める割合は、「{t18p[0]['領域']}」が {t18p[0]['直近比率(%)']}%、「{t18p[-1]['領域']}」が {t18p[-1]['直近比率(%)']}% である [T-P18-problem]。"),
               p(f"（デモ）なかでも「{fp}」は、規模と伸びの両方で中心にあるとみられる [T-P20-hhi]。", "interpretation")],
              [("F-P07-problem", "裏づけ", f"前期と後期の構成比で見ても、「{up7(t07p)['ラベル']}」が {up7(t07p)['前期の構成比(%)']}% から {up7(t07p)['後期の構成比(%)']}% に伸びた [T-P07-problem]。"),
               ("F-P18-solution", "内訳", f"解決手段では「{t18s[0]['領域']}」が最も直近に寄っている（{t18s[0]['直近比率(%)']}%）[T-P18-solution]。"),
               ("F-P18-custom", "内訳", f"工程では「{t18c[0]['領域']}」が最も直近に寄っている（{t18c[0]['直近比率(%)']}%）[T-P18-custom]。"),
               ("F-P25-slope", "裏づけ", f"工程の構成比は、「{dn25['工程']}」が {dn25['それ以前の構成比(%)']}% から {dn25['直近の構成比(%)']}% に下がり、"
                                       f"「{up25['工程']}」が {up25['それ以前の構成比(%)']}% から {up25['直近の構成比(%)']}% に上がった [T-P25]。"),
               ("F-P07-solution", "内訳", f"解決手段の構成比は、「{up7(t07s)['ラベル']}」が {up7(t07s)['前期の構成比(%)']}% から {up7(t07s)['後期の構成比(%)']}% に伸びた [T-P07-solution]。")],
              f"その「{fp}」は、どう解かれようとしているか。")
    s3 = step(3, "その課題は、どう解かれようとしているか",
              f"「{fp}」の解き方はまだ固まっておらず、「{foc19['解決手段']}」が直近に寄っている（デモ）", "F-P19",
              [p(f"件数が最も多い組み合わせは「{big19['課題']} × {big19['解決手段']}」の {big19['件数']} 件で、直近比率が最も高いのは"
                 f"「{hot19['課題']} × {hot19['解決手段']}」の {hot19['直近比率(%)']}% である [T-P19]。"),
               p(f"「{fp}」の解決手段の集中度は {focus['集中度（前期）']} から {focus['集中度（後期）']} に変わった [T-P20-hhi]。"),
               p("（デモ）方式の競争が続いており、後から入っても解き方で差を付けられる余地があるとみられる [T-P20-hhi]。", "interpretation")],
              [("F-P20-focus", "内訳", f"「{fp}」だけを取り出すと、首位の解決手段は前期が{focus['前期の首位']}（{focus['前期の首位の割合(%)']}%）、"
                                       f"後期が{focus['後期の首位']}（{focus['後期の首位の割合(%)']}%）である [T-P20-hhi]。"),
               ("F-P21-recent", "内訳", f"{feat} 年以降に限ると、最も伸びた組み合わせは「{t21r[0]['課題']} × {t21r[0]['解決手段']}」（{t21r[0]['増減(pt)']}pt、{t21r[0]['直近の件数']} 件）である [T-P21-recent]。"),
               ("F-P21", "裏づけ", f"前期から後期に最も増えた組み合わせは「{hi21['課題']} × {hi21['解決手段']}」（{hi21['増減(pt)']}pt）である [T-P21]。"),
               ("F-P20", "留意", "ほかの課題では事情が違う。" + "、".join(f"「{r['課題']}」は{r['読み']}" for r in t20h if r["課題"] != fp and r["読み"]) + " [T-P20-hhi]。")],
              "この領域を、誰が押さえているか。")
    s4 = step(4, "その領域を、誰が押さえているか",
              f"首位の{leader['出願人']}は割合を落とし、{gainer['出願人']}が追い上げている（デモ）", "F-P22",
              [p(f"{leader['出願人']}は全期間で {leader['全期間の割合(%)']}% を占めるが、直近の割合の増減は {leader['増減(pt)']}pt である [T-P22]。"
                 f"{gainer['出願人']}は {gainer['増減(pt)']}pt で、最も割合を伸ばした [T-P22]。"),
               p(f"（デモ）{gainer['出願人']}は、伸びている課題に絞って出願を集めているとみられる [T-P23-problem]。", "interpretation")],
              [("F-P04", "裏づけ", f"上位 3 社が出願に占める割合は、{t04[1]['期間']} 年の {t04[1]['上位3社の割合(%)']}% から {t04[-1]['期間']} 年の {t04[-1]['上位3社の割合(%)']}% に変わった [T-P04]。"),
               ("F-P22-rank", "裏づけ", (f"{gainer['出願人']}の順位は、{seq[0][0]} 年の {seq[0][1]} 位から {seq[-1][0]} 年の {seq[-1][1]} 位に変わった [T-P22-rank]。"
                                       if seq else "（デモ）順位の入れ替わりは表のとおりである [T-P22-rank]。")),
               ("F-P23-problem", "内訳", f"{gainer['出願人']}の特化係数は「{g_hi['ラベル']}」が {g_hi['特化係数']}、「{g_lo['ラベル']}」が {g_lo['特化係数']} である [T-P23-problem]。"),
               ("F-P09-problem", "内訳", f"{gainer['出願人']}の出願の {top_of(t09p, gainer['出願人'])['構成比(%)']}% は「{top_of(t09p, gainer['出願人'])['ラベル']}」である [T-P09-problem]。"),
               ("F-P09-solution", "内訳", f"{leader['出願人']}の出願の {top_of(t09s, leader['出願人'])['構成比(%)']}% は「{top_of(t09s, leader['出願人'])['ラベル']}」である [T-P09-solution]。"),
               ("F-P16", "内訳", f"課題と解決手段の構成が最も近いのは、{t16[0]['出願人A']}と{t16[0]['出願人B']}（類似度 {t16[0]['類似度']}）である [T-P16]。"),
               ("F-P23-custom", "内訳", f"{leader['出願人']}は、工程では「{l23c['ラベル']}」に厚い（特化係数 {l23c['特化係数']}）[T-P23-custom]。"),
               ("F-P15", "留意", f"存続中の件数が最も多いのは{t15[0]['出願人']}で、全 {t15[0]['全件数']} 件のうち {t15[0]['存続中の件数']} 件である [T-P15-applicants]。"),
               ("F-P24", "留意", f"上位の出願人の被引用数（同じ年の平均＝1.0）は {min(cit)}〜{max(cit)} の範囲にあり、件数の多い出願人が質でも抜けているとは言えない [T-P24]。")],
              "では、伸びていて、まだ誰も押さえていない領域はどこか。")
    s5 = step(5, "伸びていて、まだ押さえられていない領域はどこか",
              f"直近に寄っていて上位に固まっていない領域は {len(open_x)} つあり、筆頭は「{open_x[0]['領域']}」である（デモ）", "F-P18-cross",
              [p(f"「{open_x[0]['領域']}」は、出願の {open_x[0]['直近比率(%)']}% が {feat} 年以降で、上位 3 社の割合は {open_x[0]['上位3社の割合(%)']}% にとどまる [T-P18-cross]。"
                 + (f"一方、「{held_x[0]['領域']}」は直近比率が {held_x[0]['直近比率(%)']}% と高いが、上位 3 社が {held_x[0]['上位3社の割合(%)']}% を占める [T-P18-cross]。" if held_x else "")),
               p("（デモ）前者は参入の余地がある領域、後者は先行者と正面から競うことになる領域と読める [T-P18-cross]。手薄な領域が未着手なのか価値が無いのかは、特許だけでは区別できない。", "interpretation")],
              [("F-P18-custom-problem", "内訳", (f"工程で見ると、「{open_cp[0]['領域']}」が直近に寄っていて分散している（直近比率 {open_cp[0]['直近比率(%)']}%、上位 3 社 {open_cp[0]['上位3社の割合(%)']}%）[T-P18-custom-problem]。"
                                                 if open_cp else "（デモ）工程 × 課題では、参入余地に当たる領域は無い [T-P18-custom-problem]。")),
               ("F-P25-mekko", "裏づけ", f"件数が最も多い工程は「{big25['工程']}」（{big25['構成比(%)']}%）で、直近に最も伸びたのは「{up25['工程']}」（{up25['増減(pt)']}pt）である [T-P25]。"),
               ("T-P21-themes", "内訳", "（デモ）伸びの上位を、誰が動かしているかで見る [T-P21-themes]。")])
    q4 = [*fig("F-P03", "上位の出願人と、直近の件数"),
          p(f"件数が最も多い出願人は{t03[0]['出願人']}で {t03[0]['件数']} 件である [T-P03]。"),
          *fig("F-P05-country", "出願人の国籍の構成"),
          p(f"後期の出願人の国籍は、{cc['国']} が {cc['割合(%)']}% である [T-P05-country]。"),
          *fig("F-P06", "公開国の分布"), p(f"公開国は {t06[0]['国']} が最も多く、{t06[0]['割合(%)']}% である [T-P06]。")]
    q3 = [*fig("F-P07-application", "用途の構成比（前期と後期）"),
          p(f"用途の構成比は、「{up7(t07a)['ラベル']}」が {up7(t07a)['前期の構成比(%)']}% から {up7(t07a)['後期の構成比(%)']}% に伸びた [T-P07-application]。")]
    return {"Q2": [s1], "Q3": q3, "Q4": q4, "Q5": [s2, s3], "Q6": [s4, s5]}


def write_report(run: Run, overview: bool = False) -> None:
    m = read_json(run.patent / "analysis_manifest.json")
    src = read_json(run.nonpatent / "sources.json")["sources"]
    undated_id = next(s["id"] for s in src if s.get("undated"))
    a_ids = [s["id"] for s in src if s["grade"] == "A" and not s.get("undated")]
    b_ids = [s["id"] for s in src if s["grade"] == "B" and not s.get("undated")]
    figs = {f["id"] for i in m["analyses"].values() for f in i["figures"]}
    t01, t03, t04 = _rows(run, "T-P01"), _rows(run, "T-P03"), _rows(run, "T-P04")
    peak = max((r for r in t01 if r["未公開分を含む"] == "False"), key=lambda r: int(r["件数"]))
    pop = m["population"]

    def fig(fid: str, title: str) -> list[dict]:
        return [{"type": "figure", "id": fid, "title": title, "note": f"母集団 {pop['families']} 件、{m['period']['from']}〜{m['period']['to']} 年、単位は{pop['unit']}"}] if fid in figs else []

    def p(text: str, layer: str = "fact") -> dict:
        return {"type": "p", "text": text, "layer": layer}

    plan = [
        ("Q1", "硫化物系は高いイオン伝導度が強みで、液系電解質の代替を狙う材料である（デモ）",
         [p(f"（デモ）硫化物系固体電解質は、全固体電池の中核となる材料である [{a_ids[0]}]。液系と比べた強みと弱みをここに書く [{a_ids[1]}]。")]),
        ("Q2", f"出願は増加が続き、{peak['年']} 年に {peak['件数']} 件に達した（デモ）",
         [p(f"（デモ）政策と需要の両面から開発が後押しされている [{a_ids[0]}]。"),
          *fig("F-P01", f"出願は {peak['年']} 年まで増え続けた"),
          p(f"件数が最も多いのは {peak['年']} 年の {peak['件数']} 件である [T-P01]。"), *fig("F-P02b", "出願人数と件数がともに増える成長期の軌跡"),
          {"type": "box", "text": "（デモ）製品化の事例と出願の勢いは、どちらも成長期を示している [T-P02]。"}]),
        ("Q3", "用途は車載用に集まってきている（デモ）",
         [p(f"（デモ）車載用での採用計画が相次いで公表されている [{b_ids[0]}]。市場規模は、基準を満たす情報を取得できなかった。"),
          *fig("F-P07-application", "用途の構成比は車載用が後期に伸びた")]),
        ("Q4", f"件数では{t03[0]['出願人']}が首位で、海外勢が直近に伸びている（デモ）",
         [p(f"（デモ）架空化学は量産ラインを 2027 年に稼働させるとしている [{a_ids[2]}]。"),
          p(f"（デモ）東亜マテリアルは、製品ページで固体電解質の耐湿性が高いとしている [{undated_id}]。"),
          *fig("F-P03", "上位の出願人と、直近の件数"),
          p(f"件数が最も多い出願人は{t03[0]['出願人']}で {t03[0]['件数']} 件である [T-P03]。"),
          {"type": "table", "id": "T-P03", "title": "出願人ランキング（上位 5 社）", "limit": 5,
           "columns": ["順位", "出願人", "件数", "割合(%)", "直近の件数", "位置づけ"]},
          *fig("F-P05-country", "出願人の国籍は海外の割合が後期に増えた")]),
        ("Q5", "課題の重心は、イオン伝導度から界面抵抗と量産性に移った（デモ）",
         [p(f"（デモ）業界では、界面抵抗と量産性が主な課題として語られている [{b_ids[1]}]。"), *fig("F-P07-problem", "課題の構成比（前期と後期）"),
          *fig("F-P08", "課題 × 解決手段：激戦の領域と手薄な領域"),
          {"type": "box", "text": "（デモ）語られている課題と、出願が向かっている課題は一致している [T-P07-problem]。"}]),
        ("Q6", "上位への集中は緩み、挑戦者が現れている（デモ）",
         [p("（デモ）公表された市場シェアは、基準を満たす情報を取得できなかった。以下は特許の集計だけに基づく。"),
          *fig("F-P04", "上位 3 社が出願に占める割合は下がってきた"),
          p(f"上位 3 社が出願に占める割合は、全期間で {t04[0]['上位3社の割合(%)']}% である [T-P04]。"),
          *fig("F-P16", "上位の出願人どうしの重なり"),
          p("（デモ）量産能力が勝敗を分ける要因になる可能性がある（確度：中）。", "implication")]),
        ("Q7", "2030 年前後の量産開始が計画されており、界面と量産の解決が分岐点になる（デモ）",
         [p(f"（デモ）政府のロードマップは、2030 年前後の本格的な量産を目標にしている [{a_ids[1]}]。"),
          {"type": "table", "id": "T-P10-labels", "title": "直近に増えたラベル（上位 5 件）", "limit": 5},
          {"type": "list", "items": ["（デモ）見張るべき出来事 1：量産ラインの稼働", "（デモ）見張るべき出来事 2：安全規格の改定"]}]),
        ("Q8", "探索テーマとして取り上げる価値はあるが、量産性の見通しを先に確かめる（デモ）",
         [p("（デモ）判断の前提条件のうち、確認できたのは 1 つ、一部が 1 つ、未確認が 1 つである。", "interpretation"),
          {"type": "list", "items": ["（デモ）次の一手 1：界面抵抗の領域の深掘り", "（デモ）次の一手 2：有識者への聞き取り"]}]),
    ]
    if overview:        # 特許の図は、問いの連鎖（ステップ）に組み直す。非特許の段落と囲みは、そのまま前に置く
        story = _overview_blocks(run, m, fig, p)
        plan = [(q, title, [b for b in blocks if b["type"] not in ("figure", "table") and "[T-P" not in b.get("text", "")
                            and "[F-P" not in b.get("text", "")] + story.get(q, []) if q in story else blocks)
                for q, title, blocks in plan]
    chapters = [{"no": i + 1, "q": q, "title": title, "answer": "（デモ）この章の答えを 2〜3 行で書く。", "blocks": blocks,
                 "caveat": "（デモ）架空のデータに基づく。"} for i, (q, title, blocks) in enumerate(plan)]
    write_json(run.report / "report.json", {
        "schema_version": 1, "meta": {"theme": THEME, "date": "2026-11-24", "author": "知財部門（デモ）"},
        "summary": {
            "question": "硫化物系固体電解質は、いま探索テーマとして取り組む価値があるか",
            "answer": [{"text": "（デモ）取り組む価値はある。ただし量産性の見通しを先に確かめる。", "evidence": []},
                       {"text": "（デモ）出願と参入は増加が続き、課題の重心は界面抵抗と量産性に移っている。", "evidence": []},
                       {"text": "（デモ）上位への集中は緩んでおり、後発にも余地がある。", "evidence": []}],
            "pillars": [{"text": f"出願は {peak['年']} 年に {peak['件数']} 件まで増えた。", "evidence": ["T-P01"]},
                        {"text": "（デモ）主要な企業が量産計画を公表している。", "evidence": [a_ids[2], b_ids[2]]},
                        {"text": f"上位 3 社が出願に占める割合は {t04[0]['上位3社の割合(%)']}% である。", "evidence": ["T-P04"]}],
            "stage": {"text": "成長期（確度：中）。", "evidence": ["T-P01", "T-P02"]},
            "competition": {"text": "挑戦者が現れている（確度：低。公表されたシェアは未取得）。", "evidence": ["T-P04", "T-P02"]},
            "next_steps": ["（デモ）界面抵抗の領域の深掘り", "（デモ）有識者への聞き取り"],
            "confidence": [f"出典 {len(src)} 件（A {len(a_ids)}、B {len(b_ids)}）。特許 {pop['families']} 件。",
                           "市場規模とシェアは、基準を満たす出典が無く未取得。"]},
        "chapters": chapters,
        "appendix": {"A": [p("（デモ）調査の方法をここに書く。")], "G": [p("（デモ）この資料は架空のデータで作ったデモである。")]}})


def build(run_dir: str | Path, patentsight: bool = True, pdf: bool = True, profile: str | None = None) -> dict:
    """デモを最初から最後まで通す。各フェーズの検査結果を返す。profile を指定しなければ設定の既定を使う。"""
    run = Run(run_dir)
    run.ensure()
    prof = load_profile(profile or load_settings().get("default_profile") or "simple")
    rng = random.Random(7)
    docs = _patents(rng)
    out: dict = {"run": str(run.dir)}
    write_nonpatent(run, prof["id"])
    out["P0"] = run_check(run, "P0")
    out["sources"] = grade_candidates(run)
    write_findings(run)
    out["verify"] = write_verification(run)
    out["P1"] = run_check(run, "P1")
    render_brief(run)
    out["P2"] = run_check(run, "P2")
    write_lists(run, docs, patentsight)
    out["ingest"] = ingest(run)
    sample(run, "screening")
    sample(run, "taxonomy")
    overview = prof["report"]["storyline"]
    write_patent_side(run, docs, overview)
    out["manifest"] = analyze(run, profile=prof["id"])
    write_patent_findings(run)
    out["P3"] = run_check(run, "P3")
    write_integration(run)
    out["P4"] = run_check(run, "P4")
    write_report(run, overview)
    out["render"] = render(run, pdf=pdf, profile=prof["id"])
    out["P5"] = run_check(run, "P5")
    return out
