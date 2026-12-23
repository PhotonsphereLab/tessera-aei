"""Carbon budget of CASSIA's donor pools: do the pools lose exactly the litter CASSIA reports?

Computed for every coupled run from ``budget.csv`` (written by the driver: pools and fluxes, kg C
tree-1). Residual = change of the pool - (gains - losses), every day; it is recorded, never corrected.

- needles, fine roots, mycorrhiza: pool(t) - pool(t-1) - growth(t) + litter(t);
- mycorrhiza reserve (sugar received from the tree, not yet built into mycelium): CASSIA logs it
  before the day's credit and growth, so reserve(t+1) - reserve(t) - symbiont carbon(t) + growth(t);
- cones: CASSIA sheds in one year the bud growth of the years since the last shedding, so the check is
  per shedding cycle (whole cycles inside the outputs only);
- sugar and starch: store(t) - store(t-1) - GPP + growth + respiration + symbiont and exuded carbon.
  CASSIA lends sugar to enlarging stem cells and takes it back days later, without writing it out: the
  running sum of this residual is minus the amount lent. It must never be positive (carbon from
  nowhere) and must be back near zero (1 mg C) at the end of each year.

A clamp in CASSIA (pools cannot go below zero) would show as a residual.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

TOLERANCE = 1e-9          # kg C tree-1: rounding of 17-digit values, far below any daily flux
LENT_TOLERANCE = 1e-6     # kg C tree-1 still lent at the end of a year: the pool of enlarging cells empties exponentially
POOLS = {"needles": ("needle_pool", "needle_growth", "needle_litter"),
         "fine_roots": ("root_pool", "root_growth", "root_litter"),
         "mycorrhiza": ("mycorrhiza_pool", "mycorrhiza_growth", "mycorrhiza_litter")}
GROWTH = ("needle_growth", "root_growth", "bud_growth", "height_growth", "stem_growth")
OTHER_LOSSES = ("respiration_growth", "respiration_maintenance", "symbiont_carbon", "exuded_carbon")


def residuals(table: pd.DataFrame, sugar_store: bool = True) -> pd.DataFrame:
    """Daily residuals [kg C tree-1] per pool (the first day has no previous state: 0)."""
    out = pd.DataFrame({"date": table["date"]})
    for name, (pool, growth, litter) in POOLS.items():
        out[name] = (table[pool].diff() - table[growth] + table[litter]).fillna(0.0)
    reserve = table["mycorrhiza_reserve"]
    credit = (table["symbiont_carbon"] - table["mycorrhiza_growth"]).shift(1)
    out["mycorrhiza_reserve"] = (reserve.diff() - credit).fillna(0.0)
    if sugar_store:
        spent = table[list(GROWTH + OTHER_LOSSES)].sum(axis=1)
        out["sugar_and_starch"] = (table["sugar_and_starch"].diff() - table["gpp"] + spent).fillna(0.0)
    return out


def _cones(table: pd.DataFrame, year: np.ndarray) -> dict:
    """Cone litter of each shedding year against the bud growth since the previous one."""
    litter = table["cone_litter"].groupby(year).sum()
    buds = table["bud_growth"].groupby(year).sum()
    shed = [int(y) for y in litter.index[litter > 0]]
    cycles = [{"shed": b, "bud_growth": float(buds.loc[a:b - 1].sum()), "litter": float(litter.loc[b])}
              for a, b in zip(shed, shed[1:])]
    worst = max((abs(c["litter"] - c["bud_growth"]) for c in cycles), default=0.0)
    return {"cycles_checked": len(cycles), "max_abs_cycle_residual": worst, "closed": bool(worst <= TOLERANCE)}


def summarise(table: pd.DataFrame, sugar_store: bool = True) -> dict:
    """Budget summary for the run record (kg C tree-1; the changes are over the whole output period)."""
    year = pd.DatetimeIndex(table["date"]).year.to_numpy()
    r = residuals(table, sugar_store)
    body = table.iloc[1:]
    out = {"unit": "kg C tree-1", "tolerance": TOLERANCE, "year_end_tolerance_lent_sugar": LENT_TOLERANCE, "pools": {}}
    for name, (pool, growth, litter) in POOLS.items():
        out["pools"][name] = {
            "start": float(table[pool].iloc[0]), "end": float(table[pool].iloc[-1]),
            "growth": float(body[growth].sum()), "litter": float(body[litter].sum()),
            "max_abs_daily_residual": float(r[name].abs().max()), "cumulative_residual": float(r[name].sum()),
            "closed": bool(r[name].abs().max() <= TOLERANCE)}
    name = "mycorrhiza_reserve"
    out["pools"][name] = {
        "start": float(table[name].iloc[0]), "end": float(table[name].iloc[-1]),
        "max_abs_daily_residual": float(r[name].abs().max()), "cumulative_residual": float(r[name].sum()),
        "closed": bool(r[name].abs().max() <= TOLERANCE)}
    out["pools"]["cones"] = _cones(table, year)
    if sugar_store:
        lent = -r["sugar_and_starch"].cumsum()
        year_end = lent.groupby(year).last()
        store = table["sugar_and_starch"]
        years = (len(table) - 1) / 365.25
        gpp = float(body["gpp"].sum())
        change = float(store.iloc[-1] - store.iloc[0])
        out["pools"]["sugar_and_starch"] = {
            "start": float(store.iloc[0]), "end": float(store.iloc[-1]),
            "change_per_year": change / years, "change_share_of_gpp": change / gpp if gpp else None,
            "max_lent_to_growing_cells": float(lent.max()), "min_lent_to_growing_cells": float(lent.min()),
            "max_abs_year_end_residual": float(year_end.abs().max()),
            "closed": bool(lent.min() >= -TOLERANCE and year_end.abs().max() <= LENT_TOLERANCE)}
        out["use_of_gpp"] = {k: float(body[k].sum()) / gpp for k in GROWTH + OTHER_LOSSES} if gpp else None
    out["closed"] = all(p["closed"] for p in out["pools"].values())
    return out
