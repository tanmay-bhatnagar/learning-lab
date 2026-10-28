from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from lab.web.app import create_app


def _owner_api():
    try:
        from lab.workspace_owner import WorkspaceAlreadyOwned, WorkspaceOwner
    except ModuleNotFoundError as exc:
        pytest.fail(f"Workspace ownership API is not implemented: {exc}")
    return WorkspaceOwner, WorkspaceAlreadyOwned


def _app(root: Path):
    return create_app(
        root,
        root.parent / f"{root.name}-settings.json",
        profile_root=root.parent / f"{root.name}-profile",
    )


def test_owner_uses_canonical_root_and_retains_a_stable_lock_inode(tmp_path):
    WorkspaceOwner, _WorkspaceAlreadyOwned = _owner_api()
    root = tmp_path / "Learning"
    root.mkdir()
    alias = tmp_path / "Learning-alias"
    alias.symlink_to(root, target_is_directory=True)

    owner = WorkspaceOwner.acquire(alias)
    try:
        assert owner.root == root.resolve()
        lock_path = owner.lock_path
        original_inode = lock_path.stat().st_ino
    finally:
        owner.release()

    assert lock_path.exists()
    second = WorkspaceOwner.acquire(root)
    try:
        assert second.lock_path == lock_path
        assert second.lock_path.stat().st_ino == original_inode
    finally:
        second.release()


def test_second_owner_is_rejected_but_an_independent_root_can_be_owned(tmp_path):
    WorkspaceOwner, WorkspaceAlreadyOwned = _owner_api()
    first = WorkspaceOwner.acquire(tmp_path / "Learning-A")
    try:
        with pytest.raises(WorkspaceAlreadyOwned, match="already owns this learning workspace"):
            WorkspaceOwner.acquire(tmp_path / "Learning-A" / ".." / "Learning-A")
        independent = WorkspaceOwner.acquire(tmp_path / "Learning-B")
        independent.release()
    finally:
        first.release()


@pytest.mark.parametrize("failure", [False, True])
def test_app_lifespan_cancels_active_runs_before_releasing_workspace(tmp_path, failure):
    WorkspaceOwner, WorkspaceAlreadyOwned = _owner_api()
    root = tmp_path / "Learning"
    app = _app(root)
    cancellation_observed = []

    async def cancel_all():
        try:
            extra_owner = WorkspaceOwner.acquire(root)
        except WorkspaceAlreadyOwned:
            pass
        else:
            extra_owner.release()
            pytest.fail("The app released workspace ownership before active runs were cancelled.")
        cancellation_observed.append(True)

    app.state.deps.active_runs.cancel_all = cancel_all
    if failure:
        with pytest.raises(ValueError, match="synthetic app error"):
            with TestClient(app):
                raise ValueError("synthetic app error")
    else:
        with TestClient(app):
            pass
    assert cancellation_observed == [True]

    with TestClient(_app(root)):
        pass


def test_second_app_backend_same_root_fails_at_startup_and_releases_on_shutdown(tmp_path):
    _WorkspaceOwner, WorkspaceAlreadyOwned = _owner_api()
    root = tmp_path / "Learning"
    with TestClient(_app(root)):
        with pytest.raises(WorkspaceAlreadyOwned, match="already owns this learning workspace"):
            with TestClient(_app(root)):
                pytest.fail("A second backend started for the same canonical learning root.")
    with TestClient(_app(root)):
        pass


def test_workspace_lock_is_released_when_owner_process_is_killed(tmp_path):
    WorkspaceOwner, WorkspaceAlreadyOwned = _owner_api()
    root = tmp_path / "Learning"
    source_root = Path(__file__).resolve().parents[1]
    child_code = (
        "import sys,time; from pathlib import Path; "
        "from lab.workspace_owner import WorkspaceOwner; "
        "owner=WorkspaceOwner.acquire(Path(sys.argv[1])); print('LOCKED',flush=True); time.sleep(60)"
    )
    environment = dict(os.environ)
    environment["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(source_root), environment.get("PYTHONPATH", "")) if part
    )
    child = subprocess.Popen(
        [sys.executable, "-c", child_code, str(root)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=environment,
    )
    try:
        assert child.stdout is not None
        assert child.stdout.readline().strip() == "LOCKED"
        with pytest.raises(WorkspaceAlreadyOwned):
            WorkspaceOwner.acquire(root)
        child.kill()
        child.wait(timeout=5)
        owner = WorkspaceOwner.acquire(root)
        owner.release()
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)
