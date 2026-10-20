"""Pure schema and model-context projection for the topic-wide progress note."""

from __future__ import annotations

import json
from datetime import datetime
from typing import TypedDict

from lab.errors import CorruptData, InvalidInput, TooLarge

PROGRESS_VERSION = 1
MAX_PROGRESS_BYTES = 16_384
_FIELDS = {"version", "revision", "updated_at", "progress"}


class ProgressRecord(TypedDict):
    version: int
    revision: int
    updated_at: str | None
    progress: str


def empty_progress() -> ProgressRecord:
    """Return the default versioned progress projection without writing files."""
    return {"version": PROGRESS_VERSION, "revision": 0, "updated_at": None, "progress": ""}


def validate_progress_text(progress: object) -> str:
    """Validate an editable Markdown body and its UTF-8 storage ceiling."""
    if not isinstance(progress, str):
        raise InvalidInput("Progress must be Markdown text.")
    try:
        byte_length = len(progress.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise InvalidInput("Progress must contain valid Unicode text.") from exc
    if byte_length > MAX_PROGRESS_BYTES:
        raise TooLarge("Topic progress exceeds the 16 KiB storage limit.")
    return progress


def validate_progress(value: object) -> ProgressRecord:
    """Validate an exact persisted projection; unsupported state fails visibly."""
    if not isinstance(value, dict) or set(value) != _FIELDS:
        raise CorruptData("Saved topic progress is unsupported or malformed.")
    version = value.get("version")
    revision = value.get("revision")
    updated_at = value.get("updated_at")
    progress = value.get("progress")
    if type(version) is not int or version != PROGRESS_VERSION or type(revision) is not int or revision < 0:
        raise CorruptData("Saved topic progress is unsupported or malformed.")
    if updated_at is not None:
        if not isinstance(updated_at, str):
            raise CorruptData("Saved topic progress timestamp is malformed.")
        try:
            parsed = datetime.fromisoformat(updated_at)
        except ValueError:
            raise CorruptData("Saved topic progress timestamp is malformed.") from None
        if parsed.tzinfo is None:
            raise CorruptData("Saved topic progress timestamp must include a timezone.")
    if not isinstance(progress, str):
        raise CorruptData("Saved topic progress content is malformed.")
    try:
        validate_progress_text(progress)
    except (InvalidInput, TooLarge) as exc:
        raise CorruptData("Saved topic progress exceeds its supported size; edit progress.md to repair it.") from exc
    return {"version": PROGRESS_VERSION, "revision": revision, "updated_at": updated_at, "progress": progress}


def project_progress_context(value: object) -> dict[str, str] | None:
    """Return only nonempty learner-authored progress for an untrusted model context."""
    progress = validate_progress(value)["progress"]
    return {"progress": progress} if progress else None


def progress_context_json(value: object) -> str:
    """Serialize only the nonempty note for protected untrusted chat context."""
    projection = project_progress_context(value)
    return json.dumps(projection, ensure_ascii=False, separators=(",", ":")) if projection else ""
