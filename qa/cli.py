"""qa コマンド（仕様書 8.1）。エージェントに任せない仕事をここで行う。"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from datetime import date
from pathlib import Path

from .common import ROOT, QaError, Run, read_json


def _run(path: str) -> Run:
    run = Run(path)
    if not run.exists():
        raise QaError(f"実行フォルダが無い：{run.dir}")
    return run


def cmd_init(args) -> int:
    theme = unicodedata.normalize("NFKC", args.theme).strip()
    slug = re.sub(r"[\\/:*?\"<>|\s]+", "-", theme)[:20].strip("-") or "run"
    run = Run(Path(args.dir) / (args.id or f"{date.today():%Y%m%d}-{slug}"))
    if run.exists() and any(run.dir.iterdir()):
        raise QaError(f"すでにある：{run.dir}")
    run.ensure()
    (run.request / "request.md").write_text(f"# 依頼\n\nテーマ：{theme}\n\n（依頼文の原文をここに貼る）\n", encoding="utf-8")
    run.log("init", theme=theme)
    print(run.dir)
    return 0


def cmd_status(args) -> int:
    run = _run(args.run)
    lists = [p for p in run.inbox.glob("*") if p.suffix.lower() in (".csv", ".tsv", ".xlsx", ".xlsm", ".xls")]
    plan = read_json(run.patent / "labeling_plan.json", {}) or {}
    n_batches = len(plan.get("batches", []))
    n_answers = len(list((run.patent / "labels").glob("*.jsonl"))) if (run.patent / "labels").exists() else 0
    steps = [
        ("P0 問いの定義", (run.request / "brief.json").exists(), "brief.json を書き、qa check P0"),
        ("P1 出典の台帳", (run.nonpatent / "sources.json").exists(), "source_candidates.json を書き、qa sources"),
        ("P1 所見と仮説", all((run.nonpatent / n).exists() for n in ("findings.json", "entities.json", "hypotheses.json")),
         "findings.json、entities.json、hypotheses.json を書き、qa check P1、qa render --brief"),
        ("P2 検索式", (run.query / "query.json").exists(), "query.json と query_package.md を書き、qa check P2"),
        ("H2 出願リストの投入", bool(lists), f"担当者が {run.inbox} に出願リストを置く（止まって待つ）"),
        ("P3 取込", (run.patent / "corpus.parquet").exists(), "qa ingest"),
        ("P3 母集団の点検", (run.patent / "screening.json").exists(), "qa sample screening → screening.json を書く"),
        ("P3 分類軸", (run.patent / "taxonomy.json").exists(), "qa sample taxonomy → taxonomy.json を書く"),
        ("P3 ラベル付け", n_batches > 0 and n_answers >= n_batches, f"qa sample labeling → 束ごとに labels/ に書く（{n_answers}/{n_batches}）"),
        ("P3 集計", (run.patent / "analysis_manifest.json").exists(), "qa analyze"),
        ("P3 所見", (run.patent / "patent_findings.json").exists(), "patent_findings.json を書き、仮説に判定を付け、qa check P3"),
        ("P4 統合分析", (run.integrated / "integration.json").exists(), "integration.json を書き、qa check P4"),
        ("P5 レポート", (run.report / "report.json").exists(), "report.json を書く"),
        ("P5 出力", (run.report / "report.html").exists(), "qa render、qa check P5"),
    ]
    checks = read_json(run.report / "checks.json", {}) or {}
    nxt = None
    for name, done, todo in steps:
        print(f"  [{'済' if done else '　'}] {name}")
        if not done and nxt is None:
            nxt = (name, todo)
    for phase, results in checks.items():
        fails = [r["check"] for r in results if r["status"] == "fail"]
        warns = sum(r["status"] == "warn" for r in results)
        print(f"  検査 {phase}：不合格 {len(fails)}、警告 {warns}" + (f"（{'、'.join(fails[:4])}）" if fails else ""))
    print("次にすること：" + (f"{nxt[0]} — {nxt[1]}" if nxt else "すべて済み。担当者の最終確認（H3）"))
    return 0


def cmd_blocked(args) -> int:
    from .sources import load_policy
    print(json.dumps(load_policy().blocked, ensure_ascii=False))
    return 0


def cmd_sources(args) -> int:
    from .sources import grade_candidates
    s = grade_candidates(_run(args.run))
    print(f"出典 {s['sources']} 件（A {s['A']}、B {s['B']}）／手がかり {s['leads']} 件／対象外として除外 {s['excluded']} 件")
    if s["llm_graded"]:
        print(f"一覧に無いサイトで、エージェントの判定を採ったもの {len(s['llm_graded'])} 件（最終確認で担当者に見せる）：")
        for g in s["llm_graded"]:
            print(f"  {g['id']} {g['grade']} {g['publisher']}（{g['domain']}）— {g['basis']}")
    for p in s["problems"]:
        print("  要修正：" + p)
    return 1 if s["problems"] else 0


def cmd_ingest(args) -> int:
    from .ingest import ingest
    s = ingest(_run(args.run))
    print(f"取込 {s['rows_read']} 行 → {s['families']} 件（単位：{s['count_unit']}）、期間 {s['period']}")
    if s["dropped_no_text"]:
        print(f"  名称も要約も無い行 {s['dropped_no_text']} 件は、分類できないので除いた")
    if s["truncated"]:
        print(f"  上限の {s['max_families']} 件を超えたので、新しいものから {s['max_families']} 件に絞った。母集団を狭めることを勧める")
    for f in s["files"]:
        print(f"  {f['file']}：{f['kind']}、{f['rows']} 行、判別できた項目 {len(f['columns'])} 個")
    if s["merge_rate"]:
        print("  突き合わせできた割合：" + "、".join(f"{k} {v:.0%}" for k, v in s["merge_rate"].items()))
    print(f"  出願人：{s['applicant_source']}（{s['applicants_total']} 者）")
    print("  欠損：" + "、".join(f"{k} {v:.1%}" for k, v in s["missing_rate"].items()))
    print("  使える項目：" + "、".join(k for k, v in s["usable"].items() if v))
    if s["unused_columns"]:
        print("  対応していない列：" + "、".join(s["unused_columns"][:30]))
    for pid, c in s["capabilities"].items():
        if c["note"]:
            print(f"  {pid}：{'実行する' if c['run'] else '実行しない'} — {c['note']}")
    a = s["anchors"]
    if a["found"] or a["missing"]:
        print(f"  アンカー出願人：含まれる {len(a['found'])} 社" + (f"、見当たらない {'、'.join(a['missing'])}" if a["missing"] else ""))
    return 0


def cmd_sample(args) -> int:
    from .sample import sample
    print(json.dumps(sample(_run(args.run), args.purpose), ensure_ascii=False, indent=1))
    return 0


def cmd_analyze(args) -> int:
    from .analyze import analyze
    m = analyze(_run(args.run), profile=args.profile)
    p, pop = m["period"], m["population"]
    print(f"構成：{m['profile']['name']}（{m['profile']['id']}）")
    print(f"集計の対象 {pop['families']} 件（ノイズとして除外 {pop['excluded_as_noise']} 件、ラベル付き {pop['labeled']} 件）、"
          f"期間 {p['from']}〜{p['to']} 年（{p['last_full_year'] + 1} 年以降は未公開分を含む）")
    for pid, item in m["analyses"].items():
        mark = "実行" if item["run"] else "未実行"
        print(f"  {pid} {item['name']}：{mark}" + (f" — {item['note']}" if not item["run"] else
              f"（表 {len(item['tables'])}、図 {len(item['figures'])}）"))
    return 0


def cmd_check(args) -> int:
    from .check import run_check
    results = run_check(_run(args.run), args.phase)
    mark = {"pass": "合格　", "warn": "警告　", "fail": "不合格"}
    for r in results:
        print(f"  [{mark[r['status']]}] {r['check']}" + (f" — {r['detail']}" if r["detail"] else ""))
    fails = sum(r["status"] == "fail" for r in results)
    print(f"{args.phase.upper()}：" + ("不合格あり。直してから再実行する" if fails else "次に進める"))
    return 1 if fails else 0


def cmd_render(args) -> int:
    from .render import render, render_brief
    run = _run(args.run)
    if args.brief:
        print(render_brief(run)["html"])
        return 0
    info = render(run, pdf=not args.no_pdf, profile=args.profile)
    print(f"構成：{info['profile']}")
    print(info["html"])
    if "pdf" in info:
        print(f"{info['pdf']}（全 {info['pages']} ページ、本文 {info['body_pages']} ページ、{info['browser']} で出力）")
    if "pdf_error" in info:
        print("PDF を作れなかった：" + info["pdf_error"])
        return 1
    return 0


def cmd_merge(args) -> int:
    from .research import merge
    m = merge(_run(args.run), force=args.force)
    print("担当別：" + "、".join(f"{g} 候補 {v['candidates']}・所見 {v['findings']}" for g, v in m["groups"].items()))
    s = m["sources"]
    print(f"出典 {s['sources']} 件（A {s['A']}、B {s['B']}、うち掲載日不明 {s['undated']}）／手がかり {s['leads']} 件／対象外として除外 {s['excluded']} 件")
    if m["stopped"]:
        for p in m["problems"]:
            print("  要修正：" + p)
        print("直す点があるので、所見の統合には進んでいない。_work/ の該当ファイルを直して、もう一度実行する")
        return 1
    print(f"所見 {m['findings']} 件、落とした所見 {len(m['dropped'])} 件、未取得 {m['not_obtained']} 項目（うち一部のみ未取得 {m['partial']}）、"
          f"プレイヤ {m['players']}、用語 {m['terms']}")
    for d in m["dropped"]:
        print(f"  落とした [{d['group']}] {d['item']}：{d['statement'][:60]}…")
    if m["claims"]:
        print("掲載日不明の出典を引く所見（種類を「主張」に直した。文に主語があるか確かめる）：" + "、".join(m["claims"]))
    if m["lossy"]:
        print("出典の一部が落ちた所見（落ちた出典の記述が文に残っていないか、照合で確かめる）：" + "、".join(m["lossy"]))
    for g, note in m["notes"].items():
        print(f"担当 {g} からの連絡：{note[:400]}")
    print("注意：エンティティの課題・解決策・用途は、落とした出典に由来することがある。分類軸の種にする前に、残った所見から確かめる")
    return 0


def cmd_wayback(args) -> int:
    from .research import wayback
    w = wayback(_run(args.run), refresh=args.refresh)
    print(f"掲載日不明の当事者の候補 {w['targets']} 件のうち、最古の保存日が取れたもの {w['found']} 件（今回聞いたもの {w['asked']} 件）")
    for u in w["none"]:
        print("  保存なし：" + u)
    for u in w["failed"]:
        print("  取得に失敗（次の実行で聞き直す）：" + u)
    return 0


def cmd_verify(args) -> int:
    from . import verify
    run = _run(args.run)
    if args.action == "plan":
        p = verify.plan(run, groups=args.groups, redo_all=args.all)
        if not p["targets"]:
            print("照合に回す所見は無い（すべて照合済み）。やり直すときは --all")
            return 0
        print(f"照合に回す所見 {p['targets']} 件（所見と出典の組 {p['pairs']}）を、{len(p['groups'])} 担当に割り振った")
        for g in p["groups"]:
            print(f"  {g['name']}：出典 {len(g['sources'])} 件、所見 {g['items']} 件 → 割当 {g['assign']} ／結果 {g['result']}")
        print("担当（サブエージェント）ごとに、references/verify_brief.md の指示と割当ファイルを渡す。そろったら qa verify apply")
        return 0
    if args.action == "apply":
        a = verify.apply(run)
        c = a["counts"]
        print(f"判定を記録した所見 {a['applied']} 件：支持 {a['supported']}、一部ずれ {len(a['partly'])}、不支持 {len(a['unsupported'])}、開けず {len(a['unreadable'])}")
        for key, label in (("unsupported", "不支持"), ("partly", "一部ずれ"), ("unreadable", "開けず")):
            for x in a[key]:
                print(f"  [{label}] {x['id']}：{x['note'][:200]}")
        if a["waiting_groups"]:
            print("結果がまだ無い担当：" + "、".join(a["waiting_groups"]) + f"（判定を待っている所見 {len(a['pending'])} 件）")
        if a["changed"]:
            print("割当のあとに文が変わった所見（もう一度 qa verify plan）：" + "、".join(a["changed"]))
        for p in a["problems"]:
            print("  要修正：" + p)
        for d in a["page_dates"]:
            print(f"  掲載日不明の {d['id']} に、担当が日付を見つけた：{d['page_date']}（発行日か確かめて、候補の published を直す）")
        print(f"全体：出典のある所見 {c['findings']} 件、照合済み {c['ok'] + c['fixed']}、ずれが残る {c['open']}、未照合 {c['none'] + c['changed']}、開けず {c['unreadable']}")
        print("一部ずれは qa verify fix <run> <ID> \"直した文\"、不支持は qa verify drop <run> <ID> --reason \"…\"")
        return 1 if a["problems"] else 0
    if args.action == "fix":
        if not args.id or not args.text:
            raise QaError("qa verify fix <run> <所見の ID> \"直した文\" [--note 直した内容]")
        r = verify.fix(run, args.id, args.text, note=args.note or "")
    else:
        if not args.id:
            raise QaError("qa verify drop <run> <所見の ID> --reason \"理由\"")
        r = verify.drop(run, args.id, args.reason or args.text or "")
    c = r["counts"]
    print(f"{r['id']} を{'直した' if args.action == 'fix' else '落とした'}。ずれが残る所見 {c['open']} 件")
    return 0


def cmd_demo(args) -> int:
    from .demo import build
    out = build(Path(args.dir) / args.id, patentsight=not args.no_patentsight, pdf=not args.no_pdf, profile=args.profile)
    for phase in ("P0", "P1", "P2", "P3", "P4", "P5"):
        fails = [r for r in out[phase] if r["status"] == "fail"]
        warns = [r for r in out[phase] if r["status"] == "warn"]
        print(f"{phase}：不合格 {len(fails)}、警告 {len(warns)}")
        for r in fails + warns:
            print(f"  [{'不合格' if r['status'] == 'fail' else '警告'}] {r['check']} — {r['detail']}")
    print(out["render"].get("html", ""))
    print(out["render"].get("pdf", out["render"].get("pdf_error", "")))
    return 1 if any(r["status"] == "fail" for ph in ("P0", "P1", "P2", "P3", "P4", "P5") for r in out[ph]) else 0


def cmd_profiles(args) -> int:
    from .common import list_profiles, load_settings
    default = load_settings().get("default_profile") or "simple"
    for p in list_profiles():
        mark = "（既定）" if p.get("id") == default else ""
        print(f"{p.get('id')}　{p.get('name')}{mark}：{p.get('description', '')}")
    print("依頼ごとに変えるときは brief.json の profile に ID を書く。既定は config/normalize.yaml の default_profile。")
    return 0


def cmd_hook(args) -> int:
    from .sources import main_hook
    main_hook()
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="qa", description="技術動向クイック分析の補助コマンド")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init", help="実行フォルダを作る")
    p.add_argument("theme")
    p.add_argument("--id")
    p.add_argument("--dir", default=str(ROOT / "runs"))
    p.set_defaults(fn=cmd_init)
    for name, fn, hlp in (("status", cmd_status, "進み具合と次にすること"), ("sources", cmd_sources, "出典の候補に等級を付ける"),
                          ("ingest", cmd_ingest, "出願リストを取り込む"), ("analyze", cmd_analyze, "集計と作図")):
        p = sub.add_parser(name, help=hlp)
        p.add_argument("run")
        if name == "analyze":
            p.add_argument("--profile", help="構成（config/profiles/ の ID）。指定しなければ依頼票、設定の既定の順")
        p.set_defaults(fn=fn)
    p = sub.add_parser("sample", help="エージェントに読ませる文献を抽出する")
    p.add_argument("run")
    p.add_argument("purpose", choices=["screening", "taxonomy", "labeling"])
    p.set_defaults(fn=cmd_sample)
    p = sub.add_parser("check", help="品質基準の検査")
    p.add_argument("run")
    p.add_argument("phase")
    p.set_defaults(fn=cmd_check)
    p = sub.add_parser("render", help="HTML と PDF を出力する")
    p.add_argument("run")
    p.add_argument("--brief", action="store_true", help="非特許ブリーフ（速報）を出力する")
    p.add_argument("--no-pdf", action="store_true")
    p.add_argument("--profile", help="構成（config/profiles/ の ID）。指定しなければ集計のときの構成")
    p.set_defaults(fn=cmd_render)
    p = sub.add_parser("demo", help="架空のデータで全工程を通す")
    p.add_argument("--id", default="demo")
    p.add_argument("--dir", default=str(ROOT / "runs"))
    p.add_argument("--no-patentsight", action="store_true", help="Patentfield のリストだけで通す")
    p.add_argument("--no-pdf", action="store_true")
    p.add_argument("--profile", help="構成（config/profiles/ の ID）。指定しなければ設定の既定")
    p.set_defaults(fn=cmd_demo)
    p = sub.add_parser("merge", help="並行で調べた担当の出力（_work/*.json）を統合する")
    p.add_argument("run")
    p.add_argument("--force", action="store_true", help="統合のあとに直したファイルがあっても上書きする")
    p.set_defaults(fn=cmd_merge)
    p = sub.add_parser("wayback", help="掲載日不明の当事者のページの、最古の保存日を取る")
    p.add_argument("run")
    p.add_argument("--refresh", action="store_true", help="すでに聞いたものも聞き直す")
    p.set_defaults(fn=cmd_wayback)
    p = sub.add_parser("verify", help="所見と出典の照合（plan／apply／fix／drop）")
    p.add_argument("action", choices=["plan", "apply", "fix", "drop"])
    p.add_argument("run")
    p.add_argument("id", nargs="?", help="fix／drop：所見の ID")
    p.add_argument("text", nargs="?", help="fix：直した文")
    p.add_argument("--note", help="fix：直した内容")
    p.add_argument("--reason", help="drop：落とす理由")
    p.add_argument("--groups", type=int, help="plan：担当の数（指定しなければ件数から決める）")
    p.add_argument("--all", action="store_true", help="plan：照合済みの所見もやり直す")
    p.set_defaults(fn=cmd_verify)
    sub.add_parser("profiles", help="構成（プロファイル）の一覧を表示する").set_defaults(fn=cmd_profiles)
    sub.add_parser("blocked", help="Web 検索で除外するサイトの一覧を表示する").set_defaults(fn=cmd_blocked)
    sub.add_parser("hook", help="Claude Code のフック（標準入力から読む）").set_defaults(fn=cmd_hook)
    args = ap.parse_args(argv)
    try:
        return args.fn(args)
    except QaError as e:
        print(f"エラー：{e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
