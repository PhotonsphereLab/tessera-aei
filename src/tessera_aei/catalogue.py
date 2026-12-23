"""Data catalogue: datasets, site records and input-mapping definitions.

A catalogue is a folder of YAML files kept with the research data (not in this package):

    datasets/*.yaml   one file per dataset: file, fingerprint, time axis, columns
    sites/*.yaml      one file per site: location, time zone, compartments with properties
    mappings/*.yaml   one file per mapping version: algorithm and its parameters
    parameterisations/*.yaml   one file per parameterisation version (see parameterisation.py)
    management/*.yaml   one file per management record version: dated events of a stand

File paths in dataset entries are relative to the catalogue folder.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from tessera_aei import provenance
from tessera_aei.parameterisation import Parameterisation
from tessera_aei.priors import PriorSet
from tessera_aei.specification import (CompartmentKind, Identifier, Location, Name, parse_yaml)


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# ---------------------------------------------------------------- datasets

class Column(_Frozen):
    name: str
    unit: str
    description: str
    compartment_kind: CompartmentKind | None = None


class Dataset(_Frozen):
    id: Identifier
    title: str
    kind: Literal["forcing", "prescribed_input", "site", "observation"]
    file: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    format: Literal["csv"] = "csv"
    time_column: str
    frequency: Literal["daily", "monthly", "irregular"]
    timezone: str
    start: date
    end: date
    columns: list[Column] = Field(min_length=1)
    source: str
    notes: str = ""

    def path(self, catalogue_dir: Path) -> Path:
        return (Path(catalogue_dir) / self.file).resolve()

    def fingerprint_problems(self, catalogue_dir: Path) -> list[str]:
        path = self.path(catalogue_dir)
        if not path.is_file():
            return [f"dataset {self.id}: file not found: {path}"]
        if provenance.sha256_lf(path) != self.sha256:
            return [f"dataset {self.id}: file content differs from the catalogue fingerprint"]
        return []

    def read(self, catalogue_dir: Path):
        """The dataset as a pandas DataFrame with the time column parsed."""
        import pandas as pd

        frame = pd.read_csv(self.path(catalogue_dir))
        frame[self.time_column] = pd.to_datetime(frame[self.time_column], errors="coerce")
        return frame


# ---------------------------------------------------------------- sites

class Property(_Frozen):
    value: float
    unit: str
    source: str
    derivation: str = ""


class SiteCompartment(_Frozen):
    kind: CompartmentKind
    top_cm: float
    bottom_cm: float
    properties: dict[Name, Property]


class Site(_Frozen):
    id: Identifier
    name: str
    location: Location
    timezone: str
    compartments: list[SiteCompartment] = Field(min_length=1)
    properties: dict[Name, Property] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _unique_kinds(self):
        kinds = [c.kind for c in self.compartments]
        if len(kinds) != len(set(kinds)):
            raise ValueError("compartment kinds must be unique in a site record")
        return self

    def compartment(self, kind: str) -> SiteCompartment:
        for c in self.compartments:
            if c.kind == kind:
                return c
        raise KeyError(f"site {self.id} has no compartment of kind '{kind}'")


# ---------------------------------------------------------------- mappings

class Parameter(_Frozen):
    value: Any
    source: str


class MappingDefinition(_Frozen):
    id: Identifier
    version: int = Field(ge=1)
    algorithm: Name
    title: str
    provides: list[Name] = Field(min_length=1)
    datasets: list[Identifier] = Field(default_factory=list)
    parameters: dict[Name, Parameter] = Field(default_factory=dict)

    def value(self, name: str) -> Any:
        return self.parameters[name].value


# ---------------------------------------------------------------- management

class ManagementEvent(_Frozen):
    id: Name
    start: date
    end: date
    description: str

    @model_validator(mode="after")
    def _ordered(self):
        if self.end < self.start:
            raise ValueError(f"management event {self.id}: ends before it starts")
        return self


class ManagementRecord(_Frozen):
    """What was done to a stand and when. Used to split evaluations; simulations do not read it."""

    id: Identifier
    version: int = Field(ge=1)
    site: Identifier
    events: list[ManagementEvent] = Field(min_length=1)
    source: str


# ---------------------------------------------------------------- catalogue

class Catalogue(_Frozen):
    directory: Path
    datasets: dict[str, Dataset]
    sites: dict[str, Site]
    mappings: dict[tuple[str, int], MappingDefinition]
    parameterisations: dict[tuple[str, int], Parameterisation]
    priors: dict[tuple[str, int], PriorSet] = {}
    management: dict[tuple[str, int], ManagementRecord] = {}

    model_config = ConfigDict(extra="forbid", frozen=True, arbitrary_types_allowed=True)

    def mapping(self, id: str, version: int) -> MappingDefinition:
        return self.mappings[(id, version)]


def _load_folder(folder: Path, model):
    items = []
    for path in sorted(Path(folder).glob("*.yaml")):
        items.append(model.model_validate(parse_yaml(path.read_text(encoding="utf-8"))))
    return items


def load_catalogue(directory: Path | str) -> Catalogue:
    directory = Path(directory).resolve()
    datasets = {d.id: d for d in _load_folder(directory / "datasets", Dataset)}
    sites = {s.id: s for s in _load_folder(directory / "sites", Site)}
    mappings = {(m.id, m.version): m for m in _load_folder(directory / "mappings", MappingDefinition)}
    parameterisations = {(p.id, p.version): p
                         for p in _load_folder(directory / "parameterisations", Parameterisation)}
    priors = {(p.id, p.version): p for p in _load_folder(directory / "priors", PriorSet)}
    management = {(m.id, m.version): m for m in _load_folder(directory / "management", ManagementRecord)}
    return Catalogue(directory=directory, datasets=datasets, sites=sites, mappings=mappings,
                     parameterisations=parameterisations, priors=priors, management=management)
