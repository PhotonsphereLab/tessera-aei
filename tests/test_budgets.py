"""Donor-pool budget of CASSIA (adapters.cassia_budget) and the nitrogen and soil-receipt accounting of a
transfer, on synthetic data."""

import numpy as np
import pandas as pd
import pytest

from tessera_aei import transfers
from tessera_aei.adapters import cassia_budget


def table() -> pd.DataFrame:
    """Seven years of a tree whose pools close exactly; cones shed every third year; sugar is lent to
    growing cells in June and given back in July."""
    dates = pd.date_range("2001-01-01", "2007-12-31", freq="D")
    n, rng = len(dates), np.random.default_rng(3)
    t = pd.DataFrame({"date": dates})
    for c in ("needle_growth", "needle_litter", "root_growth", "root_litter", "mycorrhiza_growth",
              "mycorrhiza_litter", "bud_growth", "height_growth", "stem_growth", "respiration_growth",
              "respiration_maintenance"):
        t[c] = rng.uniform(0, 0.01, n)
    t["symbiont_carbon"] = t["mycorrhiza_growth"] + 0.001
    t["exuded_carbon"] = 0.0
    t["gpp"] = 0.06
    for pool in ("needle", "root", "mycorrhiza"):
        t[f"{pool}_pool"] = 5 + (t[f"{pool}_growth"] - t[f"{pool}_litter"]).cumsum()
    t["mycorrhiza_reserve"] = 0.1 + (t["symbiont_carbon"] - t["mycorrhiza_growth"]).cumsum().shift(1, fill_value=0)
    lent = np.where(dates.month == 6, 0.001, np.where((dates.month == 7) & (dates.day <= 30), -0.001, 0.0))
    spent = t[list(cassia_budget.GROWTH + cassia_budget.OTHER_LOSSES)].sum(axis=1)
    t["sugar_and_starch"] = 20 + (t["gpp"] - spent - lent).cumsum()
    t["cone_litter"] = 0.0
    buds = t["bud_growth"].groupby(dates.year).sum()
    for year in (2003, 2006):
        day = (dates.year == year) & (dates.month == 8)
        t.loc[day, "cone_litter"] = buds.loc[year - 3:year - 1].sum() / day.sum()
    return t


def test_closed_budget_is_reported_closed():
    s = cassia_budget.summarise(table())
    assert s["closed"], s
    assert s["pools"]["cones"]["cycles_checked"] == 1
    sugar = s["pools"]["sugar_and_starch"]
    assert sugar["max_lent_to_growing_cells"] == pytest.approx(0.03)
    assert sugar["end"] > sugar["start"] and 0 < sugar["change_share_of_gpp"] < 1


@pytest.mark.parametrize("column, pool", [("needle_litter", "needles"), ("root_pool", "fine_roots"),
                                          ("mycorrhiza_growth", "mycorrhiza"), ("symbiont_carbon", "mycorrhiza_reserve"),
                                          ("cone_litter", "cones"), ("gpp", "sugar_and_starch")])
def test_a_leak_of_one_gram_is_found(column, pool):
    t = table()
    day = t.index[(t["date"] == "2006-08-10")][0]
    t.loc[day, column] += 1e-3
    s = cassia_budget.summarise(t)
    assert not s["closed"] and not s["pools"][pool]["closed"]


def test_sugar_store_left_out_for_the_organ_level_model():
    s = cassia_budget.summarise(table(), sugar_store=False)
    assert "sugar_and_starch" not in s["pools"] and s["closed"]


def details(dates, needles, cones):
    zero = np.zeros(len(dates))
    return {"stand_density": 1000.0, "covered_days": len(dates),
            "from_source": {"needles": "needle_litter_carbon_per_tree", "cones": "cone_litter_carbon_per_tree"},
            "category_of": {"needles": "pine_needles", "cones": "cones"},
            "categories": {k: {"pine_needles": {"from_model": needles * 100 * f, "prescribed": zero},
                               "cones": {"from_model": cones * 100 * f, "prescribed": zero}}
                           for k, f in (("humus", 0.7), ("mineral", 0.3))}}


def test_nitrogen_residual_counts_only_litter_with_source_nitrogen():
    dates = pd.date_range("2005-01-01", "2006-12-31", freq="D")
    needles, cones = np.full(len(dates), 0.002), np.full(len(dates), 0.001)
    source = pd.DataFrame({"date": dates, "needle_litter_carbon_per_tree": needles,
                           "cone_litter_carbon_per_tree": cones,
                           "needle_litter_nitrogen_per_tree": needles / 100})
    n = transfers.nitrogen_accounting(details(dates, needles, cones), source, dates, {"humus": 50.0, "mineral": 40.0})
    needle_c = 0.2 * 365.25                                      # g C m-2 yr-1
    received = needle_c * (0.7 / 50 + 0.3 / 40)
    row = n["by_category"]["needles"]
    assert row["received_mean_g_m2_yr"] == pytest.approx(received)
    assert row["source_c_to_n"] == pytest.approx(100)
    assert n["residual_mean_g_m2_yr"] == pytest.approx(received - needle_c / 100)
    assert n["by_category"]["cones"]["given_mean_g_m2_yr"] is None
    assert n["received_mean_g_m2_yr"] == pytest.approx(received * 1.5)      # cones are half the needles


def test_soil_receipt_totals_and_covered_days():
    applied = {"soil": {"a": np.array([1.0, 2.0, 3.0]), "b": np.array([0.0, 1.0, 0.0])}}
    r = transfers.soil_receipt(applied, {"soil": np.array([0.5, 2.5, 4.0])}, np.array([False, True, True]))["soil"]
    assert r["relative_residual"] == pytest.approx(0)
    assert (r["covered_days_transferred_g_m2"], r["covered_days_received_g_m2"]) == (6.0, 6.5)
