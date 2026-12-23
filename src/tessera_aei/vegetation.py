"""Evaluation of a vegetation model's outputs against stand observations.

The vegetation source model of a run (e.g. CASSIA) writes daily outputs, mostly per tree. This module turns
them into stand quantities with the stand density the run used, and compares them with observations that
are not daily: litter collections, inventory dates, ring years, daily fluxes.

Operators (``pairs`` functions; one row per compared item):

- ``interval_yearly``: the model summed over each observation interval (same days), added up per calendar
  year; years with enough intervals only.
- ``interval_season``: share of each year's sum per month of collection, for the same years.
- ``yearly``: calendar-year totals of a daily flux; years complete in both only.
- ``monthly``: monthly means over the days present in both.
- ``snapshot``: the model on the observation date.
- ``increment``: change of the model over each observation interval (ring width).

Every result is given for all items and, when the experiment names a management record, for the items
before its first event and from the start of its last event on (items in between count only in "all").
The simulation is not changed by the record. Items of ``setup_years`` were used to set up the run: they
are labelled ``setup_data`` and a result without them is added.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from tessera_aei import identity, provenance
from tessera_aei.catalogue import Catalogue
from tessera_aei.mappings import VEGETATION_BENCHMARKS
from tessera_aei.specification import ExperimentSpecification, VegetationEvaluation

MIN_ITEMS_FOR_CORRELATION = 4
SUMMER = (6, 7, 8)
ONE_DAY = pd.Timedelta(days=1)

# stand quantity -> (output of the source model, conversion with the density N in trees ha-1)
STAND_QUANTITIES = {
    "gross_primary_production": ("gross_primary_production", lambda x, n: x),
    "needle_litter_carbon": ("needle_litter_carbon_per_tree", lambda x, n: x * n / 10.0),     # kg tree-1 -> g m-2
    "foliage_carbon_stock": ("needle_carbon_per_tree", lambda x, n: x * n / 10.0),
    "stand_basal_area": ("stem_diameter", lambda x, n: np.pi / 4.0 * x ** 2 * n),             # m2 ha-1
    "tree_height": ("tree_height", lambda x, n: x),
    "stem_radius": ("stem_diameter", lambda x, n: x * 500.0),                                 # m -> mm
}


def model_series(frame: pd.DataFrame, quantity: str, density: float) -> pd.Series:
    """Daily stand series of ``quantity`` from the source model's daily outputs (column ``date``)."""
    column, convert = STAND_QUANTITIES[quantity]
    if column not in frame.columns:
        raise ValueError(f"the source model's outputs have no '{column}' (needed for {quantity}); "
                         "the run is older than this output: run the experiment again")
    s = pd.Series(convert(frame[column].to_numpy(dtype=float), density), index=pd.DatetimeIndex(frame["date"]))
    if not s.index.equals(pd.date_range(s.index[0], s.index[-1], freq="D")):
        raise ValueError("the source model's outputs are not a complete daily series")
    return s


def _within(obs: pd.DataFrame, series: pd.Series, start) -> pd.DataFrame:
    first = series.index[0] if start is None else max(series.index[0], pd.Timestamp(start))
    return obs[(obs["start"] >= first) & (obs["end"] <= series.index[-1])].reset_index(drop=True)


def interval_sums(series: pd.Series, obs: pd.DataFrame) -> np.ndarray:
    """Sum of ``series`` over the days start..end of every row (all inside the series)."""
    total = np.concatenate([[0.0], np.cumsum(series.to_numpy())])
    i = (obs["start"] - series.index[0]).dt.days.to_numpy()
    j = (obs["end"] - series.index[0]).dt.days.to_numpy()
    return total[j + 1] - total[i]


def _collections(series: pd.Series, obs: pd.DataFrame, options: dict, start) -> pd.DataFrame:
    """Collections of the usable years, assigned to the calendar year and month they end in."""
    o = obs[obs["start"].notna()]
    o = o[(o["end"] - o["start"]).dt.days + 1 <= options["max_days"]]
    first = series.index[0] if start is None else pd.Timestamp(start)
    o = o[(o["start"] >= series.index[0]) & (o["end"] >= first) & (o["end"] <= series.index[-1])]
    o = o.assign(year=o["end"].dt.year, month=o["end"].dt.month, model=interval_sums(series, o))
    counts = o.groupby("year")["model"].size()
    return o[o["year"].isin(counts.index[counts >= options["min_per_year"]])]


def interval_yearly(series, obs, options, start) -> pd.DataFrame:
    g = _collections(series, obs, options, start).groupby("year")
    return pd.DataFrame({"start": g["start"].min(), "end": g["end"].max(), "model": g["model"].sum(),
                         "benchmark": g["value"].sum(), "se": g["year_se"].first(), "intervals": g.size()})


def interval_season(series, obs, options, start) -> pd.DataFrame:
    o = _collections(series, obs, options, start)
    g = o.groupby("year")
    o = o.assign(model=o["model"] / g["model"].transform("sum"), benchmark=o["value"] / g["value"].transform("sum"),
                 first=g["start"].transform("min"), last=g["end"].transform("max"))
    m = o.groupby(["year", "month"])
    out = pd.DataFrame({"start": m["first"].first(), "end": m["last"].first(), "model": m["model"].sum(),
                        "benchmark": m["benchmark"].sum()})
    return out.assign(se=np.nan)


def _daily_pairs(series, obs, start) -> pd.DataFrame:
    o = _within(obs, series, start).set_index("end")["value"]
    return pd.DataFrame({"model": series.reindex(o.index), "benchmark": o}).dropna()


def yearly(series, obs, options, start) -> pd.DataFrame:
    d = _daily_pairs(series, obs, start)
    g = d.groupby(d.index.year)
    out = pd.DataFrame({"start": pd.to_datetime([f"{y}-01-01" for y in g.size().index]),
                        "end": pd.to_datetime([f"{y}-12-31" for y in g.size().index])}, index=g.size().index)
    out[["model", "benchmark"]] = g[["model", "benchmark"]].sum()
    full = g.size().to_numpy() == (out["end"] - out["start"]).dt.days.to_numpy() + 1
    out.index.name = "year"
    return out[full].assign(se=np.nan)


def monthly(series, obs, options, start) -> pd.DataFrame:
    d = _daily_pairs(series, obs, start)
    g = d.groupby(d.index.to_period("M"))
    out = g[["model", "benchmark"]].mean()
    out.insert(0, "start", out.index.start_time.normalize())
    out.insert(1, "end", out.index.end_time.normalize())
    out.index = pd.Index(out.index.astype(str), name="month")
    return out.assign(se=np.nan)


def snapshot(series, obs, options, start) -> pd.DataFrame:
    o = _within(obs, series, start)
    out = pd.DataFrame({"start": o["start"], "end": o["end"], "model": series.reindex(o["end"]).to_numpy(),
                        "benchmark": o["value"], "se": o["se"]})
    out.index = pd.Index(o["end"].dt.year, name="year")
    return out


def increment(series, obs, options, start) -> pd.DataFrame:
    o = _within(obs[obs["start"] > series.index[0]], series, start)      # needs the day before the interval
    before = series.reindex(o["start"] - ONE_DAY).to_numpy()
    out = pd.DataFrame({"start": o["start"], "end": o["end"], "model": series.reindex(o["end"]).to_numpy() - before,
                        "benchmark": o["value"], "se": o["se"]})
    out.index = pd.Index(o["end"].dt.year, name="year")
    return out


OPERATORS = {f.__name__: f for f in (interval_yearly, interval_season, yearly, monthly, snapshot, increment)}


def periods(pairs: pd.DataFrame, events) -> pd.Series:
    """``before`` / ``during`` / ``after`` the management for every row ('' without a management record)."""
    if not events:
        return pd.Series("", index=pairs.index)
    first = pd.Timestamp(min(e.start for e in events))
    last = pd.Timestamp(max(e.start for e in events))
    return pd.Series(np.where(pairs["end"] < first, "before", np.where(pairs["start"] >= last, "after", "during")),
                     index=pairs.index)


def metrics(p: pd.DataFrame, operator: str) -> dict:
    if operator == "interval_season":
        # a month without a collection counts as 0 (its litter is in the next collection), so shares add up to 1
        clim = pd.DataFrame({c: p[c].unstack("month").fillna(0.0).mean() for c in ("model", "benchmark")})
        years = p.index.get_level_values("year").nunique()
        summer = clim[clim.index.isin(SUMMER)].sum()
        return {"n": int(years), "r": _r(clim["model"], clim["benchmark"]),
                "summer_share_model": float(summer["model"]), "summer_share_benchmark": float(summer["benchmark"])}
    m, b = p["model"].to_numpy(dtype=float), p["benchmark"].to_numpy(dtype=float)
    r = _r(m, b)
    se = p["se"].to_numpy(dtype=float)
    return {"n": int(len(p)), "model": float(m.mean()), "benchmark": float(b.mean()),
            "benchmark_se": float(se.mean()) if np.isfinite(se).all() else None,
            "ratio": float(m.mean() / b.mean()), "bias": float((m - b).mean()),
            "rmse": float(np.sqrt(((m - b) ** 2).mean())), "r": r, "r2": None if r is None else r ** 2}


def _r(m, b) -> float | None:
    if len(m) < MIN_ITEMS_FOR_CORRELATION or np.std(m) == 0 or np.std(b) == 0:
        return None
    return float(np.corrcoef(m, b)[0, 1])


def compare(series: pd.Series, obs: pd.DataFrame, operator: str, options: dict, events=(), evidence: str = "held_out",
            setup_years=(), start=None) -> tuple[list[dict], pd.DataFrame]:
    """Results (one per group of items) and the paired values of one comparison."""
    p = OPERATORS[operator](series, obs, options, start)
    if p.empty:
        raise ValueError("no observation lies inside the simulated period")
    if not np.isfinite(p[["model", "benchmark"]].to_numpy(dtype=float)).all():
        raise ValueError("missing or non-finite values among the compared items")
    p["period"] = periods(p, events)
    in_setup = p["end"].dt.year.isin(list(setup_years))
    p["evidence"] = np.where(in_setup, "setup_data", evidence)
    groups = [("all", np.ones(len(p), dtype=bool))]
    if events:
        groups += [("before_management", (p["period"] == "before").to_numpy()),
                   ("after_management", (p["period"] == "after").to_numpy())]
    if in_setup.any():
        groups.append(("without_setup_data", ~in_setup.to_numpy()))
    results = []
    for name, keep in groups:
        if keep.any():
            q = p[keep]
            results.append({"group": name, "evidence": sorted(set(q["evidence"])),
                            "first": q["start"].min().date().isoformat(), "last": q["end"].max().date().isoformat(),
                            "metrics": metrics(q, operator)})
    return results, p


def benchmark(mapping, catalogue: Catalogue) -> tuple[pd.DataFrame, dict]:
    return VEGETATION_BENCHMARKS[mapping.algorithm](mapping, catalogue)


def evaluate_run(spec: ExperimentSpecification, catalogue: Catalogue, run_dir: Path, target: Path) -> tuple[dict, list[Path]]:
    """The vegetation evaluation of a run: (report for ``evaluation.json``, files of paired values)."""
    from tessera_aei import adapters                      # adapters use compatibility, which uses this module
    v: VegetationEvaluation = spec.vegetation_evaluation
    adapter = adapters.get(spec.implementations[v.source].implementation)
    density = float(adapter.stand_density(spec, catalogue, v.source))
    outputs = Path(run_dir) / "sources" / v.source / "outputs.csv"
    frame = pd.read_csv(outputs, parse_dates=["date"], float_precision="round_trip")
    record = None if v.management is None else catalogue.management[(v.management.id, v.management.version)]
    events = () if record is None else record.events
    report = {"source": v.source, "represents": v.represents, "stand_density_trees_per_ha": density,
              "model_output": outputs.relative_to(run_dir).as_posix(), "model_output_sha256": provenance.sha256_raw(outputs),
              "management": None if record is None else {
                  "id": record.id, "version": record.version, "digest": identity.digest(record),
                  "events": [e.model_dump(mode="json") for e in events],
                  "note": "the simulation does not include these events; 'before' ends before the first, 'after' "
                          "begins with the last"},
              "results": []}
    files = []
    for c in v.comparisons:
        mapping = catalogue.mapping(c.benchmark.mapping.id, c.benchmark.mapping.version)
        try:
            obs, options = benchmark(mapping, catalogue)
            results, pairs = compare(model_series(frame, c.quantity, density), obs, c.operator, options, events,
                                     c.evidence, c.setup_years, v.model_start)
        except ValueError as exc:
            raise ValueError(f"vegetation evaluation {c.id}: {exc}") from None
        path = Path(target) / f"vegetation__{c.id}.csv"
        out = pairs.reset_index()
        for d in ("start", "end"):
            out[d] = out[d].dt.strftime("%Y-%m-%d")
        out.to_csv(path, index=False, lineterminator="\n")
        files.append(path)
        report["results"].append({
            "comparison": c.id, "quantity": c.quantity, "operator": c.operator,
            "benchmark_data": c.benchmark.data,
            "benchmark_fingerprint": identity.DIGEST_PREFIX + catalogue.datasets[c.benchmark.data].sha256,
            "benchmark_mapping": {"id": mapping.id, "version": mapping.version, "digest": identity.digest(mapping)},
            "benchmark_represents": mapping.parameters["represents"].source,
            "groups": results, "pairs_file": path.name, "pairs_sha256": provenance.sha256_raw(path)})
    return report, files
