"""俯瞰版で足す特許分析（仕様書 2.5 の P-17〜P-25）。

qa.analyze.analyze から呼ばれる。プロファイルに入っている分析だけを実行し、既存の P-01〜P-16 の表と図には触れない。
「直近」は recent_feature_years（既定 3 年）で、未公開の出願を含む年を含む。件数ではなく割合で比べる。
"""

from __future__ import annotations

import pandas as pd

from . import charts
from .common import CUSTOM, OTHER

NEW = ("P-17", "P-18", "P-19", "P-20", "P-21", "P-22", "P-23", "P-24", "P-25")
NEED_LABELS = ("P-17", "P-18", "P-19", "P-20", "P-21", "P-23", "P-25")


def pct(a: float, b: float) -> float:
    return round(100.0 * a / b, 1) if b else 0.0


def _top3(apps: pd.Series) -> float:
    return pct(apps.head(3).sum(), apps.sum())


def run_overview(out, cfg: dict, df: pd.DataFrame, lab: pd.DataFrame | None, tax: dict, period: dict,
                 usable: dict, unit: str) -> None:
    """out：qa.analyze.Out。df：ノイズを除いた母集団。lab：ラベル付きの文献（無ければ None）。tax：taxonomy.json。"""
    y_min, last_full, half = period["y_min"], period["last_full"], period["half"]
    recent, feat, starts, win = period["recent_start"], period["feature_start"], period["starts"], period["win"]
    wlabel = {s: f"{s}〜{s + win - 1}" for s in starts}
    wshort = {s: f"{s % 100:02d}–\n{(s + win - 1) % 100:02d}" for s in starts}

    def window_of(y: int):
        return next((s for s in starts if s <= y <= s + win - 1), None)

    if lab is None or lab.empty:
        for pid in NEED_LABELS:
            if out.want(pid):
                out.skip(pid, "ラベル付けが済んでいない（30_patent/labels/ が空）")
        lab = None
    else:
        lab = lab.copy()
        lab["win"] = lab["year"].map(window_of)
    df = df.copy()
    df["win"] = df["year"].map(window_of)
    ex = df.explode("applicants").dropna(subset=["applicants"])
    ex = ex[ex["applicants"].astype(str).str.strip() != ""]
    total = ex["applicants"].value_counts()
    first_year = ex.groupby("applicants")["year"].min()
    custom_name = (tax or {}).get("custom_axis") or "固有の軸"
    has_custom = lab is not None and CUSTOM in lab.columns and bool((tax or {}).get("axes", {}).get(CUSTOM))
    axis_ja = {"problem": "課題", "solution": "解決手段", CUSTOM: custom_name}

    def order_of(ax: str) -> list[str]:
        return [x for x in lab.explode(ax)[ax].value_counts().index if x != OTHER]

    # ------------------------------------------------------------------ P-17 競争の焦点の移り変わり（課題の種類）
    if out.want("P-17") and lab is not None:
        groups = {l.get("name"): l.get("group") for l in (tax or {}).get("axes", {}).get("problem", []) if l.get("group")}
        if len(set(groups.values())) < 2 or len(starts) < 2:
            out.skip("P-17", "課題のラベルに種類（group）が 2 つ以上付いていない、または区間が 2 つに満たない")
        else:
            pe = lab.explode("problem")
            pe = pe[pe["problem"].isin(groups) & pe["win"].notna()].assign(種類=lambda d: d["problem"].map(groups))
            types = list(dict.fromkeys(groups.values()))
            rows, shares, counts = [], [], []
            for s in starts:
                w = pe[pe["win"] == s]["種類"].value_counts()
                n = int(w.sum())
                counts.append(n)
                shares.append([pct(w.get(t, 0), n) for t in types])
                rows += [{"区間": wlabel[s], "種類": t, "件数": int(w.get(t, 0)), "構成比(%)": pct(w.get(t, 0), n)} for t in types]
            out.table("P-17", "T-P17", pd.DataFrame(rows), "課題の種類の構成比の推移")
            charts.stacked_share(out.figure("P-17", "F-P17", "競争の焦点の移り変わり（課題の種類）"), [wlabel[s] for s in starts],
                                 types, shares, counts, "課題の種類の構成比（%）")
            out.note("P-17", f"課題のラベルを種類にまとめ、{win} 年ごとの構成比を出した。種類は分類の定義（taxonomy.json の group）による。"
                             "未公開の出願を含む年は区間に入れていない。")

    # ------------------------------------------------------------------ P-18 機会マップ（上位への集中 × 直近比率）
    if out.want("P-18") and lab is not None:
        cross = lab.explode("problem").explode("solution")
        cross = cross[cross["problem"].notna() & cross["solution"].notna()]
        units = [("problem", "課題", lab.explode("problem").rename(columns={"problem": "k"}), int(cfg.get("opp_min_docs", 10))),
                 ("solution", "解決手段", lab.explode("solution").rename(columns={"solution": "k"}), int(cfg.get("opp_min_docs", 10))),
                 ("cross", "課題 × 解決手段", cross.assign(k=cross["problem"] + " × " + cross["solution"]),
                  int(cfg.get("opp_min_docs_cross", 8)))]
        if has_custom:
            cp = lab.explode(CUSTOM).explode("problem")
            cp = cp[cp[CUSTOM].notna() & cp["problem"].notna()]
            units += [(CUSTOM, custom_name, lab.explode(CUSTOM).rename(columns={CUSTOM: "k"}), int(cfg.get("opp_min_docs", 10))),
                      ("custom-problem", f"{custom_name} × 課題", cp.assign(k=cp[CUSTOM] + " × " + cp["problem"]),
                       int(cfg.get("opp_min_docs_cross", 8)))]
        notes = []
        for key, ja, frame, min_n in units:
            frame = frame[frame["k"].notna() & ~frame["k"].astype(str).str.contains(OTHER)]
            if frame.empty:
                continue
            base = pct((frame["year"] >= feat).sum(), len(frame))
            fa = frame.explode("applicants").dropna(subset=["applicants"])
            rows = []
            for k, sub in frame.groupby("k"):
                if len(sub) < min_n:
                    continue
                apps = fa[fa["k"] == k]["applicants"].value_counts()
                rows.append({"領域": k, "件数": len(sub), "直近の件数": int((sub["year"] >= feat).sum()),
                             "直近比率(%)": pct((sub["year"] >= feat).sum(), len(sub)), "上位3社の割合(%)": _top3(apps),
                             "出願人数": int(len(apps)), "首位": apps.index[0] if len(apps) else ""})
            if len(rows) < 3:
                notes.append(f"{ja}は、{min_n} 件以上の領域が 3 つに満たないため出していない。")
                continue
            t = pd.DataFrame(rows)
            xm = float(t["上位3社の割合(%)"].median())
            t["区分"] = [("参入余地" if c < xm else "先行者の牙城") if r > base else "" for r, c in
                       zip(t["直近比率(%)"], t["上位3社の割合(%)"])]
            numbered = len(t) > int(cfg.get("opp_label_max", 8))
            t["番号"] = pd.Series([""] * len(t), index=t.index, dtype=object)
            numbers, keyrows = {}, []
            if numbered:
                hi = pd.concat([t[t["区分"] == z].sort_values("直近比率(%)", ascending=False) for z in ("参入余地", "先行者の牙城")])
                for no, (ix, r) in enumerate(hi.head(int(cfg.get("opp_max_numbers", 9))).iterrows(), 1):
                    numbers[ix] = no
                    t.loc[ix, "番号"] = no
                    keyrows.append([no, r["領域"], charts.ZONE_OPEN if r["区分"] == "参入余地" else charts.ZONE_HELD])
            t = t.sort_values(["直近比率(%)"], ascending=False)
            out.table("P-18", f"T-P18-{key}", t[["番号", "領域", "件数", "直近の件数", "直近比率(%)", "上位3社の割合(%)", "出願人数",
                                                 "首位", "区分"]], f"機会マップ：{ja}")
            idx = list(t.index)
            colors = [charts.ZONE_OPEN if z == "参入余地" else (charts.ZONE_HELD if z else charts.QUIET) for z in t["区分"]]
            skipped = charts.bubble_map(
                out.figure("P-18", f"F-P18-{key}", f"機会マップ：{ja}", key=keyrows), t["上位3社の割合(%)"].tolist(),
                t["直近比率(%)"].tolist(), t["直近の件数"].tolist(), t["領域"].tolist(),
                "上位 3 社への集中（%）　← 分散している　　　固まっている →", f"直近比率：出願のうち {feat} 年以降の割合（%）",
                hline=base, vline=xm, colors=colors, shade=True, hline_label=f"全体の平均 {base:.0f}%",
                numbers={idx.index(ix): no for ix, no in numbers.items()}, floor=-4.0,
                label_only=[] if numbered else None,
                corners={"tl": ("参入余地", "直近に寄っていて、まだ固まっていない", "#1c5cab"),
                         "tr": ("先行者の牙城", "直近に寄っているが、上位が押さえている", "#a8451f")})
            notes.append(f"{ja}：全体の直近比率 {base}%、集中の中央値 {xm:.1f}%、{min_n} 件以上の {len(t)} 領域。"
                         + (f"名前を置けなかった領域：{'、'.join(skipped)}。" if skipped else ""))
        if out.items["P-18"]["run"]:
            out.note("P-18", f"直近比率は、その領域の出願のうち {feat} 年以降が占める割合。全体の平均より高い領域を、上位 3 社への集中の"
                             "中央値で「参入余地」と「先行者の牙城」に分けた。円の大きさは直近の件数。集中度は件数が少ないと大きく振れる。"
                             + " ".join(notes))
        else:
            out.skip("P-18", " ".join(notes) or "対象になる領域が無い")

    # ------------------------------------------------------------------ 課題 × 解決手段（P-19、P-20、P-21）
    if lab is not None and any(out.want(p) for p in ("P-19", "P-20", "P-21")):
        cross = lab.explode("problem").explode("solution")
        cross = cross[cross["problem"].notna() & cross["solution"].notna()]
        problems, solutions = order_of("problem"), order_of("solution")
        core = cross[cross["problem"].isin(problems) & cross["solution"].isin(solutions)]

        def mat(frame: pd.DataFrame) -> pd.DataFrame:
            return frame.groupby(["problem", "solution"]).size().unstack(fill_value=0).reindex(index=problems, columns=solutions,
                                                                                               fill_value=0)

        # ---- P-19 件数と直近比率
        if out.want("P-19"):
            pm, pr = mat(core), mat(core[core["year"] >= feat])
            base = pct((core["year"] >= feat).sum(), len(core))
            mark_pt, min_c = float(cfg.get("recent_mark_pt", 5)), int(cfg.get("recent_mark_min_docs", 5))
            rows, sub, bold = [], [], []
            for p in problems:
                srow, brow = [], []
                for s in solutions:
                    n, r = int(pm.loc[p, s]), int(pr.loc[p, s])
                    ratio = pct(r, n)
                    mark = ("▲" if ratio >= base + mark_pt else ("▼" if ratio <= base - mark_pt else "")) if n >= min_c else ""
                    rows.append({"課題": p, "解決手段": s, "件数": n, "直近の件数": r, "直近比率(%)": ratio if n else "", "印": mark})
                    srow.append(f"{mark + ' ' if mark else ''}直近 {ratio:.0f}%" if n >= min_c else "")
                    brow.append(mark == "▲")
                sub.append(srow)
                bold.append(brow)
            out.table("P-19", "T-P19", pd.DataFrame(rows), "課題 × 解決手段の件数と直近比率")
            charts.heatmap_sub(out.figure("P-19", "F-P19", "課題 × 解決手段：件数と直近比率"), problems, solutions,
                               [[float(pm.loc[p, s]) for s in solutions] for p in problems], sub, bold)
            out.note("P-19", f"色と大きい数字は全期間の件数（P-08 と同じ）。小さい字は、そのセルの出願のうち {feat} 年以降の割合。"
                             f"全体の平均（{base}%）より {mark_pt:g}pt 以上高いセルに ▲、低いセルに ▼。{min_c} 件に満たないセルは件数だけ。")

        fullc = core[core["win"].notna()]
        c1, c2 = core[core["period"] == "前期"], core[core["period"] == "後期"]

        # ---- P-20 課題別の解決手段の推移と収れん
        if out.want("P-20"):
            if len(starts) < 2:
                out.skip("P-20", "区間が 2 つに満たない")
            else:
                colors = [charts.SERIES[i] if i < len(charts.SERIES) else charts.NEUTRAL for i in range(len(solutions))]
                rows, panels = [], {}
                for p in problems:
                    shares, counts = [], []
                    for s in starts:
                        w = fullc[(fullc["problem"] == p) & (fullc["win"] == s)]["solution"].value_counts()
                        n = int(w.sum())
                        counts.append(n)
                        shares.append([pct(w.get(x, 0), n) for x in solutions])
                        rows += [{"課題": p, "区間": wlabel[s], "解決手段": x, "件数": int(w.get(x, 0)), "構成比(%)": pct(w.get(x, 0), n)}
                                 for x in solutions]
                    panels[p] = (shares, counts)
                out.table("P-20", "T-P20", pd.DataFrame(rows), "課題別の解決手段の構成比の推移")
                top4 = problems[:4]
                charts.small_shares(out.figure("P-20", "F-P20", "課題別の解決手段の推移"), [(p, *panels[p]) for p in top4],
                                    [wshort[s] for s in starts], solutions, "解決手段の構成比（%）", colors)
                hrows = []
                for p in problems:
                    a, b = c1[c1["problem"] == p]["solution"].value_counts(), c2[c2["problem"] == p]["solution"].value_counts()
                    ha = int(round(((a / a.sum() * 100) ** 2).sum())) if a.sum() else ""
                    hb = int(round(((b / b.sum() * 100) ** 2).sum())) if b.sum() else ""
                    lim = int(cfg.get("converge_hhi", 300))
                    read = "" if "" in (ha, hb) else ("首位が交代" if a.index[0] != b.index[0] else
                                                      ("収れん" if hb - ha > lim else ("分散" if ha - hb > lim else "変わらず")))
                    hrows.append({"課題": p, "件数": int(len(core[core["problem"] == p])),
                                  "前期の首位": a.index[0] if a.sum() else "", "前期の首位の割合(%)": pct(a.iloc[0], a.sum()) if a.sum() else "",
                                  "後期の首位": b.index[0] if b.sum() else "", "後期の首位の割合(%)": pct(b.iloc[0], b.sum()) if b.sum() else "",
                                  "集中度（前期）": ha, "集中度（後期）": hb, "読み": read,
                                  "構成比の増減(pt)": round(pct((c2["problem"] == p).sum(), len(c2)) - pct((c1["problem"] == p).sum(), len(c1)), 1)})
                th = pd.DataFrame(hrows)
                out.table("P-20", "T-P20-hhi", th, "課題別の解決手段の収れん")
                cand = th[th["件数"] >= int(cfg.get("focus_min_docs", 20))]
                focus = (cand if len(cand) else th).sort_values("構成比の増減(pt)", ascending=False).iloc[0]["課題"]
                shares, counts = panels[focus]
                live = [i for i, x in enumerate(solutions) if any(row[i] > 0 for row in shares)]
                charts.stacked_share(out.figure("P-20", "F-P20-focus", f"「{focus}」の解決手段の推移"), [wlabel[s] for s in starts],
                                     [solutions[i] for i in live], [[row[i] for i in live] for row in shares], counts,
                                     f"「{focus}」の解決手段の構成比（%）", [colors[i] for i in live], legend_right=True,
                                     width=charts.WIDTH * 0.82)
                out.note("P-20", f"件数の多い課題 4 つを並べた図と、構成比が最も伸びた課題「{focus}」だけを取り出した図。"
                                 "集中度は解決手段の構成比の HHI（10,000 が 1 つに集中）で、前期と後期の差が "
                                 f"{int(cfg.get('converge_hhi', 300))} を超えたら収れん・分散と読む。5 件に満たない区間は薄く描く。")

        # ---- P-21 増減と、直近の注目テーマ
        if out.want("P-21"):
            m1, m2 = mat(c1), mat(c2)
            rows, matrix, sub = [], [], []
            for p in problems:
                mr, sr = [], []
                for s in solutions:
                    a, b = pct(m1.loc[p, s], len(c1)), pct(m2.loc[p, s], len(c2))
                    n = int(m1.loc[p, s] + m2.loc[p, s])
                    rows.append({"課題": p, "解決手段": s, "件数": n, "前期の割合(%)": a, "後期の割合(%)": b, "増減(pt)": round(b - a, 1)})
                    mr.append(round(b - a, 1))
                    sr.append(f"{n} 件")
                matrix.append(mr)
                sub.append(sr)
            out.table("P-21", "T-P21", pd.DataFrame(rows), "課題 × 解決手段の増減（前期と後期）")
            charts.heatmap_div(out.figure("P-21", "F-P21", "課題 × 解決手段の増減（前期と後期）"), problems, solutions, matrix, sub)
            r_, b_ = core[core["year"] >= feat], core[core["year"] < feat]
            g_r, g_b = r_.groupby(["problem", "solution"]).size(), b_.groupby(["problem", "solution"]).size()
            rows = []
            for p, s in sorted(set(g_r.index) | set(g_b.index)):
                nr = int(g_r.get((p, s), 0))
                a, b = pct(nr, len(r_)), pct(g_b.get((p, s), 0), len(b_))
                rows.append({"課題": p, "解決手段": s, "直近の件数": nr, "直近の構成比(%)": a, "それ以前の構成比(%)": b,
                             "増減(pt)": round(a - b, 1)})
            te = pd.DataFrame(rows).sort_values("増減(pt)", ascending=False).reset_index(drop=True)
            out.table("P-21", "T-P21-recent", te, f"{feat} 年以降の構成比の増減")
            show = pd.concat([te.head(7), te.tail(4)]) if len(te) > 11 else te
            charts.rank_div(out.figure("P-21", "F-P21-recent", f"{feat} 年以降に伸びた組み合わせ"),
                            [f"{r['課題']} × {r['解決手段']}" for _, r in show.iterrows()], show["増減(pt)"].tolist(),
                            [f"（{r['直近の件数']} 件）" for _, r in show.iterrows()],
                            f"構成比の増減：{feat} 年以降 − それ以前（pt）", split=7 if len(te) > 11 else None)
            rows = []
            metric = "cited_by" if usable.get("cited_by") else None
            for _, r in te.head(6).iterrows():
                sub_ = r_[(r_["problem"] == r["課題"]) & (r_["solution"] == r["解決手段"])]
                if sub_.empty:
                    continue
                apps = sub_.explode("applicants")["applicants"].value_counts()
                newc = [a for a in apps.index if first_year.get(a, 0) >= recent]
                best = sub_.sort_values(metric, ascending=False).iloc[0] if metric else sub_.sort_values("year", ascending=False).iloc[0]
                rows.append({"課題": r["課題"], "解決手段": r["解決手段"], "直近の件数": r["直近の件数"], "増減(pt)": r["増減(pt)"],
                             "牽引している出願人": "、".join(f"{a}（{c}）" for a, c in apps.head(3).items()),
                             "うち新規参入": "、".join(newc[:2]) or "—", "代表的な文献": best["doc_id"], "名称": best["title"]})
            out.table("P-21", "T-P21-themes", pd.DataFrame(rows), "直近の注目テーマ（誰が動かしているか）")
            out.note("P-21", f"増減の図は、全体に占める割合の後期 − 前期（未公開の出願を含む年を除く）。ランキングと注目テーマは {feat} 年以降と"
                             f"それ以前の比較で、未公開の出願があるため件数ではなく構成比で比べている。新規参入は {recent} 年以降に初めて"
                             "現れた出願人。直近の件数が少ない組み合わせは、兆しとして読む。")

    # ------------------------------------------------------------------ P-22 プレイヤのポジショニングと順位の入れ替わり
    if out.want("P-22"):
        rec, old = ex[ex["year"] >= recent]["applicants"].value_counts(), ex[ex["year"] < recent]["applicants"].value_counts()
        if not rec.sum() or not old.sum():
            out.skip("P-22", f"{recent} 年の前後のどちらかに出願が無い")
        else:
            top = total.head(int(cfg.get("position_applicants", 12))).index.tolist()
            rows = [{"出願人": a, "件数": int(total[a]), "全期間の割合(%)": pct(total[a], total.sum()),
                     "直近の件数": int(rec.get(a, 0)), "直近の割合(%)": pct(rec.get(a, 0), rec.sum()),
                     "それ以前の割合(%)": pct(old.get(a, 0), old.sum()),
                     "増減(pt)": round(pct(rec.get(a, 0), rec.sum()) - pct(old.get(a, 0), old.sum()), 1)} for a in top]
            t = pd.DataFrame(rows)
            out.table("P-22", "T-P22", t, "プレイヤのポジショニング（規模と勢い）")
            xs = t["全期間の割合(%)"].tolist()
            skipped = charts.bubble_map(
                out.figure("P-22", "F-P22", "プレイヤのポジショニング（規模 × 勢い）"), xs, t["増減(pt)"].tolist(),
                t["直近の件数"].tolist(), t["出願人"].tolist(), "規模：全期間の出願に占める割合（%）",
                f"勢い：{recent} 年以降の割合 − それ以前の割合（pt）", hline=0.0, vline=None,
                corners={"tl": "追い上げ（小さいが伸びている）", "tr": "拡大する大手", "bl": "小規模・後退", "br": "後退する大手"})
            ranks = {}
            if len(starts) >= 3:
                top8 = total.head(int(cfg.get("rank_applicants", 8))).index.tolist()
                per = {}
                for s in starts:
                    cnt = ex[ex["win"] == s]["applicants"].value_counts()
                    order = sorted(cnt.index, key=lambda a: (-cnt[a], -total[a]))
                    per[s] = {a: (order.index(a) + 1 if a in cnt.index else None) for a in top8}
                ranks = {a: [per[s][a] for s in starts] for a in top8}
                out.table("P-22", "T-P22-rank", pd.DataFrame([{"出願人": a, **{wlabel[s]: (per[s][a] or "") for s in starts}} for a in top8]),
                          f"{win} 年ごとの順位")
                charts.bump(out.figure("P-22", "F-P22-rank", f"順位の入れ替わり（{win} 年ごと）"), [wlabel[s] for s in starts], ranks)
            out.note("P-22", f"横が規模、縦が勢い、円の大きさが {recent} 年以降の件数。割合の分母は延べ件数で、市場シェアではない。"
                             "順位は区間の中での件数の順で、同数のときは累計の多い方を上にした。"
                             + (f"込み合って名前を省いた出願人：{'、'.join(skipped)}。" if skipped else ""))

    # ------------------------------------------------------------------ P-23 特化係数
    la = None
    if lab is not None:
        la = lab.explode("applicants").dropna(subset=["applicants"])
        la = la[la["applicants"].astype(str).str.strip() != ""]
    if out.want("P-23") and la is not None:
        cnt_app = la["applicants"].value_counts()
        min_docs = int(cfg.get("rta_min_docs", 20))
        apps = [a for a, c in cnt_app.head(int(cfg.get("rta_applicants", 8))).items() if c >= min_docs]
        if len(apps) < 3:
            out.skip("P-23", f"ラベル付きの文献が {min_docs} 件以上ある出願人が 3 社に満たない")
        else:
            for ax in ["problem", "solution"] + ([CUSTOM] if has_custom else []):
                e = la.explode(ax)
                e = e[e[ax].notna() & (e[ax] != OTHER)]
                labels = [x for x in e[ax].value_counts().index]
                field = e[ax].value_counts() / len(e)
                rows, matrix, sub, dim = [], [], [], []
                for a in apps:
                    mine = e[e["applicants"] == a][ax].value_counts()
                    mr, sr, dr = [], [], []
                    for x in labels:
                        c = int(mine.get(x, 0))
                        share = c / mine.sum() if mine.sum() else 0.0
                        rta = round(share / field[x], 2) if field[x] else 0.0
                        rows.append({"出願人": a, "ラベル": x, "件数": c, "構成比(%)": round(share * 100, 1),
                                     "全体の構成比(%)": round(float(field[x]) * 100, 1), "特化係数": rta})
                        mr.append(rta)
                        sr.append(f"{c} 件")
                        dr.append(c < 3)
                    matrix.append(mr)
                    sub.append(sr)
                    dim.append(dr)
                key = "custom" if ax == CUSTOM else ax
                out.table("P-23", f"T-P23-{key}", pd.DataFrame(rows), f"特化係数：出願人 × {axis_ja[ax]}")
                charts.heatmap_div(out.figure("P-23", f"F-P23-{key}", f"特化係数：出願人 × {axis_ja[ax]}"), apps, labels, matrix, sub,
                                   fmt="{:.1f}", vmax=3.0, center=1.0, log=True, dim=dim)
            out.note("P-23", "特化係数 ＝ その出願人の中での構成比 ÷ 全体での構成比。1.0 が全体の平均並みで、青は厚い、赤は薄い。"
                             f"ラベル付きの文献が {min_docs} 件以上ある出願人が対象。3 件に満たないセルは数値を薄くした。"
                             "出願の厚みを示すもので、事業の強さではない。")

    # ------------------------------------------------------------------ P-24 プレイヤ比較表と量 × 質
    if out.want("P-24"):
        apps = total.head(int(cfg.get("rta_applicants", 8))).index.tolist()
        rec, old = ex[ex["year"] >= recent]["applicants"].value_counts(), ex[ex["year"] < recent]["applicants"].value_counts()
        cit = None
        if usable.get("cited_by"):
            mean = df.groupby("year")["cited_by"].mean()
            cit = pd.Series([v / mean[y] if pd.notna(v) and mean[y] > 0 else float("nan") for v, y in zip(df["cited_by"], df["year"])],
                            index=df.index)
        prob_delta = {}
        if lab is not None:
            pe = lab.explode("problem")
            e1, e2 = pe[pe["period"] == "前期"], pe[pe["period"] == "後期"]
            prob_delta = {p: pct((e2["problem"] == p).sum(), len(e2)) - pct((e1["problem"] == p).sum(), len(e1))
                          for p in pe["problem"].dropna().unique() if p != OTHER}
        rta_rows = {}
        if out.items.get("P-23", {}).get("run"):
            t23 = pd.read_csv(out.tables / "T-P23-problem.csv", encoding="utf-8-sig")
            rta_rows = {a: g for a, g in t23.groupby("出願人")}
        rows, alive_n = [], []
        for a in apps:
            da = df[df["applicants"].map(lambda xs: a in xs)]
            row = {"出願人": a, "件数": int(total[a]), "割合(%)": pct(total[a], total.sum()),
                   "直近の割合(%)": pct(rec.get(a, 0), rec.sum()),
                   "増減(pt)": round(pct(rec.get(a, 0), rec.sum()) - pct(old.get(a, 0), old.sum()), 1), "最初の年": int(first_year[a])}
            if cit is not None:
                row["被引用（年次補正）"] = round(float(cit.loc[da.index].mean()), 2)
            if usable.get("legal_status"):
                row["存続の割合(%)"] = pct((da["legal_status"] == "存続").sum(), len(da))
                alive_n.append(int((da["legal_status"] == "存続").sum()))
            if usable.get("inventors"):
                row[f"発明者数（{recent}年以降）"] = len({i for xs in da[da["year"] >= recent]["inventors"] for i in xs})
            row["共同出願の割合(%)"] = pct(da["applicants"].map(lambda xs: len(set(xs)) > 1).sum(), len(da))
            if lab is not None and la is not None:
                mine = la[la["applicants"] == a].explode("problem")
                mine = mine[mine["problem"].notna() & (mine["problem"] != OTHER)]
                sh = mine["problem"].value_counts(normalize=True)
                row["課題の広がり（実効数）"] = round(1 / (sh ** 2).sum(), 1) if len(sh) else ""
                rm = mine[mine["year"] >= recent]
                row["伸びている課題の比率(%)"] = pct(rm["problem"].map(lambda p: prob_delta.get(p, 0) > 0).sum(), len(rm)) if len(rm) else ""
            if a in rta_rows:
                g = rta_rows[a]
                strong = g[(g["特化係数"] >= 1.3) & (g["件数"] >= 5)].sort_values("特化係数", ascending=False)["ラベル"].head(2)
                weak = g[(g["特化係数"] <= 0.7) & (g["全体の構成比(%)"] >= 10)].sort_values("特化係数")["ラベル"].head(2)
                row["厚い課題"], row["薄い課題"] = "、".join(strong) or "—", "、".join(weak) or "—"
            rows.append(row)
        t = pd.DataFrame(rows)
        out.table("P-24", "T-P24", t, "プレイヤ比較表")
        note = ("規模、勢い、質、権利、体制、協業、重点を 1 行で比べる。厚い課題は特化係数 1.3 以上かつ 5 件以上、薄い課題は全体の 10% 以上を"
                "占める課題で特化係数 0.7 以下。課題の広がりは、構成比から出した実効的な課題の数。")
        if cit is not None and len(t) >= 3:
            xs, ys = t["件数"].tolist(), t["被引用（年次補正）"].tolist()
            charts.bubble_map(out.figure("P-24", "F-P24", "量 × 質（件数と被引用数）"), xs, ys, alive_n or xs, t["出願人"].tolist(),
                              f"量：件数（{unit}）", "質：被引用数（同じ年の平均＝1.0）", hline=1.0, vline=None, min_span=0.2,
                              corners={"tl": "少数精鋭", "tr": "量も質も", "bl": "存在感が小さい", "br": "量が先行"})
            note += f"被引用数は、出願年の違いをならすため、同じ年の文献の平均を 1.0 とした。量 × 質の図の円の大きさは{'存続中の件数' if alive_n else '件数'}。"
        else:
            note += "被引用数の列が無いため、量 × 質の図は出していない。"
        out.note("P-24", note + "発明者の名寄せはしていない。")

    # ------------------------------------------------------------------ P-25 テーマ固有の軸の構成と推移
    if out.want("P-25") and lab is not None:
        if not has_custom:
            out.skip("P-25", "分類の定義にテーマ固有の軸（taxonomy.json の axes.custom）が無い")
        else:
            e = lab.explode(CUSTOM)
            e = e[e[CUSTOM].notna() & (e[CUSTOM] != OTHER)]
            r_, b_ = e[e["year"] >= feat], e[e["year"] < feat]
            ea = e.explode("applicants").dropna(subset=["applicants"])
            labels = e[CUSTOM].value_counts().index.tolist()
            problems = order_of("problem")
            rows, before, after, shares = [], {}, {}, []
            for x in labels:
                sub_ = e[e[CUSTOM] == x]
                apps = ea[ea[CUSTOM] == x]["applicants"].value_counts()
                before[x], after[x] = pct((b_[CUSTOM] == x).sum(), len(b_)), pct((r_[CUSTOM] == x).sum(), len(r_))
                mix = sub_.explode("problem")
                mix = mix[mix["problem"].isin(problems)]["problem"].value_counts()
                shares.append([pct(mix.get(p, 0), mix.sum()) for p in problems])
                rows.append({custom_name: x, "件数": len(sub_), "構成比(%)": pct(len(sub_), len(e)), "それ以前の構成比(%)": before[x],
                             "直近の構成比(%)": after[x], "増減(pt)": round(after[x] - before[x], 1), "出願人数": int(len(apps)),
                             "上位3社の割合(%)": _top3(apps), "首位": apps.index[0] if len(apps) else "",
                             "主な課題": "、".join(mix.head(2).index)})
            t = pd.DataFrame(rows)
            out.table("P-25", "T-P25", t, f"{custom_name}別の一覧")
            charts.slope(out.figure("P-25", "F-P25-slope", f"{custom_name}の構成比：{feat - 1} 年までと {feat} 年以降"),
                         f"{feat - 1} 年まで", f"{feat} 年以降", before, after, float(cfg.get("slope_threshold_pt", 1.5)))
            charts.mekko(out.figure("P-25", "F-P25-mekko", f"{custom_name}別の件数と、課題の内訳"), labels, t["件数"].tolist(), problems,
                         shares, [("割合", [f"{v:.0f}%" for v in t["構成比(%)"]]),
                                  ("直近の伸び(pt)", [("▲" if g > 0.5 else ("▼" if g < -0.5 else "―")) + f" {g:+.1f}" for g in t["増減(pt)"]])],
                         "課題の内訳（%）")
            out.note("P-25", f"{custom_name}は、テーマに合わせて定義した分類軸（taxonomy.json の axes.custom）。"
                             f"線の図は {float(cfg.get('slope_threshold_pt', 1.5)):g}pt 以上動いたものだけに色を付けた。"
                             "柱の図は、幅が件数の割合、柱の中が課題の内訳。")
