"""Initialisation engine: runs an initialisation method and records what happened.

The method semantics belong to the framework (same meaning for every model); what one year of
spin-up does, and the quantity whose change is tested, belong to the model (a ``YearlyModel``).

convergence:   after each year the relative change of the model's metric,
               |m_now - m_previous| / max(m_now, 1e-9), is compared with ``tolerance``; the run
               stops when it is smaller and the year index (0-based) is at least ``min_years``
               (so at least min_years + 1 years are run), and never runs more than ``max_years``.
fixed_duration: exactly ``years`` years.
"""

from __future__ import annotations

import time
import warnings
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Protocol


class YearlyModel(Protocol):
    def initial_state(self) -> Any: ...
    def run_year(self, state: Any) -> tuple[Any, float]: ...   # new state, mean daily flux of the year
    def metric(self, state: Any) -> float: ...


@dataclass
class WarningCount:
    message: str
    category: str
    location: str
    count: int


@dataclass
class Outcome:
    executed_years: int
    stopped_early: bool
    final_relative_change: float | None
    last_year_mean_flux: float
    seconds: float
    warnings: list[WarningCount] = field(default_factory=list)


@contextmanager
def captured_warnings(sink: list[WarningCount]):
    """Count every warning raised inside the block (by message, category and location)."""
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        yield
    counts: dict[tuple, int] = {}
    for w in caught:
        key = (str(w.message), w.category.__name__, f"{w.filename}:{w.lineno}")
        counts[key] = counts.get(key, 0) + 1
    for (message, category, location), n in sorted(counts.items()):
        sink.append(WarningCount(message, category, location, n))


def run_convergence(model: YearlyModel, max_years: int, min_years: int, tolerance: float,
                    state: Any = None) -> tuple[Any, Outcome]:
    start = time.perf_counter()
    found: list[WarningCount] = []
    with captured_warnings(found):
        state = model.initial_state() if state is None else state
        previous = model.metric(state)
        rel, flux, executed = None, float("nan"), 0
        for year in range(max_years):
            state, flux = model.run_year(state)
            executed = year + 1
            now = model.metric(state)
            rel = abs(now - previous) / max(now, 1e-9)
            if rel < tolerance and year >= min_years:
                break
            previous = now
    return state, Outcome(executed, executed < max_years, rel, flux, time.perf_counter() - start, found)


def run_fixed_duration(model: YearlyModel, years: int, state: Any = None) -> tuple[Any, Outcome]:
    start = time.perf_counter()
    found: list[WarningCount] = []
    with captured_warnings(found):
        state = model.initial_state() if state is None else state
        previous = model.metric(state)
        rel, flux = None, float("nan")
        for _ in range(years):
            state, flux = model.run_year(state)
            now = model.metric(state)
            rel = abs(now - previous) / max(now, 1e-9)
            previous = now
    return state, Outcome(years, False, rel, flux, time.perf_counter() - start, found)


def run_method(model: YearlyModel, method) -> tuple[Any, Outcome]:
    """Run the initialisation ``method`` of an experiment specification (convergence or fixed)."""
    if method.method == "convergence":
        return run_convergence(model, method.max_years, method.min_years, method.tolerance)
    if method.method == "fixed_duration":
        return run_fixed_duration(model, method.years)
    raise ValueError(f"method '{method.method}' is not run by the engine (checkpoints are loaded)")
