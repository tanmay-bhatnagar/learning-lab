"""Exact-identity recovery for accepted chat turns and their saved publications."""

import uuid

import pytest
from fastapi.testclient import TestClient

from lab.errors import CorruptData
from lab.query_traces import finalize, finalize_record, insert_started, started_record, trace_path
from lab.storage import write_json
from lab.web.app import create_app
from tests.fakes import FakeModel


def _id() -> str:
    return str(uuid.uuid4())


def _app(tmp_path):
    app = create_app(tmp_path / "Learning", tmp_path / "state/settings.json", model_backend=FakeModel())
    store = app.state.deps.store
    topic = store.create("Recovery")["id"]
    conversation = store.create_conversation(topic, "Named")["id"]
    return app, topic, conversation


def _marker(operation_id: str, turn_id: str, status: str = "running"):
    return {
        "schema_version": 1,
        "operation_id": operation_id,
        "turn_id": turn_id,
        "status": status,
    }


def _seed_trace(app, topic, conversation, operation_id, *, extra_search=False):
    store = app.state.deps.store
    record = started_record(
        topic_id=topic,
        conversation_id=conversation,
        message_chars=8,
        model="fake",
        think=None,
        context_limit=4096,
        embedding_model=None,
        retrieval_top_k=None,
        now="2026-10-29T00:00:00Z",
        trace_id=operation_id,
    )
    if extra_search:
        record["evidence_search"] = {
            "schema_version": 1,
            "requested": True,
            "action": None,
            "outcome": "in_progress",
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
    insert_started(trace_path(store.topic(topic)), record)
    return record


def _save_session(app, topic, conversation, messages):
    store = app.state.deps.store
    session = {"messages": messages}
    if conversation == "default":
        store.save_session(topic, session)
    else:
        store.save_session(topic, session, conversation)


def test_exact_trace_lookup_checks_operation_topic_and_conversation(tmp_path):
    from lab.query_traces import get_trace

    app, topic, conversation = _app(tmp_path)
    operation_id = _id()
    _seed_trace(app, topic, conversation, operation_id)
    path = trace_path(app.state.deps.store.topic(topic))

    record = get_trace(
        path,
        topic_id=topic,
        conversation_id=conversation,
        operation_id=operation_id,
    )

    assert record["id"] == operation_id
    with pytest.raises(CorruptData):
        get_trace(path, topic_id=topic, conversation_id="default", operation_id=operation_id)
    with pytest.raises(CorruptData):
        get_trace(path, topic_id="another-topic", conversation_id=conversation, operation_id=operation_id)


@pytest.mark.parametrize("conversation_kind", ["default", "named"])
def test_message_read_marks_exact_running_user_interrupted_without_fabricating_answer(tmp_path, conversation_kind):
    app, topic, named = _app(tmp_path)
    conversation = "default" if conversation_kind == "default" else named
    operation_id, turn_id = _id(), _id()
    _seed_trace(app, topic, conversation, operation_id)
    _save_session(
        app,
        topic,
        conversation,
        [
            {"role": "user", "content": "Question", "file_ids": [], "chat_operation": _marker(operation_id, turn_id)},
        ],
    )
    endpoint = (
        f"/api/topics/{topic}/messages"
        if conversation == "default"
        else f"/api/topics/{topic}/conversations/{conversation}/messages"
    )

    response = TestClient(app).get(endpoint)

    assert response.status_code == 200
    messages = response.json()["messages"]
    assert len(messages) == 1
    assert messages[0]["chat_operation"]["status"] == "interrupted"
    assert "assistant" not in [message["role"] for message in messages]
    trace = (
        TestClient(app)
        .get(f"/api/topics/{topic}/query-traces", params={"conversation_id": conversation})
        .json()["traces"][0]
    )
    assert trace["status"] == "error"
    assert trace["error"]["code"] == "interrupted"
    assert trace["output_chars"] is None
    assert trace["thinking_chars"] is None
    assert {"output_chars", "thinking_chars"} <= set(trace["unavailable_fields"])


def test_saved_exact_assistant_wins_over_stale_started_trace_and_repeat_read_is_idempotent(tmp_path):
    app, topic, conversation = _app(tmp_path)
    operation_id, turn_id = _id(), _id()
    _seed_trace(app, topic, conversation, operation_id)
    _save_session(
        app,
        topic,
        conversation,
        [
            {"role": "user", "content": "Question", "file_ids": [], "chat_operation": _marker(operation_id, turn_id)},
            {"role": "assistant", "content": "Saved answer", "operation_id": operation_id, "turn_id": turn_id},
        ],
    )
    client = TestClient(app)
    endpoint = f"/api/topics/{topic}/conversations/{conversation}/messages"

    first = client.get(endpoint).json()
    saved_after_first = app.state.deps.store.session(topic, conversation)
    second = client.get(endpoint).json()
    trace = client.get(f"/api/topics/{topic}/query-traces", params={"conversation_id": conversation}).json()["traces"][
        0
    ]

    assert first == second
    assert saved_after_first == app.state.deps.store.session(topic, conversation)
    assert [message["content"] for message in second["messages"]] == ["Question", "Saved answer"]
    assert second["messages"][0]["chat_operation"]["status"] == "completed"
    assert trace["status"] == "completed"


def test_recovered_trace_reports_only_saved_diagnostic_facts(tmp_path):
    app, topic, conversation = _app(tmp_path)
    operation_id, turn_id = _id(), _id()
    _seed_trace(app, topic, conversation, operation_id)
    citation = {
        "chunk_id": "chunk-17",
        "file_id": "paper-a",
        "file_name": "research.pdf",
        "pages": [4],
        "text": "private excerpt must not be copied",
        "trace": {"rank": 1, "score": 0.9},
    }
    _save_session(
        app,
        topic,
        conversation,
        [
            {"role": "user", "content": "Question", "file_ids": [], "chat_operation": _marker(operation_id, turn_id)},
            {
                "role": "assistant",
                "content": "Saved answer",
                "model": "requested-or-provider-label",
                "operation_id": operation_id,
                "turn_id": turn_id,
                "retrieval": {
                    "mode": "hybrid",
                    "warning": "PRIVATE_WARNING_CANARY from a provider exception",
                    "citations": [citation],
                },
            },
        ],
    )

    TestClient(app).get(f"/api/topics/{topic}/conversations/{conversation}/messages")
    trace = (
        TestClient(app)
        .get(f"/api/topics/{topic}/query-traces", params={"conversation_id": conversation})
        .json()["traces"][0]
    )

    assert trace["retrieval_mode"] == "hybrid"
    assert trace["retrieval_warning"] == "degraded"
    assert trace["recovered_model"] == "requested-or-provider-label"
    assert trace["actual_model"] is None
    assert trace["recovered_citations"] == [{"chunk_id": "chunk-17", "file_id": "paper-a", "pages": [4]}]
    assert trace["retrieved_chunks"] is None
    assert trace["retained_chunks"] is None
    assert {"retrieved_chunks", "retained_chunks", "retrieval_ranks"} <= set(trace["unavailable_fields"])
    assert "private excerpt" not in str(trace["recovered_citations"])
    assert "score" not in str(trace["recovered_citations"])
    assert "PRIVATE_WARNING_CANARY" not in str(trace)


def test_opted_in_recovery_does_not_keep_started_search_counts(tmp_path):
    app, topic, conversation = _app(tmp_path)
    operation_id, turn_id = _id(), _id()
    _seed_trace(app, topic, conversation, operation_id, extra_search=True)
    _save_session(
        app,
        topic,
        conversation,
        [
            {"role": "user", "content": "Question", "file_ids": [], "chat_operation": _marker(operation_id, turn_id)},
            {
                "role": "assistant",
                "content": "Saved answer",
                "model": "qwen-local",
                "operation_id": operation_id,
                "turn_id": turn_id,
                "retrieval": {"mode": "hybrid", "citations": []},
            },
        ],
    )

    TestClient(app).get(f"/api/topics/{topic}/conversations/{conversation}/messages")
    trace = (
        TestClient(app)
        .get(f"/api/topics/{topic}/query-traces", params={"conversation_id": conversation})
        .json()["traces"][0]
    )

    assert trace["evidence_search"] is None
    assert {"evidence_search", "generation_count", "lookup_count"} <= set(trace["unavailable_fields"])


def test_incomplete_saved_assistant_stays_incomplete_and_missing_trace_is_separate_warning(tmp_path):
    app, topic, conversation = _app(tmp_path)
    operation_id, turn_id = _id(), _id()
    _save_session(
        app,
        topic,
        conversation,
        [
            {"role": "user", "content": "Question", "file_ids": [], "chat_operation": _marker(operation_id, turn_id)},
            {
                "role": "assistant",
                "content": "Partial but plausible answer",
                "incomplete": True,
                "operation_id": operation_id,
                "turn_id": turn_id,
            },
        ],
    )

    response = TestClient(app).get(f"/api/topics/{topic}/conversations/{conversation}/messages")

    operation = response.json()["messages"][0]["chat_operation"]
    assert operation["status"] == "incomplete"
    assert operation["recovery_warning"] == "missing_trace"
    assert response.json()["messages"][1]["incomplete"] is True


def test_malformed_or_duplicated_operation_links_fail_without_rewriting_saved_session(tmp_path):
    from lab.chat_recovery import recover_chat_session

    app, topic, conversation = _app(tmp_path)
    operation_id, turn_id = _id(), _id()
    _seed_trace(app, topic, conversation, operation_id)
    messages = [
        {"role": "user", "content": "Question", "file_ids": [], "chat_operation": _marker(operation_id, turn_id)},
        {"role": "assistant", "content": "Answer", "operation_id": operation_id, "turn_id": turn_id},
        {"role": "assistant", "content": "Duplicate", "operation_id": operation_id, "turn_id": turn_id},
    ]
    _save_session(app, topic, conversation, messages)
    path = app.state.deps.store.topic(topic) / f"conversation_{conversation}.json"
    before = path.read_bytes()

    with pytest.raises(CorruptData):
        recover_chat_session(app.state.deps.store, topic, conversation, now="2026-10-29T00:01:00Z")

    assert path.read_bytes() == before


def test_non_object_session_fails_without_rewriting_saved_bytes(tmp_path):
    app, topic, conversation = _app(tmp_path)
    session_path = app.state.deps.store.topic(topic) / f"conversation_{conversation}.json"
    session_path.write_bytes(b"[]")

    response = TestClient(app, raise_server_exceptions=False).get(
        f"/api/topics/{topic}/conversations/{conversation}/messages"
    )

    assert response.status_code == 500
    assert session_path.read_bytes() == b"[]"


def test_unknown_recovery_warning_is_corrupt_and_preserves_session_bytes(tmp_path):
    app, topic, conversation = _app(tmp_path)
    operation_id, turn_id = _id(), _id()
    _seed_trace(app, topic, conversation, operation_id)
    marker = _marker(operation_id, turn_id)
    marker["recovery_warning"] = "private failure detail"
    _save_session(
        app,
        topic,
        conversation,
        [{"role": "user", "content": "Question", "file_ids": [], "chat_operation": marker}],
    )
    session_path = app.state.deps.store.topic(topic) / f"conversation_{conversation}.json"
    before = session_path.read_bytes()

    response = TestClient(app, raise_server_exceptions=False).get(
        f"/api/topics/{topic}/conversations/{conversation}/messages"
    )

    assert response.status_code == 500
    assert session_path.read_bytes() == before


def test_corrupt_trace_database_fails_read_without_rewriting_saved_answer(tmp_path):
    app, topic, conversation = _app(tmp_path)
    operation_id, turn_id = _id(), _id()
    _seed_trace(app, topic, conversation, operation_id)
    _save_session(
        app,
        topic,
        conversation,
        [
            {"role": "user", "content": "Question", "file_ids": [], "chat_operation": _marker(operation_id, turn_id)},
            {"role": "assistant", "content": "Saved answer", "operation_id": operation_id, "turn_id": turn_id},
        ],
    )
    topic_path = app.state.deps.store.topic(topic)
    trace_path(topic_path).write_bytes(b"not a sqlite database")
    session_path = topic_path / f"conversation_{conversation}.json"
    before = session_path.read_bytes()

    response = TestClient(app, raise_server_exceptions=False).get(
        f"/api/topics/{topic}/conversations/{conversation}/messages"
    )

    assert response.status_code == 500
    assert session_path.read_bytes() == before


def test_terminal_trace_conflict_warns_without_replacing_saved_completion(tmp_path):
    app, topic, conversation = _app(tmp_path)
    operation_id, turn_id = _id(), _id()
    trace = _seed_trace(app, topic, conversation, operation_id)
    failed = finalize_record(
        trace,
        status="error",
        now="2026-10-29T00:01:00Z",
        stage="generation",
        total_ms=12,
        error={"stage": "generation", "code": "generation_failed"},
    )
    assert finalize(trace_path(app.state.deps.store.topic(topic)), failed)
    _save_session(
        app,
        topic,
        conversation,
        [
            {
                "role": "user",
                "content": "Question",
                "file_ids": [],
                "chat_operation": _marker(operation_id, turn_id, "completed"),
            },
            {"role": "assistant", "content": "Saved answer", "operation_id": operation_id, "turn_id": turn_id},
        ],
    )

    messages = TestClient(app).get(f"/api/topics/{topic}/conversations/{conversation}/messages").json()["messages"]

    assert messages[0]["chat_operation"]["status"] == "completed"
    assert messages[0]["chat_operation"]["recovery_warning"] == "conflicting_trace"
    assert messages[1]["content"] == "Saved answer"


def test_exact_trace_lookup_has_no_recent_history_limit(tmp_path):
    from lab.query_traces import get_trace

    app, topic, conversation = _app(tmp_path)
    path = trace_path(app.state.deps.store.topic(topic))
    records = [
        started_record(
            topic_id=topic,
            conversation_id=conversation,
            message_chars=1,
            model="fake",
            think=None,
            context_limit=4096,
            embedding_model=None,
            retrieval_top_k=None,
            now=f"2026-10-29T00:{index // 60:02d}:{index % 60:02d}Z",
            trace_id=_id(),
        )
        for index in range(1002)
    ]
    for record in records:
        insert_started(path, record)

    result = get_trace(path, topic_id=topic, conversation_id=conversation, operation_id=records[0]["id"])

    assert result["id"] == records[0]["id"]


def test_trace_sql_status_must_match_record_status(tmp_path):
    import sqlite3

    app, topic, conversation = _app(tmp_path)
    operation_id = _id()
    _seed_trace(app, topic, conversation, operation_id)
    path = trace_path(app.state.deps.store.topic(topic))
    with sqlite3.connect(path) as connection:
        connection.execute("UPDATE traces SET status = 'error' WHERE id = ?", (operation_id,))

    from lab.query_traces import get_trace

    with pytest.raises(CorruptData):
        get_trace(path, topic_id=topic, conversation_id=conversation, operation_id=operation_id)


def test_legacy_session_is_not_rewritten_or_linked_by_message_order(tmp_path):
    app, topic, conversation = _app(tmp_path)
    _seed_trace(app, topic, conversation, _id())
    session = {
        "messages": [
            {"role": "user", "content": "Question"},
            {"role": "assistant", "content": "Legacy answer"},
        ]
    }
    _save_session(app, topic, conversation, session["messages"])
    path = app.state.deps.store.topic(topic) / f"conversation_{conversation}.json"
    before = path.read_bytes()

    response = TestClient(app).get(f"/api/topics/{topic}/conversations/{conversation}/messages")

    assert response.json() == session
    assert path.read_bytes() == before
