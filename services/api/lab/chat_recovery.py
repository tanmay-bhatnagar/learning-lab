"""Reconcile exact chat operation links with their topic-local query traces."""

from __future__ import annotations

from pathlib import Path

from lab.chat_operations import assistant_for_operation, validate_operations
from lab.contracts import Session
from lab.query_traces import TraceIdentityConflict, finalize, finalize_record, get_trace, trace_path
from lab.storage import Store


def recover_chat_session(store: Store, topic: str, conversation_id: str, *, now: str) -> Session:
    """Repair only exact linked operations while the caller holds the topic lease."""
    topic_path = store.topic(topic)
    store.conversation(topic, conversation_id)
    session = store.session(topic, conversation_id)
    operations = validate_operations(session)
    messages = [dict(message) for message in session.get("messages", [])]
    user_indexes = {
        operation["operation_id"]: index
        for index, message in enumerate(messages)
        if message.get("role") == "user" and isinstance(message.get("chat_operation"), dict)
        for operation in operations
        if message["chat_operation"].get("operation_id") == operation["operation_id"]
    }
    trace_repairs: list[dict[str, object]] = []
    changed = False
    path = trace_path(topic_path)

    for operation in operations:
        operation_id = operation["operation_id"]
        assistant = assistant_for_operation(session, operation_id)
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
            trace_repairs.append(_repaired_trace(trace, status, now, assistant is not None))

    for repaired in trace_repairs:
        finalize(path, repaired)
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


def _repaired_trace(trace: dict[str, object], status: str, now: str, assistant_saved: bool) -> dict[str, object]:
    if status == "completed":
        return finalize_record(
            trace,
            status="completed",
            now=now,
            stage="complete",
            total_ms=0,
            user_saved=True,
            assistant_saved=assistant_saved,
        )
    if status == "incomplete":
        return finalize_record(
            trace,
            status="cancelled",
            now=now,
            stage="generation",
            total_ms=0,
            user_saved=True,
            assistant_saved=assistant_saved,
        )
    return finalize_record(
        trace,
        status="error",
        now=now,
        stage="generation",
        total_ms=0,
        error={"stage": "generation", "code": "interrupted", "summary": "Chat stopped before an answer was saved."},
        user_saved=True,
        assistant_saved=False,
    )
