"""Checks of a specification against the data catalogue, and preparation of prescribed inputs.

``problems`` checks that the site, datasets and mappings named by the specification exist and
agree with it (location, time zone, compartments, fingerprints, coverage), and that every
quantity a resolved model requires from a prescribed role is provided by that role's mapping.
``prepare`` runs the mappings and returns the daily prescribed inputs of the experiment.
"""

from __future__ import annotations

import pandas as pd

from tessera_aei import compatibility, management
from tessera_aei.catalogue import Catalogue
from tessera_aei.mappings import ALGORITHMS, OBSERVATION_ALGORITHMS, TRANSFER_ALGORITHMS, VEGETATION_BENCHMARKS
from tessera_aei.registry import Registry, default_registry
from tessera_aei.specification import ExperimentSpecification, Mode


def _prescribed(spec: ExperimentSpecification):
    return [(role, a) for role, a in spec.roles.items() if a.mode is Mode.prescribed]


def problems(spec: ExperimentSpecification, catalogue: Catalogue,
             registry: Registry | None = None) -> list[str]:
    registry = registry or default_registry()
    out: list[str] = []

    site = catalogue.sites.get(spec.domain.site)
    if site is None:
        out.append(f"site '{spec.domain.site}' is not in the catalogue")
    else:
        if site.location != spec.domain.location:
            out.append(f"domain.location differs from the site record of '{site.id}'")
        if site.timezone != spec.period.timezone:
            out.append(f"period.timezone {spec.period.timezone} differs from the site's {site.timezone}")
        for c in spec.domain.compartments:
            try:
                sc = site.compartment(c.kind)
            except KeyError:
                out.append(f"compartment {c.id}: site '{site.id}' has no '{c.kind}' compartment")
                continue
            if (sc.top_cm, sc.bottom_cm) != (c.top_cm, c.bottom_cm):
                out.append(f"compartment {c.id}: depths {c.top_cm}-{c.bottom_cm} cm differ from the "
                           f"site record ({sc.top_cm}-{sc.bottom_cm} cm)")

    # read by an implementation or by the management: they check the days they need themselves
    drivers = {d for use in spec.implementations.values() for d in use.drivers} | set(spec.roles.management_disturbance.data or ())
    for d in spec.data:
        entry = catalogue.datasets.get(d.id)
        if entry is None:
            out.append(f"dataset '{d.id}' is not in the catalogue")
            continue
        if entry.kind != d.kind:
            out.append(f"dataset '{d.id}': kind '{d.kind}' differs from the catalogue ('{entry.kind}')")
        if entry.timezone != spec.period.timezone:
            out.append(f"dataset '{d.id}': time zone {entry.timezone} differs from the experiment's")
        if entry.kind == "forcing" and entry.frequency == "daily" and d.id not in drivers and \
                (entry.start > spec.period.start or entry.end < spec.period.end):
            out.append(f"dataset '{d.id}' ({entry.start}..{entry.end}) does not cover the period")
        out += entry.fingerprint_problems(catalogue.directory)

    for e in spec.evaluations:
        mapping = catalogue.mappings.get((e.benchmark.mapping.id, e.benchmark.mapping.version))
        if mapping is None:
            out.append(f"evaluation {e.id}: mapping {e.benchmark.mapping.id} v{e.benchmark.mapping.version} "
                       "is not in the catalogue")
            continue
        if mapping.algorithm not in OBSERVATION_ALGORITHMS:
            out.append(f"mapping {mapping.id}: '{mapping.algorithm}' is not an observation algorithm")
        if mapping.datasets != [e.benchmark.data]:
            out.append(f"evaluation {e.id}: mapping {mapping.id} is for dataset(s) {mapping.datasets}")
        if e.quantity not in mapping.provides:
            out.append(f"evaluation {e.id}: mapping {mapping.id} does not provide {e.quantity}")

    v = spec.vegetation_evaluation
    if v is not None:
        if v.management is not None:
            record = catalogue.management.get((v.management.id, v.management.version))
            if record is None:
                out.append(f"management record {v.management.id} v{v.management.version} is not in the catalogue")
            elif record.site != spec.domain.site:
                out.append(f"management record {record.id} is for site '{record.site}'")
        for c in v.comparisons:
            ref = c.benchmark.mapping
            mapping = catalogue.mappings.get((ref.id, ref.version))
            if mapping is None:
                out.append(f"vegetation comparison {c.id}: mapping {ref.id} v{ref.version} is not in the catalogue")
                continue
            if mapping.algorithm not in VEGETATION_BENCHMARKS:
                out.append(f"mapping {mapping.id}: '{mapping.algorithm}' is not a vegetation benchmark algorithm")
                continue
            if mapping.datasets != [c.benchmark.data]:
                out.append(f"vegetation comparison {c.id}: mapping {mapping.id} is for dataset(s) {mapping.datasets}")
            if c.quantity not in mapping.provides:
                out.append(f"vegetation comparison {c.id}: mapping {mapping.id} does not provide {c.quantity}")
            stands_for = mapping.value("represents") if "represents" in mapping.parameters else []
            if v.represents not in stands_for:
                out.append(f"vegetation comparison {c.id}: mapping {mapping.id} stands for {stands_for}, "
                           f"the experiment's tree for '{v.represents}'")
            if c.operator.startswith("interval_") and not {"max_days", "min_per_year"} <= set(mapping.parameters):
                out.append(f"vegetation comparison {c.id}: {c.operator} needs collection intervals "
                           f"(max_days, min_per_year), mapping {mapping.id} has none")

    for role, a in _prescribed(spec):
        if a.mapping is None or role == management.ROLE:
            continue
        mapping = catalogue.mappings.get((a.mapping.id, a.mapping.version))
        if mapping is None:
            out.append(f"role {role}: mapping {a.mapping.id} v{a.mapping.version} is not in the catalogue")
            continue
        if mapping.algorithm not in ALGORITHMS:
            out.append(f"mapping {mapping.id}: unknown algorithm '{mapping.algorithm}'")
        missing = sorted(set(mapping.datasets) - set(a.data or ()))
        if missing:
            out.append(f"role {role}: mapping {mapping.id} needs dataset(s) {missing}")

    if spec.roles.management_disturbance.mode is not Mode.inactive:
        out += management.problems(spec, catalogue, compatibility.full_recipes(spec, registry))

    for t in spec.transfers:
        mapping = catalogue.mappings.get((t.mapping.id, t.mapping.version))
        if mapping is None:
            out.append(f"transfer {t.id}: mapping {t.mapping.id} v{t.mapping.version} is not in the catalogue")
            continue
        if mapping.algorithm not in TRANSFER_ALGORITHMS:
            out.append(f"transfer {t.id}: '{mapping.algorithm}' is not a transfer algorithm")
        if t.quantity not in mapping.provides:
            out.append(f"transfer {t.id}: mapping {mapping.id} does not provide {t.quantity}")
        missing = sorted(set(mapping.datasets) - set(t.data))
        if missing:
            out.append(f"transfer {t.id}: mapping {mapping.id} needs dataset(s) {missing}")
        use = spec.implementations.get(t.source)
        impl = registry.implementations.get(use.implementation) if use else None
        if impl is not None and use.configuration in impl.configurations:
            wanted = []
            if "source_quantity" in mapping.parameters:
                wanted.append(mapping.value("source_quantity"))
            if "source_quantities" in mapping.parameters:
                switches = mapping.value("from_source") if "from_source" in mapping.parameters else {}
                wanted += [q for c, q in mapping.value("source_quantities").items() if switches.get(c, True)]
            for q in wanted:
                if q not in impl.configurations[use.configuration].provides:
                    out.append(f"transfer {t.id}: '{t.source}' does not provide {q}")
        if "base_mapping" in mapping.parameters:
            ref = mapping.value("base_mapping")
            if (ref["id"], int(ref["version"])) not in catalogue.mappings:
                out.append(f"transfer {t.id}: base mapping {ref['id']} v{ref['version']} is not in the catalogue")

    kinds = [c.kind for c in sorted(spec.domain.compartments, key=lambda c: c.top_cm)]
    for name, ref in spec.parameterisations.items():
        use = spec.implementations[name]
        impl = registry.implementations.get(use.implementation)
        p = catalogue.parameterisations.get((ref.id, ref.version))
        if p is None:
            out.append(f"{name}: parameterisation {ref.id} v{ref.version} is not in the catalogue")
            continue
        if (p.implementation, p.configuration) != (use.implementation, use.configuration):
            out.append(f"{name}: parameterisation {ref.id} is for {p.implementation} {p.configuration}, "
                       f"not {use.implementation} {use.configuration}")
            continue
        if impl is not None and use.configuration in impl.configurations:
            out += p.completeness_problems(impl.parameter_names(use.configuration))
        if p.compartments and sorted(p.compartments) != sorted(kinds):
            out.append(f"{name}: parameterisation {ref.id} has values for {sorted(p.compartments)}, "
                       f"the domain has {kinds}")

    for name, use in spec.implementations.items():
        impl = registry.implementations.get(use.implementation)
        if impl is None:
            continue
        for req in impl.requires:
            a = getattr(spec.roles, req.role)
            if a.mode is not Mode.prescribed:
                continue
            mapping = catalogue.mappings.get((a.mapping.id, a.mapping.version)) if a.mapping else None
            if mapping is None or req.quantity not in mapping.provides:
                out.append(f"{name} requires {req.quantity} from {req.role}, but no mapping of that "
                           "role provides it")
    return out


QUANTITY_ROLE = {"soil_temperature": "thermal_state", "soil_volumetric_water_content": "hydrology"}


def prepare(spec: ExperimentSpecification, catalogue: Catalogue, transferred: dict | None = None) -> dict:
    """Daily prescribed inputs: ``{"dates": DatetimeIndex, quantity: {compartment_kind: ...}}``.
    ``transferred``: inputs made by transfer mappings (``transfer_inputs``); they replace the
    prescribed ones of the same quantity (a transfer is the only owner of its quantity)."""
    dates = pd.date_range(spec.period.start, spec.period.end, freq="D")
    kinds = [c.kind for c in sorted(spec.domain.compartments, key=lambda c: c.top_cm)]
    site = catalogue.sites[spec.domain.site]
    out: dict = {"dates": dates}
    done: dict = {}
    for role, a in _prescribed(spec):
        if role == management.ROLE:             # changes the transferred litter (management.apply)
            continue
        if a.mapping is None:
            continue
        key = (a.mapping.id, a.mapping.version)
        if key not in done:
            mapping = catalogue.mapping(*key)
            done[key] = ALGORITHMS[mapping.algorithm](mapping, catalogue, site, dates, kinds)
        # one mapping may make quantities of two roles (soil temperature and moisture); each role gives only its own
        out.update({q: v for q, v in done[key].items() if QUANTITY_ROLE.get(q, role) == role})
    if transferred:
        out.update(transferred)
    return out


def prepare_dates(spec: ExperimentSpecification) -> pd.DatetimeIndex:
    """The days of the experiment period."""
    return pd.date_range(spec.period.start, spec.period.end, freq="D")


def transfer_inputs(spec: ExperimentSpecification, catalogue: Catalogue, sources: dict) -> tuple[dict, dict]:
    """Run the transfer mappings. ``sources``: {implementation name: daily output table (column
    ``date`` + provided quantities)}. Returns (inputs by quantity, details by transfer id)."""
    dates = pd.date_range(spec.period.start, spec.period.end, freq="D")
    kinds = [c.kind for c in sorted(spec.domain.compartments, key=lambda c: c.top_cm)]
    site = catalogue.sites[spec.domain.site]
    made_inputs, details = {}, {}
    for t in spec.transfers:
        mapping = catalogue.mapping(t.mapping.id, t.mapping.version)
        made, details[t.id] = TRANSFER_ALGORITHMS[mapping.algorithm](mapping, catalogue, site, dates, kinds,
                                                                     sources.get(t.source))
        made_inputs[t.quantity] = made[t.quantity]
    return made_inputs, details
