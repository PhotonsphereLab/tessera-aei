"""Output requests: compartments or profile, aggregation in time, files with metadata.

Rules (the same for every model):
- profile (request without ``compartments``): sum over the compartments, top to bottom; a transfer
  between compartments has one column named ``<upper>_to_<lower>``;
- ``daily``: as simulated;
- ``monthly`` / ``annual``:
  fluxes and transfers -> mean rate over the period (unit unchanged, CF cell method "time: mean");
  the period sum is mean rate x ``days``;
  states -> ``<column>_end`` (value at the end of the period: canonical, closes mass balances and
  is the state carried forward), plus ``<column>_mean``, ``_min`` and ``_max`` over the period;
  changes of stock must be computed from ``_end`` values only;
  every row has ``days`` (days simulated in the period) and ``complete`` (False for a period not
  entirely inside the experiment).
Files: one CSV per request (period label + columns) and a JSON file with the metadata.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from tessera_aei.provenance import sha256_raw
from tessera_aei.registry import Quantity
from tessera_aei.specification import ExperimentSpecification, OutputRequest

LABEL = {"daily": "date", "monthly": "month", "annual": "year"}


def file_stem(request: OutputRequest) -> str:
    where = "+".join(request.compartments) if request.compartments else "profile"
    return f"{request.quantity}__{request.aggregation}__{where}"


def daily_table(spec: ExperimentSpecification, request: OutputRequest, quantity: Quantity,
                values: dict[str, np.ndarray], dates: pd.DatetimeIndex) -> pd.DataFrame:
    """Daily values of one request: {compartment kind: array} -> columns."""
    ordered = sorted(spec.domain.compartments, key=lambda c: c.top_cm)
    kind_of = {c.id: c.kind for c in ordered}
    columns: dict[str, np.ndarray] = {}
    if quantity.kind == "material_transfer":
        for upper, lower in zip(ordered, ordered[1:]):
            if upper.kind in values:
                columns[f"{upper.id}_to_{lower.id}"] = values[upper.kind]
    elif request.compartments:
        for cid in request.compartments:
            columns[cid] = values[kind_of[cid]]
    else:
        total = None
        for c in ordered:
            total = values[c.kind] if total is None else total + values[c.kind]
        columns["profile"] = total
    return pd.DataFrame(columns, index=pd.DatetimeIndex(dates, name="date"))


def aggregate(daily: pd.DataFrame, quantity: Quantity, aggregation: str) -> pd.DataFrame:
    if aggregation == "daily":
        out = daily.copy()
        out.index = out.index.strftime("%Y-%m-%d")
        out.index.name = "date"
        return out
    freq = {"monthly": "M", "annual": "Y"}[aggregation]
    periods = daily.index.to_period(freq)
    groups = daily.groupby(periods)
    if quantity.kind in ("flux", "material_transfer"):
        out = groups.mean()
    else:
        stats = {"end": groups.last(), "mean": groups.mean(), "min": groups.min(), "max": groups.max()}
        out = pd.concat({k: v for k, v in stats.items()}, axis=1)
        out = out[[(stat, col) for col in daily.columns for stat in stats]]
        out.columns = [f"{col}_{stat}" for stat, col in out.columns]
    days = groups.size()
    out["days"] = days.to_numpy()
    expected = [p.days_in_month if aggregation == "monthly" else (366 if p.is_leap_year else 365) for p in days.index]
    out["complete"] = days.to_numpy() == np.asarray(expected)
    out.index = out.index.astype(str)
    out.index.name = LABEL[aggregation]
    return out


STATE_STATISTICS = {"end": "time: point (end of period)", "mean": "time: mean", "min": "time: minimum",
                    "max": "time: maximum"}


def cell_method(quantity: Quantity, aggregation: str) -> str | dict[str, str]:
    """CF-style cell method; for aggregated states one per statistic (column suffix)."""
    if aggregation == "daily":
        return "time: mean" if quantity.time_support == "step_mean" else "time: point"
    return "time: mean" if quantity.kind in ("flux", "material_transfer") else dict(STATE_STATISTICS)


def write(directory: Path, request: OutputRequest, name: str, quantity: Quantity, table: pd.DataFrame,
          metadata: dict) -> list[Path]:
    """Write ``<stem>.csv`` and ``<stem>.json``; returns both paths."""
    directory.mkdir(parents=True, exist_ok=True)
    stem = file_stem(request)
    csv_path, json_path = directory / f"{stem}.csv", directory / f"{stem}.json"
    table.to_csv(csv_path, lineterminator="\n")
    meta = {
        "quantity": name, "definition": " ".join(quantity.definition.split()), "unit": quantity.unit,
        "kind": quantity.kind, "cf_standard_name": quantity.cf_standard_name,
        "aggregation": request.aggregation, "cell_method": cell_method(quantity, request.aggregation),
        "columns": [c for c in table.columns if c not in ("complete", "days")],
        "compartments": request.compartments, "file": csv_path.name,
        "file_sha256": sha256_raw(csv_path), **metadata,
    }
    json_path.write_text(json.dumps(meta, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    return [csv_path, json_path]
