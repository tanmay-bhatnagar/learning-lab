"""Chat publication must not overwrite a completed answer after an ambiguous save."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from lab.web.app import create_app
from tests.fakes import FakeModel
from tests.test_evidence_chat import EvidenceModel, _app, _retriever, _topic_with_index
from tests.test_query_traces import payload


def _events(response) -> list[dict[str, object]]:
    return [json.loads(line) for line in response.text.splitlines() if line.strip()]


def _install_write_then_raise(store):
    original_save = store.save_session
    assistant_writes: list[dict[str, object]] = []
    failed = False

    def save(topic, session, conversation_id="default"):
        nonlocal failed
        if any(message.get("role") == "assistant" for message in session.get("messages", [])):
            assistant_writes.append(session)
            if not failed:
                failed = True
                original_save(topic, session, conversation_id)
                raise OSError("private post-write acknowledgement failure")
            original_save(topic, session, conversation_id)
        else:
            original_save(topic, session, conversation_id)

    store.save_session = save
    return assistant_writes


def _assert_saved_complete_operation(store, topic, expected_content):
    session = store.session(topic)
    users = [message for message in session["messages"] if message["role"] == "user"]
    assistants = [message for message in session["messages"] if message["role"] == "assistant"]
    assert len(users) == 1
    assert len(assistants) == 1
    operation = users[0]["chat_operation"]
    assert operation["status"] == "completed"
    assert assistants[0]["content"] == expected_content
    assert assistants[0].get("incomplete") is not True
    assert assistants[0]["operation_id"] == operation["operation_id"]
    assert assistants[0]["turn_id"] == operation["turn_id"]


def test_ordinary_write_then_raise_preserves_one_complete_answer(tmp_path):
    client = TestClient(
        create_app(tmp_path / "Learning", tmp_path / "settings.json", model_backend=FakeModel()),
        raise_server_exceptions=False,
    )
    topic = client.post("/api/topics", json={"name": "Ordinary ambiguous save"}).json()["id"]
    assistant_writes = _install_write_then_raise(client.app.state.deps.store)

    response = client.post(f"/api/topics/{topic}/chat", json=payload("Question"))

    _assert_saved_complete_operation(client.app.state.deps.store, topic, "answer")
    assert len(assistant_writes) == 1
    assert not any(event["type"] == "done" for event in _events(response))


def test_extra_search_write_then_raise_preserves_one_complete_answer(tmp_path):
    model = EvidenceModel(
        [json.dumps({"action": "answer", "answer": "Grounded.", "source_labels": ["E1"], "query": ""})]
    )
    app = _app(tmp_path, model)
    app.state.deps.retriever = _retriever([])
    client = TestClient(app, raise_server_exceptions=False)
    topic, record = _topic_with_index(client)
    assistant_writes = _install_write_then_raise(app.state.deps.store)

    response = client.post(
        f"/api/topics/{topic}/chat",
        json={**payload("Question"), "file_ids": [record["id"]], "extra_search": True},
    )

    _assert_saved_complete_operation(app.state.deps.store, topic, "Grounded.")
    assert len(assistant_writes) == 1
    events = _events(response)
    assert not any(event["type"] == "done" for event in events)
    assert events and events[-1]["type"] == "error"


def test_extra_search_prewrite_failure_keeps_question_without_retrying_assistant_save(tmp_path):
    model = EvidenceModel(
        [json.dumps({"action": "answer", "answer": "Grounded.", "source_labels": ["E1"], "query": ""})]
    )
    app = _app(tmp_path, model)
    app.state.deps.retriever = _retriever([])
    client = TestClient(app, raise_server_exceptions=False)
    topic, record = _topic_with_index(client)
    original_save = app.state.deps.store.save_session
    assistant_attempts = 0

    def fail_before_write(topic_id, session, conversation_id="default"):
        nonlocal assistant_attempts
        if any(message.get("role") == "assistant" for message in session.get("messages", [])):
            assistant_attempts += 1
            raise OSError("private pre-write failure")
        original_save(topic_id, session, conversation_id)

    app.state.deps.store.save_session = fail_before_write

    response = client.post(
        f"/api/topics/{topic}/chat",
        json={**payload("Question"), "file_ids": [record["id"]], "extra_search": True},
    )

    session = app.state.deps.store.session(topic)
    assert [message["role"] for message in session["messages"]] == ["user"]
    assert session["messages"][0]["content"] == "Question"
    assert session["messages"][0]["chat_operation"]["status"] == "running"
    assert assistant_attempts == 1
    assert _events(response)[-1]["type"] == "error"
