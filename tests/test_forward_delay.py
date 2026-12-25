"""Forward-only surface delay of aboveground litter (adapters.orchimic.forward_delay), on synthetic litter."""

import numpy as np
import pandas as pd
import pytest

from tessera_aei import transfers
from tessera_aei.adapters.orchimic import forward_delay

KERNEL = np.array([0.0, 0.2, 0.5, 0.3])
DAYS = pd.date_range("2000-01-01", "2006-12-31")


def litter(seed=1):
    return np.random.default_rng(seed).uniform(0, 1, len(DAYS)) * (1 + np.sin(DAYS.dayofyear.to_numpy() / 58.0))


def test_steady_litter_arrives_unchanged_from_the_first_day():
    got, start, end = forward_delay(KERNEL, np.full(len(DAYS), 2.0), DAYS, 3)
    np.testing.assert_allclose(got, 2.0, rtol=1e-12)
    assert start == pytest.approx(end) and start == pytest.approx(2.0 * (KERNEL * np.arange(4)).sum())


def test_each_day_is_the_kernel_sum_of_the_days_before():
    x = litter()
    got, _, _ = forward_delay(KERNEL, x, DAYS, 3)
    assert got[1000] == pytest.approx(0.2 * x[999] + 0.5 * x[998] + 0.3 * x[997])


def test_conservation():
    x = litter()
    got, start, end = forward_delay(KERNEL, x, DAYS, 3)
    assert got.sum() == pytest.approx(x.sum() + start - end, rel=1e-12)
    r = transfers.soil_receipt({"soil": {"aboveground": x}}, {"soil": got}, np.ones(len(x), dtype=bool),
                               {"soil": {"start": start, "end": end}})["soil"]
    assert abs(r["relative_residual"]) < 1e-12 and r["on_surface_end_g_m2"] == end


def test_later_litter_never_changes_earlier_days():
    x = litter()
    event = DAYS.get_loc(pd.Timestamp("2005-03-01"))
    y = x.copy()
    y[event:] += 50.0
    a, b = forward_delay(KERNEL, x, DAYS, 3)[0], forward_delay(KERNEL, y, DAYS, 3)[0]
    assert np.array_equal(a[:event], b[:event]) and b[event + 1] > a[event + 1]


def test_history_is_the_mean_calendar_year_of_the_first_complete_years():
    x = np.zeros(len(DAYS))
    x[(DAYS.month == 12) & (DAYS.day == 31) & (DAYS.year == 2001)] = 4.0        # one of two history years
    got, _, _ = forward_delay(KERNEL, x, DAYS, 2)
    np.testing.assert_allclose(got[:4], [0.4, 1.0, 0.6, 0.0], atol=1e-15)   # as 2.0 shed on 1999-12-31


def test_history_needs_complete_years():
    x = litter()
    with pytest.raises(ValueError, match="fewer than 8 complete"):
        forward_delay(KERNEL, x, DAYS, 8)
    with pytest.raises(ValueError, match="whole number"):
        forward_delay(KERNEL, x, DAYS, 2.5)
    with pytest.raises(ValueError, match="fewer than 6 complete"):             # a period that starts in March loses its first year
        forward_delay(KERNEL, x[60:], DAYS[60:].delete(slice(-1, None)), 6)
