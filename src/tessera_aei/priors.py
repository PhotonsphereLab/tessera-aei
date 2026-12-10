"""Prior sets: versioned prior distributions of model parameters, for calibration.

A prior set belongs to one implementation and gives, per parameter (named as in the
implementation's parameterisations), an independent Gaussian prior truncated to admissible
bounds: mean, standard deviation, lower and upper bound (manuscript §2.3; Tarantola 2005).
``native_name`` is the name the model's own tools use (for comparison with them).
"""

from __future__ import annotations

import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from tessera_aei import identity
from tessera_aei.specification import Identifier, Name


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Prior(_Frozen):
    mean: float
    sd: float = Field(gt=0)
    lower: float
    upper: float
    unit: str = ""
    native_name: str = ""
    notes: str = ""

    @model_validator(mode="after")
    def _bounds(self):
        if not self.lower < self.upper:
            raise ValueError("lower bound must be below the upper bound")
        return self

    def log_density(self, value: float, scale: float = 1.0) -> float:
        """Unnormalised log density: -1/2 ((x - mean) / (sd * scale))^2 inside the bounds, -inf outside."""
        if not self.lower <= value <= self.upper:
            return -math.inf
        return -0.5 * ((value - self.mean) / (self.sd * scale)) ** 2


class PriorSet(_Frozen):
    id: Identifier
    version: int = Field(ge=1)
    implementation: Name
    distribution: Literal["truncated_normal"] = "truncated_normal"
    description: str = ""
    source: str
    parameters: dict[str, Prior] = Field(min_length=1)

    def digest(self) -> str:
        return identity.digest(self)
