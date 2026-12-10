import hashlib
import json
import shutil
import subprocess

import pytest

from tessera_aei import provenance


def test_raw_hash_matches_hashlib(tmp_path):
    f = tmp_path / "a.bin"
    f.write_bytes(b"\x00\x01abc")
    assert provenance.sha256_raw(f) == hashlib.sha256(b"\x00\x01abc").hexdigest()


def test_lf_hash_ignores_line_endings(tmp_path):
    lf, crlf = tmp_path / "lf.py", tmp_path / "crlf.py"
    lf.write_bytes(b"a = 1\nb = 2\n")
    crlf.write_bytes(b"a = 1\r\nb = 2\r\n")
    assert provenance.sha256_raw(lf) != provenance.sha256_raw(crlf)
    assert provenance.sha256_lf(lf) == provenance.sha256_lf(crlf)


def test_inventory_skips_git_and_records_kind(tmp_path):
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "HEAD").write_text("ref")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "m.py").write_text("x = 1\n")
    (tmp_path / "v.npy").write_bytes(b"\x93NUMPY")
    records = provenance.inventory(tmp_path)
    assert [r["path"] for r in records] == ["sub/m.py", "v.npy"]
    assert records[0]["kind"] == "text" and "sha256_lf" in records[0]
    assert records[1]["kind"] == "binary" and "sha256_lf" not in records[1]


def test_content_digest_independent_of_line_endings_and_order(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir(); b.mkdir()
    (a / "m.py").write_bytes(b"x\n"); (a / "n.csv").write_bytes(b"1,2\n")
    (b / "m.py").write_bytes(b"x\r\n"); (b / "n.csv").write_bytes(b"1,2\r\n")
    ra, rb = provenance.inventory(a), provenance.inventory(b)
    assert provenance.content_digest(ra) == provenance.content_digest(list(reversed(rb)))


def test_write_json_is_deterministic(tmp_path):
    p1, p2 = tmp_path / "1.json", tmp_path / "2.json"
    provenance.write_json({"b": 1, "a": [1, 2]}, p1)
    provenance.write_json({"a": [1, 2], "b": 1}, p2)
    assert p1.read_bytes() == p2.read_bytes()
    assert b"\r\n" not in p1.read_bytes()
    assert json.loads(p1.read_text(encoding="utf-8")) == {"a": [1, 2], "b": 1}


# --- framework_source: the git state of the running TESSERA-AEI code ---------------------------------------------

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git not available")


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                   check=True, capture_output=True)


def _framework_tree(root):
    package = root / "src" / "tessera_aei"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("")
    (root / "pyproject.toml").write_text("[project]\nname = 'x'\n")
    return package


@needs_git
def test_framework_source_reports_commit_and_dirty_flag(tmp_path):
    package = _framework_tree(tmp_path)
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "first")
    state = provenance.framework_source(package)
    assert len(state["commit"]) == 40 and state["dirty"] is False and state["remote"] is None
    (package / "new.py").write_text("x = 1\n")
    assert provenance.framework_source(package)["dirty"] is True


@needs_git
def test_framework_source_is_none_outside_its_own_repository(tmp_path):
    package = _framework_tree(tmp_path / "copy")
    assert provenance.framework_source(package) is None                     # not a git working copy
    _git(tmp_path, "init", "-q")                                             # inside another repository
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "first")
    assert provenance.framework_source(package) is None


def test_framework_source_is_none_for_an_installed_layout(tmp_path):
    package = tmp_path / "site-packages" / "tessera_aei"
    package.mkdir(parents=True)
    assert provenance.framework_source(package) is None
