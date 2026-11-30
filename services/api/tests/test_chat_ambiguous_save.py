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


def _regeneration_setup(tmp_path):
    model = FakeModel(token_text="CANDIDATE")
    client = TestClient(
        create_app(tmp_path / "Learning", tmp_path / "settings.json", model_backend=model),
        raise_server_exceptions=False,
    )
    store = client.app.state.deps.store
    topic = store.create("Ambiguous regeneration")["id"]
    store.save_session(
        topic,
        {"messages": [{"role": "user", "content": "Q", "file_ids": []}, {"role": "assistant", "content": "A"}]},
    )
    view = client.get(f"/api/topics/{topic}/messages?include_versions=true").json()
    body = {
        "request_id": "00000000-0000-4000-8000-0000000000d1",
        "target_message_id": view["messages"][0]["id"],
        "path_id": view["active_path_id"],
        "session_revision": view["session_revision"],
        "question": "Edited",
        "file_ids": [],
        "model": "fake",
        "context_limit": 32768,
        "extra_search": False,
    }
    return client, store, topic, model, view, body


def _install_publication_failure(store, *, write_first: bool):
    original_save = store.save_session
    attempts: list[dict[str, object]] = []

    def save(topic_id, session, conversation_id="default"):
        if any(message.get("operation_id") for message in session.get("messages", [])):
            attempts.append(session)
            if len(attempts) == 1:
                if write_first:
                    original_save(topic_id, session, conversation_id)
                raise OSError("private publication failure")
        original_save(topic_id, session, conversation_id)

    store.save_session = save
    return attempts


def test_regeneration_write_then_raise_keeps_one_selected_answer_and_replays_without_generation(tmp_path):
    client, store, topic, model, view, body = _regeneration_setup(tmp_path)
    attempts = _install_publication_failure(store, write_first=True)

    response = client.post(f"/api/topics/{topic}/reprocess", json=body)

    assert not any(event["type"] == "done" for event in _events(response))
    assert len(attempts) == 1
    saved = store.session(topic)
    linked = [message for message in saved["messages"] if message.get("operation_id")]
    assert len(linked) == 1 and linked[0]["content"] == "CANDIDATE"
    assert saved["active_path_id"] != view["active_path_id"]
    replay = client.post(f"/api/topics/{topic}/reprocess", json=body)
    assert replay.json()["already_accepted"] is True
    assert replay.json()["status"] == "completed"
    assert len(model.calls) == 1
    assert store.session(topic) == saved


def test_regeneration_publication_failure_keeps_previous_selection_and_recovers_interrupted(tmp_path):
    client, store, topic, model, view, body = _regeneration_setup(tmp_path)
    attempts = _install_publication_failure(store, write_first=False)

    response = client.post(f"/api/topics/{topic}/reprocess", json=body)

    assert _events(response)[-1]["type"] == "error"
    assert len(attempts) == 1
    recovered = client.get(f"/api/topics/{topic}/messages?include_versions=true").json()
    assert recovered["active_path_id"] == view["active_path_id"]
    assert [message["content"] for message in recovered["messages"]] == ["Q", "A"]
    assert recovered["versions"][0]["alternatives"][-1]["status"] == "interrupted"
    assert not any(message.get("operation_id") for message in store.session(topic)["messages"])
    replay = client.post(f"/api/topics/{topic}/reprocess", json=body)
    assert replay.json() == {
        "already_accepted": True,
        "operation_id": recovered["versions"][0]["alternatives"][-1]["path_id"],
        "status": "interrupted",
    }
    assert len(model.calls) == 1
