"""HTTP contract for every opt-in answer-or-search decision path.

Each scenario pins the public NDJSON sequence, the two-generation/one-lookup
ceiling (counted at the gateway and retriever), the saved answer, the versioned
``evidence_search`` metadata and the compact trace, and checks that planner
thinking, generated queries and provider text never reach a public surface.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

import pytest
from fastapi.testclient import TestClient

from lab.evidence_request import MAX_ACTION_BYTES
from lab.evidence_result import (
    FALLBACK_WARNING,
    INVALID_ACTION_WARNING,
    INVALID_OUTPUT,
    KEYWORD_WARNING,
    LOOKUP_ERROR,
    NO_HITS_WARNING,
    PROVIDER_ERROR,
)
from lab.index import TopicIndex
from tests.evidence_search_support import (
    PLANNER_THINKING,
    PROVIDER_CANARY,
    QUERY_CANARY,
    IndexRetriever,
    Raise,
    ScriptedGateway,
    answer_action,
    assert_no_private_planning,
    assert_versioned_metadata,
    build_app,
    chat,
    chunk_id,
    create_topic,
    decision,
    done,
    events,
    final,
    normalized,
    saved_messages,
    search_action,
    status_events,
    thinking,
    token,
    topic_unlocked,
    traces,
    upload,
)

TEXTS = {
    "paper.pdf": ["Paper passage zero about calibration.", "Paper passage one about the method."],
    "appendix.pdf": ["Appendix passage zero with validation data.", "Appendix passage one with figures."],
    "control.pdf": ["Unselected control passage."],
}


@dataclass
class World:
    client: TestClient
    topic: str
    paper: dict[str, Any]
    appendix: dict[str, Any]
    control: dict[str, Any]
    gateway: ScriptedGateway
    retriever: IndexRetriever

    @property
    def selected(self) -> list[str]:
        return [self.paper["id"], self.appendix["id"]]

    @property
    def scope(self) -> tuple[str, ...]:
        return tuple(sorted(self.selected))

    def ids(self, *names: str) -> list[str]:
        """Resolve ``p0``/``a1``/``c0`` shorthand to real chunk IDs."""
        records = {"p": self.paper, "a": self.appendix, "c": self.control}
        return [chunk_id(records[name[0]], int(name[1:])) for name in names]


def _world(tmp_path, gateway: ScriptedGateway) -> World:
    app = build_app(tmp_path, gateway, texts_by_filename=TEXTS)
    client = TestClient(app)
    topic = create_topic(client)
    paper = upload(client, topic, "paper.pdf")
    appendix = upload(client, topic, "appendix.pdf")
    control = upload(client, topic, "control.pdf")
    retriever = IndexRetriever([])
    app.state.deps.retriever = retriever
    return World(client, topic, paper, appendix, control, gateway, retriever)


def _lookup(world: World, spec: object) -> object:
    if isinstance(spec, tuple):
        names, mode, warning = spec
        return (world.ids(*names), mode, warning)
    if callable(spec):
        return lambda store, topic: spec(world, store, topic)
    return spec


@dataclass(frozen=True)
class Completed:
    decision: list[object]
    lookup: object | None
    statuses: list[tuple[str, str | None]]
    action: str
    outcome: str
    generation_count: int
    returned: tuple[str, ...] = ()
    new: tuple[str, ...] = ()
    retained_new: tuple[str, ...] = ()
    final: tuple[str, ...] = ("p0",)
    declared: tuple[str, ...] = ()
    search_mode: str | None = None
    search_warning: str | None = None
    warning: str | None = None
    retrieval_mode: str = "keyword"
    retrieval_warning: str | None = None
    answer: str = "Final grounded answer."
    final_reasoning: str | None = None
    context_used: int = 99


DIRECT_TEXT = "The calibration value is 42 [E1]."

COMPLETED = {
    "direct_answer": Completed(
        decision=decision(answer_action(DIRECT_TEXT, ["E1"])),
        lookup=None,
        statuses=[("deciding", None), ("answering", None)],
        action="answer",
        outcome="direct_answer",
        generation_count=1,
        declared=("E1",),
        answer=DIRECT_TEXT,
        context_used=55,
    ),
    "direct_answer_without_sources": Completed(
        decision=decision(answer_action("The selected passages do not establish this.")),
        lookup=None,
        statuses=[("deciding", None), ("answering", None)],
        action="answer",
        outcome="direct_answer",
        generation_count=1,
        answer="The selected passages do not establish this.",
        context_used=55,
    ),
    "search_hybrid_novel": Completed(
        decision=decision(search_action()),
        lookup=(("p0", "a0"), "hybrid", PROVIDER_CANARY),
        statuses=[("deciding", None), ("searching", None), ("answering", None)],
        action="search_selected",
        outcome="searched",
        generation_count=2,
        returned=("p0", "a0"),
        new=("a0",),
        retained_new=("a0",),
        final=("a0", "p0"),
        search_mode="hybrid",
        retrieval_mode="hybrid",
        final_reasoning="Visible final reasoning.",
    ),
    "search_keyword_degraded": Completed(
        decision=decision(search_action()),
        lookup=(("a1",), "keyword", PROVIDER_CANARY),
        statuses=[("deciding", None), ("searching", None), ("answering", KEYWORD_WARNING)],
        action="search_selected",
        outcome="searched",
        generation_count=2,
        returned=("a1",),
        new=("a1",),
        retained_new=("a1",),
        final=("a1", "p0"),
        search_mode="keyword",
        search_warning=KEYWORD_WARNING,
        retrieval_mode="keyword",
        retrieval_warning=KEYWORD_WARNING,
    ),
    "search_opening_fallback": Completed(
        decision=decision(search_action()),
        lookup=(("a0",), "fallback", None),
        statuses=[("deciding", None), ("searching", None), ("answering", FALLBACK_WARNING)],
        action="search_selected",
        outcome="searched",
        generation_count=2,
        returned=("a0",),
        new=("a0",),
        retained_new=("a0",),
        final=("a0", "p0"),
        search_mode="fallback",
        search_warning=FALLBACK_WARNING,
        retrieval_mode="fallback",
        retrieval_warning=FALLBACK_WARNING,
    ),
    "search_no_hits": Completed(
        decision=decision(search_action()),
        lookup=((), "none", PROVIDER_CANARY),
        statuses=[("deciding", None), ("searching", None), ("answering", NO_HITS_WARNING)],
        action="search_selected",
        outcome="searched",
        generation_count=2,
        search_mode="none",
        search_warning=NO_HITS_WARNING,
        retrieval_mode="none",
        retrieval_warning=NO_HITS_WARNING,
    ),
    "search_duplicate_only": Completed(
        decision=decision(search_action()),
        lookup=(("p0",), "hybrid", None),
        statuses=[("deciding", None), ("searching", None), ("answering", None)],
        action="search_selected",
        outcome="searched",
        generation_count=2,
        returned=("p0",),
        search_mode="hybrid",
        retrieval_mode="hybrid",
    ),
}

INVALID_ACTIONS = {
    "not_json": "not a JSON action",
    "empty_completed_output": "",
    "truncated_json": '{"action":"answer","answer":"partial',
    "answer_with_query": json.dumps(
        {"action": "answer", "answer": "Answer.", "source_labels": [], "query": QUERY_CANARY}
    ),
    "unknown_label": answer_action("Answer [E9].", ["E9"]),
    "undeclared_inline_marker": answer_action("Answer [E1]."),
    "malformed_inline_marker": answer_action("Answer [E0].", ["E1"]),
    "search_with_answer": json.dumps(
        {"action": "search_selected", "answer": "Both.", "source_labels": [], "query": QUERY_CANARY}
    ),
    "search_with_labels": json.dumps(
        {"action": "search_selected", "answer": "", "source_labels": ["E1"], "query": QUERY_CANARY}
    ),
    "search_without_query": search_action(" "),
    "query_too_long": search_action("q" * 501),
    "query_control_character": search_action(QUERY_CANARY + "\n"),
    "extra_scope_field": json.dumps(
        {"action": "search_selected", "answer": "", "source_labels": [], "query": QUERY_CANARY, "file_id": "x"}
    ),
    "duplicate_keys": '{"action":"answer","action":"search_selected","answer":"A","source_labels":[],"query":""}',
    "unsupported_action": json.dumps({"action": "browse", "answer": "", "source_labels": [], "query": ""}),
    "array_instead_of_object": "[]",
}

for _name, _raw in INVALID_ACTIONS.items():
    COMPLETED[f"invalid_{_name}"] = Completed(
        decision=decision(_raw),
        lookup=None,
        statuses=[("deciding", None), ("answering", INVALID_ACTION_WARNING)],
        action="invalid",
        outcome="invalid_action_fallback",
        generation_count=2,
        warning=INVALID_ACTION_WARNING,
    )


@pytest.mark.parametrize("scenario", COMPLETED.values(), ids=COMPLETED.keys())
def test_completed_paths_publish_exact_events_counts_and_metadata(tmp_path, scenario: Completed):
    finals = [] if scenario.outcome == "direct_answer" else [final(scenario.answer, reasoning=scenario.final_reasoning)]
    world = _world(tmp_path, ScriptedGateway([scenario.decision], finals))
    world.retriever.responses = [(world.ids("p0"), "keyword", None)]
    if scenario.lookup is not None:
        world.retriever.responses.append(_lookup(world, scenario.lookup))

    response = chat(world.client, world.topic, world.selected, think=True, context_limit=16384)

    assert response.status_code == 200
    stream = events(response)
    public_thinking = [scenario.final_reasoning] if scenario.final_reasoning else []
    assert [event["type"] for event in stream] == [
        *["evidence_status"] * len(scenario.statuses),
        *["thinking"] * len(public_thinking),
        "token",
        "done",
    ]
    assert status_events(stream) == scenario.statuses
    assert [event["text"] for event in stream if event["type"] == "thinking"] == public_thinking
    assert "".join(event["text"] for event in stream if event["type"] == "token") == scenario.answer

    expected_calls = [True] if scenario.outcome == "direct_answer" else [True, False]
    assert world.gateway.schema_flags == expected_calls
    assert {(call.model, call.think, call.context_limit) for call in world.gateway.calls} == {("local", True, 16384)}
    assert all(call.closed for call in world.gateway.calls)
    expected_lookups = 2 if scenario.lookup is not None else 1
    assert len(world.retriever.calls) == expected_lookups
    assert {call.file_ids for call in world.retriever.calls} == {world.scope}
    if scenario.lookup is not None:
        assert world.retriever.calls[1].query == QUERY_CANARY

    done_event = stream[-1]
    metadata = done_event["retrieval"]["evidence_search"]
    assert_versioned_metadata(metadata)
    assert normalized(metadata) == normalized(
        {
            "schema_version": 1,
            "requested": True,
            "action": scenario.action,
            "outcome": scenario.outcome,
            "generation_count": scenario.generation_count,
            "lookup_count": 1 if scenario.lookup is not None else 0,
            "initial_available_chunk_ids": world.ids("p0"),
            "initial_chunk_ids": world.ids("p0"),
            "returned_chunk_ids": world.ids(*scenario.returned),
            "new_chunk_ids": world.ids(*scenario.new),
            "retained_new_chunk_ids": world.ids(*scenario.retained_new),
            "final_chunk_ids": world.ids(*scenario.final),
            "declared_source_labels": list(scenario.declared),
            "search_mode": scenario.search_mode,
            "search_warning": scenario.search_warning,
            "warning": scenario.warning,
        }
    )
    citations = done_event["retrieval"]["citations"]
    assert sorted(citation["chunk_id"] for citation in citations) == sorted(world.ids(*scenario.final))
    assert sorted(citation["source_label"] for citation in citations) == [f"E{i}" for i in range(1, len(citations) + 1)]
    assert done_event["retrieval"]["mode"] == scenario.retrieval_mode
    assert done_event["retrieval"].get("warning") == scenario.retrieval_warning
    assert done_event["model"] == "local"
    assert done_event["context"]["used"] == scenario.context_used

    [user, assistant] = saved_messages(world.client, world.topic)
    assert user["role"] == "user" and user["chat_operation"]["status"] == "completed"
    assert assistant["content"] == scenario.answer
    assert assistant.get("thinking", "") == (scenario.final_reasoning or "")
    assert assistant.get("incomplete") is not True
    assert assistant["retrieval"] == done_event["retrieval"]

    [trace] = traces(world.client, world.topic)
    assert trace["status"] == "completed"
    assert trace["error"] is None
    assert trace["evidence_search"] == metadata
    assert sorted(chunk["chunk_id"] for chunk in trace["retained_chunks"]) == sorted(world.ids(*scenario.final))
    assert trace["assistant_saved"] is True and trace["user_saved"] is True
    assert trace["requested_model"] == "local" and trace["actual_model"] == "local"
    assert_no_private_planning(world.client, world.topic, response)
    assert topic_unlocked(world.client, world.topic)


@dataclass(frozen=True)
class Failed:
    statuses: tuple[str, ...]
    code: str
    message: str
    generations: int
    lookup: object | None = None
    decision: list[object] | None = None
    final_script: list[object] | None = None
    factory_errors: dict[int, BaseException] = field(default_factory=dict)
    action: str | None = None
    supplied_initial: bool = True
    returned: tuple[str, ...] = ()
    new: tuple[str, ...] = ()
    final: tuple[str, ...] = ("p0",)
    retained_new: tuple[str, ...] = ()
    content: str = ""


SEARCH = decision(search_action())


def _index_rows(store, topic, ids, mode) -> dict[str, object]:
    with TopicIndex(store.file_path(topic, "retrieval.sqlite"), read_only=True) as index:
        return {"hits": [{**row, "trace": {}} for row in index.get_chunks(chunk_ids=list(ids))], "mode": mode}


def _out_of_scope_hit(world: World, store, topic) -> dict[str, object]:
    return _index_rows(store, topic, world.ids("c0"), "hybrid")


def _changed_initial_hit(world: World, store, topic) -> dict[str, object]:
    result = _index_rows(store, topic, world.ids("p0"), "hybrid")
    hit = result["hits"][0]
    hit["text"] = "Changed text under the same chunk identity."
    hit["content_hash"] = hashlib.sha256(hit["text"].encode()).hexdigest()
    return result


FAILED = {
    "decision_provider_error_event": Failed(
        statuses=("deciding",),
        code="provider_failed",
        message=PROVIDER_ERROR,
        generations=1,
        decision=[thinking(PLANNER_THINKING), {"type": "error", "message": PROVIDER_CANARY}],
    ),
    "decision_unterminated_stream": Failed(
        statuses=("deciding",),
        code="incomplete_decision",
        message=INVALID_OUTPUT,
        generations=1,
        decision=[token(answer_action("Complete JSON but no provider completion."))],
    ),
    "decision_oversized_action": Failed(
        statuses=("deciding",),
        code="action_too_large",
        message=PROVIDER_ERROR,
        generations=1,
        decision=[token("x" * MAX_ACTION_BYTES), token("y"), done()],
    ),
    "decision_completion_without_model": Failed(
        statuses=("deciding",),
        code="invalid_provider_completion",
        message=PROVIDER_ERROR,
        generations=1,
        decision=[token(answer_action("Answer.")), {"type": "done", "context": {"used": 1}}],
    ),
    "decision_non_text_token": Failed(
        statuses=("deciding",),
        code="invalid_provider_event",
        message=PROVIDER_ERROR,
        generations=1,
        decision=[{"type": "token", "text": 5}, done()],
    ),
    "decision_iterator_raises": Failed(
        statuses=("deciding",),
        code="provider_failed",
        message=PROVIDER_ERROR,
        generations=1,
        decision=[token("{"), Raise(RuntimeError(PROVIDER_CANARY))],
    ),
    "decision_gateway_factory_raises": Failed(
        statuses=("deciding",),
        code="provider_failed",
        message=PROVIDER_ERROR,
        generations=1,
        factory_errors={0: RuntimeError(PROVIDER_CANARY)},
        supplied_initial=False,
    ),
    "lookup_raises": Failed(
        statuses=("deciding", "searching"),
        code="lookup_failed",
        message=LOOKUP_ERROR,
        generations=1,
        decision=SEARCH,
        lookup=RuntimeError(PROVIDER_CANARY),
        action="search_selected",
    ),
    "lookup_returns_unselected_file": Failed(
        statuses=("deciding", "searching"),
        code="invalid_lookup_result",
        message=LOOKUP_ERROR,
        generations=1,
        decision=SEARCH,
        lookup=_out_of_scope_hit,
        action="search_selected",
    ),
    "lookup_returns_unknown_mode": Failed(
        statuses=("deciding", "searching"),
        code="invalid_lookup_result",
        message=LOOKUP_ERROR,
        generations=1,
        decision=SEARCH,
        lookup=lambda world, store, topic: {"hits": [], "mode": "semantic"},
        action="search_selected",
    ),
    "lookup_changes_initial_source_content": Failed(
        statuses=("deciding", "searching"),
        code="invalid_lookup_result",
        message=LOOKUP_ERROR,
        generations=1,
        decision=SEARCH,
        lookup=_changed_initial_hit,
        action="search_selected",
    ),
    "final_provider_error_after_partial_text": Failed(
        statuses=("deciding", "searching", "answering"),
        code="provider_failed",
        message=PROVIDER_ERROR,
        generations=2,
        decision=SEARCH,
        lookup=(("a0",), "hybrid", None),
        final_script=[token("Partial "), {"type": "error", "message": PROVIDER_CANARY}],
        action="search_selected",
        returned=("a0",),
        new=("a0",),
        final=("a0", "p0"),
        retained_new=("a0",),
        content="Partial ",
    ),
    "final_unterminated_stream": Failed(
        statuses=("deciding", "searching", "answering"),
        code="incomplete_answer",
        message=PROVIDER_ERROR,
        generations=2,
        decision=SEARCH,
        lookup=(("a0",), "hybrid", None),
        final_script=[token("Partial ")],
        action="search_selected",
        returned=("a0",),
        new=("a0",),
        final=("a0", "p0"),
        retained_new=("a0",),
        content="Partial ",
    ),
    "final_completion_without_answer_text": Failed(
        statuses=("deciding", "searching", "answering"),
        code="incomplete_answer",
        message=PROVIDER_ERROR,
        generations=2,
        decision=SEARCH,
        lookup=(("a0",), "hybrid", None),
        final_script=[token("   "), done()],
        action="search_selected",
        returned=("a0",),
        new=("a0",),
        final=("a0", "p0"),
        retained_new=("a0",),
        content="   ",
    ),
    "final_iterator_raises": Failed(
        statuses=("deciding", "searching", "answering"),
        code="provider_failed",
        message=PROVIDER_ERROR,
        generations=2,
        decision=SEARCH,
        lookup=(("a0",), "hybrid", None),
        final_script=[token("Partial "), Raise(RuntimeError(PROVIDER_CANARY))],
        action="search_selected",
        returned=("a0",),
        new=("a0",),
        final=("a0", "p0"),
        retained_new=("a0",),
        content="Partial ",
    ),
    "final_gateway_factory_raises": Failed(
        statuses=("deciding", "searching", "answering"),
        code="provider_failed",
        message=PROVIDER_ERROR,
        generations=2,
        decision=SEARCH,
        lookup=(("a0",), "hybrid", None),
        factory_errors={1: RuntimeError(PROVIDER_CANARY)},
        action="search_selected",
        returned=("a0",),
        new=("a0",),
    ),
    "invalid_fallback_final_provider_error": Failed(
        statuses=("deciding", "answering"),
        code="provider_failed",
        message=PROVIDER_ERROR,
        generations=2,
        decision=decision("not JSON"),
        final_script=[{"type": "error", "message": PROVIDER_CANARY}],
        action="invalid",
    ),
}


@pytest.mark.parametrize("scenario", FAILED.values(), ids=FAILED.keys())
def test_failed_paths_stop_visibly_without_hidden_retry(tmp_path, scenario: Failed):
    decisions = [scenario.decision] if scenario.decision is not None else []
    finals = [scenario.final_script] if scenario.final_script is not None else []
    gateway = ScriptedGateway(decisions, finals, factory_errors=scenario.factory_errors)
    world = _world(tmp_path, gateway)
    world.retriever.responses = [(world.ids("p0"), "keyword", None)]
    if scenario.lookup is not None:
        world.retriever.responses.append(_lookup(world, scenario.lookup))

    response = chat(world.client, world.topic, world.selected)

    assert response.status_code == 200
    stream = events(response)
    assert [stage for stage, _warning in status_events(stream)] == list(scenario.statuses)
    assert [event["type"] for event in stream if event["type"] not in {"token", "thinking"}] == [
        *["evidence_status"] * len(scenario.statuses),
        "error",
    ]
    assert stream[-1] == {"type": "error", "message": scenario.message}
    assert "".join(event["text"] for event in stream if event["type"] == "token") == scenario.content
    assert len(world.gateway.calls) == scenario.generations
    assert world.gateway.schema_flags == [True, False][: scenario.generations]
    assert all(call.closed for index, call in enumerate(world.gateway.calls) if index not in scenario.factory_errors)
    assert len(world.retriever.calls) == (2 if scenario.lookup is not None else 1)

    [user, assistant] = saved_messages(world.client, world.topic)
    assert user["chat_operation"]["status"] == "incomplete"
    assert assistant["incomplete"] is True
    assert assistant["content"] == scenario.content
    metadata = assistant["retrieval"]["evidence_search"]
    assert_versioned_metadata(metadata)
    supplied = world.ids("p0") if scenario.supplied_initial else []
    assert normalized(metadata) == normalized(
        {
            "schema_version": 1,
            "requested": True,
            "action": scenario.action,
            "outcome": "error",
            "generation_count": scenario.generations,
            "lookup_count": 1 if scenario.lookup is not None else 0,
            "initial_available_chunk_ids": world.ids("p0"),
            "initial_chunk_ids": supplied,
            "returned_chunk_ids": world.ids(*scenario.returned),
            "new_chunk_ids": world.ids(*scenario.new),
            "retained_new_chunk_ids": world.ids(*scenario.retained_new),
            "final_chunk_ids": world.ids(*scenario.final) if scenario.supplied_initial else [],
            "declared_source_labels": [],
            "search_mode": "hybrid" if scenario.returned else None,
            "search_warning": None,
            "warning": INVALID_ACTION_WARNING if scenario.action == "invalid" else None,
        }
    )
    expected_citations = sorted(world.ids("p0")) if scenario.supplied_initial and scenario.generations == 1 else None
    if expected_citations is not None:
        assert sorted(citation["chunk_id"] for citation in assistant["retrieval"]["citations"]) == expected_citations

    [trace] = traces(world.client, world.topic)
    assert trace["status"] == "error"
    assert trace["error"]["code"] == scenario.code
    assert trace["assistant_saved"] is True
    assert trace["evidence_search"] == metadata
    assert_no_private_planning(world.client, world.topic, response)
    assert topic_unlocked(world.client, world.topic)


@pytest.mark.xfail(
    strict=True,
    reason=(
        "BUG: docs/query_traces.md says opt-in error records preserve the last known workflow stage, but "
        "chat_publication.commit_optin_publication persists every workflow error with stage 'generation'."
    ),
)
@pytest.mark.parametrize(
    ("scenario_name", "stage"),
    [
        ("decision_provider_error_event", "deciding"),
        ("lookup_raises", "searching"),
        ("final_provider_error_after_partial_text", "answering"),
    ],
)
def test_error_trace_preserves_last_known_workflow_stage(tmp_path, scenario_name, stage):
    scenario = FAILED[scenario_name]
    finals = [scenario.final_script] if scenario.final_script is not None else []
    world = _world(tmp_path, ScriptedGateway([scenario.decision], finals))
    world.retriever.responses = [(world.ids("p0"), "keyword", None)]
    if scenario.lookup is not None:
        world.retriever.responses.append(_lookup(world, scenario.lookup))

    chat(world.client, world.topic, world.selected)

    [trace] = traces(world.client, world.topic)
    assert trace["status"] == "error"
    assert trace["stage"] == stage
