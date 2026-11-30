"""Pure identity and publication transitions for newly accepted chat turns."""

from __future__ import annotations

import re
from typing import cast
from uuid import UUID

from lab.chat_paths import append_to_path, operation_message_id, publish_candidate, validate_session
from lab.contracts import ChatOperation, Message, Session
from lab.errors import Conflict, CorruptData, InvalidInput

_STATUSES = frozenset({"running", "completed", "incomplete", "interrupted"})
_RECOVERY_WARNINGS = frozenset({"missing_trace", "conflicting_trace", "trace_unavailable"})


def validate_operations(session: Session) -> tuple[ChatOperation, ...]:
    """Validate additive operation links while leaving legacy unlinked messages valid."""
    if not isinstance(session, dict):
        raise CorruptData("Invalid chat operation links in the saved conversation.")
    is_v2 = session.get("schema_version") == 2
    if is_v2:
        validate_session(session)
    messages = session.get("messages", [])
    if not isinstance(messages, list):
        raise CorruptData("Invalid chat operation links in the saved conversation.")

    operations: list[ChatOperation] = []
    by_id: dict[str, ChatOperation] = {}
    turns: set[str] = set()
    requests: set[str] = set()
    for message in messages:
        if not isinstance(message, dict):
            raise CorruptData("Invalid chat operation links in the saved conversation.")
        marker = message.get("chat_operation")
        if marker is not None:
            if message.get("role") != "user" or not _valid_operation(marker):
                raise CorruptData("Invalid chat operation marker in the saved conversation.")
            if not isinstance(message.get("content"), str):
                raise CorruptData("Invalid user content on a chat operation message.")
            file_ids = message.get("file_ids")
            if not isinstance(file_ids, list) or not all(isinstance(file_id, str) for file_id in file_ids):
                raise CorruptData("Invalid selected files on a chat operation message.")
            operation = dict(marker)
            operation_id = operation["operation_id"]
            turn_id = operation["turn_id"]
            if operation_id in by_id or turn_id in turns:
                raise CorruptData("Duplicate chat operation identity in the saved conversation.")
            if is_v2 and operation["status"] == "running" and not isinstance(operation.get("path_id"), str):
                raise CorruptData("A running versioned chat operation has no path identity.")
            request = operation.get("reprocessing")
            if request is not None:
                request_id = request["request_id"]
                if request_id in requests:
                    raise CorruptData("Duplicate reprocessing request identity in the saved conversation.")
                requests.add(request_id)
            if is_v2 and operation.get("path_id") is not None:
                _validate_operation_path(session, message, operation)
            by_id[operation_id] = operation
            turns.add(turn_id)
            operations.append(operation)

    assistant_by_operation: dict[str, Message] = {}
    for message in messages:
        operation_id = message.get("operation_id")
        turn_id = message.get("turn_id")
        if operation_id is None and turn_id is None:
            continue
        if (
            message.get("role") != "assistant"
            or not isinstance(operation_id, str)
            or not _is_uuid(operation_id)
            or not isinstance(turn_id, str)
            or not _is_uuid(turn_id)
        ):
            raise CorruptData("Invalid assistant operation link in the saved conversation.")
        if not isinstance(message.get("content"), str) or (
            "incomplete" in message and not isinstance(message["incomplete"], bool)
        ):
            raise CorruptData("Invalid assistant payload on a chat operation message.")
        operation = by_id.get(operation_id)
        if operation is None or operation["turn_id"] != turn_id or operation_id in assistant_by_operation:
            raise CorruptData("Missing, mismatched, or duplicate assistant operation link.")
        assistant_by_operation[operation_id] = message

    for operation in operations:
        assistant = assistant_by_operation.get(operation["operation_id"])
        linked = assistant is not None
        status = operation["status"]
        if status == "completed" and not linked:
            raise CorruptData("Chat operation status conflicts with its saved assistant message.")
        if status == "completed" and assistant is not None and assistant.get("incomplete") is True:
            raise CorruptData("Completed chat operation links an incomplete assistant message.")
        if status in {"incomplete", "interrupted"} and linked:
            if status == "incomplete" and assistant is not None and assistant.get("incomplete") is not True:
                raise CorruptData("Incomplete chat operation links a complete assistant message.")
            if status == "interrupted":
                raise CorruptData("Interrupted chat operation unexpectedly links an assistant message.")
        if status == "incomplete" and not linked:
            raise CorruptData("Incomplete chat operation has no saved assistant message.")
        if is_v2 and assistant is not None and operation.get("path_id") is not None:
            path = _path_for_id(session, operation["path_id"])
            if (
                assistant.get("id") != operation_message_id(operation["operation_id"], "assistant")
                or assistant.get("id") not in path["message_ids"]
            ):
                raise CorruptData("A saved assistant is outside its accepted conversation path.")
    return tuple(dict(operation) for operation in operations)


def assistant_for_operation(session: Session, operation_id: str) -> Message | None:
    """Return the unique validated assistant linked to this operation, if it exists."""
    validate_operations(session)
    matches = [
        message
        for message in session.get("messages", [])
        if message.get("role") == "assistant" and message.get("operation_id") == operation_id
    ]
    return dict(matches[0]) if matches else None


def operation_for_id(session: Session, operation_id: str) -> ChatOperation | None:
    """Return the exact validated operation marker, or ``None`` for a legacy session."""
    return next(
        (operation for operation in validate_operations(session) if operation["operation_id"] == operation_id), None
    )


def operation_for_request(session: Session, request_id: str, payload_sha256: str) -> ChatOperation | None:
    """Resolve an exact accepted reprocessing request or reject ID reuse with another payload."""
    _require_uuid(request_id, "reprocessing request")
    if not isinstance(payload_sha256, str) or re.fullmatch(r"[0-9a-f]{64}", payload_sha256) is None:
        raise InvalidInput("The reprocessing payload fingerprint is invalid.")
    for operation in validate_operations(session):
        identity = operation.get("reprocessing")
        if not isinstance(identity, dict) or identity["request_id"] != request_id:
            continue
        if identity["payload_sha256"] != payload_sha256:
            raise Conflict("This reprocessing request ID was already accepted with different inputs.")
        return operation
    return None


def accept_operation(
    session: Session,
    content: str,
    file_ids: list[str],
    operation_id: str,
    turn_id: str,
    *,
    path_id: str | None = None,
) -> Session:
    """Append the accepted user and its running identity in one session transition."""
    operations = validate_operations(session)
    _require_uuid(operation_id, "operation")
    _require_uuid(turn_id, "turn")
    if (
        not isinstance(content, str)
        or not isinstance(file_ids, list)
        or not all(isinstance(file_id, str) for file_id in file_ids)
    ):
        raise CorruptData("Invalid accepted user payload for a chat operation.")
    if any(operation["operation_id"] == operation_id or operation["turn_id"] == turn_id for operation in operations):
        raise CorruptData("Duplicate chat operation identity in the saved conversation.")
    is_v2 = session.get("schema_version") == 2
    if is_v2:
        active_path_id = session.get("active_path_id")
        if not isinstance(path_id, str) or path_id != active_path_id:
            raise Conflict("The selected conversation path changed; refresh before sending.")
        _path_for_id(session, path_id)
        message_id = operation_message_id(operation_id, "user")
        if any(message.get("id") == message_id for message in session["messages"]):
            raise CorruptData("Chat operation message identity already exists.")
    elif path_id is not None:
        raise InvalidInput("Path selection is only supported for versioned conversations.")
    marker: ChatOperation = {
        "schema_version": 1,
        "operation_id": operation_id,
        "turn_id": turn_id,
        "status": "running",
    }
    if is_v2:
        marker["path_id"] = path_id
        user_message: Message = {
            "id": message_id,
            "role": "user",
            "content": content,
            "file_ids": list(file_ids),
            "chat_operation": marker,
        }
    else:
        user_message = {
            "role": "user",
            "content": content,
            "file_ids": list(file_ids),
            "chat_operation": marker,
        }
    messages = [
        *session.get("messages", []),
        user_message,
    ]
    accepted: Session = {**session, "messages": messages}
    if is_v2:
        accepted = append_to_path(accepted, cast(str, path_id), cast(str, user_message["id"]))
        validate_operations(accepted)
    return accepted


def publish_operation(session: Session, assistant: Message, operation_id: str) -> Session:
    """Append one linked assistant and atomically update the accepted user status."""
    operation = operation_for_id(session, operation_id)
    if operation is None or operation["status"] != "running":
        raise CorruptData("Chat publication has no running accepted operation.")
    if assistant.get("role") != "assistant":
        raise CorruptData("Chat operation publication must be an assistant message.")
    if not isinstance(assistant.get("content"), str):
        raise CorruptData("Chat operation assistant content must be text.")
    if assistant_for_operation(session, operation_id) is not None:
        raise CorruptData("Chat operation already has a saved assistant message.")
    if assistant.get("operation_id") not in {None, operation_id}:
        raise CorruptData("Chat publication operation ID does not match the accepted turn.")
    if assistant.get("turn_id") not in {None, operation["turn_id"]}:
        raise CorruptData("Chat publication turn ID does not match the accepted turn.")
    incomplete = assistant.get("incomplete", False)
    if not isinstance(incomplete, bool):
        raise CorruptData("Invalid incomplete status on the chat assistant message.")

    messages = list(session.get("messages", []))
    user_index = next(
        index
        for index, message in enumerate(messages)
        if message.get("role") == "user"
        and isinstance(message.get("chat_operation"), dict)
        and message["chat_operation"].get("operation_id") == operation_id
    )
    user = dict(messages[user_index])
    user["chat_operation"] = {
        **operation,
        "status": "incomplete" if incomplete else "completed",
    }
    messages[user_index] = user
    is_v2 = session.get("schema_version") == 2
    if not is_v2:
        messages.append({**assistant, "operation_id": operation_id, "turn_id": operation["turn_id"]})
        return {**session, "messages": messages}

    path_id = operation.get("path_id")
    if not isinstance(path_id, str):
        raise CorruptData("A versioned chat operation has no path identity.")
    assistant_id = operation_message_id(operation_id, "assistant")
    if any(message.get("id") == assistant_id for message in messages):
        raise CorruptData("Chat operation assistant identity already exists.")
    linked_assistant: Message = {
        **assistant,
        "id": assistant_id,
        "operation_id": operation_id,
        "turn_id": operation["turn_id"],
    }
    updated: Session = {**session, "messages": messages}
    if incomplete:
        updated = {**updated, "messages": [*messages, linked_assistant]}
        updated = append_to_path(updated, path_id, assistant_id)
    elif operation.get("reprocessing") is not None:
        updated = publish_candidate(updated, path_id, linked_assistant)
    else:
        updated = {**updated, "messages": [*messages, linked_assistant]}
        updated = append_to_path(updated, path_id, assistant_id)
    validate_operations(updated)
    return updated


def _valid_operation(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    operation_id = value.get("operation_id")
    turn_id = value.get("turn_id")
    warning = value.get("recovery_warning")
    path_id = value.get("path_id")
    reprocessing = value.get("reprocessing")
    return (
        type(value.get("schema_version")) is int
        and value.get("schema_version") == 1
        and isinstance(operation_id, str)
        and _is_uuid(operation_id)
        and isinstance(turn_id, str)
        and _is_uuid(turn_id)
        and isinstance(value.get("status"), str)
        and value.get("status") in _STATUSES
        and ("recovery_warning" not in value or isinstance(warning, str) and warning in _RECOVERY_WARNINGS)
        and ("path_id" not in value or isinstance(path_id, str) and _is_uuid(path_id))
        and ("reprocessing" not in value or _valid_reprocessing(reprocessing))
    )


def _valid_reprocessing(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    return (
        set(value) == {"request_id", "payload_sha256", "origin_message_id", "origin_path_id", "candidate_path_id"}
        and isinstance(value.get("request_id"), str)
        and _is_uuid(value["request_id"])
        and isinstance(value.get("payload_sha256"), str)
        and re.fullmatch(r"[0-9a-f]{64}", value["payload_sha256"]) is not None
        and all(
            isinstance(value.get(field), str) and _is_uuid(value[field])
            for field in ("origin_message_id", "origin_path_id", "candidate_path_id")
        )
    )


def _validate_operation_path(session: Session, message: Message, operation: ChatOperation) -> None:
    path_id = operation.get("path_id")
    if not isinstance(path_id, str):
        raise CorruptData("A saved chat operation has an invalid path identity.")
    path = _path_for_id(session, path_id)
    message_id = message.get("id")
    if not isinstance(message_id, str) or message_id != operation_message_id(operation["operation_id"], "user"):
        raise CorruptData("A saved chat operation has an invalid user message identity.")
    if message_id not in path["message_ids"]:
        raise CorruptData("A saved chat operation user is outside its accepted conversation path.")
    identity = operation.get("reprocessing")
    if identity is not None:
        origin = path.get("origin")
        if (
            not isinstance(origin, dict)
            or path_id != identity["candidate_path_id"]
            or origin.get("path_id") != identity["origin_path_id"]
            or origin.get("question_message_id") != identity["origin_message_id"]
        ):
            raise CorruptData("A reprocessing operation does not match its candidate path origin.")


def _path_for_id(session: Session, path_id: str) -> dict[str, object]:
    for path in session.get("paths", []):
        if path.get("id") == path_id:
            return path
    raise CorruptData("A saved chat operation references a missing conversation path.")


def _is_uuid(value: str) -> bool:
    if not isinstance(value, str):
        return False
    try:
        return str(UUID(value)) == value
    except ValueError:
        return False


def _require_uuid(value: str, label: str) -> None:
    if not isinstance(value, str) or not _is_uuid(value):
        raise CorruptData(f"Invalid chat {label} identity.")
