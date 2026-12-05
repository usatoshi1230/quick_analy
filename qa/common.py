"""実行フォルダの配置、ファイルの読み書き、仕様書の項目一覧。"""

from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config"
TEMPLATES = ROOT / "templates"
SCHEMA_VERSION = 1

# --- 仕様書 2.4：非特許情報の収集項目（名前、必須か） ---
N_ITEMS: dict[str, tuple[str, bool]] = {
    "N1-1": ("定義と原理", True),
    "N1-2": ("構成要素", True),
    "N1-3": ("提供価値", True),
    "N1-4": ("代替・競合技術", True),
    "N1-5": ("用語", True),
    "N2-1": ("推進要因と阻害要因", True),
    "N2-2": ("成熟度の手がかり", True),
    "N2-3": ("沿革", False),
    "N3-1": ("用途の一覧", True),
    "N3-2": ("市場性", True),
    "N3-3": ("需要側", False),
    "N4-1": ("バリューチェーンとプレイヤの配置", True),
    "N4-2": ("主要プレイヤの概要", True),
    "N4-3": ("直近の動き", True),
    "N4-4": ("新興勢", False),
    "N5-1": ("技術的課題", True),
    "N5-2": ("ビジネス的課題", True),
    "N5-3": ("解決アプローチ", True),
    "N6-1": ("競争の構図", True),
    "N6-2": ("シェアと集中度", True),
    "N6-3": ("競争軸", True),
    "N6-4": ("参入障壁", True),
    "N6-5": ("買い手と売り手の力", False),
    "N7-1": ("公表された計画", True),
    "N7-2": ("不確実性", True),
    "N7-3": ("見張るべき出来事", True),
}
REQUIRED_N = [k for k, (_, req) in N_ITEMS.items() if req]

# --- 仕様書 2.3：論点 ---
QUESTIONS: dict[str, str] = {
    "Q0": "何を判断するための調査か",
    "Q1": "この技術は何で、何の代わりになるのか",
    "Q2": "なぜ今注目され、どの段階にあるのか",
    "Q3": "どこで使われ、どれくらいの市場になるのか",
    "Q4": "誰が、どの立ち位置で動いているのか",
    "Q5": "何が壁で、誰がどう越えようとしているのか",
    "Q6": "競争はどういう構図で、何が勝敗を分けるのか",
    "Q7": "これからどうなり、何を見ておくべきか",
    "Q8": "依頼者にとって何を意味するのか",
}

# --- 仕様書 2.5：特許分析（名前、必須か） ---
P_ANALYSES: dict[str, tuple[str, bool]] = {
    "P-01": ("出願件数の推移", True),
    "P-02": ("参入者の推移とライフサイクル図", True),
    "P-03": ("出願人ランキング", True),
    "P-04": ("集中度とその推移", True),
    "P-05": ("出願人の種別と国籍の構成", True),
    "P-06": ("出願先の国の分布", False),
    "P-07": ("課題・解決手段・用途のラベル別の構成と推移", True),
    "P-08": ("課題 × 解決手段のクロス集計", True),
    "P-09": ("出願人 × 課題／解決手段", True),
    "P-10": ("直近 3 年の出願の特徴", True),
    "P-11": ("注目特許リスト", True),
    "P-12": ("共同出願の関係", False),
    "P-13": ("主要な発明者", False),
    "P-14": ("自社の位置", False),
    "P-15": ("権利の状態", False),
    "P-16": ("上位出願人どうしの重なり", True),
    # --- ここから下は、プロファイル「俯瞰版」で使う分析（必須かどうかはプロファイルが決める） ---
    "P-17": ("競争の焦点の移り変わり（課題の種類）", False),
    "P-18": ("機会マップ（上位への集中 × 直近比率）", False),
    "P-19": ("課題 × 解決手段の件数と直近比率", False),
    "P-20": ("課題別の解決手段の推移と収れん", False),
    "P-21": ("課題 × 解決手段の増減と直近の注目テーマ", False),
    "P-22": ("プレイヤのポジショニングと順位の入れ替わり", False),
    "P-23": ("特化係数（出願人 × 課題／解決手段／固有の軸）", False),
    "P-24": ("プレイヤ比較表と量 × 質", False),
    "P-25": ("テーマ固有の軸の構成と推移", False),
}
REQUIRED_P = [k for k, (_, req) in P_ANALYSES.items() if req]
X_ITEMS = ["X-1", "X-2", "X-3", "X-4", "X-5", "X-6", "X-7"]
AXES = {"problem": "課題", "solution": "解決手段", "application": "用途"}
CUSTOM = "custom"                 # テーマ固有の軸（工程など）。taxonomy.json に定義があるときだけ使う
OTHER = "その他"
PROFILES = CONFIG / "profiles"


class Run:
    """実行フォルダ（runs/<実行ID>/）の配置。仕様書 6.1。"""

    def __init__(self, path: str | Path) -> None:
        self.dir = Path(path).expanduser().resolve()

    @property
    def request(self) -> Path:
        return self.dir / "00_request"

    @property
    def nonpatent(self) -> Path:
        return self.dir / "10_nonpatent"

    @property
    def query(self) -> Path:
        return self.dir / "20_query"

    @property
    def inbox(self) -> Path:
        return self.dir / "inbox"

    @property
    def patent(self) -> Path:
        return self.dir / "30_patent"

    @property
    def integrated(self) -> Path:
        return self.dir / "40_integrated"

    @property
    def report(self) -> Path:
        return self.dir / "50_report"

    def ensure(self) -> None:
        for d in (self.request, self.nonpatent, self.query, self.inbox, self.patent,
                  self.integrated, self.report):
            d.mkdir(parents=True, exist_ok=True)
        for sub in ("tables", "figures", "labels", "batches"):
            (self.patent / sub).mkdir(exist_ok=True)

    def exists(self) -> bool:
        return self.dir.is_dir()

    def log(self, event: str, **fields: Any) -> None:
        rec = {"at": datetime.now().isoformat(timespec="seconds"), "event": event, **fields}
        with (self.dir / "run_log.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def archive(self, paths: list[Path]) -> None:
        """再実行で置き換える成果物を _history/ に退避する（仕様書 第 9 章）。"""
        existing = [p for p in paths if p.exists()]
        if not existing:
            return
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        for p in existing:
            dest = self.dir / "_history" / stamp / p.relative_to(self.dir)
            dest.parent.mkdir(parents=True, exist_ok=True)
            if p.is_dir():
                shutil.copytree(p, dest, dirs_exist_ok=True)
            else:
                shutil.copy2(p, dest)


def read_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str) + "\n", encoding="utf-8")


def read_jsonl(path: Path) -> list[dict]:
    rows = []
    for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as e:
            raise ValueError(f"{path.name} の {i} 行目が JSON として読めない：{e}") from e
    return rows


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")


def read_yaml(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def load_settings() -> dict:
    """config/normalize.yaml。"""
    return read_yaml(CONFIG / "normalize.yaml", {}) or {}


class QaError(Exception):
    """利用者に見せる形で止めるためのエラー。"""


# --- プロファイル（構成の切替。仕様書 2.9） ---
def list_profiles() -> list[dict]:
    return [read_yaml(p) for p in sorted(PROFILES.glob("*.yaml"))]


def load_profile(name: str) -> dict:
    path = PROFILES / f"{name}.yaml"
    prof = read_yaml(path)
    if not prof:
        have = "、".join(p.stem for p in sorted(PROFILES.glob("*.yaml")))
        raise QaError(f"プロファイル「{name}」が無い（config/profiles/ にあるもの：{have}）")
    unknown = [a for a in prof.get("analyses", []) if a not in P_ANALYSES]
    if unknown:
        raise QaError(f"{path.name} に、定義の無い分析がある：{'、'.join(unknown)}")
    base = [f"P-{i:02d}" for i in range(1, 17) if f"P-{i:02d}" not in prof.get("analyses", [])]
    if base:
        raise QaError(f"{path.name} の analyses に、基本の分析（P-01〜P-16）が欠けている：{'、'.join(base)}")
    prof.setdefault("id", name)
    prof.setdefault("name", name)
    prof.setdefault("required", [])
    rep = prof.setdefault("report", {})
    rep.setdefault("storyline", False)
    rep.setdefault("figures_per_chapter", 3)
    rep.setdefault("body_pages", [10, 13])
    rep.setdefault("must_show", [])
    rep.setdefault("supersedes", {})
    return prof


def report_profile(run: "Run", override: str | None = None) -> dict:
    """出力と検査に使うプロファイル。指定 → 集計のときのもの（analysis_manifest.json）→ 依頼票・設定の既定。"""
    used = ((read_json(run.patent / "analysis_manifest.json", {}) or {}).get("profile") or {}).get("id")
    return load_profile(override or used) if (override or used) else profile_of(run)


def profile_of(run: "Run", override: str | None = None) -> dict:
    """使うプロファイル。指定 → 依頼票（brief.json の profile）→ 設定の既定、の順に決める。"""
    brief = read_json(run.request / "brief.json", {}) or {}
    return load_profile(override or brief.get("profile") or load_settings().get("default_profile") or "simple")
