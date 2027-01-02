"""Scientific compatibility of an Experiment Specification with the implementation registry.

Checks, in addition to the structural validation of the specification itself:
  1. implementation and configuration registered; the time step is supported; the domain
     compartment kinds (top to bottom) match the configuration; the implementation can fulfil
     the role it is given;
  2. recipe options known, applicable to the configuration and with allowed values;
  3. every required quantity has a provider (its role is not inactive, and a resolved provider
     really provides the quantity);
  4. every state has exactly one owner;
  5. every requested output is provided, at the requested spatial support;
  6. every stateful implementation has a supported initialisation.

Warnings (``warnings``) report experimental settings: allowed values that differ from the
validated setting of an option.
"""

from __future__ import annotations

from typing import Any

from tessera_aei.registry import Registry, default_registry
from tessera_aei.specification import ExperimentSpecification, Mode
from tessera_aei.vegetation import STAND_QUANTITIES


class CompatibilityError(ValueError):
    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("; ".join(problems))


def _resolved(spec: ExperimentSpecification) -> dict[str, str]:
    """Role -> implementation name for resolved roles."""
    return {role: a.implementation for role, a in spec.roles.items() if a.mode is Mode.resolved}


def problems(spec: ExperimentSpecification, registry: Registry | None = None) -> list[str]:
    """All compatibility problems of ``spec``; empty if compatible."""
    registry = registry or default_registry()
    out: list[str] = []
    resolved_roles = _resolved(spec)
    known = {}

    # 1. implementations, configurations, roles
    for name, use in spec.implementations.items():
        impl = registry.implementations.get(use.implementation)
        if impl is None:
            out.append(f"{name}: implementation '{use.implementation}' is not registered")
            continue
        config = impl.configurations.get(use.configuration)
        if config is None:
            out.append(f"{name}: configuration '{use.configuration}' not available "
                       f"(registered: {sorted(impl.configurations)})")
            continue
        known[name] = (impl, use, config)
        if spec.period.time_step not in impl.time_steps:
            out.append(f"{name}: time step {spec.period.time_step} not supported "
                       f"(supported: {impl.time_steps}; see time_step_assumptions in the registry)")
        kinds = [c.kind for c in sorted(spec.domain.compartments, key=lambda c: c.top_cm)]
        if config.compartments and kinds != list(config.compartments):
            out.append(f"{name}: configuration '{use.configuration}' needs compartments "
                       f"{list(config.compartments)} (top to bottom), the domain has {kinds}")
    for role, name in resolved_roles.items():
        if name in known and role not in known[name][0].roles:
            out.append(f"{name}: cannot resolve role '{role}' (roles: {known[name][0].roles})")

    # 2. recipe
    for name, (impl, use, _) in known.items():
        for option, value in use.recipe.items():
            spec_option = impl.recipe.get(option)
            if spec_option is None:
                out.append(f"{name}: unknown recipe option '{option}'")
            elif not spec_option.applies_to(use.configuration):
                out.append(f"{name}: recipe option '{option}' not available for '{use.configuration}'")
            else:
                out += [f"{name}: recipe {option}: {p}" for p in spec_option.problems(value)]

    # 3. requirements (a resolved provider supplies a quantity itself, or through a transfer whose
    #    mapping makes it from the provider's outputs; the mapping is checked against the catalogue)
    transfers = {(t.destination, t.quantity): t for t in spec.transfers}
    for name, (impl, use, _) in known.items():
        for req in impl.requires:
            assignment = getattr(spec.roles, req.role)
            if assignment.mode is Mode.inactive:
                out.append(f"{name} requires {req.quantity} from {req.role}, which is inactive")
            elif assignment.mode is Mode.resolved and assignment.implementation in known:
                _, _, provider_config = known[assignment.implementation]
                transfer = transfers.get((name, req.quantity))
                if transfer is not None:
                    if transfer.source != assignment.implementation:
                        out.append(f"transfer {transfer.id}: source '{transfer.source}' is not the implementation "
                                   f"resolving {req.role} ('{assignment.implementation}')")
                elif req.quantity not in provider_config.provides:
                    out.append(f"{name} requires {req.quantity} from {req.role}, but "
                               f"'{assignment.implementation}' does not provide it (and no transfer makes it)")
    for t in spec.transfers:
        if t.destination in known and not any(r.quantity == t.quantity for r in known[t.destination][0].requires):
            out.append(f"transfer {t.id}: '{t.destination}' does not require {t.quantity}")
        if t.destination in known and "transfers" in known[t.destination][0].not_supported:
            out.append(f"transfer {t.id}: '{t.destination}' cannot take inputs from another model yet")

    # 4. single ownership of states
    owners: dict[str, list[str]] = {}
    for name, (impl, _, _) in known.items():
        if name in resolved_roles.values():
            for state in impl.states:
                owners.setdefault(state, []).append(name)
    out += [f"state '{s}' has more than one owner: {o}" for s, o in sorted(owners.items()) if len(o) > 1]

    # 5. outputs
    provided = {q for name, (_, _, c) in known.items() if name in resolved_roles.values() for q in c.provides}
    for request in spec.outputs:
        quantity = registry.quantities.quantities.get(request.quantity)
        if quantity is None:
            out.append(f"output '{request.quantity}' is not a known quantity")
            continue
        if request.quantity not in provided:
            out.append(f"output '{request.quantity}' is not provided by any resolved implementation")
        if request.compartments and "compartment" not in quantity.space_support:
            out.append(f"output '{request.quantity}' cannot be given per compartment")
        if not request.compartments and "compartment" in quantity.space_support \
                and "profile" not in quantity.space_support:
            out.append(f"output '{request.quantity}' must name its compartment(s)")

    # 5b. the vegetation evaluation reads the source model's own outputs
    if spec.vegetation_evaluation is not None and spec.vegetation_evaluation.source in known:
        name = spec.vegetation_evaluation.source
        for c in spec.vegetation_evaluation.comparisons:
            needed = STAND_QUANTITIES[c.quantity][0]
            if needed not in known[name][2].provides:
                out.append(f"vegetation comparison {c.id}: '{name}' does not provide {needed}")

    # 6. initialisation
    for name, (impl, _, _) in known.items():
        if name not in resolved_roles.values() or not impl.states:
            continue
        init = spec.initialisation.get(name)
        if init is None:
            out.append(f"{name} has states and needs an initialisation")
            continue
        if init.method not in impl.initialisation.methods:
            out.append(f"{name}: initialisation method '{init.method}' not supported "
                       f"(supported: {impl.initialisation.methods})")
        for key, value in getattr(init, "settings", {}).items():
            setting = impl.initialisation.settings.get(key)
            if setting is None:
                out.append(f"{name}: unknown initialisation setting '{key}'")
            else:
                out += [f"{name}: initialisation {key}: {p}" for p in setting.problems(value)]
    return out


def warnings(spec: ExperimentSpecification, registry: Registry | None = None) -> list[str]:
    """Warnings for ``spec``: known issues of the chosen model configurations, and experimental
    settings (valid values that differ from the validated setting).

    Call only for a compatible specification (``problems`` empty).
    """
    registry = registry or default_registry()
    out = []
    for name, use in spec.implementations.items():
        impl = registry.implementations[use.implementation]
        for issue in impl.configurations[use.configuration].known_issues:
            out.append(f"{name}: known issue of {use.implementation} {use.configuration}: {issue}")
        for option, value in use.recipe.items():
            spec_option = impl.recipe[option]
            if not spec_option.is_validated(value):
                out.append(f"{name}: recipe {option} = {value!r} is experimental "
                           f"(validated: {spec_option.default!r})")
        init = spec.initialisation.get(name)
        for key, value in getattr(init, "settings", {}).items():
            setting = impl.initialisation.settings[key]
            if not setting.is_validated(value):
                out.append(f"{name}: initialisation {key} = {value!r} is experimental "
                           f"(validated: {setting.default!r})")
    return out


def native_settings(spec: ExperimentSpecification, registry: Registry | None = None) -> dict[str, dict[str, str]]:
    """Native model switch values per implementation, from the complete recipes."""
    registry = registry or default_registry()
    recipes = full_recipes(spec, registry)
    return {name: registry.implementations[use.implementation].native_settings(use.configuration, recipes[name])
            for name, use in spec.implementations.items()}


def check(spec: ExperimentSpecification, registry: Registry | None = None) -> None:
    """Raise ``CompatibilityError`` listing every problem, if any."""
    found = problems(spec, registry)
    if found:
        raise CompatibilityError(found)


def full_recipes(spec: ExperimentSpecification, registry: Registry | None = None) -> dict[str, dict[str, Any]]:
    """Complete recipe per implementation: given values plus registry defaults."""
    registry = registry or default_registry()
    return {name: registry.implementations[use.implementation].full_recipe(use.configuration, use.recipe)
            for name, use in spec.implementations.items()}


def full_initialisation_settings(spec: ExperimentSpecification,
                                 registry: Registry | None = None) -> dict[str, dict[str, Any]]:
    """Initialisation settings per implementation: given values plus registry defaults."""
    registry = registry or default_registry()
    out = {}
    for name, init in spec.initialisation.items():
        impl = registry.implementations[spec.implementations[name].implementation]
        given = getattr(init, "settings", {})
        out[name] = {k: given.get(k, opt.default) for k, opt in impl.initialisation.settings.items()}
    return out


def state_owners(spec: ExperimentSpecification, registry: Registry | None = None) -> dict[str, str]:
    """State -> owning implementation, for resolved implementations."""
    registry = registry or default_registry()
    resolved = set(_resolved(spec).values())
    return {state: name for name, use in spec.implementations.items() if name in resolved
            for state in registry.implementations[use.implementation].states}
