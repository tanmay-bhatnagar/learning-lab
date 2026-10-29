"""Pure full-ledger validation and selected conversation-path transitions."""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Mapping
from typing import cast
from uuid import NAMESPACE_URL, UUID, uuid5

from lab.contracts import Message, Session
from lab.errors import CorruptData, InvalidInput

_SCHEMA_VERSION = 2
_LEGACY_MESSAGE_NAMESPACE = "learning-lab:legacy-message:v1"
_LEGACY_PATH_NAMESPACE = "learning-lab:legacy-path:v1"
_OPERATION_MESSAGE_NAMESPACE = "learning-lab:operation-message:v1"


def operation_message_id(operation_id: str, role: str) -> str:
    """Return the stable physical message ID for one accepted operation and role."""
    if not _is_uuid(operation_id) or not isinstance(role, str) or role not in {"user", "assistant"}:
        raise InvalidInput("A chat message identity needs a valid operation and role.")
    return str(uuid5(NAMESPACE_URL, f"{_OPERATION_MESSAGE_NAMESPACE}:{operation_id}:{role}"))


def upgrade_session(session: Session) -> Session:
    """Return a validated v2 copy or a deterministic in-memory projection of v1."""
    if not isinstance(session, dict):
        raise CorruptData("Invalid saved chat session.")
    version = session.get("schema_version")
    if version == _SCHEMA_VERSION and type(version) is int:
        validate_session(session)
        return cast(Session, copy.deepcopy(session))
    if version not in (None, 1) or (type(version) is not int and version is not None):
        raise CorruptData("Unsupported saved chat session version.")
    messages = session.get("messages")
    if not isinstance(messages, list):
        raise CorruptData("Invalid legacy chat messages.")

    original = copy.deepcopy(session)
    records: list[Message] = []
    path_ids: list[str] = []
    for index, value in enumerate(messages):
        if (
            not isinstance(value, dict)
            or not isinstance(value.get("role"), str)
            or not isinstance(value.get("content"), str)
        ):
            raise CorruptData("Invalid legacy chat message.")
        record = copy.deepcopy(value)
        record["id"] = _legacy_message_id(index, value)
        records.append(cast(Message, record))
        path_ids.append(record["id"])
    path_id = str(uuid5(NAMESPACE_URL, f"{_LEGACY_PATH_NAMESPACE}:{_canonical_json(original)}"))
    result = {
        **copy.deepcopy(session),
        "schema_version": _SCHEMA_VERSION,
        "revision": 0,
        "messages": records,
        "paths": [{"id": path_id, "message_ids": path_ids}],
        "active_path_id": path_id,
    }
    validate_session(result)
    return cast(Session, result)


def validate_session(session: Session) -> None:
    """Raise CorruptData when a v2 ledger, path, or origin reference is invalid."""
    if (
        not isinstance(session, dict)
        or type(session.get("schema_version")) is not int
        or session.get("schema_version") != _SCHEMA_VERSION
    ):
        raise CorruptData("Unsupported saved chat session version.")
    revision = session.get("revision")
    messages = session.get("messages")
    paths = session.get("paths")
    active_path_id = session.get("active_path_id")
    if type(revision) is not int or revision < 0 or not isinstance(messages, list) or not isinstance(paths, list):
        raise CorruptData("Invalid saved chat session metadata.")
    message_by_id: dict[str, Message] = {}
    for message in messages:
        if not isinstance(message, dict):
            raise CorruptData("Invalid saved chat message.")
        message_id = message.get("id")
        role, content = message.get("role"), message.get("content")
        if not _is_uuid(message_id) or message_id in message_by_id:
            raise CorruptData("Invalid or duplicate chat message identity.")
        if (
            not isinstance(role, str)
            or role not in {"user", "assistant", "system", "tool"}
            or not isinstance(content, str)
        ):
            raise CorruptData("Invalid saved chat message payload.")
        file_ids = message.get("file_ids")
        if file_ids is not None and (
            not isinstance(file_ids, list) or any(not isinstance(item, str) for item in file_ids)
        ):
            raise CorruptData("Invalid selected files on a saved chat message.")
        message_by_id[message_id] = cast(Message, message)

    path_by_id: dict[str, dict[str, object]] = {}
    for path in paths:
        if not isinstance(path, dict):
            raise CorruptData("Invalid saved chat path.")
        path_id, message_ids = path.get("id"), path.get("message_ids")
        if not _is_uuid(path_id) or path_id in path_by_id or not isinstance(message_ids, list):
            raise CorruptData("Invalid or duplicate saved chat path identity.")
        if any(not _is_uuid(message_id) or message_id not in message_by_id for message_id in message_ids):
            raise CorruptData("A saved chat path references a missing message.")
        if len(message_ids) != len(set(message_ids)):
            raise CorruptData("A saved chat path contains duplicate message references.")
        path_by_id[path_id] = cast(dict[str, object], path)
    if not _is_uuid(active_path_id) or active_path_id not in path_by_id:
        raise CorruptData("The active chat path is missing.")

    for path in path_by_id.values():
        origin = path.get("origin")
        if origin is None:
            continue
        if not isinstance(origin, dict):
            raise CorruptData("Invalid saved chat path origin.")
        parent_id = origin.get("path_id")
        question_id = origin.get("question_message_id")
        parent = path_by_id.get(parent_id) if isinstance(parent_id, str) else None
        if parent is None or not _is_uuid(question_id):
            raise CorruptData("A saved chat path has a missing origin.")
        parent_ids = cast(list[str], parent["message_ids"])
        if question_id not in parent_ids:
            raise CorruptData("A saved chat path origin question is outside its source path.")
        question_index = parent_ids.index(question_id)
        source_question = message_by_id[question_id]
        if source_question.get("role") != "user" or _is_generated_context(source_question):
            raise CorruptData("A saved chat path origin is not a learner question.")
        candidate_ids = cast(list[str], path["message_ids"])
        prefix = parent_ids[:question_index]
        if len(candidate_ids) <= len(prefix) or candidate_ids[: len(prefix)] != prefix:
            raise CorruptData("A candidate chat path does not preserve its source prefix.")
        replacement = message_by_id[candidate_ids[len(prefix)]]
        if (
            replacement.get("role") != "user"
            or _is_generated_context(replacement)
            or candidate_ids[len(prefix)] == question_id
        ):
            raise CorruptData("A candidate chat path has no replacement learner question.")
    _validate_acyclic_origins(path_by_id)


def session_revision(session: Session) -> str:
    """Return the opaque SHA-256 revision for the complete canonical session."""
    return hashlib.sha256(_canonical_json(session).encode("utf-8")).hexdigest()


def active_messages(session: Session, path_id: str | None = None) -> list[Message]:
    """Return copies of messages referenced by the selected continuation."""
    current = upgrade_session(session)
    selected_path_id = path_id if path_id is not None else current["active_path_id"]
    path = _find_path(current, selected_path_id)
    messages = _messages_by_id(current)
    return [copy.deepcopy(messages[message_id]) for message_id in path["message_ids"]]


def prefix_before(session: Session, path_id: str, target_message_id: str) -> list[Message]:
    """Return the selected path prefix strictly before an ordinary learner question."""
    current = upgrade_session(session)
    path = _find_path(current, path_id)
    message_ids = path["message_ids"]
    if target_message_id not in message_ids:
        raise InvalidInput("The selected question is no longer on this conversation path.")
    target = _messages_by_id(current)[target_message_id]
    if target.get("role") != "user" or _is_generated_context(target):
        raise InvalidInput("Choose a learner question to create another answer version.")
    index = message_ids.index(target_message_id)
    messages = _messages_by_id(current)
    return [copy.deepcopy(messages[message_id]) for message_id in message_ids[:index]]


def start_candidate(
    session: Session,
    *,
    source_path_id: str,
    target_message_id: str,
    question_message: Message,
    path_id: str,
) -> Session:
    """Append an accepted edited question and its inactive candidate continuation."""
    current = upgrade_session(session)
    source_path = _find_path(current, source_path_id)
    prefix_before(current, source_path_id, target_message_id)
    target_index = source_path["message_ids"].index(target_message_id)
    if not isinstance(question_message, dict) or question_message.get("role") != "user":
        raise InvalidInput("A candidate must start with the accepted learner question.")
    new_id = question_message.get("id")
    marker = question_message.get("chat_operation")
    if not _is_uuid(new_id) or new_id in _messages_by_id(current):
        raise InvalidInput("The candidate question has an invalid or reused message identity.")
    if (
        not isinstance(question_message.get("content"), str)
        or not isinstance(question_message.get("file_ids"), list)
        or any(not isinstance(item, str) for item in question_message["file_ids"])
        or not _valid_running_operation(marker)
    ):
        raise InvalidInput("The candidate question is not a valid accepted chat operation.")
    existing_operations = _operation_identities(current)
    operation_id = cast(dict[str, str], marker)["operation_id"]
    turn_id = cast(dict[str, str], marker)["turn_id"]
    if operation_id in existing_operations or turn_id in existing_operations.values():
        raise InvalidInput("The candidate question reuses a chat operation identity.")
    if not _is_uuid(path_id) or any(path.get("id") == path_id for path in current["paths"]):
        raise InvalidInput("The candidate path identity is invalid or already exists.")
    candidate_path = {
        "id": path_id,
        "origin": {"path_id": source_path_id, "question_message_id": target_message_id},
        "message_ids": [*source_path["message_ids"][:target_index], new_id],
    }
    result = {
        **current,
        "revision": current["revision"] + 1,
        "messages": [*current["messages"], copy.deepcopy(question_message)],
        "paths": [*current["paths"], candidate_path],
    }
    validate_session(result)
    return cast(Session, result)


def append_to_path(session: Session, path_id: str, message_id: str) -> Session:
    """Attach one existing full-ledger message to a path without copying its content."""
    current = upgrade_session(session)
    path = _find_path(current, path_id)
    messages = _messages_by_id(current)
    if message_id not in messages:
        raise InvalidInput("The message is not present in this conversation ledger.")
    if message_id in path["message_ids"]:
        return cast(Session, copy.deepcopy(current))
    result = _replace_path_messages(current, path_id, [*path["message_ids"], message_id])
    validate_session(result)
    return result


def append_to_active_path(session: Session, message_id: str) -> Session:
    """Attach an existing full-ledger message to the active path idempotently."""
    current = upgrade_session(session)
    return append_to_path(current, current["active_path_id"], message_id)


def publish_candidate(session: Session, path_id: str, assistant: Message) -> Session:
    """Append a linked complete assistant to its candidate and select that path."""
    current = upgrade_session(session)
    path = _find_path(current, path_id)
    if path.get("origin") is None or not path["message_ids"]:
        raise InvalidInput("Only a generated candidate path can be published.")
    assistant_id = assistant.get("id")
    if not _is_uuid(assistant_id) or assistant_id in _messages_by_id(current):
        raise InvalidInput("The candidate assistant has an invalid or reused message identity.")
    if assistant.get("role") != "assistant" or not isinstance(assistant.get("content"), str):
        raise InvalidInput("A candidate publication must be an assistant message.")
    if assistant.get("incomplete") is True:
        raise InvalidInput("An incomplete answer cannot select a candidate path.")
    messages = _messages_by_id(current)
    linked_user = messages[path["message_ids"][-1]]
    marker = linked_user.get("chat_operation")
    if (
        linked_user.get("role") != "user"
        or not isinstance(marker, dict)
        or marker.get("status") != "completed"
        or assistant.get("operation_id") != marker.get("operation_id")
        or assistant.get("turn_id") != marker.get("turn_id")
    ):
        raise InvalidInput("The candidate answer does not match its completed accepted question.")
    paths = [
        {**item, "message_ids": [*item["message_ids"], assistant_id]} if item.get("id") == path_id else item
        for item in current["paths"]
    ]
    selected = {
        **current,
        "revision": current["revision"] + 1,
        "messages": [*current["messages"], copy.deepcopy(assistant)],
        "paths": paths,
        "active_path_id": path_id,
    }
    validate_session(selected)
    return cast(Session, selected)


def select_path(session: Session, path_id: str) -> Session:
    """Return a copy with an existing path selected, without model or storage work."""
    current = upgrade_session(session)
    _find_path(current, path_id)
    if current["active_path_id"] == path_id:
        return cast(Session, copy.deepcopy(current))
    result = {**current, "revision": current["revision"] + 1, "active_path_id": path_id}
    validate_session(result)
    return cast(Session, result)


def _replace_path_messages(session: Session, path_id: str, message_ids: list[str]) -> Session:
    paths = [{**path, "message_ids": message_ids} if path.get("id") == path_id else path for path in session["paths"]]
    return cast(Session, {**session, "revision": session["revision"] + 1, "paths": paths})


def _find_path(session: Session, path_id: str) -> dict[str, object]:
    for path in session["paths"]:
        if path.get("id") == path_id:
            return cast(dict[str, object], path)
    raise InvalidInput("The selected conversation path no longer exists.")


def _messages_by_id(session: Session) -> dict[str, Message]:
    return {cast(str, message["id"]): message for message in session["messages"]}


def _operation_identities(session: Session) -> dict[str, str]:
    values: dict[str, str] = {}
    for message in session["messages"]:
        marker = message.get("chat_operation")
        if isinstance(marker, dict):
            operation_id, turn_id = marker.get("operation_id"), marker.get("turn_id")
            if isinstance(operation_id, str) and isinstance(turn_id, str):
                values[operation_id] = turn_id
    return values


def _valid_running_operation(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    return (
        type(value.get("schema_version")) is int
        and value.get("schema_version") == 1
        and _is_uuid(value.get("operation_id"))
        and _is_uuid(value.get("turn_id"))
        and value.get("status") == "running"
    )


def _legacy_message_id(index: int, message: Mapping[str, object]) -> str:
    role = message.get("role")
    operation = message.get("chat_operation")
    operation_id = operation.get("operation_id") if isinstance(operation, dict) else message.get("operation_id")
    if isinstance(operation_id, str) and _is_uuid(operation_id):
        identity = f"operation:{operation_id}:{role}"
    else:
        summary_import = message.get("summary_import")
        prerequisite_import = message.get("prerequisite_import")
        summary_id = summary_import.get("import_id") if isinstance(summary_import, dict) else None
        prerequisite_id = prerequisite_import.get("import_id") if isinstance(prerequisite_import, dict) else None
        import_id = summary_id or prerequisite_id
        identity = (
            f"import:{import_id}:{role}"
            if isinstance(import_id, str) and import_id
            else f"legacy:{index}:{role}:{message.get('content', '')}"
        )
    return str(uuid5(NAMESPACE_URL, f"{_LEGACY_MESSAGE_NAMESPACE}:{identity}"))


def _is_generated_context(message: Message) -> bool:
    return "summary_import" in message or "prerequisite_import" in message


def _validate_acyclic_origins(paths: dict[str, dict[str, object]]) -> None:
    for path_id in paths:
        ancestors: set[str] = set()
        current_id = path_id
        while True:
            path = paths[current_id]
            origin = path.get("origin")
            if origin is None:
                break
            parent_id = cast(str, origin["path_id"])
            if parent_id in ancestors or parent_id == path_id:
                raise CorruptData("Saved chat path origins contain a cycle.")
            ancestors.add(current_id)
            current_id = parent_id


def _is_uuid(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        return str(UUID(value)) == value
    except ValueError:
        return False


def _canonical_json(value: object) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError, RecursionError) as error:
        raise CorruptData("Saved chat session cannot be represented canonically.") from error
