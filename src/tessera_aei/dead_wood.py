"""Dead wood on and in the soil: one pool per material, first-order decay.

Belongs to the soil role. It is kept apart from the soil model, whose litter has another quality (its own C:N) and which has no
wood. All carbon lost is counted as CO2 of wood decomposers; fragments that enter the soil are not separated.

The rate can follow temperature: a daily factor, 1 on average over a reference period, so the published yearly rate belongs to the mean
climate of that period and warmer years decay faster.
"""

from __future__ import annotations

import numpy as np

from tessera_aei.mappings import DAYS_PER_YEAR


def _chen2000(t: np.ndarray, _) -> np.ndarray:
    """Dead conifer roots, Q10 = 4.31 exp(-0.036 T) with T in degC (Chen et al. 2000, https://doi.org/10.1016/S0378-1127(00)00411-4),
    as a rate: d ln(rate)/dT = ln(Q10)/10, integrated from 0 degC. Fitted at 5-60 degC; colder days are extrapolated."""
    return np.exp((np.log(4.31) * t - 0.018 * t**2) / 10.0)


# rate against temperature [degC], relative; the second argument is the Q10 of the response ``q10``
RESPONSES = {"chen2000": _chen2000, "q10": lambda t, q: q ** (t / 10.0)}


def rate_factor(temperature: np.ndarray, reference: np.ndarray, response: str, q10: float | None = None) -> np.ndarray:
    """Factor of the decay rate per day. ``reference``: daily temperatures of the period over which the factor is 1 on average."""
    f = RESPONSES[response]
    return f(temperature, q10) / f(reference, q10).mean()


def first_order(added: np.ndarray, rate_per_day: float, factor: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    """(amount left at the end of each day, amount lost per day) of a pool that starts empty, receives ``added`` at the start
    of each day and loses the share 1 - exp(-rate) per day. ``factor``: multiplies the rate on each day."""
    kept = np.exp(-rate_per_day)
    if factor is not None:
        kept_on = np.exp(-rate_per_day * factor)
    stock, lost, now = np.zeros(len(added)), np.zeros(len(added)), 0.0
    for i, a in enumerate(added):
        before = now + a
        if factor is not None:
            kept = kept_on[i]
        now = before * kept
        stock[i], lost[i] = now, before - now
    return stock, lost


def decay(added: dict[str, np.ndarray], rates: dict[str, dict[str, float]],
          factors: dict[str, np.ndarray] | None = None) -> dict[str, dict[str, np.ndarray]]:
    """Per material: ``stock`` [g C m-2], ``release`` [g C m-2 d-1] and the release with the lowest and highest rate.
    ``added``: g C m-2 d-1; ``rates``: {material: {k, low, high}} in yr-1; ``factors``: daily factor of the rate per material (none = 1)."""
    out = {}
    for name, series in added.items():
        r = rates[name]
        f = None if factors is None else factors[name]
        stock, release = first_order(series, r["k"] / DAYS_PER_YEAR, f)
        out[name] = {"added": series, "stock": stock, "release": release,
                     "release_low": first_order(series, r["low"] / DAYS_PER_YEAR, f)[1],
                     "release_high": first_order(series, r["high"] / DAYS_PER_YEAR, f)[1]}
        if f is not None:
            out[name]["rate_factor"] = f
    return out
