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
from tessera_aei.registry import QuantityDictionary
from tessera_aei.specification import ExperimentSpecification, Transfer

# What each litter category of a vegetation model is: the substance, the pool of the source that loses it and
# the input category of the soil model it enters (which decides whether the surface delay applies).
CATEGORIES = {
    "needles": ("leaf litter", "needles", "aboveground"),
    "cones": ("cone litter", "cones (bud growth since the last shedding)", "aboveground"),
    "fine_roots": ("fine-root turnover", "fine roots", "belowground"),
    "mycorrhiza": ("ectomycorrhizal mycelium turnover", "mycorrhiza", "mycorrhizal"),
    "symbiont_carbon": ("sugar given to belowground symbionts", "sugar and starch", "belowground"),
}
SOURCE_UNIT = "kg C tree-1 d-1"          # the mappings convert this to g C m-2 d-1 (x stand density / 10)


def _annual(x: np.ndarray, mask: np.ndarray | None = None) -> float:
    values = x if mask is None else x[mask]
    return float(np.mean(values) * DAYS_PER_YEAR) if len(values) else 0.0


def summarise(spec: ExperimentSpecification, transfer: Transfer, details: dict, applied: dict,
              source: pd.DataFrame | None, dates: pd.DatetimeIndex,
              destination_c_to_n: dict[str, float] | None = None) -> dict:
    """Accounting summary of one transfer for the execution record (g C m-2 yr-1 unless stated).
    ``destination_c_to_n``: the litter C:N the destination gives its inputs, per compartment; with it
    the summary has the nitrogen residual (``nitrogen_accounting``)."""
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
    if source is not None and details["covered_days"] and destination_c_to_n:
        out["nitrogen_accounting"] = nitrogen_accounting(details, source, dates, destination_c_to_n)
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


def contract(transfer: Transfer, details: dict, quantities: QuantityDictionary, quality: dict[str, dict],
             arrival: dict[str, dict | None]) -> dict:
    """What is transferred, per source category: substance, source pool, units, timing, destination and
    mapping. ``quality``: the litter quality the destination uses, per compartment; ``arrival``: its delay per
    input category (None = the same day). A source quantity the mappings cannot convert is refused."""
    if "from_source" in details:
        columns = details["from_source"]
    else:
        columns = {"needles": "needle_litter_carbon_per_tree"} if details["covered_days"] else {}
    target = quantities.quantities[transfer.quantity]
    rows = {}
    for category, column in columns.items():
        q = quantities.quantities.get(column)
        if q is None:
            raise ValueError(f"transfer {transfer.id}: '{column}' is not in the quantity dictionary")
        if (q.unit, q.material, q.kind, q.time_support) != (SOURCE_UNIT, target.material, "material_transfer",
                                                           target.time_support):
            raise ValueError(f"transfer {transfer.id}: {column} is a {q.kind} of {q.material} in {q.unit} "
                             f"({q.time_support}); the mapping needs a material_transfer of {target.material} in "
                             f"{SOURCE_UNIT} ({target.time_support})")
        substance, pool, entry = CATEGORIES[category]
        rows[category] = {
            "material_kind": substance, "element": q.material, "source_quantity": column, "source_pool": pool,
            "source_unit": q.unit, "unit": target.unit, "conversion_factor": details["stand_density"] / 10.0,
            "time_support": q.time_support, "interval": "1 day", "arrival_delay": arrival[entry],
            "input_category": entry, "destination_split": details["split"][category]}
    return {"mapping": {"id": transfer.mapping.id, "version": transfer.mapping.version},
            "source": transfer.source, "destination": transfer.destination, "categories": rows,
            "destination_litter_quality": quality,
            "nitrogen": "not transferred: the destination adds it from its own litter C:N (nitrogen_accounting)",
            "uncertainty": None}


def nitrogen_accounting(details: dict, source: pd.DataFrame, dates: pd.DatetimeIndex,
                        destination_c_to_n: dict[str, float]) -> dict:
    """Nitrogen in the transferred litter: what the source says it holds against what the destination
    receives. The transfer carries carbon only; the destination adds nitrogen from its own litter C:N,
    so the two differ. The residual (received - given) is nitrogen the coupled system creates (> 0) or
    loses (< 0); it is recorded, not corrected. ``None`` = the source has no nitrogen for that litter."""
    if "from_source" in details:
        parts = [(c, details["category_of"][c], column) for c, column in details["from_source"].items()]
    else:
        parts = [("needles", "pine_needles", "needle_litter_carbon_per_tree")]
    series = source.set_index(pd.DatetimeIndex(source["date"])).reindex(dates)
    mask = np.ones(len(dates), dtype=bool)
    for _, _, column in parts:
        mask &= series[column].notna().to_numpy()
    rows, given_all, received_all, received_known = {}, 0.0, 0.0, 0.0
    for category, label, column in parts:
        carbon = {k: v[label]["from_model"][mask] for k, v in details["categories"].items()}
        received = sum(c / destination_c_to_n[k] for k, c in carbon.items())
        row = {"received_mean_g_m2_yr": _annual(received), "received_total_g_m2": float(received.sum())}
        nitrogen = column.replace("_carbon_", "_nitrogen_")
        if nitrogen in series and nitrogen != column:
            given = series[nitrogen].to_numpy(dtype=float)[mask] * details["stand_density"] / 10.0
            total = float(given.sum())
            row |= {"given_mean_g_m2_yr": _annual(given), "given_total_g_m2": total,
                    "source_c_to_n": float(sum(c.sum() for c in carbon.values()) / total) if total > 0 else None,
                    "residual_mean_g_m2_yr": _annual(received - given),
                    "max_abs_daily_residual_g_m2": float(np.max(np.abs(received - given)))}
            given_all += total
            received_known += row["received_total_g_m2"]
        else:
            row |= {"given_mean_g_m2_yr": None, "residual_mean_g_m2_yr": None}
        received_all += row["received_total_g_m2"]
        rows[category] = row
    years = mask.sum() / DAYS_PER_YEAR
    return {"destination_c_to_n": dict(destination_c_to_n), "by_category": rows,
            "given_mean_g_m2_yr": given_all / years, "received_mean_g_m2_yr": received_all / years,
            "residual_mean_g_m2_yr": (received_known - given_all) / years,
            "note": "g N m-2 yr-1 on the days the source covers; the residual counts only litter whose nitrogen the source gives"}


def soil_receipt(applied: dict, received: dict, covered: np.ndarray, surface: dict | None = None) -> dict:
    """Litter carbon transferred (before the destination's own surface delay) against what the
    destination took in, per compartment [g C m-2]. The delay moves carbon in time, so the totals agree
    over the whole run and differ on the days the source covers (carbon still on the surface, or arriving
    from before). ``surface``: litter on the surface at the start and end of the run per compartment, for a
    destination that keeps it apart (forward-only delay); the balance is then received = transferred +
    start - end."""
    out = {}
    for kind, categories in applied.items():
        given = np.sum(list(categories.values()), axis=0)
        got = np.asarray(received[kind], dtype=float)
        total = float(given.sum())
        held = (surface or {}).get(kind)
        expected = total + (held["start"] - held["end"] if held else 0.0)
        out[kind] = {"transferred_total_g_m2": total, "received_total_g_m2": float(got.sum()),
                     "relative_residual": float((got.sum() - expected) / total) if total else None,
                     "covered_days_transferred_g_m2": float(given[covered].sum()),
                     "covered_days_received_g_m2": float(got[covered].sum())}
        if held:
            out[kind] |= {"on_surface_start_g_m2": held["start"], "on_surface_end_g_m2": held["end"]}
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
