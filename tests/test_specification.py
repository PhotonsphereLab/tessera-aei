import copy

import pytest
import yaml
from pydantic import ValidationError

from tessera_aei.specification import ExperimentSpecification, load_specification, parse_yaml

ROLES = ["atmospheric_forcing", "radiation_state", "canopy_radiative_transfer",
         "canopy_physiology_exchange", "vegetation_dynamics", "hydrology", "thermal_state",
         "soil_biogeochemistry", "management_disturbance"]


def minimal():
    roles = {r: {"mode": "inactive"} for r in ROLES}
    roles["soil_biogeochemistry"] = {"mode": "resolved", "implementation": "soilmodel"}
    roles["thermal_state"] = {"mode": "prescribed", "data": ["soil-temperature"]}
    return {
        "schema_version": "0.1",
        "identity": {"id": "test-experiment", "title": "Test"},
        "domain": {"site": "site-a", "location": {"latitude": 61.85, "longitude": 24.2833},
                   "compartments": [{"id": "layer_1", "kind": "humus_and_mineral", "top_cm": 0, "bottom_cm": 30}]},
        "period": {"start": "2000-01-01", "end": "2001-01-01", "timezone": "UTC+02:00",
                   "time_step": "P1D", "reporting_step": "P1D"},
        "roles": roles,
        "implementations": {"soilmodel": {"implementation": "soilmodel",
                                          "version": {"repository": "org/soilmodel", "ref": "main"},
                                          "configuration": "single_layer"}},
        "parameterisations": {"soilmodel": {"id": "soilmodel-default", "version": 1}},
        "data": [{"id": "soil-temperature", "kind": "forcing"}],
        "initialisation": {"soilmodel": {"method": "convergence", "max_years": 600, "min_years": 20,
                                         "tolerance": 1e-12}},
        "workflow": [{"id": "spinup", "kind": "initialise", "implementation": "soilmodel"},
                     {"id": "run", "kind": "simulate"}],
        "outputs": [{"quantity": "heterotrophic_respiration", "aggregation": "daily"}],
    }


def changed(edit):
    spec = copy.deepcopy(minimal())
    edit(spec)
    return spec


def test_minimal_specification_is_valid():
    spec = ExperimentSpecification.model_validate(minimal())
    assert spec.identity.id == "test-experiment"


def test_period_end_is_inclusive():
    one_day = changed(lambda s: s["period"].update(start="2000-01-01", end="2000-01-01"))
    assert ExperimentSpecification.model_validate(one_day).period.days() == 1
    assert ExperimentSpecification.model_validate(minimal()).period.days() == 367   # 2000 is a leap year


def test_same_quantity_per_compartment_is_allowed():
    spec = changed(lambda s: s["outputs"].append(
        {"quantity": "heterotrophic_respiration", "aggregation": "daily", "compartments": ["layer_1"]}))
    ExperimentSpecification.model_validate(spec)


def test_prescribed_role_with_mapping_only_is_valid():
    spec = changed(lambda s: s["roles"].update(
        atmospheric_forcing={"mode": "prescribed", "mapping": {"id": "site-deposition", "version": 1}}))
    ExperimentSpecification.model_validate(spec)


def test_specification_is_immutable():
    spec = ExperimentSpecification.model_validate(minimal())
    with pytest.raises(ValidationError):
        spec.identity = None


INVALID = {
    "missing role": lambda s: s["roles"].pop("hydrology"),
    "unknown mode": lambda s: s["roles"]["hydrology"].update(mode="sometimes"),
    "resolved without implementation": lambda s: s["roles"]["hydrology"].update(mode="resolved"),
    "prescribed without data": lambda s: s["roles"]["thermal_state"].pop("data"),
    "mapping on a resolved role": lambda s: s["roles"]["soil_biogeochemistry"].update(
        mapping={"id": "m", "version": 1}),
    "inactive with data": lambda s: s["roles"]["hydrology"].update(data=["soil-temperature"]),
    "undefined dataset": lambda s: s["roles"]["thermal_state"].update(data=["nowhere"]),
    "undefined implementation": lambda s: s["roles"]["soil_biogeochemistry"].update(implementation="other"),
    "unused implementation": lambda s: s["implementations"].update(
        spare={"implementation": "spare", "version": {"repository": "r", "ref": "x"}, "configuration": "c"}),
    "unused dataset": lambda s: s["data"].append({"id": "spare-data", "kind": "site"}),
    "duplicate dataset": lambda s: s["data"].append({"id": "soil-temperature", "kind": "site"}),
    "missing parameterisation": lambda s: s["parameterisations"].clear(),
    "end before start": lambda s: s["period"].update(end="1999-01-01"),
    "missing timezone": lambda s: s["period"].pop("timezone"),
    "named timezone": lambda s: s["period"].update(timezone="Europe/Helsinki"),
    "timezone offset out of range": lambda s: s["period"].update(timezone="UTC+15:00"),
    "missing location": lambda s: s["domain"].pop("location"),
    "latitude out of range": lambda s: s["domain"]["location"].update(latitude=91),
    "unknown output compartment": lambda s: s["outputs"].append(
        {"quantity": "heterotrophic_respiration", "aggregation": "daily", "compartments": ["nowhere"]}),
    "empty duration": lambda s: s["period"].update(time_step="P"),
    "bad duration": lambda s: s["period"].update(time_step="1 day"),
    "inverted compartment": lambda s: s["domain"]["compartments"][0].update(bottom_cm=0),
    "overlapping compartments": lambda s: s["domain"]["compartments"].append(
        {"id": "layer_2", "kind": "mineral", "top_cm": 20, "bottom_cm": 40}),
    "unknown compartment kind": lambda s: s["domain"]["compartments"][0].update(kind="bedrock"),
    "missing compartment kind": lambda s: s["domain"]["compartments"][0].pop("kind"),
    "bad identifier": lambda s: s["identity"].update(id="Test Experiment"),
    "unknown schema version": lambda s: s.update(schema_version="9.9"),
    "unknown field": lambda s: s.update(colour="blue"),
    "unknown initialisation method": lambda s: s["initialisation"]["soilmodel"].update(method="magic"),
    "convergence without max_years": lambda s: s["initialisation"]["soilmodel"].pop("max_years"),
    "min above max years": lambda s: s["initialisation"]["soilmodel"].update(min_years=700),
    "initialise without initialisation": lambda s: s["initialisation"].clear(),
    "duplicate step ids": lambda s: s["workflow"].append({"id": "run", "kind": "simulate"}),
    "duplicate outputs": lambda s: s["outputs"].append({"quantity": "heterotrophic_respiration",
                                                        "aggregation": "daily"}),
}


@pytest.mark.parametrize("case", sorted(INVALID))
def test_invalid_specifications_are_rejected(case):
    with pytest.raises(ValidationError):
        ExperimentSpecification.model_validate(changed(INVALID[case]))


def test_digest_independent_of_yaml_layout_and_comments(tmp_path):
    data = minimal()
    a, b = tmp_path / "a.yaml", tmp_path / "b.yaml"
    a.write_text(yaml.safe_dump(data, sort_keys=True), encoding="utf-8")
    b.write_text("# a comment\n" + yaml.safe_dump(data, sort_keys=False, default_flow_style=True), encoding="utf-8")
    assert load_specification(a).digest() == load_specification(b).digest()


def test_digest_changes_when_science_changes():
    base = ExperimentSpecification.model_validate(minimal())
    other = ExperimentSpecification.model_validate(
        changed(lambda s: s["initialisation"]["soilmodel"].update(max_years=601)))
    assert base.digest() != other.digest()


def test_duplicate_yaml_keys_are_rejected():
    with pytest.raises(yaml.YAMLError):
        parse_yaml("identity:\n  id: a\nidentity:\n  id: b\n")
