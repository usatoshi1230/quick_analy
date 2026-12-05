"""エージェントが書く成果物の形（仕様書 6.2）。qa check が検証に使う。

余分な項目は許す。必須の項目と、選択肢が決まっている項目だけを厳しく見る。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

PUBLISHER_TYPES = ("当事者", "公的機関", "標準化団体・業界団体", "学術", "報道", "専門誌", "調査会社", "大学・研究機関")
A_TYPES = {"当事者", "公的機関", "標準化団体・業界団体", "学術"}
B_TYPES = {"報道", "専門誌", "調査会社", "大学・研究機関"}

Layer = Literal["fact", "interpretation"]
Kind = Literal["definition", "number", "event", "outlook", "claim", "other"]
Level = Literal["high", "medium", "low"]


class Model(BaseModel):
    model_config = ConfigDict(extra="allow")


# --- P0 ---
class Scope(Model):
    period: list[int] | None = None
    regions: list[str] = []
    applications: list[str] = []
    exclude: list[str] = []


class Brief(Model):
    theme: str = Field(min_length=1)
    interpretation: str = ""
    requester_type: str = "不明"
    readers: str = ""
    background: str = ""
    decision: str = ""
    core_question: str = Field(min_length=1)
    sub_questions: list[str] = []
    focus: list[str] = Field(min_length=1)
    relation: str = "不明"
    own_company: str | None = None
    profile: str | None = None            # 構成（config/profiles/ の ID）。無ければ設定の既定
    scope: Scope = Scope()
    assumptions: list[str] = []
    source_options: dict[str, Any] = {}


# --- P1 ---
class SourceCandidate(Model):
    url: str = Field(min_length=8)
    title: str = Field(min_length=1)
    publisher: str = Field(min_length=1)
    publisher_type: str
    published: str | None = None
    accessed: str | None = None
    excerpt: str = ""
    origin_url: str | None = None
    first_archived: str | None = None
    llm_grade: Literal["A", "B", "C"] | None = None
    llm_reason: str = ""


class Basis(Model):
    who: str = Field(min_length=1)
    when: str = Field(min_length=1)
    scope: str = Field(min_length=1)


class Finding(Model):
    id: str
    item: str
    statement: str = Field(min_length=1)
    layer: Layer
    kind: Kind
    sources: list[str] = []
    confidence: Level = "medium"
    as_of: str = ""
    basis: Basis | None = None
    attributed: bool = False
    verify: dict[str, Any] | None = None      # 照合の結果（qa verify apply が書く）
    verified: bool | None = None              # 照合の仕組みを入れる前の試行の記録


class NotObtained(Model):
    item: str
    searched: str = Field(min_length=1)
    note: str = ""


class Findings(Model):
    findings: list[Finding]
    not_obtained: list[NotObtained] = []


class Hypothesis(Model):
    id: str
    statement: str = Field(min_length=1)
    topic: str = ""
    basis: list[str] = []
    test: list[str] = Field(min_length=1)
    expect: str = Field(min_length=1)
    verdict: Literal["支持", "不支持", "判定不能"] | None = None
    evidence: list[str] = []
    note: str = ""


class Hypotheses(Model):
    hypotheses: list[Hypothesis]


class Player(Model):
    name: str
    aliases: list[str] = []
    layer: str = ""
    region: str = ""


class Entities(Model):
    players: list[Player] = []
    terms: list[dict] = []
    applications: list[Any] = []
    problems: list[Any] = []
    solutions: list[Any] = []
    competition_axes: list[Any] = []


# --- P2 ---
class QueryLine(Model):
    expr: str
    role: str = ""


class QueryVariant(Model):
    expr: str = Field(min_length=1)
    lines: list[QueryLine] = []
    note: str = ""


class Query(Model):
    main: QueryVariant
    broaden: list[QueryVariant] = Field(min_length=1)
    narrow: list[QueryVariant] = Field(min_length=1)
    anchors: list[str] = Field(min_length=3)
    target_range: list[int] = [300, 1500]


# --- P3 ---
class Label(Model):
    name: str = Field(min_length=1)
    definition: str = Field(min_length=1)
    include: str = ""
    exclude: str = ""
    seed: str | None = None
    group: str | None = None              # 課題の種類（性能／コスト／量産性など）。P-17 が使う


class Taxonomy(Model):
    axes: dict[str, list[Label]]          # problem／solution／application と、あれば custom（テーマ固有の軸）
    custom_axis: str | None = None        # テーマ固有の軸の名前（「工程」など）。axes.custom があるときに書く


class Judgement(Model):
    doc_id: str
    relevant: Literal["yes", "borderline", "no"]
    reason: str = ""


class Screening(Model):
    judgements: list[Judgement]


class LabelRow(Model):
    doc_id: str
    relevant: Literal["yes", "borderline", "no"]
    problem: list[str] = []
    solution: list[str] = []
    application: list[str] = []
    custom: list[str] = []                # テーマ固有の軸のラベル（分類の定義にあるときだけ）
    confidence: float = 0.5


class ApplicantProfile(Model):
    applicant: str
    type: Literal["企業", "大学・公的機関", "個人"]
    country: str = Field(min_length=2, max_length=3)
    basis: str = ""


class ApplicantProfiles(Model):
    profiles: list[ApplicantProfile]


class PatentFinding(Model):
    id: str
    analysis: str
    observation: str = Field(min_length=1)
    interpretation: str = ""
    caveat: str = ""
    evidence: list[str] = Field(min_length=1)


class PatentFindings(Model):
    findings: list[PatentFinding]


# --- P5 ---
class Support(Model):
    """ステップの補助の図（または表）。主張に対する役割を必ず付ける。"""
    id: str = Field(min_length=3)
    role: Literal["裏づけ", "内訳", "留意"]
    text: str = Field(min_length=1)       # 1 行の読み


class Block(Model):
    type: Literal["p", "figure", "table", "box", "list", "step"]
    text: str = ""
    id: str = ""
    title: str = ""
    note: str = ""
    items: list[str] = []
    columns: list[str] = []
    rows: list[list[Any]] = []
    layer: Literal["fact", "interpretation", "implication"] | None = None
    # --- type が step のとき（俯瞰版の「問いの連鎖」。title が主張、note が主図の図注） ---
    no: int | None = None                 # ステップの番号（1〜5）
    question: str = ""                    # このステップの問い
    main: str = ""                        # 主図の ID
    paras: list["Block"] = []             # 事実と解釈の段落（type は p）
    supports: list[Support] = []          # 補助の図・表
    next: str = ""                        # 次の問い（最後のステップは空）


class Chapter(Model):
    no: int
    q: str
    title: str = Field(min_length=1)
    answer: str = Field(min_length=1)
    blocks: list[Block] = Field(min_length=1)
    caveat: str = Field(min_length=1)


class Claim(Model):
    text: str = Field(min_length=1)
    evidence: list[str] = []


class Summary(Model):
    question: str = Field(min_length=1)
    answer: list[Claim] = Field(min_length=1)
    pillars: list[Claim] = Field(min_length=3, max_length=3)
    stage: Claim
    competition: Claim
    next_steps: list[str] = Field(min_length=2, max_length=3)
    confidence: list[str] = Field(min_length=2, max_length=2)


class Report(Model):
    meta: dict[str, Any] = {}
    summary: Summary
    chapters: list[Chapter]
    appendix: dict[str, list[Block]] = {}


def validate(model: type[BaseModel], data: Any) -> tuple[Any, list[str]]:
    """検証して（オブジェクト、エラーの一覧）を返す。エラーは人が読める 1 行にする。"""
    try:
        return model.model_validate(data), []
    except ValidationError as e:
        msgs = []
        for err in e.errors()[:20]:
            loc = ".".join(str(x) for x in err["loc"])
            msgs.append(f"{loc}：{err['msg']}")
        if len(e.errors()) > 20:
            msgs.append(f"ほか {len(e.errors()) - 20} 件")
        return None, msgs
