"""Pure contracts for one bounded native selected-document retrieval tool."""

from __future__ import annotations

from copy import deepcopy
import hashlib

import pytest

from lab.errors import InvalidInput
from lab.evidence_request import AnswerAction, SearchSelectedAction, SourceReference, build_source_manifest
from lab.retrieval_tools import (
    TOOL_NAME,
    authorize_selected_search,
    parse_native_decision,
    retrieval_tool_schema,
)


def _manifest() -> tuple[SourceReference, ...]:
    text = "A bounded initial source."
    return build_source_manifest(
        [
            {
                "chunk_id": "chunk-a",
                "file_id": "paper-a",
                "file_name": "paper-a.pdf",
                "text": text,
                "content_hash": hashlib.sha256(text.encode()).hexdigest(),
                "pages": [1],
            }
        ]
    )


_DEFAULT_ARGUMENTS = object()


def _call(
    name: str = TOOL_NAME,
    arguments: object = _DEFAULT_ARGUMENTS,
    *,
    index: object = 0,
    **call_fields: object,
) -> dict[str, object]:
    checked_arguments = {"query": "Appendix B comparison"} if arguments is _DEFAULT_ARGUMENTS else arguments
    return {
        **call_fields,
        "function": {"index": index, "name": name, "arguments": checked_arguments},
    }


def test_schema_exposes_one_query_only_function_with_strict_arguments():
    schema = retrieval_tool_schema()

    assert schema == {
        "type": "function",
        "function": {
            "name": "search_selected_documents",
            "description": schema["function"]["description"],
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "minLength": 1, "maxLength": 500},
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        },
    }
    assert TOOL_NAME == "search_selected_documents"


def test_native_direct_answer_resolves_inline_labels_against_retained_manifest():
    manifest = _manifest()
    message = {"role": "assistant", "content": "The result follows [E1].", "thinking": "Checked source."}

    action = parse_native_decision(message, manifest, can_search=True)

    assert action == AnswerAction(markdown="The result follows [E1].", references=manifest)


def test_native_direct_answer_can_abstain_without_source_references():
    action = parse_native_decision(
        {"role": "assistant", "content": "The supplied passages do not establish this."},
        _manifest(),
        can_search=True,
    )

    assert action == AnswerAction(markdown="The supplied passages do not establish this.", references=())


def test_native_tool_call_yields_only_the_bounded_query_and_preserves_input():
    message = {"role": "assistant", "content": "", "tool_calls": [_call(id="call_123", index=0)]}
    original = deepcopy(message)

    action = parse_native_decision(message, (), can_search=True)

    assert action == SearchSelectedAction(query="Appendix B comparison")
    assert message == original


def test_native_tool_call_accepts_optional_ollama_function_type():
    action = parse_native_decision(
        {"role": "assistant", "content": "", "tool_calls": [_call(id="call_123", type="function")]},
        (),
        can_search=True,
    )

    assert action == SearchSelectedAction(query="Appendix B comparison")


def test_native_tool_call_rejects_unsupported_optional_type():
    with pytest.raises(InvalidInput):
        parse_native_decision(
            {"role": "assistant", "content": "", "tool_calls": [_call(type="shell")]},
            (),
            can_search=True,
        )


@pytest.mark.parametrize("can_search", [None, 1, "true"])
def test_native_direct_answer_requires_explicit_boolean_search_authority(can_search):
    with pytest.raises(InvalidInput):
        parse_native_decision(
            {"role": "assistant", "content": "A direct answer."},
            (),
            can_search=can_search,
        )


@pytest.mark.parametrize(
    "message",
    [
        {"role": "user", "content": "answer"},
        {"role": "assistant", "content": " "},
        {"role": "assistant", "content": "", "tool_calls": []},
        {"role": "assistant", "content": "", "tool_calls": None},
        {"role": "assistant", "content": "", "tool_calls": [_call("other_tool")]},
        {"role": "assistant", "content": "", "tool_calls": [_call(arguments={"query": "q", "file_id": "secret"})]},
        {"role": "assistant", "content": "", "tool_calls": [_call(arguments={"query": " "})]},
        {"role": "assistant", "content": "", "tool_calls": [_call(arguments={"query": "q\nsecond line"})]},
        {"role": "assistant", "content": "", "tool_calls": [_call(arguments={"query": "q" * 501})]},
        {"role": "assistant", "content": "answer", "tool_calls": [_call()]},
        {"role": "assistant", "content": "", "tool_calls": [_call(), _call()]},
        {"role": "assistant", "content": "", "tool_calls": [_call(index=True)]},
        {"role": "assistant", "content": "", "tool_calls": [_call(index=-1)]},
        {"role": "assistant", "content": "", "tool_calls": [_call(topic_id="other-topic")]},
        {"role": "assistant", "content": "answer [E2]"},
        {"role": "assistant", "content": "answer [E0]"},
        {"role": "assistant", "content": "answer [Einvalid]"},
        {"role": "assistant", "content": "", "tool_calls": [_call()]},
    ],
)
def test_rejects_invalid_native_decisions_without_falling_back(message):
    can_search = message.get("tool_calls") is None or message.get("tool_calls") == []
    if message.get("tool_calls") and message["tool_calls"] == [_call()]:
        can_search = False

    with pytest.raises(InvalidInput):
        parse_native_decision(message, _manifest(), can_search=can_search)


def test_tool_call_preamble_is_kept_out_of_action_but_remains_in_original_message():
    message = {"role": "assistant", "content": "Checking the supplied passages.", "tool_calls": [_call()]}

    action = parse_native_decision(message, (), can_search=True)

    assert action == SearchSelectedAction(query="Appendix B comparison")
    assert message["content"] == "Checking the supplied passages."


@pytest.mark.parametrize("arguments", [None, '{"query":"text"}', [], 1, {"query": True}, {"query": ""}])
def test_rejects_non_object_or_invalid_tool_arguments(arguments):
    with pytest.raises(InvalidInput):
        parse_native_decision(
            {"role": "assistant", "content": "", "tool_calls": [_call(arguments=arguments)]},
            (),
            can_search=True,
        )


@pytest.mark.parametrize(
    "message",
    [
        {"role": "assistant", "content": "x" * 80_001},
        {"role": "assistant", "content": "x" * 42_000, "thinking": "y" * 42_001},
        {"role": "assistant", "content": "", "tool_calls": [_call(arguments={"query": "q", "padding": "x" * 80_000})]},
    ],
)
def test_rejects_native_message_over_aggregate_byte_limit(message):
    with pytest.raises(InvalidInput):
        parse_native_decision(message, _manifest(), can_search=True)


def test_native_call_requires_explicit_authority_and_one_remaining_lookup():
    assert authorize_selected_search(("paper-a",), consent=True, remaining_calls=1) == ("paper-a",)

    for file_ids, consent, remaining in [
        ((), True, 1),
        (("paper-a",), False, 1),
        (("paper-a",), True, 0),
        (("paper-a", "paper-a"), True, 1),
        ((" ",), True, 1),
        (("paper-a",), True, True),
    ]:
        with pytest.raises(InvalidInput):
            authorize_selected_search(file_ids, consent=consent, remaining_calls=remaining)


def test_native_tool_call_requires_scope_authorization():
    with pytest.raises(InvalidInput):
        parse_native_decision(
            {"role": "assistant", "content": "", "tool_calls": [_call()]},
            (),
            can_search=False,
        )
