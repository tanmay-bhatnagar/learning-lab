"""Pure codec for legacy lists and versioned full-ledger conversation envelopes."""

from __future__ import annotations

from copy import deepcopy
from typing import cast

from lab.chat_operations import validate_operations
from lab.chat_paths import validate_session
from lab.contracts import Session
from lab.errors import CorruptData

_PATH_FIELDS = frozenset({"schema_version", "revision", "messages", "paths", "active_path_id"})


def decode_session(value: object) -> Session:
    """Decode supported disk shapes without migrating a legacy conversation."""
    if not isinstance(value, dict):
        raise CorruptData("Invalid saved conversation; restore a backup before retrying.")
    messages = value.get("messages")
    if isinstance(messages, list):
        version = value.get("schema_version")
        if version is not None and (type(version) is not int or version != 1):
            raise CorruptData("Unsupported saved conversation format.")
        return cast(Session, deepcopy(value))
    if not isinstance(messages, dict) or type(messages.get("schema_version")) is not int:
        raise CorruptData("Invalid saved conversation format.")
    if messages.get("schema_version") != 2:
        raise CorruptData("Unsupported saved conversation format.")
    if set(messages) != {"schema_version", "revision", "records", "paths", "active_path_id"}:
        raise CorruptData("Invalid versioned conversation envelope.")
    if any(field in value for field in _PATH_FIELDS - {"messages"}):
        raise CorruptData("Conflicting saved conversation metadata.")
    session = {
        **deepcopy(value),
        "schema_version": 2,
        "revision": messages["revision"],
        "messages": deepcopy(messages["records"]),
        "paths": deepcopy(messages["paths"]),
        "active_path_id": messages["active_path_id"],
    }
    validate_session(session)
    validate_operations(session)
    return cast(Session, session)


def encode_session(session: Session) -> dict[str, object]:
    """Build a v2 envelope that historical flat-list readers cannot consume."""
    version = session.get("schema_version")
    if version is None or (type(version) is int and version == 1):
        return deepcopy(session)
    validate_session(session)
    validate_operations(session)
    return {
        **{key: deepcopy(value) for key, value in session.items() if key not in _PATH_FIELDS},
        "messages": {
            "schema_version": 2,
            "revision": session["revision"],
            "records": deepcopy(session["messages"]),
            "paths": deepcopy(session["paths"]),
            "active_path_id": session["active_path_id"],
        },
    }
