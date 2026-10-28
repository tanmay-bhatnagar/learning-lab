"""Exclusive OS-held ownership of one canonical Learning Lab workspace."""

from __future__ import annotations

import errno
import fcntl
import os
import stat
from pathlib import Path

_LOCK_FILENAME = ".learning-lab-workspace.lock"


class WorkspaceAlreadyOwned(RuntimeError):
    """Raised when another live backend owns the canonical learning root."""


class WorkspaceOwnershipUnavailable(RuntimeError):
    """Raised when the workspace ownership lock cannot be safely acquired."""


class WorkspaceOwner:
    """Own the stable lock file descriptor for one canonical workspace root."""

    def __init__(self, root: Path, lock_path: Path, descriptor: int) -> None:
        self.root = root
        self.lock_path = lock_path
        self._descriptor: int | None = descriptor

    @classmethod
    def acquire(cls, root: Path | str) -> WorkspaceOwner:
        """Create the workspace if needed and acquire its nonblocking exclusive lock."""
        try:
            requested_root = Path(root).expanduser()
            requested_root.mkdir(parents=True, exist_ok=True)
            canonical_root = requested_root.resolve(strict=True)
            if not canonical_root.is_dir():
                raise WorkspaceOwnershipUnavailable("The Learning Lab workspace must be a directory.")
            lock_path = canonical_root / _LOCK_FILENAME
            descriptor = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        except WorkspaceOwnershipUnavailable:
            raise
        except OSError as exc:
            raise WorkspaceOwnershipUnavailable("The Learning Lab workspace lock is unavailable or unsafe.") from exc

        try:
            regular_file = stat.S_ISREG(os.fstat(descriptor).st_mode)
        except OSError as exc:
            os.close(descriptor)
            raise WorkspaceOwnershipUnavailable(
                "The Learning Lab workspace lock could not be inspected safely."
            ) from exc
        if not regular_file:
            os.close(descriptor)
            raise WorkspaceOwnershipUnavailable("The Learning Lab workspace lock must be a regular file.")

        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            os.close(descriptor)
            if exc.errno in {errno.EACCES, errno.EAGAIN}:
                raise WorkspaceAlreadyOwned(
                    "Another Learning Lab backend already owns this learning workspace. "
                    "Close that backend or use a separate learning root."
                ) from None
            raise WorkspaceOwnershipUnavailable(
                "The Learning Lab workspace lock could not be acquired safely."
            ) from exc
        return cls(canonical_root, lock_path, descriptor)

    def release(self) -> None:
        """Release ownership without unlinking the stable lock file."""
        descriptor = self._descriptor
        if descriptor is None:
            return
        self._descriptor = None
        try:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
        finally:
            os.close(descriptor)
