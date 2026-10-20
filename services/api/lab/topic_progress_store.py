"""Topic-local Markdown source and revision-checked JSON progress projection."""

from __future__ import annotations

import fcntl
import os
import stat
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Iterator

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
    def _locked(self, topic_id: str) -> Iterator[None]:
        self.store.topic(topic_id)
        lock_path = self.store.file_path(topic_id, _LOCK_FILENAME)
        try:
            descriptor = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        except OSError as exc:
            raise Forbidden("Topic progress storage is unavailable or unsafe.") from exc
        with os.fdopen(descriptor, "rb") as lock_file:
            if not stat.S_ISREG(os.fstat(lock_file.fileno()).st_mode):
                raise Forbidden("Topic progress lock must be a regular file.")
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                self.store.topic(topic_id)
                yield
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

    def read(self, topic_id: str) -> ProgressRecord:
        """Read and reconcile external Markdown edits under a process-shared lock."""
        with self._locked(topic_id):
            return self._read_unlocked(topic_id)

    def save(self, topic_id: str, *, progress: str, expected_revision: int) -> ProgressRecord:
        """Compare the current revision, then publish Markdown before its repairable cache."""
        progress = validate_progress_text(progress)
        if type(expected_revision) is not int or expected_revision < 0:
            raise InvalidInput("expected_revision must be a nonnegative integer.")
        with self._locked(topic_id):
            current = self._read_unlocked(topic_id)
            if current["revision"] != expected_revision:
                raise Conflict("Topic progress changed; refresh it before saving your edit.")
            if progress == current["progress"]:
                return current
            updated = {
                "version": 1,
                "revision": current["revision"] + 1,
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

    def _read_unlocked(self, topic_id: str) -> ProgressRecord:
        markdown_path = self.store.file_path(topic_id, _MARKDOWN_FILENAME)
        json_path = self.store.file_path(topic_id, _JSON_FILENAME)
        state_exists = json_path.exists()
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
        if markdown == current["progress"]:
            return current
        updated = {
            "version": 1,
            "revision": current["revision"] + 1,
            "updated_at": datetime.now(UTC).isoformat(),
            "progress": markdown,
        }
        if state_exists or markdown:
            try:
                write_json(json_path, updated)
            except OSError as exc:
                raise CorruptData(_CACHE_WRITE_ERROR) from exc
        return updated
