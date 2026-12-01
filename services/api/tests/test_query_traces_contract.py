"""Documented query trace record shape, content privacy and read-only list route."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from lab import query_traces
from tests.chat_stream_support import (
    ScriptedModel,
    chat_body,
    chat_url,
    done_event,
    indexed_client,
    make_client,
    messages_url,
    ndjson,
    new_conversation,
    new_topic,
    run_asgi,
    synthetic_hit,
    trace_store_bytes,
    traces,
)

DOCUMENTED_FIELDS = frozenset(
    {
        "schema_version",
        "id",
        "topic_id",
        "conversation_id",
        "started_at",
        "finished_at",
        "status",
        "query_chars",
        "requested_model",
        "requested_think",
        "context_limit",
        "actual_model",
        "embedding_model",
        "retrieval_top_k",
        "selected_file_ids",
        "retrieved_chunks",
        "retained_chunks",
        "retrieval_mode",
        "retrieval_warning",
        "prompt_budget",
        "context_used",
        "final_context",
        "cleanup_error",
        "preflight_ms",
        "retrieval_ms",
        "generation_ms",
        "first_output_ms",
        "total_ms",
        "output_chars",
        "thinking_chars",
        "stage",
        "error",
        "user_saved",
        "assistant_saved",
        "user_message_index",
        "assistant_message_index",
    }
)
TIMINGS = ("preflight_ms", "retrieval_ms", "generation_ms", "first_output_ms", "total_ms")
LIMIT_ERROR = {"detail": "limit must be between 1 and 1000."}


def _utc(value):
    parsed = datetime.fromisoformat(value)
    assert parsed.utcoffset() == timedelta(0), value
    return parsed


def _assert_typed(record):
    assert set(record) == DOCUMENTED_FIELDS
    assert record["schema_version"] == 1
    assert record["status"] in {"completed", "rejected", "error", "cancelled"}
    started = _utc(record["started_at"])
    assert _utc(record["finished_at"]) >= started
    for name in TIMINGS:
        value = record[name]
        assert value is None or (isinstance(value, float) and value >= 0), (name, value)
    assert isinstance(record["total_ms"], float)
    for name in ("query_chars", "output_chars", "thinking_chars", "retrieval_top_k", "context_limit"):
        assert type(record[name]) is int and record[name] >= 0, name
    for name in ("user_saved", "assistant_saved"):
        assert type(record[name]) is bool, name
    for flag, index in (("user_saved", "user_message_index"), ("assistant_saved", "assistant_message_index")):
        assert (record[index] is None) is (not record[flag]), index
        assert record[index] is None or (type(record[index]) is int and record[index] >= 0)
    for name in ("retrieved_chunks", "retained_chunks"):
        for chunk in record[name]:
            assert set(chunk) == {"chunk_id", "file_id", "page", "rank", "score"}
    assert {chunk["chunk_id"] for chunk in record["retained_chunks"]} <= {
        chunk["chunk_id"] for chunk in record["retrieved_chunks"]
    }
    assert record["retrieval_warning"] in {None, "degraded"}
    if record["error"] is not None:
        assert set(record["error"]) == {"stage", "code", "exception_type", "summary"}
    if record["final_context"] is not None:
        assert set(record["final_context"]) <= {"used", "limit", "estimated", "truncated_messages"}
    if record["status"] == "rejected":
        for unavailable in ("prompt_budget", "context_used", "final_context", "preflight_ms", "generation_ms"):
            assert record[unavailable] is None, unavailable


def test_records_carry_exactly_the_documented_typed_fields_for_every_outcome(tmp_path):
    model = ScriptedModel()
    client = make_client(tmp_path, model)
    topic = new_topic(client)
    conversation = new_conversation(client, topic)
    scripts = [
        ([{"type": "thinking", "text": "pönder 🤔"}, {"type": "token", "text": "ånswer ☃"}, done_event()], None),
        ([{"type": "token", "text": "half"}, {"type": "error", "message": "provider refused"}], None),
        ([{"type": "token", "text": "half"}], RuntimeError("stream broke")),
    ]
    for events, raise_after in scripts:
        model.events, model.raise_after = events, raise_after
        assert client.post(chat_url(topic, conversation), json=chat_body(think="high")).status_code == 200
    assert client.post(chat_url(topic), json=chat_body(context_limit=1024)).status_code == 422
    assert client.post(chat_url(topic, "b" * 32), json=chat_body()).status_code == 404

    records = traces(client, topic)

    assert sorted(record["status"] for record in records) == ["completed", "error", "error", "rejected", "rejected"]
    for record in records:
        _assert_typed(record)
        assert record["topic_id"] == topic
    completed = next(record for record in records if record["status"] == "completed")
    assert completed["requested_think"] == "high"
    assert completed["context_limit"] == 32768
    assert (completed["output_chars"], completed["thinking_chars"]) == (len("ånswer ☃"), len("pönder 🤔")) == (8, 8)
    assert completed["first_output_ms"] <= completed["total_ms"]
    assert completed["final_context"] == {"used": 42, "limit": 32768, "estimated": True, "truncated_messages": 0}
    assert completed["context_used"] == 42


@pytest.mark.parametrize(
    ("message", "think"),
    [("naïve ☃ 😀", True), ("x" * 5000, None), ("e\u0301", "low"), ("plain", False)],
    ids=["non-ascii", "long", "combining", "think-false"],
)
def test_query_size_counts_characters_and_request_settings_are_echoed(tmp_path, message, think):
    client = make_client(tmp_path, ScriptedModel())
    topic = new_topic(client)

    client.post(chat_url(topic), json=chat_body(message, think=think, context_limit=4096))

    [record] = traces(client, topic)
    assert record["query_chars"] == len(message)
    assert record["requested_think"] == think
    assert record["context_limit"] == 4096
    assert record["requested_model"] == "fake"


CANARIES = {
    "question": "CANARY-QUESTION-7c1d",
    "policy": "CANARY-POLICY-2b9e",
    "cv": "CANARY-CV-5f4a",
    "excerpt": "CANARY-EXCERPT-0d3c",
    "thinking": "CANARY-THINKING-9a8b",
    "answer": "CANARY-ANSWER-6e2f",
    "provider_error": "CANARY-PROVIDER-ERROR-1a7d",
    "exception": "CANARY-EXCEPTION-4c6b",
    "close_error": "CANARY-CLOSE-ERROR-8d2e",
}


def test_retrieval_warning_never_exposes_backend_warning_text():
    canary = "CANARY-QUERY-PRIVATE-7c1d"
    record = query_traces.started_record(
        topic_id="topic",
        conversation_id="conversation",
        message_chars=len(canary),
        model="fake",
        think=None,
        context_limit=4096,
        embedding_model=None,
        retrieval_top_k=None,
        now="2026-12-01T00:00:00+00:00",
        trace_id="trace",
    )

    traced = query_traces.retrieval_fields(
        record,
        selected_file_ids=[],
        search_result={"hits": [], "mode": "keyword", "warning": canary},
        retained_ids=set(),
        citations=[],
        retrieval_ms=0.0,
    )

    assert traced["retrieval_warning"] == "degraded"
    assert canary not in json.dumps(traced)


def test_traces_never_store_question_prompt_answer_thinking_evidence_or_error_text(tmp_path, monkeypatch):
    policy = tmp_path / "policy.md"
    policy.write_text(f"Synthetic runtime policy {CANARIES['policy']}.", encoding="utf-8")
    monkeypatch.setenv("LEARNING_LAB_POLICY_PATH", str(policy))
    model = ScriptedModel(
        [
            {"type": "thinking", "text": CANARIES["thinking"]},
            {"type": "token", "text": CANARIES["answer"]},
            done_event(),
        ]
    )

    async def retriever(store, topic, query, *, file_ids, **_kwargs):
        return {"hits": [synthetic_hit(store.file(topic, file_ids[0]), 0, CANARIES["excerpt"])], "mode": "keyword"}

    client, topic, file_id = indexed_client(tmp_path, model, retriever)
    profile_store = client.app.state.deps.profile_store
    cv = profile_store.register_cv(
        "Synthetic CV.pdf", b"synthetic original", f"Background {CANARIES['cv']}", {"status": "ready"}
    )
    profile_store.select_cv(cv["id"], expected_revision=1)
    learner = f"/api/topics/{topic}/conversations/default/learner-context"
    assert client.patch(learner, json={"expected_revision": 0, "include_cv": True}).status_code == 200
    question = f"Explain {CANARIES['question']}"

    assert client.post(chat_url(topic), json=chat_body(question, file_ids=[file_id])).status_code == 200
    model.events = [{"type": "error", "message": CANARIES["provider_error"]}]
    client.post(chat_url(topic), json=chat_body(question))
    model.events, model.raise_after = [], RuntimeError(CANARIES["exception"])
    client.post(chat_url(topic), json=chat_body(question))
    model.events, model.raise_after = [{"type": "token", "text": "ok"}, done_event()], None
    model.close_error = RuntimeError(CANARIES["close_error"])
    client.post(chat_url(topic), json=chat_body(question))
    model.close_error = None
    client.post(chat_url(topic), json=chat_body(question, context_limit=1024))
    client.post(chat_url(topic), json=chat_body(question, file_ids=["missing-file"]))

    prompt = json.dumps(model.calls[0]["messages"])
    for name in ("question", "policy", "cv", "excerpt"):
        assert CANARIES[name] in prompt, name
    saved = json.dumps(client.get(messages_url(topic)).json())
    assert CANARIES["answer"] in saved and CANARIES["thinking"] in saved
    records = traces(client, topic)
    assert sorted(record["status"] for record in records) == [
        "completed",
        "completed",
        "error",
        "error",
        "rejected",
        "rejected",
    ]
    assert any(record["cleanup_error"] for record in records)
    listed = json.dumps(records, ensure_ascii=False).encode()
    stored = trace_store_bytes(client.app.state.deps.store.topic(topic))
    assert stored
    for name, canary in CANARIES.items():
        assert canary.encode() not in stored, name
        assert canary.encode() not in listed, name
    with sqlite3.connect(client.app.state.deps.store.topic(topic) / "query_traces.sqlite") as connection:
        columns = [row[1] for row in connection.execute("PRAGMA table_info(traces)")]
        rows = connection.execute("SELECT * FROM traces").fetchall()
    assert columns == ["id", "conversation_id", "started_at", "status", "record_json"]
    for row in rows:
        assert json.loads(row[4])["status"] == row[3]


@pytest.fixture
def listing(tmp_path):
    client = make_client(tmp_path, ScriptedModel())
    topic = new_topic(client)
    conversation = new_conversation(client, topic)
    for target in ("default", conversation, "default"):
        assert client.post(chat_url(topic, target), json=chat_body()).status_code == 200
    return client, topic, conversation


@pytest.mark.parametrize("limit", [1, 2, 1000])
def test_list_limit_accepts_documented_bounds_and_truncates_newest_first(listing, limit):
    client, topic, _conversation = listing
    everything = traces(client, topic)

    assert traces(client, topic, limit=limit) == everything[:limit]


@pytest.mark.parametrize(
    ("limit", "status", "body"), [(0, 400, LIMIT_ERROR), (1001, 400, LIMIT_ERROR), (-1, 400, LIMIT_ERROR)]
)
def test_list_limit_outside_bounds_is_invalid_input(listing, limit, status, body):
    client, topic, _conversation = listing

    response = client.get(f"/api/topics/{topic}/query-traces", params={"limit": limit})

    assert (response.status_code, response.json()) == (status, body)


@pytest.mark.parametrize("limit", ["abc", "1.5", ""])
def test_malformed_list_limit_is_a_schema_error(listing, limit):
    client, topic, _conversation = listing

    response = client.get(f"/api/topics/{topic}/query-traces?limit={limit}")

    assert response.status_code == 422


def test_conversation_filter_returns_only_that_conversation(listing):
    client, topic, conversation = listing

    named = traces(client, topic, conversation_id=conversation)
    default = traces(client, topic, conversation_id="default")

    assert [record["conversation_id"] for record in named] == [conversation]
    assert [record["conversation_id"] for record in default] == ["default", "default"]
    assert sorted(record["id"] for record in named + default) == sorted(
        record["id"] for record in traces(client, topic)
    )


def test_list_scope_errors(listing):
    client, topic, _conversation = listing
    other = new_topic(client, "Other topic")
    foreign = new_conversation(client, other)

    cases = {
        f"/api/topics/{topic}/query-traces?conversation_id={'c' * 32}": 404,
        f"/api/topics/{topic}/query-traces?conversation_id={foreign}": 404,
        f"/api/topics/{topic}/query-traces?conversation_id=Bad.Id": 400,
        "/api/topics/missing-topic/query-traces": 404,
        "/api/topics/Bad.Topic/query-traces": 400,
    }

    assert {url: client.get(url).status_code for url in cases} == cases
    assert traces(client, other) == []
    assert not (client.app.state.deps.store.topic(other) / "query_traces.sqlite").exists()


def test_list_orders_by_start_time_then_id_descending(tmp_path):
    client = make_client(tmp_path, ScriptedModel())
    topic = new_topic(client)
    path = query_traces.trace_path(client.app.state.deps.store.topic(topic))
    base = datetime(2026, 1, 1, tzinfo=UTC)
    rows = [("b" * 32, base), ("a" * 32, base + timedelta(seconds=1)), ("c" * 32, base + timedelta(seconds=1))]
    for trace_id, started in reversed(rows):
        record = query_traces.started_record(
            trace_id=trace_id,
            topic_id=topic,
            conversation_id="default",
            message_chars=1,
            model="fake",
            think=None,
            context_limit=32768,
            embedding_model="nomic-embed-text",
            retrieval_top_k=6,
            now=started.isoformat(),
        )
        query_traces.insert_started(path, record)

    assert [record["id"] for record in traces(client, topic)] == ["c" * 32, "a" * 32, "b" * 32]


def test_list_is_read_only_and_empty_without_a_trace_database(listing):
    client, topic, _conversation = listing
    fresh = new_topic(client, "Fresh")
    fresh_path = client.app.state.deps.store.topic(fresh) / "query_traces.sqlite"
    path = client.app.state.deps.store.topic(topic) / "query_traces.sqlite"
    before = (path.read_bytes(), path.stat().st_mtime_ns)

    assert traces(client, fresh) == []
    assert not fresh_path.exists()
    traces(client, topic)
    traces(client, topic, conversation_id="default", limit=1)

    assert (path.read_bytes(), path.stat().st_mtime_ns) == before
    assert sorted(item.name for item in path.parent.iterdir() if item.name.startswith("query_traces")) == [
        "query_traces.sqlite"
    ]


def test_a_running_chat_is_listed_as_started_without_waiting_for_the_topic(tmp_path):
    model = ScriptedModel([{"type": "token", "text": "first"}, done_event()], hold_after=1)
    client = make_client(tmp_path, model)
    topic = new_topic(client)
    body = json.dumps(chat_body()).encode()

    async def scenario():
        pending = [{"type": "http.request", "body": body, "more_body": False}]
        chunks = []

        async def receive():
            if pending:
                return pending.pop(0)
            await asyncio.Event().wait()

        async def send(message):
            if message["type"] == "http.response.body":
                chunks.append(message.get("body", b""))

        running = asyncio.create_task(
            run_asgi(client.app, chat_url(topic), body, receive=receive, send=send, spec_version="2.4")
        )
        await model.held.wait()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=client.app), base_url="http://testserver"
        ) as http:
            during = (await http.get(f"/api/topics/{topic}/query-traces")).json()["traces"]
        model.release.set()
        await running
        return during, ndjson(b"".join(chunks).decode())

    during, events = asyncio.run(scenario())

    [started] = during
    assert started["status"] == "started"
    assert started["finished_at"] is None
    assert events[-1]["type"] == "done"
    [finished] = traces(client, topic)
    assert (finished["id"], finished["status"]) == (started["id"], "completed")
