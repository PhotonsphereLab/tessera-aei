"""Installing the process models an experiment pins, into the dependencies folder.

One framework-managed copy per model repository, ``<dependencies>/<repository name>`` (e.g.
``dependencies/pORCHIMIC``), checked out at the version the experiment pins (``version.ref``: branch, tag or
commit). These copies are the framework's, not development copies: an install moves them to the pinned version,
and refuses when a copy has uncommitted changes or local commits that the pinned branch does not contain, so no
work is ever lost. Model-specific steps (CASSIA: building the R package into ``<dependencies>/R-library`` with
the commit recorded) are done by the model's adapter (``install(model_dir, commit, repository, dependencies)``).

Repositories are cloned from GitHub (``https://github.com/<owner>/<name>.git``); the environment variable
``TESSERA_AEI_GIT_BASE`` replaces ``https://github.com`` (e.g. a mirror, or a local folder in tests). Private
repositories (ORCHIMIC) need the user's own access.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from tessera_aei import adapters, provenance
from tessera_aei.specification import ExperimentSpecification


class InstallError(RuntimeError):
    """A model could not be installed; the message says why and what to do."""


@dataclass(frozen=True)
class Pin:
    implementation: str
    repository: str            # owner/name
    ref: str

    @property
    def folder_name(self) -> str:
        return self.repository.rstrip("/").split("/")[-1]


def pins(specs: list[ExperimentSpecification]) -> list[Pin]:
    """The model versions the experiments pin, one per repository; two different pins of one repository are
    refused (there is one managed copy per model)."""
    found: dict[str, Pin] = {}
    for spec in specs:
        for use in spec.implementations.values():
            pin = Pin(use.implementation, use.version.repository, use.version.ref)
            other = found.get(pin.repository)
            if other is not None and other.ref != pin.ref:
                raise InstallError(f"{pin.repository}: the experiments pin different versions ('{other.ref}' and "
                                   f"'{pin.ref}'); install and run them separately")
            found[pin.repository] = pin
    return list(found.values())


def model_dir(dependencies: Path, repository: str) -> Path:
    """The framework-managed copy of a model repository."""
    return Path(dependencies) / repository.rstrip("/").split("/")[-1]


def default_model_dirs(spec: ExperimentSpecification, dependencies: Path) -> dict[str, Path]:
    """Model folders for the experiment's implementations from the dependencies folder (those that exist)."""
    out = {}
    for name, use in spec.implementations.items():
        candidate = model_dir(dependencies, use.version.repository)
        if candidate.is_dir():
            out[name] = candidate
    return out


def clone_url(repository: str) -> str:
    base = os.environ.get("TESSERA_AEI_GIT_BASE", "https://github.com").rstrip("/")
    return f"{base}/{repository}.git" if "://" in base else str(Path(base) / repository)


def _git(repo: Path | None, *args: str) -> str:
    cmd = ["git", *args] if repo is None else ["git", "-C", str(repo), *args]
    done = subprocess.run(cmd, capture_output=True, text=True)
    if done.returncode != 0:
        raise InstallError(f"git {' '.join(args)} failed: {done.stderr.strip() or done.stdout.strip()}")
    return done.stdout.strip()


def _ok(repo: Path, *args: str) -> bool:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True).returncode == 0


def checkout(pin: Pin, dependencies: Path, log=print) -> tuple[Path, str]:
    """Clone (if missing) and move the managed copy to the pinned version; returns (folder, commit)."""
    target = model_dir(dependencies, pin.repository)
    if not target.exists():
        Path(dependencies).mkdir(parents=True, exist_ok=True)
        log(f"  cloning {pin.repository} into {target}")
        _git(None, "clone", "--quiet", clone_url(pin.repository), str(target))
    state = provenance.git_state(target)
    if state is None:
        raise InstallError(f"{target} exists but is not a git working copy; move it away and install again")
    remote = (state.get("remote") or "").removesuffix(".git").rstrip("/").replace("\\", "/")
    if not (remote.endswith("/" + pin.repository) or remote == pin.repository):
        raise InstallError(f"{target} is a copy of '{state.get('remote')}', not {pin.repository}")
    if state["dirty"]:
        raise InstallError(f"{target} has uncommitted changes; the framework's copies are not edited "
                           "(develop models in their own working copies)")
    _git(target, "fetch", "--quiet", "--tags", "origin")
    if _ok(target, "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{pin.ref}"):      # a branch
        upstream = f"origin/{pin.ref}"
        if _ok(target, "rev-parse", "--verify", "--quiet", f"refs/heads/{pin.ref}") and \
                not _ok(target, "merge-base", "--is-ancestor", pin.ref, upstream):
            raise InstallError(f"{target}: local branch '{pin.ref}' has commits that {upstream} does not contain; "
                               "not moved (nothing is discarded)")
        _git(target, "checkout", "--quiet", "-B", pin.ref, upstream)
    else:                                                                                      # a tag or commit
        commit = provenance.git_commit_of(target, pin.ref)
        if commit is None:
            raise InstallError(f"{pin.repository}: version '{pin.ref}' not found")
        _git(target, "checkout", "--quiet", "--detach", commit)
    if (target / ".gitmodules").is_file():
        _git(target, "submodule", "update", "--init", "--recursive", "--quiet")
    return target, _git(target, "rev-parse", "HEAD")


def install(specs: list[ExperimentSpecification], dependencies: Path, log=print) -> list[tuple[Pin, Path, str]]:
    """Install every model the experiments pin; returns (pin, folder, commit) per model."""
    done = []
    for pin in pins(specs):
        log(f"{pin.implementation}: {pin.repository} at '{pin.ref}'")
        folder, commit = checkout(pin, dependencies, log)
        hook = getattr(adapters.get(pin.implementation), "install", None)
        if hook is not None:
            hook(folder, commit, pin.repository, Path(dependencies), log)
        log(f"  ready: {folder} at {commit[:12]}")
        done.append((pin, folder, commit))
    return done
