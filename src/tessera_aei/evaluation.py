"""Evaluation: model outputs compared with benchmarks, with metrics and evidence labels.

Operators (the same for every model and quantity; ``model`` is a daily series, ``obs`` the
benchmark on its observed days):

- ``monthly_matched``: monthly means of model and benchmark, paired where both exist.
- ``climatology``: means per calendar month (12 values); metrics over the months present in
  both (at least 3).
- ``annual_mean``: mean daily value x 365.25.

Each operator is computed with two temporal supports:

- ``manuscript``: model means over every day (from ``model_start`` for climatology and annual
  mean), benchmark means over its observed days — the operators of the ORCHIMIC manuscript
  (Table 3, Figs. 2a, 4a, 5a, summary.txt);
- ``matched``: the model is sampled on the benchmark's observed days first, so both sides average
  the same days (Engineering Spec V6, "identical temporal support").

Metrics: r2 (squared Pearson correlation), RMSE, bias (model - benchmark), ratio of means
(model / benchmark), N (manuscript §2.4: Janssen and Heuberger 1995; Stow et al. 2009).
Every result carries the evidence role of its benchmark: ``calibration_target`` (not independent)
or ``held_out``.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from tessera_aei import identity, provenance
from tessera_aei.catalogue import Catalogue
from tessera_aei.mappings import OBSERVATION_ALGORITHMS
from tessera_aei.specification import Evaluation, ExperimentSpecification

DAYS_PER_YEAR = 365.25
SUPPORTS = ("manuscript", "matched")
MIN_CLIMATOLOGY_MONTHS = 3


def metrics(model: np.ndarray, obs: np.ndarray) -> dict:
    model, obs = np.asarray(model, float), np.asarray(obs, float)
    ok = np.isfinite(model) & np.isfinite(obs)
    model, obs = model[ok], obs[ok]
    n = int(len(model))
    if n == 0:
        return {"n": 0, "r2": None, "rmse": None, "bias": None, "ratio": None}
    r2 = float(np.corrcoef(model, obs)[0, 1] ** 2) if n >= 2 else None
    return {"n": n, "r2": r2, "rmse": float(np.sqrt(np.mean((model - obs) ** 2))),
            "bias": float(np.mean(model - obs)), "ratio": float(model.mean() / obs.mean())}


def _on_observed_days(model: pd.Series, obs: pd.Series) -> tuple[pd.Series, pd.Series]:
    days = obs.index.intersection(model.index)
    return model.loc[days], obs.loc[days]


def monthly_matched(model: pd.Series, obs: pd.Series, support: str) -> pd.DataFrame:
    if support == "matched":
        model, obs = _on_observed_days(model, obs)
    m = model.groupby(model.index.to_period("M")).mean()
    o = obs.groupby(obs.index.to_period("M")).mean()
    common = m.index.intersection(o.index)
    return pd.DataFrame({"model": m.loc[common].to_numpy(), "benchmark": o.loc[common].to_numpy()},
                        index=pd.Index(common.astype(str), name="month"))


def climatology(model: pd.Series, obs: pd.Series, support: str, model_start=None) -> pd.DataFrame:
    if support == "matched":
        model, obs = _on_observed_days(model, obs)
    elif model_start is not None:
        model = model.loc[pd.Timestamp(model_start):]
    m = model.groupby(model.index.month).mean().reindex(range(1, 13))
    o = obs.groupby(obs.index.month).mean().reindex(range(1, 13))
    return pd.DataFrame({"model": m.to_numpy(), "benchmark": o.to_numpy()},
                        index=pd.Index(range(1, 13), name="calendar_month"))


def annual_mean(model: pd.Series, obs: pd.Series, support: str, model_start=None) -> pd.DataFrame:
    if support == "matched":
        model, obs = _on_observed_days(model, obs)
    elif model_start is not None:
        model = model.loc[pd.Timestamp(model_start):]
    return pd.DataFrame({"model": [model.mean() * DAYS_PER_YEAR], "benchmark": [obs.mean() * DAYS_PER_YEAR]},
                        index=pd.Index(["annual"], name="period"))


def _period(series: pd.Series) -> list[str] | None:
    return [str(series.index.min().date()), str(series.index.max().date())] if len(series) else None


def evaluate(e: Evaluation, model: pd.Series, obs: pd.Series) -> list[tuple[dict, pd.DataFrame]]:
    """All operators x supports of one evaluation: [(result, paired values)]."""
    out = []
    for operator in e.operators:
        for support in SUPPORTS:
            if operator == "monthly_matched":
                pairs = monthly_matched(model, obs, support)
            elif operator == "climatology":
                pairs = climatology(model, obs, support, e.model_start)
            else:
                pairs = annual_mean(model, obs, support, e.model_start)
            if operator == "annual_mean":
                m, b = float(pairs["model"].iloc[0]), float(pairs["benchmark"].iloc[0])
                result_metrics = {"model": m, "benchmark": b, "difference": m - b, "ratio": m / b}
            else:
                result_metrics = metrics(pairs["model"], pairs["benchmark"])
                if operator == "climatology" and result_metrics["n"] < MIN_CLIMATOLOGY_MONTHS:
                    result_metrics["r2"] = None
            model_used = model if support == "manuscript" else _on_observed_days(model, obs)[0]
            if support == "manuscript" and operator != "monthly_matched" and e.model_start is not None:
                model_used = model.loc[pd.Timestamp(e.model_start):]
            out.append(({"evaluation": e.id, "quantity": e.quantity, "evidence": e.evidence,
                         "operator": operator, "support": support,
                         "model_period": _period(model_used), "benchmark_period": _period(obs),
                         "metrics": result_metrics}, pairs))
    return out


def benchmark(e: Evaluation, catalogue: Catalogue) -> pd.Series:
    mapping = catalogue.mapping(e.benchmark.mapping.id, e.benchmark.mapping.version)
    return OBSERVATION_ALGORITHMS[mapping.algorithm](mapping, catalogue)


def model_series(run_dir: Path, quantity: str) -> pd.Series:
    """Daily profile output of a run as a series."""
    frame = pd.read_csv(Path(run_dir) / "outputs" / f"{quantity}__daily__profile.csv",
                        index_col="date", parse_dates=["date"], float_precision="round_trip")
    return frame["profile"]


def evaluate_run(spec: ExperimentSpecification, catalogue: Catalogue, run_dir: Path, target: Path,
                 metadata: dict) -> list[Path]:
    """Evaluate every evaluation of ``spec`` on the outputs of ``run_dir``; write ``evaluation.json``
    and one CSV of paired values per result into ``target``. Returns the written files."""
    target.mkdir(parents=True, exist_ok=True)
    results, files = [], []
    inputs = {}
    for e in spec.evaluations:
        model = model_series(run_dir, e.quantity)
        obs = benchmark(e, catalogue)
        output_file = Path(run_dir) / "outputs" / f"{e.quantity}__daily__profile.csv"
        inputs[e.id] = {"model_output": output_file.name,
                        "model_output_sha256": provenance.sha256_raw(output_file),
                        "benchmark_data": e.benchmark.data,
                        "benchmark_fingerprint": identity.DIGEST_PREFIX + catalogue.datasets[e.benchmark.data].sha256,
                        "benchmark_mapping": {"id": e.benchmark.mapping.id, "version": e.benchmark.mapping.version,
                                              "digest": identity.digest(catalogue.mapping(e.benchmark.mapping.id,
                                                                                          e.benchmark.mapping.version))}}
        for result, pairs in evaluate(e, model, obs):
            name = f"{e.id}__{result['operator']}__{result['support']}.csv"
            pairs.to_csv(target / name, lineterminator="\n")
            result["pairs_file"] = name
            result["pairs_sha256"] = provenance.sha256_raw(target / name)
            results.append(result)
            files.append(target / name)
    report = {"schema": "tessera-aei/evaluation/0.1", **metadata, "inputs": inputs, "results": results}
    if spec.vegetation_evaluation is not None:
        from tessera_aei import vegetation
        report["vegetation"], more = vegetation.evaluate_run(spec, catalogue, run_dir, target)
        files += more
    path = target / "evaluation.json"
    path.write_text(json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    return [path, *files]
