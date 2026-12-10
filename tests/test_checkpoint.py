"""Checkpoints: reuse only under an identical identity; tampering is detected."""

import json

import numpy as np
import pytest

from tessera_aei import checkpoint

IDENTITY = {"model": "m", "parameters": "sha256:" + "1" * 64, "initialisation": {"method": "fixed_duration", "years": 600}}
STATE = {"humus": {"AvailN": np.array([np.nan]), "SAC": np.array([1.5, 2.5])}, "mineral": {"SAC": np.array([3.0])}}


def test_round_trip_keeps_arrays_and_nan(tmp_path):
    checkpoint.save(tmp_path, IDENTITY, STATE, {"note": "x"})
    state, record = checkpoint.load(tmp_path, IDENTITY)
    assert np.isnan(state["humus"]["AvailN"][0])
    np.testing.assert_array_equal(state["humus"]["SAC"], STATE["humus"]["SAC"])
    np.testing.assert_array_equal(state["mineral"]["SAC"], STATE["mineral"]["SAC"])
    assert record["metadata"] == {"note": "x"} and record["identity"] == IDENTITY


def test_key_independent_of_key_order():
    assert checkpoint.key(IDENTITY) == checkpoint.key(dict(reversed(list(IDENTITY.items()))))


@pytest.mark.parametrize("change", [
    {"model": "other"},
    {"parameters": "sha256:" + "2" * 64},
    {"initialisation": {"method": "fixed_duration", "years": 601}},
])
def test_any_identity_change_gives_no_checkpoint(tmp_path, change):
    checkpoint.save(tmp_path, IDENTITY, STATE, {})
    assert checkpoint.load(tmp_path, {**IDENTITY, **change}) is None


def test_load_by_key(tmp_path):
    checkpoint.save(tmp_path, IDENTITY, STATE, {})
    k = checkpoint.key(IDENTITY)
    assert checkpoint.load_key(tmp_path, "sha256:" + k) is not None
    assert checkpoint.load_key(tmp_path, "0" * 64) is None


def test_changed_state_file_is_refused(tmp_path):
    path = checkpoint.save(tmp_path, IDENTITY, STATE, {})
    np.savez(path, **{"humus/SAC": np.array([9.0])})
    with pytest.raises(ValueError, match="state file changed"):
        checkpoint.load(tmp_path, IDENTITY)


def test_edited_identity_is_refused(tmp_path):
    path = checkpoint.save(tmp_path, IDENTITY, STATE, {})
    record_path = path.with_suffix(".json")
    record = json.loads(record_path.read_text(encoding="utf-8"))
    record["identity"]["model"] = "edited"
    record_path.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(ValueError, match="does not match its digest"):
        checkpoint.load_key(tmp_path, checkpoint.key(IDENTITY))
