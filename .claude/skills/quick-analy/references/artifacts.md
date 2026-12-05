# 成果物の形

エージェントが書くファイルの形をまとめる。`qa check` はこの形と照合する。ここに無い項目を足してもよい。
実物の見本が欲しいときは `uv run qa demo` を実行すると、`runs/demo/` に全ファイルがそろう（架空のデータ）。

## 目次

- P0：brief.json
- P1：_work/<担当名>.json、source_candidates.json、findings.json（照合の記録を含む）、entities.json、hypotheses.json
- P2：query.json
- H2：search_log.yaml（担当者が書く）
- P3：screening.json、applicant_profile.json、taxonomy.json、labels/batch_NNN.jsonl、patent_findings.json
- P4：integration.json
- P5：report.json
- ラベル付けの指示（サブエージェントに渡す文面）

## P0：`00_request/brief.json`

```json
{
  "schema_version": 1,
  "theme": "テーマ（技術名）",
  "interpretation": "採用した解釈（何を含み、何を含まないか）",
  "requester_type": "研究開発｜事業部｜経営企画｜経営層｜不明",
  "readers": "誰が読むか",
  "background": "依頼の背景",
  "decision": "依頼者が判断したいこと",
  "core_question": "中心となる問い（1 文）",
  "sub_questions": ["副次的な問い"],
  "focus": ["Q5", "Q6", "Q7"],
  "relation": "手掛けている｜周辺技術を持つ｜新規｜不明",
  "own_company": null,
  "profile": null,
  "scope": {"period": [2010, 2026], "regions": [], "applications": [], "exclude": []},
  "assumptions": ["依頼文から読み取れずに置いた前提"],
  "source_options": {"preprint_as_source": false}
}
```

`profile` は、レポートの構成（`uv run qa profiles` の ID。`simple`＝簡易版、`overview`＝俯瞰版）。null なら設定の既定を使う。

`own_company` は、担当者が自社の位置を書いてほしいと言ったときだけ社名を入れる。`preprint_as_source` は、査読前論文が主な発表の場になっている分野のときだけ true にする。

## P1：`10_nonpatent/source_candidates.json`

並行で調べるときは、担当が `10_nonpatent/_work/<担当名>.json` に書いたものを `qa merge` がまとめて、このファイルを作る（担当のファイルの形は [research_brief.md](research_brief.md) の「出力」）。担当を分けずに調べるときは、読んで使えそうなページを、その場で自分で足していく。等級は `qa sources`（`qa merge` の中でも動く）が付ける。

```json
{"candidates": [
  {"url": "https://…", "title": "題名", "publisher": "発信者の名前",
   "publisher_type": "当事者",
   "published": "2026-05", "accessed": "2026-11-24", "excerpt": "根拠にする部分の抜粋（200 字まで）",
   "origin_url": null, "llm_grade": "A", "llm_reason": "企業の公式サイトのプレスリリース"}
]}
```

- `publisher_type` は次のどれか：`当事者`、`公的機関`、`標準化団体・業界団体`、`学術`、`報道`、`専門誌`、`調査会社`、`大学・研究機関`。「当事者」は、その情報の主体である企業や機関が自分で出したもの。
- `published` が分からないページは、原則として出典にならない（手がかりに回る）。**例外：発信者の種別が「当事者」で、その当事者自身の公式サイトのページ**は、`published: null` のまま「掲載日不明」の出典になる。この場合の最古の保存日（`first_archived`）は、`qa wayback` が Wayback Machine に聞いて記録するので、書かなくてよい。
- `origin_url`：報道や転載のとき、元になった発表（プレスリリースなど）の URL。元の発表も候補に入れておく。同じ発表を元にする出典は、独立した出典として数えられない。
- `llm_grade` と `llm_reason`：一覧（`config/source_policy.yaml`）に無いサイトのときに必要。A は当事者・公的機関・標準化団体・業界団体・学術に限る。当事者でない企業の解説記事、発信者がはっきりしないサイトは C にする。独自ドメインでも、体裁が個人のブログや投稿型のサービスなら C にする。

## P1：`10_nonpatent/findings.json`

```json
{"schema_version": 1,
 "findings": [
  {"id": "N5-1-01", "item": "N5-1", "statement": "所見の文（1〜2 文）", "layer": "fact", "kind": "other",
   "sources": ["S-012", "S-020"], "confidence": "high", "as_of": "2026-10"},
  {"id": "N3-2-01", "item": "N3-2", "statement": "世界市場は 2025 年に X 億ドルと推計されている。",
   "layer": "fact", "kind": "number",
   "basis": {"who": "推計した主体", "when": "2025", "scope": "対象範囲（地域、製品の範囲）"},
   "sources": ["S-031"], "confidence": "medium", "as_of": "2025"},
  {"id": "N4-3-01", "item": "N4-3", "statement": "A 社は 2026 年 4 月、量産ラインの建設を発表した。同社は世界初としている。",
   "layer": "fact", "kind": "event", "attributed": true, "sources": ["S-007"], "confidence": "high", "as_of": "2026-04"}
 ],
 "not_obtained": [
  {"item": "N6-2", "searched": "調査会社の公開資料、上場企業の有価証券報告書、公正取引委員会の審査結果", "note": ""}
 ]}
```

- `item` は N1-1〜N7-3（仕様書 2.4）。`id` は `<item>-<連番>`。
- `layer`：`fact`（出典が直接支える）か `interpretation`（複数の事実からの読み）。
- `kind`：`definition`、`number`、`event`、`outlook`、`claim`、`other`。`claim` は当事者の主張（「同社は〜としている」）。掲載日不明の出典を引く所見は、必ず `claim` にして `attributed: true` を付ける。
- 1 項目に所見は 1〜4 件。重点論点の項目は厚くする。
- `not_obtained` の `note` が「一部のみ未取得（所見はある）」のものは、所見はあるが一部が取れなかった項目。
- 照合の結果は、`qa verify apply` が所見ごとの `verify` に書く（自分では書かない）。

```json
"verify": {"verdict": "partly", "note": "V2：「最大 4 倍」は純正品との比較で、PPS との比較ではない",
           "checked": ["S-027"], "date": "2026-11-24", "fixed": true, "fix_note": "比較の相手を出典に合わせた",
           "previous": "直す前の文"}
```

`verdict` は `supported`（本文にある）、`partly`（一部ずれ）、`unsupported`（不支持）、`unreadable`（開けず）。`partly` と `unsupported` は、`qa verify fix` で直すか `qa verify drop` で落とすまで、検査が不合格になる。照合のあとに文を手で直すと、「照合のあとの変更」の警告が出るので、もう一度 `qa verify plan` に回す。

## P1：照合のファイル（`10_nonpatent/verify/`）

`qa verify plan` が割当（`assign_V1.json` など）を書き、照合の担当が結果（`result_V1.json` など）を書く。指示の文面は [verify_brief.md](verify_brief.md)。

```json
// 割当（qa verify plan が書く）
{"group": "V1", "result_path": "…/verify/result_V1.json",
 "sources": {"S-001": {"url": "https://…", "title": "…"}},
 "items": [{"id": "N1-3-01", "statement": "所見の文",
            "check_sources": [{"id": "S-001", "url": "https://…"}], "other_cited": ["S-002"]}]}

// 結果（照合の担当が書く）
{"group": "V1", "fetch": {"S-001": {"ok": true, "page_date": "2026-11-06"}},
 "results": [{"id": "N1-3-01", "verdict": "supported", "note": "", "quote": "原文の引用"}]}
```

## P1：`10_nonpatent/entities.json`

```json
{"schema_version": 1,
 "players": [{"name": "表示に使う名前", "aliases": ["株式会社○○", "○○ Corporation", "マルマル コーポレーション"],
              "layer": "材料｜部品｜装置｜システム｜ユーザー｜研究機関", "region": "JP"}],
 "terms": [{"term": "用語", "synonyms": ["同義語", "略語", "English term"]}],
 "applications": ["用途"], "problems": ["課題"], "solutions": ["解決アプローチ"],
 "competition_axes": ["性能", "コスト", "量産能力"]}
```

## P1：`10_nonpatent/hypotheses.json`

```json
{"schema_version": 1, "hypotheses": [
  {"id": "H-04", "statement": "上位 2 社の寡占は崩れつつある", "topic": "Q6", "basis": ["N6-1-01"],
   "test": ["P-04", "P-02"], "expect": "上位 3 社の割合が後期に下がり、新規参入が増える",
   "verdict": null, "evidence": [], "note": ""}
]}
```

`verdict`（`支持`｜`不支持`｜`判定不能`）と `evidence`（表の ID）は P3 で書き足す。

## P2：`20_query/query.json`

```json
{"schema_version": 1,
 "main": {"expr": "本命の式（そのまま貼れる形）", "lines": [{"expr": "式の 1 行", "role": "この行の役割"}]},
 "broaden": [{"expr": "広げる案の式", "note": "何を広げたか"}],
 "narrow": [{"expr": "狭める案の式", "note": "何を絞ったか"}],
 "anchors": ["ヒットに含まれるはずの出願人", "3 社以上"],
 "target_range": [300, 1500]}
```

## H2：`inbox/search_log.yaml`（担当者が書く）

```yaml
db: Patentfield
searched_on: 2026-11-24
query_used: "実際に使った式"
hits: 842
family_setting: ファミリーごとに 1 件
```

## P3：`30_patent/screening.json`

```json
{"judgements": [{"doc_id": "JP2021123456", "relevant": "yes", "reason": "テーマの材料そのもの"}]}
```

`relevant` は `yes`（テーマに合う）、`borderline`（周辺。集計には含める）、`no`（別の技術）。

## P3：`30_patent/applicant_profile.json`

リストに出願人の国籍の列が無いときに書く。`applicant` は `corpus_stats.json` の `top_applicants` の名前と同じにする。

```json
{"profiles": [{"applicant": "○○", "type": "企業", "country": "JP", "basis": "公式サイトの会社概要"}]}
```

`type` は `企業`、`大学・公的機関`、`個人`。`country` は 2 文字の国コード。

## P3：`30_patent/taxonomy.json`

```json
{"schema_version": 1, "axes": {
  "problem": [{"name": "界面抵抗の低減", "definition": "…を主な課題とする出願", "include": "含む例", "exclude": "含まない例",
               "seed": "N5-1-02"},
              {"name": "その他", "definition": "上のどれにも当たらないもの"}],
  "solution": [],
  "application": []}}
```

ラベルの名前は、レポートにそのまま出る。短く、非特許の所見で使った言葉に合わせる。`seed` は、種にした所見の ID（無ければ null）。

**俯瞰版のとき** 課題のラベルに種類（`group`）を付け、テーマ固有の軸（`custom_axis` と `axes.custom`）を足す。

```json
{"schema_version": 1, "custom_axis": "工程", "axes": {
  "problem": [{"name": "界面抵抗の低減", "definition": "…", "include": "…", "exclude": "…", "seed": "N5-1-02", "group": "性能"},
              {"name": "量産性の向上", "definition": "…", "group": "量産性"},
              {"name": "その他", "definition": "上のどれにも当たらないもの"}],
  "solution": [],
  "application": [],
  "custom": [{"name": "原料合成", "definition": "…の工程に関する出願", "include": "…", "exclude": "…"},
             {"name": "その他", "definition": "上のどれにも当たらないもの"}]}}
```

`group` は 3〜5 種類（性能／信頼性・安全／量産性／コストが基本）。「その他」のラベルには付けない。`custom_axis` は軸の名前で、図と表の見出しにそのまま出る。

## P3：`30_patent/labels/batch_NNN.jsonl`

束（`batches/batch_NNN.jsonl`）と同じ名前で、1 行 1 文献。

```json
{"doc_id": "JP2021123456", "relevant": "yes", "problem": ["界面抵抗の低減"], "solution": ["被覆層の形成"], "application": ["車載用電池"], "confidence": 0.8}
```

テーマ固有の軸を定義したときは、`"custom": ["原料合成"]` を足す（最大 2 個）。

## P3：`30_patent/patent_findings.json`

```json
{"schema_version": 1, "findings": [
  {"id": "PF-04-01", "analysis": "P-04",
   "observation": "上位 3 社が出願に占める割合は、2016〜2018 年の 58.1% から 2022〜2024 年の 42.5% に下がった。",
   "interpretation": "先行者への集中が緩み、後発が増えているとみられる。",
   "caveat": "出願に占める割合であり、市場シェアではない。",
   "evidence": ["T-P04", "F-P04"]}
]}
```

- 必須の分析で実行されたものには、所見を 1 件以上書く。
- `observation` の数値（%、pt、件、小数）は、`evidence` の表にある値をそのまま書く。合計・差・倍率を自分で計算して書かない。
- `evidence` は `analysis_manifest.json` にある表（T-）と図（F-）の ID。

## P4：`40_integrated/integration.json`

```json
{"schema_version": 1,
 "X-1": {"verdict": "黎明｜成長｜成熟｜停滞", "confidence": "高｜中｜低", "reasoning": "…", "evidence": ["N2-2-01", "T-P01", "T-P02"],
         "conflict": "食い違いがあれば、両方と考えられる理由"},
 "X-2": {"players": [{"name": "○○", "web": true, "patent": true, "class": "本命｜事業先行｜潜在勢力", "note": "…"}]},
 "X-3": {"items": [{"label": "課題の名前", "nonpatent": "大｜小", "patent": "大｜小", "class": "一致｜特許だけ｜非特許だけ", "reading": "…"}]},
 "X-4": {"items": []},
 "X-5": {"results": [{"id": "H-04", "verdict": "支持", "evidence": ["T-P04"], "note": "…"}]},
 "X-6": {
   "intensity": {"class": "寡占が固まっている｜挑戦者が現れている｜乱戦｜動きが少ない", "concentration": "高｜低", "entry": "多｜少",
                 "confidence": "高｜中｜低", "basis": ["T-P04", "T-P02", "N6-2-01"], "note": "公表されたシェアが未取得なら、その旨"},
   "success_factors": [{"factor": "量産能力", "nonpatent": true, "patent": true, "evidence": ["N6-3-01", "T-P09-solution"]}],
   "positions": [{"applicant": "○○", "class": "先行｜追随｜新規参入｜後退", "note": "直近の動きを重ねた読み"}],
   "head_to_head": [{"a": "○○", "b": "△△", "similarity": 0.95, "evidence": ["T-P16"]}],
   "room": "参入の余地についての読み"},
 "X-7": {
   "answer": "中心となる問いへの答え（3〜5 行）",
   "preconditions": [{"condition": "主要な用途で量産採用が始まっている", "status": "確認できた｜一部｜未確認｜未評価", "evidence": ["S-007"]}],
   "opportunities": ["…"], "threats": ["…"],
   "next_steps": [{"option": "特定の課題・領域の深掘り", "what_we_learn": "…", "go_if": "…", "stop_if": "…"}],
   "open_questions": ["残る問い"]}}
```

次の一手の `option` は次から選ぶ：特定プレイヤの深掘り、特定の課題・領域の深掘り、有識者への聞き取り、継続監視（新着出願の定期確認）、技術の検証、提携候補の調査、見送り・保留。

## P5：`50_report/report.json`

```json
{"schema_version": 1,
 "meta": {"date": "2026-11-24", "author": "知財部門"},
 "summary": {
   "question": "依頼の問い（1 行）",
   "answer": [{"text": "最も言いたいこと（1 行目）", "evidence": []}, {"text": "2 行目", "evidence": []}],
   "pillars": [{"text": "根拠の柱（数値を 1 つ入れる）", "evidence": ["T-P04"]},
               {"text": "…", "evidence": ["S-007", "S-011"]},
               {"text": "…", "evidence": ["T-P07-problem", "S-020"]}],
   "stage": {"text": "成長期（確度：中）。…", "evidence": ["T-P01", "T-P02"]},
   "competition": {"text": "挑戦者が現れている（確度：低）。…", "evidence": ["T-P04", "T-P02"]},
   "next_steps": ["次の一手 1", "次の一手 2"],
   "confidence": ["出典 31 件（A 14、B 17）。特許 842 ファミリー、推定適合率 78%。", "市場規模とシェアは、基準を満たす出典が無く未取得。"]},
 "chapters": [
   {"no": 1, "q": "Q1", "title": "見出し（主張を 1 文で）", "answer": "章の答え（2〜3 行）",
    "blocks": [
      {"type": "p", "layer": "fact", "text": "本文。数値や固有名詞を含む文には根拠 ID を付ける [S-012]。"},
      {"type": "figure", "id": "F-P01", "title": "図の題（主張で書く）", "note": "母集団 842 件、2010〜2026 年、単位はファミリー"},
      {"type": "table", "id": "T-P03", "title": "表の題", "limit": 5, "columns": ["順位", "出願人", "件数", "位置づけ"]},
      {"type": "table", "title": "自分で組む表", "columns": ["用途", "段階"], "rows": [["車載", "実証 [S-004]"]]},
      {"type": "box", "text": "突き合わせると分かること。[T-P07-problem]"},
      {"type": "list", "items": ["箇条書き 1 [S-003]", "箇条書き 2"]},
      {"type": "p", "layer": "implication", "text": "示唆の文（確度：中）。"}
    ],
    "caveat": "確からしさと留意点（1〜2 文）"}
 ],
 "appendix": {"A": [{"type": "p", "text": "調査の方法と範囲の補足"}],
              "G": [{"type": "p", "text": "限界と注意の補足"}]}}
```

- 章は Q1〜Q8 の順に 8 章。
- **俯瞰版のとき** 特許分析は、`type` が `step` のブロックで書く（書き方は report_writing.md の「俯瞰版」）。ステップは 1〜5 の順に、第 2 章に 1 つ、第 5 章に 2 つ、第 6 章に 2 つ置く。

  ```json
  {"type": "step", "no": 2, "question": "いま、どの課題に出願が寄っているか",
   "title": "主張を 1 文で（見出しになる）",
   "main": "F-P18-problem", "note": "母集団 842 件、2010〜2026 年",
   "paras": [{"type": "p", "layer": "fact", "text": "主図と表から言えること [T-P18-problem]。"},
             {"type": "p", "layer": "interpretation", "text": "読み [T-P20-hhi]。"}],
   "supports": [{"id": "F-P07-problem", "role": "裏づけ", "text": "1 行の読み [T-P07-problem]。"},
                {"id": "F-P18-solution", "role": "内訳", "text": "1 行の読み [T-P18-solution]。"},
                {"id": "T-P21-themes", "role": "内訳", "text": "表も置ける（先頭の 8 行）[T-P21-themes]。"}],
   "next": "次の問い（ステップ 5 では空にする）"}
  ```

  `role` は「裏づけ」「内訳」「留意」のどれか。`paras` には事実と解釈の段落を 1 つ以上ずつ入れる。同じ図を 2 回置かない。
- 根拠 ID は、文の中に `[S-012]`（Web 出典）、`[T-P03]`（表）、`[F-P03]`（図）、`[D-JP2021123456]`（特許文献）の形で書く。句点の前に置く。
- `table` ブロックは、`id` に集計表を指定すると先頭の `limit` 行を載せる（`columns` で列を選べる）。自分で組む表は `columns` と `rows` を書く。
- 付録 B〜F は自動で作られる。付録 A と G は、ここに書いた本文に、集計と未取得の一覧が足される。
- サマリーの `pillars`、`stage`、`competition` には、独立した 2 件以上の根拠（うち 1 件は A の出典か集計表）を付ける。集計表の数値そのものを述べる文は、表だけでよい。

## ラベル付けの指示（サブエージェントに渡す文面）

束の番号と実行フォルダだけを入れ替えて、そのまま渡す。

```
特許文献にラベルを付ける。

1. <run>/30_patent/taxonomy.json を読む。課題（problem）、解決手段（solution）、用途（application）の 3 軸のラベルと定義がある。
   固有の軸：axes に custom があれば、それも軸の 1 つ（軸の名前は custom_axis）。
2. <run>/30_patent/batches/batch_NNN.jsonl を読む。1 行が 1 文献（doc_id、名称、要約など）。
3. 文献ごとに次を決める。
   - relevant：テーマ「<テーマと解釈>」に合うなら yes、周辺なら borderline、別の技術なら no。
   - problem、solution、application：それぞれ taxonomy.json のラベルの名前から最大 2 個。名前は一字一句そのまま使う。
     当てはまるものが無ければ「その他」。要約から読み取れないことを推測で付けない。
   - 固有の軸：custom に、axes.custom のラベルの名前から最大 2 個（付け方は上と同じ）。
   - confidence：0〜1。
4. 結果を <run>/30_patent/labels/batch_NNN.jsonl に、1 行 1 文献の JSON で書く。入力の全文献を、入力と同じ doc_id で出す。
   形：{"doc_id": "…", "relevant": "yes", "problem": ["…"], "solution": ["…"], "application": ["…"], "confidence": 0.8}
   固有の軸：上の形に "custom": ["…"] を足す。
5. 書いた行数だけを報告する。ほかのファイルは変更しない。
```
