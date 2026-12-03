# quick_analy — 技術動向クイック分析エージェント

他部署からの「この技術の動向が知りたい」という依頼に、非特許情報と特許情報の一次分析で答えるための、Claude Code のスキルと補助コマンドです。仕様は [docs/agent_spec.md](docs/agent_spec.md) にあります。

## 流れ

1. 問いの定義（何を判断するための調査かを決める）
2. 非特許情報の収集・分析（公開情報だけ。情報源の基準を満たす出典に限る）
3. 検索式の生成（Patentfield 用）
4. **担当者が検索して、出願リストを `runs/<実行ID>/inbox/` に置く**
5. 特許分析（取込、分類、集計、作図）
6. 統合分析（非特許と特許の突き合わせ）
7. レポート（HTML と PDF）

エージェントが調べる・分類する・書く部分を受け持ち、`qa` コマンドが数える・描く・検査する部分を受け持ちます。

## 準備

```bash
uv sync
```

PDF は、端末に入っている Chrome か Edge で出力します。どちらも無い場合だけ、次を実行します。

```bash
uv run playwright install chromium
```

## 同梱のスキル

このフォルダで Claude Code を開くと、次の 2 つのスキルが使えます。ほかのスキルやプラグインは要りません。

| スキル | 役割 |
|---|---|
| [quick-analy](.claude/skills/quick-analy/SKILL.md) | 依頼の整理からレポートまでの全工程 |
| [patent-search-query](.claude/skills/patent-search-query/SKILL.md) | 検索式の設計（Patentfield のコマンド検索）。quick-analy の P2 が使う。単独でも使える |

## 使い方

Claude Code をこのフォルダで開き、依頼文かテーマを渡します。

```
/quick-analy <依頼文またはテーマ>
```

途中で止めた場合は、実行フォルダを渡すと続きから再開します。

```
/quick-analy runs/<実行ID>
```

まず動きを見たいときは、架空のデータで全工程を通せます。`runs/demo/50_report/` にレポートが出ます。

```bash
uv run qa demo
```

## 出願リストについて

`inbox/` に置くリストは、Patentfield の出力のままで構いません（CSV か Excel）。列は自動で判別します。CSV は UTF-8 で保存してください。Shift_JIS で保存すると、韓国語や簡体字の出願人名が「?」に置き換わり、名寄せできなくなります。

- 必須：文献番号、名称、要約、出願人、出願日か優先日
- あれば使う：被引用数、リーガルステータス、請求項、AI サマリー、発明者、IPC

出願人の国籍や PatentSight の指標を使いたいときは、同じ母集団の PatentSight のリストも一緒に置きます。文献番号で突き合わせます。置かない場合、国籍は件数の多い出願人だけをエージェントが調べて付けます。

列名が判別できなかったときは、`uv run qa ingest` の結果に出る「対応していない列」を見て、[config/patent_columns.yaml](config/patent_columns.yaml) に 1 行足します。

## 情報源の基準

出典にできるのは、発信者と責任の所在が明確な公開情報だけです。note、Qiita、個人ブログ、SNS などは、検索・取得・引用の 3 か所で機械的に除きます。一覧は [config/source_policy.yaml](config/source_policy.yaml) にあり、担当者が足せます。

発行日の無い企業の製品ページは、当事者自身のものに限り、「同社は〜としている」という主張にだけ使えます（レポートでは「掲載日不明」の印が付き、結論サマリーの根拠には使われません）。

このフォルダで Claude Code を使うと、[.claude/settings.json](.claude/settings.json) のフックが働きます。対象外のサイトの取得と、除外指定の無い Web 検索は拒否されます。

## コマンド

| コマンド | すること |
|---|---|
| `uv run qa init "<テーマ>"` | 実行フォルダを作る |
| `uv run qa status <run>` | 進み具合と、次にすること |
| `uv run qa merge <run>` | 並行で調べた担当の出力を統合する（出典の等級付けを含む） |
| `uv run qa sources <run>` | 出典の候補に等級を付ける |
| `uv run qa wayback <run>` | 掲載日不明の当事者のページの、最古の保存日を取る |
| `uv run qa verify plan\|apply <run>` | 所見と出典の照合：担当への割当と、結果の記録 |
| `uv run qa verify fix\|drop <run> <ID>` | 照合でずれが見つかった所見を、直すか落とす |
| `uv run qa ingest <run>` | 出願リストを取り込む |
| `uv run qa sample <run> screening\|taxonomy\|labeling` | エージェントに読ませる文献を抽出する |
| `uv run qa analyze <run>` | 集計と作図 |
| `uv run qa check <run> P0〜P5` | 品質基準の検査 |
| `uv run qa render <run>` | HTML と PDF を出力する（`--brief` で速報） |
| `uv run qa demo` | 架空のデータで全工程を通す |

## テスト

```bash
uv run pytest
```
