"""Calibration: parameter estimation against observations, producing a new parameterisation.

A Calibration Specification (YAML, ``kind: calibration``) names an experiment (model, site, data,
period, starting parameterisation) and defines

- ``free``: the parameters to estimate (``NAME``, or ``NAME:kind`` for a compartment-specific
  parameter), with priors from a catalogue prior set;
- ``objective``: the log posterior. Up to an additive constant (manuscript §2.3, Tarantola 2005)

      log p(x) = sum_i log prior_i(x_i) - 1/2 [ sum_k ((SOC_k - T_k) / (s_soc T_k))^2
                 + sum_terms sum_j ((m_j - b_j) / (s b_j))^2 ]

  with independent Gaussian priors truncated at their bounds, the soil organic carbon stock per
  compartment after the candidate's initialisation, and benchmark terms computed with the
  evaluation operators (``climatology``: 12 monthly means, sigma relative to max(b, 1e-6);
  ``annual_mean``: against a given target or the benchmark's annual mean);
- ``sampler``: affine-invariant ensemble MCMC with the stretch move (Goodman and Weare 2010,
  doi:10.2140/camcos.2010.5.65), random numbers drawn in the order of the ORCHIMIC calibration
  kit, random-number state saved with the chain (exact resumption);
- ``shared_from``: parameters fixed at the posterior means of an earlier calibration (e.g. shared
  microbial physiology taken from the most recent single-layer calibration, D-053);
- ``anchor``: after the MCMC (or alone), one parameter solved per compartment (Brent's method) so
  that the soil organic carbon stock after a given initialisation equals a target, the other
  parameters held (manuscript §2.3: Adj_SP held, V_maxSS solved for the 600-year SOC, D-054).

The result is a proposed parameterisation (new id and version) with the origin and source of every
calibrated value; it never overwrites a catalogue entry.
"""

from __future__ import annotations

import json
import math
import time
import traceback
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Any, Literal, Union

import numpy as np
import pandas as pd
import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from tessera_aei import __version__, adapters, evaluation, identity, provenance, records
from tessera_aei.catalogue import Catalogue
from tessera_aei.parameterisation import Parameterisation, Uncertainty
from tessera_aei.priors import PriorSet
from tessera_aei.registry import Registry, default_registry
from tessera_aei.resolve import ResolutionError, resolve
from tessera_aei.specification import (Mode, CompartmentKind, Convergence, ExperimentSpecification, FixedDuration,
                                       Identifier, Identity, Name, ParameterisationRef, parse_yaml)

SCHEMA_VERSION = "0.1"
CANDIDATE_REF = ("calibration-candidate", 1)
MIN_BENCHMARK = 1e-6                    # floor of the relative sigma's reference (ORCHIMIC kit)
ParameterName = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_]*$")]


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# ====================================================================== specification
class SocTerm(_Frozen):
    """Soil organic carbon stock per compartment kind after the candidate's initialisation."""
    target: dict[CompartmentKind, float] = Field(min_length=1)
    sigma_relative: float = Field(gt=0)


class BenchmarkTerm(_Frozen):
    """A benchmark of the experiment's evaluations, compared with an evaluation operator."""
    evaluation: Name
    operator: Literal["climatology", "annual_mean"]
    support: Literal["manuscript", "matched"] = "manuscript"
    sigma_relative: float = Field(gt=0)
    target: float | None = Field(default=None, gt=0)     # annual_mean only; default: the benchmark's

    @model_validator(mode="after")
    def _target_for_annual_only(self):
        if self.target is not None and self.operator != "annual_mean":
            raise ValueError("a target is given only for operator annual_mean")
        return self


class Objective(_Frozen):
    soc_stock: SocTerm | None = None
    benchmarks: list[BenchmarkTerm] = Field(default_factory=list)

    @model_validator(mode="after")
    def _not_empty(self):
        if self.soc_stock is None and not self.benchmarks:
            raise ValueError("the objective needs at least one term")
        return self


class Start(_Frozen):
    """Initial walker positions: normal around ``around`` with sd = spread x prior sd, clipped to the
    bounds. ``prior_mean`` (ORCHIMIC kit) or ``parameterisation`` (the experiment's values)."""
    around: Literal["prior_mean", "parameterisation"] = "prior_mean"
    spread: float = Field(default=0.5, gt=0)


class Sampler(_Frozen):
    method: Literal["stretch_move"] = "stretch_move"
    walkers: int = Field(gt=0)
    steps: int = Field(gt=0)
    burn_in: int = Field(ge=0)
    stretch: float = Field(default=2.0, gt=1)
    seed: int = Field(default=0, ge=0)
    start: Start = Start()
    checkpoint_every: int = Field(default=10, gt=0)

    @model_validator(mode="after")
    def _shape(self):
        if self.walkers % 2:
            raise ValueError("walkers must be even")
        if self.burn_in >= self.steps:
            raise ValueError("burn_in must be smaller than steps")
        return self


class SharedFrom(_Frozen):
    """Parameters fixed at the posterior means of an earlier calibration run."""
    calibration: Identifier
    run: str = "latest"                 # or a run folder name (UTC start time)
    statistic: Literal["posterior_mean"] = "posterior_mean"
    parameters: list[ParameterName] = Field(min_length=1)


class Anchor(_Frozen):
    solve: ParameterName
    target: dict[CompartmentKind, float] = Field(min_length=1)
    initialisation: Union[FixedDuration, Convergence] = Field(discriminator="method")
    bracket: tuple[float, float]
    tolerance: float = Field(default=1e-4, gt=0)       # relative SOC residual
    band: float | None = Field(default=None, gt=0, lt=1)
    max_evaluations: int = Field(default=60, gt=2)

    @model_validator(mode="after")
    def _bracket(self):
        if not self.bracket[0] < self.bracket[1]:
            raise ValueError("bracket must be (lower, upper) with lower < upper")
        return self


class ResultRef(_Frozen):
    id: Identifier
    version: int = Field(ge=1)


class CalibrationSpecification(_Frozen):
    schema_version: Literal["0.1"]
    kind: Literal["calibration"]
    identity: Identity
    experiment: ExperimentSpecification
    implementation: Name = "orchimic"
    priors: ParameterisationRef | None = None
    prior_scale: float = Field(default=1.0, gt=0)
    free: list[str] = Field(default_factory=list)
    shared_from: SharedFrom | None = None
    candidate_initialisation: Union[FixedDuration, Convergence, None] = Field(default=None, discriminator="method")
    objective: Objective | None = None
    sampler: Sampler | None = None
    point_estimate: Literal["best_fit", "posterior_mean"] | None = None
    anchor: Anchor | None = None
    result: ResultRef

    @model_validator(mode="after")
    def _consistent(self):
        errors = []
        if self.sampler is None and self.anchor is None:
            errors.append("give a sampler, an anchor, or both")
        if self.implementation not in self.experiment.implementations:
            errors.append(f"implementation '{self.implementation}' is not in the experiment")
        if len(self.free) != len(set(self.free)):
            errors.append("free parameters must be unique")
        for item in self.free:
            name, _, kind = item.partition(":")
            if not name or (_ and kind not in ("humus", "mineral", "humus_and_mineral", "surface_litter")):
                errors.append(f"free parameter '{item}': use NAME or NAME:compartment_kind")
        if self.sampler is not None:
            for key in ("objective", "candidate_initialisation", "point_estimate", "priors"):
                if getattr(self, key) is None:
                    errors.append(f"a sampler needs '{key}'")
            if not self.free:
                errors.append("a sampler needs free parameters")
            elif self.sampler.walkers < 2 * len(self.free):
                errors.append(f"walkers must be at least 2 x the number of free parameters ({2 * len(self.free)})")
        elif self.free:
            errors.append("free parameters are sampled only with a sampler")
        if self.shared_from is not None:
            clash = sorted({f.partition(":")[0] for f in self.free} & set(self.shared_from.parameters))
            if clash:
                errors.append(f"parameters both free and shared: {clash}")
            if self.anchor is not None and self.anchor.solve in self.shared_from.parameters:
                errors.append("the anchor parameter cannot be a shared parameter")
        if self.anchor is not None and self.anchor.solve in {f.partition(":")[0] for f in self.free} \
                and self.sampler is None:
            errors.append("anchor parameter listed as free without a sampler")
        kinds = {c.kind for c in self.experiment.domain.compartments}
        if self.objective is not None and self.objective.soc_stock is not None \
                and set(self.objective.soc_stock.target) != kinds:
            errors.append(f"objective soc_stock: give a target for exactly the compartments {sorted(kinds)}")
        if self.anchor is not None and set(self.anchor.target) != kinds:
            errors.append(f"anchor: give a target for exactly the compartments {sorted(kinds)}")
        if self.objective is not None:
            evaluations = {e.id: e for e in self.experiment.evaluations}
            for term in self.objective.benchmarks:
                if term.evaluation not in evaluations:
                    errors.append(f"objective: evaluation '{term.evaluation}' is not in the experiment")
        if errors:
            raise ValueError("; ".join(errors))
        return self

    def digest(self) -> str:
        return identity.digest(self)


def load_calibration(path: Path | str) -> CalibrationSpecification:
    """Read a Calibration Specification; ``experiment`` may be a path relative to the file, whose
    content is then embedded (the calibration's identity covers the experiment's content)."""
    path = Path(path)
    data = parse_yaml(path.read_text(encoding="utf-8"))
    if isinstance(data, dict) and isinstance(data.get("experiment"), str):
        data["experiment"] = parse_yaml((path.parent / data["experiment"]).read_text(encoding="utf-8"))
    return CalibrationSpecification.model_validate(data)


def parse_free(item: str) -> tuple[str, str | None]:
    name, _, kind = item.partition(":")
    return name, (kind or None)


def entry(p: Parameterisation, name: str, kind: str | None):
    """Parameter entry: the shared one, or the one of compartment ``kind``."""
    return p.parameters[name] if name in p.parameters else p.compartments[kind][name]


# ====================================================================== catalogue checks
def experiment_parameterisation(cal: CalibrationSpecification, catalogue: Catalogue) -> Parameterisation:
    ref = cal.experiment.parameterisations[cal.implementation]
    return catalogue.parameterisations[(ref.id, ref.version)]


def problems(cal: CalibrationSpecification, catalogue: Catalogue) -> list[str]:
    """Checks against the catalogue (the experiment itself is checked by ``resolve``)."""
    out = []
    if cal.experiment.roles.management_disturbance.mode is not Mode.inactive:
        out.append("calibration of an experiment with management is not available")
    registered = default_registry().implementations.get(cal.experiment.implementations[cal.implementation].implementation)
    if registered is not None and "calibration" in registered.not_supported:
        return [f"calibration of {registered.implementation} is not available yet"]
    ref = cal.experiment.parameterisations.get(cal.implementation)
    if ref is None or (ref.id, ref.version) not in catalogue.parameterisations:
        return [f"parameterisation of '{cal.implementation}' not in the catalogue"]
    base = catalogue.parameterisations[(ref.id, ref.version)]
    kinds = [c.kind for c in sorted(cal.experiment.domain.compartments, key=lambda c: c.top_cm)]
    specific = set(next(iter(base.compartments.values()))) if base.compartments else set()
    priors = None
    if cal.priors is not None:
        priors = catalogue.priors.get((cal.priors.id, cal.priors.version))
        if priors is None:
            out.append(f"prior set {cal.priors.id} v{cal.priors.version} not in the catalogue")
        elif priors.implementation != cal.experiment.implementations[cal.implementation].implementation:
            out.append(f"prior set {priors.id} is for {priors.implementation}")

    def check_name(name, kind, where):
        if name not in base.names():
            return f"{where} '{name}' is not a parameter of {base.id} v{base.version}"
        if name in specific and kind is None:
            return f"{where} '{name}' differs between compartments: give it as {name}:<kind> ({kinds})"
        if name not in specific and kind is not None:
            return f"{where} '{name}' is shared by all compartments: give it without ':{kind}'"
        if kind is not None and kind not in kinds:
            return f"{where} '{name}:{kind}': no compartment of kind '{kind}' in the experiment"
        e = entry(base, name, kind)
        if e.formula is not None:
            return f"{where} '{name}' is derived (formula {e.formula}); calibrate what it is derived from"
        return None

    for item in cal.free:
        name, kind = parse_free(item)
        problem = check_name(name, kind, "free parameter")
        if problem:
            out.append(problem)
        elif priors is not None:
            prior = priors.parameters.get(name)
            if prior is None:
                out.append(f"free parameter '{name}' has no prior in {priors.id}")
            else:
                value = entry(base, name, kind).value
                if not prior.lower <= float(value) <= prior.upper:
                    out.append(f"free parameter '{item}': starting value {value} outside the prior bounds")
    if cal.shared_from is not None:
        for name in cal.shared_from.parameters:
            if name not in base.names():
                out.append(f"shared parameter '{name}' is not a parameter of {base.id} v{base.version}")
    if cal.anchor is not None:
        name = cal.anchor.solve
        if name not in base.names():
            out.append(f"anchor parameter '{name}' is not a parameter of {base.id} v{base.version}")
        elif name not in specific and len(kinds) > 1:
            out.append(f"anchor parameter '{name}' is shared by all compartments; it cannot meet one target per compartment")
    if cal.objective is not None:
        evaluations = {e.id: e for e in cal.experiment.evaluations}
        for term in cal.objective.benchmarks:
            e = evaluations.get(term.evaluation)
            if e is not None and e.evidence != "calibration_target":
                out.append(f"objective uses evaluation '{e.id}', labelled '{e.evidence}': label it "
                           "calibration_target in the experiment")
    return out


# ====================================================================== parameter values
def with_values(base: Parameterisation, values: dict[tuple[str, str | None], float],
                origins: dict[tuple[str, str | None], dict] | None = None,
                ref: tuple[str, int] = CANDIDATE_REF, description: str | None = None) -> Parameterisation:
    """``base`` with parameter values replaced. Keys: (name, kind); kind None = the shared value, or
    every compartment for a compartment-specific parameter. ``origins`` optionally replaces the
    origin, source and notes of the entries."""
    origins = origins or {}
    shared = dict(base.parameters)
    compartments = {k: dict(v) for k, v in base.compartments.items()}
    for (name, kind), value in values.items():
        update = {"value": float(value), **origins.get((name, kind), {})}
        if isinstance(update.get("uncertainty"), dict):
            update["uncertainty"] = Uncertainty.model_validate(update["uncertainty"])
        if name in shared:
            shared[name] = shared[name].model_copy(update=update)
        else:
            for k in ([kind] if kind is not None else list(compartments)):
                compartments[k][name] = compartments[k][name].model_copy(update=update)
    data = {"parameters": shared, "compartments": compartments, "id": ref[0], "version": ref[1]}
    if description is not None:
        data["description"] = description
    return base.model_copy(update=data)


def _candidate_problem(cal: CalibrationSpecification, catalogue: Catalogue, p: Parameterisation,
                       initialisation) -> tuple[ExperimentSpecification, Catalogue]:
    spec = cal.experiment
    spec = spec.model_copy(update={
        "initialisation": {**spec.initialisation, cal.implementation: initialisation},
        "parameterisations": {**spec.parameterisations,
                              cal.implementation: ParameterisationRef(id=p.id, version=p.version)}})
    cat = catalogue.model_copy(update={"parameterisations": {**catalogue.parameterisations, (p.id, p.version): p}})
    return spec, cat


# ====================================================================== objective
@dataclass
class Evaluator:
    """Log posterior of a candidate parameter vector (picklable: used in worker processes)."""

    cal: CalibrationSpecification
    catalogue: Catalogue
    model_dir: Path
    base: Parameterisation
    names: list[tuple[str, str | None]] = field(default_factory=list)
    benchmarks: dict[str, pd.Series] = field(default_factory=dict)

    def __post_init__(self):
        self.names = [parse_free(f) for f in self.cal.free]
        evaluations = {e.id: e for e in self.cal.experiment.evaluations}
        terms = self.cal.objective.benchmarks if self.cal.objective else []
        self.benchmarks = {t.evaluation: evaluation.benchmark(evaluations[t.evaluation], self.catalogue) for t in terms}

    @property
    def priors(self) -> PriorSet:
        return self.catalogue.priors[(self.cal.priors.id, self.cal.priors.version)]

    def term_names(self) -> list[str]:
        out = ["log_prior"]
        if self.cal.objective.soc_stock is not None:
            out.append("soc_stock")
        out += [f"{t.evaluation}:{t.operator}" for t in self.cal.objective.benchmarks]
        return out

    def log_prior(self, theta) -> float:
        lp = 0.0
        for (name, _), x in zip(self.names, theta):
            p = self.priors.parameters[name]
            if not (p.lower <= x <= p.upper):
                return -math.inf
            lp += -0.5 * ((x - p.mean) / (p.sd * self.cal.prior_scale)) ** 2
        return lp

    def model(self, theta) -> tuple[dict[str, float], pd.Series]:
        """Candidate run: (SOC per compartment after the initialisation, daily profile quantity)."""
        p = with_values(self.base, dict(zip(self.names, map(float, theta))))
        spec, cat = _candidate_problem(self.cal, self.catalogue, p, self.cal.candidate_initialisation)
        adapter = adapters.get(spec.implementations[self.cal.implementation].implementation)
        states, _ = adapter.run_spinup(spec, cat, self.model_dir, self.cal.implementation)
        soc = adapter.state_soil_carbon(spec, cat, states)
        trajectory = adapter.run_historical(spec, cat, self.model_dir, states, self.cal.implementation)
        quantities = {e.quantity for e in spec.evaluations if e.id in self.benchmarks}
        series = {}
        for q in quantities:
            values = adapter.extract(spec, cat, trajectory, q)
            kinds = [c.kind for c in sorted(spec.domain.compartments, key=lambda c: c.top_cm)]
            total = values[kinds[0]]
            for k in kinds[1:]:
                total = total + values[k]
            series[q] = pd.Series(np.asarray(total, float), index=trajectory.dates)
        return soc, series

    def terms(self, soc: dict[str, float], series: dict[str, pd.Series]) -> list[float]:
        """Sums of squared standardised residuals, in term_names() order (without log_prior)."""
        out = []
        obj = self.cal.objective
        if obj.soc_stock is not None:
            j = 0.0
            for kind, target in obj.soc_stock.target.items():
                j += ((soc[kind] - target) / (obj.soc_stock.sigma_relative * target)) ** 2
            out.append(j)
        evaluations = {e.id: e for e in self.cal.experiment.evaluations}
        for t in obj.benchmarks:
            e = evaluations[t.evaluation]
            model, obs = series[e.quantity], self.benchmarks[t.evaluation]
            if t.operator == "climatology":
                pairs = evaluation.climatology(model, obs, t.support, e.model_start)
                m, b = pairs["model"].to_numpy(), pairs["benchmark"].to_numpy()
                ok = np.isfinite(m) & np.isfinite(b)
                out.append(float(np.sum(((m[ok] - b[ok]) / (t.sigma_relative * np.maximum(b[ok], MIN_BENCHMARK))) ** 2)))
            else:
                pairs = evaluation.annual_mean(model, obs, t.support, e.model_start)
                m = float(pairs["model"].iloc[0])
                target = t.target if t.target is not None else float(pairs["benchmark"].iloc[0])
                out.append(((m - target) / (t.sigma_relative * target)) ** 2)
        return out

    def __call__(self, theta) -> tuple[float, list[float], str | None]:
        """(log posterior, [log prior, *terms], error). Failures and non-finite values give -inf."""
        theta = np.asarray(theta, float)
        n_terms = len(self.term_names()) - 1
        lp = self.log_prior(theta)
        if not math.isfinite(lp):
            return -math.inf, [lp] + [math.nan] * n_terms, None
        try:
            soc, series = self.model(theta)
            terms = self.terms(soc, series)
        except Exception as exc:  # noqa: BLE001 - a failing candidate is rejected, and counted
            return -math.inf, [lp] + [math.nan] * n_terms, f"{type(exc).__name__}: {exc}"
        total = lp - 0.5 * sum_in_order(terms)
        if not math.isfinite(total):
            return -math.inf, [lp, *terms], "non-finite log posterior"
        return total, [lp, *terms], None


def sum_in_order(values: list[float]) -> float:
    j = 0.0
    for v in values:
        j += v
    return j


# ====================================================================== parallel evaluation
_WORKER: Evaluator | None = None


def _init_worker(evaluator: Evaluator) -> None:
    global _WORKER
    _WORKER = evaluator


def _call_worker(theta):
    return _WORKER(theta)


class Batch:
    """Evaluates a list of candidates, in this process or in ``workers`` processes (same order)."""

    def __init__(self, function, workers: int = 1):
        self.function, self.workers, self.pool = function, workers, None
        if workers > 1:
            self.pool = ProcessPoolExecutor(workers, initializer=_init_worker, initargs=(function,))

    def __call__(self, thetas) -> list:
        if self.pool is None:
            return [self.function(t) for t in thetas]
        return list(self.pool.map(_call_worker, list(thetas)))

    def close(self):
        if self.pool is not None:
            self.pool.shutdown()


# ====================================================================== stretch-move sampler
@dataclass
class Chain:
    positions: np.ndarray                     # (walkers, ndim) current
    log_prob: np.ndarray                      # (walkers,)
    blobs: np.ndarray                         # (walkers, n_terms) current components
    samples: list = field(default_factory=list)        # per step (walkers, ndim)
    sample_log_prob: list = field(default_factory=list)
    sample_blobs: list = field(default_factory=list)
    accepted: np.ndarray | None = None        # (walkers,) accepted moves
    evaluations: int = 0
    failures: int = 0
    first_errors: list = field(default_factory=list)
    rng_state: dict | None = None

    @property
    def step(self) -> int:
        return len(self.samples)

    def save(self, path: Path, names: list[str], term_names: list[str]) -> None:
        tmp = path.with_suffix(".tmp.npz")
        np.savez(tmp, positions=self.positions, log_prob=self.log_prob, blobs=self.blobs,
                 samples=np.array(self.samples), sample_log_prob=np.array(self.sample_log_prob),
                 sample_blobs=np.array(self.sample_blobs), accepted=self.accepted,
                 evaluations=self.evaluations, failures=self.failures,
                 first_errors=np.array(json.dumps(self.first_errors)),
                 rng_state=np.array(json.dumps(self.rng_state)),
                 names=np.array(names), term_names=np.array(term_names))
        tmp.replace(path)

    @classmethod
    def load(cls, path: Path) -> "Chain":
        d = np.load(path, allow_pickle=False)
        return cls(positions=d["positions"], log_prob=d["log_prob"], blobs=d["blobs"],
                   samples=list(d["samples"]), sample_log_prob=list(d["sample_log_prob"]),
                   sample_blobs=list(d["sample_blobs"]), accepted=d["accepted"],
                   evaluations=int(d["evaluations"]), failures=int(d["failures"]),
                   first_errors=json.loads(str(d["first_errors"])), rng_state=json.loads(str(d["rng_state"])))


def initial_positions(center, sd, lower, upper, walkers: int, spread: float, rng) -> np.ndarray:
    """Normal around ``center`` with sd = spread x sd, clipped to the bounds; one parameter at a
    time (ORCHIMIC kit order)."""
    p0 = np.zeros((walkers, len(center)))
    for j in range(len(center)):
        p0[:, j] = np.clip(rng.normal(center[j], sd[j] * spread, walkers), lower[j], upper[j])
    return p0


def _record(chain: Chain, results, accepted_mask=None) -> tuple[np.ndarray, np.ndarray]:
    lp = np.array([r[0] for r in results], float)
    blobs = np.array([r[1] for r in results], float)
    chain.evaluations += len(results)
    for r in results:
        if r[2] is not None:
            chain.failures += 1
            if len(chain.first_errors) < 5:
                chain.first_errors.append(r[2])
    return lp, blobs


def start_chain(batch, p0: np.ndarray) -> Chain:
    chain = Chain(positions=p0.copy(), log_prob=np.zeros(len(p0)), blobs=np.zeros((len(p0), 0)),
                  accepted=np.zeros(len(p0), dtype=np.int64))
    chain.log_prob, chain.blobs = _record(chain, batch(p0))
    return chain


def advance(chain: Chain, batch, rng, steps: int, stretch: float, on_step=None) -> Chain:
    """Run the stretch move until the chain has ``steps`` steps. Each step updates the two halves of
    the ensemble in turn (ORCHIMIC kit order of random draws). ``on_step(chain)`` after each step."""
    p0, lp = chain.positions, chain.log_prob
    nw, ndim = p0.shape
    half = nw // 2
    for _ in range(chain.step, steps):
        for s0 in (0, 1):
            act = np.arange(0, half) if s0 == 0 else np.arange(half, nw)
            comp = np.arange(half, nw) if s0 == 0 else np.arange(0, half)
            zz = ((stretch - 1.0) * rng.random(len(act)) + 1.0) ** 2 / stretch
            partners = comp[rng.integers(0, len(comp), len(act))]
            prop = p0[partners] + zz[:, None] * (p0[act] - p0[partners])
            lpp, bpp = _record(chain, batch(prop))
            logr = (ndim - 1) * np.log(zz) + lpp - lp[act]
            acc = np.log(rng.random(len(act))) < logr
            p0[act[acc]] = prop[acc]
            lp[act[acc]] = lpp[acc]
            chain.blobs[act[acc]] = bpp[acc]
            chain.accepted[act[acc]] += 1
        chain.samples.append(p0.copy())
        chain.sample_log_prob.append(lp.copy())
        chain.sample_blobs.append(chain.blobs.copy())
        chain.rng_state = rng.bit_generator.state
        if on_step is not None:
            on_step(chain)
    chain.positions, chain.log_prob = p0, lp
    return chain


def split_rhat(samples: np.ndarray) -> np.ndarray:
    """Split-R-hat per parameter (Gelman et al. 2013; Vehtari et al. 2021, doi:10.1214/20-BA1221):
    each walker's series split in two halves, between- vs within-chain variance. samples:
    (steps, walkers, ndim)."""
    s = samples.shape[0]
    if s < 8:
        return np.full(samples.shape[2], np.nan)
    half = s // 2
    seg = np.concatenate([samples[:half], samples[half:2 * half]], axis=1)
    m = seg.mean(0)
    b = half * m.var(0, ddof=1)
    w = seg.var(0, ddof=1).mean(0)
    return np.sqrt(((half - 1) / half * w + b / half) / np.maximum(w, 1e-12))


def summarise(chain: Chain, names: list[str], priors: list, prior_scale: float, burn_in: int) -> dict:
    samples = np.array(chain.samples)                         # (steps, walkers, ndim)
    lps = np.array(chain.sample_log_prob)                     # (steps, walkers)
    kept, kept_lp = samples[burn_in:], lps[burn_in:]
    flat, flat_lp = kept.reshape(-1, kept.shape[2]), kept_lp.reshape(-1)
    best = flat[int(np.argmax(flat_lp))]
    final_best = chain.positions[int(np.argmax(chain.log_prob))]
    rhat = split_rhat(kept)
    out = {}
    for j, name in enumerate(names):
        col = flat[:, j]
        prior_sd = priors[j].sd * prior_scale
        out[name] = {"mean": float(col.mean()), "sd": float(col.std()), "p2_5": float(np.percentile(col, 2.5)),
                     "p16": float(np.percentile(col, 16)), "median": float(np.median(col)),
                     "p84": float(np.percentile(col, 84)), "p97_5": float(np.percentile(col, 97.5)),
                     "best_fit": float(best[j]), "final_ensemble_best": float(final_best[j]),
                     "prior_mean": priors[j].mean, "prior_sd": prior_sd,
                     "sd_ratio": float(col.std() / prior_sd), "split_rhat": float(rhat[j])}
    correlation = np.corrcoef(flat.T) if flat.shape[1] > 1 else np.ones((1, 1))
    return {"parameters": out, "correlation": correlation.tolist(),
            "best_fit_log_posterior": float(flat_lp.max()), "retained_samples": int(flat.shape[0]),
            "acceptance_fraction": float(chain.accepted.sum() / max(1, chain.step * len(chain.accepted)))}


# ====================================================================== SOC anchor
class _Found(Exception):
    def __init__(self, x):
        super().__init__(x)
        self.x = x


def solve_anchor(cal: CalibrationSpecification, catalogue: Catalogue, model_dir: Path,
                 base: Parameterisation, log=print) -> dict:
    """Solve ``anchor.solve`` per compartment (top down) so that the SOC after ``anchor.initialisation``
    equals the target. Returns {kind: result}; result has 'value', 'soc', 'residual', 'evaluations'
    and, with a band, 'band' (values solved at target x (1 -/+ band))."""
    from scipy.optimize import brentq
    a = cal.anchor
    spec0 = cal.experiment
    adapter = adapters.get(spec0.implementations[cal.implementation].implementation)
    kinds = [c.kind for c in sorted(spec0.domain.compartments, key=lambda c: c.top_cm)]
    specific = set(next(iter(base.compartments.values()))) if base.compartments else set()
    results, given = {}, {}
    current = base

    def run(kind, x, solved):
        key = (a.solve, kind if a.solve in specific else None)
        p = with_values(current, {key: x})
        spec, cat = _candidate_problem(cal, catalogue, p, a.initialisation)
        states, outcomes = adapter.run_spinup(spec, cat, model_dir, cal.implementation,
                                              stop_after=kind, given=solved)
        return adapter.state_soil_carbon(spec, cat, {kind: states[kind]})[kind], (states[kind], outcomes[kind])

    def solve(kind, target, solved):
        evaluations, cache = [], {}

        def f(x):
            if x not in cache:
                soc, state = run(kind, x, solved)
                cache[x] = (soc, state)
                evaluations.append({"value": float(x), "soc": soc})
                log(f"  anchor {a.solve}[{kind}] = {x:.6g}: SOC {soc:.6g} (target {target:.6g})")
                if len(evaluations) > a.max_evaluations:
                    raise RuntimeError(f"anchor: no solution within {a.max_evaluations} evaluations")
            r = cache[x][0] - target
            if abs(r) <= a.tolerance * target:
                raise _Found(x)
            return r

        lo, hi = a.bracket
        try:
            flo, fhi = f(lo), f(hi)
            if flo * fhi > 0:
                raise ValueError(f"anchor {a.solve}[{kind}]: SOC at the bracket ends ({cache[lo][0]:.6g}, "
                                 f"{cache[hi][0]:.6g}) does not enclose the target {target:.6g}")
            x = brentq(f, lo, hi, xtol=1e-14, rtol=4 * np.finfo(float).eps, maxiter=a.max_evaluations)
        except _Found as found:
            x = found.x
        soc, state = cache[x]
        if abs(soc - target) > a.tolerance * target:
            raise RuntimeError(f"anchor {a.solve}[{kind}]: residual {(soc - target) / target:.2e} above the tolerance")
        return {"value": float(x), "soc": soc, "target": target, "residual": (soc - target) / target,
                "evaluations": evaluations}, state

    for kind in kinds:
        target = a.target[kind]
        result, state = solve(kind, target, dict(given))
        if a.band is not None:
            result["band"] = {"relative": a.band, "targets": [target * (1 - a.band), target * (1 + a.band)],
                              "values": [solve(kind, t, dict(given))[0]["value"]
                                         for t in (target * (1 - a.band), target * (1 + a.band))]}
        results[kind] = result
        given[kind] = state
        key = (a.solve, kind if a.solve in specific else None)
        current = with_values(current, {key: result["value"]})
    return results


# ====================================================================== records
class PinnedShared(_Frozen):
    calibration: Identifier
    run_folder: str
    run_id: str
    record_digest: str
    chain_digest: str | None
    values: dict[str, float]
    statistics: dict[str, dict[str, float]] = Field(default_factory=dict)   # sd, p2_5, p97_5 per parameter


class ResolvedCalibration(_Frozen):
    schema_version: Literal["0.1"]
    specification: CalibrationSpecification
    spec_digest: str
    experiment: records.ResolvedExperiment
    priors: dict[str, Any] | None = None
    shared: PinnedShared | None = None

    def digest(self) -> str:
        return identity.digest(self)


class CalibrationRecord(_Frozen):
    schema_version: Literal["0.1"]
    run_id: str
    resolved_digest: str
    status: Literal["success", "failure", "stopped"]
    started: datetime
    finished: datetime
    environment: dict[str, Any]
    workers: int
    sampler: dict[str, Any] | None = None
    posterior: dict[str, Any] | None = None
    point_estimate: dict[str, float] | None = None
    anchor: dict[str, Any] | None = None
    parameterisation: dict[str, Any] | None = None
    outputs: dict[str, str] = Field(default_factory=dict)
    error: str | None = None


# ====================================================================== resolution
def find_run(runs: Path, calibration_id: str, run: str = "latest") -> Path:
    """A finished calibration run folder: ``latest`` = most recent successful run of that
    calibration (any version of its specification), else the run folder named ``run``."""
    folders = sorted(Path(runs).glob(f"{calibration_id}/*/*/calibration-record.json"),
                     key=lambda p: p.parent.name)
    candidates = [p.parent for p in folders
                  if json.loads(p.read_text(encoding="utf-8")).get("status") == "success"]
    if run != "latest":
        candidates = [c for c in candidates if c.name == run]
    if not candidates:
        what = "no successful run" if run == "latest" else f"no successful run '{run}'"
        raise ResolutionError([f"shared_from: {what} of calibration '{calibration_id}' in {runs} "
                               "(calibrate it first)"])
    return candidates[-1]


def pin_shared(cal: CalibrationSpecification, runs: Path) -> PinnedShared | None:
    s = cal.shared_from
    if s is None:
        return None
    folder = find_run(runs, s.calibration, s.run)
    record_path = folder / "calibration-record.json"
    record = json.loads(record_path.read_text(encoding="utf-8"))
    posterior = (record.get("posterior") or {}).get("parameters", {})
    missing = [n for n in s.parameters if n not in posterior]
    if missing:
        raise ResolutionError([f"shared_from: {missing} were not free in calibration '{s.calibration}' "
                               f"(run {folder.name})"])
    chain = folder / "chain.npz"
    return PinnedShared(calibration=s.calibration, run_folder=folder.relative_to(Path(runs)).as_posix(),
                        run_id=record["run_id"],
                        record_digest=identity.DIGEST_PREFIX + provenance.sha256_raw(record_path),
                        chain_digest=identity.DIGEST_PREFIX + provenance.sha256_raw(chain) if chain.is_file() else None,
                        values={n: float(posterior[n]["mean"]) for n in s.parameters},
                        statistics={n: {k: float(posterior[n][k]) for k in ("sd", "p2_5", "p97_5")
                                        if k in posterior[n]} for n in s.parameters})


def resolve_calibration(cal: CalibrationSpecification, catalogue: Catalogue, model_dirs: dict[str, Path],
                        runs: Path, registry: Registry | None = None,
                        allow_uncommitted: bool = False) -> ResolvedCalibration:
    found = problems(cal, catalogue)
    if found:
        raise ResolutionError(found)
    experiment = resolve(cal.experiment, catalogue, model_dirs, registry, allow_uncommitted)
    priors = None
    if cal.priors is not None:
        p = catalogue.priors[(cal.priors.id, cal.priors.version)]
        priors = {"id": p.id, "version": p.version, "digest": p.digest()}
    return ResolvedCalibration(schema_version=SCHEMA_VERSION, specification=cal, spec_digest=cal.digest(),
                               experiment=experiment, priors=priors, shared=pin_shared(cal, runs))


def base_parameterisation(cal: CalibrationSpecification, catalogue: Catalogue,
                          shared: PinnedShared | None) -> Parameterisation:
    base = experiment_parameterisation(cal, catalogue)
    if shared is None:
        return base
    def uncertainty(n):
        st = shared.statistics.get(n, {})
        if not {"sd", "p2_5", "p97_5"} <= set(st):
            return None
        return {"kind": "posterior", "sd": st["sd"], "lower": st["p2_5"], "upper": st["p97_5"], "level": 0.95,
                "notes": f"posterior of calibration {shared.calibration}; held fixed here"}

    origins = {(n, None): {"origin": "transferred_posterior_mean",
                           "source": f"posterior mean of calibration {shared.calibration}, run {shared.run_id} "
                                     f"(chain {shared.chain_digest})",
                           "notes": "shared microbial parameter fixed at the single-layer value (D-015, D-053)",
                           "uncertainty": uncertainty(n)}
               for n in shared.values}
    return with_values(base, {(n, None): v for n, v in shared.values.items()}, origins)


def order_by_dependency(cals: list[CalibrationSpecification]) -> list[CalibrationSpecification]:
    """Calibrations that take shared parameters from another one in the list run after it."""
    ids = {c.identity.id for c in cals}
    done, out, pending = set(), [], list(cals)
    while pending:
        ready = [c for c in pending if c.shared_from is None or c.shared_from.calibration not in ids
                 or c.shared_from.calibration in done]
        if not ready:
            raise ValueError("calibrations depend on each other in a cycle")
        for c in ready:
            out.append(c)
            done.add(c.identity.id)
            pending.remove(c)
    return out


# ====================================================================== run
def _origin(cal: CalibrationSpecification, run_id: str, chain_digest: str, stats: dict) -> dict:
    statistic = cal.point_estimate
    return {"origin": "mcmc_best_fit" if statistic == "best_fit" else "mcmc_posterior_mean",
            "source": f"calibration {cal.identity.id}, run {run_id}, chain {chain_digest}; "
                      f"{'maximum log posterior after burn-in' if statistic == 'best_fit' else 'posterior mean after burn-in'}",
            "notes": f"posterior mean {stats['mean']:.6g}; split-R-hat {stats['split_rhat']:.3f}",
            "uncertainty": {"kind": "posterior", "sd": stats["sd"], "lower": stats["p2_5"], "upper": stats["p97_5"],
                            "level": 0.95}}


def calibrate(cal: CalibrationSpecification, catalogue: Catalogue, model_dirs: dict[str, Path], runs: Path,
              registry: Registry | None = None, allow_uncommitted: bool = False, workers: int = 1,
              resume: Path | None = None, log=print) -> tuple[Path, CalibrationRecord]:
    """Run a calibration; returns its run folder and record. ``resume``: a stopped run folder of the
    same resolved calibration, continued from its saved chain (same random-number sequence)."""
    registry = registry or default_registry()
    resolved = resolve_calibration(cal, catalogue, model_dirs, runs, registry, allow_uncommitted)
    digest = resolved.digest()
    folder = Path(runs) / cal.identity.id / digest.removeprefix(identity.DIGEST_PREFIX)[:12]
    resolved_path = folder / "resolved-calibration.json"
    if resolved_path.is_file():
        if records.read_record(ResolvedCalibration, resolved_path).digest() != digest:
            raise RuntimeError(f"{resolved_path} exists with different content")
    else:
        records.write_record(resolved, resolved_path)
    started = datetime.now(timezone.utc).replace(microsecond=0)
    if resume is not None:
        run_dir = Path(resume)
        if run_dir.resolve().parent != folder.resolve():
            raise ValueError(f"{run_dir} is not a run of this resolved calibration ({folder})")
        first = datetime.strptime(run_dir.name, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        run_id = records.make_run_id(digest, first)
    else:
        run_id = records.make_run_id(digest, started)
        run_dir = folder / f"{started:%Y%m%dT%H%M%SZ}"
        run_dir.mkdir(parents=True, exist_ok=False)
    model_dir = Path(model_dirs[cal.implementation])
    outputs, sampler_info, posterior, point, anchor_info, param_info, error = {}, None, None, None, None, None, None
    status = "success"
    batch = None
    try:
        base = base_parameterisation(cal, catalogue, resolved.shared)
        current, origins = base, {}
        if cal.sampler is not None:
            s = cal.sampler
            evaluator = Evaluator(cal, catalogue, model_dir, base)
            names = list(cal.free)
            priors = [evaluator.priors.parameters[n] for n, _ in evaluator.names]
            chain_path = run_dir / "chain.npz"
            rng = np.random.default_rng(s.seed)
            batch = Batch(evaluator, workers)
            if resume is not None and chain_path.is_file():
                chain = Chain.load(chain_path)
                rng.bit_generator.state = chain.rng_state
                log(f"[calibrate] resumed at step {chain.step}")
            else:
                if s.start.around == "prior_mean":
                    center = [p.mean for p in priors]
                else:
                    center = [float(entry(base, n, k).value) for n, k in evaluator.names]
                p0 = initial_positions(center, [p.sd * cal.prior_scale for p in priors], [p.lower for p in priors],
                                       [p.upper for p in priors], s.walkers, s.start.spread, rng)
                chain = start_chain(batch, p0)
                chain.rng_state = rng.bit_generator.state
                chain.save(chain_path, names, evaluator.term_names())
            t0 = time.perf_counter()

            def on_step(c):
                if c.step % s.checkpoint_every == 0 or c.step == s.steps:
                    c.save(chain_path, names, evaluator.term_names())
                    rh = split_rhat(np.array(c.samples))
                    log(f"[calibrate] step {c.step}/{s.steps} | max log posterior {c.log_prob.max():.2f} | "
                        f"max split-R-hat {np.nanmax(rh) if np.isfinite(rh).any() else float('nan'):.2f} | "
                        f"{(time.perf_counter() - t0) / max(1, c.step):.1f} s/step")

            chain = advance(chain, batch, rng, s.steps, s.stretch, on_step)
            chain.save(chain_path, names, evaluator.term_names())
            chain_digest = identity.DIGEST_PREFIX + provenance.sha256_raw(chain_path)
            posterior = summarise(chain, names, priors, cal.prior_scale, s.burn_in)
            key = "best_fit" if cal.point_estimate == "best_fit" else "mean"
            point = {n: posterior["parameters"][n][key] for n in names}
            origins = {parse_free(n): _origin(cal, run_id, chain_digest, posterior["parameters"][n]) for n in names}
            current = with_values(base, {parse_free(n): v for n, v in point.items()}, origins)
            sampler_info = {"steps": chain.step, "walkers": s.walkers, "burn_in": s.burn_in,
                            "evaluations": chain.evaluations, "failed_evaluations": chain.failures,
                            "first_errors": chain.first_errors, "term_names": evaluator.term_names(),
                            "acceptance_fraction": posterior["acceptance_fraction"],
                            "max_split_rhat": _finite_max([p["split_rhat"] for p in posterior["parameters"].values()])}
            _write_summary(run_dir, posterior, names)
        if cal.anchor is not None:
            a = cal.anchor
            anchor_info = solve_anchor(cal, catalogue, model_dir, current, log)
            specific = set(next(iter(current.compartments.values()))) if current.compartments else set()
            init = a.initialisation.model_dump(mode="json")
            values, anchor_origins = {}, {}
            for kind, r in anchor_info.items():
                key = (a.solve, kind if a.solve in specific else None)
                values[key] = r["value"]
                band = r.get("band")
                anchor_origins[key] = {
                    "origin": "soc_anchor_resolve",
                    "source": f"calibration {cal.identity.id}, run {run_id}: solved (Brent) so that SOC after "
                              f"{init} = {r['target']} kg C m-2 ({kind}); residual {r['residual']:.2e}",
                    "notes": "",
                    "uncertainty": {"kind": "solved_range", "lower": min(band["values"]), "upper": max(band["values"]),
                                    "notes": f"solved for SOC target x (1 -/+ {band['relative']}); not a posterior interval"}
                    if band else None}
            current = with_values(current, values, anchor_origins)
        result = current.model_copy(update={"id": cal.result.id, "version": cal.result.version,
                                            "description": f"Calibrated by {cal.identity.id} (run {run_id}), "
                                                           f"from {experiment_parameterisation(cal, catalogue).id} "
                                                           f"v{experiment_parameterisation(cal, catalogue).version}."})
        result = Parameterisation.model_validate(result.model_dump())
        if (result.id, result.version) in catalogue.parameterisations:
            raise ValueError(f"result {result.id} v{result.version} already exists in the catalogue: choose a new id or version")
        path = run_dir / "parameterisation.yaml"
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(f"# Proposed by calibration {cal.identity.id}, run {run_id}. Review before adding it to the catalogue.\n")
            yaml.safe_dump(result.model_dump(mode="json", exclude_defaults=True), fh, sort_keys=False,
                           allow_unicode=True, width=100)
        param_info = {"id": result.id, "version": result.version, "digest": result.digest(), "file": path.name}
    except KeyboardInterrupt:
        status, error = "stopped", "stopped by the user (resume with --resume)"
    except Exception as exc:  # noqa: BLE001 - every failure is recorded
        status, error = "failure", f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=5)}"
    finally:
        if batch is not None:
            batch.close()
    for name in ("chain.npz", "posterior_summary.csv", "posterior_correlation.csv", "parameterisation.yaml"):
        if (run_dir / name).is_file():
            outputs[name] = identity.DIGEST_PREFIX + provenance.sha256_raw(run_dir / name)
    record = CalibrationRecord(
        schema_version=SCHEMA_VERSION, run_id=run_id, resolved_digest=digest, status=status, started=started,
        finished=datetime.now(timezone.utc).replace(microsecond=0),
        environment={"tessera_aei": __version__, "tessera_aei_source": provenance.framework_source(),
                     **provenance.environment_snapshot()}, workers=workers,
        sampler=sampler_info, posterior=posterior, point_estimate=point, anchor=anchor_info,
        parameterisation=param_info, outputs=outputs, error=error)
    records.write_record(record, run_dir / "calibration-record.json")
    return run_dir, record


def _finite_max(values) -> float | None:
    finite = [v for v in values if np.isfinite(v)]
    return float(max(finite)) if finite else None


def _write_summary(run_dir: Path, posterior: dict, names: list[str]) -> None:
    rows = [{"parameter": n, **posterior["parameters"][n]} for n in names]
    pd.DataFrame(rows).to_csv(run_dir / "posterior_summary.csv", index=False, lineterminator="\n")
    pd.DataFrame(posterior["correlation"], index=names, columns=names).to_csv(
        run_dir / "posterior_correlation.csv", lineterminator="\n")
