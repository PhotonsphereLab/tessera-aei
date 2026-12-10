"""Adapter for CASSIA (R package, https://github.com/PhotonsphereLab/CASSIA), Stage B.

CASSIA is installed from its own repository at a pinned commit into an R library and run through
``Rscript`` with the driver ``cassia_driver.R`` (shipped with this package). One-way coupling
(D-071): CASSIA runs once over its whole driver period, before the soil model; its daily outputs
feed the transfer mappings.

Environment:
    TESSERA_AEI_R_LIBRARY   R library holding the installed CASSIA (required)
    TESSERA_AEI_RSCRIPT     Rscript executable (default: ``Rscript`` on the PATH)

The installed package must carry the experiment's commit as ``RemoteSha`` in its DESCRIPTION
and ``RemoteRepo`` (the convention of the ``remotes`` package); the driver refuses to run otherwise.
"""

from __future__ import annotations

import csv
import os
import re
import shutil
import subprocess
import time
from collections import Counter
from pathlib import Path

import pandas as pd

from tessera_aei import compatibility, provenance
from tessera_aei.catalogue import Catalogue
from tessera_aei.registry import Registry, default_registry
from tessera_aei.specification import ExperimentSpecification

DRIVER = Path(__file__).resolve().parent / "cassia_driver.R"
CODE_PATHS = ("src", "R", "inst/include", "data", "DESCRIPTION", "NAMESPACE")
OUTPUT_COLUMNS = ("needle_litter_carbon_per_tree", "needle_litter_nitrogen_per_tree",
                  "cone_litter_carbon_per_tree", "root_litter_carbon_per_tree",
                  "mycorrhiza_litter_carbon_per_tree", "symbiont_carbon_per_tree", "leaf_mass",
                  "needle_growth")


def source_identity(model_dir: Path | str) -> dict:
    """Repository state and digest of the tracked model code and package data of a CASSIA working copy."""
    model_dir = Path(model_dir)
    listed = subprocess.run(["git", "-C", str(model_dir), "ls-files", "--", *CODE_PATHS],
                            capture_output=True, text=True, check=True).stdout.splitlines()
    records = [provenance.file_record(model_dir / f, model_dir) for f in sorted(listed)]
    return {"repository_state": provenance.git_state(model_dir), "code_digest": provenance.content_digest(records)}


def rscript() -> str:
    found = os.environ.get("TESSERA_AEI_RSCRIPT") or shutil.which("Rscript")
    if not found:
        raise RuntimeError("Rscript not found: set TESSERA_AEI_RSCRIPT")
    return found


def r_library() -> Path:
    lib = os.environ.get("TESSERA_AEI_R_LIBRARY")
    if not lib or not Path(lib).is_dir():
        raise RuntimeError("set TESSERA_AEI_R_LIBRARY to the R library holding the pinned CASSIA")
    return Path(lib)


def stand_density(spec: ExperimentSpecification, catalogue: Catalogue, name: str) -> int:
    """Stand density (trees ha-1) CASSIA runs with: the ``stand_density`` of the transfer mappings that
    take CASSIA's outputs, so CASSIA's GPP per tree and the per-area conversion use one value (D-076)."""
    values = set()
    for t in spec.transfers:
        if t.source == name:
            mapping = catalogue.mapping(t.mapping.id, t.mapping.version)
            if "stand_density" in mapping.parameters:
                values.add(float(mapping.value("stand_density")))
    if not values:
        raise ValueError(f"{name}: no stand density: CASSIA takes it from the stand_density of the transfer "
                         "mapping that uses its outputs (D-076)")
    if len(values) > 1:
        raise ValueError(f"{name}: transfer mappings give different stand densities {sorted(values)}")
    (value,) = values
    if value <= 0 or value != round(value):
        raise ValueError(f"{name}: stand density must be a positive whole number of trees ha-1, got {value}")
    return int(value)


def settings(spec: ExperimentSpecification, name: str, registry: Registry | None = None,
             catalogue: Catalogue | None = None) -> dict[str, str]:
    """Every CASSIA_cpp argument the framework sets: fixed settings, the recipe's switches and, with a
    catalogue, the stand density ``no_trees`` from the transfer mapping (D-076)."""
    registry = registry or default_registry()
    impl = registry.implementations[spec.implementations[name].implementation]
    out = {k: str(v.value) for k, v in impl.fixed_settings.items()}
    out.update(compatibility.native_settings(spec, registry)[name])
    if catalogue is not None:
        out["no_trees"] = str(stand_density(spec, catalogue, name))
    return out


def site_parameters(spec: ExperimentSpecification, catalogue: Catalogue, name: str) -> dict[str, str]:
    """The parameterisation's site values (set by the driver in column ``site`` of the parameters table)."""
    ref = spec.parameterisations.get(name)
    if ref is None:
        return {}
    p = catalogue.parameterisations[(ref.id, ref.version)]
    return {k: repr(float(v.value)) for k, v in p.parameters.items()}


def _write_kv(path: Path, values: dict[str, str]) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["name", "value"])
        for k, v in values.items():
            writer.writerow([k, v])


def _messages(text: str) -> dict[str, int]:
    """CASSIA's console messages, counted by kind (numbers removed), most frequent first."""
    kinds = Counter()
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        kinds[re.sub(r"-?\d+(\.\d+)?(e-?\d+)?", "#", line)[:120]] += 1
    return dict(kinds.most_common(20))


def run(spec: ExperimentSpecification, catalogue: Catalogue, model_dir: Path | str, name: str,
        work_dir: Path | str, registry: Registry | None = None) -> tuple[pd.DataFrame, dict]:
    """Run CASSIA over its driver period. Returns (daily outputs with column ``date``, record).

    Files kept in ``work_dir``: request.csv, settings.csv, parameters_in.csv, outputs.csv,
    parameters.csv, info.csv, cassia.log (console output)."""
    registry = registry or default_registry()
    use = spec.implementations[name]
    if len(use.drivers) != 1:
        raise ValueError(f"{name}: CASSIA needs exactly one driver dataset (its weather)")
    weather = catalogue.datasets[use.drivers[0]]
    commit = provenance.git_commit_of(Path(model_dir), use.version.ref)
    if commit is None:
        raise ValueError(f"{name}: version ref '{use.version.ref}' not found in {model_dir}")
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    given = settings(spec, name, registry, catalogue)
    _write_kv(work_dir / "request.csv", {"library": r_library().as_posix(), "commit": commit,
                                         "weather": weather.path(catalogue.directory).as_posix()})
    _write_kv(work_dir / "settings.csv", given)
    site_values = site_parameters(spec, catalogue, name)
    _write_kv(work_dir / "parameters_in.csv", site_values)
    started = time.perf_counter()
    done = subprocess.run([rscript(), "--vanilla", str(DRIVER), str(work_dir)],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    seconds = time.perf_counter() - started
    (work_dir / "cassia.log").write_text(done.stdout + done.stderr, encoding="utf-8")
    if done.returncode != 0:
        tail = "\n".join((done.stdout + done.stderr).strip().splitlines()[-5:])
        raise RuntimeError(f"{name}: CASSIA failed (exit {done.returncode}):\n{tail}")
    outputs = pd.read_csv(work_dir / "outputs.csv", float_precision="round_trip")
    outputs["date"] = pd.to_datetime(outputs["date"])
    info = dict(csv.reader((work_dir / "info.csv").open(encoding="utf-8")))
    info.pop("name", None)
    record = {
        "implementation": use.implementation,
        "commit": commit,
        "installed": info,
        "settings": given,
        "site_parameters": site_values,
        "driver_dataset": {"id": weather.id, "sha256": weather.sha256},
        "period": [outputs["date"].iloc[0].date().isoformat(), outputs["date"].iloc[-1].date().isoformat()],
        "days": int(len(outputs)),
        "seconds": round(seconds, 3),
        "parameter_tables_sha256": provenance.sha256_lf(work_dir / "parameters.csv"),
        "outputs_sha256": provenance.sha256_lf(work_dir / "outputs.csv"),
        "messages": _messages(done.stdout + done.stderr),
    }
    return outputs, record
