"""特許分析の集計と作図（仕様書 2.5、4.5）。

件数・比率・図はここで出す。投入されたリストに無い項目を使う分析は実行せず、理由を analysis_manifest.json に残す。
表は 30_patent/tables/T-*.csv、図は 30_patent/figures/F-*.svg。
"""

from __future__ import annotations

import itertools
import math
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

import pandas as pd

from . import charts
from .common import (AXES, CUSTOM, OTHER, P_ANALYSES, SCHEMA_VERSION, QaError, Run, load_settings, profile_of, read_json,
                     read_jsonl, read_yaml, write_json)
from .ingest import ApplicantNormalizer, load_corpus, parse_date
from .models import LabelRow, Taxonomy, validate

LABEL_ANALYSES = ("P-07", "P-08", "P-09", "P-16")


def pct(a: float, b: float) -> float:
    return round(100.0 * a / b, 1) if b else 0.0


class Out:
    """表・図の書き出しと、実行記録（analysis_manifest.json）。"""

    def __init__(self, run: Run, profile: dict) -> None:
        self.run = run
        self.tables, self.figures = run.patent / "tables", run.patent / "figures"
        req = set(profile.get("required", []))
        self.items: dict[str, dict] = {p: {"name": P_ANALYSES[p][0], "required": p in req, "run": False, "tables": [],
                                           "figures": [], "note": ""} for p in profile["analyses"]}

    def want(self, pid: str) -> bool:
        return pid in self.items

    def table(self, pid: str, tid: str, df: pd.DataFrame, title: str) -> None:
        self.tables.mkdir(parents=True, exist_ok=True)
        df.to_csv(self.tables / f"{tid}.csv", index=False, encoding="utf-8-sig")
        self.items[pid]["run"] = True
        self.items[pid]["tables"].append({"id": tid, "title": title, "rows": len(df), "columns": list(df.columns)})

    def figure(self, pid: str, fid: str, title: str, key: list | None = None) -> Path:
        """key：図の中の番号と名前の対応（[番号, 名前, 色]）。レポートが図の下に一覧で出す。"""
        self.items[pid]["figures"].append({"id": fid, "title": title, **({"key": key} if key else {})})
        return self.figures / f"{fid}.svg"

    def note(self, pid: str, text: str) -> None:
        cur = self.items[pid]["note"]
        self.items[pid]["note"] = f"{cur} {text}".strip()

    def skip(self, pid: str, reason: str) -> None:
        self.items[pid].update(run=False, note=reason)


def load_labels(run: Run, corpus_ids: set[str]) -> tuple[pd.DataFrame, dict]:
    """30_patent/labels/*.jsonl を読み、分類の定義に無いラベルを「その他」に寄せる。"""
    tax_raw = read_json(run.patent / "taxonomy.json")
    files = sorted((run.patent / "labels").glob("*.jsonl")) if (run.patent / "labels").exists() else []
    info = {"files": len(files), "rows": 0, "unknown_labels": {}, "unknown_docs": 0, "invalid_rows": 0}
    if not tax_raw or not files:
        return pd.DataFrame(), info
    tax, errs = validate(Taxonomy, tax_raw)
    if errs:
        raise QaError("taxonomy.json の形が正しくない：" + "；".join(errs))
    axes = {**AXES, **({CUSTOM: tax.custom_axis or "固有の軸"} if tax.axes.get(CUSTOM) else {})}
    names = {ax: {lab.name for lab in tax.axes.get(ax, [])} for ax in axes}
    rows: dict[str, dict] = {}
    unknown: Counter = Counter()
    for f in files:
        for raw in read_jsonl(f):
            row, e = validate(LabelRow, raw)
            if e:
                info["invalid_rows"] += 1
                continue
            if row.doc_id not in corpus_ids:
                info["unknown_docs"] += 1
                continue
            rec = {"doc_id": row.doc_id, "relevant": row.relevant, "confidence": row.confidence}
            for ax in axes:
                labs = []
                for lab in getattr(row, ax)[:2]:
                    if lab not in names[ax]:
                        unknown[f"{axes[ax]}：{lab}"] += 1
                        lab = OTHER
                    if lab not in labs:
                        labs.append(lab)
                rec[ax] = labs or [OTHER]
            rows[row.doc_id] = rec
    info["rows"] = len(rows)
    info["unknown_labels"] = dict(unknown.most_common(20))
    return pd.DataFrame(list(rows.values())), info


def _window_stats(ex: pd.DataFrame) -> dict:
    """出願人別の延べ件数から、上位の割合と HHI を出す。"""
    counts = ex["applicants"].value_counts()
    total = int(counts.sum())
    shares = counts / total * 100 if total else counts
    return {"上位3社の割合(%)": round(float(shares.head(3).sum()), 1),
            "上位10社の割合(%)": round(float(shares.head(10).sum()), 1),
            "HHI": int(round(float((shares ** 2).sum()))), "出願人数": int(len(counts)), "延べ件数": total}


def analyze(run: Run, profile: str | None = None) -> dict:
    cfg = load_settings()
    prof = profile_of(run, profile)
    font = charts.setup()
    df = load_corpus(run)
    stats = read_json(run.patent / "corpus_stats.json", {}) or {}
    usable = stats.get("usable", {})
    brief = read_json(run.request / "brief.json", {}) or {}
    slog = read_yaml(run.inbox / "search_log.yaml", {}) or {}
    out = Out(run, prof)
    run.archive([run.patent / "analysis_manifest.json", run.patent / "tables"])

    # --- 期間の決め方（集計の規則）
    searched = parse_date(str(slog.get("searched_on", ""))) or date.today()
    months = searched.year * 12 + (searched.month - 1) - int(cfg.get("unpublished_months", 18))
    partial_from = months // 12
    df = df[df["year"].notna()].copy()
    df["year"] = df["year"].astype(int)
    if df.empty:
        raise QaError("年を判別できた文献が無い")
    y_max = min(int(df["year"].max()), searched.year)
    scope = (brief.get("scope") or {}).get("period") or []
    y_min = int(scope[0]) if scope else max(int(df["year"].min()), y_max - int(cfg.get("max_period_years", 25)) + 1)
    df = df[(df["year"] >= y_min) & (df["year"] <= y_max)]
    last_full = min(partial_from - 1, y_max)
    n_full = last_full - y_min + 1
    half = y_min + max(n_full // 2, 0)                       # 後期の最初の年
    recent_start = last_full - int(cfg.get("recent_years", 5)) + 1
    feature_start = last_full - int(cfg.get("recent_feature_years", 3)) + 1
    years = list(range(y_min, y_max + 1))

    def period_of(y: int) -> str:
        if y > last_full:
            return "未公開分を含む年"
        return "前期" if y < half else "後期"

    # --- ラベルの取込。適合が no の文献はすべての集計から除く
    labels, label_info = load_labels(run, set(df["doc_id"]))
    labeled = False
    if not labels.empty:
        labels.to_parquet(run.patent / "labels.parquet", index=False)
        df = df.merge(labels, on="doc_id", how="left")
        labeled = True
    else:
        df["relevant"] = None
    n_before = len(df)
    df = df[df["relevant"].fillna("unknown") != "no"].copy()
    removed = n_before - len(df)
    df["period"] = df["year"].map(period_of)
    lab = df[df["relevant"].isin(["yes", "borderline"])].copy() if labeled else pd.DataFrame()
    ex = df.explode("applicants").dropna(subset=["applicants"])
    ex = ex[ex["applicants"].astype(str).str.strip() != ""]
    full = ex[ex["year"] <= last_full]
    unit = "ファミリー" if str(stats.get("count_unit", "")).startswith("ファミリー") else "公報"

    # ------------------------------------------------------------------ P-01 出願件数の推移
    by_year = df.groupby("year").size().reindex(years, fill_value=0)
    out.table("P-01", "T-P01", pd.DataFrame({"年": years, "件数": by_year.values,
                                             "未公開分を含む": [y > last_full for y in years]}), "出願件数の推移")
    charts.year_columns(out.figure("P-01", "F-P01", "出願件数の推移"), years, {"件数": by_year.tolist()},
                        f"件数（{unit}）", partial_from=last_full + 1)

    # ------------------------------------------------------------------ P-02 参入者の推移、ライフサイクル図
    first_year = ex.groupby("applicants")["year"].min()
    rows = []
    for y in years:
        apps = set(ex.loc[ex["year"] == y, "applicants"])
        new = sum(1 for a in apps if first_year[a] == y)
        rows.append({"年": y, "出願人数": len(apps), "新規参入": new, "継続": len(apps) - new,
                     "件数": int(by_year[y]), "未公開分を含む": y > last_full})
    t02 = pd.DataFrame(rows)
    out.table("P-02", "T-P02", t02, "参入者の推移")
    charts.year_columns(out.figure("P-02", "F-P02a", "出願人数の推移（新規参入と継続）"), years,
                        {"継続": t02["継続"].tolist(), "新規参入": t02["新規参入"].tolist()}, "出願人数",
                        partial_from=last_full + 1)
    t02f = t02[~t02["未公開分を含む"]]
    if len(t02f) >= 3:
        charts.trajectory(out.figure("P-02", "F-P02b", "ライフサイクル図（出願人数 × 出願件数）"),
                          t02f["出願人数"].tolist(), t02f["件数"].tolist(), t02f["年"].tolist(),
                          "出願人数", f"件数（{unit}）")
    out.note("P-02", "新規参入は、その年に初めて母集団に現れた出願人。ライフサイクル図は未公開分を含む年を除く。")

    # ------------------------------------------------------------------ P-03 出願人ランキング
    total = ex["applicants"].value_counts()
    recent = ex[ex["year"] >= recent_start]["applicants"].value_counts()
    rank_total = total.rank(method="min", ascending=False).astype(int)
    rank_recent = recent.rank(method="min", ascending=False).astype(int)
    n_total, n_recent = int(total.sum()), int(recent.sum())
    quality = None
    if usable.get("competitive_impact"):
        quality = ex.groupby("applicants")["competitive_impact"].agg(["sum", "mean"])
    rows = []
    for a in total.head(30).index:
        t, r = int(total[a]), int(recent.get(a, 0))
        rt, rr = int(rank_total[a]), int(rank_recent[a]) if a in rank_recent else None
        st, sr = pct(t, n_total), pct(r, n_recent)
        fy = int(first_year[a])
        if fy >= recent_start:
            pos = "新規参入"
        elif rt <= 5 and rr is not None and rr <= 5:
            pos = "先行"
        elif rt <= 10 and sr <= st / 2:
            pos = "後退"
        elif rt >= 6 and rr is not None and rr <= rt - 3:
            pos = "追随"
        else:
            pos = ""
        row = {"順位": rt, "出願人": a, "件数": t, "割合(%)": st, "直近の件数": r, "直近の割合(%)": sr,
               "直近の順位": rr if rr is not None else "", "最初の出願年": fy, "位置づけ": pos}
        if quality is not None:
            row["Competitive Impact 合計"] = round(float(quality.loc[a, "sum"]), 1)
            row["Competitive Impact 平均"] = round(float(quality.loc[a, "mean"]), 2)
        rows.append(row)
    t03 = pd.DataFrame(rows)
    out.table("P-03", "T-P03", t03, "出願人ランキング")
    top = t03.head(int(cfg.get("top_applicants", 15)))
    charts.rank_bars(out.figure("P-03", "F-P03", "出願人ランキング"), top["出願人"].tolist(), top["件数"].tolist(),
                     f"件数（{unit}、共同出願は各出願人に 1 件）", inner=top["直近の件数"].tolist(),
                     labels=("累計", f"うち {recent_start} 年以降"))
    out.note("P-03", f"直近は {recent_start} 年以降（未公開分を含む年を含む）。出願人は{stats.get('applicant_source', '')}。")

    # ------------------------------------------------------------------ P-04 集中度とその推移
    win = int(cfg.get("concentration_window", 3))
    rows = [{"期間": f"{y_min}〜{y_max}（全期間）", **_window_stats(ex)}]
    starts = list(range(last_full - win + 1, y_min - 1, -win))[::-1]
    for s in starts:
        w = full[(full["year"] >= s) & (full["year"] <= s + win - 1)]
        if len(w):
            rows.append({"期間": f"{s}〜{s + win - 1}", **_window_stats(w)})
    t04 = pd.DataFrame(rows)
    out.table("P-04", "T-P04", t04, "集中度とその推移")
    seg = t04.iloc[1:]
    if len(seg) >= 2:
        charts.lines(out.figure("P-04", "F-P04", "上位出願人への集中度の推移"), seg["期間"].tolist(),
                     {"上位 3 社": seg["上位3社の割合(%)"].tolist(), "上位 10 社": seg["上位10社の割合(%)"].tolist()},
                     "出願に占める割合（%）")
    out.note("P-04", "割合の分母は延べ件数。区間は未公開分を含む年を除いて区切る。出願に占める割合であり、市場シェアではない。")

    # ------------------------------------------------------------------ P-05 出願人の種別と国籍
    norm = ApplicantNormalizer(cfg, {})
    profile = {p["applicant"]: p for p in (read_json(run.patent / "applicant_profile.json", {}) or {}).get("profiles", [])}
    ex5 = ex.copy()
    ex5["種別"] = ex5["applicants"].map(lambda a: (profile.get(a) or {}).get("type") or norm.org_type(a))
    periods = [("前期", ex5[ex5["period"] == "前期"]), ("後期", ex5[ex5["period"] == "後期"]), ("全期間", ex5)]
    types = ["企業", "大学・公的機関", "個人"]
    rows = [{"期間": p, "種別": t, "件数": int((d["種別"] == t).sum()), "割合(%)": pct((d["種別"] == t).sum(), len(d))}
            for p, d in periods for t in types]
    t05t = pd.DataFrame(rows)
    out.table("P-05", "T-P05-type", t05t, "出願人の種別の構成")
    live_t = [t for t in types if t05t[t05t["種別"] == t]["件数"].sum() > 0]
    charts.share_bars(out.figure("P-05", "F-P05-type", "出願人の種別の構成"), [p for p, _ in periods], live_t,
                      [[float(t05t[(t05t["期間"] == p) & (t05t["種別"] == t)]["割合(%)"].iloc[0]) for t in live_t]
                       for p, _ in periods], [charts.SERIES[types.index(t)] for t in live_t])
    if usable.get("applicant_country"):
        cx = df.explode("applicant_countries").rename(columns={"applicant_countries": "国"})
        cx["国"] = cx["国"].fillna("").replace("", "不明")
        source = "リストの列"
    else:
        cx = ex5.copy()
        cx["国"] = cx["applicants"].map(lambda a: (profile.get(a) or {}).get("country") or "不明")
        covered = pct((cx["国"] != "不明").sum(), len(cx))
        source = (f"推定。エージェントが確認した上位 {len(profile)} 社、延べ件数の {covered}% を対象" if profile
                  else "未確認（applicant_profile.json が無い）")
    known = cx[cx["国"] != "不明"]["国"].value_counts()
    shown = [c for c in known.index if c in charts.COUNTRY_SLOT][:6]
    shown.sort(key=lambda c: charts.COUNTRY_SLOT[c])
    cats = shown + ["その他", "不明"]
    cx["区分"] = cx["国"].map(lambda c: c if c in shown else ("不明" if c == "不明" else "その他"))
    cperiods = [("前期", cx[cx["period"] == "前期"]), ("後期", cx[cx["period"] == "後期"]), ("全期間", cx)]
    rows = [{"期間": p, "国": c, "件数": int((d["区分"] == c).sum()), "割合(%)": pct((d["区分"] == c).sum(), len(d))}
            for p, d in cperiods for c in cats]
    t05c = pd.DataFrame(rows)
    out.table("P-05", "T-P05-country", t05c, "出願人の国籍の構成")
    if known.sum() > 0:
        color_of = {**{c: charts.SERIES[charts.COUNTRY_SLOT[c]] for c in shown}, "その他": charts.NEUTRAL, "不明": "#e1e0d9"}
        live = [c for c in cats if t05c[t05c["国"] == c]["件数"].sum() > 0]
        charts.share_bars(out.figure("P-05", "F-P05-country", "出願人の国籍の構成"), [p for p, _ in cperiods], live,
                          [[float(t05c[(t05c["期間"] == p) & (t05c["国"] == c)]["割合(%)"].iloc[0]) for c in live]
                           for p, _ in cperiods], [color_of[c] for c in live])
    out.note("P-05", f"国籍の出所：{source}。種別は名称の規則と、エージェントが確認した上位出願人の情報による。"
                     f"前期は {y_min}〜{half - 1} 年、後期は {half}〜{last_full} 年。")

    # ------------------------------------------------------------------ P-06 出願先の国
    if stats.get("capabilities", {}).get("P-06", {}).get("run", True):
        cc = df.explode("countries")["countries"].replace("", pd.NA).dropna().value_counts()
        t06 = pd.DataFrame({"国": cc.index, "件数": cc.values, "割合(%)": [pct(v, len(df)) for v in cc.values]})
        out.table("P-06", "T-P06", t06, "公開国の分布")
        top6 = t06.head(10)
        charts.rank_bars(out.figure("P-06", "F-P06", "公開国の分布"), top6["国"].tolist(), top6["件数"].tolist(),
                         f"件数（{unit}）")
        if float(stats.get("members_per_family", 1)) < 1.05:
            out.note("P-06", "リストがファミリー単位にまとめられているため、代表の公報の国だけを数えている。出願先の広がりは読めない。")
    else:
        out.skip("P-06", stats["capabilities"]["P-06"]["note"])

    # ------------------------------------------------------------------ ラベルを使う分析
    if not labeled or lab.empty:
        for pid in LABEL_ANALYSES:
            out.skip(pid, "ラベル付けが済んでいない（30_patent/labels/ が空）")
    else:
        lab_full = lab[lab["year"] <= last_full]
        exploded = {ax: lab.explode(ax) for ax in AXES}

        # ---- P-07 ラベル別の構成と推移
        yearly = []
        for ax, ja in AXES.items():
            e = exploded[ax]
            n_all, e1, e2 = len(e), e[e["period"] == "前期"], e[e["period"] == "後期"]
            rows = []
            for name, c in e[ax].value_counts().items():
                c1, c2 = int((e1[ax] == name).sum()), int((e2[ax] == name).sum())
                p1, p2 = pct(c1, len(e1)), pct(c2, len(e2))
                rows.append({"ラベル": name, "件数": int(c), "構成比(%)": pct(c, n_all), "前期の件数": c1,
                             "前期の構成比(%)": p1, "後期の件数": c2, "後期の構成比(%)": p2,
                             "増減(pt)": round(p2 - p1, 1)})
            t = pd.DataFrame(rows)
            out.table("P-07", f"T-P07-{ax}", t, f"{ja}のラベル別の構成と推移")
            charts.paired_bars(out.figure("P-07", f"F-P07-{ax}", f"{ja}の構成比（前期と後期）"), t["ラベル"].tolist(),
                               t["前期の構成比(%)"].tolist(), t["後期の構成比(%)"].tolist(), "構成比（%）",
                               (f"前期（{y_min}〜{half - 1}）", f"後期（{half}〜{last_full}）"))
            g = e.groupby(["year", ax]).size().reset_index(name="件数")
            g.insert(0, "軸", ja)
            yearly.append(g.rename(columns={"year": "年", ax: "ラベル"}))
        out.table("P-07", "T-P07-year", pd.concat(yearly, ignore_index=True), "ラベル別の年次件数")
        out.note("P-07", "構成比の分母はその軸のラベルの延べ数。1 文献に最大 2 ラベル。")

        # ---- P-08 課題 × 解決手段
        cross = lab.explode("problem").explode("solution")
        m = cross.groupby(["problem", "solution"]).size().unstack(fill_value=0)
        prob = [p for p in exploded["problem"]["problem"].value_counts().index if p in m.index]
        sol = [s for s in exploded["solution"]["solution"].value_counts().index if s in m.columns]
        m = m.reindex(index=prob, columns=sol, fill_value=0)
        core = m.drop(index=[OTHER], errors="ignore").drop(columns=[OTHER], errors="ignore")
        cells = sorted(core.values.flatten().tolist())
        hot = cells[min(len(cells) - 1, int(math.ceil(float(cfg.get("hot_percentile", 0.9)) * len(cells))) - 1)] if cells else 0
        sparse = int(cfg.get("sparse_max", 1))
        rows = []
        for p in prob:
            for s in sol:
                v = int(m.loc[p, s])
                cls = ""
                if OTHER not in (p, s):
                    cls = "激戦" if v >= max(hot, sparse + 1) else ("手薄" if v <= sparse else "")
                rows.append({"課題": p, "解決手段": s, "件数": v, "区分": cls})
        out.table("P-08", "T-P08", pd.DataFrame(rows), "課題 × 解決手段のクロス集計")
        charts.heatmap(out.figure("P-08", "F-P08", "課題 × 解決手段"), prob, sol,
                       [[float(m.loc[p, s]) for s in sol] for p in prob], xlabel="解決手段", ylabel="課題")
        out.note("P-08", f"激戦は件数 {max(hot, sparse + 1)} 件以上（「その他」を除くセルの上位 10%）、手薄は {sparse} 件以下。"
                         "手薄なセルは、未着手なのか価値が無いのかを区別できない。")

        # ---- P-09 出願人 × 課題／解決手段
        lex = lab.explode("applicants").dropna(subset=["applicants"])
        top_app = lex["applicants"].value_counts().head(int(cfg.get("matrix_applicants", 10)))
        for ax in ("problem", "solution"):
            e = lex[lex["applicants"].isin(top_app.index)].explode(ax)
            order = [x for x in exploded[ax][ax].value_counts().index]
            rows, matrix = [], []
            for a in top_app.index:
                ea = e[e["applicants"] == a]
                e1, e2 = ea[ea["period"] == "前期"], ea[ea["period"] == "後期"]
                line = []
                for name in order:
                    c = int((ea[ax] == name).sum())
                    p1, p2 = pct((e1[ax] == name).sum(), len(e1)), pct((e2[ax] == name).sum(), len(e2))
                    rows.append({"出願人": a, "ラベル": name, "件数": c, "構成比(%)": pct(c, len(ea)),
                                 "前期の構成比(%)": p1, "後期の構成比(%)": p2, "増減(pt)": round(p2 - p1, 1)})
                    line.append(pct(c, len(ea)))
                matrix.append(line)
            out.table("P-09", f"T-P09-{ax}", pd.DataFrame(rows), f"出願人 × {AXES[ax]}")
            charts.heatmap(out.figure("P-09", f"F-P09-{ax}", f"出願人別の{AXES[ax]}の構成比（%）"),
                           top_app.index.tolist(), order, matrix, vmax=100, xlabel=AXES[ax])
        out.note("P-09", "値は出願人ごとの構成比（%）。ラベル付きの文献が多い順に上位の出願人を示す。")

        # ---- P-16 上位出願人どうしの重なり
        min_docs = int(cfg.get("overlap_min_docs", 10))
        eligible = [a for a, c in top_app.items() if c >= min_docs]
        if len(eligible) >= 3:
            vecs = {}
            for a in eligible:
                ea = lex[lex["applicants"] == a]
                v = []
                for ax in ("problem", "solution"):
                    cnt = ea.explode(ax)[ax].value_counts()
                    tot = cnt.sum() or 1
                    v += [cnt.get(name, 0) / tot for name in exploded[ax][ax].value_counts().index]
                vecs[a] = v

            def cos(u: list[float], w: list[float]) -> float:
                nu, nw = math.sqrt(sum(x * x for x in u)), math.sqrt(sum(x * x for x in w))
                return sum(x * y for x, y in zip(u, w)) / (nu * nw) if nu and nw else 0.0

            hi, lo = float(cfg.get("overlap_high", 0.7)), float(cfg.get("overlap_low", 0.3))
            rows = []
            sim = {a: {} for a in eligible}
            for a, b in itertools.combinations(eligible, 2):
                s = round(cos(vecs[a], vecs[b]), 2)
                sim[a][b] = sim[b][a] = s
                rows.append({"出願人A": a, "出願人B": b, "類似度": s,
                             "区分": "正面から競う" if s >= hi else ("すみ分け" if s <= lo else "")})
            t16 = pd.DataFrame(rows).sort_values("類似度", ascending=False)
            out.table("P-16", "T-P16", t16, "上位出願人どうしの重なり")
            matrix = [[sim[a][b] if i > j else None for j, b in enumerate(eligible)] for i, a in enumerate(eligible)]
            charts.heatmap(out.figure("P-16", "F-P16", "上位出願人どうしの重なり（類似度）"), eligible[1:], eligible[:-1],
                           [r[:-1] for r in matrix[1:]], fmt="{:.2f}", vmax=1.0)
            out.note("P-16", f"課題と解決手段のラベル構成比を並べたベクトルのコサイン類似度。ラベル付きの文献が {min_docs} 件以上の"
                             f"出願人が対象。{hi} 以上を「正面から競う」、{lo} 以下を「すみ分け」の候補とする。")
        else:
            out.skip("P-16", f"ラベル付きの文献が {min_docs} 件以上ある出願人が 3 社に満たない")

    # ------------------------------------------------------------------ P-10 直近の出願の特徴
    newcomers = [a for a, y in first_year.items() if y >= feature_start]
    rec = ex[ex["applicants"].isin(newcomers)]["applicants"].value_counts()
    out.table("P-10", "T-P10-applicants",
              pd.DataFrame({"出願人": rec.index, "件数": rec.values,
                            "最初の出願年": [int(first_year[a]) for a in rec.index]}).head(30),
              f"{feature_start} 年以降に新しく現れた出願人")
    if labeled and not lab.empty:
        rows = []
        for ax, ja in AXES.items():
            e = lab.explode(ax)
            r, b = e[e["year"] >= feature_start], e[e["year"] < feature_start]
            for name in e[ax].value_counts().index:
                pr, pb = pct((r[ax] == name).sum(), len(r)), pct((b[ax] == name).sum(), len(b))
                rows.append({"軸": ja, "ラベル": name, "直近の件数": int((r[ax] == name).sum()), "直近の構成比(%)": pr,
                             "それ以前の構成比(%)": pb, "増減(pt)": round(pr - pb, 1)})
        out.table("P-10", "T-P10-labels", pd.DataFrame(rows).sort_values("増減(pt)", ascending=False),
                  f"{feature_start} 年以降に増えたラベル")
    out.note("P-10", f"直近は {feature_start} 年以降。{last_full + 1} 年以降は未公開の出願があるため、件数は今後増える。")

    # ------------------------------------------------------------------ P-11 注目特許
    n_pick = int(cfg.get("notable_patents", 15))
    metric = "cited_by" if usable.get("cited_by") else ("competitive_impact" if usable.get("competitive_impact") else None)
    if metric:
        ja = "被引用数" if metric == "cited_by" else "Competitive Impact"
        a = df.sort_values(metric, ascending=False).head(n_pick // 2 + 1).assign(選定理由=f"{ja}が全期間で上位")
        b = df[(df["year"] >= recent_start) & ~df["doc_id"].isin(a["doc_id"])] \
            .sort_values(metric, ascending=False).head(n_pick - len(a)).assign(選定理由=f"{recent_start} 年以降で{ja}が上位")
        picks = pd.concat([a, b])
        basis = f"{ja}で選定（全期間の上位と、{recent_start} 年以降の上位）"
    else:
        cand = df[df["year"] >= recent_start]
        lead = set(total.head(5).index)
        cand = cand[cand["applicants"].map(lambda xs: bool(lead & set(xs)))]
        if labeled and "problem" in cand.columns and not lab.empty:
            main = lab.explode("problem")["problem"].value_counts()
            main = [p for p in main.index if p != OTHER][:2]
            cand = cand[cand["problem"].map(lambda xs: isinstance(xs, list) and bool(set(main) & set(xs)))]
        picks = cand.sort_values("year", ascending=False).head(n_pick).assign(選定理由="直近 × 主要出願人 × 中心的な課題")
        basis = "被引用数も指標も無いため、直近 × 主要出願人 × 中心的な課題で選定"

    def join(v) -> str:
        return "；".join(v) if isinstance(v, list) else ""

    t11 = pd.DataFrame({
        "文献番号": picks["doc_id"], "名称": picks["title"], "出願人": picks["applicants"].map(join), "年": picks["year"],
        "被引用数": picks["cited_by"].map(lambda v: "" if pd.isna(v) else int(v)),
        "Competitive Impact": picks["competitive_impact"].map(lambda v: "" if pd.isna(v) else round(float(v), 1)),
        "課題": picks["problem"].map(join) if "problem" in picks.columns else "",
        "解決手段": picks["solution"].map(join) if "solution" in picks.columns else "",
        "選定理由": picks["選定理由"], "URL": picks["url"],
    })
    out.table("P-11", "T-P11", t11, "注目特許リスト")
    out.note("P-11", basis + "。被引用数は古い文献ほど多くなりやすい。")

    # ------------------------------------------------------------------ P-12 共同出願
    pairs: Counter = Counter()
    for apps in df["applicants"]:
        for a, b in itertools.combinations(sorted(set(apps)), 2):
            pairs[(a, b)] += 1
    if pairs:
        out.table("P-12", "T-P12", pd.DataFrame([{"出願人A": a, "出願人B": b, "件数": c}
                                                 for (a, b), c in pairs.most_common(20)]), "共同出願の関係")
    else:
        out.skip("P-12", "共同出願が無い")

    # ------------------------------------------------------------------ P-13 主要な発明者
    if usable.get("inventors"):
        inv = df.explode("inventors").dropna(subset=["inventors"])
        inv = inv[inv["inventors"].astype(str).str.strip() != ""]
        g = inv.groupby("inventors").agg(件数=("doc_id", "size"), 最初の年=("year", "min"), 最後の年=("year", "max"))
        main_app: dict[str, Counter] = defaultdict(Counter)
        for name, apps in zip(inv["inventors"], inv["applicants"]):
            main_app[name].update(apps[:1])
        g["主な出願人"] = [main_app[n].most_common(1)[0][0] if main_app[n] else "" for n in g.index]
        g = g.sort_values("件数", ascending=False).head(20).reset_index().rename(columns={"inventors": "発明者"})
        out.table("P-13", "T-P13", g[["発明者", "主な出願人", "件数", "最初の年", "最後の年"]], "主要な発明者")
        out.note("P-13", "発明者の名寄せはしていない。表記ゆれで同じ人が別々に数えられている可能性がある。")
    else:
        out.skip("P-13", "発明者の列が無い")

    # ------------------------------------------------------------------ P-14 自社の位置
    own = brief.get("own_company")
    if own:
        key = norm.key(own)
        match = next((a for a in total.index if norm.key(a) == key), None)
        focus = list(dict.fromkeys(([match] if match else []) + total.head(5).index.tolist()))
        rows = []
        for a in focus:
            row = {"出願人": a, "自社": a == match, "件数": int(total[a]), "順位": int(rank_total[a]),
                   "直近の件数": int(recent.get(a, 0)), "直近の順位": int(rank_recent[a]) if a in rank_recent else ""}
            if labeled and not lab.empty:
                la = lab[lab["applicants"].map(lambda xs: a in xs)]
                for ax, ja in (("problem", "課題"), ("solution", "解決手段")):
                    cnt = la.explode(ax)[ax].value_counts().head(3)
                    row[f"主な{ja}"] = "；".join(f"{n}（{pct(c, cnt.sum())}%）" for n, c in cnt.items())
            rows.append(row)
        out.table("P-14", "T-P14", pd.DataFrame(rows), "自社と上位出願人の比較")
        if not match:
            out.note("P-14", f"母集団に「{own}」の出願が見つからない（0 件、または名寄せの漏れ）。")
    else:
        out.skip("P-14", "依頼票で自社名が指定されていない")

    # ------------------------------------------------------------------ P-15 権利の状態
    if usable.get("legal_status"):
        st = df["legal_status"].value_counts()
        out.table("P-15", "T-P15-status", pd.DataFrame({"状態": st.index, "件数": st.values,
                                                        "割合(%)": [pct(v, len(df)) for v in st.values]}), "権利の状態の構成")
        alive = ex[ex["legal_status"] == "存続"]["applicants"].value_counts().head(15)
        t15 = pd.DataFrame({"出願人": alive.index, "存続中の件数": alive.values,
                            "全件数": [int(total[a]) for a in alive.index]})
        out.table("P-15", "T-P15-applicants", t15, "出願人別の存続中の件数")
        if len(t15):
            charts.rank_bars(out.figure("P-15", "F-P15", "出願人別の存続中の件数"), t15["出願人"].tolist(),
                             t15["存続中の件数"].tolist(), f"存続中の件数（{unit}）")
        out.note("P-15", "権利状態はリストの値を「存続／係属／消滅／不明」に読み替えたもの。代表の公報の状態であり、国ごとの状態は見ていない。")
    else:
        out.skip("P-15", "権利状態の列が無い")

    # ------------------------------------------------------------------ 俯瞰版で足す分析（P-17〜P-25）
    from .analyze_overview import NEW, run_overview
    if any(out.want(p) for p in NEW):
        run_overview(out, cfg, df, lab if labeled and not lab.empty else None, read_json(run.patent / "taxonomy.json", {}) or {},
                     {"y_min": y_min, "last_full": last_full, "half": half, "recent_start": recent_start,
                      "feature_start": feature_start, "starts": starts, "win": win}, usable, unit)

    manifest = {
        "schema_version": SCHEMA_VERSION, "font": font, "profile": {"id": prof["id"], "name": prof["name"]},
        "period": {"from": y_min, "to": y_max, "last_full_year": last_full, "first_half": [y_min, half - 1],
                   "second_half": [half, last_full], "recent_from": recent_start, "recent_feature_from": feature_start,
                   "searched_on": searched.isoformat()},
        "population": {"families": int(len(df)), "excluded_as_noise": int(removed), "unit": unit,
                       "labeled": int(len(lab)) if labeled else 0, "applicants": int(len(total))},
        "labels": label_info, "analyses": out.items,
    }
    write_json(run.patent / "analysis_manifest.json", manifest)
    run.log("analyze", families=len(df), ran=[p for p, i in out.items.items() if i["run"]])
    return manifest
