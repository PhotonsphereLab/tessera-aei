"""Resolved Experiment and Execution Record (schema version 0.1).

A Resolved Experiment is an Experiment Specification with everything it leaves open pinned:
exact model sources, dataset fingerprints, parameterisation versions and state owners. Its
digest identifies "this science with exactly these inputs". An Execution Record documents one
attempt to run a Resolved Experiment. Both are immutable and written as JSON.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_serializer, model_validator

from tessera_aei import identity
from tessera_aei.specification import ExperimentSpecification, Name

Digest = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
GitCommit = Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")]


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PinnedImplementation(_Frozen):
    repository: str = Field(min_length=1)
    commit: GitCommit
    content_digest: Digest
    uncommitted: bool = False      # True: code differed from the commit; reproducible only from content_digest


class PinnedDataset(_Frozen):
    fingerprint: Digest


class PinnedParameterisation(_Frozen):
    id: str
    version: int = Field(ge=1)
    digest: Digest


class PinnedSite(_Frozen):
    id: str
    digest: Digest


class PinnedMapping(_Frozen):
    version: int = Field(ge=1)
    digest: Digest


class PinnedManagement(_Frozen):
    id: str
    version: int = Field(ge=1)
    digest: Digest


class ResolvedExperiment(_Frozen):
    schema_version: Literal["0.1"]
    specification: ExperimentSpecification
    spec_digest: Digest
    registry_digest: Digest
    implementations: dict[Name, PinnedImplementation]
    recipes: dict[Name, dict[str, Any]]
    initialisation_settings: dict[Name, dict[str, Any]] = Field(default_factory=dict)
    native_settings: dict[Name, dict[str, str]] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    datasets: dict[str, PinnedDataset]
    parameterisations: dict[Name, PinnedParameterisation]
    site: PinnedSite | None = None
    mappings: dict[str, PinnedMapping] = Field(default_factory=dict)   # by mapping id
    state_owners: dict[str, Name] = Field(default_factory=dict)
    management: PinnedManagement | None = None              # record that splits the vegetation evaluation
    applied_management: PinnedManagement | None = None      # record of the simulated management

    @model_serializer(mode="wrap")
    def _without_unused_fields(self, handler):
        """Left out when unused, so records written before this field keep their identity."""
        out = handler(self)
        for name in ("management", "applied_management"):
            if out.get(name, ...) is None:
                del out[name]
        return out

    @model_validator(mode="after")
    def _matches_specification(self):
        spec = self.specification
        errors = []
        if self.spec_digest != spec.digest():
            errors.append("spec_digest does not match the specification")
        if set(self.implementations) != set(spec.implementations):
            errors.append("pinned implementations differ from the specification")
        if set(self.recipes) != set(spec.implementations):
            errors.append("a complete recipe is needed for every implementation")
        if set(self.initialisation_settings) - set(spec.initialisation):
            errors.append("initialisation settings for an implementation without initialisation")
        if set(self.datasets) != {d.id for d in spec.data}:
            errors.append("pinned datasets differ from the specification")
        if set(self.parameterisations) != set(spec.parameterisations):
            errors.append("pinned parameterisations differ from the specification")
        for name, ref in spec.parameterisations.items():
            pinned = self.parameterisations.get(name)
            if pinned is not None and (pinned.id, pinned.version) != (ref.id, ref.version):
                errors.append(f"parameterisation for {name} does not match the specification")
        if self.site is not None and self.site.id != spec.domain.site:
            errors.append("pinned site differs from the specification")
        used = {a.mapping.id: a.mapping.version for _, a in spec.roles.items() if a.mapping is not None}
        used.update({e.benchmark.mapping.id: e.benchmark.mapping.version for e in spec.evaluations})
        used.update({t.mapping.id: t.mapping.version for t in spec.transfers})
        vegetation = spec.vegetation_evaluation
        if vegetation is not None:
            used.update({c.benchmark.mapping.id: c.benchmark.mapping.version for c in vegetation.comparisons})
        wanted = None if vegetation is None or vegetation.management is None else vegetation.management
        if (wanted is None) != (self.management is None) or \
                (wanted is not None and (wanted.id, wanted.version) != (self.management.id, self.management.version)):
            errors.append("pinned management record differs from the specification")
        role = spec.roles.management_disturbance
        if (role.mapping is None) != (self.applied_management is None):
            errors.append("pinned management of the simulation differs from the specification")
        pinned_versions = {k: m.version for k, m in self.mappings.items()}
        # transfer mappings may build on further mappings (their base), pinned as well
        if self.mappings and ({k: pinned_versions.get(k) for k in used} != used or
                              (not spec.transfers and pinned_versions != used)):
            errors.append("pinned mappings differ from the specification")
        unknown_owners = sorted(set(self.state_owners.values()) - set(spec.implementations))
        if unknown_owners:
            errors.append(f"state owners not in the specification: {unknown_owners}")
        if errors:
            raise ValueError("; ".join(errors))
        return self

    def digest(self) -> str:
        return identity.digest(self)


class WarningSummary(_Frozen):
    """A warning raised while running, counted by message, category and code location."""
    message: str
    category: str
    location: str
    count: int = Field(ge=1)


class CompartmentInitialisation(_Frozen):
    """What the initialisation actually did in one compartment."""
    executed_years: int = Field(ge=0)
    stopped_early: bool
    final_relative_change: float | None = None       # of the model's convergence metric, last year
    last_year_mean_flux: float | None = None         # model's spin-up flux (ORCHIMIC: mean daily R_h)
    seconds: float = Field(ge=0)
    warnings: list[WarningSummary] = Field(default_factory=list)


class InitialisationOutcome(_Frozen):
    """Initialisation of one implementation: per-compartment outcome and the checkpoint used."""
    method: Literal["fixed_duration", "convergence", "checkpoint"]
    compartments: dict[str, CompartmentInitialisation] = Field(min_length=1)
    checkpoint: Digest | None = None                 # identity digest of the state checkpoint
    reused_checkpoint: bool = False                  # True: state loaded, spin-up not run
    inherited_from: str | None = None                # run id: initialisation done by that run (continuation)

    @model_validator(mode="after")
    def _checkpoint(self):
        if self.reused_checkpoint and self.checkpoint is None:
            raise ValueError("a reused checkpoint must be identified")
        return self


class SimulationOutcome(_Frozen):
    """What the simulation step did."""
    days: int = Field(ge=0)
    seconds: float = Field(ge=0)
    warnings: list[WarningSummary] = Field(default_factory=list)
    # input level of the initialisation regime vs mean applied in the run, per compartment
    # (e.g. ORCHIMIC litter input, g C m-2 yr-1): the step at the transition is part of the method
    input_transition: dict[str, dict[str, float]] = Field(default_factory=dict)
    # versions of the software the model ran in, if not Python (e.g. R and its packages)
    model_environment: dict[str, str] = Field(default_factory=dict)
    # litter on the surface at the start and end of the run [g C m-2], per compartment, if a surface delay is used
    surface_litter: dict[str, dict[str, float]] = Field(default_factory=dict)


class ExecutionRecord(_Frozen):
    schema_version: Literal["0.1"]
    run_id: str = Field(min_length=1)
    resolved_digest: Digest
    status: Literal["success", "failure"]
    started: datetime
    finished: datetime
    environment: dict[str, Any]
    initialisation: dict[Name, InitialisationOutcome] = Field(default_factory=dict)
    simulation: SimulationOutcome | None = None
    warnings: list[str] = Field(default_factory=list)
    outputs: dict[str, Digest] = Field(default_factory=dict)
    # continuation (A10, D-061): states saved during the run {date: {file, sha256}}, and the saved
    # state this run continued from {run_id, date, checkpoint, state_sha256}
    saved_states: dict[str, dict[str, str]] = Field(default_factory=dict)
    continued_from: dict[str, Any] | None = None
    # Stage B: runs of transfer-source implementations {name: record} (adapter, settings, installed
    # model identity, output digests, console messages) and transfers {id: accounting summary}
    sources: dict[Name, dict[str, Any]] = Field(default_factory=dict)
    transfers: dict[Name, dict[str, Any]] = Field(default_factory=dict)
    # simulated management: events, ledger of removed carbon, dead wood (None without management)
    management: dict[str, Any] | None = None
    error: str | None = None

    @model_validator(mode="after")
    def _consistent(self):
        if self.finished < self.started:
            raise ValueError("finished must not be before started")
        if (self.status == "failure") != (self.error is not None):
            raise ValueError("an error message is given exactly when status is 'failure'")
        return self


def make_run_id(resolved_digest: str, started: datetime) -> str:
    """Readable run identifier: first 12 hex digits of the resolved digest + UTC start time."""
    return f"{resolved_digest.removeprefix(identity.DIGEST_PREFIX)[:12]}-{started:%Y%m%dT%H%M%SZ}"


def write_record(record: BaseModel, path: Path | str) -> None:
    """Write a record as indented JSON with sorted keys and LF line endings."""
    text = json.dumps(record.model_dump(mode="json"), indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def read_record(cls: type[BaseModel], path: Path | str) -> BaseModel:
    return cls.model_validate_json(Path(path).read_text(encoding="utf-8"))
