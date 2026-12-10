import pytest
from pydantic import ValidationError

from tessera_aei.parameterisation import Parameter, Parameterisation


def p(value=None, formula=None, origin="orchimic_default"):
    return {"value": value, "formula": formula, "unit": "1", "basis": "none", "origin": origin, "source": "test"}


def base(**changes):
    data = {"id": "test-params", "version": 1, "implementation": "m", "configuration": "c",
            "parameters": {"a": p(2.0), "b": p(3.0), "c": p(formula="a * b", origin="derived"),
                           "v": p([1.0, 2.0]), "w": p(formula="v", origin="derived")}}
    data.update(changes)
    return Parameterisation.model_validate(data)


def test_resolve_computes_derived_values_and_copies_lists():
    values = base().resolve()
    assert values["c"] == 6.0 and values["w"] == [1.0, 2.0]


def test_compartment_specific_values():
    pz = base(parameters={"a": p(2.0), "c": p(formula="a * k", origin="derived")},
              compartments={"humus": {"k": p(10.0)}, "mineral": {"k": p(20.0)}})
    assert pz.resolve("humus")["c"] == 20.0 and pz.resolve("mineral")["c"] == 40.0
    with pytest.raises(KeyError):
        pz.resolve()                       # compartment needed


@pytest.mark.parametrize("bad", [
    {"value": 1.0, "formula": "a", "origin": "derived"},       # both
    {"value": None, "formula": None},                          # neither
    {"value": 1.0, "origin": "derived"},                       # derived without formula
    {"formula": "a", "origin": "orchimic_default"},            # formula but not derived
    {"formula": "__import__('os')", "origin": "derived"},      # unsafe formula
    {"value": 1.0, "origin": "guess"},                         # unknown origin
])
def test_invalid_parameters_rejected(bad):
    data = {"value": None, "formula": None, "unit": "1", "basis": "none", "origin": "orchimic_default",
            "source": "s"}
    data.update(bad)
    with pytest.raises(ValidationError):
        Parameter.model_validate(data)


def test_shared_and_specific_cannot_overlap():
    with pytest.raises(ValidationError):
        base(compartments={"humus": {"a": p(1.0)}, "mineral": {"a": p(2.0)}})


def test_compartments_must_give_same_names():
    with pytest.raises(ValidationError):
        base(compartments={"humus": {"k": p(1.0)}, "mineral": {"j": p(2.0)}})


def test_completeness():
    problems = base().completeness_problems(["a", "b", "c", "v", "w", "x"])
    assert any("missing parameter(s) ['x']" in q for q in problems)
    problems = base().completeness_problems(["a", "b", "c", "v"])
    assert any("unknown parameter(s) ['w']" in q for q in problems)


def test_unresolvable_formula():
    with pytest.raises(ValueError):
        base(parameters={"c": p(formula="a * 2", origin="derived")}).resolve()
