"""Continuation checkpoints: a run saved at the start of a day, to be continued exactly (A10, D-061).

A continuation checkpoint is two files in the run folder, ``states/<YYYY-MM-DD>.npz`` (arrays) and
``.json`` (what it belongs to):

- the complete model state at the start of that day (``state/<compartment>/<variable>``);
- the cursor: index and date of the first day not yet simulated;
- the days already simulated: applied fluxes (``flux/<quantity>/<compartment>``), kept states
  (``kept/<compartment>/<variable>``) and warning counts;
- the Resolved Experiment digest, the run id, and the digest of the model's daily inputs for the
  whole period (inputs that depend on the whole period, such as ORCHIMIC's rescaled litter delay,
  are therefore checked, not recomputed from the cursor).

A continuation uses the same Resolved Experiment; changing anything at the cursor is a branch
experiment (Stage D).
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from tessera_aei import identity, provenance
from tessera_aei.initialisation import WarningCount
from tessera_aei.simulation import Partial

FORMAT = "tessera-aei/continuation/0.1"


def save(path: Path, partial: Partial, date: str, resolved_digest: str, run_id: str, input_digest: str,
         initialisation: dict | None = None) -> dict:
    """Write ``path`` (.npz) and its .json; returns the json content. ``initialisation``: the
    initialisation records of the run ({implementation: record as JSON}), carried so that a run
    continued from this state has a complete record of how its state was initialised."""
    path.parent.mkdir(parents=True, exist_ok=True)
    arrays = {}
    for kind, values in partial.state.items():
        for name, a in values.items():
            arrays[f"state/{kind}/{name}"] = np.asarray(a)
    for quantity, values in partial.fluxes.items():
        for kind, a in values.items():
            arrays[f"flux/{quantity}/{kind}"] = np.asarray(a)
    for kind, values in (partial.states or {}).items():
        for name, a in values.items():
            arrays[f"kept/{kind}/{name}"] = np.asarray(a)
    np.savez(path, **arrays)
    record = {"format": FORMAT, "date": date, "day": partial.day, "resolved_digest": resolved_digest,
              "run_id": run_id, "input_digest": input_digest, "kept_states": partial.states is not None,
              "warnings": [vars(w) for w in partial.warnings], "initialisation": initialisation or {},
              "state_file": path.name,
              "state_sha256": identity.DIGEST_PREFIX + provenance.sha256_raw(path)}
    provenance.write_json(record, path.with_suffix(".json"))
    return record


def load(path: Path) -> tuple[Partial, dict]:
    """Read a continuation checkpoint (the .npz or its .json); checks that the arrays are unchanged."""
    path = Path(path)
    npz, meta = path.with_suffix(".npz"), path.with_suffix(".json")
    if not (npz.is_file() and meta.is_file()):
        raise FileNotFoundError(f"continuation checkpoint {npz} / {meta.name} not found")
    record = json.loads(meta.read_text(encoding="utf-8"))
    if record.get("format") != FORMAT:
        raise ValueError(f"{meta.name}: not a continuation checkpoint ({record.get('format')})")
    if identity.DIGEST_PREFIX + provenance.sha256_raw(npz) != record["state_sha256"]:
        raise ValueError(f"{npz.name}: changed since it was saved")
    state, fluxes, kept = {}, {}, {}
    with np.load(npz, allow_pickle=False) as data:
        for key in data.files:
            part, rest = key.split("/", 1)
            if part == "state":
                kind, name = rest.split("/", 1)
                state.setdefault(kind, {})[name] = data[key]
            elif part == "flux":
                quantity, kind = rest.rsplit("/", 1)
                fluxes.setdefault(quantity, {})[kind] = data[key]
            else:
                kind, name = rest.split("/", 1)
                kept.setdefault(kind, {})[name] = data[key]
    partial = Partial(record["day"], state, fluxes, kept if record["kept_states"] else None,
                      [WarningCount(**w) for w in record["warnings"]])
    return partial, record


def input_digest(daily: dict) -> str:
    """Digest of daily model inputs ``{compartment: {variable: array}}`` (values, dtype, shape)."""
    import hashlib
    h = hashlib.sha256()
    for kind in sorted(daily):
        for name in sorted(daily[kind]):
            a = np.ascontiguousarray(daily[kind][name])
            h.update(f"{kind}/{name}/{a.dtype.str}/{a.shape}".encode())
            h.update(a.tobytes())
    return identity.DIGEST_PREFIX + h.hexdigest()
