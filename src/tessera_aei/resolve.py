"""Resolution: an Experiment Specification with everything it leaves open pinned.

The Resolved Experiment records the exact model code (repository, commit, code digest), the
registry, complete recipes and native settings, dataset fingerprints, parameter-set, site-record
and mapping digests, the state owners and the warnings. A model working copy must be at the
commit its ``version.ref`` names and have no uncommitted changes, unless explicitly allowed (then
the record says so: the run is reproducible only from the code digest).
"""

from __future__ import annotations

from pathlib import Path

from tessera_aei import adapters, compatibility, identity, inputs, management, provenance
from tessera_aei.catalogue import Catalogue
from tessera_aei.records import ResolvedExperiment
from tessera_aei.registry import Registry, default_registry
from tessera_aei.specification import ExperimentSpecification


class ResolutionError(ValueError):
    """The specification cannot be resolved; ``problems`` lists why."""

    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


def source_problems(spec: ExperimentSpecification, model_dirs: dict[str, Path],
                    allow_uncommitted: bool = False) -> list[str]:
    out = []
    for name, use in spec.implementations.items():
        directory = model_dirs.get(name)
        if directory is None:
            out.append(f"{name}: no model working copy (none in the dependencies folder, none given with --model {name}=PATH)")
            continue
        state = provenance.git_state(Path(directory))
        if state is None:
            out.append(f"{name}: {directory} is not a git working copy")
            continue
        remote = (state.get("remote") or "").removesuffix(".git").rstrip("/")
        if not remote.endswith("/" + use.version.repository) and remote != use.version.repository:
            out.append(f"{name}: working copy is from '{state.get('remote')}', not {use.version.repository}")
        wanted = provenance.git_commit_of(Path(directory), use.version.ref)
        if wanted is None:
            out.append(f"{name}: version ref '{use.version.ref}' not found in the working copy")
        elif wanted != state["commit"]:
            out.append(f"{name}: working copy is at {state['commit'][:12]}, not at '{use.version.ref}' ({wanted[:12]})")
        if state["dirty"] and not allow_uncommitted:
            out.append(f"{name}: working copy has uncommitted changes (commit them, or use --allow-uncommitted)")
    return out


def resolve(spec: ExperimentSpecification, catalogue: Catalogue, model_dirs: dict[str, Path],
            registry: Registry | None = None, allow_uncommitted: bool = False) -> ResolvedExperiment:
    registry = registry or default_registry()
    found = compatibility.problems(spec, registry)
    if not found:
        found = inputs.problems(spec, catalogue) + source_problems(spec, model_dirs, allow_uncommitted)
    if found:
        raise ResolutionError(found)
    implementations = {}
    for name, use in spec.implementations.items():
        source = adapters.get(use.implementation).source_identity(model_dirs[name])
        implementations[name] = {"repository": use.version.repository, "commit": source["repository_state"]["commit"],
                                 "content_digest": identity.DIGEST_PREFIX + source["code_digest"].removeprefix(identity.DIGEST_PREFIX),
                                 "uncommitted": bool(source["repository_state"]["dirty"])}
    parameterisations = {}
    for name, ref in spec.parameterisations.items():
        p = catalogue.parameterisations[(ref.id, ref.version)]
        parameterisations[name] = {"id": ref.id, "version": ref.version, "digest": p.digest()}
    mappings = {a.mapping.id: {"version": a.mapping.version,
                               "digest": identity.digest(catalogue.mapping(a.mapping.id, a.mapping.version))}
                for _, a in spec.roles.items() if a.mapping is not None}
    for t in spec.transfers:
        m = catalogue.mapping(t.mapping.id, t.mapping.version)
        mappings[t.mapping.id] = {"version": t.mapping.version, "digest": identity.digest(m)}
        if "base_mapping" in m.parameters:
            ref = m.value("base_mapping")
            mappings[ref["id"]] = {"version": int(ref["version"]),
                                   "digest": identity.digest(catalogue.mapping(ref["id"], int(ref["version"])))}
    for e in spec.evaluations:
        m = e.benchmark.mapping
        mappings[m.id] = {"version": m.version, "digest": identity.digest(catalogue.mapping(m.id, m.version))}
    evaluated = None
    if spec.vegetation_evaluation is not None:
        for c in spec.vegetation_evaluation.comparisons:
            m = c.benchmark.mapping
            mappings[m.id] = {"version": m.version, "digest": identity.digest(catalogue.mapping(m.id, m.version))}
        ref = spec.vegetation_evaluation.management
        if ref is not None:
            evaluated = {"id": ref.id, "version": ref.version,
                          "digest": identity.digest(catalogue.management[(ref.id, ref.version)])}
    applied = None
    m = management.mapping_of(spec, catalogue)
    if m is not None:
        r = management.record_of(m, catalogue)
        applied = {"id": r.id, "version": r.version, "digest": identity.digest(r)}
    return ResolvedExperiment.model_validate(dict(
        schema_version="0.1",
        specification=spec,
        spec_digest=spec.digest(),
        registry_digest=registry.digest(),
        implementations=implementations,
        recipes=compatibility.full_recipes(spec, registry),
        initialisation_settings=compatibility.full_initialisation_settings(spec, registry),
        native_settings=compatibility.native_settings(spec, registry),
        warnings=compatibility.warnings(spec, registry),
        datasets={d.id: {"fingerprint": identity.DIGEST_PREFIX + catalogue.datasets[d.id].sha256} for d in spec.data},
        parameterisations=parameterisations,
        site={"id": spec.domain.site, "digest": identity.digest(catalogue.sites[spec.domain.site])},
        mappings=mappings,
        state_owners=compatibility.state_owners(spec, registry),
        management=evaluated,
        applied_management=applied,
    ))
