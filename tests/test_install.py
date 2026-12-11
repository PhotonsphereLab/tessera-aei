"""Installing pinned models: one managed copy per repository, moved to the pin, never losing work.

Remote repositories are local folders (TESSERA_AEI_GIT_BASE), so the tests need git but no network.
"""

import shutil
import subprocess
from types import SimpleNamespace

import pytest

from tessera_aei import install

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not available")


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                          check=True, capture_output=True, text=True).stdout.strip()


def commit(repo, name, text):
    (repo / name).write_text(text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", name)
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def remote(tmp_path, monkeypatch):
    """A 'GitHub' with one repository owner/model (branch main, two commits)."""
    base = tmp_path / "github"
    repo = base / "owner" / "model"
    repo.mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    first = commit(repo, "a.txt", "1")
    second = commit(repo, "a.txt", "2")
    monkeypatch.setenv("TESSERA_AEI_GIT_BASE", str(base))
    return SimpleNamespace(repo=repo, first=first, second=second, deps=tmp_path / "dependencies")


def spec(ref, repository="owner/model", implementation="orchimic"):
    use = SimpleNamespace(implementation=implementation, version=SimpleNamespace(repository=repository, ref=ref))
    return SimpleNamespace(implementations={"soil": use})


def test_clone_at_a_branch_then_follow_it(remote):
    pin = install.Pin("orchimic", "owner/model", "main")
    folder, head = install.checkout(pin, remote.deps, log=lambda *_: None)
    assert folder == remote.deps / "model" and head == remote.second
    third = commit(remote.repo, "a.txt", "3")                     # the pinned branch moves on
    assert install.checkout(pin, remote.deps, log=lambda *_: None)[1] == third


def test_checkout_a_commit(remote):
    pin = install.Pin("orchimic", "owner/model", remote.first)
    assert install.checkout(pin, remote.deps, log=lambda *_: None)[1] == remote.first
    pin = install.Pin("orchimic", "owner/model", remote.second)   # and to another pin of the same copy
    assert install.checkout(pin, remote.deps, log=lambda *_: None)[1] == remote.second


def test_unknown_version_is_refused(remote):
    with pytest.raises(install.InstallError, match="not found"):
        install.checkout(install.Pin("orchimic", "owner/model", "no-such-ref"), remote.deps, log=lambda *_: None)


def test_uncommitted_changes_are_never_overwritten(remote):
    pin = install.Pin("orchimic", "owner/model", "main")
    folder, _ = install.checkout(pin, remote.deps, log=lambda *_: None)
    (folder / "a.txt").write_text("my change")
    with pytest.raises(install.InstallError, match="uncommitted"):
        install.checkout(pin, remote.deps, log=lambda *_: None)
    assert (folder / "a.txt").read_text() == "my change"


def test_local_commits_are_never_discarded(remote):
    pin = install.Pin("orchimic", "owner/model", "main")
    folder, _ = install.checkout(pin, remote.deps, log=lambda *_: None)
    mine = commit(folder, "b.txt", "local work")
    with pytest.raises(install.InstallError, match="commits that origin/main does not contain"):
        install.checkout(pin, remote.deps, log=lambda *_: None)
    assert git(folder, "rev-parse", "HEAD") == mine


def test_a_copy_of_another_repository_is_refused(remote, tmp_path):
    other = tmp_path / "github" / "someone" / "model"
    other.mkdir(parents=True)
    git(other, "init", "-q", "-b", "main")
    commit(other, "x.txt", "x")
    install.checkout(install.Pin("orchimic", "someone/model", "main"), remote.deps, log=lambda *_: None)
    with pytest.raises(install.InstallError, match="not owner/model"):
        install.checkout(install.Pin("orchimic", "owner/model", "main"), remote.deps, log=lambda *_: None)


def test_a_folder_that_is_not_a_repository_is_refused(remote):
    (remote.deps / "model").mkdir(parents=True)
    with pytest.raises(install.InstallError, match="not a git working copy"):
        install.checkout(install.Pin("orchimic", "owner/model", "main"), remote.deps, log=lambda *_: None)


def test_pins_are_merged_and_conflicts_refused():
    assert install.pins([spec("main"), spec("main")]) == [install.Pin("orchimic", "owner/model", "main")]
    with pytest.raises(install.InstallError, match="different versions"):
        install.pins([spec("main"), spec("v2")])


def test_install_runs_the_adapter_step(remote, monkeypatch):
    calls = []
    monkeypatch.setattr(install.adapters, "get",
                        lambda name: SimpleNamespace(install=lambda *a: calls.append(a[:3])))
    done = install.install([spec("main")], remote.deps, log=lambda *_: None)
    assert done[0][2] == remote.second
    assert calls == [(remote.deps / "model", remote.second, "owner/model")]


def test_default_model_dirs_use_existing_copies(remote):
    s = spec("main")
    assert install.default_model_dirs(s, remote.deps) == {}
    install.checkout(install.Pin("orchimic", "owner/model", "main"), remote.deps, log=lambda *_: None)
    assert install.default_model_dirs(s, remote.deps) == {"soil": remote.deps / "model"}
