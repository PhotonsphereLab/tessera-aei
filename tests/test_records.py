from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from tessera_aei.records import (ExecutionRecord, ResolvedExperiment, make_run_id, read_record,
                                 write_record)
from tessera_aei.specification import ExperimentSpecification

from test_specification import minimal

D = "sha256:" + "0" * 64
COMMIT = "c3c3cdd8dccacd5accde095f9b18aea5f5e42622"


def resolved(**overrides):
    spec = ExperimentSpecification.model_validate(minimal())
    fields = dict(
        schema_version="0.1",
        specification=spec,
        spec_digest=spec.digest(),
        registry_digest=D,
        implementations={"soilmodel": {"repository": "org/soilmodel", "commit": COMMIT, "content_digest": D}},
        recipes={"soilmodel": {"moisture_response": "quadratic"}},
        datasets={"soil-temperature": {"fingerprint": D}},
        parameterisations={"soilmodel": {"id": "soilmodel-default", "version": 1, "digest": D}},
        state_owners={"soil_carbon": "soilmodel"},
    )
    fields.update(overrides)
    return ResolvedExperiment.model_validate(fields)


def test_resolved_experiment_valid_and_round_trips(tmp_path):
    r = resolved()
    path = tmp_path / "resolved.json"
    write_record(r, path)
    again = read_record(ResolvedExperiment, path)
    assert again == r and again.digest() == r.digest()


@pytest.mark.parametrize("overrides", [
    {"spec_digest": D},
    {"datasets": {}},
    {"implementations": {}},
    {"parameterisations": {"soilmodel": {"id": "other", "version": 1, "digest": D}}},
    {"state_owners": {"soil_carbon": "unknown"}},
    {"recipes": {}},
    {"initialisation_settings": {"other": {}}},
    {"implementations": {"soilmodel": {"repository": "r", "commit": "main", "content_digest": D}}},
    {"site": {"id": "another-site", "digest": D}},
    {"mappings": {"not-used-by-the-specification": {"version": 1, "digest": D}}},
])
def test_resolved_experiment_inconsistent_with_specification(overrides):
    with pytest.raises(ValidationError):
        resolved(**overrides)


def execution(**overrides):
    started = datetime(2026, 11, 10, 12, 0, tzinfo=timezone.utc)
    fields = dict(
        schema_version="0.1", run_id=make_run_id(D, started), resolved_digest=D, status="success",
        started=started, finished=started, environment={"python": "3.13.2"},
        initialisation={"soilmodel": {"method": "fixed_duration", "compartments": {
            "mineral": {"executed_years": 600, "stopped_early": False, "seconds": 160.0,
                        "warnings": [{"message": "invalid value", "category": "RuntimeWarning",
                                      "location": "ORCHIMIC.py:1112", "count": 3}]}}}},
    )
    fields.update(overrides)
    return ExecutionRecord.model_validate(fields)


def test_execution_record_valid():
    rec = execution()
    assert rec.run_id == "000000000000-20261110T120000Z"


@pytest.mark.parametrize("overrides", [
    {"status": "failure"},
    {"error": "boom"},
    {"finished": datetime(2026, 11, 10, 11, 0, tzinfo=timezone.utc)},
    {"outputs": {"daily": "not-a-digest"}},
    {"initialisation": {"soilmodel": {"method": "checkpoint", "compartments": {}}}},
    {"initialisation": {"soilmodel": {"method": "checkpoint", "reused_checkpoint": True, "compartments": {
        "mineral": {"executed_years": 0, "stopped_early": False, "seconds": 0.0}}}}},
])
def test_execution_record_inconsistent(overrides):
    with pytest.raises(ValidationError):
        execution(**overrides)
