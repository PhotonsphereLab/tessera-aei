"""Adapter for CASSIA (R package, https://github.com/PhotonsphereLab/CASSIA), Stage B.

CASSIA is installed from its own repository at a pinned commit into an R library and run through
``Rscript`` with the driver ``cassia_driver.R`` (shipped with this package). One-way coupling
(D-071): CASSIA runs once over its whole driver period, before the soil model; its daily outputs
feed the transfer mappings.

Environment:
    TESSERA_AEI_R_LIBRARY   R library holding the installed CASSIA (default: ``R-library`` next to the CASSIA
                            copy, i.e. ``dependencies/R-library``)
    TESSERA_AEI_RSCRIPT     Rscript executable (default: ``Rscript`` on the PATH)

The installed package must carry the experiment's commit as ``RemoteSha`` in its DESCRIPTION
and ``RemoteRepo`` (the convention of the ``remotes`` package); the driver refuses to run otherwise.
``python -m tessera_aei install`` builds it so (``install`` below).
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
from tessera_aei.adapters import cassia_budget
from tessera_aei.catalogue import Catalogue
from tessera_aei.registry import Registry, default_registry
from tessera_aei.specification import ExperimentSpecification

DRIVER = Path(__file__).resolve().parent / "cassia_driver.R"
CODE_PATHS = ("src", "R", "inst/include", "data", "DESCRIPTION", "NAMESPACE")
OUTPUT_COLUMNS = ("needle_litter_carbon_per_tree", "needle_litter_nitrogen_per_tree",
                  "cone_litter_carbon_per_tree", "root_litter_carbon_per_tree",
                  "mycorrhiza_litter_carbon_per_tree", "symbiont_carbon_per_tree", "leaf_mass",
                  "needle_growth", "needle_carbon_per_tree", "stem_diameter", "tree_height", "gross_primary_production",
                  "root_litter_nitrogen_per_tree", "mycorrhiza_litter_nitrogen_per_tree",
                  "fine_root_carbon_per_tree", "mycorrhiza_carbon_per_tree")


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


def r_library(model_dir: Path | str | None = None) -> Path:
    """The R library holding CASSIA and the R packages of other models: TESSERA_AEI_R_LIBRARY, else ``R-library`` next to the CASSIA copy."""
    lib = os.environ.get("TESSERA_AEI_R_LIBRARY")
    if lib:
        if not Path(lib).is_dir():
            raise RuntimeError(f"TESSERA_AEI_R_LIBRARY is not a folder: {lib}")
        return Path(lib)
    if model_dir is not None and (Path(model_dir).parent / R_LIBRARY).is_dir():
        return Path(model_dir).parent / R_LIBRARY
    raise RuntimeError("no R library for the models that run in R: run 'python -m tessera_aei install EXPERIMENT' "
                       "(or set TESSERA_AEI_R_LIBRARY)")


R_LIBRARY = "R-library"
CRAN = "https://cloud.r-project.org"


def installed_commit(lib: Path) -> str | None:
    """``RemoteSha`` of the CASSIA installed in an R library, or ``None``."""
    description = Path(lib) / "CASSIA" / "DESCRIPTION"
    if not description.is_file():
        return None
    for line in description.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("RemoteSha:"):
            return line.split(":", 1)[1].strip()
    return None


def r_command() -> str:
    """The ``R`` executable next to Rscript (for ``R CMD INSTALL``)."""
    script = Path(rscript())
    for name in ("R.exe", "R"):
        if script.parent != Path(".") and (script.parent / name).is_file():
            return str(script.parent / name)
    found = shutil.which("R")
    if not found:
        raise RuntimeError("R not found next to Rscript or on the PATH")
    return found


def install(model_dir: Path, commit: str, repository: str, dependencies: Path, log=print) -> None:
    """Build CASSIA at ``commit`` into ``<dependencies>/R-library``, recording the commit as RemoteSha /
    RemoteRepo, and install its missing CRAN dependencies there first. Skipped when already installed.

    Built from ``git archive`` of the commit plus the initialised submodules (``external/``), so nothing
    uncommitted gets in."""
    import tarfile
    import tempfile
    lib = Path(dependencies) / R_LIBRARY
    lib.mkdir(parents=True, exist_ok=True)
    if installed_commit(lib) == commit:
        log(f"  CASSIA {commit[:12]} already installed in {lib}")
        return
    with tempfile.TemporaryDirectory() as tmp:
        build = Path(tmp) / "CASSIA"
        build.mkdir()
        archive = subprocess.run(["git", "-C", str(model_dir), "archive", "--format=tar", commit],
                                 capture_output=True, check=True).stdout
        tar_path = Path(tmp) / "src.tar"
        tar_path.write_bytes(archive)
        with tarfile.open(tar_path) as tar:
            tar.extractall(build, filter="data")
        external = Path(model_dir) / "external"
        if external.is_dir():
            shutil.copytree(external, build / "external", dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns(".git"))
        with (build / "DESCRIPTION").open("a", encoding="utf-8", newline="\n") as f:
            f.write(f"RemoteType: git\nRemoteRepo: {repository}\nRemoteSha: {commit}\n")
        env = dict(os.environ, R_LIBS=str(lib))
        deps = (f"lib <- {str(lib.as_posix())!r}; d <- read.dcf({(build / 'DESCRIPTION').as_posix()!r}); "
                "f <- intersect(c('Depends','Imports','LinkingTo'), colnames(d)); "
                "p <- trimws(sub('\\\\(.*', '', unlist(strsplit(paste(d[1, f], collapse=','), ',')))); "
                "p <- setdiff(p[nzchar(p)], c('R', rownames(installed.packages(priority='base')))); "
                "m <- p[!vapply(p, requireNamespace, TRUE, lib.loc=c(lib, .libPaths()), quietly=TRUE)]; "
                f"if (length(m)) {{ message('installing CRAN packages: ', paste(m, collapse=' ')); "
                f"install.packages(m, lib=lib, repos={CRAN!r}) }}")
        log("  checking CASSIA's CRAN dependencies")
        done = subprocess.run([rscript(), "--vanilla", "-e", deps], env=env, capture_output=True, text=True)
        if done.returncode != 0:
            raise RuntimeError(f"installing CASSIA's CRAN dependencies failed:\n{done.stderr[-2000:]}")
        log(f"  building CASSIA {commit[:12]} into {lib} (a few minutes)")
        done = subprocess.run([r_command(), "CMD", "INSTALL", "--no-docs", "--no-multiarch", f"--library={lib}",
                               str(build)], env=env, capture_output=True, text=True)
        if done.returncode != 0:
            raise RuntimeError(f"R CMD INSTALL of CASSIA failed:\n{(done.stderr or done.stdout)[-3000:]}")
    if installed_commit(lib) != commit:
        raise RuntimeError(f"CASSIA in {lib} does not carry {commit} after installing")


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

    Files kept in ``work_dir``: request.csv, settings.csv, parameters_in.csv, outputs.csv, budget.csv
    (daily carbon pools and fluxes), budget_residuals.csv (daily residuals of the donor pools,
    ``cassia_budget``), parameters.csv, info.csv, cassia.log (console output)."""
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
    _write_kv(work_dir / "request.csv", {"library": r_library(model_dir).as_posix(), "commit": commit,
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
    # The donor budget: the organ-level sugar model writes no respiration, so its store cannot be checked
    budget = pd.read_csv(work_dir / "budget.csv", float_precision="round_trip")
    sugar_store = given.get("organ_level_sugar") == "false"
    cassia_budget.residuals(budget, sugar_store).to_csv(work_dir / "budget_residuals.csv", index=False,
                                                        float_format="%.17g", lineterminator="\n")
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
        "donor_budget": cassia_budget.summarise(budget, sugar_store),
        "messages": _messages(done.stdout + done.stderr),
    }
    return outputs, record
