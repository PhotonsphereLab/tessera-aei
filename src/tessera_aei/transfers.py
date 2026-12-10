"""Material transfers between implementations (Stage B): accounting summaries and daily files.

A transfer mapping returns, besides the inputs it makes, the daily amount of every litter category
per compartment with its source (``from_model`` / ``prescribed``). This module turns that into the
execution record's accounting (annual means per category and source, the check that what the source
gave equals what was applied, the source's own C:N) and a daily CSV file per transfer.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from tessera_aei.mappings import DAYS_PER_YEAR
from tessera_aei.specification import ExperimentSpecification, Transfer


def _annual(x: np.ndarray, mask: np.ndarray | None = None) -> float:
    values = x if mask is None else x[mask]
    return float(np.mean(values) * DAYS_PER_YEAR) if len(values) else 0.0


def summarise(spec: ExperimentSpecification, transfer: Transfer, details: dict, applied: dict,
              source: pd.DataFrame | None, dates: pd.DatetimeIndex) -> dict:
    """Accounting summary of one transfer for the execution record (g C m-2 yr-1 unless stated)."""
    mapping = {"id": transfer.mapping.id, "version": transfer.mapping.version}
    out = {"quantity": transfer.quantity, "source": transfer.source, "destination": transfer.destination,
           "mapping": mapping, "stand_density_trees_per_ha": details["stand_density"],
           "needle_share_of_aboveground": details["needle_share"], "covered_days": details["covered_days"]}
    per_kind = {}
    from_model_total = np.zeros(len(dates))
    for kind, categories in details["categories"].items():
        rows = {}
        for category, parts in categories.items():
            row = {"source": parts["source"]}
            for part in ("from_model", "prescribed"):
                if part in parts:
                    row[f"{part}_period_mean"] = _annual(parts[part])
            rows[category] = row
        if "from_source" not in details:                   # needles-only mapping (B1)
            from_model_total += categories["pine_needles"]["from_model"]
        total = sum(applied[kind].values())
        rows["total_applied_period_mean"] = _annual(total)
        per_kind[kind] = rows
    out["per_compartment"] = per_kind
    if "from_source" in details:
        out.update(_accounting_by_category(details, source, dates))
        return out
    if source is not None and details["covered_days"]:
        series = source.set_index(pd.DatetimeIndex(source["date"]))
        aligned = series.reindex(dates)
        mask = aligned["needle_litter_carbon_per_tree"].notna().to_numpy()
        given = aligned["needle_litter_carbon_per_tree"].to_numpy()[mask] * details["stand_density"] / 10.0
        received = from_model_total[mask]
        residual = float(np.max(np.abs(received - given))) if mask.any() else 0.0
        out["covered_period"] = [dates[mask][0].date().isoformat(), dates[mask][-1].date().isoformat()]
        out["source_needles_covered_mean"] = _annual(given)
        out["accounting"] = {
            "source_given_total_g_m2": float(given.sum()),
            "applied_from_source_total_g_m2": float(received.sum()),
            "max_daily_abs_difference": residual,
            "note": "source needle litter x density / 10 (kg C tree-1 -> g C m-2) vs the sum over compartments",
        }
        c = source["needle_litter_carbon_per_tree"].to_numpy(dtype=float)
        n = source["needle_litter_nitrogen_per_tree"].to_numpy(dtype=float)
        out["source_needle_litter_c_to_n"] = float(c.sum() / n.sum()) if n.sum() > 0 else None
        if {"leaf_mass", "needle_growth"} <= set(source.columns):
            lm = source["leaf_mass"].to_numpy(dtype=float)
            r = lm[1:] - lm[:-1] + c[1:] - source["needle_growth"].to_numpy(dtype=float)[1:]
            out["donor_balance_diagnostic"] = {
                "max_abs_daily_residual": float(np.max(np.abs(r))),
                "note": "leaf_mass(t) - leaf_mass(t-1) + needle_litter(t) - needle_growth(t), kg C tree-1; "
                        "diagnostic only (CASSIA clamps leaf_mass at 0; growth units per CASSIA)",
            }
    return out


def write_daily(path: Path, details: dict, applied: dict, dates: pd.DatetimeIndex) -> Path:
    """Daily amounts [g C m-2 d-1]: what the destination received per compartment and input category
    (``<kind>.<category>.applied``, exactly the arrays used: a replay from this file is exact), and
    the litter categories with their sources (``<kind>.<litter category>.from_model|prescribed``)."""
    table = {"date": dates.strftime("%Y-%m-%d")}
    for kind, categories in applied.items():
        for category, values in categories.items():
            table[f"{kind}.{category}.applied"] = values
    for kind, categories in details["categories"].items():
        for category, parts in categories.items():
            for part in ("from_model", "prescribed"):
                if part in parts:
                    table[f"{kind}.{category}.{part}"] = parts[part]
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(table).to_csv(path, index=False, float_format="%.17g", lineterminator="\n")
    return path


def _accounting_by_category(details: dict, source: pd.DataFrame | None, dates: pd.DatetimeIndex) -> dict:
    """Per source category (B2 mapping): what the source gave (x density / 10) vs what was applied
    (summed over compartments), and the totals."""
    out = {"from_source": details["from_source"]}
    if source is None or not details["covered_days"] or not details["from_source"]:
        return out
    series = source.set_index(pd.DatetimeIndex(source["date"])).reindex(dates)
    mask = np.ones(len(dates), dtype=bool)
    for column in details["from_source"].values():
        mask &= series[column].notna().to_numpy()
    out["covered_period"] = [dates[mask][0].date().isoformat(), dates[mask][-1].date().isoformat()]
    by_category, given_all, received_all, worst = {}, 0.0, 0.0, 0.0
    for category, column in details["from_source"].items():
        label = details["category_of"][category]
        given = series[column].to_numpy()[mask] * details["stand_density"] / 10.0
        received = sum(parts[label]["from_model"] for parts in details["categories"].values())[mask]
        residual = float(np.max(np.abs(received - given))) if mask.any() else 0.0
        by_category[category] = {"source_quantity": column, "covered_mean_g_m2_yr": _annual(given),
                                 "source_given_total_g_m2": float(given.sum()),
                                 "applied_from_source_total_g_m2": float(received.sum()),
                                 "max_daily_abs_difference": residual}
        given_all += float(given.sum())
        received_all += float(received.sum())
        worst = max(worst, residual)
    out["accounting_by_category"] = by_category
    out["accounting"] = {"source_given_total_g_m2": given_all, "applied_from_source_total_g_m2": received_all,
                         "max_daily_abs_difference": worst,
                         "note": "every source category x density / 10 (kg C tree-1 -> g C m-2) vs the sum over "
                                 "compartments of what was applied"}
    if {"needle_litter_carbon_per_tree", "needle_litter_nitrogen_per_tree"} <= set(source.columns):
        c = source["needle_litter_carbon_per_tree"].to_numpy(dtype=float)
        n = source["needle_litter_nitrogen_per_tree"].to_numpy(dtype=float)
        out["source_needle_litter_c_to_n"] = float(c.sum() / n.sum()) if n.sum() > 0 else None
    return out
