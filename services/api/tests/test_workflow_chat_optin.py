"""Gates 8–10: opt-in (extra_search) chat execution graph and publication."""

from __future__ import annotations

import asyncio
import inspect
import json
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from lab.workflows import chat_evidence
from lab.workflows.chat import build_chat_graphs
from lab.workflows.chat_evidence import OPTIN_EXECUTION_RECURSION_LIMIT
from tests.workflow_graph_introspection import graph_callables
from lab.workflows.chat_publication import ChatPublicationOutcome, emit_late_graph_failure
from lab.workflows.events import EventSink
from lab.workflows.runtime import GraphRun
from tests.test_evidence_chat import EvidenceModel, _app, _retriever, _search_retriever, _topic_with_index
from tests.test_query_traces import payload


def _events(response) -> list[dict]:
    return [json.loads(line) for line in response.text.splitlines() if line.strip()]


def test_optin_execution_graph_callables_are_async():
    graphs = build_chat_graphs()
    for name, fn in graph_callables(graphs.optin_execution):
        assert inspect.iscoroutinefunction(fn), name


def test_optin_topology_has_exactly_the_documented_routes():
    graph = build_chat_graphs().optin_execution.get_graph()

    assert {(edge.source, edge.target) for edge in graph.edges} == {
        ("__start__", "evidence_init"),
        ("evidence_init", "decision"),
        ("evidence_init", "prepare_publication"),
        ("decision", "direct_answer"),
        ("decision", "invalid_prepare"),
        ("decision", "authorize_lookup"),
        ("authorize_lookup", "lookup"),
        ("authorize_lookup", "prepare_publication"),
        ("decision", "prepare_publication"),
        ("direct_answer", "prepare_publication"),
        ("invalid_prepare", "stream_final_answer"),
        ("invalid_prepare", "prepare_publication"),
        ("lookup", "merge_final_plan"),
        ("lookup", "prepare_publication"),
        ("merge_final_plan", "stream_final_answer"),
        ("merge_final_plan", "prepare_publication"),
        ("stream_final_answer", "prepare_publication"),
        ("prepare_publication", "__end__"),
    }
    assert not {node for node in graph.nodes if "retry" in node or "repair" in node}


def test_optin_recursion_limit_matches_documented_bound():
    assert OPTIN_EXECUTION_RECURSION_LIMIT == 12


def _clocked_search_retriever(calls, *, lookup_query: str, clock: list[float], lookup_seconds: float):
    inner = _search_retriever(calls)

    async def retrieve(store, topic, query, *, file_ids, limit, embedding_model, embedder):
        if query == lookup_query:
            clock[0] += lookup_seconds
        return await inner(
            store, topic, query, file_ids=file_ids, limit=limit, embedding_model=embedding_model, embedder=embedder
        )

    return retrieve


@pytest.mark.parametrize(("action", "lookup_counted"), [("search_selected", True), ("answer", False)])
def test_saved_trace_retrieval_ms_adds_follow_up_lookup_time(tmp_path, monkeypatch, action, lookup_counted):
    lookup_query = "validation value"
    lookup_seconds = 3600.0
    clock = [0.0]
    monkeypatch.setattr(chat_evidence, "time", SimpleNamespace(monotonic=lambda: time.monotonic() + clock[0]))
    decision = (
        {"action": "search_selected", "answer": "", "source_labels": [], "query": lookup_query}
        if action == "search_selected"
        else {"action": "answer", "answer": "Direct.", "source_labels": ["E1"], "query": ""}
    )
    model = EvidenceModel([json.dumps(decision)])
    retrieval_calls: list[tuple[str, tuple[str, ...]]] = []
    app = _app(tmp_path, model)
    app.state.deps.retriever = _clocked_search_retriever(
        retrieval_calls, lookup_query=lookup_query, clock=clock, lookup_seconds=lookup_seconds
    )
    client = TestClient(app)
    topic, record = _topic_with_index(client)
    second = client.post(
        f"/api/topics/{topic}/files",
        files={"file": ("second.pdf", b"%PDF-1.7\nsecond synthetic evidence", "application/pdf")},
        data={"parser": "docling"},
    ).json()

    response = client.post(
        f"/api/topics/{topic}/chat",
        json={
            **payload(message="What value was validated?"),
            "file_ids": [record["id"], second["id"]],
            "extra_search": True,
        },
    )

    assert _events(response)[-1]["type"] == "done"
    assert [query for query, _ids in retrieval_calls] == (
        ["What value was validated?", lookup_query] if lookup_counted else ["What value was validated?"]
    )
    [trace] = client.get(f"/api/topics/{topic}/query-traces").json()["traces"]
    lookup_ms = lookup_seconds * 1000
    if lookup_counted:
        assert lookup_ms <= trace["retrieval_ms"] < lookup_ms + 60_000
    else:
        assert trace["retrieval_ms"] < 60_000


def test_optin_graph_failure_does_not_publish_exception_details(tmp_path, monkeypatch):
    from lab.workflows import chat_evidence
    from lab.query_traces import list_traces, trace_path

    canary = "SYNTHETIC_SECRET_CANARY /synthetic-private-cv/path"

    def fail_final_plan(*_args, **_kwargs):
        raise OSError(canary)

    monkeypatch.setattr(chat_evidence, "build_final_evidence_plan", fail_final_plan)
    model = EvidenceModel(["not valid structured output"])
    app = _app(tmp_path, model)
    app.state.deps.retriever = _retriever([])
    client = TestClient(app)
    topic, record = _topic_with_index(client)
    response = client.post(
        f"/api/topics/{topic}/chat",
        json={
            **payload(message="Explain this source."),
            "file_ids": [record["id"]],
            "extra_search": True,
        },
    )

    events = _events(response)
    assert events[-1]["type"] == "error"
    assert events[-1]["message"] == (
        "Chat failed (OSError). Check the local model service and retry; your message is saved."
    )
    assert canary not in response.text

    messages = client.get(f"/api/topics/{topic}/messages").json()["messages"]
    assert canary not in json.dumps(messages)
    trace = list_traces(trace_path(client.app.state.deps.store.topic(topic)), conversation_id="default", limit=1)[0]
    assert trace["error"]["code"] == "generation_failed"
    assert canary not in json.dumps(trace)


def test_optin_answer_is_saved_before_the_trace_is_finalized(tmp_path, monkeypatch):
    import lab.query_traces as query_traces_module

    model = EvidenceModel(
        [json.dumps({"action": "answer", "answer": "Saved first.", "source_labels": ["E1"], "query": ""})]
    )
    app = _app(tmp_path, model)
    app.state.deps.retriever = _retriever([])
    client = TestClient(app)
    topic, record = _topic_with_index(client)
    original_finalize = query_traces_module.finalize
    saved_at_finalize: list[list[dict]] = []

    def observe_finalize(*args, **kwargs):
        saved_at_finalize.append(app.state.deps.store.session(topic)["messages"])
        return original_finalize(*args, **kwargs)

    monkeypatch.setattr(query_traces_module, "finalize", observe_finalize)

    response = client.post(
        f"/api/topics/{topic}/chat",
        json={**payload(), "file_ids": [record["id"]], "extra_search": True},
    )

    assert _events(response)[-1]["type"] == "done"
    [messages_then] = saved_at_finalize
    assert [message["role"] for message in messages_then] == ["user", "assistant"]
    assert messages_then[-1]["content"] == "Saved first."
    assert messages_then[-1].get("incomplete") is not True
    [trace] = client.get(f"/api/topics/{topic}/query-traces").json()["traces"]
    assert trace["status"] == "completed"
    assert trace["assistant_saved"] is True
    assert trace["assistant_message_index"] == 1


@pytest.mark.anyio
async def test_late_graph_failure_after_optin_publication_emits_error_without_duplicate_save():
    publication = ChatPublicationOutcome(
        complete=True,
        published=True,
        assistant_saved=True,
        terminal_events=[{"type": "done", "model": "fake"}],
    )
    events = [item async for item in emit_late_graph_failure(publication=publication, graph_error=RuntimeError("late"))]
    assert len(events) == 1
    assert events[0]["type"] == "error"


@pytest.mark.anyio
async def test_unconsumed_optin_response_persists_complete_cancel_metadata(tmp_path):
    import lab.web.chat as chat_routes
    from lab.web.schemas import ChatInput
    from lab.query_traces import list_traces, trace_path

    model = EvidenceModel()
    app = _app(tmp_path, model)
    app.state.deps.retriever = _retriever([])
    client = TestClient(app)
    topic, record = _topic_with_index(client)
    endpoint = next(
        route.endpoint
        for route in chat_routes.router(app.state.deps).routes
        if route.path == "/api/topics/{topic}/chat"
    )

    response = await endpoint(
        topic,
        ChatInput(
            message="Synthetic question",
            model="local",
            context_limit=8192,
            file_ids=[record["id"]],
            extra_search=True,
        ),
    )
    await response.on_close()

    metadata = {
        "schema_version": 1,
        "requested": True,
        "action": None,
        "outcome": "cancelled",
        "generation_count": 0,
        "lookup_count": 0,
        "initial_available_chunk_ids": [],
        "initial_chunk_ids": [],
        "returned_chunk_ids": [],
        "new_chunk_ids": [],
        "retained_new_chunk_ids": [],
        "final_chunk_ids": [],
        "declared_source_labels": [],
        "search_mode": None,
        "search_warning": None,
        "warning": None,
    }
    messages = client.get(f"/api/topics/{topic}/messages").json()["messages"]
    assistant = messages[-1]
    assert assistant["retrieval"]["evidence_search"] == metadata
    assert assistant["retrieval"]["citations"] == []
    assert model.calls == []
    assert not app.state.deps.locks[topic].locked()
    trace = list_traces(trace_path(app.state.deps.store.topic(topic)), conversation_id="default", limit=1)[0]
    assert trace["evidence_search"] == metadata


@pytest.mark.anyio
async def test_slow_consumer_bounds_optin_producer():
    from langgraph.graph import END, START, StateGraph
    from langgraph.runtime import Runtime
    from typing import TypedDict

    class State(TypedDict, total=False):
        pass

    class Ctx:
        def __init__(self, sink: EventSink):
            self.sink = sink

    produced = 0
    capacity = 8

    async def flood(_state: State, runtime: Runtime[Ctx]) -> State:
        nonlocal produced
        for index in range(32):
            await runtime.context.sink.send({"type": "token", "text": f"t{index}"})
            produced += 1
        return {}

    builder = StateGraph(State, context_schema=Ctx)
    builder.add_node("flood", flood)
    builder.add_edge(START, "flood")
    builder.add_edge("flood", END)
    compiled = builder.compile()
    sink = EventSink(allowed_types=frozenset({"token"}), capacity=capacity)
    run = GraphRun(graph=compiled, state={}, context=Ctx(sink), recursion_limit=5, sink=sink)
    received: list[str] = []
    async for event in run.events():
        received.append(event["text"])
        if len(received) == 3:
            await run.cancel_and_wait()
            break

    assert received == ["t0", "t1", "t2"]
    assert produced <= len(received) + capacity
    assert produced < 32


@pytest.mark.parametrize("spec_version", ["2.3", "2.4"])
@pytest.mark.parametrize("http_middleware", [True, False])
@pytest.mark.parametrize(
    ("scenario", "model_factory"),
    [
        (
            "direct",
            lambda: EvidenceModel(
                [json.dumps({"action": "answer", "answer": "Grounded.", "source_labels": ["E1"], "query": ""})]
            ),
        ),
        (
            "fallback",
            lambda: EvidenceModel(["not valid structured output"]),
        ),
        (
            "search",
            lambda: EvidenceModel(
                [
                    json.dumps(
                        {
                            "action": "search_selected",
                            "answer": "",
                            "source_labels": [],
                            "query": "validation value",
                        }
                    )
                ]
            ),
        ),
    ],
)
def test_disconnect_on_final_token_saves_cancelled_incomplete_optin(
    tmp_path, spec_version, http_middleware, scenario, model_factory
):
    from tests.test_evidence_chat import _chat_scope

    model = model_factory()
    app = _app(tmp_path, model)
    retrieval_calls: list[tuple[str, tuple[str, ...]]] = []
    if scenario == "search":
        app.state.deps.retriever = _search_retriever(retrieval_calls)
    else:
        app.state.deps.retriever = _retriever([])
    if not http_middleware:
        app.user_middleware = [item for item in app.user_middleware if item.cls.__name__ != "BaseHTTPMiddleware"]
        app.middleware_stack = None
    client = TestClient(app)
    topic, record = _topic_with_index(client)
    file_ids = [record["id"]]
    if scenario == "search":
        second = client.post(
            f"/api/topics/{topic}/files",
            files={"file": ("second.pdf", b"%PDF-1.7\nsecond synthetic evidence", "application/pdf")},
            data={"parser": "docling"},
        ).json()
        file_ids = list(sorted((record["id"], second["id"])))
    body = json.dumps(
        {
            **payload(message="What value was validated?" if scenario == "search" else "Explain this source."),
            "file_ids": file_ids,
            "extra_search": True,
        }
    ).encode()
    received = False

    async def receive():
        nonlocal received
        if not received:
            received = True
            return {"type": "http.request", "body": body, "more_body": False}
        await asyncio.Future()

    async def send(message):
        if message["type"] == "http.response.body" and message.get("body"):
            for raw_line in message["body"].splitlines():
                if json.loads(raw_line).get("type") == "token":
                    raise OSError("client stopped on final token")

    from starlette.requests import ClientDisconnect

    try:
        asyncio.run(app(_chat_scope(topic, body, spec_version), receive, send))
    except (OSError, ClientDisconnect):
        pass

    saved = client.get(f"/api/topics/{topic}/messages").json()["messages"]
    assert saved[-1]["role"] == "assistant"
    assert saved[-1].get("incomplete") is True
    metadata = saved[-1]["retrieval"]["evidence_search"]
    assert metadata["outcome"] == "cancelled"
    trace = client.get(f"/api/topics/{topic}/query-traces").json()["traces"][0]
    assert trace["status"] == "cancelled"
    assert trace.get("assistant_saved") is True
