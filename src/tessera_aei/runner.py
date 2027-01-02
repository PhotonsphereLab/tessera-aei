"""Running an experiment: resolve, initialise, simulate, write outputs and records.

Folder layout (``runs``)::

    checkpoints/                                   spin-up states, shared, keyed by identity
    <experiment id>/<resolved digest, 12>/
        resolved-experiment.json
        <start time, UTC>/execution-record.json          (the run id is in the record)
        <start time, UTC>/outputs/<quantity>__<aggregation>__<compartments|profile>.csv / .json

The run folder is named by its start time only (the parent already carries the digest), which
keeps paths short (Windows' 260-character limit).

A new run never overwrites an earlier one. A failed run still writes its Execution Record.
"""

from __future__ import annotations

import traceback
from datetime import date as Date
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from tessera_aei import (__version__, adapters, continuation, evaluation, identity, inputs, management, outputs,
                         provenance, records, transfers)
from tessera_aei.catalogue import Catalogue
from tessera_aei.registry import Registry, default_registry
from tessera_aei.resolve import ResolutionError, resolve
from tessera_aei.specification import ExperimentSpecification

CHECKPOINTS = "checkpoints"


def run_experiment(spec: ExperimentSpecification, catalogue: Catalogue, model_dirs: dict[str, Path],
                   runs: Path, registry: Registry | None = None,
                   allow_uncommitted: bool = False, save_states: list[Date] = (),
                   continue_from: Path | None = None) -> tuple[Path, records.ExecutionRecord]:
    """Run ``spec``; returns the run folder and its Execution Record. Raises ResolutionError when
    the experiment cannot be resolved (nothing is written then).

    ``save_states``: days at whose start the complete state and the days so far are saved
    (``<run>/states/<date>.npz``). ``continue_from``: such a saved state; the run then continues
    from it instead of initialising (same Resolved Experiment and inputs required)."""
    registry = registry or default_registry()
    resolved = resolve(spec, catalogue, model_dirs, registry, allow_uncommitted)
    digest = resolved.digest()
    start, saved_meta = None, None
    if save_states or continue_from is not None:
        refused = [n for n, use in spec.implementations.items()
                   if "continuation" in registry.implementations[use.implementation].not_supported]
        if refused:
            raise ResolutionError([f"{n}: saving and continuing from a state is not available yet" for n in refused])
    if continue_from is not None:
        start, saved_meta = continuation.load(Path(continue_from))
        if saved_meta["resolved_digest"] != digest:
            raise ResolutionError([f"{Path(continue_from).name} belongs to another resolved experiment "
                                   f"({saved_meta['resolved_digest'][:19]}…, this one {digest[:19]}…); "
                                   "a continuation needs the same experiment"])
    save_days = {}
    for d in save_states:
        day = (d - spec.period.start).days
        first = start.day if start is not None else 0
        if not first < day < spec.period.days():
            raise ResolutionError([f"--save-state {d}: must be a day after "
                                   f"{spec.period.start if start is None else saved_meta['date']} and not after {spec.period.end}"])
        save_days[day] = d
    experiment_dir = Path(runs) / spec.identity.id / digest.removeprefix(identity.DIGEST_PREFIX)[:12]
    resolved_path = experiment_dir / "resolved-experiment.json"
    if resolved_path.is_file():
        earlier = records.read_record(records.ResolvedExperiment, resolved_path)
        if earlier.digest() != digest:
            raise RuntimeError(f"{resolved_path} exists with different content")
    else:
        records.write_record(resolved, resolved_path)

    started = datetime.now(timezone.utc).replace(microsecond=0)
    run_id = records.make_run_id(digest, started)
    run_dir = experiment_dir / f"{started:%Y%m%dT%H%M%SZ}"
    run_dir.mkdir(parents=True, exist_ok=False)
    initialisation, simulation_outcome, files, error = {}, None, {}, None
    saved_files: dict[str, dict[str, str]] = {}
    source_records: dict[str, dict] = {}
    transfer_records: dict[str, dict] = {}
    source_outputs: dict = {}
    managed: management.Managed | None = None

    def keep(path: Path) -> None:
        files[path.relative_to(run_dir).as_posix()] = identity.DIGEST_PREFIX + provenance.sha256_raw(path)

    def save(partial, input_digest):
        d = save_days[partial.day].isoformat()
        path = run_dir / "states" / f"{d}.npz"
        meta = continuation.save(path, partial, d, digest, run_id, input_digest,
                                 {k: v.model_dump(mode="json") for k, v in initialisation.items()})
        saved_files[d] = {"file": path.relative_to(run_dir).as_posix(), "sha256": meta["state_sha256"]}
    try:
        sources = {t.source for t in spec.transfers}
        consumers = [n for n in spec.implementations if n not in sources]
        if len(consumers) != 1:
            raise NotImplementedError("one soil model per run; other implementations must be transfer sources")
        name = consumers[0]
        use = spec.implementations[name]
        adapter = adapters.get(use.implementation)
        model_dir = model_dirs[name]
        states = None
        transferred = None
        for step in spec.workflow:
            if step.kind == "simulate" and step.implementation in sources:
                source = step.implementation
                source_outputs[source], source_records[source] = adapters.get(
                    spec.implementations[source].implementation).run(
                    spec, catalogue, model_dirs[source], source, run_dir / "sources" / source, registry)
                for f in sorted((run_dir / "sources" / source).iterdir()):
                    keep(f)
                continue
            if step.kind == "initialise":
                if start is not None:           # the saved state replaces the initialisation; its
                    for k, v in saved_meta.get("initialisation", {}).items():     # record is inherited
                        initialisation[k] = records.InitialisationOutcome.model_validate(
                            {**v, "inherited_from": v.get("inherited_from") or saved_meta["run_id"]})
                    continue
                states, initialisation[name] = adapter.initialise(
                    spec, catalogue, model_dir, name, registry, checkpoints=Path(runs) / CHECKPOINTS)
            elif step.kind == "simulate":
                if states is None and start is None:
                    raise ValueError("workflow: 'simulate' needs an earlier 'initialise' step")
                if spec.transfers:
                    missing = sorted(sources - set(source_outputs))
                    if missing:
                        raise ValueError(f"workflow: transfer source(s) {missing} must be simulated before '{step.id}'")
                    transferred, details = inputs.transfer_inputs(spec, catalogue, source_outputs)
                    dates = inputs.prepare_dates(spec)
                    for t in spec.transfers:
                        transfer_records[t.id] = transfers.summarise(
                            spec, t, details[t.id], transferred[t.quantity], source_outputs.get(t.source), dates,
                            adapter.litter_c_to_n(spec, catalogue))
                        transfer_records[t.id]["contract"] = transfers.contract(
                            t, details[t.id], registry.quantities, adapter.litter_quality(spec, catalogue),
                            adapter.litter_arrival(spec, name, registry))
                        keep(transfers.write_daily(run_dir / "transfers" / f"{t.id}.csv", details[t.id],
                                                   transferred[t.quantity], dates))
                    plan = management.mapping_of(spec, catalogue)
                    if plan is not None:
                        t = next(t for t in spec.transfers if t.quantity == "litter_carbon_input")
                        managed = management.apply(plan, catalogue, dates, transferred[t.quantity], details[t.id],
                                                   source_outputs[t.source])
                        transferred[t.quantity] = managed.litter
                trajectory = adapter.run_historical(
                    spec, catalogue, model_dir, states, name, registry, keep_states=True,
                    start=start, input_digest=saved_meta["input_digest"] if saved_meta else None,
                    save_days=frozenset(save_days), on_save=save, transferred=transferred)
                for t in spec.transfers:
                    if t.quantity in trajectory.fluxes:
                        days = pd.DatetimeIndex(source_outputs[t.source]["date"])
                        transfer_records[t.id]["soil_receipt"] = transfers.soil_receipt(
                            transferred[t.quantity], trajectory.fluxes[t.quantity], dates.isin(days),
                            trajectory.surface_litter)
                if managed is not None:
                    rh = adapter.extract(spec, catalogue, trajectory, "heterotrophic_respiration")
                    for path in management.write(run_dir / "management", trajectory.dates, managed, np.sum(list(rh.values()), axis=0)):
                        keep(path)
                simulation_outcome = records.SimulationOutcome(
                    days=len(trajectory.dates), seconds=trajectory.seconds,
                    warnings=[records.WarningSummary(**vars(w)) for w in trajectory.warnings],
                    input_transition=adapter.input_transition(spec, catalogue, trajectory, name, registry),
                    model_environment=trajectory.environment or {}, surface_litter=trajectory.surface_litter or {})
                for request in spec.outputs:
                    quantity = registry.quantities.quantities[request.quantity]
                    values = adapter.extract(spec, catalogue, trajectory, request.quantity)
                    daily = outputs.daily_table(spec, request, quantity, values, trajectory.dates)
                    table = outputs.aggregate(daily, quantity, request.aggregation)
                    for path in outputs.write(run_dir / "outputs", request, request.quantity, quantity, table,
                                              {"experiment": spec.identity.id, "resolved_digest": digest,
                                               "run_id": run_id}):
                        files[path.relative_to(run_dir).as_posix()] = identity.DIGEST_PREFIX + provenance.sha256_raw(path)
            elif step.kind == "evaluate":
                for path in evaluation.evaluate_run(spec, catalogue, run_dir, run_dir / "evaluation",
                                                    {"experiment": spec.identity.id, "resolved_digest": digest,
                                                     "run_id": run_id}):
                    files[path.relative_to(run_dir).as_posix()] = identity.DIGEST_PREFIX + provenance.sha256_raw(path)
    except Exception as exc:  # noqa: BLE001 - every failure is recorded
        error = f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=5)}"
    finished = datetime.now(timezone.utc).replace(microsecond=0)
    record = records.ExecutionRecord(
        schema_version="0.1", run_id=run_id, resolved_digest=digest,
        status="failure" if error else "success", started=started, finished=finished,
        environment={"tessera_aei": __version__, "tessera_aei_source": provenance.framework_source(),
                     **provenance.environment_snapshot()},
        initialisation=initialisation, simulation=simulation_outcome,
        warnings=list(resolved.warnings), outputs=files, error=error, saved_states=saved_files,
        sources=source_records, transfers=transfer_records,
        management=None if managed is None else managed.record,
        continued_from=None if saved_meta is None else {
            "run_id": saved_meta["run_id"], "date": saved_meta["date"],
            "checkpoint": Path(continue_from).with_suffix(".npz").name, "state_sha256": saved_meta["state_sha256"]})
    records.write_record(record, run_dir / "execution-record.json")
    return run_dir, record


def evaluate_existing(run_dir: Path, catalogue: Catalogue) -> Path:
    """Evaluate a finished run again (the evaluations of its specification) without rerunning it.

    Checks that the run succeeded, that its output files are unchanged and that the benchmark
    datasets and mappings in ``catalogue`` are those pinned in the Resolved Experiment. Writes
    ``evaluations/<UTC time>/evaluation.json`` (+ paired values) in the run folder; returns it."""
    run_dir = Path(run_dir)
    resolved = records.read_record(records.ResolvedExperiment, run_dir.parent / "resolved-experiment.json")
    record = records.read_record(records.ExecutionRecord, run_dir / "execution-record.json")
    spec = resolved.specification
    problems = []
    if record.resolved_digest != resolved.digest():
        problems.append("execution record does not belong to this resolved experiment")
    if record.status != "success":
        problems.append(f"run status is '{record.status}'")
    if not spec.evaluations and spec.vegetation_evaluation is None:
        problems.append("the specification has no evaluations")
    for rel, digest in record.outputs.items():
        path = run_dir / rel
        if rel.startswith(("outputs/", "sources/")) and (not path.is_file() or
                                           identity.DIGEST_PREFIX + provenance.sha256_raw(path) != digest):
            problems.append(f"output {rel} is missing or changed since the run")
    for e in spec.evaluations:
        d = catalogue.datasets.get(e.benchmark.data)
        if d is None or identity.DIGEST_PREFIX + d.sha256 != resolved.datasets[e.benchmark.data].fingerprint:
            problems.append(f"evaluation {e.id}: dataset {e.benchmark.data} differs from the pinned one")
        else:
            problems += d.fingerprint_problems(catalogue.directory)
        m = catalogue.mappings.get((e.benchmark.mapping.id, e.benchmark.mapping.version))
        pinned = resolved.mappings.get(e.benchmark.mapping.id)
        if m is None or pinned is None or identity.digest(m) != pinned.digest:
            problems.append(f"evaluation {e.id}: mapping {e.benchmark.mapping.id} differs from the pinned one")
    if spec.vegetation_evaluation is not None:
        v = spec.vegetation_evaluation
        for data in sorted({c.benchmark.data for c in v.comparisons}):
            d = catalogue.datasets.get(data)
            if d is None or identity.DIGEST_PREFIX + d.sha256 != resolved.datasets[data].fingerprint:
                problems.append(f"vegetation evaluation: dataset {data} differs from the pinned one")
            else:
                problems += d.fingerprint_problems(catalogue.directory)
        refs = [c.benchmark.mapping for c in v.comparisons] + [t.mapping for t in spec.transfers if t.source == v.source]
        for ref in refs:
            m, pinned = catalogue.mappings.get((ref.id, ref.version)), resolved.mappings.get(ref.id)
            if m is None or pinned is None or identity.digest(m) != pinned.digest:
                problems.append(f"vegetation evaluation: mapping {ref.id} differs from the pinned one")
        if v.management is not None:
            m = catalogue.management.get((v.management.id, v.management.version))
            if m is None or identity.digest(m) != resolved.management.digest:
                problems.append(f"vegetation evaluation: management record {v.management.id} differs from the pinned one")
    if problems:
        raise ValueError("; ".join(problems))
    started = datetime.now(timezone.utc).replace(microsecond=0)
    target = run_dir / "evaluations" / f"{started:%Y%m%dT%H%M%SZ}"
    if target.exists():
        raise FileExistsError(f"{target} exists")
    evaluation.evaluate_run(spec, catalogue, run_dir, target,
                            {"experiment": spec.identity.id, "resolved_digest": record.resolved_digest,
                             "run_id": record.run_id, "evaluated": started.isoformat(),
                             "tessera_aei": __version__, "tessera_aei_source": provenance.framework_source()})
    return target / "evaluation.json"
