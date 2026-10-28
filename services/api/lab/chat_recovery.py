"""Reconcile exact chat operation links with their topic-local query traces."""

from __future__ import annotations

from pathlib import Path
from lab.chat_operations import validate_operations
from lab.contracts import Message, Session, StoreProtocol
from lab.errors import CorruptData
from lab.query_traces import TraceIdentityConflict, finalize, get_trace, trace_path


def recover_chat_session(store: StoreProtocol, topic: str, conversation_id: str, *, now: str) -> Session:
    """Repair only exact linked operations while the caller holds the topic lease."""
    topic_path = store.topic(topic)
    store.conversation(topic, conversation_id)
    session = store.session(topic, conversation_id)
    if not isinstance(session, dict) or not isinstance(session.get("messages"), list):
        raise CorruptData("Invalid saved chat session; restore a backup before retrying.")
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
    trace_repairs: list[tuple[int, dict[str, object]]] = []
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
        if trace is not None and trace.get("status") == "started":
            user_message = messages[index]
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
                        user_message=user_message,
                    ),
                )
            )

    for index, repaired in trace_repairs:
        try:
            finalize(path, repaired)
        except OSError:
            marker = dict(messages[index]["chat_operation"])
            marker["recovery_warning"] = "trace_unavailable"
            if marker != messages[index].get("chat_operation"):
                messages[index]["chat_operation"] = marker
    result: Session = {**session, "messages": messages}
    if messages != session.get("messages", []):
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
    user_message: Message,
) -> dict[str, object]:
    retrieval = assistant.get("retrieval") if assistant and isinstance(assistant.get("retrieval"), dict) else None
    recovered_model = assistant.get("model") if assistant and isinstance(assistant.get("model"), str) else None
    retrieval_mode = _known_retrieval_mode(retrieval.get("mode") if retrieval else None)
    recovered_citations = _recovered_citations(retrieval.get("citations") if retrieval else None)
    evidence_search_requested = "evidence_search" in trace or bool(
        retrieval is not None and "evidence_search" in retrieval
    )
    unavailable = {
        "retrieved_chunks",
        "retained_chunks",
        "retrieval_ranks",
        "prompt_budget",
        "context_used",
        "final_context",
        "embedding_model",
        "retrieval_top_k",
        "retrieval_ms",
        "preflight_ms",
        "generation_ms",
        "first_output_ms",
        "total_ms",
    }
    if retrieval_mode is None:
        unavailable.add("retrieval_mode")
    if recovered_model is None:
        unavailable.add("recovered_model")
    if recovered_citations is None:
        unavailable.add("recovered_citations")
    if evidence_search_requested:
        unavailable.update({"evidence_search", "generation_count", "lookup_count"})
    saved_content = assistant.get("content") if assistant else None
    saved_thinking = assistant.get("thinking") if assistant else None
    output_chars = len(saved_content) if isinstance(saved_content, str) else None
    thinking_chars = len(saved_thinking) if isinstance(saved_thinking, str) else None
    actual_model = trace.get("actual_model")
    if not isinstance(actual_model, str) or not actual_model:
        actual_model = None
        unavailable.add("actual_model")
    if output_chars is None:
        unavailable.add("output_chars")
    if thinking_chars is None:
        unavailable.add("thinking_chars")
    updates = {
        "user_saved": True,
        "assistant_saved": assistant_index is not None,
        "user_message_index": user_index,
        "assistant_message_index": assistant_index,
        "reconciled": True,
        "recovered_at": now,
        "output_chars": output_chars,
        "thinking_chars": thinking_chars,
        "actual_model": actual_model,
        "recovered_model": recovered_model,
        "retrieval_mode": retrieval_mode,
        "retrieved_chunks": None,
        "retained_chunks": None,
        "recovered_citations": recovered_citations,
        "prompt_budget": None,
        "context_used": None,
        "final_context": None,
        "embedding_model": None,
        "retrieval_top_k": None,
        "retrieval_ms": None,
        "preflight_ms": None,
        "generation_ms": None,
        "first_output_ms": None,
        "total_ms": None,
        "selected_file_ids": list(user_message.get("file_ids", [])),
        "unavailable_fields": sorted(unavailable),
    }
    if evidence_search_requested:
        updates["evidence_search"] = None
    warning_present = retrieval is not None and "warning" in retrieval
    warning = retrieval.get("warning") if warning_present else None
    safe_warning = "degraded" if isinstance(warning, str) and warning else None
    updates["retrieval_warning"] = safe_warning
    if not warning_present or (warning is not None and not isinstance(warning, str)):
        updates["unavailable_fields"] = sorted({*unavailable, "retrieval_warning"})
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


_RETRIEVAL_MODES = frozenset({"hybrid", "keyword", "fallback", "none"})


def _known_retrieval_mode(value: object) -> str | None:
    return value if isinstance(value, str) and value in _RETRIEVAL_MODES else None


def _recovered_citations(value: object) -> list[dict[str, object]] | None:
    if not isinstance(value, list):
        return None
    result: list[dict[str, object]] = []
    for citation in value:
        if not isinstance(citation, dict):
            return None
        chunk_id, file_id, pages = citation.get("chunk_id"), citation.get("file_id"), citation.get("pages")
        if (
            not isinstance(chunk_id, str)
            or not chunk_id
            or not isinstance(file_id, str)
            or not file_id
            or not isinstance(pages, list)
            or any(type(page) is not int or page < 1 for page in pages)
        ):
            return None
        result.append({"chunk_id": chunk_id, "file_id": file_id, "pages": list(pages)})
    return result
