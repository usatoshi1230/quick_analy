"""quick_analy を、GitHub の最新版に更新する（Windows は update.bat から呼ぶ。Mac・Linux でも動く）。

git を使わず、GitHub の ZIP を取ってきて、プログラムのファイルだけを入れ替える。ZIP でダウンロードしたフォルダでも使える。

    python tools/update.py                 最新版（main）に更新する
    python tools/update.py --ref v0.3      版を指定して更新する（ブランチ名かタグ名）
    python tools/update.py --dry-run       何が変わるかだけを表示する
    python tools/update.py --rollback      直前の更新を取り消す

ネットワークにつながらないとき（社内など）は、ブラウザで ZIP をダウンロードして展開し、その中の update_offline.bat を使う。
中身は次と同じ：
    python <展開したフォルダ>/tools/update.py --source <展開したフォルダ> --target <いま使っているフォルダ>

守ること：
- runs/（実行フォルダ）、.venv/、_backup/ には触らない。
- 入れ替えるファイルと消すファイルは、先に _backup/<日時>/ に退避する。--rollback で元に戻せる。
- config/ のファイルは、手元で直してあれば上書きしない。新しい版は「<名前>.new」として横に置く。

標準ライブラリだけで動く（更新の途中で、このツール自身の依存が壊れないようにするため）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path

REPO = "usatoshi1230/quick_analy"
ROOT = Path(__file__).resolve().parent.parent
BACKUP = ROOT / "_backup"
STATE = ROOT / ".qa_update.json"              # 前回の更新で配った config の内容（手元で直したかどうかの判定に使う）

# 触らないもの（先頭のフォルダ名・ファイル名）
PROTECT = {"runs", ".venv", "_backup", ".git", ".pytest_cache", "__pycache__", ".qa_update.json"}
# 新しい版に無くなったファイルを消してよいフォルダ（プログラムだけが入っている所）
MANAGED = ("qa", "templates", "tests", "tools", "docs", ".claude/skills", "config/profiles")
# 手元で直すことがあるフォルダ（直してあれば上書きしない）
USER_EDITABLE = ("config",)
# これまでに配った config の内容（SHA-256 の先頭 16 桁）。これと同じなら「手元で直していない」と分かるので、入れ替える。
# このツールを入れる前のフォルダを、初めて更新するときに使う。config を変えて公開するたびに足す。
KNOWN_SHIPPED = {
    "config/applicant_aliases.yaml": ['8a5d16e8a73baa97'],
    "config/normalize.yaml": ['02b6e9462a36406b', 'fb9505960b59896c', 'ffc31ded3fa4a9e9'],
    "config/patent_columns.yaml": ['5d69be1e07b1105b'],
    "config/profiles/overview.yaml": ['0a7c04719875f542'],
    "config/profiles/simple.yaml": ['eb317c2e5e4290bd'],
    "config/source_policy.yaml": ['45b08c3077e76340'],
}


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def rel_files(base: Path) -> list[str]:
    out = []
    for p in sorted(base.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(base).as_posix()
        parts = rel.split("/")
        if parts[0] in PROTECT or "__pycache__" in parts or rel.endswith((".pyc", ".DS_Store")):
            continue
        out.append(rel)
    return out


def version_of(base: Path) -> str:
    spec = base / "docs" / "agent_spec.md"
    if spec.exists():
        for line in spec.read_text(encoding="utf-8").splitlines()[:12]:
            if line.startswith("| 版 |"):
                return line.split("|")[2].strip()
    return "不明"


def fetch(ref: str, dest: Path) -> Path:
    url = f"https://github.com/{REPO}/archive/{ref}.zip"
    print(f"取得中：{url}")
    try:
        with urllib.request.urlopen(url, timeout=60) as res, dest.open("wb") as fh:
            shutil.copyfileobj(res, fh)
    except Exception as e:  # noqa: BLE001
        raise SystemExit(f"ダウンロードできなかった：{e}\n"
                         "ネットワーク（社内のプロキシなら環境変数 HTTPS_PROXY）と、版の名前を確かめる。"
                         "ブラウザで ZIP をダウンロードして、--zip <ファイル> で渡すこともできる。") from e
    return dest


def unpack(zip_path: Path, dest: Path) -> Path:
    with zipfile.ZipFile(zip_path) as z:
        z.extractall(dest)
    tops = [p for p in dest.iterdir() if p.is_dir()]
    base = tops[0] if len(tops) == 1 else dest
    if not (base / "qa").is_dir() or not (base / "pyproject.toml").exists():
        raise SystemExit("ZIP の中身が quick_analy ではない（qa フォルダと pyproject.toml が見当たらない）")
    return base


def plan(new: Path) -> dict:
    """何をするかを決める。add：新しく置く、replace：入れ替える、keep：手元の変更を残す、remove：消す。"""
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    shipped = state.get("shipped", {})
    new_files = rel_files(new)
    todo = {"add": [], "replace": [], "keep": [], "remove": [], "same": 0, "pending": []}
    for rel in new_files:
        cur = ROOT / rel
        if not cur.exists():
            todo["add"].append(rel)
        elif sha(cur) == sha(new / rel):
            todo["same"] += 1
        elif (rel.startswith(tuple(f"{d}/" for d in USER_EDITABLE)) and shipped.get(rel) != sha(cur)
              and sha(cur)[:16] not in KNOWN_SHIPPED.get(rel, [])):
            # 手元で直してある（これまでに配った内容のどれとも違う）。新しい版をすでに .new で置いてあれば、何もしない
            side = ROOT / (rel + ".new")
            todo["pending" if side.exists() and sha(side) == sha(new / rel) else "keep"].append(rel)
        else:
            todo["replace"].append(rel)
    have = set(new_files)
    for d in MANAGED:
        base = ROOT / d
        if base.is_dir():
            for p in sorted(base.rglob("*")):
                rel = p.relative_to(ROOT).as_posix()
                if p.is_file() and rel not in have and "__pycache__" not in rel and not rel.endswith((".pyc", ".new")):
                    todo["remove"].append(rel)
    return todo


def show(todo: dict) -> None:
    names = {"add": "新しく置く", "replace": "入れ替える", "keep": "手元の変更を残す（新しい版は .new で置く）", "remove": "消す"}
    for key, label in names.items():
        if todo[key]:
            print(f"\n{label}：{len(todo[key])} 件")
            for rel in todo[key][:40]:
                print(f"  {rel}")
            if len(todo[key]) > 40:
                print(f"  ほか {len(todo[key]) - 40} 件")
    print(f"\n変わらない：{todo['same']} 件")


def apply(new: Path, todo: dict, ref: str) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    bdir, n = BACKUP / stamp, 1
    while bdir.exists():                         # 同じ秒に 2 回動いても、前の退避を上書きしない
        n += 1
        bdir = BACKUP / f"{stamp}-{n}"
    bdir.mkdir(parents=True)
    for rel in todo["replace"] + todo["remove"]:
        dest = bdir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, dest)
    (bdir / "manifest.json").write_text(json.dumps(
        {"at": stamp, "ref": ref, "from_version": version_of(ROOT), "to_version": version_of(new), "added": todo["add"],
         "replaced": todo["replace"], "removed": todo["remove"], "kept": todo["keep"],
         "state": json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else None},
        ensure_ascii=False, indent=1), encoding="utf-8")
    for rel in todo["add"] + todo["replace"]:
        dest = ROOT / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(new / rel, dest)
    for rel in todo["keep"]:
        shutil.copy2(new / rel, ROOT / (rel + ".new"))
    for rel in todo["remove"]:
        (ROOT / rel).unlink()
    shipped = {rel: sha(new / rel) for rel in rel_files(new) if rel.startswith(tuple(f"{d}/" for d in USER_EDITABLE))}
    STATE.write_text(json.dumps({"updated": stamp, "ref": ref, "version": version_of(new), "shipped": shipped},
                                ensure_ascii=False, indent=1), encoding="utf-8")
    return bdir


def rollback() -> int:
    stamps = sorted(p for p in BACKUP.iterdir() if (p / "manifest.json").exists()
                    and not p.name.endswith("-rolledback")) if BACKUP.is_dir() else []
    if not stamps:
        print("取り消せる更新が無い（_backup/ が空）")
        return 1
    bdir = stamps[-1]
    m = json.loads((bdir / "manifest.json").read_text(encoding="utf-8"))
    print(f"{m['at']} の更新（版 {m['from_version']} → {m['to_version']}）を取り消す")
    for rel in m["replaced"] + m["removed"]:
        dest = ROOT / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(bdir / rel, dest)
    for rel in m["added"]:
        (ROOT / rel).unlink(missing_ok=True)
    for rel in m["kept"]:
        (ROOT / (rel + ".new")).unlink(missing_ok=True)
    if m.get("state") is None:
        STATE.unlink(missing_ok=True)
    else:
        STATE.write_text(json.dumps(m["state"], ensure_ascii=False, indent=1), encoding="utf-8")
    shutil.move(str(bdir), str(bdir.with_name(bdir.name + "-rolledback")))
    print(f"戻した：{len(m['replaced']) + len(m['removed'])} 件、消した：{len(m['added'])} 件。いまの版：{version_of(ROOT)}")
    return 0


def set_target(path: Path) -> None:
    """更新するフォルダを切り替える（既定は、このファイルがあるフォルダ）。"""
    global ROOT, BACKUP, STATE
    ROOT = path
    BACKUP, STATE = ROOT / "_backup", ROOT / ".qa_update.json"


def ask_target() -> Path:
    print("更新したいフォルダ（いま使っている quick_analy のフォルダ）を指定する。")
    print("エクスプローラーからフォルダをこの画面にドラッグして、Enter を押すと入力できる。")
    while True:
        raw = input("フォルダ：").strip().strip('"').strip("'")
        if not raw:
            raise SystemExit("やめた。何も変えていない。")
        path = Path(raw).expanduser()
        if (path / "qa").is_dir() and (path / "pyproject.toml").exists():
            return path.resolve()
        print(f"quick_analy のフォルダではない（qa フォルダと pyproject.toml が見当たらない）：{path}")


def sync_offline() -> None:
    """ライブラリの入れ直し。ネットワークを使わずに試し、だめなら案内だけ出す（ライブラリが変わっていなければ不要）。"""
    try:
        r = subprocess.run(["uv", "sync", "--offline"], cwd=ROOT)
        ok = r.returncode == 0
    except OSError:
        ok = False
    if not ok:
        print("\nライブラリの入れ直し（uv sync）は、ネットワークにつながらないため行っていない。"
              "ライブラリの構成が変わっていなければ、このまま使える。`uv run qa profiles` が動けば問題ない。")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="quick_analy を GitHub の最新版に更新する")
    ap.add_argument("--ref", default="main", help="取ってくる版（ブランチ名かタグ名）。既定は main")
    ap.add_argument("--zip", help="ダウンロード済みの ZIP を使う（ネットワークを使わない）")
    ap.add_argument("--source", help="展開済みの新しい版のフォルダを使う（ネットワークを使わない）")
    ap.add_argument("--target", help="更新するフォルダ。既定は、このファイルがあるフォルダ")
    ap.add_argument("--ask-target", action="store_true", help="更新するフォルダを画面で聞く")
    ap.add_argument("--sync", action="store_true", help="更新のあと、ネットワークを使わずにライブラリを入れ直す")
    ap.add_argument("--dry-run", action="store_true", help="何が変わるかだけを表示する")
    ap.add_argument("--rollback", action="store_true", help="直前の更新を取り消す")
    ap.add_argument("--yes", action="store_true", help="確認せずに進める")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if args.target:
        set_target(Path(args.target.strip().strip('"')).expanduser().resolve())
    elif args.ask_target:
        set_target(ask_target())
    print(f"フォルダ：{ROOT}")
    if args.rollback:
        return rollback()
    with tempfile.TemporaryDirectory() as tmp:
        if args.source:
            new = Path(args.source.strip().strip('"')).expanduser().resolve()
            if new == ROOT:
                raise SystemExit("新しい版のフォルダと、更新するフォルダが同じ。更新したい方（いま使っているフォルダ）を指定する。")
            if not (new / "qa").is_dir() or not (new / "pyproject.toml").exists():
                raise SystemExit(f"新しい版のフォルダが quick_analy ではない：{new}")
        else:
            zpath = Path(args.zip).expanduser() if args.zip else fetch(args.ref, Path(tmp) / "src.zip")
            new = unpack(zpath, Path(tmp) / "src")
        print(f"いまの版：{version_of(ROOT)}　→　新しい版：{version_of(new)}")
        todo = plan(new)
        show(todo)
        if not (todo["add"] or todo["replace"] or todo["remove"] or todo["keep"]):
            print("\nすでに最新。")
            if todo["pending"]:
                print("手元で直してある設定ファイルがある。新しい版は「.new」で横に置いてある：" + "、".join(todo["pending"]))
            return 0
        if args.dry_run:
            print("\n（--dry-run：何も変えていない）")
            return 0
        if not args.yes and input("\n更新しますか？ [y/N] ").strip().lower() not in ("y", "yes"):
            print("やめた。何も変えていない。")
            return 2
        bdir = apply(new, todo, args.ref)
    print(f"\n更新した。いまの版：{version_of(ROOT)}")
    print(f"退避先：{bdir}（元に戻すときは update.bat --rollback）")
    if todo["keep"]:
        print("\n手元で直してある設定ファイルは上書きしていない。新しい版を「.new」で横に置いたので、見比べて必要な行を移す：")
        for rel in todo["keep"]:
            print(f"  {rel}　←　{rel}.new")
    if args.sync:
        sync_offline()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
