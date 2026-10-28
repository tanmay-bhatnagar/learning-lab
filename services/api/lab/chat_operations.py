"""Pure identity and publication transitions for newly accepted chat turns."""

from __future__ import annotations

from uuid import UUID

from lab.contracts import ChatOperation, Message, Session
from lab.errors import CorruptData

_STATUSES = frozenset({"running", "completed", "incomplete", "interrupted"})


def validate_operations(session: Session) -> tuple[ChatOperation, ...]:
    """Validate additive operation links while leaving legacy unlinked messages valid."""
    messages = session.get("messages", [])
    if not isinstance(messages, list):
        raise CorruptData("Invalid chat operation links in the saved conversation.")

    operations: list[ChatOperation] = []
    by_id: dict[str, ChatOperation] = {}
    turns: set[str] = set()
    for message in messages:
        if not isinstance(message, dict):
            raise CorruptData("Invalid chat operation links in the saved conversation.")
        marker = message.get("chat_operation")
        if marker is not None:
            if message.get("role") != "user" or not _valid_operation(marker):
                raise CorruptData("Invalid chat operation marker in the saved conversation.")
            operation = marker
            operation_id = operation["operation_id"]
            turn_id = operation["turn_id"]
            if operation_id in by_id or turn_id in turns:
                raise CorruptData("Duplicate chat operation identity in the saved conversation.")
            by_id[operation_id] = operation
            turns.add(turn_id)
            operations.append(operation)

    linked_operations: set[str] = set()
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
        operation = by_id.get(operation_id)
        if operation is None or operation["turn_id"] != turn_id or operation_id in linked_operations:
            raise CorruptData("Missing, mismatched, or duplicate assistant operation link.")
        linked_operations.add(operation_id)

    for operation in operations:
        linked = operation["operation_id"] in linked_operations
        status = operation["status"]
        if (status == "running" and linked) or (status == "completed" and not linked):
            raise CorruptData("Chat operation status conflicts with its saved assistant message.")
        if status == "completed":
            assistant = next(
                message for message in messages if message.get("operation_id") == operation["operation_id"]
            )
            if assistant.get("incomplete") is True:
                raise CorruptData("Completed chat operation links an incomplete assistant message.")
        if status in {"incomplete", "interrupted"} and linked:
            assistant = next(
                message for message in messages if message.get("operation_id") == operation["operation_id"]
            )
            if status == "incomplete" and assistant.get("incomplete") is not True:
                raise CorruptData("Incomplete chat operation links a complete assistant message.")
            if status == "interrupted":
                raise CorruptData("Interrupted chat operation unexpectedly links an assistant message.")
    return tuple(operations)


def operation_for_id(session: Session, operation_id: str) -> ChatOperation | None:
    """Return the exact validated operation marker, or ``None`` for a legacy session."""
    return next(
        (operation for operation in validate_operations(session) if operation["operation_id"] == operation_id), None
    )


def accept_operation(
    session: Session,
    content: str,
    file_ids: list[str],
    operation_id: str,
    turn_id: str,
) -> Session:
    """Append the accepted user and its running identity in one session transition."""
    operations = validate_operations(session)
    _require_uuid(operation_id, "operation")
    _require_uuid(turn_id, "turn")
    if any(operation["operation_id"] == operation_id or operation["turn_id"] == turn_id for operation in operations):
        raise CorruptData("Duplicate chat operation identity in the saved conversation.")
    messages = [
        *session.get("messages", []),
        {
            "role": "user",
            "content": content,
            "file_ids": list(file_ids),
            "chat_operation": {
                "schema_version": 1,
                "operation_id": operation_id,
                "turn_id": turn_id,
                "status": "running",
            },
        },
    ]
    return {**session, "messages": messages}


def publish_operation(session: Session, assistant: Message, operation_id: str) -> Session:
    """Append one linked assistant and atomically update the accepted user status."""
    operation = operation_for_id(session, operation_id)
    if operation is None or operation["status"] != "running":
        raise CorruptData("Chat publication has no running accepted operation.")
    if assistant.get("role") != "assistant":
        raise CorruptData("Chat operation publication must be an assistant message.")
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
    messages.append({**assistant, "operation_id": operation_id, "turn_id": operation["turn_id"]})
    return {**session, "messages": messages}


def _valid_operation(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    operation_id = value.get("operation_id")
    turn_id = value.get("turn_id")
    return (
        value.get("schema_version") == 1
        and isinstance(operation_id, str)
        and _is_uuid(operation_id)
        and isinstance(turn_id, str)
        and _is_uuid(turn_id)
        and value.get("status") in _STATUSES
    )


def _is_uuid(value: str) -> bool:
    try:
        return str(UUID(value)) == value
    except ValueError:
        return False


def _require_uuid(value: str, label: str) -> None:
    if not isinstance(value, str) or not _is_uuid(value):
        raise CorruptData(f"Invalid chat {label} identity.")
