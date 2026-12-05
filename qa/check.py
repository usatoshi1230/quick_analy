"""品質基準の検査（仕様書 第 7 章）。

「不合格（fail）」は直すまで次のフェーズに進まない。「警告（warn）」は進むが、最終確認で担当者に見せる。
結果は 50_report/checks.json に、フェーズごとに残す。
"""

from __future__ import annotations

import csv
import re
import unicodedata
from datetime import date
from pathlib import Path

from .common import (AXES, N_ITEMS, OTHER, P_ANALYSES, PROFILES, QUESTIONS, REQUIRED_N, X_ITEMS, QaError, Run,
                     load_settings, read_json, report_profile, write_json)
from .models import (ApplicantProfiles, Brief, Entities, Findings, Hypotheses, PatentFindings, Query, Report,
                     Screening, Taxonomy, validate)
from .sources import classify, load_policy
from .verify import JA, status_of

EVIDENCE = re.compile(r"\[((?:S|L|T|F|D)-[^\]\s]+)\]")
BOAST = re.compile(r"世界初|業界初|国内初|世界最高|業界最高|世界最小|世界最大|業界最大|唯一の|No\.?\s*1|ナンバーワン|トップクラス")
ATTRIB = re.compile(r"としている|と発表|と述べ|と説明|と主張|によると|によれば|と公表|とうたう")
MONEY = re.compile(r"\d[\d,.]*\s*(億|兆|万|百万)?\s*(円|ドル|米ドル|USD|ユーロ)|\d[\d,.]*\s*[%％]")
NUMBER = re.compile(r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?\s*(%|％|pt|ポイント|件|ファミリー|公報)?")


class Checker:
    def __init__(self, phase: str) -> None:
        self.phase = phase
        self.results: list[dict] = []

    def add(self, check: str, ok: bool, detail: str = "", warn: bool = False) -> bool:
        status = "pass" if ok else ("warn" if warn else "fail")
        self.results.append({"phase": self.phase, "check": check, "status": status, "detail": detail if not ok else ""})
        return ok

    def load(self, check: str, path: Path, model, required: bool = True):
        """ファイルを読んで形を検証する。読めなければ None。"""
        raw = read_json(path)
        if raw is None:
            if required:
                self.add(check, False, f"{path.name} が無い")
            return None
        obj, errs = validate(model, raw)
        self.add(check, not errs, "；".join(errs[:8]))
        return obj


def _short(items: list, n: int = 8) -> str:
    items = [str(i) for i in items]
    return "、".join(items[:n]) + (f" ほか {len(items) - n} 件" if len(items) > n else "")


# --------------------------------------------------------------------------- P0
def check_p0(run: Run) -> list[dict]:
    c = Checker("P0")
    brief = c.load("問いの定義の形", run.request / "brief.json", Brief)
    if brief:
        bad = [q for q in brief.focus if q not in QUESTIONS or q in ("Q0",)]
        c.add("重点論点", not bad, f"論点の番号が正しくない：{_short(bad)}（Q1〜Q8 から選ぶ）")
        have = sorted(p.stem for p in PROFILES.glob("*.yaml"))
        c.add("構成（プロファイル）", brief.profile is None or brief.profile in have,
              f"profile「{brief.profile}」が config/profiles/ に無い（あるもの：{_short(have)}）")
    c.add("依頼文の保存", (run.request / "request.md").exists(), "00_request/request.md が無い", warn=True)
    return c.results


# --------------------------------------------------------------------------- P1
def check_p1(run: Run) -> list[dict]:
    c = Checker("P1")
    cfg_today = date.today()
    src_raw = read_json(run.nonpatent / "sources.json")
    if src_raw is None:
        c.add("出典の台帳", False, "sources.json が無い。qa sources を実行する")
        return c.results
    sources = {s["id"]: s for s in src_raw.get("sources", [])}
    leads = {s["id"] for s in (read_json(run.nonpatent / "leads.json", {}) or {}).get("leads", [])}
    policy = load_policy()

    blocked = [s["id"] for s in sources.values() if classify(s["url"], policy)[0] == "blocked"]
    not_ab = [s["id"] for s in sources.values() if s.get("grade") not in ("A", "B")]
    c.add("情報源の除外（台帳）", not blocked and not not_ab,
          f"出典の台帳に対象外または C の出典がある：{_short(blocked + not_ab)}。qa sources をやり直す")
    undated = {i for i, s in sources.items() if s.get("undated")}
    incomplete = [s["id"] for s in sources.values()
                  if not all(str(s.get(k) or "").strip() for k in ("publisher", "publisher_type", "accessed", "grade"))
                  or (s["id"] not in undated and not str(s.get("published") or "").strip())]
    c.add("出典の記録", not incomplete, f"発信者・種別・取得日・等級・発行日のどれかが欠けている：{_short(incomplete)}")
    bad_undated = [i for i in undated if sources[i].get("publisher_type") not in policy.undated_types]
    c.add("掲載日不明の出典の種別", not bad_undated,
          f"掲載日不明で使えるのは、発信者が{'・'.join(policy.undated_types)}のものだけ：{_short(bad_undated)}")
    dated = [s for s in sources.values() if not s.get("undated")]
    n_a = sum(s.get("grade") == "A" for s in dated)
    c.add("出典の数と質", len(dated) >= 25 and n_a >= 0.4 * len(dated),
          f"発行日のある出典 {len(dated)} 件（A {n_a} 件）、掲載日不明 {len(undated)} 件。目安は発行日のある出典が 25 件以上、A が 40% 以上", warn=True)

    findings = c.load("所見の形", run.nonpatent / "findings.json", Findings)
    if findings:
        fs = findings.findings
        unknown_item = sorted({f.item for f in fs if f.item not in N_ITEMS})
        c.add("所見の項目", not unknown_item, f"項目の番号が正しくない：{_short(unknown_item)}")
        have = {f.item for f in fs}
        skipped = {n.item for n in findings.not_obtained}
        missing = [i for i in REQUIRED_N if i not in have and i not in skipped]
        c.add("必須の項目の充足", not missing,
              "所見も「未取得」も無い項目：" + _short([f"{i} {N_ITEMS[i][0]}" for i in missing]))
        from_leads = [f.id for f in fs if any(s in leads for s in f.sources)]
        dangling = [f.id for f in fs if any(s not in sources and s not in leads for s in f.sources)]
        c.add("情報源の除外（所見）", not from_leads and not dangling,
              (f"手がかり（C）を出典にしている：{_short(from_leads)}。" if from_leads else "")
              + (f"台帳に無い出典を参照している：{_short(dangling)}" if dangling else ""))
        # 掲載日不明の出典は、当事者の主張としてだけ使える（仕様書 2.8）
        misuse = []
        for f in fs:
            u = [s for s in f.sources if s in undated]
            if not u:
                continue
            if f.kind != "claim" or not (f.attributed or ATTRIB.search(f.statement)):
                misuse.append(f"{f.id}（種類が主張でない、または主語が無い）")
            elif f.layer == "interpretation" and not [s for s in f.sources if s not in undated]:
                misuse.append(f"{f.id}（解釈の根拠が掲載日不明の出典だけ）")
        c.add("掲載日不明の出典の使い方", not misuse, "；".join(misuse[:8]))
        bad_claim = [f.id for f in fs if f.kind == "claim" and not [s for s in f.sources if s in undated] and not f.attributed
                     and not ATTRIB.search(f.statement)]
        c.add("主張の主語", not bad_claim, f"種類が主張なのに主語が無い：{_short(bad_claim)}")
        no_src = [f.id for f in fs if not f.sources]
        c.add("所見の根拠", not no_src, f"出典の無い所見：{_short(no_src)}")
        # 所見と出典の本文の照合（仕様書 4.2）。実施は推奨（警告）、見つかったずれを残すのは不合格
        state = {f.id: status_of(f.model_dump()) for f in fs if f.sources}
        todo = [i for i, st in state.items() if st == "none"]
        c.add("照合の実施", not todo,
              f"出典の本文と照合していない所見が {len(todo)} 件：{_short(todo)}。qa verify plan → 別の担当に渡す → qa verify apply", warn=True)
        open_ = [f"{f.id}（{JA.get((f.verify or {}).get('verdict'), '')}）" for f in fs if state.get(f.id) == "open"]
        c.add("照合の結果", not open_,
              f"ずれが見つかったまま残っている：{_short(open_)}。文を出典の範囲に直す（qa verify fix）か、落とす（qa verify drop）")
        changed = [i for i, st in state.items() if st == "changed"]
        c.add("照合のあとの変更", not changed,
              f"照合のあとに文が変わっている：{_short(changed)}。qa verify plan でもう一度照合に回す", warn=True)
        unread = [i for i, st in state.items() if st == "unreadable"]
        c.add("出典を開けなかった所見", not unread, f"照合の担当が出典を開けなかった：{_short(unread)}。別の出典で確かめる", warn=True)
        no_basis = [f.id for f in fs if f.kind == "number" and f.basis is None]
        c.add("数値の所見", not no_basis, f"主体・時点・対象範囲（basis）が無い：{_short(no_basis)}")
        unmarked = [f.id for f in fs if f.kind != "number" and f.layer == "fact" and MONEY.search(f.statement)
                    and f.item in ("N3-2", "N6-2")]
        c.add("数値の所見の種類", not unmarked, f"金額や割合を含むのに kind が number でない：{_short(unmarked)}", warn=True)
        ok_types = {"当事者", "報道", "専門誌"}
        bad_event = [f.id for f in fs if f.kind == "event"
                     and not any(sources.get(s, {}).get("publisher_type") in ok_types for s in f.sources)]
        c.add("動きの所見", not bad_event, f"当事者の発表でも報道でもない出典だけに基づいている：{_short(bad_event)}")
        stale = []
        for f in fs:
            if f.kind == "number" and f.item in ("N3-2", "N6-2"):
                yrs = [int(m.group(0)) for s in f.sources
                       if (m := re.search(r"(19|20)\d{2}", str(sources.get(s, {}).get("published", ""))))]
                if yrs and max(yrs) < cfg_today.year - 3 and not re.search(r"(19|20)\d{2}", f.statement):
                    stale.append(f.id)
        c.add("鮮度", not stale, f"発行から 3 年を超える出典で、文に年が無い：{_short(stale)}", warn=True)
        boast = [f.id for f in fs if BOAST.search(f.statement) and not (f.attributed or ATTRIB.search(f.statement))]
        c.add("当事者の自己評価", not boast, f"「世界初」などを主語なしで書いている：{_short(boast)}", warn=True)
        n_missing = [i for i in REQUIRED_N if i not in have]
        c.add("未取得の数", len(n_missing) <= 5,
              f"必須の項目のうち {len(n_missing)} 個が未取得：{_short(n_missing)}。速報の冒頭に書き、担当者に知らせる", warn=True)
        write_json(run.nonpatent / "coverage.json", {
            "required": len(REQUIRED_N), "covered": len([i for i in REQUIRED_N if i in have]),
            "not_obtained": n_missing, "sources": len(sources), "dated": len(dated), "undated": len(undated),
            "grade_a": n_a, "grade_b": len(dated) - n_a, "findings": len(fs)})

    c.load("エンティティの形", run.nonpatent / "entities.json", Entities)
    hyp = c.load("仮説の形", run.nonpatent / "hypotheses.json", Hypotheses)
    if hyp:
        hs = hyp.hypotheses
        bad = sorted({t for h in hs for t in h.test if t not in P_ANALYSES})
        c.add("仮説", 5 <= len(hs) <= 8 and not bad and any(h.topic == "Q6" for h in hs),
              f"仮説 {len(hs)} 個（5〜8 個にする）。"
              + (f"確かめる分析の番号が正しくない：{_short(bad)}。" if bad else "")
              + ("" if any(h.topic == "Q6" for h in hs) else "競争環境（topic が Q6）の仮説が無い"))
    return c.results


# --------------------------------------------------------------------------- P2
def check_p2(run: Run) -> list[dict]:
    c = Checker("P2")
    c.load("検索式の構成", run.query / "query.json", Query)
    c.add("検索式の説明書", (run.query / "query_package.md").exists(), "20_query/query_package.md が無い")
    return c.results


# --------------------------------------------------------------------------- P3
def _table_numbers(path: Path) -> set[float]:
    vals: set[float] = set()
    if not path.exists():
        return vals
    with path.open(encoding="utf-8-sig", newline="") as fh:
        for row in csv.reader(fh):
            for cell in row:
                try:
                    vals.add(abs(float(cell)))
                except ValueError:
                    continue
    return vals


def _numbers_in(text: str) -> list[tuple[float, str, bool]]:
    """文中の数値を（値、単位、小数か）で返す。単位のある数と小数だけを照合の対象にする。"""
    found = []
    s = unicodedata.normalize("NFKC", EVIDENCE.sub("", text))
    for m in NUMBER.finditer(s):
        unit, frac = m.group(3) or "", m.group(2) or ""
        if not unit and not frac:
            continue
        found.append((float(m.group(1).replace(",", "") + frac), unit, bool(frac)))
    return found


def check_numbers(observation: str, allowed: set[float]) -> list[str]:
    """観察の文の数値が、根拠にした表にあるかを確かめる。合わない数値を返す。"""
    bad = []
    for value, unit, is_frac in _numbers_in(observation):
        if unit in ("%", "pt", "ポイント") or is_frac:
            ok = any(abs(v - value) <= (0.051 if is_frac else 0.5) for v in allowed)
        else:
            ok = any(abs(v - value) < 1e-9 for v in allowed)
        if not ok:
            bad.append(f"{value:g}{unit}")
    return bad


def check_p3(run: Run) -> list[dict]:
    c = Checker("P3")
    cfg = load_settings()
    stats = read_json(run.patent / "corpus_stats.json")
    if stats is None:
        c.add("取込", False, "corpus_stats.json が無い。qa ingest を実行する")
        return c.results
    limit = float(cfg.get("max_missing_rate", 0.02))
    over = {k: v for k, v in stats.get("missing_rate", {}).items() if v > limit}
    c.add("取込", not over, "必須の項目の欠損が基準を超える：" + "、".join(f"{k} {v:.1%}" for k, v in over.items()))
    dropped, rows = stats.get("dropped_no_text", 0), max(stats.get("rows_read", 1), 1)
    c.add("本文の無い行", dropped / rows <= 0.05,
          f"名称も要約も無い行が {dropped} 件（{dropped / rows:.0%}）あり、集計から除いた。リストの出力の設定を確かめる", warn=True)
    c.add("取込の上限", not stats.get("truncated"),
          f"上限の {stats.get('max_families')} 件を超えたので、新しいものから絞った。検索式を狭めることを勧める", warn=True)
    low = {k: v for k, v in stats.get("merge_rate", {}).items() if v < float(cfg.get("min_merge_rate", 0.8))}
    c.add("リストの結合", not low, "突き合わせできた割合が低い：" + "、".join(f"{k} {v:.0%}" for k, v in low.items()), warn=True)
    miss = stats.get("anchors", {}).get("missing", [])
    c.add("アンカー出願人", not miss, f"母集団に見当たらない：{_short(miss)}。検索式の漏れか、名寄せの違いを確かめる", warn=True)
    if not stats.get("usable", {}).get("applicant_country"):
        prof = c.load("出願人の国籍と種別", run.patent / "applicant_profile.json", ApplicantProfiles, required=False)
        if prof is None and read_json(run.patent / "applicant_profile.json") is None:
            c.add("出願人の国籍と種別", False, "リストに国籍の列が無い。上位出願人の国と種別を applicant_profile.json に書く", warn=True)

    scr = c.load("母集団の点検の形", run.patent / "screening.json", Screening)
    if scr and scr.judgements:
        n = len(scr.judgements)
        hit = sum(j.relevant in ("yes", "borderline") for j in scr.judgements)
        rate = hit / n
        c.add("母集団の適合率", rate >= 0.5, f"推定適合率 {rate:.0%}（{hit}/{n}）。50% 未満なので、検索式を見直す")
        if rate >= 0.5:
            c.add("母集団の適合率（注記）", rate >= 0.7,
                  f"推定適合率 {rate:.0%}。ノイズを除いて集計した旨をレポートに書く", warn=True)

    tax = c.load("分類軸の形", run.patent / "taxonomy.json", Taxonomy)
    if tax:
        lack = [AXES[a] for a in AXES if a not in tax.axes or OTHER not in {l.name for l in tax.axes[a]}]
        c.add("分類軸の「その他」", not lack, f"「その他」が無い軸：{_short(lack)}")
        guide = {"problem": (5, 8), "solution": (6, 10), "application": (4, 8)}
        off = [f"{AXES[a]} {len(tax.axes[a]) - 1} 個" for a in AXES if a in tax.axes
               and not guide[a][0] <= len(tax.axes[a]) - 1 <= guide[a][1]]
        c.add("ラベルの数", not off, "目安から外れている：" + "、".join(off), warn=True)

    manifest = read_json(run.patent / "analysis_manifest.json")
    if manifest is None:
        c.add("集計", False, "analysis_manifest.json が無い。qa analyze を実行する")
        return c.results
    plan = read_json(run.patent / "labeling_plan.json", {}) or {}
    info = manifest.get("labels", {})
    if plan.get("selected"):
        cov = info.get("rows", 0) / plan["selected"]
        c.add("ラベル付けの進み", cov >= 0.98, f"ラベルが付いた文献 {info.get('rows', 0)}/{plan['selected']} 件。残りの束を処理する")
    c.add("ラベルの表記", not info.get("unknown_labels") and not info.get("invalid_rows"),
          f"分類の定義に無いラベルを「その他」に寄せた：{info.get('unknown_labels')}。形の正しくない行 {info.get('invalid_rows', 0)} 件",
          warn=True)
    for ax, ja in AXES.items():
        t = run.patent / "tables" / f"T-P07-{ax}.csv"
        if t.exists():
            with t.open(encoding="utf-8-sig", newline="") as fh:
                share = next((float(r["構成比(%)"]) for r in csv.DictReader(fh) if r["ラベル"] == OTHER), 0.0)
            c.add(f"「その他」の割合（{ja}）", share <= 20, f"{share}%。分類軸を 1 回見直してやり直す", warn=True)

    items = manifest.get("analyses", {})
    not_run = [p for p, i in items.items() if i["required"] and not i["run"]]
    silent = [p for p in not_run if not items[p].get("note")]
    c.add("必須の分析", not silent, f"実行されておらず、理由も無い：{_short(silent)}")
    if not_run and not silent:
        c.add("必須の分析（未実行）", False, "；".join(f"{p}：{items[p]['note']}" for p in not_run), warn=True)

    known = {t["id"] for i in items.values() for t in i["tables"]} | {f["id"] for i in items.values() for f in i["figures"]}
    pf = c.load("特許の所見の形", run.patent / "patent_findings.json", PatentFindings)
    if pf:
        ran = {p for p, i in items.items() if i["run"] and i["required"]}
        uncovered = sorted(ran - {f.analysis for f in pf.findings})
        c.add("分析ごとの所見", not uncovered, f"所見の無い分析：{_short(uncovered)}")
        dangling = [f.id for f in pf.findings if any(e not in known for e in f.evidence)]
        c.add("所見の根拠", not dangling, f"存在しない表や図を参照している：{_short(dangling)}")
        base = {float(v) for v in manifest.get("population", {}).values() if isinstance(v, (int, float))}
        base |= {float(v) for v in manifest.get("period", {}).values() if isinstance(v, (int, float))}
        wrong = []
        for f in pf.findings:
            allowed = set(base)
            for e in f.evidence:
                tids = [e] if e.startswith("T-") else [t["id"] for t in items.get(f.analysis, {}).get("tables", [])]
                for tid in tids:
                    allowed |= _table_numbers(run.patent / "tables" / f"{tid}.csv")
            bad = check_numbers(f.observation, allowed)
            if bad:
                wrong.append(f"{f.id}（{'、'.join(bad[:4])}）")
        c.add("所見の数値", not wrong, f"根拠にした表に無い数値がある：{_short(wrong, 6)}。表にある数値だけを書く")
        share_word = [f.id for f in pf.findings if "シェア" in f.observation + f.interpretation]
        c.add("用語（シェア）", not share_word,
              f"特許の所見で「シェア」を使っている：{_short(share_word)}。「出願に占める割合」と書く", warn=True)
    return c.results


# --------------------------------------------------------------------------- P4
def check_p4(run: Run) -> list[dict]:
    c = Checker("P4")
    integ = read_json(run.integrated / "integration.json")
    if integ is None:
        c.add("突き合わせ", False, "40_integrated/integration.json が無い")
        return c.results
    missing = [x for x in X_ITEMS if not integ.get(x)]
    c.add("突き合わせ", not missing, f"そろっていない：{_short(missing)}")
    x6, x7 = integ.get("X-6") or {}, integ.get("X-7") or {}
    lack6 = [k for k in ("intensity", "success_factors", "positions") if not x6.get(k)]
    c.add("競争環境の評価（X-6）", not lack6, f"項目が無い：{_short(lack6)}")
    pre, steps = x7.get("preconditions") or [], x7.get("next_steps") or []
    c.add("総合評価（X-7）", bool(x7.get("answer")) and 3 <= len(pre) <= 5 and 2 <= len(steps) <= 3,
          f"問いへの答え、判断の前提条件（3〜5 個、いま {len(pre)} 個）、次の一手（2〜3 個、いま {len(steps)} 個）をそろえる")
    hyp, _ = validate(Hypotheses, read_json(run.nonpatent / "hypotheses.json", {"hypotheses": []}))
    open_h = [h.id for h in (hyp.hypotheses if hyp else []) if h.verdict is None]
    c.add("仮説の判定", not open_h, f"判定の無い仮説：{_short(open_h)}")
    return c.results


# --------------------------------------------------------------------------- P5
def _sentences(text: str) -> list[str]:
    """文に分ける。句点の直後に置かれた根拠 ID は、前の文に付ける。"""
    parts = [p for p in re.split(r"(?<=。)", text) if p.strip()]
    out: list[str] = []
    for p in parts:
        m = re.match(r"^\s*((?:\[(?:S|L|T|F|D)-[^\]\s]+\]\s*)+)(.*)$", p, re.S)
        if m and out:
            out[-1] += m.group(1)
            p = m.group(2)
        if p.strip():
            out.append(p)
    return out


def report_texts(report: Report) -> list[tuple[str, str]]:
    """本文の文章を（場所、文章）で返す。"""
    texts = []
    for ch in report.chapters:
        for i, b in enumerate(ch.blocks):
            where = f"第 {ch.no} 章 ブロック {i + 1}"
            if b.type in ("p", "box") and b.text:
                texts.append((where, b.text))
            for it in b.items:
                texts.append((where, it))
            if b.type == "step":
                texts += [(f"第 {ch.no} 章 問い {b.no}", p.text) for p in b.paras if p.text]
                texts += [(f"第 {ch.no} 章 問い {b.no} 補助 {s.id}", s.text) for s in b.supports]
    return texts


def body_figures(report: Report) -> list[tuple[int, str]]:
    """本文に置かれた図を（章、ID）で返す。ふつうの図、ステップの主図、補助の図。重複もそのまま。"""
    out = []
    for ch in report.chapters:
        for b in ch.blocks:
            if b.type == "figure":
                out.append((ch.no, b.id))
            elif b.type == "step":
                out += [(ch.no, b.main)] + [(ch.no, s.id) for s in b.supports if not s.id.startswith("T-")]
    return out


def check_storyline(c: Checker, report: Report, prof: dict, items: dict, figures: set[str], tables: set[str]) -> None:
    """プロファイルの決まり（仕様書 2.9、5.5）：問いの連鎖、図の重複、本文に置く図、1 章の図の数。"""
    rep = prof["report"]
    shown = body_figures(report)
    ids = [f for _, f in shown]
    dup = sorted({f for f in ids if ids.count(f) > 1})
    c.add("図の重複", not dup, f"同じ図を本文に 2 回置いている：{_short(dup)}")
    steps = [(ch.no, b) for ch in report.chapters for b in ch.blocks if b.type == "step"]
    if rep["storyline"]:
        nos = [b.no for _, b in steps]
        c.add("問いの連鎖", nos == [1, 2, 3, 4, 5], f"ステップは 1〜5 の順に 5 つ置く（いま {nos}）")
        bad = []
        for _, b in steps:
            lack = []
            if not b.title.strip() or not b.question.strip():
                lack.append("問いか主張が無い")
            if b.main not in figures:
                lack.append(f"主図 {b.main or '（空）'} が無い")
            if not any(p.layer == "fact" for p in b.paras) or not any(p.layer == "interpretation" for p in b.paras):
                lack.append("事実と解釈の段落がそろっていない")
            if not b.supports:
                lack.append("補助の図が無い")
            ghost = [s.id for s in b.supports if s.id not in figures and s.id not in tables]
            if ghost:
                lack.append(f"補助の図・表が存在しない：{_short(ghost)}")
            if b.no != 5 and not b.next.strip():
                lack.append("次の問いが無い")
            if lack:
                bad.append(f"問い {b.no}（{'、'.join(lack)}）")
        c.add("ステップの中身", not bad, "；".join(bad))
        loose = [f"問い {b.no}" for _, b in steps if not EVIDENCE.search(" ".join(p.text for p in b.paras))]
        c.add("ステップの根拠", not loose, f"主図や表の根拠 ID が、事実の段落に無い：{_short(loose)}", warn=True)
    elif steps:
        c.add("問いの連鎖", False, f"プロファイル「{prof['name']}」はステップを使わない構成。ふつうの図と段落で書く", warn=True)
    sup = rep.get("supersedes") or {}
    missing = []
    for pid in rep.get("must_show") or []:
        if items.get(pid, {}).get("run"):
            missing += [f["id"] for f in items[pid]["figures"] if f["id"] not in ids and sup.get(f["id"]) not in ids]
    c.add("本文に置く図", not missing, f"このプロファイルで本文に置くと決めた図が、本文に無い：{_short(missing, 12)}")
    limit = int(rep.get("figures_per_chapter", 3))
    per = {no: sum(1 for n, _ in shown if n == no) for no in {n for n, _ in shown}}
    over = [f"第 {no} 章（{n} 点）" for no, n in sorted(per.items()) if n > limit]
    c.add("1 章の図の数", not over, f"目安の {limit} 点を超えている：{_short(over)}", warn=True)


def check_p5(run: Run) -> list[dict]:
    c = Checker("P5")
    report = c.load("レポートの形", run.report / "report.json", Report)
    if not report:
        return c.results
    qs = [ch.q for ch in report.chapters]
    c.add("章の構成", qs == [f"Q{i}" for i in range(1, 9)], f"章は Q1〜Q8 の順に 8 章にする（いま {qs}）")
    no_p = [ch.no for ch in report.chapters if not any(b.type == "p" for b in ch.blocks)]
    c.add("章の本文", not no_p, f"本文の段落が無い章：{_short(no_p)}")
    c.add("付録", all(k in report.appendix for k in ("A", "G")), "付録 A（調査の方法と範囲）と付録 G（限界と注意）の本文が要る")

    sources = {s["id"]: s for s in (read_json(run.nonpatent / "sources.json", {}) or {}).get("sources", [])}
    undated = {i for i, s in sources.items() if s.get("undated")}
    manifest = read_json(run.patent / "analysis_manifest.json", {}) or {}
    items = manifest.get("analyses", {})
    tables = {t["id"] for i in items.values() for t in i["tables"]}
    figures = {f["id"] for i in items.values() for f in i["figures"]}
    try:
        from .ingest import load_corpus
        docs = {f"D-{d}" for d in load_corpus(run)["doc_id"]}
    except QaError:
        docs = set()
    entities = read_json(run.nonpatent / "entities.json", {}) or {}
    stats = read_json(run.patent / "corpus_stats.json", {}) or {}
    names = {p.get("name") for p in entities.get("players", []) if isinstance(p, dict)}
    names |= {a["applicant"] for a in stats.get("top_applicants", [])[:15]}
    names = {n for n in names if n and len(n) >= 2}

    def exists(eid: str) -> bool:
        return eid in sources or eid in tables or eid in figures or eid in docs

    texts = report_texts(report)
    all_ids: list[str] = []
    need = have = 0
    lacking, leads_cited, boast, share, undated_bare = [], [], [], [], []
    for where, text in texts:
        for s in _sentences(text):
            ids = EVIDENCE.findall(s)
            all_ids += ids
            if any(i.startswith("L-") for i in ids):
                leads_cited.append(where)
            if any(i in undated for i in ids) and not ATTRIB.search(EVIDENCE.sub("", s)):
                undated_bare.append(f"{where}「{EVIDENCE.sub('', s).strip()[:24]}…」")
            plain = EVIDENCE.sub("", s)
            if _numbers_in(plain) or any(n in plain for n in names):
                need += 1
                if ids:
                    have += 1
                elif len(lacking) < 8:
                    lacking.append(f"{where}「{plain.strip()[:30]}…」")
            if BOAST.search(plain) and not ATTRIB.search(plain):
                boast.append(where)
            if "シェア" in plain and any(i.startswith(("T-P", "F-P")) for i in ids) and not any(i.startswith("S-") for i in ids):
                share.append(where)
    for cl in [*report.summary.answer, *report.summary.pillars, report.summary.stage, report.summary.competition]:
        all_ids += cl.evidence + EVIDENCE.findall(cl.text)
    fig_blocks = [f for _, f in body_figures(report)]
    rate = have / need if need else 1.0
    c.add("根拠 ID の付与", rate >= 0.9, f"数値・固有名詞を含む文 {need} のうち {have} に根拠 ID（{rate:.0%}）。無い文の例：{_short(lacking, 5)}")
    ghost = sorted({i for i in all_ids if not i.startswith("L-") and not exists(i)} | {f for f in fig_blocks if f not in figures})
    c.add("根拠 ID の参照先", not ghost, f"存在しない出典・表・図・文献：{_short(ghost)}")
    prof = report_profile(run)
    check_storyline(c, report, prof, {p: i for p, i in items.items() if p in prof["analyses"]}, figures, tables)
    c.add("情報源の除外（レポート）", not leads_cited, f"手がかり（C）を引用している：{_short(sorted(set(leads_cited)))}")

    weak = []
    for label, cl in [*[(f"根拠の柱 {i + 1}", p) for i, p in enumerate(report.summary.pillars)],
                      ("技術の現在地", report.summary.stage), ("競争の状況", report.summary.competition)]:
        ids = list(dict.fromkeys(cl.evidence + EVIDENCE.findall(cl.text)))
        if any(i in undated for i in ids):
            weak.append(f"{label}（掲載日不明の出典を使っている）")
            continue
        tf = [i for i in ids if i.startswith(("T-", "F-"))]
        ss = [i for i in ids if i in sources]
        if ids and len(tf) == len(ids):
            continue                                  # 集計表の数値そのものを述べる文は、表との一致で足りる
        origins = {sources[i].get("origin", i) for i in ss} | set(tf)
        grade_a = bool(tf) or any(sources[i].get("grade") == "A" for i in ss)
        if len(origins) < 2 or not grade_a:
            weak.append(f"{label}（独立した根拠 {len(origins)} 件、A {'あり' if grade_a else 'なし'}）")
    c.add("掲載日不明の出典の引用", not undated_bare,
          f"掲載日不明の出典を引く文に「同社は〜としている」などの主語が無い：{_short(undated_bare, 5)}")
    c.add("サマリーの裏付け", not weak, f"独立した 2 件以上の根拠（うち 1 件は A）が要る：{_short(weak)}")
    c.add("当事者の自己評価", not boast, f"「世界初」などを主語なしで書いている：{_short(sorted(set(boast)))}", warn=True)
    c.add("用語（シェア）", not share, f"特許の集計に基づく文で「シェア」を使っている：{_short(sorted(set(share)))}", warn=True)
    no_conf = [f"第 {ch.no} 章" for ch in report.chapters for b in ch.blocks
               if b.layer == "implication" and not re.search(r"確度[：:（(]?\s*[高中低]", b.text)]
    c.add("示唆の確度", not no_conf, f"示唆の段落に確度（高／中／低）が無い：{_short(sorted(set(no_conf)))}", warn=True)

    html = run.report / "report.html"
    if c.add("HTML の出力", html.exists(), "report.html が無い。qa render を実行する"):
        body = html.read_text(encoding="utf-8")
        ext = re.findall(r"<(?:script|img|iframe)[^>]+src\s*=\s*[\"']https?://|<link[^>]+href\s*=\s*[\"']https?://"
                         r"|@import\s|url\(\s*[\"']?https?://", body)
        c.add("HTML の外部読込", not ext, f"外部からの読込が {len(ext)} か所ある")
    meta = read_json(run.report / "render.json", {}) or {}
    c.add("PDF の出力", (run.report / "report.pdf").exists(), meta.get("pdf_error") or "report.pdf が無い")
    pages = meta.get("body_pages")
    if pages is not None:
        lo, hi = prof["report"]["body_pages"]
        c.add("本文のページ数", lo <= pages <= hi, f"本文 {pages} ページ（「{prof['name']}」の目安は {lo}〜{hi} ページ）", warn=True)
    return c.results


PHASES = {"P0": check_p0, "P1": check_p1, "P2": check_p2, "P3": check_p3, "P4": check_p4, "P5": check_p5}


def run_check(run: Run, phase: str) -> list[dict]:
    phase = phase.upper()
    if phase not in PHASES:
        raise QaError("フェーズは P0〜P5 のいずれか")
    results = PHASES[phase](run)
    path = run.report / "checks.json"
    allr = read_json(path, {}) or {}
    allr[phase] = results
    write_json(path, allr)
    run.log("check", phase=phase, fail=sum(r["status"] == "fail" for r in results),
            warn=sum(r["status"] == "warn" for r in results))
    return results
