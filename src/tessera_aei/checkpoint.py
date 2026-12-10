"""Checkpoints: model states saved with a complete identity.

A checkpoint is two files in a folder: ``<digest>.npz`` (state arrays, keyed ``<part>/<name>``)
and ``<digest>.json`` (identity and provenance). The digest is that of the identity, i.e. of
everything that determines the state; a checkpoint is only reused when the identity is identical.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from tessera_aei import identity as ident
from tessera_aei.provenance import write_json


def key(identity: dict) -> str:
    return ident.digest(identity).removeprefix(ident.DIGEST_PREFIX)


def save(directory: Path | str, identity: dict, state: dict[str, dict[str, Any]], metadata: dict) -> Path:
    """Save ``state`` ({part: {name: array}}) under the identity; returns the .npz path."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    k = key(identity)
    arrays = {f"{part}/{name}": np.asarray(value) for part, values in state.items() for name, value in values.items()}
    path = directory / f"{k}.npz"
    np.savez(path, **arrays)
    write_json({"identity": identity, "digest": ident.DIGEST_PREFIX + k, "metadata": metadata,
                "state_file": path.name, "state_sha256": _sha256(path)}, directory / f"{k}.json")
    return path


def load(directory: Path | str, identity: dict) -> tuple[dict[str, dict[str, np.ndarray]], dict] | None:
    """State and record for exactly this identity, or None if there is no such checkpoint."""
    found = load_key(directory, key(identity))
    if found is None or found[1]["identity"] != json.loads(ident.canonical_json(identity)):
        return None
    return found


def load_key(directory: Path | str, digest: str) -> tuple[dict[str, dict[str, np.ndarray]], dict] | None:
    """State and record of the checkpoint with this digest (``sha256:...`` or bare hex), or None.
    The caller decides whether its identity fits."""
    directory = Path(directory)
    k = digest.removeprefix(ident.DIGEST_PREFIX)
    record_path, state_path = directory / f"{k}.json", directory / f"{k}.npz"
    if not (record_path.is_file() and state_path.is_file()):
        return None
    record = json.loads(record_path.read_text(encoding="utf-8"))
    if record.get("digest") != ident.DIGEST_PREFIX + k or ident.digest(record["identity"]) != record["digest"]:
        raise ValueError(f"checkpoint {record_path.name}: identity does not match its digest")
    if _sha256(state_path) != record["state_sha256"]:
        raise ValueError(f"checkpoint {state_path.name}: state file changed since it was written")
    state: dict[str, dict[str, np.ndarray]] = {}
    with np.load(state_path, allow_pickle=False) as data:
        for name in data.files:
            part, field = name.split("/", 1)
            state.setdefault(part, {})[field] = data[name]
    return state, record


def _sha256(path: Path) -> str:
    from tessera_aei.provenance import sha256_raw
    return sha256_raw(path)
