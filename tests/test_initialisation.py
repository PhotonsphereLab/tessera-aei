"""Initialisation engine: method semantics with a small synthetic model."""

import warnings

import numpy as np
import pytest

from tessera_aei import initialisation
from tessera_aei.specification import Convergence, FixedDuration


class Relax:
    """x -> x + rate * (target - x) per year; metric x; flux = year count. Optional warning."""

    def __init__(self, x0=0.0, target=100.0, rate=0.5, warn=False):
        self.x0, self.target, self.rate, self.warn, self.years = x0, target, rate, warn, 0

    def initial_state(self):
        return self.x0

    def run_year(self, x):
        self.years += 1
        if self.warn:
            warnings.warn("synthetic", RuntimeWarning)
        return x + self.rate * (self.target - x), float(self.years)

    def metric(self, x):
        return x


def years_to_converge(tol, x0=0.0, target=100.0, rate=0.5, min_years=0):
    x, prev = x0, x0
    for year in range(10_000):
        x = x + rate * (target - x)
        if abs(x - prev) / max(x, 1e-9) < tol and year >= min_years:
            return year + 1
        prev = x


def test_fixed_duration_runs_exactly_n_years():
    model = Relax()
    state, out = initialisation.run_fixed_duration(model, 7)
    assert model.years == out.executed_years == 7
    assert not out.stopped_early
    assert state == pytest.approx(100 * (1 - 0.5 ** 7))
    assert out.last_year_mean_flux == 7.0


def test_fixed_duration_ignores_convergence():
    model = Relax(x0=100.0)                       # already at equilibrium
    _, out = initialisation.run_fixed_duration(model, 5)
    assert out.executed_years == 5 and out.final_relative_change == 0.0


@pytest.mark.parametrize("tol", [1e-2, 1e-4, 1e-8])
def test_convergence_stops_at_the_right_year(tol):
    model = Relax()
    _, out = initialisation.run_convergence(model, max_years=1000, min_years=0, tolerance=tol)
    assert out.executed_years == model.years == years_to_converge(tol)
    assert out.stopped_early and out.final_relative_change < tol


def test_convergence_never_stops_before_min_years():
    model = Relax(x0=100.0)                       # converged from the first year
    _, out = initialisation.run_convergence(model, max_years=100, min_years=20, tolerance=1e-6)
    assert out.executed_years == 21               # year index 20 is the first allowed stop


def test_convergence_respects_max_years():
    model = Relax(rate=1e-4)
    _, out = initialisation.run_convergence(model, max_years=30, min_years=0, tolerance=1e-12)
    assert out.executed_years == model.years == 30 and not out.stopped_early


def test_run_method_dispatch():
    _, out = initialisation.run_method(Relax(), FixedDuration(method="fixed_duration", years=3))
    assert out.executed_years == 3
    conv = Convergence(method="convergence", max_years=50, min_years=2, tolerance=1e-3)
    _, out = initialisation.run_method(Relax(), conv)
    assert out.executed_years == years_to_converge(1e-3, min_years=2)


def test_warnings_are_counted_not_lost():
    _, out = initialisation.run_fixed_duration(Relax(warn=True), 4)
    assert [(w.message, w.category, w.count) for w in out.warnings] == [("synthetic", "RuntimeWarning", 4)]


def test_numpy_warnings_are_captured():
    class Divides(Relax):
        def run_year(self, x):
            with np.errstate(invalid="warn"):
                np.float64(0.0) / np.float64(0.0)
            return super().run_year(x)

    _, out = initialisation.run_fixed_duration(Divides(), 2)
    assert sum(w.count for w in out.warnings) == 2
