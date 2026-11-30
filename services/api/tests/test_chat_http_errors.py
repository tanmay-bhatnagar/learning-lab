"""Chat route error taxonomy: status, trace boundary and no-side-effect guarantees for every refusal."""

from __future__ import annotations

import asyncio

import pytest

from lab.storage import write_json
from lab.web.locks import acquire_topic_lock
from tests.chat_stream_support import (
    ScriptedModel,
    chat_body,
    chat_url,
    make_client,
    messages_url,
    ndjson,
    new_conversation,
    new_topic,
    traces,
)

INVALID_ID = "Invalid ID: use lowercase letters, digits, hyphens or underscores."
UNSAFE_IDS = ["UPPER", "a.b", "-leading", "x" * 81, "%2E%2E", "%00", "caf%C3%A9", "sp%20ace"]


@pytest.fixture
def chat(tmp_path):
    model = ScriptedModel()
    client = make_client(tmp_path, model)
    topic = new_topic(client, "Errors")
    conversation = new_conversation(client, topic)
    return client, model, topic, conversation


def _assert_nothing_happened(client, model, topic, conversation):
    assert model.calls == []
    assert client.get(messages_url(topic)).json()["messages"] == []
    assert client.get(messages_url(topic, conversation)).json()["messages"] == []
    assert not client.app.state.deps.locks.get(topic, asyncio.Lock()).locked()
    follow_up = client.post(chat_url(topic), json=chat_body("Follow-up"))
    assert follow_up.status_code == 200
    assert ndjson(follow_up.text)[-1]["type"] == "done"


def _assert_preflight_trace(client, topic, *, status, conversation, exception_type, code="preflight_failed"):
    rows = [row for row in traces(client, topic) if row["status"] != "completed"]
    assert len(rows) == 1
    [row] = rows
    assert row["status"] == status
    assert row["conversation_id"] == conversation
    assert row["stage"] == "preflight"
    assert row["error"]["stage"] == "preflight"
    assert row["error"]["code"] == code
    assert row["error"]["exception_type"] == exception_type
    assert row["user_saved"] is row["assistant_saved"] is False
    assert row["user_message_index"] is row["assistant_message_index"] is None
    assert row["finished_at"] is not None
    assert row["output_chars"] == row["thinking_chars"] == 0
    for unavailable in ("prompt_budget", "context_used", "final_context", "preflight_ms", "generation_ms"):
        assert row[unavailable] is None, unavailable
    assert row["first_output_ms"] is None
    return row


@pytest.mark.parametrize("named", [False, True], ids=["default", "named"])
@pytest.mark.parametrize("bad", UNSAFE_IDS)
def test_unsafe_topic_ids_are_refused_before_any_trace_or_save(chat, bad, named):
    client, model, topic, conversation = chat
    url = f"/api/topics/{bad}/conversations/{conversation}/chat" if named else f"/api/topics/{bad}/chat"

    response = client.post(url, json=chat_body())

    assert response.status_code == 400
    assert response.json() == {"detail": INVALID_ID}
    assert sorted(path.name for path in (client.app.state.deps.store.root).iterdir()) == [topic]
    assert not (client.app.state.deps.store.topic(topic) / "query_traces.sqlite").exists()
    _assert_nothing_happened(client, model, topic, conversation)


@pytest.mark.parametrize("named", [False, True], ids=["default", "named"])
def test_unknown_topic_is_not_found_without_creating_it_or_a_trace(chat, named):
    client, model, topic, conversation = chat
    url = chat_url("missing-topic", conversation if named else "default")

    response = client.post(url, json=chat_body())

    assert response.status_code == 404
    assert response.json() == {"detail": "Topic not found."}
    assert not (client.app.state.deps.store.root / "missing-topic").exists()
    assert not (client.app.state.deps.store.topic(topic) / "query_traces.sqlite").exists()
    _assert_nothing_happened(client, model, topic, conversation)


@pytest.mark.parametrize("bad", ["UPPER", "a.b", "x" * 81, "%2E%2E"])
def test_unsafe_conversation_ids_are_invalid_input(chat, bad):
    client, model, topic, conversation = chat

    response = client.post(f"/api/topics/{topic}/conversations/{bad}/chat", json=chat_body())

    assert response.status_code == 400
    assert response.json() == {"detail": INVALID_ID}
    _assert_nothing_happened(client, model, topic, conversation)


def test_unknown_conversation_is_a_traced_not_found_rejection(chat):
    client, model, topic, conversation = chat

    response = client.post(chat_url(topic, "a" * 32), json=chat_body())

    assert response.status_code == 404
    assert response.json() == {"detail": "Conversation not found in the selected topic."}
    _assert_preflight_trace(client, topic, status="rejected", conversation="a" * 32, exception_type="NotFound")
    _assert_nothing_happened(client, model, topic, conversation)


def test_conversation_from_another_topic_is_not_found_and_leaves_that_topic_untouched(chat):
    client, model, topic, conversation = chat
    other_topic = new_topic(client, "Other")
    foreign = new_conversation(client, other_topic, "Foreign")
    foreign_before = client.get(messages_url(other_topic, foreign)).json()

    response = client.post(chat_url(topic, foreign), json=chat_body("Cross-topic question"))

    assert response.status_code == 404
    assert response.json() == {"detail": "Conversation not found in the selected topic."}
    assert client.get(messages_url(other_topic, foreign)).json() == foreign_before
    assert traces(client, other_topic) == []
    _assert_preflight_trace(client, topic, status="rejected", conversation=foreign, exception_type="NotFound")
    _assert_nothing_happened(client, model, topic, conversation)


def _record(file_id, **updates):
    return {"id": file_id, "name": f"{file_id}.pdf", "status": "ready", "markdown_name": f"{file_id}.md", **updates}


ATTACHMENT_CASES = [
    pytest.param([], ["missing-file"], 404, "Attachment not found in the selected topic.", "NotFound", id="missing"),
    pytest.param(
        [_record("busy-file", status="processing")],
        ["busy-file"],
        409,
        "Attachment busy-file.pdf is not ready; check its conversion error.",
        "Conflict",
        id="processing",
    ),
    pytest.param(
        [_record("failed-file", status="error", error="Conversion failed")],
        ["failed-file"],
        409,
        "Attachment failed-file.pdf is not ready; check its conversion error.",
        "Conflict",
        id="conversion-error",
    ),
    pytest.param(
        [_record("indexed-file", index_status="ready")],
        ["indexed-file"],
        409,
        "Indexed evidence is unavailable for indexed-file.pdf: the topic retrieval index is missing. "
        "Restore retrieval.sqlite or re-upload the selected files before chatting.",
        "Conflict",
        id="index-missing",
    ),
    pytest.param(
        [_record("ok-file"), _record("late-file", status="processing")],
        ["ok-file", "late-file"],
        409,
        "Attachment late-file.pdf is not ready; check its conversion error.",
        "Conflict",
        id="any-unready-file",
    ),
]


@pytest.mark.parametrize("named", [False, True], ids=["default", "named"])
@pytest.mark.parametrize(("records", "file_ids", "status", "detail", "exception_type"), ATTACHMENT_CASES)
def test_attachment_refusals_keep_requested_ids_and_save_nothing(
    chat, named, records, file_ids, status, detail, exception_type
):
    client, model, topic, conversation = chat
    store = client.app.state.deps.store
    write_json(store.topic(topic) / "files.json", records)
    for record in records:
        (store.topic(topic) / record["markdown_name"]).write_text("synthetic markdown", encoding="utf-8")
    target = conversation if named else "default"

    response = client.post(chat_url(topic, target), json=chat_body(file_ids=file_ids))

    assert response.status_code == status
    assert response.json() == {"detail": detail}
    row = _assert_preflight_trace(client, topic, status="rejected", conversation=target, exception_type=exception_type)
    assert row["selected_file_ids"] == file_ids
    _assert_nothing_happened(client, model, topic, conversation)


@pytest.mark.parametrize("named", [False, True], ids=["default", "named"])
def test_prompt_that_cannot_fit_is_does_not_fit_and_not_saved(chat, named):
    client, model, topic, conversation = chat
    target = conversation if named else "default"

    response = client.post(chat_url(topic, target), json=chat_body("Too big for this window", context_limit=1024))

    assert response.status_code == 422
    assert response.json()["detail"].startswith("The selected material does not fit this context limit:")
    _assert_preflight_trace(client, topic, status="rejected", conversation=target, exception_type="DoesNotFit")
    _assert_nothing_happened(client, model, topic, conversation)


def test_extra_search_without_indexed_scope_is_invalid_input(chat):
    client, model, topic, conversation = chat

    response = client.post(chat_url(topic), json=chat_body(extra_search=True))

    assert response.status_code == 400
    assert response.json() == {"detail": "Select at least one indexed document to enable additional evidence search."}
    _assert_preflight_trace(client, topic, status="rejected", conversation="default", exception_type="InvalidInput")
    _assert_nothing_happened(client, model, topic, conversation)


@pytest.mark.parametrize("named", [False, True], ids=["default", "named"])
def test_busy_topic_is_a_conflict_traced_before_the_lease(chat, named):
    client, model, topic, conversation = chat
    target = conversation if named else "default"
    lease = asyncio.run(acquire_topic_lock(client.app.state.deps.locks, topic))
    try:
        response = client.post(chat_url(topic, target), json=chat_body())
    finally:
        lease.release()

    assert response.status_code == 409
    assert response.json() == {"detail": "This topic is busy. Wait for its current upload or reply to finish."}
    row = _assert_preflight_trace(
        client, topic, status="rejected", conversation=target, exception_type="Conflict", code="topic_busy"
    )
    assert row["error"]["summary"] == "Chat could not enter preflight."
    _assert_nothing_happened(client, model, topic, conversation)


def test_corrupt_saved_session_is_a_server_error_trace_and_is_not_rewritten(chat):
    client, model, topic, conversation = chat
    session_path = client.app.state.deps.store.topic(topic) / "session.json"
    session_path.write_text("{broken", encoding="utf-8")

    response = client.post(chat_url(topic), json=chat_body())

    assert response.status_code == 500
    assert response.json() == {"detail": "Invalid saved data in session.json; restore a backup before retrying."}
    assert session_path.read_text(encoding="utf-8") == "{broken"
    _assert_preflight_trace(client, topic, status="error", conversation="default", exception_type="CorruptData")
    assert model.calls == []
    assert not client.app.state.deps.locks[topic].locked()


MALFORMED_BODIES = [
    pytest.param({}, id="empty"),
    pytest.param({"message": "", "model": "fake"}, id="empty-message"),
    pytest.param({"message": "x" * 200_001, "model": "fake"}, id="overlong-message"),
    pytest.param({"message": "x"}, id="missing-model"),
    pytest.param({"message": "x", "model": ""}, id="empty-model"),
    pytest.param({"message": "x", "model": "fake", "context_limit": 1023}, id="context-below-minimum"),
    pytest.param({"message": "x", "model": "fake", "context_limit": 32769}, id="context-above-maximum"),
    pytest.param({"message": "x", "model": "fake", "extra_search": "yes"}, id="non-boolean-extra-search"),
    pytest.param({"message": "x", "model": "fake", "file_ids": "file"}, id="file-ids-not-list"),
    pytest.param({"message": "x", "model": "fake", "file_ids": ["f"] * 101}, id="too-many-files"),
    pytest.param({"message": "x", "model": "fake", "think": 5}, id="numeric-think"),
    pytest.param({"message": "x", "model": "fake", "think": {"level": "high"}}, id="object-think"),
    pytest.param({"message": "x", "model": "fake", "path_id": "not-a-uuid"}, id="malformed-path"),
    pytest.param({"message": "x", "model": "fake", "session_revision": "abc"}, id="malformed-revision"),
]


@pytest.mark.parametrize("named", [False, True], ids=["default", "named"])
@pytest.mark.parametrize("body", MALFORMED_BODIES)
def test_schema_violations_are_rejected_outside_the_trace_boundary(chat, body, named):
    client, model, topic, conversation = chat

    response = client.post(chat_url(topic, conversation if named else "default"), json=body)

    assert response.status_code == 422
    assert isinstance(response.json()["detail"], list)
    assert not (client.app.state.deps.store.topic(topic) / "query_traces.sqlite").exists()
    _assert_nothing_happened(client, model, topic, conversation)


def test_non_json_body_is_rejected_outside_the_trace_boundary(chat):
    client, model, topic, conversation = chat

    response = client.post(chat_url(topic), content=b"not json", headers={"content-type": "application/json"})

    assert response.status_code == 422
    assert not (client.app.state.deps.store.topic(topic) / "query_traces.sqlite").exists()
    _assert_nothing_happened(client, model, topic, conversation)
