"""Pure contracts for one bounded native selected-document retrieval tool."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import json
from typing import Any

from lab.errors import InvalidInput
from lab.evidence_request import (
    MAX_ACTION_BYTES,
    MAX_SEARCH_QUERY_CHARS,
    AnswerAction,
    EvidenceAction,
    SearchSelectedAction,
    SourceReference,
    parse_evidence_action,
)

TOOL_NAME = "search_selected_documents"
_MAX_CALL_ID_CHARS = 128


def retrieval_tool_schema() -> dict[str, Any]:
    """Return Ollama's schema for the one app-scoped selected-document search."""
    return {
        "type": "function",
        "function": {
            "name": TOOL_NAME,
            "description": "Search the indexed study documents selected for this request.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": MAX_SEARCH_QUERY_CHARS,
                    }
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        },
    }


def parse_native_decision(
    message: Mapping[str, object],
    manifest: Sequence[SourceReference],
    *,
    can_search: bool,
) -> EvidenceAction:
    """Validate one completed native answer or one exact, authorized tool request."""
    if type(can_search) is not bool:
        raise InvalidInput("Search availability must be explicit.")
    if not isinstance(message, Mapping):
        raise InvalidInput("The native model response must be an assistant message.")
    try:
        encoded = json.dumps(dict(message), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError, UnicodeError, RecursionError):
        raise InvalidInput("The native model response must be bounded JSON-compatible data.") from None
    if len(encoded) > MAX_ACTION_BYTES:
        raise InvalidInput("The native model response exceeded its limit.")

    if set(message) - {"role", "content", "thinking", "tool_calls"}:
        raise InvalidInput("The native assistant message contains unsupported fields.")
    role, content, thinking = message.get("role"), message.get("content"), message.get("thinking", "")
    if role != "assistant" or not isinstance(content, str) or not isinstance(thinking, str):
        raise InvalidInput("The native assistant message has invalid role or text fields.")
    calls = message.get("tool_calls", ())
    if not isinstance(calls, Sequence) or isinstance(calls, (str, bytes)):
        raise InvalidInput("The native tool calls must be a list.")
    if len(calls) > 1:
        raise InvalidInput("Only one native tool call is allowed per request.")
    if not calls:
        if "tool_calls" in message and message["tool_calls"] != []:
            raise InvalidInput("An empty native tool-call field must be a list.")
        if not content.strip():
            raise InvalidInput("A native answer must contain user-facing text.")
        labels = [reference.label for reference in manifest if f"[{reference.label}]" in content]
        return parse_evidence_action(
            {"action": "answer", "answer": content, "source_labels": labels, "query": ""},
            manifest,
            can_search=False,
        )

    call = calls[0]
    if not isinstance(call, Mapping) or set(call) - {"function", "id", "type"}:
        raise InvalidInput("The native tool call has unsupported fields.")
    if "type" in call and call["type"] != "function":
        raise InvalidInput("The native tool call type is unsupported.")
    call_id = call.get("id")
    if call_id is not None and (
        not isinstance(call_id, str) or not call_id.strip() or len(call_id) > _MAX_CALL_ID_CHARS
    ):
        raise InvalidInput("The native tool call has an invalid correlation ID.")
    function = call.get("function")
    if not isinstance(function, Mapping) or set(function) - {"index", "name", "arguments"}:
        raise InvalidInput("The native tool function has unsupported fields.")
    index = function.get("index")
    if index is not None and (type(index) is not int or index < 0):
        raise InvalidInput("The native tool function has an invalid index.")
    name, arguments = function.get("name"), function.get("arguments")
    if name != TOOL_NAME or not isinstance(arguments, Mapping) or set(arguments) != {"query"}:
        raise InvalidInput("The native model requested an unsupported tool or arguments.")
    return parse_evidence_action(
        {"action": "search_selected", "answer": "", "source_labels": [], "query": arguments["query"]},
        manifest,
        can_search=can_search,
    )


def authorize_selected_search(
    selected_file_ids: Sequence[str],
    *,
    consent: bool,
    remaining_calls: int,
) -> tuple[str, ...]:
    """Return the captured scope only when consent and the single-call budget remain."""
    if type(consent) is not bool or not consent:
        raise InvalidInput("The selected-document search was not authorized.")
    if type(remaining_calls) is not int or remaining_calls != 1:
        raise InvalidInput("The selected-document search budget is unavailable.")
    if (
        isinstance(selected_file_ids, (str, bytes))
        or not isinstance(selected_file_ids, Sequence)
        or not selected_file_ids
        or any(not isinstance(file_id, str) or not file_id.strip() for file_id in selected_file_ids)
        or len(set(selected_file_ids)) != len(selected_file_ids)
    ):
        raise InvalidInput("An explicit, unique selected-document scope is required.")
    return tuple(selected_file_ids)
