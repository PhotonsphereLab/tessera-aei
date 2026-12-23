"""Experiment Specification: the researcher-authored, immutable definition of an experiment.

Schema version 0.1 (Stage A). Validation here covers structure and internal consistency:
every role has an explicit participation mode, every reference points to something defined,
and nothing defined is left unused. Scientific compatibility of quantities, datasets and
parameters is checked later, against the implementation registry and data contracts.
"""

from __future__ import annotations

from datetime import date
from enum import Enum
from pathlib import Path
from typing import Annotated, Any, Literal, Union

import yaml
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_serializer, model_validator

from tessera_aei import identity

SCHEMA_VERSION = "0.1"

Identifier = Annotated[str, Field(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")]
Name = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*$")]


def _non_empty_duration(value: str) -> str:
    if value == "P":
        raise ValueError("duration needs at least one component, e.g. P1D")
    return value


IsoDuration = Annotated[str, Field(pattern=r"^P(\d+Y)?(\d+M)?(\d+W)?(\d+D)?$"), AfterValidator(_non_empty_duration)]


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Identity(_Frozen):
    id: Identifier
    title: str
    description: str = ""
    parent: Identifier | None = None


CompartmentKind = Literal["surface_litter", "humus", "mineral", "humus_and_mineral"]


class Compartment(_Frozen):
    """A soil compartment. Depth is measured downward from the top of the humus layer.

    kind: ``surface_litter`` (litter layer on the soil, reserved), ``humus`` (organic horizon),
    ``mineral`` (mineral horizon), ``humus_and_mineral`` (both combined, single-layer models).
    """

    id: Name
    kind: CompartmentKind
    top_cm: float = Field(ge=0)
    bottom_cm: float

    @model_validator(mode="after")
    def _depth_order(self):
        if self.bottom_cm <= self.top_cm:
            raise ValueError(f"compartment {self.id}: bottom_cm must be greater than top_cm")
        return self


class Location(_Frozen):
    """Geographic position of the site (WGS84 decimal degrees). Used for solar geometry."""

    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    elevation_m: float | None = None


class Domain(_Frozen):
    site: Identifier
    location: Location
    compartments: list[Compartment] = Field(min_length=1)

    @model_validator(mode="after")
    def _compartments_consistent(self):
        ids = [c.id for c in self.compartments]
        if len(ids) != len(set(ids)):
            raise ValueError("compartment ids must be unique")
        ordered = sorted(self.compartments, key=lambda c: c.top_cm)
        for upper, lower in zip(ordered, ordered[1:]):
            if lower.top_cm < upper.bottom_cm:
                raise ValueError(f"compartments {upper.id} and {lower.id} overlap")
        return self


class Period(_Frozen):
    """Simulated period. ``start`` and ``end`` are both included.

    ``timezone`` is a fixed offset from UTC (no daylight saving time), so day boundaries are the
    same all year.
    """

    start: date
    end: date = Field(description="Last simulated day (inclusive).")
    calendar: Literal["gregorian"] = "gregorian"
    timezone: Annotated[str, Field(pattern=r"^UTC([+-](0\d|1[0-4]):[0-5]\d)?$")]
    time_step: IsoDuration
    reporting_step: IsoDuration

    @model_validator(mode="after")
    def _start_not_after_end(self):
        if self.end < self.start:
            raise ValueError("period end must not be before start")
        return self

    def days(self) -> int:
        """Number of simulated days, both ends included."""
        return (self.end - self.start).days + 1


class Mode(str, Enum):
    resolved = "resolved"
    prescribed = "prescribed"
    implicit = "implicit"
    inactive = "inactive"


class MappingRef(_Frozen):
    id: Identifier
    version: int = Field(ge=1)


class RoleAssignment(_Frozen):
    """Participation of one functional role.

    resolved: simulated by ``implementation``; prescribed: supplied by ``data``, prepared by an
    optional ``mapping`` (a versioned procedure that may also use the site record; a mapping
    working from the site record alone needs no data); implicit: represented inside ``host``
    without being exposed; inactive: outside the experiment.
    """

    mode: Mode
    implementation: Name | None = None
    data: list[Identifier] | None = None
    mapping: MappingRef | None = None
    host: Name | None = None

    @model_validator(mode="after")
    def _fields_match_mode(self):
        given = {k for k in ("implementation", "data", "mapping", "host") if getattr(self, k) is not None}
        allowed = {Mode.resolved: {"implementation"}, Mode.prescribed: {"data", "mapping"},
                   Mode.implicit: {"host"}, Mode.inactive: set()}[self.mode]
        if self.mode is Mode.prescribed:
            ok = given and given <= allowed
            expected = "data and/or mapping"
        else:
            ok = given == allowed
            expected = ", ".join(sorted(allowed)) or "no further fields"
        if not ok:
            raise ValueError(f"mode '{self.mode.value}' requires {expected}")
        if self.data is not None and not self.data:
            raise ValueError("prescribed role needs at least one dataset")
        return self


class Roles(_Frozen):
    """All nine functional roles; each must be stated explicitly."""

    atmospheric_forcing: RoleAssignment
    radiation_state: RoleAssignment
    canopy_radiative_transfer: RoleAssignment
    canopy_physiology_exchange: RoleAssignment
    vegetation_dynamics: RoleAssignment
    hydrology: RoleAssignment
    thermal_state: RoleAssignment
    soil_biogeochemistry: RoleAssignment
    management_disturbance: RoleAssignment

    def items(self) -> list[tuple[str, RoleAssignment]]:
        return [(name, getattr(self, name)) for name in type(self).model_fields]


class VersionRequirement(_Frozen):
    repository: str = Field(min_length=1)
    ref: str = Field(min_length=1)


class ImplementationUse(_Frozen):
    """An implementation in the experiment. ``drivers``: datasets the implementation reads itself, in
    its own format and period (e.g. CASSIA's weather), as opposed to inputs of a prescribed role."""

    implementation: Name
    version: VersionRequirement
    configuration: Name
    recipe: dict[str, Any] = Field(default_factory=dict)
    drivers: list[Identifier] = Field(default_factory=list)


class Transfer(_Frozen):
    """A material transfer from one implementation to another (Stage B): the ``quantity`` that
    ``destination`` requires is made by ``mapping`` from the outputs of ``source``, possibly combined
    with prescribed categories from ``data``. The mapping labels the source of every category and
    is the only authority for that quantity (one owner, B-T3)."""

    id: Name
    quantity: Name
    source: Name
    destination: Name
    mapping: MappingRef
    data: list[Identifier] = Field(default_factory=list)


class ParameterisationRef(_Frozen):
    id: Identifier
    version: int = Field(ge=1)


class Dataset(_Frozen):
    id: Identifier
    kind: Literal["forcing", "prescribed_input", "site", "observation"]
    fingerprint: str | None = None


class FixedDuration(_Frozen):
    method: Literal["fixed_duration"]
    years: int = Field(gt=0)
    settings: dict[str, Any] = Field(default_factory=dict)


class Convergence(_Frozen):
    method: Literal["convergence"]
    max_years: int = Field(gt=0)
    min_years: int = Field(ge=0)
    tolerance: float = Field(gt=0)
    settings: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _year_bounds(self):
        if self.min_years > self.max_years:
            raise ValueError("min_years must not exceed max_years")
        return self


class FromCheckpoint(_Frozen):
    method: Literal["checkpoint"]
    checkpoint: str = Field(min_length=1)


Initialisation = Annotated[Union[FixedDuration, Convergence, FromCheckpoint], Field(discriminator="method")]


class WorkflowStep(_Frozen):
    id: Name
    kind: Literal["initialise", "simulate", "evaluate"]
    implementation: Name | None = None

    @model_validator(mode="after")
    def _initialise_names_implementation(self):
        if self.kind == "initialise" and self.implementation is None:
            raise ValueError(f"workflow step {self.id}: 'initialise' needs an implementation")
        return self


class Benchmark(_Frozen):
    """Observations of a quantity: a dataset of the experiment and the mapping that turns it into
    the quantity (e.g. R_h proxy = 0.55 x chamber R_s)."""

    data: Identifier
    mapping: MappingRef


class Evaluation(_Frozen):
    """Comparison of a model output with a benchmark.

    evidence: ``calibration_target`` (the model was fitted to it; not independent) or
    ``held_out`` (not used in calibration). operators: ``monthly_matched``, ``climatology``,
    ``annual_mean``. model_start: first day of the model series used for climatologies and annual
    means (e.g. after an input spin-up interval); default the start of the period.
    """

    id: Name
    quantity: Name
    benchmark: Benchmark
    evidence: Literal["calibration_target", "held_out"]
    operators: list[Literal["monthly_matched", "climatology", "annual_mean"]] = Field(min_length=1)
    model_start: date | None = None


class ManagementRef(_Frozen):
    id: Identifier
    version: int = Field(ge=1)


class VegetationComparison(_Frozen):
    """One comparison of a vegetation output with stand observations (operators: see ``vegetation``).

    evidence: as for ``Evaluation``, or ``setup_data`` (used to set up the run, so agreement is expected).
    setup_years: years of this benchmark used to set up the run; those items are labelled ``setup_data``."""

    id: Name
    quantity: Literal["gross_primary_production", "needle_litter_carbon", "foliage_carbon_stock", "stand_basal_area",
                      "tree_height", "stem_radius"]
    benchmark: Benchmark
    evidence: Literal["calibration_target", "held_out", "setup_data"]
    operator: Literal["interval_yearly", "interval_season", "yearly", "monthly", "snapshot", "increment"]
    setup_years: list[int] = Field(default_factory=list)


class VegetationEvaluation(_Frozen):
    """Evaluation of the vegetation source model's own outputs. ``represents``: what its mean tree stands
    for at the run's stand density (one value per experiment; every benchmark must accept it).
    ``management``: dated events of the stand, to report results before and after them."""

    source: Name
    represents: Literal["pine", "whole_stand"]
    management: ManagementRef | None = None
    model_start: date | None = None
    comparisons: list[VegetationComparison] = Field(min_length=1)


class OutputRequest(_Frozen):
    """A requested output. ``compartments`` omitted = whole profile."""

    quantity: Name
    aggregation: Literal["daily", "monthly", "annual"]
    compartments: list[Name] | None = Field(default=None, min_length=1)


class ExperimentSpecification(_Frozen):
    schema_version: Literal["0.1"]
    identity: Identity
    domain: Domain
    period: Period
    roles: Roles
    implementations: dict[Name, ImplementationUse] = Field(min_length=1)
    parameterisations: dict[Name, ParameterisationRef] = Field(default_factory=dict)
    data: list[Dataset] = Field(default_factory=list)
    initialisation: dict[Name, Initialisation] = Field(default_factory=dict)
    workflow: list[WorkflowStep] = Field(min_length=1)
    outputs: list[OutputRequest] = Field(default_factory=list)
    evaluations: list[Evaluation] = Field(default_factory=list)
    transfers: list[Transfer] = Field(default_factory=list)
    vegetation_evaluation: VegetationEvaluation | None = None

    @model_serializer(mode="wrap")
    def _without_unused_sections(self, handler):
        """Sections added after the first records are left out when unused, so the content identity of
        experiments (and records) without them does not change."""
        out = handler(self)
        if out.get("vegetation_evaluation", ...) is None:
            del out["vegetation_evaluation"]
        return out

    @model_validator(mode="after")
    def _references_consistent(self):
        errors = []
        dataset_ids = [d.id for d in self.data]
        if len(dataset_ids) != len(set(dataset_ids)):
            errors.append("dataset ids must be unique")

        used_implementations, resolved_implementations, used_data = set(), set(), set()
        for role, assignment in self.roles.items():
            if assignment.mode is Mode.resolved:
                used_implementations.add(assignment.implementation)
                resolved_implementations.add(assignment.implementation)
            elif assignment.mode is Mode.implicit:
                used_implementations.add(assignment.host)
            elif assignment.mode is Mode.prescribed:
                used_data.update(assignment.data or ())
                missing = sorted(set(assignment.data or ()) - set(dataset_ids))
                if missing:
                    errors.append(f"role {role}: undefined dataset(s) {missing}")
            name = assignment.implementation or assignment.host
            if name is not None and name not in self.implementations:
                errors.append(f"role {role}: undefined implementation '{name}'")

        unused = sorted(set(self.implementations) - used_implementations)
        if unused:
            errors.append(f"implementation(s) not used by any role: {unused}")
        used_data.update(e.benchmark.data for e in self.evaluations)
        vegetation = self.vegetation_evaluation
        comparisons = [] if vegetation is None else vegetation.comparisons
        used_data.update(c.benchmark.data for c in comparisons)
        for name, use in self.implementations.items():
            used_data.update(use.drivers)
            missing = sorted(set(use.drivers) - set(dataset_ids))
            if missing:
                errors.append(f"implementation {name}: undefined driver dataset(s) {missing}")
        transfer_ids = [t.id for t in self.transfers]
        if len(transfer_ids) != len(set(transfer_ids)):
            errors.append("transfer ids must be unique")
        destinations = [(t.destination, t.quantity) for t in self.transfers]
        if len(destinations) != len(set(destinations)):
            errors.append("each quantity of a destination can have only one transfer (one owner)")
        for t in self.transfers:
            used_data.update(t.data)
            for end in (t.source, t.destination):
                if end not in resolved_implementations:
                    errors.append(f"transfer {t.id}: '{end}' is not a resolved implementation")
            if t.source == t.destination:
                errors.append(f"transfer {t.id}: source and destination are the same")
            missing = sorted(set(t.data) - set(dataset_ids))
            if missing:
                errors.append(f"transfer {t.id}: undefined dataset(s) {missing}")
        unused = sorted(set(dataset_ids) - used_data)
        if unused:
            errors.append(f"dataset(s) not used by any role: {unused}")
        if set(self.parameterisations) != resolved_implementations:
            errors.append("parameterisations must be given for exactly the resolved implementations "
                          f"{sorted(resolved_implementations)}")
        undefined = sorted(set(self.initialisation) - set(self.implementations))
        if undefined:
            errors.append(f"initialisation for undefined implementation(s): {undefined}")

        step_ids = [s.id for s in self.workflow]
        if len(step_ids) != len(set(step_ids)):
            errors.append("workflow step ids must be unique")
        for step in self.workflow:
            if step.implementation is not None and step.implementation not in self.implementations:
                errors.append(f"workflow step {step.id}: undefined implementation '{step.implementation}'")
            if step.kind == "initialise" and step.implementation not in self.initialisation:
                errors.append(f"workflow step {step.id}: no initialisation defined for '{step.implementation}'")

        compartment_ids = {c.id for c in self.domain.compartments}
        requests = [(o.quantity, o.aggregation, tuple(o.compartments or ())) for o in self.outputs]
        if len(requests) != len(set(requests)):
            errors.append("output requests must be unique")
        for o in self.outputs:
            unknown = sorted(set(o.compartments or ()) - compartment_ids)
            if unknown:
                errors.append(f"output {o.quantity}: unknown compartment(s) {unknown}")

        evaluation_ids = [e.id for e in self.evaluations]
        if len(evaluation_ids) != len(set(evaluation_ids)):
            errors.append("evaluation ids must be unique")
        kinds = {d.id: d.kind for d in self.data}
        daily_profile = {o.quantity for o in self.outputs if o.aggregation == "daily" and not o.compartments}
        for e in self.evaluations:
            if e.benchmark.data not in kinds:
                errors.append(f"evaluation {e.id}: undefined dataset '{e.benchmark.data}'")
            elif kinds[e.benchmark.data] != "observation":
                errors.append(f"evaluation {e.id}: dataset '{e.benchmark.data}' is not an observation")
            if e.quantity not in daily_profile:
                errors.append(f"evaluation {e.id}: needs the daily profile output of {e.quantity}")
            if e.model_start is not None and not self.period.start <= e.model_start <= self.period.end:
                errors.append(f"evaluation {e.id}: model_start outside the period")
            if len(e.operators) != len(set(e.operators)):
                errors.append(f"evaluation {e.id}: operators must be unique")
        if vegetation is not None:
            if vegetation.source not in {t.source for t in self.transfers}:
                errors.append(f"vegetation_evaluation: '{vegetation.source}' is not the source of a transfer")
            ids = [c.id for c in comparisons]
            if len(ids) != len(set(ids)):
                errors.append("vegetation_evaluation: comparison ids must be unique")
            for c in comparisons:
                if kinds.get(c.benchmark.data) != "observation":
                    errors.append(f"vegetation comparison {c.id}: '{c.benchmark.data}' is not an observation dataset "
                                  "of the experiment")
        kinds_in_order = [s.kind for s in self.workflow]
        if "evaluate" in kinds_in_order:
            if not self.evaluations and vegetation is None:
                errors.append("workflow: 'evaluate' needs an evaluations section")
            if "simulate" not in kinds_in_order[:kinds_in_order.index("evaluate")]:
                errors.append("workflow: 'evaluate' must come after 'simulate'")

        if errors:
            raise ValueError("; ".join(errors))
        return self

    def digest(self) -> str:
        """Content identity of the specification (independent of YAML layout and comments)."""
        return identity.digest(self)


class _UniqueKeyLoader(yaml.SafeLoader):
    """YAML safe loader that rejects duplicate mapping keys instead of silently keeping the last."""


def _construct_mapping(loader, node, deep=False):
    keys = set()
    for key_node, _ in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in keys:
            raise yaml.constructor.ConstructorError(
                None, None, f"duplicate key '{key}'", key_node.start_mark)
        keys.add(key)
    return loader.construct_mapping(node, deep=deep)


_UniqueKeyLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping)


def parse_yaml(text: str) -> Any:
    return yaml.load(text, Loader=_UniqueKeyLoader)  # noqa: S506 - SafeLoader subclass


def load_specification(path: Path | str) -> ExperimentSpecification:
    """Read and validate an Experiment Specification from a YAML file."""
    return ExperimentSpecification.model_validate(parse_yaml(Path(path).read_text(encoding="utf-8")))
