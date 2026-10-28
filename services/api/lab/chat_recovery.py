"""Reconcile exact chat operation links with their topic-local query traces."""

from __future__ import annotations

from pathlib import Path
from lab.chat_operations import validate_operations
from lab.contracts import Message, Session
from lab.query_traces import TraceIdentityConflict, finalize, get_trace, trace_path
from lab.storage import Store


def recover_chat_session(store: Store, topic: str, conversation_id: str, *, now: str) -> Session:
    """Repair only exact linked operations while the caller holds the topic lease."""
    topic_path = store.topic(topic)
    store.conversation(topic, conversation_id)
    session = store.session(topic, conversation_id)
    operations = validate_operations(session)
    messages = [dict(message) for message in session.get("messages", [])]
    user_indexes: dict[str, int] = {}
    assistants: dict[str, tuple[int, Message]] = {}
    for index, message in enumerate(messages):
        marker = message.get("chat_operation")
        if isinstance(marker, dict):
            user_indexes[marker["operation_id"]] = index
        operation_id = message.get("operation_id")
        if message.get("role") == "assistant" and isinstance(operation_id, str):
            assistants[operation_id] = (index, message)
    trace_repairs: list[dict[str, object]] = []
    changed = False
    path = trace_path(topic_path)

    for operation in operations:
        operation_id = operation["operation_id"]
        assistant_entry = assistants.get(operation_id)
        assistant_index = assistant_entry[0] if assistant_entry else None
        assistant = assistant_entry[1] if assistant_entry else None
        status = operation["status"]
        if status == "running":
            status = (
                "interrupted" if assistant is None else ("incomplete" if assistant.get("incomplete") else "completed")
            )
        trace, lookup_warning = _get_operation_trace(path, topic, conversation_id, operation_id)
        warning = lookup_warning or _trace_warning(trace, status)
        index = user_indexes[operation_id]
        updated_marker = {**operation, "status": status}
        if warning is not None:
            updated_marker["recovery_warning"] = warning
        else:
            updated_marker.pop("recovery_warning", None)
        if updated_marker != messages[index].get("chat_operation"):
            messages[index]["chat_operation"] = updated_marker
            changed = True
        if trace is not None and trace.get("status") == "started":
            trace_repairs.append(
                (
                    index,
                    _repaired_trace(
                        trace,
                        status,
                        now,
                        user_index=index,
                        assistant_index=assistant_index,
                        assistant=assistant,
                    ),
                )
            )

    for index, repaired in trace_repairs:
        try:
            finalize(path, repaired)
        except OSError:
            marker = dict(messages[index]["chat_operation"])
            marker["recovery_warning"] = "trace_unavailable"
            messages[index]["chat_operation"] = marker
            changed = True
    result: Session = {**session, "messages": messages}
    if changed:
        store.save_session(topic, result, conversation_id)
    return result


def _get_operation_trace(
    path: Path, topic: str, conversation_id: str, operation_id: str
) -> tuple[dict[str, object] | None, str | None]:
    try:
        return get_trace(path, topic_id=topic, conversation_id=conversation_id, operation_id=operation_id), None
    except TraceIdentityConflict:
        return None, "conflicting_trace"


def _trace_warning(trace: dict[str, object] | None, status: str) -> str | None:
    if trace is None:
        return "missing_trace"
    trace_status = trace.get("status")
    if trace_status == "started":
        return None
    compatible = {
        "completed": {"completed"},
        "incomplete": {"cancelled", "error"},
        "interrupted": {"error", "cancelled"},
    }
    return None if trace_status in compatible.get(status, set()) else "conflicting_trace"


def _repaired_trace(
    trace: dict[str, object],
    status: str,
    now: str,
    *,
    user_index: int,
    assistant_index: int | None,
    assistant: Message | None,
) -> dict[str, object]:
    updates = {
        "user_saved": True,
        "assistant_saved": assistant_index is not None,
        "user_message_index": user_index,
        "assistant_message_index": assistant_index,
        "reconciled": True,
        "recovered_at": now,
        "output_chars": len(assistant.get("content", "")) if assistant else 0,
        "thinking_chars": len(assistant.get("thinking", "")) if assistant else 0,
    }
    complete = status == "completed"
    error = None
    if not complete:
        error = {
            "stage": "generation",
            "code": "incomplete_saved" if status == "incomplete" else "interrupted",
            "summary": (
                "An incomplete assistant message was saved."
                if status == "incomplete"
                else "Chat stopped before an answer was saved."
            ),
        }
    return {
        **trace,
        **updates,
        "status": "completed" if complete else "error",
        "finished_at": now,
        "stage": "complete" if complete else "generation",
        "total_ms": None,
        "error": error,
    }
