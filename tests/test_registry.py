import pytest
from pydantic import ValidationError

from tessera_aei.registry import Implementation, Option, default_registry


def test_shipped_registry_loads():
    reg = default_registry()
    assert "orchimic" in reg.implementations
    assert "heterotrophic_respiration" in reg.quantities.quantities
    assert reg.digest().startswith("sha256:")


def test_every_option_default_is_valid():
    for impl in default_registry().implementations.values():
        settings = impl.initialisation.settings.values() if impl.initialisation else []   # CASSIA: none yet
        for option in list(impl.recipe.values()) + list(settings):
            assert option.problems(option.default) == []


def test_orchimic_defaults_validated_alternatives_experimental():
    recipe = default_registry().implementations["orchimic"].recipe
    assert recipe["moisture_response"].default == "yan_nc"
    assert not recipe["moisture_response"].is_validated("quadratic")
    assert recipe["aboveground_litter_delay"].default == {"kernel": "gamma", "shape": 2, "mean_days": 180}
    assert not recipe["aboveground_litter_delay"].is_validated(None)


def test_cf_names_only_where_verified():
    q = default_registry().quantities.quantities
    assert q["heterotrophic_respiration"].cf_standard_name.startswith("surface_upward_mass_flux_of_carbon_dioxide")
    assert q["litter_carbon_input"].cf_standard_name is None


def test_choice_option():
    opt = Option(kind="choice", allowed=["a", "b"], default="a")
    assert opt.problems("b") == [] and opt.problems("c")


def test_group_option_fields_and_null():
    opt = Option(kind="group", default=None, fields={
        "k": {"kind": "choice", "allowed": ["x"]},
        "n": {"kind": "number", "minimum": 0, "exclusive_minimum": True},
        "o": {"kind": "number", "required": False}})
    assert opt.problems(None) == []
    assert opt.problems({"k": "x", "n": 1}) == []
    assert opt.problems({"k": "x", "n": 0})            # exclusive minimum
    assert opt.problems({"k": "x"})                    # missing required field
    assert opt.problems({"k": "x", "n": 1, "z": 1})    # unknown field
    assert opt.problems({"k": "x", "n": True})         # booleans are not numbers
    strict = Option(kind="group", nullable=False, default={"k": "x", "n": 1}, fields=opt.fields)
    assert strict.problems(None)


@pytest.mark.parametrize("bad", [
    {"kind": "choice", "allowed": ["a"], "default": "b"},
    {"kind": "group"},
    {"kind": "group", "fields": {"n": {"kind": "number", "maximum": 1}}, "default": {"n": 5}},
    {"kind": "group", "fields": {"n": {"kind": "number"}}, "nullable": False},
    {"kind": "choice", "allowed": ["a"], "default": "a", "native_values": {"b": "1"}},
])
def test_invalid_options_rejected(bad):
    with pytest.raises(ValidationError):
        Option.model_validate(bad)


def base_impl(**changes):
    data = {"version": 1, "implementation": "m", "roles": ["soil_biogeochemistry"],
            "verified_against": {"repository": "r", "commit": "0" * 40}, "time_steps": ["P1D"],
            "configurations": {"c": {"native_name": "c", "compartments": ["humus_and_mineral"]}},
            "states": ["s"], "initialisation": {"methods": ["convergence"]}}
    data.update(changes)
    return data


@pytest.mark.parametrize("changes", [
    {"roles": ["photosynthesis"]},
    {"requires": [{"quantity": "x", "role": "weather"}]},
    {"initialisation": None},
    {"recipe": {"o": {"kind": "choice", "allowed": ["a"], "default": "a", "configurations": ["nope"]}}},
    {"recipe": {"o": {"kind": "choice", "allowed": ["a"], "default": "a", "native": "X"}}},  # X not inventoried
    {"native_switches": {"recipe": ["Y"]}},                                                 # Y set by no option
    {"native_switches": {"parameters": ["Z"], "unused": ["Z"]}},                            # listed twice
    {"time_steps": []},
    {"verified_against": {"repository": "r", "commit": "main"}},
])
def test_invalid_implementation_entries_rejected(changes):
    Implementation.model_validate(base_impl())
    with pytest.raises(ValidationError):
        Implementation.model_validate(base_impl(**changes))
