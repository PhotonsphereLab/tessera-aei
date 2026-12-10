"""File fingerprints, source versions and software environment for provenance records.

Text files are fingerprinted twice: on their raw bytes and on their content with line
endings normalised to LF. The normalised hash identifies the same source checked out on
different platforms (git may convert LF to CRLF on Windows); the raw hash identifies the
exact bytes on disk. Binary files are fingerprinted on raw bytes only.
"""

from __future__ import annotations

import hashlib
import json
import platform
import subprocess
import sys
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path

TEXT_SUFFIXES = frozenset({
    ".py", ".r", ".cpp", ".h", ".c", ".md", ".txt", ".csv", ".json", ".yaml", ".yml",
    ".toml", ".cfg", ".ini", ".rmd", ".rd", ".sh",
})
EXCLUDED_DIRS = frozenset({".git", "__pycache__", ".pytest_cache"})
_CHUNK = 1 << 20


def sha256_raw(path: Path) -> str:
    """SHA-256 of the file's bytes."""
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_lf(path: Path) -> str:
    """SHA-256 of the file's bytes with CRLF and lone CR converted to LF."""
    data = Path(path).read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    return hashlib.sha256(data).hexdigest()


def is_text(path: Path) -> bool:
    return Path(path).suffix.lower() in TEXT_SUFFIXES


def file_record(path: Path, root: Path) -> dict:
    """Fingerprint of one file, with its path relative to ``root`` (POSIX separators)."""
    path = Path(path)
    record = {
        "path": path.relative_to(root).as_posix(),
        "size": path.stat().st_size,
        "sha256": sha256_raw(path),
        "kind": "text" if is_text(path) else "binary",
    }
    if record["kind"] == "text":
        record["sha256_lf"] = sha256_lf(path)
    return record


def inventory(root: Path) -> list[dict]:
    """Fingerprints of every file under ``root``, sorted by relative path.

    Directories in ``EXCLUDED_DIRS`` (version-control and cache folders) are skipped.
    """
    root = Path(root)
    files = [
        p for p in root.rglob("*")
        if p.is_file() and not EXCLUDED_DIRS.intersection(p.relative_to(root).parts)
    ]
    return [file_record(p, root) for p in sorted(files, key=lambda p: p.relative_to(root).as_posix())]


def content_digest(records: list[dict]) -> str:
    """One SHA-256 for a whole inventory, based on line-ending-independent file hashes."""
    digest = hashlib.sha256()
    for rec in sorted(records, key=lambda r: r["path"]):
        file_hash = rec.get("sha256_lf", rec["sha256"])
        digest.update(f"{rec['path']}\0{file_hash}\n".encode())
    return digest.hexdigest()


def git_state(repo: Path) -> dict | None:
    """Commit, branch and dirty flag of a git working copy, or ``None`` if not a repository."""
    def run(*args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
        ).stdout.strip()

    try:
        commit = run("rev-parse", "HEAD")
    except (OSError, subprocess.CalledProcessError):
        return None
    return {
        "commit": commit,
        "branch": run("rev-parse", "--abbrev-ref", "HEAD"),
        "remote": run("config", "--get", "remote.origin.url") if run("remote") else None,
        "dirty": bool(run("status", "--porcelain")),
    }


def git_commit_of(repo: Path, ref: str) -> str | None:
    """Commit that ``ref`` (branch, tag or commit) names in a git working copy, or ``None``."""
    try:
        return subprocess.run(["git", "-C", str(repo), "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
                              capture_output=True, text=True, check=True).stdout.strip() or None
    except (OSError, subprocess.CalledProcessError):
        return None


def framework_source(package_dir: Path | None = None) -> dict | None:
    """Git state of the TESSERA-AEI code that is running (commit, branch, remote, dirty), or ``None``.

    Only when the package is run from its own repository (``<root>/src/tessera_aei`` with ``<root>`` the top of a
    git working copy and holding ``pyproject.toml``), so an installed copy inside some other repository is never
    reported as the framework's.
    """
    package_dir = Path(package_dir or Path(__file__).resolve().parent)
    root = package_dir.parent.parent
    if package_dir.parent.name != "src" or not (root / "pyproject.toml").is_file():
        return None
    try:
        top = subprocess.run(["git", "-C", str(root), "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    if not top or Path(top).resolve() != root.resolve():
        return None
    return git_state(root)


def environment_snapshot(packages: tuple[str, ...] = ("numpy", "pandas", "scipy")) -> dict:
    """Interpreter, platform and installed versions of the named packages."""
    versions = {}
    for name in packages:
        try:
            versions[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            versions[name] = None
    return {
        "python": sys.version.split()[0],
        "implementation": platform.python_implementation(),
        "platform": platform.platform(),
        "packages": versions,
    }


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def write_json(obj: object, path: Path) -> None:
    """Write JSON with sorted keys and LF line endings, so equal content gives equal bytes."""
    text = json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
