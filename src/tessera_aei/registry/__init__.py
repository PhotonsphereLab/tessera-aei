"""Implementation registry and quantity dictionary.

The registry describes what each model does (roles), which structural configurations it has,
what it requires and provides, which states it owns, which time steps it supports, how it can
be initialised and which process options (recipe) it accepts. It is metadata only, stored as
YAML files in this folder.

Every option has a **validated** setting (its default: the configuration used and evaluated in
the model's reference application). Other allowed values are **experimental**: accepted, but
reported as warnings. Each option also records the native model switches it sets, so the
complete native configuration of a run can be derived and checked.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from tessera_aei import identity
from tessera_aei.specification import CompartmentKind, IsoDuration, Name, Roles, parse_yaml

REGISTRY_DIR = Path(__file__).resolve().parent
ROLE_NAMES = tuple(Roles.model_fields)
GitCommit = Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")]


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def _native_text(value: Any) -> str:
    """Native switch value as text (models read their switches as strings)."""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


# ---------------------------------------------------------------- quantities

class Quantity(_Frozen):
    definition: str
    kind: Literal["state", "flux", "material_transfer", "site_property"]
    unit: str
    time_support: Literal["instantaneous", "step_mean"]
    space_support: list[Literal["compartment", "profile", "surface", "interface", "site"]] = Field(min_length=1)
    material: Literal["C", "N"] | None = None
    cf_standard_name: str | None = None


class QuantityDictionary(_Frozen):
    version: int = Field(ge=1)
    quantities: dict[Name, Quantity]


# ---------------------------------------------------------------- options

class OptionField(_Frozen):
    kind: Literal["choice", "number"]
    allowed: list[str] | None = None
    minimum: float | None = None
    maximum: float | None = None
    exclusive_minimum: bool = False
    required: bool = True
    only_with: dict[Name, str] = Field(default_factory=dict)   # needed if, and allowed only if, these fields have these values
    native: str | None = None                  # native switch set by this field

    def problems(self, value: Any) -> list[str]:
        if self.kind == "choice":
            return [] if value in (self.allowed or []) else [f"{value!r} not in {self.allowed}"]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return [f"{value!r} is not a number"]
        if self.minimum is not None and (value <= self.minimum if self.exclusive_minimum else value < self.minimum):
            return [f"{value} must be {'>' if self.exclusive_minimum else '>='} {self.minimum}"]
        if self.maximum is not None and value > self.maximum:
            return [f"{value} must be <= {self.maximum}"]
        return []


class Option(_Frozen):
    """A process option.

    choice: one of ``allowed``; ``native`` is the switch it sets, ``native_values`` maps option
    values to switch values where they differ.
    group: a mapping of ``fields`` (each with its own native switch), or null (switched off) when
    ``nullable``; ``native_on`` / ``native_off`` are extra switch values for on / off.
    ``default`` is the validated setting; any other valid value is experimental.
    """

    kind: Literal["choice", "group"]
    allowed: list[str] | None = None
    fields: dict[Name, OptionField] | None = None
    default: Any = None
    nullable: bool = True
    configurations: list[Name] | None = None   # None = all configurations
    native: str | None = None
    native_values: dict[str, str] = Field(default_factory=dict)
    native_on: dict[str, str] = Field(default_factory=dict)
    native_off: dict[str, str] = Field(default_factory=dict)
    notes: str = ""

    @model_validator(mode="after")
    def _shape(self):
        if self.kind == "choice":
            if not self.allowed or self.default not in self.allowed:
                raise ValueError("choice option needs 'allowed' containing 'default'")
            unknown = set(self.native_values) - set(self.allowed)
            if unknown:
                raise ValueError(f"native_values for unknown values {sorted(unknown)}")
        if self.kind == "group":
            if not self.fields:
                raise ValueError("group option needs 'fields'")
            if self.default is None and not self.nullable:
                raise ValueError("a non-nullable group needs a default")
            if self.default is not None and self.problems(self.default):
                raise ValueError(f"invalid default: {self.problems(self.default)}")
        return self

    def problems(self, value: Any) -> list[str]:
        if self.kind == "choice":
            return [] if value in self.allowed else [f"{value!r} not in {self.allowed}"]
        if value is None:
            return [] if self.nullable else ["cannot be switched off (null) in this model"]
        if not isinstance(value, dict):
            return ["expected a mapping of fields (or null to switch off)"]
        out = [f"unknown field '{k}'" for k in sorted(set(value) - set(self.fields))]
        for name, spec in self.fields.items():
            applies = all(value.get(k) == v for k, v in spec.only_with.items())
            if name in value and not applies:
                out.append(f"field '{name}' is only allowed with " + ", ".join(f"{k}: {v}" for k, v in spec.only_with.items()))
            if name not in value:
                if spec.required if not spec.only_with else applies:
                    out.append(f"missing field '{name}'")
                continue
            out += [f"{name}: {p}" for p in spec.problems(value[name])]
        return out

    def is_validated(self, value: Any) -> bool:
        return value == self.default

    def applies_to(self, configuration: str) -> bool:
        return self.configurations is None or configuration in self.configurations

    def native_switches(self) -> set[str]:
        names = set(self.native_on) | set(self.native_off)
        if self.native:
            names.add(self.native)
        for f in (self.fields or {}).values():
            if f.native:
                names.add(f.native)
        return names

    def native_settings(self, value: Any) -> dict[str, str]:
        """Native switch values for an (already valid) option value."""
        if self.kind == "choice":
            return {self.native: self.native_values.get(value, _native_text(value))} if self.native else {}
        if value is None:
            return dict(self.native_off)
        out = dict(self.native_on)
        for name, field in self.fields.items():
            if field.native and name in value:
                out[field.native] = _native_text(value[name])
        return out


# ---------------------------------------------------------------- implementations

class Configuration(_Frozen):
    native_name: str
    compartments: list[CompartmentKind] = Field(default_factory=list)   # top to bottom; [] = no soil compartments (e.g. a tree model)
    provides: list[Name] = Field(default_factory=list)
    parameters: list[str] = Field(default_factory=list)          # parameters of this configuration only
    known_issues: list[str] = Field(default_factory=list)        # verified defects, reported as warnings


class FixedSetting(_Frozen):
    """A structural setting of the model that experiments cannot change (validated value)."""

    value: Any
    notes: str = ""


class Requirement(_Frozen):
    quantity: Name
    role: Name


class InitialisationSupport(_Frozen):
    methods: list[Literal["fixed_duration", "convergence", "checkpoint"]] = Field(min_length=1)
    settings: dict[Name, Option] = Field(default_factory=dict)


class VerifiedAgainst(_Frozen):
    repository: str = Field(min_length=1)
    commit: GitCommit


class TimeStepAssumption(_Frozen):
    location: str
    assumption: str


class SwitchInventory(_Frozen):
    """Every native switch the model code reads, classified, so none is left to an unnoticed
    internal default."""

    configuration: list[str] = Field(default_factory=list)
    recipe: list[str] = Field(default_factory=list)
    parameters: list[str] = Field(default_factory=list)
    site_derived: list[str] = Field(default_factory=list)
    input_data: list[str] = Field(default_factory=list)
    experimental_only: list[str] = Field(default_factory=list)
    unused: list[str] = Field(default_factory=list)

    def all(self) -> set[str]:
        return {s for group in type(self).model_fields for s in getattr(self, group)}


class Implementation(_Frozen):
    version: int = Field(ge=1)
    implementation: Name
    description: str = ""
    verified_against: VerifiedAgainst
    roles: list[Name] = Field(min_length=1)
    time_steps: list[IsoDuration] = Field(min_length=1)
    time_step_assumptions: list[TimeStepAssumption] = Field(default_factory=list)
    configurations: dict[Name, Configuration] = Field(min_length=1)
    requires: list[Requirement] = Field(default_factory=list)
    states: list[Name] = Field(default_factory=list)
    not_supported: list[Literal["transfers", "continuation", "calibration"]] = Field(default_factory=list)
    initialisation: InitialisationSupport | None = None
    recipe: dict[Name, Option] = Field(default_factory=dict)
    native_switches: SwitchInventory = Field(default_factory=SwitchInventory)
    fixed_settings: dict[str, FixedSetting] = Field(default_factory=dict)
    parameters: list[str] = Field(default_factory=list)          # parameters of every configuration

    @model_validator(mode="after")
    def _consistent(self):
        errors = [f"unknown role '{r}'" for r in self.roles if r not in ROLE_NAMES]
        errors += [f"requirement role '{r.role}' unknown" for r in self.requires if r.role not in ROLE_NAMES]
        for name, option in self.recipe.items():
            for c in option.configurations or ():
                if c not in self.configurations:
                    errors.append(f"recipe option {name}: unknown configuration '{c}'")
        if self.states and self.initialisation is None:
            errors.append("an implementation with states must declare its initialisation methods")
        used = set().union(*(o.native_switches() for o in self.recipe.values())) if self.recipe else set()
        if used != set(self.native_switches.recipe):
            errors.append("recipe options must set exactly the switches listed in native_switches.recipe "
                          f"(missing: {sorted(set(self.native_switches.recipe) - used)}, "
                          f"unlisted: {sorted(used - set(self.native_switches.recipe))})")
        groups = [getattr(self.native_switches, g) for g in type(self.native_switches).model_fields]
        flat = [s for g in groups for s in g]
        if len(flat) != len(set(flat)):
            errors.append("a native switch is listed in more than one class")
        if errors:
            raise ValueError("; ".join(errors))
        return self

    def parameter_names(self, configuration: str) -> list[str]:
        """Every parameter a parameterisation of ``configuration`` must give."""
        return list(self.parameters) + list(self.configurations[configuration].parameters)

    def full_recipe(self, configuration: str, given: dict[str, Any]) -> dict[str, Any]:
        """Recipe with every applicable option: given values, else validated defaults."""
        return {name: given.get(name, option.default)
                for name, option in self.recipe.items() if option.applies_to(configuration)}

    def native_settings(self, configuration: str, recipe: dict[str, Any]) -> dict[str, str]:
        """Native switch values implied by a complete recipe."""
        out = {}
        for name, value in recipe.items():
            out.update(self.recipe[name].native_settings(value))
        return out


class Registry(_Frozen):
    quantities: QuantityDictionary
    implementations: dict[Name, Implementation]

    @model_validator(mode="after")
    def _references_known_quantities(self):
        known = set(self.quantities.quantities)
        errors = []
        for impl in self.implementations.values():
            used = {r.quantity for r in impl.requires}
            for c in impl.configurations.values():
                used.update(c.provides)
            errors += [f"{impl.implementation}: unknown quantity '{q}'" for q in sorted(used - known)]
        if errors:
            raise ValueError("; ".join(errors))
        return self

    def digest(self) -> str:
        return identity.digest(self)


def _read(path: Path) -> dict:
    return parse_yaml(path.read_text(encoding="utf-8"))


def load_registry(directory: Path = REGISTRY_DIR) -> Registry:
    """Load the quantity dictionary and every implementation file in ``directory``."""
    directory = Path(directory)
    implementations = {}
    for path in sorted(directory.glob("*.yaml")):
        if path.name == "quantities.yaml":
            continue
        impl = Implementation.model_validate(_read(path))
        implementations[impl.implementation] = impl
    return Registry(quantities=QuantityDictionary.model_validate(_read(directory / "quantities.yaml")),
                    implementations=implementations)


@lru_cache(maxsize=1)
def default_registry() -> Registry:
    """The registry shipped with the package."""
    return load_registry()
