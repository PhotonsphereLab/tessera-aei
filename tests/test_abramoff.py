"""Century and Millennial v2 adapter without R: site values, kernel, mean year, carbon accounting, refusals."""

import copy
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from tessera_aei import compatibility, install
from tessera_aei.adapters import abramoff
from tessera_aei.specification import ExperimentSpecification
from test_compatibility import orchimic_spec

SITE = {"silt_clay_fraction": 0.2, "litter_lignin_fraction": 0.3, "ph_water": 4.5, "porosity": 0.7, "soil_mass": 125.0}


def setup(model, **parameters):
    spec = NS(implementations={"soil": NS(implementation=model)}, parameterisations={"soil": NS(id="p", version=1)},
              domain=NS(site="s", compartments=[NS(kind="humus_and_mineral")]))
    compartment = NS(properties={k: NS(value=v) for k, v in SITE.items()})
    catalogue = NS(sites={"s": NS(compartment=lambda kind: compartment)},
                   parameterisations={("p", 1): NS(resolve=lambda: dict(parameters))})
    return spec, catalogue


def test_century_texture_uses_the_site():
    p = abramoff.model_parameters(*setup("century", c1=0.85, c2=0.68), "soil")
    assert p["c1"] - p["c2"] * 0.8 == pytest.approx(0.85 - 0.68 * 0.2)           # code (80 % fixed) = paper eq. B3
    assert p["LigFrac"] == 0.3


def test_millennial_capacity_uses_the_depth():
    p = abramoff.model_parameters(*setup("millennial", param_pc=0.86), "soil")
    assert p["param_bulkd"] * p["param_claysilt"] * p["param_pc"] == pytest.approx(125.0 * 20.0 * 0.86)
    assert (p["param_pH"], p["porosity"]) == (4.5, 0.7)


def test_gamma_kernel():
    k = abramoff.gamma_kernel(180, 2)
    assert k.sum() == pytest.approx(1) and k[0] == 0 and len(k) == 1080
    assert np.argmax(k) == 90                                                    # mode = mean x (shape - 1) / shape


def test_mean_year():
    dates = pd.date_range("2000-01-01", "2003-12-31")
    t = pd.DataFrame({"x": dates.year.to_numpy(float)}, index=dates)
    made = abramoff.mean_year(t, 2000, 2001)
    assert len(made) == 365 and (made["x"] == 2000.5).all()
    with pytest.raises(ValueError, match="not inside"):
        abramoff.mean_year(t, 1999, 2001)


@pytest.mark.parametrize("model", ["century", "millennial"])
def test_fluxes_close_the_carbon_balance(model, monkeypatch):
    pools = abramoff.MODELS[model]["pools"]
    days = pd.DataFrame({p: [10.0, 11.0, 11.5] for p in pools})
    if model == "millennial":
        days["CO2"] = [1.0, 2.5, 4.0]
    table = pd.DataFrame({"litter": [8.0, 7.0, 4.5]}, index=pd.date_range("2000-01-01", periods=3))
    monkeypatch.setattr(abramoff, "daily_inputs", lambda *a: (table, None))
    monkeypatch.setattr(abramoff, "model_parameters", lambda *a: {})
    monkeypatch.setattr(abramoff, "drive", lambda *a, **k: {"states": days, "environment": {"R": "x"}})
    spec, catalogue = setup(model)
    start = {"humus_and_mineral": {p: 9.5 for p in pools}}
    t = abramoff.run_historical(spec, catalogue, ".", start, "soil")
    f = {q: v["humus_and_mineral"] for q, v in t.fluxes.items()}
    out = f["heterotrophic_respiration"] + f.get("leached_carbon", 0)
    assert out.sum() == pytest.approx(19.5 - 5 * 2.0)
    stock = abramoff.extract(spec, catalogue, t, "soil_organic_carbon_stock")["humus_and_mineral"]
    assert stock[-1] == pytest.approx(11.5 * (5 if model == "century" else 4) / 1000)      # microbes apart
    with pytest.raises(NotImplementedError):
        abramoff.run_historical(spec, catalogue, ".", start, "soil", save_days=frozenset({1}))


def soil_spec(model):
    data = copy.deepcopy(orchimic_spec())
    use = data["implementations"].pop("orchimic")
    data["implementations"][model] = {**use, "implementation": model, "recipe": {}}
    for section in ("parameterisations", "initialisation"):
        data[section][model] = data[section].pop("orchimic")
    data["initialisation"][model]["settings"] = {}
    data["roles"]["soil_biogeochemistry"]["implementation"] = model
    for step in data["workflow"]:
        if step.get("implementation"):
            step["implementation"] = model
    return data


@pytest.mark.parametrize("model", ["century", "millennial"])
def test_registered_and_compatible(model):
    data = soil_spec(model)
    data["outputs"] = [o for o in data["outputs"] if o["quantity"] != "microbial_biomass_carbon"]
    spec = ExperimentSpecification.model_validate(data)
    assert compatibility.problems(spec) == []
    assert compatibility.full_recipes(spec)[model] == {"aboveground_litter_delay": None}


def test_century_has_no_microbial_biomass():
    data = soil_spec("century")
    data["outputs"] = [{"quantity": "microbial_biomass_carbon", "aggregation": "daily"}]
    assert any("not provided" in p for p in compatibility.problems(ExperimentSpecification.model_validate(data)))


def test_two_models_of_one_repository_share_the_pin():
    use = lambda m, ref: NS(implementations={"soil": NS(implementation=m, version=NS(repository="o/r", ref=ref))})   # noqa: E731
    assert len(install.pins([use("century", "a"), use("millennial", "a")])) == 1
    with pytest.raises(install.InstallError):
        install.pins([use("century", "a"), use("millennial", "b")])


def test_calibration_is_refused():
    from tessera_aei import calibration
    from tessera_aei.specification import Mode
    spec = NS(roles=NS(management_disturbance=NS(mode=Mode.inactive)), implementations={"soil": NS(implementation="century")})
    assert calibration.problems(NS(experiment=spec, implementation="soil"), None) == ["calibration of century is not available yet"]
