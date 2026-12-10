"""Parameterisations: complete, versioned parameter sets with the origin of every value.

A parameterisation belongs to one implementation and configuration. It lists every numeric
parameter the model needs (as declared in the registry), each with value (or a formula for a
derived value), unit, time basis, origin and source. Values that differ between compartments
(two-layer) are given per compartment kind; every other value is shared. Time basis:
``per_hour`` = rate per hour (the model multiplies by its step length), ``per_step`` = per model
step (per day for a daily model), ``none`` = not a rate.
"""

from __future__ import annotations

import ast
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from tessera_aei import identity
from tessera_aei.specification import CompartmentKind, Identifier, Name

Origin = Literal[
    "orchimic_default",            # value in the model's default parameter file
    "orchimic_builtin",            # literal in the model code
    "incubation_calibration",      # CN-MFT3 vector, incubation calibration (Huang et al. 2018)
    "literature",                  # fixed at a published value
    "model_developer_runs",        # value the model's developer uses in her own current runs
    "stage_a_fit",                 # deterministic pre-calibration S0a
    "mcmc_best_fit",               # maximum-log-posterior member
    "mcmc_posterior_mean",         # posterior mean of an MCMC chain
    "transferred_posterior_mean",  # posterior mean of another configuration, held fixed
    "soc_anchor_resolve",          # set by the SOC-anchor re-solve after the fixed spin-up
    "derived",                     # computed from other parameters (formula)
]


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Uncertainty(_Frozen):
    """Uncertainty of an estimated value.

    ``posterior``: from an MCMC chain — posterior ``sd`` and the central interval [``lower``, ``upper``]
    at ``level`` (e.g. 0.95 = 2.5-97.5 %). ``solved_range``: a value solved for a target, solved again at
    the edges of the target's uncertainty; [``lower``, ``upper``] is how far the value must move to span
    it (not a posterior interval).
    """

    kind: Literal["posterior", "solved_range"]
    sd: float | None = Field(default=None, ge=0)
    lower: float
    upper: float
    level: float | None = Field(default=None, gt=0, lt=1)
    notes: str = ""

    @model_validator(mode="after")
    def _ordered(self):
        if self.lower > self.upper:
            raise ValueError("uncertainty: lower must not exceed upper")
        if self.kind == "posterior" and self.level is None:
            raise ValueError("uncertainty: a posterior interval needs its level")
        return self


class Parameter(_Frozen):
    value: float | list[float] | None = None
    formula: str | None = None
    unit: str
    basis: Literal["per_hour", "per_step", "none"]
    origin: Origin
    source: str
    description: str = ""
    notes: str = ""
    uncertainty: Uncertainty | None = None

    @model_validator(mode="after")
    def _value_or_formula(self):
        if (self.origin == "derived") != (self.formula is not None):
            raise ValueError("a formula is given exactly when origin is 'derived'")
        if (self.value is None) == (self.formula is None):
            raise ValueError("give either a value or a formula")
        if self.formula is not None:
            _check_formula(self.formula)
        return self


_ALLOWED = (ast.Expression, ast.BinOp, ast.Name, ast.Load, ast.Mult, ast.Div, ast.Add, ast.Sub,
            ast.Constant, ast.UnaryOp, ast.USub)


def _check_formula(formula: str) -> ast.Expression:
    tree = ast.parse(formula, mode="eval")
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED):
            raise ValueError(f"formula '{formula}': only names, numbers and + - * / are allowed")
    return tree


def _evaluate(formula: str, values: dict):
    tree = _check_formula(formula)
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    missing = names - set(values)
    if missing:
        raise ValueError(f"formula '{formula}' uses unknown parameter(s) {sorted(missing)}")
    if isinstance(tree.body, ast.Name):                    # plain reference: copy (also lists)
        return values[tree.body.id]
    return eval(compile(tree, "<formula>", "eval"), {"__builtins__": {}}, dict(values))  # noqa: S307


class Parameterisation(_Frozen):
    id: Identifier
    version: int = Field(ge=1)
    implementation: Name
    configuration: Name
    description: str = ""
    parameters: dict[str, Parameter]
    compartments: dict[CompartmentKind, dict[str, Parameter]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _shared_or_specific(self):
        sets = [set(v) for v in self.compartments.values()]
        if sets and any(s != sets[0] for s in sets):
            raise ValueError("every compartment must give the same compartment-specific parameters")
        both = sorted(set(self.parameters) & (sets[0] if sets else set()))
        if both:
            raise ValueError(f"{both} given both as shared and compartment-specific")
        return self

    def names(self) -> set[str]:
        specific = set(next(iter(self.compartments.values()))) if self.compartments else set()
        return set(self.parameters) | specific

    def entries(self, kind: str | None = None) -> dict[str, Parameter]:
        """Parameter entries in effect for a compartment kind (shared + compartment-specific)."""
        merged = dict(self.parameters)
        if self.compartments:
            if kind not in self.compartments:
                raise KeyError(f"parameterisation {self.id} has no values for compartment kind '{kind}'")
            merged.update(self.compartments[kind])
        return merged

    def resolve(self, kind: str | None = None) -> dict[str, float | list[float]]:
        """Effective values for a compartment kind, derived values computed."""
        entries = self.entries(kind)
        values = {k: e.value for k, e in entries.items() if e.formula is None}
        pending = {k: e.formula for k, e in entries.items() if e.formula is not None}
        while pending:
            ready = {k: f for k, f in pending.items()
                     if {n.id for n in ast.walk(_check_formula(f)) if isinstance(n, ast.Name)} <= set(values)}
            if not ready:
                raise ValueError(f"circular or unresolved formulas: {sorted(pending)}")
            for k, f in ready.items():
                values[k] = _evaluate(f, values)
                del pending[k]
        return values

    def completeness_problems(self, required: list[str]) -> list[str]:
        out = []
        missing = sorted(set(required) - self.names())
        if missing:
            out.append(f"parameterisation {self.id} v{self.version}: missing parameter(s) {missing}")
        unknown = sorted(self.names() - set(required))
        if unknown:
            out.append(f"parameterisation {self.id} v{self.version}: unknown parameter(s) {unknown}")
        return out

    def digest(self) -> str:
        return identity.digest(self)
