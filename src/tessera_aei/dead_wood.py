"""Dead wood on and in the soil: one pool per material, first-order decay.

Belongs to the soil role. It is kept apart from the soil model, whose litter has another quality (its own C:N) and which has no
wood. All carbon lost is counted as CO2 of wood decomposers; fragments that enter the soil are not separated.
"""

from __future__ import annotations

import numpy as np

from tessera_aei.mappings import DAYS_PER_YEAR


def first_order(added: np.ndarray, rate_per_day: float) -> tuple[np.ndarray, np.ndarray]:
    """(amount left at the end of each day, amount lost per day) of a pool that starts empty, receives ``added`` at the start
    of each day and loses the share 1 - exp(-rate) per day."""
    kept = np.exp(-rate_per_day)
    stock, lost, now = np.zeros(len(added)), np.zeros(len(added)), 0.0
    for i, a in enumerate(added):
        before = now + a
        now = before * kept
        stock[i], lost[i] = now, before - now
    return stock, lost


def decay(added: dict[str, np.ndarray], rates: dict[str, dict[str, float]]) -> dict[str, dict[str, np.ndarray]]:
    """Per material: ``stock`` [g C m-2], ``release`` [g C m-2 d-1] and the release with the lowest and highest rate.
    ``added``: g C m-2 d-1; ``rates``: {material: {k, low, high}} in yr-1."""
    out = {}
    for name, series in added.items():
        r = rates[name]
        stock, release = first_order(series, r["k"] / DAYS_PER_YEAR)
        out[name] = {"added": series, "stock": stock, "release": release,
                     "release_low": first_order(series, r["low"] / DAYS_PER_YEAR)[1],
                     "release_high": first_order(series, r["high"] / DAYS_PER_YEAR)[1]}
    return out
