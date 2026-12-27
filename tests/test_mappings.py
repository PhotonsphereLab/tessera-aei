import numpy as np
import pandas as pd
import pytest

from tessera_aei.mappings import DAYS_PER_YEAR, _spread, gap_fill


def series(values, start="2000-01-01"):
    dates = pd.Series(pd.date_range(start, periods=len(values), freq="D"))
    return pd.Series(values, dtype=float), dates


def test_short_gap_linear():
    s, d = series([0, np.nan, np.nan, 3, 4])
    assert gap_fill(s, d, limit_days=14).tolist() == [0, 1, 2, 3, 4]


def test_long_gap_filled_14_days_into_each_end_then_fallback():
    values = [0.0] + [np.nan] * 40 + [41.0]
    s, d = series(values)
    fallback = pd.Series(np.arange(42, dtype=float) + 100.0)       # median offset to s: -100
    filled = gap_fill(s, d, limit_days=14, fallback=fallback)
    assert filled[1] == pytest.approx(1.0) and filled[14] == pytest.approx(14.0)   # interpolated
    assert filled[27] == pytest.approx(27.0) and filled[40] == pytest.approx(40.0)  # interpolated
    assert filled[20] == pytest.approx(20.0)            # middle: fallback 120 + offset (-100)


def test_climatology_then_mean():
    dates = pd.Series(pd.date_range("2000-01-01", "2001-12-31", freq="D"))
    values = pd.Series(np.where(dates.dt.year == 2000, 5.0, np.nan))
    values[dates.dt.dayofyear == 10] = np.nan                       # day 10 missing in both years
    filled = gap_fill(values, dates, limit_days=1)
    assert filled[dates.dt.year == 2001].iloc[0] == 5.0              # from climatology
    assert not filled.isna().any()


def test_spread_conserves_annual_budget_over_full_years():
    dates = pd.date_range("2001-01-01", "2004-12-31", freq="D")
    fractions = np.array([0, 0, 0, 0, .05, .15, .25, .25, .2, .07, .03, 0])
    daily = _spread(120.0, lambda d: fractions[d.month - 1], dates)
    assert daily.mean() * DAYS_PER_YEAR == pytest.approx(120.0)
    assert daily[dates.month == 1].max() == 0.0


def test_spread_rescales_over_incomplete_final_year():
    """I-020: with extra low-input months the rescaling raises the values."""
    fractions = np.array([0, 0, 0, 0, .05, .15, .25, .25, .2, .07, .03, 0])
    full = _spread(100.0, lambda d: fractions[d.month - 1], pd.date_range("2001-01-01", "2004-12-31"))
    partial = _spread(100.0, lambda d: fractions[d.month - 1], pd.date_range("2001-01-01", "2005-04-30"))
    assert partial.max() > full.max()


def moisture_catalogue(tmp_path, humus=(0.2, 0.3, 0.4)):
    from tessera_aei import provenance
    from tessera_aei.catalogue import Catalogue, Dataset, MappingDefinition, Site
    f = tmp_path / "w.csv"
    pd.DataFrame({"date": ["2020-01-01", "2020-01-02", "2020-01-03"], "h": humus, "m": [0.1, 0.1, 0.2]}).to_csv(f, index=False)
    d = Dataset(id="w", title="t", kind="forcing", file="w.csv", sha256=provenance.sha256_lf(f), time_column="date", frequency="daily",
                timezone="UTC+02:00", start="2020-01-01", end="2020-01-03", source="s",
                columns=[{"name": n, "unit": "m3 m-3", "description": "x"} for n in ("h", "m")])
    mass = {k: {"soil_mass": {"value": v, "unit": "kg m-2", "source": "s"}} for k, v in (("humus", 10.0), ("mineral", 30.0))}
    site = Site(id="s", name="s", location={"latitude": 0, "longitude": 0, "elevation_m": 0}, timezone="UTC+02:00", compartments=[
        {"kind": "humus", "top_cm": 0, "bottom_cm": 5, "properties": mass["humus"]}, {"kind": "mineral", "top_cm": 5, "bottom_cm": 30, "properties": mass["mineral"]}])
    m = MappingDefinition(id="m", version=1, algorithm="soil_moisture", title="t", provides=["soil_volumetric_water_content"], datasets=["w"],
                          parameters={"columns": {"value": {"humus": "h", "mineral": "m"}, "source": "s"}})
    return Catalogue(directory=tmp_path, datasets={"w": d}, sites={"s": site}, mappings={("m", 1): m}, parameterisations={}), site, m


def test_soil_moisture_from_a_complete_dataset(tmp_path):
    from tessera_aei.mappings import soil_moisture
    c, site, m = moisture_catalogue(tmp_path)
    dates = pd.date_range("2020-01-02", "2020-01-03")
    out = soil_moisture(m, c, site, dates, ["humus", "mineral"])
    assert list(out) == ["soil_volumetric_water_content"]
    assert out["soil_volumetric_water_content"]["humus"].tolist() == [0.3, 0.4]
    combined = soil_moisture(m, c, site, dates, ["humus_and_mineral"])["soil_volumetric_water_content"]["humus_and_mineral"]
    assert combined == pytest.approx([(10 * 0.3 + 30 * 0.1) / 40, (10 * 0.4 + 30 * 0.2) / 40])


def test_soil_moisture_does_not_fill_gaps(tmp_path):
    from tessera_aei.mappings import soil_moisture
    c, site, m = moisture_catalogue(tmp_path, humus=(0.2, np.nan, 0.4))
    with pytest.raises(ValueError, match="needs a complete series"):
        soil_moisture(m, c, site, pd.date_range("2020-01-01", "2020-01-03"), ["humus"])


@pytest.mark.parametrize("order", [("thermal_state", "hydrology"), ("hydrology", "thermal_state")])
def test_each_role_gives_only_its_own_quantity(monkeypatch, order):
    """A mapping that makes temperature and moisture does not overwrite the moisture of the hydrology role."""
    from types import SimpleNamespace as N
    from tessera_aei import inputs
    monkeypatch.setitem(inputs.ALGORITHMS, "both", lambda *a: {"soil_temperature": "T", "soil_volumetric_water_content": "old"})
    monkeypatch.setitem(inputs.ALGORITHMS, "one", lambda *a: {"soil_volumetric_water_content": "new"})
    maps = {"thermal_state": N(mapping=N(id="both", version=1)), "hydrology": N(mapping=N(id="one", version=1))}
    monkeypatch.setattr(inputs, "_prescribed", lambda spec: [(r, maps[r]) for r in order])
    spec = N(period=N(start="2020-01-01", end="2020-01-02"), domain=N(compartments=[], site="s"))
    out = inputs.prepare(spec, N(sites={"s": None}, mapping=lambda i, v: N(algorithm=i)))
    assert (out["soil_temperature"], out["soil_volumetric_water_content"]) == ("T", "new")
    maps["hydrology"] = maps["thermal_state"]                       # one mapping for both roles, as in the manuscript runs
    assert inputs.prepare(spec, N(sites={"s": None}, mapping=lambda i, v: N(algorithm=i)))["soil_volumetric_water_content"] == "old"
