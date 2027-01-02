"""Simulation loop: advances a model day by day and collects what it applied.

The loop (which day, in which order, what is kept) belongs to the framework; what one day does
belongs to the model, through its adapter (a ``DailyModel``).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Protocol

import numpy as np
import pandas as pd

from tessera_aei.initialisation import WarningCount, captured_warnings


class DailyModel(Protocol):
    def advance(self, state: Any, day: int) -> tuple[Any, dict[str, dict[str, float]]]:
        """State after day ``day`` (0-based index of the period) and the fluxes applied during
        that day, ``{quantity: {compartment kind: value}}`` in the quantity's registry unit."""
        ...

    def snapshot(self, state: Any) -> dict[str, dict[str, np.ndarray]]:
        """Complete state as ``{compartment kind: {variable: array}}``."""
        ...


@dataclass
class Trajectory:
    dates: pd.DatetimeIndex
    fluxes: dict[str, dict[str, np.ndarray]]                 # {quantity: {kind: daily values}}
    final_state: Any
    states: dict[str, dict[str, np.ndarray]] | None = None   # {kind: {variable: (days, ...)}} if kept
    seconds: float = 0.0
    warnings: list[WarningCount] = field(default_factory=list)
    surface_litter: dict[str, dict[str, float]] | None = None  # {kind: start, end [g C m-2]}, if the model keeps it apart
    environment: dict[str, str] | None = None                # versions of the software a model runs in, if not Python


@dataclass
class Partial:
    """Days ``0 .. day - 1`` already simulated: the state at the start of day ``day``, the fluxes
    (and kept states) of the earlier days and their warnings (continuation, A10)."""
    day: int
    state: Any
    fluxes: dict[str, dict[str, np.ndarray]]
    states: dict[str, dict[str, np.ndarray]] | None = None
    warnings: list[WarningCount] = field(default_factory=list)


def run_daily(model: DailyModel, state: Any, dates: pd.DatetimeIndex, keep_states: bool = False,
              start: Partial | None = None, save_days: set[int] | frozenset = frozenset(),
              on_save=None) -> Trajectory:
    """Advance ``model`` from ``state`` over every day of ``dates``.

    ``start`` continues from a saved point instead (its state replaces ``state``; its earlier days
    are copied into the trajectory). At the start of each day in ``save_days``, ``on_save(partial)``
    receives a ``Partial`` with the complete state and everything simulated so far."""
    begin = time.perf_counter()
    n = len(dates)
    fluxes: dict[str, dict[str, np.ndarray]] = {}
    states: dict[str, dict[str, np.ndarray]] | None = None
    first = 0
    if start is not None:
        if not 0 < start.day < n:
            raise ValueError(f"continuation day {start.day} outside the period (1..{n - 1})")
        first, state = start.day, start.state
        for quantity, values in start.fluxes.items():
            for kind, saved in values.items():
                fluxes.setdefault(quantity, {})[kind] = np.full(n, np.nan)
                fluxes[quantity][kind][:first] = saved[:first]
        if keep_states:
            if start.states is None:
                raise ValueError("the saved point has no kept states; continue without keep_states")
            states = {k: {v: np.empty((n, *a.shape[1:])) for v, a in vs.items()} for k, vs in start.states.items()}
            for k, vs in start.states.items():
                for v, a in vs.items():
                    states[k][v][:first] = a[:first]
    warned = list(start.warnings) if start else []
    bounds = [first] + sorted(d for d in save_days if first < d < n) + [n]
    for seg_start, seg_end in zip(bounds, bounds[1:]):
        if seg_start in save_days and on_save is not None:
            snap = {k: {v: np.array(a, copy=True) for v, a in vs.items()} for k, vs in model.snapshot(state).items()}
            on_save(Partial(seg_start, snap,
                            {q: {k: a[:seg_start].copy() for k, a in vs.items()} for q, vs in fluxes.items()},
                            None if states is None else {k: {v: a[:seg_start].copy() for v, a in vs.items()}
                                                         for k, vs in states.items()},
                            list(warned)))
        found: list[WarningCount] = []
        with captured_warnings(found):
            for day in range(seg_start, seg_end):
                state, applied = model.advance(state, day)
                for quantity, values in applied.items():
                    for kind, value in values.items():
                        fluxes.setdefault(quantity, {}).setdefault(kind, np.full(n, np.nan))[day] = value
                if keep_states:
                    snap = model.snapshot(state)
                    if states is None:
                        states = {k: {v: np.empty((n, *np.shape(a))) for v, a in vs.items()} for k, vs in snap.items()}
                    for k, vs in snap.items():
                        for v, a in vs.items():
                            states[k][v][day] = a
        warned = _merge(warned, found)
    return Trajectory(dates, fluxes, state, states, time.perf_counter() - begin, warned)


def _merge(*lists: list[WarningCount]) -> list[WarningCount]:
    """Warning counts of several stretches of a run, added up per (message, category, location)."""
    total: dict[tuple, int] = {}
    for items in lists:
        for w in items:
            key = (w.message, w.category, w.location)
            total[key] = total.get(key, 0) + w.count
    return [WarningCount(m, c, loc, n) for (m, c, loc), n in sorted(total.items())]
