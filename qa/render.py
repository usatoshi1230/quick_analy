"""レポートの出力（仕様書 5.4）。

report.json（正本）と上流の成果物から、単一ファイルの HTML を作り、同じ HTML から PDF を作る。
付録 B〜F は成果物から自動で組み立てる。付録 A と G は、report.json の本文に自動の集計を足す。
"""

from __future__ import annotations

import csv
import html
import re
from datetime import date
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from .check import EVIDENCE
from .common import (AXES, CUSTOM, N_ITEMS, QUESTIONS, TEMPLATES, QaError, Run, read_json, read_yaml, report_profile,
                     write_json)
from .models import Report, validate
from .verify import summarize

LAYER_JA = {"fact": "事実", "interpretation": "解釈", "implication": "示唆"}


def _csv(path: Path, limit: int | None = None) -> tuple[list[str], list[list[str]]]:
    if not path.exists():
        return [], []
    with path.open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.reader(fh))
    if not rows:
        return [], []
    return rows[0], rows[1:limit + 1 if limit else None]


def _svg(path: Path, label: str) -> Markup:
    """SVG をそのまま埋め込む。大きさは図の元の寸法のままで、幅が足りないときだけ CSS で縮める。"""
    if not path.exists():
        return Markup(f'<p class="missing">図が無い：{html.escape(path.name)}</p>')
    s = path.read_text(encoding="utf-8")
    s = s[s.index("<svg"):]
    s = s.replace("<svg", f'<svg role="img" aria-label="{html.escape(label, quote=True)}"', 1)
    return Markup(s)


def figure_ids(report) -> list[str]:
    """本文に置かれた図の ID（ふつうの図、ステップの主図、補助の図）。重複もそのまま返す。"""
    ids = []
    for ch in report.chapters:
        for b in ch.blocks:
            if b.type == "figure":
                ids.append(b.id)
            elif b.type == "step":
                ids += [b.main] + [s.id for s in b.supports if not s.id.startswith("T-")]
    return ids


class Linker:
    """本文の根拠 ID（[S-012] など）を、付録へのリンクにする。"""

    def __init__(self, sources: dict, tables: dict, figures_shown: set[str], docs: set[str]) -> None:
        self.sources, self.tables, self.figures_shown, self.docs = sources, tables, figures_shown, docs

    def _one(self, eid: str) -> str:
        if eid in self.sources:
            s = self.sources[eid]
            if s.get("undated"):
                tip = f"掲載日不明（取得 {s.get('accessed', '')}）｜当事者の主張｜{s.get('publisher', '')}｜{s.get('title', '')}"
                return f'<a class="ev ev-u" href="#src-{eid}" data-tip="{html.escape(tip[:130], quote=True)}">{eid}</a>'
            tip = f"{s.get('publisher', '')}｜等級 {s.get('grade', '')}｜{s.get('title', '')}"
            return f'<a class="ev ev-s" href="#src-{eid}" data-tip="{html.escape(tip[:120], quote=True)}">{eid}</a>'
        if eid.startswith("T-"):
            tip = self.tables.get(eid, "集計表")
            return f'<a class="ev ev-t" href="#tbl-{eid}" data-tip="{html.escape(tip, quote=True)}">{eid}</a>'
        if eid.startswith("F-"):
            href = f"#fig-{eid}" if eid in self.figures_shown else "#appendix-B"
            return f'<a class="ev ev-t" href="{href}" data-tip="図">{eid}</a>'
        if eid.startswith("D-"):
            href = f"#doc-{eid[2:]}" if eid[2:] in self.docs else "#appendix-D"
            return f'<a class="ev ev-d" href="{href}" data-tip="特許文献">{eid[2:]}</a>'
        return f'<span class="ev ev-x">{html.escape(eid)}</span>'

    def text(self, raw: str) -> Markup:
        s = html.escape(str(raw))
        s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
        s = EVIDENCE.sub(lambda m: self._one(m.group(1)), s)
        s = re.sub(r"(</a>)\s*(<a class=\"ev)", r"\1\2", s)
        return Markup(s.replace("\n", "<br>"))


def build_context(run: Run, profile: str | None = None) -> dict:
    prof = report_profile(run, profile)
    raw = read_json(run.report / "report.json")
    if raw is None:
        raise QaError("50_report/report.json が無い")
    report, errs = validate(Report, raw)
    if errs:
        raise QaError("report.json の形が正しくない：" + "；".join(errs[:8]))
    brief = read_json(run.request / "brief.json", {}) or {}
    src_list = (read_json(run.nonpatent / "sources.json", {}) or {}).get("sources", [])
    sources = {s["id"]: s for s in src_list}
    leads = (read_json(run.nonpatent / "leads.json", {}) or {}).get("leads", [])
    excluded = (read_json(run.nonpatent / "excluded.json", {}) or {}).get("excluded", [])
    findings = read_json(run.nonpatent / "findings.json", {}) or {}
    hyps = (read_json(run.nonpatent / "hypotheses.json", {}) or {}).get("hypotheses", [])
    stats = read_json(run.patent / "corpus_stats.json", {}) or {}
    manifest = read_json(run.patent / "analysis_manifest.json", {}) or {}
    tax_raw = read_json(run.patent / "taxonomy.json", {}) or {}
    taxonomy = tax_raw.get("axes", {})
    screening = (read_json(run.patent / "screening.json", {}) or {}).get("judgements", [])
    slog = read_yaml(run.inbox / "search_log.yaml", {}) or {}
    items = {p: i for p, i in manifest.get("analyses", {}).items() if p in prof["analyses"]}
    tables = {t["id"]: t["title"] for i in items.values() for t in i["tables"]}
    fig_titles = {f["id"]: f["title"] for i in items.values() for f in i["figures"]}
    fig_keys = {f["id"]: f.get("key") or [] for i in items.values() for f in i["figures"]}
    shown = set(figure_ids(report))
    d_cols, d_rows = _csv(run.patent / "tables" / "T-P11.csv")
    doc_ids = {r[0] for r in d_rows}
    link = Linker(sources, tables, shown, doc_ids)

    def blocks(bs) -> list[dict]:
        out = []
        for b in bs:
            d = {"type": b.type, "title": b.title, "note": b.note, "id": b.id,
                 "layer": LAYER_JA.get(b.layer or "", ""), "layer_key": b.layer or ""}
            if b.type in ("p", "box"):
                d["html"] = link.text(b.text)
            elif b.type == "list":
                d["items"] = [link.text(i) for i in b.items]
            elif b.type == "figure":
                d.update(figure(b.id, b.title))
            elif b.type == "table":
                d.update(table(b.id, b.columns, b.rows, int(getattr(b, "limit", 10) or 10), b.title))
            elif b.type == "step":
                sups = []
                for s in b.supports:
                    e = {"id": s.id, "role": s.role, "html": link.text(s.text), "is_table": s.id.startswith("T-")}
                    e.update(table(s.id, getattr(s, "columns", []) or [], [], int(getattr(s, "limit", 8) or 8), "")
                             if e["is_table"] else figure(s.id, ""))
                    sups.append(e)
                d.update({"no": b.no, "question": b.question, "main": figure(b.main, ""), "main_id": b.main,
                          "paras": blocks(b.paras), "supports": sups, "next": b.next})
            out.append(d)
        return out

    def figure(fid: str, title: str) -> dict:
        return {"svg": _svg(run.patent / "figures" / f"{fid}.svg", title or fig_titles.get(fid, fid)),
                "title": title or fig_titles.get(fid, ""), "key": fig_keys.get(fid, [])}

    def table(tid: str, cols: list, rows: list, limit: int, title: str) -> dict:
        if not rows and tid:
            all_cols, all_rows = _csv(run.patent / "tables" / f"{tid}.csv", limit)
            keep = [i for i, c in enumerate(all_cols) if not cols or c in cols]
            cols, rows = [all_cols[i] for i in keep], [[r[i] for i in keep] for r in all_rows]
        return {"columns": cols, "rows": [[link.text(v) if isinstance(v, str) else v for v in r] for r in rows],
                "title": title or tables.get(tid, "")}

    def claim(cl) -> dict:
        ids = [i for i in cl.evidence if f"[{i}]" not in cl.text]
        return {"html": link.text(cl.text + "".join(f"[{i}]" for i in ids))}

    n_scr = len(screening)
    hit = sum(j.get("relevant") in ("yes", "borderline") for j in screening)
    tax_tables = {}
    for ax, ja in AXES.items():
        cols, rows = _csv(run.patent / "tables" / f"T-P07-{ax}.csv")
        counts = {r[0]: (r[1], r[2]) for r in rows} if cols else {}
        tax_tables[ja] = [{"name": l.get("name"), "definition": l.get("definition", ""), "include": l.get("include", ""),
                           "exclude": l.get("exclude", ""), "count": counts.get(l.get("name"), ("", ""))[0],
                           "share": counts.get(l.get("name"), ("", ""))[1], "group": l.get("group") or ""}
                          for l in taxonomy.get(ax, [])]
    if taxonomy.get(CUSTOM) and "P-25" in items:          # テーマ固有の軸（俯瞰版）
        cols, rows = _csv(run.patent / "tables" / "T-P25.csv")
        counts = {r[0]: (r[1], r[2]) for r in rows} if cols else {}
        tax_tables[tax_raw.get("custom_axis") or "固有の軸"] = [
            {"name": l.get("name"), "definition": l.get("definition", ""), "include": l.get("include", ""),
             "exclude": l.get("exclude", ""), "count": counts.get(l.get("name"), ("", ""))[0],
             "share": counts.get(l.get("name"), ("", ""))[1], "group": ""} for l in taxonomy.get(CUSTOM, [])]
    ctx = {
        "profile": {"id": prof["id"], "name": prof["name"], "description": prof.get("description", "")},
        "storyline": [{"no": b.no, "title": b.title, "chapter": ch.no} for ch in report.chapters for b in ch.blocks
                      if b.type == "step"],
        "meta": {"theme": brief.get("theme", report.meta.get("theme", "")), "date": report.meta.get("date") or date.today().isoformat(),
                 "run_id": run.dir.name, "core_question": brief.get("core_question", ""), **report.meta},
        "summary": {"question": report.summary.question, "answer": [claim(c) for c in report.summary.answer],
                    "pillars": [claim(c) for c in report.summary.pillars], "stage": claim(report.summary.stage),
                    "competition": claim(report.summary.competition), "next_steps": [link.text(s) for s in report.summary.next_steps],
                    "confidence": [link.text(s) for s in report.summary.confidence]},
        "chapters": [{"no": ch.no, "q": ch.q, "question": QUESTIONS.get(ch.q, ""), "title": ch.title,
                      "answer": link.text(ch.answer), "blocks": blocks(ch.blocks), "caveat": link.text(ch.caveat)}
                     for ch in report.chapters],
        "appendix_a": blocks(report.appendix.get("A", [])), "appendix_g": blocks(report.appendix.get("G", [])),
        "method": {"period": manifest.get("period", {}), "searched_on": slog.get("searched_on", ""), "db": slog.get("db", "Patentfield"),
                   "n_sources": len(src_list), "n_a": sum(s.get("grade") == "A" and not s.get("undated") for s in src_list),
                   "n_b": sum(s.get("grade") == "B" and not s.get("undated") for s in src_list),
                   "n_undated": sum(bool(s.get("undated")) for s in src_list), "n_leads": len(leads), "n_excluded": len(excluded),
                   "n_llm": sum(s.get("graded_by") == "llm" for s in src_list),
                   "verify": summarize(findings.get("findings", []))},
        "search": {"query": slog.get("query_used", ""), "hits": slog.get("hits", ""), "family_setting": slog.get("family_setting", ""),
                   "files": stats.get("files", []), "families": stats.get("families", ""), "unit": stats.get("count_unit", ""),
                   "dropped_no_text": stats.get("dropped_no_text", 0), "truncated": stats.get("truncated", False),
                   "max_families": stats.get("max_families", ""),
                   "applicant_source": stats.get("applicant_source", ""), "merge_rate": stats.get("merge_rate", {}),
                   "precision": f"{hit / n_scr:.0%}（{hit}/{n_scr} 件）" if n_scr else "未実施",
                   "anchors": stats.get("anchors", {}), "population": manifest.get("population", {}),
                   "not_run": [(p, i["name"], i["note"]) for p, i in items.items() if not i["run"]],
                   "notes": [(p, i["name"], i["note"]) for p, i in items.items() if i["run"] and i["note"]],
                   "tables": [(tid, title) for tid, title in tables.items()]},
        "taxonomy": tax_tables,
        "notable": {"columns": d_cols, "rows": d_rows},
        "hypotheses": [{**h, "statement_html": link.text(h.get("statement", "")),
                        "evidence_html": link.text("".join(f"[{e}]" for e in h.get("evidence", [])))} for h in hyps],
        "sources": src_list,
        "not_obtained": [{"item": n.get("item"), "name": N_ITEMS.get(n.get("item"), ("",))[0], "searched": n.get("searched", "")}
                         for n in findings.get("not_obtained", [])],
    }
    return ctx


def _env() -> Environment:
    return Environment(loader=FileSystemLoader(str(TEMPLATES)), autoescape=select_autoescape(["html", "j2"]),
                       trim_blocks=True, lstrip_blocks=True)


def _pdf(html_path: Path, pdf_path: Path, header: str) -> dict:
    """同じ HTML をヘッドレスのブラウザで PDF にする。本文だけの版も作ってページ数を数える。"""
    from playwright.sync_api import sync_playwright
    from pypdf import PdfReader

    head = ('<div style="font-size:7.5px;color:#898781;width:100%;padding:0 15mm;display:flex;justify-content:space-between">'
            f"<span>{html.escape(header)}</span><span></span></div>")
    foot = ('<div style="font-size:7.5px;color:#898781;width:100%;text-align:center">'
            '<span class="pageNumber"></span> / <span class="totalPages"></span></div>')
    opts = dict(format="A4", print_background=True, display_header_footer=True, header_template=head,
                footer_template=foot, margin={"top": "17mm", "bottom": "16mm", "left": "15mm", "right": "15mm"})
    last = None
    with sync_playwright() as p:
        for channel in ("chrome", "msedge", None):
            try:
                browser = p.chromium.launch(channel=channel) if channel else p.chromium.launch()
            except Exception as e:  # noqa: BLE001  ブラウザが無ければ次の候補へ
                last = e
                continue
            try:
                page = browser.new_page()
                page.goto(html_path.resolve().as_uri())
                page.pdf(path=str(pdf_path), **opts)
                body_pdf = pdf_path.with_name("_body_only.pdf")
                page.evaluate("document.body.classList.add('body-only')")
                page.pdf(path=str(body_pdf), **opts)
                info = {"browser": channel or "chromium", "pages": len(PdfReader(str(pdf_path)).pages),
                        "body_pages": len(PdfReader(str(body_pdf)).pages)}
                body_pdf.unlink(missing_ok=True)
                return info
            finally:
                browser.close()
    raise QaError("PDF を作るためのブラウザが見つからない（Chrome、Edge、または `uv run playwright install chromium`）："
                  f"{last}")


def render(run: Run, pdf: bool = True, profile: str | None = None) -> dict:
    ctx = build_context(run, profile)
    out_html, out_pdf = run.report / "report.html", run.report / "report.pdf"
    run.archive([out_html, out_pdf])
    out_html.write_text(_env().get_template("report.html.j2").render(**ctx), encoding="utf-8")
    info: dict = {"html": str(out_html), "chapters": len(ctx["chapters"]), "profile": f"{ctx['profile']['name']}（{ctx['profile']['id']}）",
                  "profile_id": ctx["profile"]["id"]}
    if pdf:
        try:
            info.update(_pdf(out_html, out_pdf, f"{ctx['meta']['theme']}｜技術動向の一次分析｜{ctx['meta']['date']}"))
            info["pdf"] = str(out_pdf)
        except Exception as e:  # noqa: BLE001  PDF が作れなくても HTML は残す
            info["pdf_error"] = str(e)
    write_json(run.report / "render.json", info)
    run.log("render", **{k: v for k, v in info.items() if k in ("pages", "body_pages", "browser", "pdf_error")})
    return info


def render_brief(run: Run) -> dict:
    """非特許ブリーフ（速報）。所見・仮説・未取得の項目から自動で組み立てる（仕様書 4.2）。"""
    brief = read_json(run.request / "brief.json")
    findings = read_json(run.nonpatent / "findings.json")
    if brief is None or findings is None:
        raise QaError("brief.json と findings.json が要る")
    src_list = (read_json(run.nonpatent / "sources.json", {}) or {}).get("sources", [])
    sources = {s["id"]: s for s in src_list}
    link = Linker(sources, {}, set(), set())
    by_q: dict[str, list] = {f"Q{i}": [] for i in range(1, 8)}
    for f in findings.get("findings", []):
        q = "Q" + f.get("item", "N0")[1]
        if q in by_q:
            by_q[q].append({"item": f.get("item"), "name": N_ITEMS.get(f.get("item"), ("",))[0],
                            "layer": LAYER_JA.get(f.get("layer"), ""),
                            "html": link.text(f.get("statement", "") + "".join(f"[{s}]" for s in f.get("sources", [])))})
    missing = [{"item": n.get("item"), "name": N_ITEMS.get(n.get("item"), ("",))[0], "searched": n.get("searched", "")}
               for n in findings.get("not_obtained", [])]
    ctx = {"brief": brief, "date": date.today().isoformat(), "run_id": run.dir.name,
           "sections": [{"q": q, "question": QUESTIONS[q], "findings": fs} for q, fs in by_q.items()],
           "missing": missing, "many_missing": len(missing) > 5,
           "hypotheses": (read_json(run.nonpatent / "hypotheses.json", {}) or {}).get("hypotheses", []),
           "sources": src_list, "n_a": sum(s.get("grade") == "A" and not s.get("undated") for s in src_list),
           "n_b": sum(s.get("grade") == "B" and not s.get("undated") for s in src_list),
           "n_undated": sum(bool(s.get("undated")) for s in src_list)}
    out = run.nonpatent / "nonpatent_brief.html"
    out.write_text(_env().get_template("nonpatent_brief.html.j2").render(**ctx), encoding="utf-8")
    run.log("render_brief", findings=len(findings.get("findings", [])))
    return {"html": str(out)}
