import numpy as np
import pandas as pd
import pytest

from tessera_aei.mappings import DAYS_PER_YEAR, _spread, gap_fill


def series(values, start="2000-01-01"):
    dates = pd.Series(pd.date_range(start, periods=len(values), freq="D"))
    return pd.Series(values, dtype=float), dates


def test_short_gap_linear():
    s, d = series([0, np.nan, np.nan, 3, 4])
    assert gap_fill(s, d, limit_days=14).tolist() == [0, 1, 2, 3, 4]


def test_long_gap_filled_14_days_into_each_end_then_fallback():
    values = [0.0] + [np.nan] * 40 + [41.0]
    s, d = series(values)
    fallback = pd.Series(np.arange(42, dtype=float) + 100.0)       # median offset to s: -100
    filled = gap_fill(s, d, limit_days=14, fallback=fallback)
    assert filled[1] == pytest.approx(1.0) and filled[14] == pytest.approx(14.0)   # interpolated
    assert filled[27] == pytest.approx(27.0) and filled[40] == pytest.approx(40.0)  # interpolated
    assert filled[20] == pytest.approx(20.0)            # middle: fallback 120 + offset (-100)


def test_climatology_then_mean():
    dates = pd.Series(pd.date_range("2000-01-01", "2001-12-31", freq="D"))
    values = pd.Series(np.where(dates.dt.year == 2000, 5.0, np.nan))
    values[dates.dt.dayofyear == 10] = np.nan                       # day 10 missing in both years
    filled = gap_fill(values, dates, limit_days=1)
    assert filled[dates.dt.year == 2001].iloc[0] == 5.0              # from climatology
    assert not filled.isna().any()


def test_spread_conserves_annual_budget_over_full_years():
    dates = pd.date_range("2001-01-01", "2004-12-31", freq="D")
    fractions = np.array([0, 0, 0, 0, .05, .15, .25, .25, .2, .07, .03, 0])
    daily = _spread(120.0, lambda d: fractions[d.month - 1], dates)
    assert daily.mean() * DAYS_PER_YEAR == pytest.approx(120.0)
    assert daily[dates.month == 1].max() == 0.0


def test_spread_rescales_over_incomplete_final_year():
    """I-020: with extra low-input months the rescaling raises the values."""
    fractions = np.array([0, 0, 0, 0, .05, .15, .25, .25, .2, .07, .03, 0])
    full = _spread(100.0, lambda d: fractions[d.month - 1], pd.date_range("2001-01-01", "2004-12-31"))
    partial = _spread(100.0, lambda d: fractions[d.month - 1], pd.date_range("2001-01-01", "2005-04-30"))
    assert partial.max() > full.max()
