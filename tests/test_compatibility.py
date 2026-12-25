import copy
import shutil

import pytest

from tessera_aei import compatibility
from tessera_aei.registry import REGISTRY_DIR, load_registry
from tessera_aei.specification import ExperimentSpecification

ROLES = ["atmospheric_forcing", "radiation_state", "canopy_radiative_transfer",
         "canopy_physiology_exchange", "vegetation_dynamics", "hydrology", "thermal_state",
         "soil_biogeochemistry", "management_disturbance"]


def orchimic_spec(configuration="single_layer"):
    roles = {r: {"mode": "inactive"} for r in ROLES}
    roles.update(
        soil_biogeochemistry={"mode": "resolved", "implementation": "orchimic"},
        thermal_state={"mode": "prescribed", "data": ["soil-daily"]},
        hydrology={"mode": "prescribed", "data": ["soil-daily"]},
        vegetation_dynamics={"mode": "prescribed", "data": ["litter"]},
        atmospheric_forcing={"mode": "prescribed", "data": ["n-deposition"]},
    )
    layers = ([{"id": "soil", "kind": "humus_and_mineral", "top_cm": 0, "bottom_cm": 30}]
              if configuration == "single_layer" else
              [{"id": "humus", "kind": "humus", "top_cm": 0, "bottom_cm": 5},
               {"id": "mineral", "kind": "mineral", "top_cm": 5, "bottom_cm": 30}])
    return {
        "schema_version": "0.1",
        "identity": {"id": "orchimic-test", "title": "t"},
        "domain": {"site": "s", "location": {"latitude": 61.85, "longitude": 24.28}, "compartments": layers},
        "period": {"start": "2000-01-01", "end": "2000-12-31", "timezone": "UTC+02:00",
                   "time_step": "P1D", "reporting_step": "P1D"},
        "roles": roles,
        "implementations": {"orchimic": {"implementation": "orchimic",
                                         "version": {"repository": "r", "ref": "x"},
                                         "configuration": configuration,
                                         "recipe": {"moisture_response": "yan_nc"}}},
        "parameterisations": {"orchimic": {"id": "p", "version": 1}},
        "data": [{"id": "soil-daily", "kind": "forcing"}, {"id": "litter", "kind": "prescribed_input"},
                 {"id": "n-deposition", "kind": "forcing"}],
        "initialisation": {"orchimic": {"method": "convergence", "max_years": 600, "min_years": 20,
                                        "tolerance": 1e-12, "settings": {"litter_regime": "legacy"}}},
        "workflow": [{"id": "spinup", "kind": "initialise", "implementation": "orchimic"},
                     {"id": "run", "kind": "simulate"}],
        "outputs": [{"quantity": "heterotrophic_respiration", "aggregation": "daily"}],
    }


def spec_of(data):
    return ExperimentSpecification.model_validate(data)


def edited(edit, configuration="single_layer"):
    data = copy.deepcopy(orchimic_spec(configuration))
    edit(data)
    return spec_of(data)


def orchimic(data):
    return data["implementations"]["orchimic"]


@pytest.mark.parametrize("configuration", ["single_layer", "two_layer"])
def test_valid_orchimic_specification(configuration):
    assert compatibility.problems(spec_of(orchimic_spec(configuration))) == []


INCOMPATIBLE = {
    "unregistered implementation": (lambda d: orchimic(d).update(implementation="nomodel"), "not registered"),
    "unknown configuration": (lambda d: orchimic(d).update(configuration="three_layer"), "not available"),
    "compartment count": (lambda d: d["domain"]["compartments"].append(
        {"id": "deep", "kind": "mineral", "top_cm": 30, "bottom_cm": 50}), "needs compartments ['humus_and_mineral']"),
    "compartment kind": (lambda d: d["domain"]["compartments"][0].update(kind="mineral"),
                         "needs compartments ['humus_and_mineral']"),
    "time step not supported": (lambda d: d["period"].update(time_step="P1W"), "time step P1W not supported"),
    "wrong role": (lambda d: d["roles"].update(
        soil_biogeochemistry={"mode": "inactive"}, hydrology={"mode": "resolved", "implementation": "orchimic"}),
        "cannot resolve role 'hydrology'"),
    "unknown recipe option": (lambda d: orchimic(d)["recipe"].update(colour="blue"), "unknown recipe option"),
    "moved option (ecm)": (lambda d: orchimic(d)["recipe"].update(
        ectomycorrhizal_input={"peak_month": 7.5, "width_months": 1.5, "magnitude_scale": 1}),
        "unknown recipe option 'ectomycorrhizal_input'"),          # now part of the litter-input mapping
    "recipe value not allowed": (lambda d: orchimic(d)["recipe"].update(moisture_response="magic"), "not in"),
    "two-layer option on single layer": (lambda d: orchimic(d)["recipe"].update(
        doc_don_transfer={"dom_c_to_n": 45}), "not available for 'single_layer'"),
    "group field missing": (lambda d: orchimic(d)["recipe"].update(
        aboveground_litter_delay={"kernel": "gamma"}), "missing field 'mean_days'"),
    "group number out of range": (lambda d: orchimic(d)["recipe"].update(
        aboveground_litter_delay={"kernel": "gamma", "shape": 2, "mean_days": -5}), "must be > 0"),
    "forward-only delay without history": (lambda d: orchimic(d)["recipe"].update(aboveground_litter_delay={
        "kernel": "gamma", "shape": 2, "mean_days": 180, "calculation": "forward_only"}), "missing field 'history_years'"),
    "history without forward-only delay": (lambda d: orchimic(d)["recipe"].update(aboveground_litter_delay={
        "kernel": "gamma", "shape": 2, "mean_days": 180, "history_years": 9}), "only allowed with calculation: forward_only"),
    "required role inactive": (lambda d: d["roles"].update(thermal_state={"mode": "inactive"}) or
                               d["data"].__setitem__(0, d["data"][0]),
                               "requires soil_temperature from thermal_state, which is inactive"),
    "unknown output quantity": (lambda d: d["outputs"].append({"quantity": "happiness", "aggregation": "daily"}),
                                "not a known quantity"),
    "output not provided": (lambda d: d["outputs"].append(
        {"quantity": "dissolved_organic_carbon_transfer", "aggregation": "daily"}), "not provided"),
    "unknown initialisation setting": (lambda d: d["initialisation"]["orchimic"]["settings"].update(speed="fast"),
                                       "unknown initialisation setting"),
    "initialisation setting value": (lambda d: d["initialisation"]["orchimic"]["settings"].update(
        litter_regime="future"), "not in"),
}


@pytest.mark.parametrize("case", sorted(INCOMPATIBLE))
def test_incompatible_specifications(case):
    edit, expected = INCOMPATIBLE[case]
    found = compatibility.problems(edited(edit))
    assert any(expected in p for p in found), found


def test_two_layer_transfer_cannot_be_switched_off():
    spec = edited(lambda d: orchimic(d)["recipe"].update(doc_don_transfer=None), "two_layer")
    assert any("cannot be switched off" in p for p in compatibility.problems(spec))


def test_interface_quantity_cannot_be_split_by_compartment():
    spec = edited(lambda d: d["outputs"].append({"quantity": "dissolved_organic_carbon_transfer",
                                                 "aggregation": "daily", "compartments": ["humus"]}), "two_layer")
    assert any("cannot be given per compartment" in p for p in compatibility.problems(spec))


def test_check_raises_with_all_problems():
    spec = edited(lambda d: orchimic(d)["recipe"].update(moisture_response="magic", colour="blue"))
    with pytest.raises(compatibility.CompatibilityError) as err:
        compatibility.check(spec)
    assert len(err.value.problems) == 2


def test_full_recipe_fills_validated_defaults():
    recipe = compatibility.full_recipes(spec_of(orchimic_spec()))["orchimic"]
    assert recipe == {
        "moisture_response": "yan_nc", "temperature_response": "arrhenius",
        "carbon_use_efficiency": "allison", "dormancy": "temperature_gate",
        "dormancy_stress": "temperature",
        "aboveground_litter_delay": {"kernel": "gamma", "shape": 2, "mean_days": 180},
    }                                                           # no doc_don_transfer: two-layer only
    two = compatibility.full_recipes(spec_of(orchimic_spec("two_layer")))["orchimic"]
    assert two["doc_don_transfer"] == {"dom_c_to_n": 45}


def test_full_initialisation_settings_fill_defaults():
    settings = compatibility.full_initialisation_settings(spec_of(orchimic_spec()))["orchimic"]
    assert settings == {"forcing": "constant_effective", "litter_regime": "legacy"}


def test_double_state_ownership_detected(tmp_path):
    """A second model owning the same states as ORCHIMIC, resolving another role."""
    for f in REGISTRY_DIR.glob("*.yaml"):
        shutil.copy(f, tmp_path / f.name)
    text = (tmp_path / "orchimic.yaml").read_text(encoding="utf-8")
    text = text.replace("implementation: orchimic", "implementation: twin").replace(
        "roles: [soil_biogeochemistry]", "roles: [hydrology]")
    (tmp_path / "twin.yaml").write_text(text, encoding="utf-8")
    registry = load_registry(tmp_path)

    def add_twin(d):
        d["implementations"]["twin"] = {"implementation": "twin", "version": {"repository": "r", "ref": "x"},
                                        "configuration": "single_layer"}
        d["parameterisations"]["twin"] = {"id": "q", "version": 1}
        d["roles"]["hydrology"] = {"mode": "resolved", "implementation": "twin"}
        d["initialisation"]["twin"] = {"method": "convergence", "max_years": 1, "min_years": 0, "tolerance": 1}

    found = compatibility.problems(edited(add_twin), registry)
    assert any("more than one owner" in p for p in found), found
    assert any("does not provide it" in p for p in found), found   # twin does not provide soil moisture


def test_validated_settings_give_no_experimental_warnings():
    assert compatibility.warnings(spec_of(orchimic_spec())) == []
    two = compatibility.warnings(spec_of(orchimic_spec("two_layer")))
    assert not any("experimental" in w for w in two), two


def test_two_layer_known_issue_is_warned():
    """Two-layer humus N becomes NaN in the validated runs (context I-024, D-043): always reported."""
    two = compatibility.warnings(spec_of(orchimic_spec("two_layer")))
    assert len(two) == 1 and two[0].startswith("orchimic: known issue of orchimic two_layer: humus nitrogen")


@pytest.mark.parametrize("edit,expected", [
    (lambda d: orchimic(d)["recipe"].update(moisture_response="quadratic"),
     "recipe moisture_response = 'quadratic' is experimental (validated: 'yan_nc')"),
    (lambda d: orchimic(d)["recipe"].update(aboveground_litter_delay=None),
     "recipe aboveground_litter_delay = None is experimental"),
    (lambda d: orchimic(d)["recipe"].update(aboveground_litter_delay={
        "kernel": "gamma", "shape": 2, "mean_days": 180, "calculation": "forward_only", "history_years": 9}),
     "'calculation': 'forward_only'"),
    (lambda d: orchimic(d)["recipe"].update(dormancy_stress="temperature_or_moisture"),
     "recipe dormancy_stress = 'temperature_or_moisture' is experimental"),
    (lambda d: d["initialisation"]["orchimic"]["settings"].update(litter_regime="current"),
     "initialisation litter_regime = 'current' is experimental"),
])
def test_experimental_settings_are_warned(edit, expected):
    spec = edited(edit)
    assert compatibility.problems(spec) == []                          # allowed ...
    assert any(expected in w for w in compatibility.warnings(spec))    # ... but warned


def test_native_settings_of_validated_recipe():
    native = compatibility.native_settings(spec_of(orchimic_spec()))["orchimic"]
    assert native == {
        "F_THETA_METHOD": "yan_nc", "F_T_METHOD": "arrhenius", "CUE_MODE": "allison",
        "A2_DORMANCY": "1", "A2_USE_THETA": "0",
        "R18_KERNEL": "gamma", "R18_GAMMA_ALPHA": "2", "R15_TAU_DAYS": "180",
    }


def test_native_settings_of_switched_off_and_original_options():
    spec = edited(lambda d: orchimic(d)["recipe"].update(
        moisture_response="quadratic", carbon_use_efficiency="constant",
        aboveground_litter_delay=None))
    native = compatibility.native_settings(spec)["orchimic"]
    assert native["F_THETA_METHOD"] == "" and native["CUE_MODE"] == ""
    assert native["R15_TAU_DAYS"] == "0"
