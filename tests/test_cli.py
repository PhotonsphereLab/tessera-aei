import yaml

from tessera_aei.__main__ import main

from test_compatibility import orchimic_spec
from test_specification import changed, minimal


def write(tmp_path, data, name="spec.yaml"):
    f = tmp_path / name
    f.write_text(yaml.safe_dump(data), encoding="utf-8")
    return str(f)


def test_validate_ok(tmp_path, capsys):
    assert main(["validate", write(tmp_path, orchimic_spec())]) == 0
    out = capsys.readouterr().out
    assert out.startswith("OK") and "orchimic-test" in out and "366 days" in out


def test_validate_reports_structural_errors(tmp_path, capsys):
    assert main(["validate", write(tmp_path, changed(lambda s: s["period"].pop("timezone")))]) == 1
    out = capsys.readouterr().out
    assert out.startswith("INVALID") and "period.timezone" in out


def test_validate_reports_compatibility_errors(tmp_path, capsys):
    assert main(["validate", write(tmp_path, minimal())]) == 1
    out = capsys.readouterr().out
    assert "not compatible" in out and "'soilmodel' is not registered" in out


def test_validate_missing_file(tmp_path):
    assert main(["validate", str(tmp_path / "none.yaml")]) == 1
