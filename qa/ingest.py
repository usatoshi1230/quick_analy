"""出願リストの取込と正規化（仕様書 4.4、4.5）。

inbox/ のリスト（Patentfield、PatentSight、両方を結合したもの。CSV または Excel）を読み、列を自動で判別して
1 ファミリー 1 行の corpus.parquet にまとめる。どの項目が使えるかを corpus_stats.json に記録し、
以降の分析はそれに応じて実行する（入力リストに応じた対処）。
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from datetime import date
from pathlib import Path

import pandas as pd

from .common import (CONFIG, P_ANALYSES, SCHEMA_VERSION, QaError, Run, load_settings, read_json, read_yaml,
                     write_json)

LIST_FIELDS = ("applicants", "owners", "inventors", "ipc", "cpc", "fi", "f_terms", "applicant_country")
NUMBER_FIELDS = ("publication_number", "registration_number", "application_number", "family_key")
METRIC_FIELDS = ("competitive_impact", "technology_relevance", "market_coverage", "patent_asset_index")
TEXT_FIELDS = ("title", "abstract", "claim_1", "ai_summary", "ai_problem", "ai_application")
_SPLIT = re.compile(r"\s*[;；|｜\n]\s*")


# --------------------------------------------------------------------------- 読み込みと列の判別
def read_table(path: Path) -> pd.DataFrame:
    """CSV または Excel を、すべて文字列として読む。"""
    if path.suffix.lower() in (".xlsx", ".xlsm", ".xls"):
        df = pd.read_excel(path, dtype=str, keep_default_na=False)
    else:
        df, last = None, None
        for enc in ("utf-8-sig", "cp932", "utf-16"):
            try:
                df = pd.read_csv(path, dtype=str, keep_default_na=False, encoding=enc, sep=None, engine="python")
                break
            except (UnicodeError, pd.errors.ParserError) as e:
                last = e
        if df is None:
            raise QaError(f"{path.name} を読めない（文字コードまたは区切りを判別できない）：{last}")
    df.columns = [str(c).strip() for c in df.columns]
    return df.fillna("")


def norm_col(name: str) -> str:
    s = unicodedata.normalize("NFKC", str(name)).lower()
    s = re.sub(r"^(pf|ps)[_\-]\s*", "", s.strip())
    return re.sub(r"\s+", "", s)


def resolve_all(columns: list[str], colcfg: dict) -> dict[str, list[str]]:
    """項目 → 当たった列（候補の優先順）。1 つの列は、最初に当たった項目だけが使う。"""
    by_norm: dict[str, list[str]] = {}
    for c in columns:
        by_norm.setdefault(norm_col(c), []).append(c)
    used: set[str] = set()
    found: dict[str, list[str]] = {}
    for fld, aliases in (colcfg.get("fields") or {}).items():
        for a in aliases or []:
            for hit in by_norm.get(norm_col(a), []):
                if hit not in used:
                    used.add(hit)
                    found.setdefault(fld, []).append(hit)
    return found


def resolve_columns(columns: list[str], colcfg: dict) -> tuple[dict[str, str], list[str]]:
    """（項目 → 主に使う列、どの項目にも当たらなかった列）を返す。"""
    found = resolve_all(columns, colcfg)
    used = {c for cols in found.values() for c in cols}
    return {fld: cols[0] for fld, cols in found.items()}, [c for c in columns if c not in used]


# --------------------------------------------------------------------------- 値の正規化
def split_list(value: str) -> list[str]:
    return [v.strip() for v in _SPLIT.split(str(value)) if v.strip()]


def doc_key(raw: str) -> str:
    """文献番号を突き合わせ用の鍵にする（国コード＋数字。種別コードや記号は落とす）。"""
    s = unicodedata.normalize("NFKC", str(raw)).upper().strip()
    if not s or s.startswith("="):
        return ""
    s = s.split(";")[0].split("|")[0].strip()
    m = re.match(r"^(特開|特表|再表|特公)\s*(\d{4}|[平昭令]\d{1,2})[-‐ー]?\s*(\d+)", s)
    if m and m.group(2).isdigit():
        return f"JP{m.group(2)}{int(m.group(3)):06d}"
    m = re.match(r"^特許\s*第?\s*(\d+)", s)
    if m:
        return f"JP{m.group(1)}"
    s = re.sub(r"[\s\-‐/.,()（）]", "", s)
    m = re.match(r"^([A-Z]{2})(\d+)([A-Z]\d?)?$", s)
    if m:
        return m.group(1) + m.group(2)
    return s


def country_of(key: str) -> str:
    m = re.match(r"^([A-Z]{2})\d", key or "")
    return m.group(1) if m else ""


def parse_date(value: str) -> date | None:
    """複数の値が入っていれば最も早い日付を返す。"""
    best = None
    for part in split_list(value) or [str(value)]:
        s = unicodedata.normalize("NFKC", part).strip()
        m = re.match(r"^(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})", s) or re.match(r"^(\d{4})(\d{2})(\d{2})$", s)
        try:
            d = date(int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None
        except ValueError:
            d = None
        if d and (best is None or d < best):
            best = d
    return best


def parse_year(value: str) -> int | None:
    m = re.search(r"(19|20)\d{2}", str(value))
    return int(m.group(0)) if m else None


def parse_number(value: str) -> float | None:
    s = unicodedata.normalize("NFKC", str(value)).replace(",", "").strip()
    try:
        return float(s) if s else None
    except ValueError:
        return None


class ApplicantNormalizer:
    """出願人の名寄せ：法人格の除去、表記の統一、別名辞書（設定＋非特許調査で得た別名）。"""

    def __init__(self, settings: dict, aliases: dict[str, list[str]]) -> None:
        self.ja = sorted(settings.get("designators_ja") or [], key=len, reverse=True)
        en = sorted(settings.get("designators_en") or [], key=len, reverse=True)
        self.en = re.compile(r"(?:[\s,.]+(?:" + "|".join(re.escape(d).replace(r"\ ", r"[\s.]*") for d in en)
                             + r"))+[\s,.]*$", re.I) if en else None
        self.public = [unicodedata.normalize("NFKC", p).upper() for p in settings.get("public_org_patterns") or []]
        self.canon: dict[str, str] = {}
        for name, alts in aliases.items():
            for a in [name, *alts]:
                self.canon[self.key(a)] = name

    def clean(self, name: str) -> str:
        s = unicodedata.normalize("NFKC", str(name))
        s = "".join(ch for ch in s if unicodedata.category(ch)[0] != "C").strip()
        for d in self.ja:
            s = s.replace(unicodedata.normalize("NFKC", d), " ")
        s = re.sub(r"[()]", " ", s)
        if self.en:
            prev = None
            while prev != s:
                prev = s
                s = self.en.sub("", s).strip(" ,.")
        return re.sub(r"\s+", " ", s).strip(" ,.・")

    def key(self, name: str) -> str:
        return re.sub(r"[\s,.\-・&'’]", "", self.clean(name)).upper()

    def canonical(self, name: str) -> str:
        return self.canon.get(self.key(name)) or self.clean(name)

    def org_type(self, name: str) -> str:
        up = unicodedata.normalize("NFKC", name).upper()
        return "大学・公的機関" if any(p in up for p in self.public) else "企業"


def legal_status(raw: str, rules: dict) -> str:
    """消滅 → 存続 → 係属 の順に、最初に当たったものを採る。"""
    s = unicodedata.normalize("NFKC", str(raw)).lower()
    first = (split_list(s) or [s])[0]
    if not first.strip():
        return "不明"
    for label, key in (("消滅", "dead"), ("存続", "alive"), ("係属", "pending")):
        if any(str(k).lower() in first for k in rules.get(key) or []):
            return label
    return "不明"


# --------------------------------------------------------------------------- 取込
def _frame(path: Path, colcfg: dict) -> tuple[pd.DataFrame, dict]:
    """1 つのファイルを、項目名を列名とする表にする。"""
    df = read_table(path)
    mapping, unused = resolve_columns(list(df.columns), colcfg)
    found = resolve_all(list(df.columns), colcfg)
    data = {}
    for fld, cols in found.items():          # 複数の列が当たる項目は、行ごとに最初に埋まっている値を採る
        value = df[cols[0]].astype(str)
        for extra in cols[1:]:
            value = value.where(value.str.strip() != "", df[extra].astype(str))
        data[fld] = value
    out = pd.DataFrame(data)
    keys = []
    for _, row in out.iterrows():
        ks = {doc_key(row[f]) for f in NUMBER_FIELDS if f in out.columns}
        keys.append(sorted(k for k in ks if k))
    out["_keys"] = keys
    out["_file"] = path.name
    kind = "PatentSight" if "family_key" in mapping or "owners" in mapping else "Patentfield"
    if {"family_key", "owners"} & set(mapping) and {"abstract", "applicants"} <= set(mapping):
        kind = "結合済み（Patentfield＋PatentSight）"
    info = {"file": path.name, "rows": len(df), "kind": kind,
            "columns": {fld: "、".join(cols) for fld, cols in found.items()}, "unused_columns": unused}
    return out, info


def _merge(primary: pd.DataFrame, supp: pd.DataFrame) -> tuple[pd.DataFrame, float]:
    """補助のリスト（本文を持たないもの）を、文献番号で主のリストに突き合わせて項目を足す。"""
    index: dict[str, int] = {}
    for i, keys in enumerate(supp["_keys"]):
        for k in keys:
            index.setdefault(k, i)
    cols = [c for c in supp.columns if not c.startswith("_")]
    for c in cols:
        if c not in primary.columns:
            primary[c] = ""
    matched = 0
    for pi, keys in zip(primary.index, primary["_keys"]):
        si = next((index[k] for k in keys if k in index), None)
        if si is None:
            continue
        matched += 1
        for c in cols:
            if not str(primary.at[pi, c]).strip():
                primary.at[pi, c] = supp.iloc[si][c]
    return primary, matched / max(len(primary), 1)


def ingest(run: Run) -> dict:
    settings = load_settings()
    colcfg = read_yaml(CONFIG / "patent_columns.yaml") or {}
    files = sorted(p for p in run.inbox.iterdir()
                   if p.suffix.lower() in (".csv", ".tsv", ".txt", ".xlsx", ".xlsm", ".xls")
                   and not p.name.startswith(("~", "."))) if run.inbox.exists() else []
    if not files:
        raise QaError(f"{run.inbox} に出願リスト（CSV または Excel）が無い")

    frames = [_frame(p, colcfg) for p in files]
    primaries = [(f, i) for f, i in frames if {"title", "abstract"} <= set(i["columns"])]
    supps = [(f, i) for f, i in frames if not {"title", "abstract"} <= set(i["columns"])]
    if not primaries:
        found = {i["file"]: sorted(i["columns"]) for _, i in frames}
        raise QaError("名称と要約の両方を持つリストが無い。判別できた項目：" + str(found)
                      + "。列名が違う場合は config/patent_columns.yaml に足す")
    df = pd.concat([f for f, _ in primaries], ignore_index=True)
    merge_rates = {}
    for f, info in supps:
        df, rate = _merge(df, f)
        merge_rates[info["file"]] = round(rate, 3)

    have = {c for c in df.columns if not c.startswith("_") and df[c].astype(str).str.strip().ne("").any()}
    missing_groups = [name for name, group in (colcfg.get("required") or {}).items() if not set(group) & have]
    if missing_groups:
        unused = sorted({c for _, i in frames for c in i["unused_columns"]})
        raise QaError("必須の項目が判別できない：" + "、".join(missing_groups) + "。対応していない列：" + "、".join(unused)
                      + "。config/patent_columns.yaml に列名を足す")

    df = df.reset_index(drop=True)
    n = len(df)
    cache: dict[str, list[str]] = {}

    def col(name: str) -> list[str]:
        if name not in cache:
            cache[name] = df[name].astype(str).tolist() if name in df.columns else [""] * n
        return cache[name]

    def fill_rate(name: str) -> float:
        return sum(1 for v in col(name) if v.strip()) / max(n, 1)

    # --- 出願人：名寄せ済みの権利者（PatentSight の Owners）が十分に埋まっていればそちらを使う
    aliases = dict((read_yaml(CONFIG / "applicant_aliases.yaml") or {}).get("aliases") or {})
    entities = read_json(run.nonpatent / "entities.json", {}) or {}
    for p in entities.get("players", []):
        if isinstance(p, dict) and p.get("name"):
            aliases.setdefault(p["name"], []).extend(p.get("aliases") or [])
    norm = ApplicantNormalizer(settings, aliases)
    owners_fill = fill_rate("owners")
    applicant_source = "owners" if owners_fill >= float(settings.get("owners_min_fill", 0.9)) else "applicants"
    if applicant_source == "applicants" and "applicants" not in have:
        applicant_source = "owners"

    rows = []
    key_lists, file_names = df["_keys"].tolist(), df["_file"].tolist()
    for i in range(n):
        keys = key_lists[i]
        pub = next((doc_key(col(f)[i]) for f in ("publication_number", "registration_number",
                                                  "application_number", "family_key") if doc_key(col(f)[i])), "")
        raw_app = split_list(col(applicant_source)[i]) or split_list(col("applicants")[i]) or split_list(col("owners")[i])
        apps = list(dict.fromkeys(norm.canonical(a) for a in raw_app if norm.canonical(a)))
        d_pri, d_fil = parse_date(col("priority_date")[i]), parse_date(col("filing_date")[i])
        year = (d_pri.year if d_pri else None) or parse_year(col("priority_year")[i]) \
            or (d_fil.year if d_fil else None) or parse_year(col("filing_year")[i])
        fam = col("family_id")[i].strip() or doc_key(col("family_key")[i]) or pub
        rows.append({
            "doc_id": pub, "family_id": fam, "keys": keys,
            **{f: col(f)[i].strip() for f in TEXT_FIELDS},
            "applicants": apps, "applicants_raw": raw_app,
            "inventors": split_list(col("inventors")[i]),
            "applicant_countries": [c.upper()[:3] for c in split_list(col("applicant_country")[i])],
            "priority_date": d_pri, "filing_date": d_fil, "publication_date": parse_date(col("publication_date")[i]),
            "year": year,
            "country": (col("country")[i].strip().upper()[:2] or country_of(pub)),
            "ipc": split_list(col("ipc")[i]), "cpc": split_list(col("cpc")[i]),
            "cited_by": parse_number(col("cited_by")[i]),
            "legal_status_raw": col("legal_status")[i].strip(),
            "legal_status": legal_status(col("legal_status")[i], settings.get("legal_status") or {}),
            **{m: parse_number(col(m)[i]) for m in METRIC_FIELDS},
            "url": col("url")[i].strip(), "source_file": file_names[i],
        })
    raw = pd.DataFrame(rows)
    n_raw = len(raw)
    raw = raw[raw["doc_id"].ne("") | raw["family_id"].ne("")]
    no_text = raw["title"].eq("") & raw["abstract"].eq("")      # 名称も要約も無い行は分類できないので除く
    dropped = int(no_text.sum())
    raw = raw[~no_text]
    if raw.empty:
        raise QaError("名称または要約のある行が 1 件も無い")

    # --- 必須の項目の欠損率（ファミリーにまとめる前の行で見る）
    missing = {
        "名称": float(raw["title"].eq("").mean()), "要約": float(raw["abstract"].eq("").mean()),
        "出願人": float(raw["applicants"].map(len).eq(0).mean()), "日付": float(raw["year"].isna().mean()),
    }

    # --- ファミリー単位にまとめる：代表は国の優先順、次に公開日の早い順
    prio = {c: n for n, c in enumerate(settings.get("family_priority") or ["JP", "US", "EP", "WO"])}
    raw["_rank"] = raw["country"].map(lambda c: prio.get(c, len(prio)))
    raw["_pub"] = raw["publication_date"].map(lambda d: d or date.max)
    raw = raw.sort_values(["family_id", "_rank", "_pub", "doc_id"])
    reps = []
    for fam, g in raw.groupby("family_id", sort=False):
        rep = g.iloc[0].to_dict()
        if len(g) > 1:
            years = g["year"].dropna()
            rep["year"] = int(years.min()) if len(years) else None
            rep["applicants"] = list(dict.fromkeys(a for lst in g["applicants"] for a in lst))
            rep["inventors"] = list(dict.fromkeys(a for lst in g["inventors"] for a in lst))
            rep["cited_by"] = g["cited_by"].max() if g["cited_by"].notna().any() else None
            for s in ("存続", "係属", "消滅"):
                if g["legal_status"].eq(s).any():
                    rep["legal_status"] = s
                    break
            rep["keys"] = sorted({k for ks in g["keys"] for k in ks})
        rep["countries"] = sorted({c for c in g["country"] if c})
        rep["members"] = len(g)
        reps.append(rep)
    corpus = pd.DataFrame(reps).drop(columns=["_rank", "_pub"])
    corpus["year"] = corpus["year"].astype("Int64")
    has_family = "family_id" in have or "family_key" in have
    cap = int(settings.get("max_families", 3000))
    truncated = len(corpus) > cap
    if truncated:   # 新しいものから上限まで
        corpus = corpus.sort_values("year", ascending=False, na_position="last").head(cap)
    corpus = corpus.sort_values(["year", "doc_id"], na_position="last").reset_index(drop=True)

    # --- 使える項目と、実行できる分析
    def filled(series: pd.Series) -> float:
        return float(series.map(lambda v: bool(v) if isinstance(v, (list, str)) else pd.notna(v)).mean())

    fields = {
        "applicant_country": filled(corpus["applicant_countries"]), "cited_by": filled(corpus["cited_by"]),
        "legal_status": float(corpus["legal_status"].ne("不明").mean()), "inventors": filled(corpus["inventors"]),
        "claim_1": filled(corpus["claim_1"]), "ai_summary": filled(corpus["ai_summary"]),
        "competitive_impact": filled(corpus["competitive_impact"]), "ipc": filled(corpus["ipc"]),
    }
    usable = {k: v >= 0.5 for k, v in fields.items()}
    brief = read_json(run.request / "brief.json", {}) or {}
    cap_notes = {
        "P-05": "国籍はリストの列を使う" if usable["applicant_country"]
                else "国籍の列が無いので、上位出願人だけエージェントが調べて付ける（applicant_profile.json）",
        "P-06": None if corpus["country"].ne("").mean() >= 0.5 else "公開国を判別できない",
        "P-11": "被引用数で選ぶ" if usable["cited_by"] else (
            "PatentSight の指標で選ぶ" if usable["competitive_impact"] else "直近 × 主要出願人 × 中心的な課題で選ぶ"),
        "P-13": None if usable["inventors"] else "発明者の列が無い",
        "P-14": None if brief.get("own_company") else "依頼票で自社名が指定されていない",
        "P-15": None if usable["legal_status"] else "権利状態の列が無い",
    }
    capabilities = {}
    for pid in P_ANALYSES:
        skip = pid in ("P-06", "P-13", "P-14", "P-15") and cap_notes.get(pid)
        capabilities[pid] = {"run": not skip, "note": cap_notes.get(pid) or ""}

    counts = Counter(a for lst in corpus["applicants"] for a in lst)
    anchors = (read_json(run.query / "query.json", {}) or {}).get("anchors") or []
    anchor_keys = {norm.key(a): a for a in counts}
    found = [a for a in anchors if norm.key(norm.canonical(a)) in anchor_keys]
    years = corpus["year"].dropna()
    stats = {
        "schema_version": SCHEMA_VERSION,
        "files": [i for _, i in frames],
        "rows_read": n_raw, "dropped_no_text": dropped, "families": len(corpus), "truncated": truncated,
        "max_families": cap,
        "count_unit": "ファミリー" if has_family else "公報（ファミリー ID が無い）",
        "period": [int(years.min()), int(years.max())] if len(years) else None,
        "missing_rate": {k: round(v, 4) for k, v in missing.items()},
        "merge_rate": merge_rates,
        "applicant_source": "現在の権利者（PatentSight の名寄せ）" if applicant_source == "owners" else "出願人（名寄せ後）",
        "field_fill": {k: round(v, 3) for k, v in fields.items()},
        "usable": usable, "capabilities": capabilities,
        "top_applicants": [{"applicant": a, "families": n, "type_guess": norm.org_type(a)}
                           for a, n in counts.most_common(int(settings.get("profile_applicants", 30)))],
        "applicants_total": len(counts),
        "members_per_family": round(float(corpus["members"].mean()), 2),
        "anchors": {"found": found, "missing": [a for a in anchors if a not in found]},
        "unused_columns": sorted({c for _, i in frames for c in i["unused_columns"]}),
    }
    run.archive([run.patent / "corpus.parquet", run.patent / "corpus_stats.json"])
    run.patent.mkdir(parents=True, exist_ok=True)
    corpus.to_parquet(run.patent / "corpus.parquet", index=False)
    write_json(run.patent / "corpus_stats.json", stats)
    run.log("ingest", files=[p.name for p in files], families=len(corpus))
    return stats


def load_corpus(run: Run) -> pd.DataFrame:
    path = run.patent / "corpus.parquet"
    if not path.exists():
        raise QaError("corpus.parquet が無い。先に qa ingest を実行する")
    df = pd.read_parquet(path)
    for c in ("applicants", "applicants_raw", "inventors", "applicant_countries", "countries", "ipc", "cpc", "keys"):
        df[c] = df[c].map(lambda v: [str(x) for x in v] if v is not None else [])
    return df
