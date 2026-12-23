"""Evaluation of a vegetation model's outputs: operators, management periods and rules, with small series."""

from datetime import date

import numpy as np
import pandas as pd
import pytest

from tessera_aei import identity, vegetation as veg
from tessera_aei.catalogue import Catalogue, Dataset, ManagementEvent, ManagementRecord, MappingDefinition
from tessera_aei.mappings import observation_intervals
from tessera_aei.specification import ExperimentSpecification, VegetationEvaluation

DAYS = pd.date_range("2018-01-01", "2021-12-31", freq="D")             # 2020 is a leap year
ONE = pd.Series(1.0, index=DAYS)
OPTIONS = {"max_days": 45, "min_per_year": 10}
EVENTS = [ManagementEvent(id="clearing", start="2019-05-01", end="2019-06-15", description="x"),
          ManagementEvent(id="thinning", start="2019-12-01", end="2020-03-31", description="y")]


def observations(rows):
    out = pd.DataFrame(rows, columns=["start", "end", "value"])
    out["start"], out["end"] = pd.to_datetime(out["start"]), pd.to_datetime(out["end"])
    return out.assign(se=0.5, year_se=2.0)


def month_collections(years, value=30.0):
    ends = [d for y in years for d in pd.date_range(f"{y}-01-01", f"{y}-12-31", freq="ME")]
    return observations([(d.replace(day=1), d, value) for d in ends])


def test_interval_sums_cover_exactly_the_days_of_each_collection():
    s = pd.Series(np.arange(len(DAYS), dtype=float), index=DAYS)
    o = observations([("2018-01-01", "2018-01-01", 0), ("2018-01-03", "2018-01-05", 0), ("2020-02-28", "2020-03-01", 0)])
    i = DAYS.get_loc("2020-02-28")
    assert list(veg.interval_sums(s, o)) == [0.0, 2 + 3 + 4, 3 * i + 3]                 # 29 February counted


def test_interval_yearly_needs_enough_short_collections_and_skips_gaps():
    o = month_collections([2018, 2019, 2020])
    o = o[~((o["end"].dt.year == 2019) & (o["end"].dt.month > 9))]                       # 9 left in 2019
    o = pd.concat([o, observations([("2020-01-01", "2020-12-31", 999.0)])])              # spans a gap
    p = veg.interval_yearly(ONE, o, OPTIONS, None)
    assert list(p.index) == [2018, 2020]
    assert list(p["model"]) == [365.0, 366.0] and (p["benchmark"] == 360.0).all() and (p["se"] == 2.0).all()


def test_collection_that_starts_in_the_previous_year_counts_in_the_year_it_ends():
    o = pd.concat([observations([("2018-12-20", "2019-01-10", 5.0)]), month_collections([2019]).iloc[1:]])
    p = veg.interval_yearly(ONE, o, OPTIONS, "2019-01-01")
    assert p.loc[2019, "model"] == 22 + 365 - 31
    late = pd.Series(1.0, index=DAYS[DAYS >= "2019-01-05"])                              # its first days are not simulated
    assert veg.interval_yearly(late, o, OPTIONS, None).loc[2019, "intervals"] == 11


def test_interval_season_gives_shares_that_sum_to_one():
    s = pd.Series(np.where(DAYS.month == 7, 3.0, 1.0), index=DAYS)
    p = veg.interval_season(s, month_collections([2018, 2019]), OPTIONS, None)
    assert np.allclose(p.groupby(level="year")[["model", "benchmark"]].sum(), 1.0)
    m = veg.metrics(p, "interval_season")
    assert m["n"] == 2 and m["summer_share_benchmark"] == pytest.approx(0.25)
    assert m["summer_share_model"] == pytest.approx((30 + 93 + 31) / (365 + 62))
    o = month_collections([2018, 2019])
    o = o[o["end"] != "2018-07-31"]                                                     # no July collection in one year
    m = veg.metrics(veg.interval_season(s, o, OPTIONS, None), "interval_season")
    assert m["summer_share_benchmark"] == pytest.approx((2 / 11 + 3 / 12) / 2)


def test_yearly_uses_complete_years_only():
    o = pd.DataFrame({"start": DAYS, "end": DAYS, "value": 2.0, "se": np.nan, "year_se": np.nan})
    o = o[o["end"] != "2019-07-01"]
    p = veg.yearly(ONE, o, {}, None)
    assert list(p.index) == [2018, 2020, 2021] and list(p["model"]) == [365.0, 366.0, 365.0]
    assert list(veg.monthly(ONE, o, {}, "2021-11-01").index) == ["2021-11", "2021-12"]


def test_snapshot_and_increment():
    s = pd.Series(np.arange(len(DAYS), dtype=float), index=DAYS)
    p = veg.snapshot(s, observations([("2018-01-11", "2018-01-11", 5.0), ("1999-01-01", "1999-01-01", 1.0)]), {}, None)
    assert list(p["model"]) == [10.0]
    p = veg.increment(s, observations([("2018-01-01", "2018-12-31", 1.0), ("2020-01-01", "2020-12-31", 1.0)]), {}, None)
    assert list(p.index) == [2020] and list(p["model"]) == [366.0]                       # 2018 has no day before it


def test_results_before_and_after_the_management():
    results, p = veg.compare(ONE, month_collections([2018, 2019, 2020, 2021]), "interval_yearly", OPTIONS, EVENTS)
    assert list(p["period"]) == ["before", "during", "after", "after"]
    groups = {r["group"]: r for r in results}
    assert set(groups) == {"all", "before_management", "after_management"}
    assert [groups[g]["metrics"]["n"] for g in ("all", "before_management", "after_management")] == [4, 1, 2]
    results, p = veg.compare(ONE, month_collections([2018]), "interval_yearly", OPTIONS)
    assert [r["group"] for r in results] == ["all"] and (p["period"] == "").all()


def test_an_item_that_contains_an_event_is_neither_before_nor_after():
    o = observations([("2019-04-20", "2019-05-10", 1.0), ("2019-04-01", "2019-04-30", 1.0), ("2019-12-01", "2019-12-31", 1.0)])
    assert list(veg.periods(o, EVENTS)) == ["during", "before", "after"]


def test_setup_years_are_labelled_and_also_left_out():
    o = observations([(f"{y}-08-17", f"{y}-08-17", 2.0) for y in (2018, 2019, 2020)])
    results, p = veg.compare(ONE, o, "snapshot", {}, setup_years=[2018])
    assert list(p["evidence"]) == ["setup_data", "held_out", "held_out"]
    assert results[0]["evidence"] == ["held_out", "setup_data"] and results[-1]["group"] == "without_setup_data"
    assert results[-1]["metrics"]["n"] == 2 and results[0]["metrics"]["r"] is None       # 3 dates: no correlation


def test_correlation_keeps_its_sign():
    p = pd.DataFrame({"model": [1.0, 2, 3, 4, 5], "benchmark": [5.0, 4, 3, 2, 1], "se": 0.1})
    m = veg.metrics(p, "snapshot")
    assert m["r"] == pytest.approx(-1.0) and m["r2"] == pytest.approx(1.0) and m["ratio"] == pytest.approx(1.0)


def test_stand_quantities_from_one_tree():
    f = pd.DataFrame({"date": DAYS[:2], "needle_litter_carbon_per_tree": [0.001, 0.0], "needle_carbon_per_tree": 1.5,
                      "stem_diameter": 0.2, "tree_height": 15.0, "gross_primary_production": 7.0})
    values = {q: veg.model_series(f, q, 1000.0).iloc[0] for q in veg.STAND_QUANTITIES}
    assert values == {"gross_primary_production": 7.0, "needle_litter_carbon": pytest.approx(0.1),
                      "foliage_carbon_stock": pytest.approx(150.0), "stand_basal_area": pytest.approx(31.41593),
                      "tree_height": 15.0, "stem_radius": pytest.approx(100.0)}
    with pytest.raises(ValueError, match="run the experiment again"):
        veg.model_series(f.drop(columns="tree_height"), "tree_height", 1000.0)
    with pytest.raises(ValueError, match="complete daily series"):
        veg.model_series(f.assign(date=DAYS[[0, 5]]), "tree_height", 1000.0)


def test_no_observation_inside_the_run_is_refused():
    with pytest.raises(ValueError, match="no observation"):
        veg.compare(ONE, observations([("1999-01-01", "1999-01-01", 1.0)]), "snapshot", {})


def test_benchmark_mapping_reads_values_errors_and_options(tmp_path):
    (tmp_path / "o.csv").write_text("start,end,g,se\nNA,2018-01-31,2,0.1\n2018-02-01,2018-02-28,4,\n", encoding="utf-8")
    d = Dataset(id="o", title="t", kind="observation", file="o.csv", sha256="0" * 64, time_column="end",
                frequency="irregular", timezone="UTC+02:00", start="2018-01-01", end="2018-12-31", source="s",
                columns=[{"name": "g", "unit": "g", "description": "d"}])
    p = {"column": "g", "se_column": "se", "start_column": "start", "factor": 0.5, "max_days": 45, "min_per_year": 10,
         "represents": ["pine"]}
    m = MappingDefinition(id="m", version=1, algorithm="observation_intervals", title="t", provides=["needle_litter_carbon"],
                          datasets=["o"], parameters={k: {"value": v, "source": "s"} for k, v in p.items()})
    c = Catalogue(directory=tmp_path, datasets={"o": d}, sites={}, mappings={("m", 1): m}, parameterisations={})
    rows, options = observation_intervals(m, c)
    assert options == OPTIONS and list(rows["value"]) == [1.0, 2.0] and rows["start"].isna().tolist() == [True, False]
    assert rows["se"].iloc[0] == 0.05 and np.isnan(rows["se"].iloc[1])


def test_management_event_must_not_end_before_it_starts():
    with pytest.raises(ValueError, match="ends before it starts"):
        ManagementRecord(id="m", version=1, site="s", source="x", events=[
            {"id": "e", "start": date(2020, 1, 2), "end": date(2020, 1, 1), "description": "d"}])


def test_one_tree_meaning_per_experiment():
    data = {"source": "cassia", "represents": "both", "comparisons": []}
    with pytest.raises(ValueError):
        VegetationEvaluation.model_validate(data)


def test_a_specification_without_the_section_keeps_its_identity():
    from test_specification import minimal
    spec = ExperimentSpecification.model_validate(minimal())
    assert "vegetation_evaluation" not in spec.model_dump(mode="json")
    assert "vegetation_evaluation" not in identity.canonical_json(spec)
