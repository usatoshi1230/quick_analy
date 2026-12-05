"""更新ツール（tools/update.py）の試験：入れ替え、手元の設定の保護、実行フォルダの保護、巻き戻し。ネットワークは使わない。"""

import importlib.util
import zipfile
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parent.parent / "tools" / "update.py"


def _tree(base: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        p = base / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")


def _snapshot(base: Path) -> dict[str, str]:
    return {p.relative_to(base).as_posix(): p.read_text(encoding="utf-8") for p in sorted(base.rglob("*"))
            if p.is_file() and "_backup" not in p.parts}


@pytest.fixture
def env(tmp_path):
    spec = importlib.util.spec_from_file_location("qa_update_tool", SRC)
    upd = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(upd)
    root = tmp_path / "install"
    _tree(root, {"pyproject.toml": "old", "qa/a.py": "old a", "qa/gone.py": "to be removed", "config/normalize.yaml": "k: 1\n",
                 "config/source_policy.yaml": "shipped\n# 手元で足した行\n", "runs/r1/data.txt": "keep me",
                 "docs/agent_spec.md": "# 仕様\n\n| 項目 | 内容 |\n|---|---|\n| 版 | 0.3 |\n"})
    new = tmp_path / "src" / "quick_analy-main"
    _tree(new, {"pyproject.toml": "new", "qa/a.py": "new a", "qa/b.py": "new b", "config/normalize.yaml": "k: 2\n",
                "config/source_policy.yaml": "shipped v2\n", "config/profiles/simple.yaml": "id: simple\n",
                "docs/agent_spec.md": "# 仕様\n\n| 項目 | 内容 |\n|---|---|\n| 版 | 0.4 |\n"})
    zpath = tmp_path / "new.zip"
    with zipfile.ZipFile(zpath, "w") as z:
        for p in new.rglob("*"):
            if p.is_file():
                z.write(p, p.relative_to(tmp_path / "src").as_posix())
    upd.ROOT, upd.BACKUP, upd.STATE = root, root / "_backup", root / ".qa_update.json"
    # 「これまでに配った内容」と同じ設定は、手元で直していないものとして入れ替える
    upd.KNOWN_SHIPPED = {"config/normalize.yaml": [upd.sha(root / "config/normalize.yaml")[:16]]}
    return upd, root, zpath


def test_update_replaces_program_and_protects_user_files(env):
    upd, root, zpath = env
    assert upd.main(["--zip", str(zpath), "--yes"]) == 0
    assert (root / "qa/a.py").read_text() == "new a" and (root / "qa/b.py").exists()
    assert not (root / "qa/gone.py").exists()                                     # 新しい版に無いプログラムは消す
    assert (root / "runs/r1/data.txt").read_text() == "keep me"                   # 実行フォルダには触らない
    assert (root / "config/normalize.yaml").read_text() == "k: 2\n"               # 直していない設定は入れ替える
    assert "手元で足した行" in (root / "config/source_policy.yaml").read_text()    # 直した設定は残す
    assert (root / "config/source_policy.yaml.new").read_text() == "shipped v2\n"  # 新しい版は横に置く
    assert upd.version_of(root) == "0.4"


def test_second_run_is_a_noop_and_rollback_restores_everything(env):
    upd, root, zpath = env
    before = _snapshot(root)
    assert upd.main(["--zip", str(zpath), "--yes"]) == 0
    assert upd.main(["--zip", str(zpath), "--yes"]) == 0
    assert len([p for p in (root / "_backup").iterdir()]) == 1                    # 2 回目は何もしない
    assert upd.main(["--rollback"]) == 0
    assert _snapshot(root) == before
    assert upd.main(["--rollback"]) == 1                                          # 取り消せる更新はもう無い


def test_dry_run_changes_nothing(env):
    upd, root, zpath = env
    before = _snapshot(root)
    assert upd.main(["--zip", str(zpath), "--dry-run"]) == 0
    assert _snapshot(root) == before and not (root / "_backup").exists()


def test_rejects_a_zip_that_is_not_quick_analy(env, tmp_path):
    upd, _, _ = env
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("something/readme.txt", "x")
    with pytest.raises(SystemExit):
        upd.main(["--zip", str(bad), "--yes"])


def test_offline_update_from_an_extracted_folder(env, tmp_path):
    """ネットワークを使わない更新：展開済みの新しい版のフォルダ（--source）から、指定したフォルダ（--target）を更新する。"""
    upd, root, zpath = env
    src = tmp_path / "src" / "quick_analy-main"
    upd.set_target(tmp_path / "somewhere-else")                # --target で切り替わることを確かめるため、いったん外す
    assert upd.main(["--source", str(src), "--target", str(root), "--yes"]) == 0
    assert (root / "qa/b.py").exists() and (root / "runs/r1/data.txt").read_text() == "keep me"
    assert not (src / "_backup").exists() and (root / "_backup").is_dir()      # 退避は、更新した側に作る
    with pytest.raises(SystemExit):
        upd.main(["--source", str(root), "--target", str(root), "--yes"])      # 同じフォルダは受け付けない
