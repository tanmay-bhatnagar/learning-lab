"""Topic-local Markdown source and revision-checked JSON progress projection."""

from __future__ import annotations

import fcntl
import os
import stat
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO, Iterator

from lab.errors import Conflict, CorruptData, Forbidden, InvalidInput, NotFound
from lab.storage import Store, read_bytes, read_json, write_json, write_text
from lab.topic_progress import ProgressRecord, empty_progress, validate_progress, validate_progress_text

_MARKDOWN_FILENAME = "progress.md"
_JSON_FILENAME = "progress.json"
_LOCK_FILENAME = ".topic-progress.lock"
_CACHE_WRITE_ERROR = (
    "Progress Markdown was saved but its JSON projection could not be updated. "
    "Refresh the progress note to repair the projection."
)


class TopicProgressStore:
    """Synchronize an editable Markdown source with a locked JSON projection."""

    def __init__(self, store: Store) -> None:
        self.store = store

    @contextmanager
    def _locked(self, topic_id: str) -> Iterator[BinaryIO]:
        self.store.topic(topic_id)
        lock_path = self.store.file_path(topic_id, _LOCK_FILENAME)
        try:
            descriptor = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        except OSError as exc:
            raise Forbidden("Topic progress storage is unavailable or unsafe.") from exc
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            os.close(descriptor)
            raise Forbidden("Topic progress lock must be a regular file.")
        with os.fdopen(descriptor, "r+b") as lock_file:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                self.store.topic(topic_id)
                yield lock_file
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

    def read(self, topic_id: str) -> ProgressRecord:
        """Read and reconcile external Markdown edits under a process-shared lock."""
        with self._locked(topic_id) as lock_file:
            return self._read_unlocked(topic_id, lock_file)

    def save(self, topic_id: str, *, progress: str, expected_revision: int) -> ProgressRecord:
        """Compare the current revision, then publish Markdown before its repairable cache."""
        progress = validate_progress_text(progress)
        if type(expected_revision) is not int or expected_revision < 0:
            raise InvalidInput("expected_revision must be a nonnegative integer.")
        with self._locked(topic_id) as lock_file:
            current = self._read_unlocked(topic_id, lock_file)
            if current["revision"] != expected_revision:
                raise Conflict("Topic progress changed; refresh it before saving your edit.")
            if progress == current["progress"]:
                return current
            high_water, _ = _read_revision_high_water(lock_file)
            revision = max(current["revision"], high_water) + 1
            _reserve_revision(lock_file, revision)
            updated = {
                "version": 1,
                "revision": revision,
                "updated_at": datetime.now(UTC).isoformat(),
                "progress": progress,
            }
            markdown_path = self.store.file_path(topic_id, _MARKDOWN_FILENAME)
            json_path = self.store.file_path(topic_id, _JSON_FILENAME)
            try:
                write_text(markdown_path, progress)
            except OSError as exc:
                raise CorruptData(
                    "Topic progress Markdown could not be saved. Retry after checking storage access."
                ) from exc
            try:
                write_json(json_path, updated)
            except OSError as exc:
                raise CorruptData(_CACHE_WRITE_ERROR) from exc
            return updated

    def _read_unlocked(self, topic_id: str, lock_file: BinaryIO) -> ProgressRecord:
        markdown_path = self.store.file_path(topic_id, _MARKDOWN_FILENAME)
        json_path = self.store.file_path(topic_id, _JSON_FILENAME)
        state_exists = json_path.exists()
        markdown_exists = markdown_path.exists()
        high_water, valid_anchor_bytes = _read_revision_high_water(lock_file)
        try:
            stored = read_json(json_path, empty_progress())
        except OSError as exc:
            raise CorruptData("Topic progress projection could not be read. Check file access and try again.") from exc
        current = validate_progress(stored)
        try:
            markdown = read_bytes(markdown_path).decode("utf-8")
        except NotFound:
            markdown = ""
        except UnicodeError as exc:
            raise CorruptData("Topic progress Markdown is not valid UTF-8; edit progress.md to repair it.") from exc
        except OSError as exc:
            raise CorruptData("Topic progress Markdown could not be read. Check file access and try again.") from exc
        validate_progress_text(markdown)
        if markdown != current["progress"]:
            revision = max(current["revision"], high_water) + 1
            _reserve_revision(lock_file, revision, valid_anchor_bytes=valid_anchor_bytes)
            updated = {
                "version": 1,
                "revision": revision,
                "updated_at": datetime.now(UTC).isoformat(),
                "progress": markdown,
            }
            self._write_projection(json_path, updated)
            return updated
        if not state_exists and (high_water > 0 or markdown_exists):
            revision = max(current["revision"], high_water) + 1
            _reserve_revision(lock_file, revision, valid_anchor_bytes=valid_anchor_bytes)
            updated = {
                "version": 1,
                "revision": revision,
                "updated_at": datetime.now(UTC).isoformat(),
                "progress": markdown,
            }
            self._write_projection(json_path, updated)
            return updated
        if current["revision"] < high_water:
            revision = max(current["revision"], high_water) + 1
            _reserve_revision(lock_file, revision, valid_anchor_bytes=valid_anchor_bytes)
            updated = {
                **current,
                "revision": revision,
                "updated_at": datetime.now(UTC).isoformat(),
            }
            self._write_projection(json_path, updated)
            return updated
        if current["revision"] > high_water:
            _reserve_revision(lock_file, current["revision"], valid_anchor_bytes=valid_anchor_bytes)
        return current

    @staticmethod
    def _write_projection(path: Path, progress: ProgressRecord) -> None:
        try:
            write_json(path, progress)
        except OSError as exc:
            raise CorruptData(_CACHE_WRITE_ERROR) from exc


def _read_revision_high_water(lock_file: BinaryIO) -> tuple[int, int]:
    """Read the complete append-only revision log, ignoring only a torn final record."""
    try:
        lock_file.seek(0)
        contents = lock_file.read()
    except OSError as exc:
        raise CorruptData("Topic progress revision history could not be read; check storage access.") from exc
    complete_length = contents.rfind(b"\n") + 1
    complete = contents[:complete_length]
    if any(not line.isdigit() or (len(line) > 1 and line.startswith(b"0")) for line in complete.splitlines()):
        raise CorruptData("Topic progress revision history is malformed; restore the topic progress files.")
    revisions = [int(line) for line in complete.splitlines()]
    if any(right <= left for left, right in zip(revisions, revisions[1:], strict=False)):
        raise CorruptData("Topic progress revision history is not increasing; restore the topic progress files.")
    return (revisions[-1] if revisions else 0), complete_length


def _reserve_revision(lock_file: BinaryIO, revision: int, *, valid_anchor_bytes: int | None = None) -> None:
    """Append and fsync a revision allocation before publishing progress data."""
    high_water, valid_length = _read_revision_high_water(lock_file)
    if revision <= high_water:
        return
    if valid_anchor_bytes is not None and valid_anchor_bytes != valid_length:
        raise CorruptData("Topic progress revision history changed while locked.")
    try:
        lock_file.seek(valid_length)
        lock_file.truncate(valid_length)
        payload = f"{revision}\n".encode("ascii")
        written = lock_file.write(payload)
        if written != len(payload):
            raise OSError("incomplete revision allocation")
        lock_file.flush()
        os.fsync(lock_file.fileno())
    except OSError as exc:
        raise CorruptData("A progress revision could not be reserved; no new progress was published.") from exc
