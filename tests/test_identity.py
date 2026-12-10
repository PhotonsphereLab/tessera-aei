import math

import pytest

from tessera_aei import identity


def test_digest_ignores_key_order():
    assert identity.digest({"a": 1, "b": [1, 2]}) == identity.digest({"b": [1, 2], "a": 1})


def test_digest_changes_with_content():
    assert identity.digest({"a": 1}) != identity.digest({"a": 2})


def test_canonical_json_is_compact_and_sorted():
    assert identity.canonical_json({"b": 1, "a": "x"}) == '{"a":"x","b":1}'


def test_digest_format():
    d = identity.digest({})
    assert d.startswith("sha256:") and len(d) == len("sha256:") + 64


def test_nan_is_rejected():
    with pytest.raises(ValueError):
        identity.canonical_json({"x": math.nan})
