from __future__ import annotations

import hashlib
from copy import deepcopy
import json

import pytest

from lab.context import estimate_messages, estimate_request, estimate_tokens, prepare_context_details
from lab.evidence_prompt import (
    build_initial_evidence_prompt,
    build_native_final_evidence_prompt,
)
from lab.errors import DoesNotFit
from lab.evidence_request import build_source_manifest


def _source(chunk_id: str, text: str) -> dict[str, object]:
    return {
        "chunk_id": chunk_id,
        "file_id": f"file-{chunk_id}",
        "file_name": f"{chunk_id}.pdf",
        "chunk_index": 0,
        "text": text,
        "content_hash": hashlib.sha256(text.encode()).hexdigest(),
        "headings": [],
        "pages": [1],
        "bboxes": [],
        "asset_ids": [],
    }


def _kwargs(evidence: list[dict[str, object]], citations: list[dict[str, object]], *, context_limit: int = 8192):
    return {
        "history": [],
        "evidence": evidence,
        "citations": citations,
        "attachments": [],
        "question": "What is the protocol calibration value?",
        "active_topic": "synthetic-topic",
        "learning_goal": "",
        "runtime_policy": "Synthetic policy.",
        "context_limit": context_limit,
        "retrieval_record": {},
    }


def _evidence_and_citation(source):
    return (
        {"role": "user", "content": f"Study passage: {source['text']}"},
        {
            "chunk_id": source["chunk_id"],
            "file_id": source["file_id"],
            "file_name": source["file_name"],
            "headings": [],
            "pages": [1],
            "bboxes": [],
            "assets": [],
            "trace": {},
            "text": str(source["text"])[:80],
        },
    )


def test_request_estimate_counts_native_tool_definitions_as_well_as_messages():
    messages = [{"role": "user", "content": "Search."}]
    tools = [{"type": "function", "function": {"name": "search_selected_documents"}}]

    assert estimate_request(messages, tools) == estimate_messages(messages) + 32 + estimate_tokens(
        json.dumps(tools, ensure_ascii=False, separators=(",", ":"))
    )
    assert estimate_request(messages) == estimate_messages(messages)


def test_context_fit_counts_native_schema_overhead_and_protects_pair():
    messages = [
        {"role": "system", "content": "Policy."},
        {"role": "user", "content": "Question."},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "c1"}]},
        {"role": "tool", "tool_name": "search_selected_documents", "content": "result"},
    ]
    overhead = 150
    prompt, context, reserve, _ = prepare_context_details(
        messages,
        1024,
        overhead_tokens=overhead,
        protected_indices={2, 3},
    )

    assert prompt == messages
    assert context["used"] == estimate_messages(messages) + overhead
    assert context["used"] + reserve <= 1024

    with pytest.raises(ValueError, match="protected context exceed"):
        prepare_context_details(messages, 512, overhead_tokens=500, protected_indices={2, 3})


def test_native_initial_plan_uses_provider_tool_definition_in_budget_not_json_instruction():
    source = _source("initial", "The first passage has no calibration value.")
    evidence, citation = _evidence_and_citation(source)
    kwargs = _kwargs([evidence], [citation])
    tools = [{"type": "function", "function": {"name": "search_selected_documents"}}]
    original = deepcopy(kwargs)

    plan = build_initial_evidence_prompt(
        prompt_kwargs=kwargs,
        source_chunks=[source],
        selected_file_ids={str(source["file_id"])},
        native_tools=tools,
    )

    instruction = str(plan["prompt"][0]["content"]).casefold()
    assert "native function tool" in instruction
    assert "return exactly one json action object" not in instruction
    assert plan["prompt_context"]["used"] == estimate_request(plan["prompt"], tools)
    assert '"parameters"' not in " ".join(str(message) for message in plan["prompt"])
    assert kwargs == original


def test_native_final_plan_preserves_source_labels_and_sends_evidence_once_in_tool_result():
    old = _source("old", "Initial protocol details do not show the calibration value.")
    new = _source("new", "The Helios calibration value is 42.")
    old_evidence, old_citation = _evidence_and_citation(old)
    new_evidence, new_citation = _evidence_and_citation(new)
    kwargs = _kwargs([old_evidence, new_evidence], [old_citation, new_citation])
    initial_manifest = build_source_manifest([old])
    assistant = {
        "role": "assistant",
        "content": "",
        "tool_calls": [
            {
                "id": "call_1",
                "function": {
                    "index": 0,
                    "name": "search_selected_documents",
                    "arguments": {"query": "Helios calibration value"},
                },
            }
        ],
    }
    original = deepcopy((kwargs, assistant, old, new))

    plan = build_native_final_evidence_prompt(
        prompt_kwargs=kwargs,
        initial_chunks=[old],
        additional_chunks=[new],
        selected_file_ids={str(old["file_id"]), str(new["file_id"])},
        max_sources=4,
        initial_manifest=initial_manifest,
        assistant_message=assistant,
    )

    messages = plan["prompt"]
    assert messages[-2] == assistant
    assert messages[-1]["role"] == "tool"
    assert messages[-1]["tool_name"] == "search_selected_documents"
    assert "[E1]" in messages[-1]["content"]
    assert "[E2]" in messages[-1]["content"]
    assert "The Helios calibration value is 42." in messages[-1]["content"]
    assert sum("The Helios calibration value is 42." in str(message.get("content", "")) for message in messages) == 1
    assert [item.source_id for item in plan["source_manifest"]] == ["new", "old"]
    assert [item.label for item in plan["source_manifest"]] == ["E2", "E1"]
    assert kwargs == original[0]
    assert assistant == original[1]
    assert (old, new) == original[2:]


def test_native_final_plan_refuses_when_protected_transcript_and_tool_result_do_not_fit():
    source = _source("only", "A" * 2000)
    evidence, citation = _evidence_and_citation(source)
    kwargs = _kwargs([evidence], [citation], context_limit=1024)
    call = {
        "role": "assistant",
        "content": "",
        "tool_calls": [
            {"id": "c1", "function": {"name": "search_selected_documents", "arguments": {"query": "value"}}}
        ],
    }

    with pytest.raises(DoesNotFit):
        build_native_final_evidence_prompt(
            prompt_kwargs=kwargs,
            initial_chunks=[],
            additional_chunks=[source],
            selected_file_ids={str(source["file_id"])},
            max_sources=1,
            initial_manifest=(),
            assistant_message=call,
        )
