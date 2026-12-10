import hashlib
import json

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
