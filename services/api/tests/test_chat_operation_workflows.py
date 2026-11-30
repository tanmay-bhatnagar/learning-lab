"""Chat workflow wiring for atomic operation identities."""

from __future__ import annotations

import json
from copy import deepcopy
from uuid import uuid4

from fastapi.testclient import TestClient

from lab.web.app import create_app
from lab.chat_operations import accept_operation
from tests.fakes import FakeModel
from tests.test_evidence_chat import EvidenceModel, _app, _retriever, _topic_with_index
from tests.test_query_traces import payload


def _events(response) -> list[dict[str, object]]:
    return [json.loads(line) for line in response.text.splitlines() if line.strip()]


def test_accepted_user_and_completed_assistant_share_trace_operation(tmp_path):
    client = TestClient(create_app(tmp_path / "Learning", tmp_path / "settings.json", model_backend=FakeModel()))
    topic = client.post("/api/topics", json={"name": "Operation link"}).json()["id"]
    store = client.app.state.deps.store
    original_save = store.save_session
    session_writes: list[dict[str, object]] = []

    def capture_save(topic_id, session, conversation_id="default"):
        session_writes.append(deepcopy(session))
        original_save(topic_id, session, conversation_id)

    store.save_session = capture_save
    response = client.post(f"/api/topics/{topic}/chat", json=payload("Question"))

    assert _events(response)[-1]["type"] == "done"
    assert len(session_writes) == 2
    accepted_user = session_writes[0]["messages"][-1]
    assert accepted_user["role"] == "user"
    operation = accepted_user["chat_operation"]
    assert operation["schema_version"] == 1
    assert operation["status"] == "running"
    published_session = session_writes[-1]
    published_user = published_session["messages"][-2]
    assistant = published_session["messages"][-1]
    assert published_user["chat_operation"]["status"] == "completed"
    assert assistant["operation_id"] == operation["operation_id"]
    assert assistant["turn_id"] == operation["turn_id"]
    trace = client.get(f"/api/topics/{topic}/query-traces").json()["traces"][0]
    assert trace["id"] == operation["operation_id"]
    assert trace["user_saved"] is True
    assert trace["assistant_saved"] is True


def test_extra_search_publication_uses_the_same_operation_identity(tmp_path):
    model = EvidenceModel(
        [json.dumps({"action": "answer", "answer": "Grounded.", "source_labels": ["E1"], "query": ""})]
    )
    app = _app(tmp_path, model)
    app.state.deps.retriever = _retriever([])
    client = TestClient(app)
    topic, record = _topic_with_index(client)

    response = client.post(
        f"/api/topics/{topic}/chat",
        json={**payload("Question"), "file_ids": [record["id"]], "extra_search": True},
    )

    assert _events(response)[-1]["type"] == "done"
    messages = client.get(f"/api/topics/{topic}/messages").json()["messages"]
    operation = messages[-2]["chat_operation"]
    assert operation["status"] == "completed"
    assert messages[-1]["operation_id"] == operation["operation_id"]
    assert messages[-1]["turn_id"] == operation["turn_id"]


def test_rejected_preflight_creates_no_accepted_operation_marker(tmp_path):
    client = TestClient(_app(tmp_path, FakeModel()))
    topic = client.post("/api/topics", json={"name": "Rejected preflight"}).json()["id"]

    response = client.post(f"/api/topics/{topic}/chat", json=payload("Question", file_ids=["missing-file"]))

    assert response.status_code == 404
    session = client.get(f"/api/topics/{topic}/messages").json()
    assert session["messages"] == []
    trace = client.get(f"/api/topics/{topic}/query-traces").json()["traces"][0]
    assert trace["user_saved"] is False


def test_new_chat_recovers_orphan_before_accepting_fresh_question(tmp_path):
    model = FakeModel()
    client = TestClient(create_app(tmp_path / "Learning", tmp_path / "settings.json", model_backend=model))
    topic = client.post("/api/topics", json={"name": "Recover before chat"}).json()["id"]
    store = client.app.state.deps.store
    orphan_operation_id = str(uuid4())
    orphan_session = accept_operation({"messages": []}, "Unfinished question", [], orphan_operation_id, str(uuid4()))
    store.save_session(topic, orphan_session)

    response = client.post(f"/api/topics/{topic}/chat", json=payload("Fresh question"))

    assert _events(response)[-1]["type"] == "done"
    saved = store.session(topic)
    users = [message for message in saved["messages"] if message["role"] == "user"]
    assistant = saved["messages"][-1]
    assert users[0]["chat_operation"]["operation_id"] == orphan_operation_id
    assert users[0]["chat_operation"]["status"] == "interrupted"
    assert users[1]["content"] == "Fresh question"
    assert users[1]["chat_operation"]["status"] == "completed"
    assert assistant["operation_id"] == users[1]["chat_operation"]["operation_id"]
    assert len(model.calls) == 1
    serialized_prompt = json.dumps(model.calls)
    assert orphan_operation_id not in serialized_prompt
    assert "chat_operation" not in serialized_prompt


def _capture_writes(store):
    original_save = store.save_session
    writes: list[dict[str, object]] = []

    def capture(topic_id, session, conversation_id="default"):
        writes.append(deepcopy(session))
        original_save(topic_id, session, conversation_id)

    store.save_session = capture
    return writes


def _regeneration_client(tmp_path, *, fail=False):
    model = FakeModel(token_text="CANDIDATE_ANSWER", fail=fail)
    client = TestClient(create_app(tmp_path / "Learning", tmp_path / "settings.json", model_backend=model))
    store = client.app.state.deps.store
    topic = store.create("Regeneration writes")["id"]
    store.save_session(
        topic,
        {
            "messages": [
                {"role": "user", "content": "Original", "file_ids": []},
                {"role": "assistant", "content": "Original answer"},
            ]
        },
    )
    view = client.get(f"/api/topics/{topic}/messages?include_versions=true").json()
    body = {
        "request_id": str(uuid4()),
        "target_message_id": view["messages"][0]["id"],
        "path_id": view["active_path_id"],
        "session_revision": view["session_revision"],
        "question": "Edited",
        "file_ids": [],
        "model": "fake",
        "context_limit": 32768,
        "extra_search": False,
    }
    return client, store, topic, view, body


def test_regeneration_publishes_question_then_answer_with_selection_in_two_writes(tmp_path):
    client, store, topic, view, body = _regeneration_client(tmp_path)
    writes = _capture_writes(store)

    response = client.post(f"/api/topics/{topic}/reprocess", json=body)

    assert _events(response)[-1]["type"] == "done"
    assert len(writes) == 2
    accepted, published = writes
    candidate = accepted["paths"][-1]
    operation = accepted["messages"][-1]["chat_operation"]
    assert accepted["active_path_id"] == view["active_path_id"]
    assert operation["status"] == "running"
    assert candidate["message_ids"] == [accepted["messages"][-1]["id"]]
    assert not any(message.get("operation_id") for message in accepted["messages"])
    assert published["active_path_id"] == candidate["id"]
    assert published["messages"][-2]["chat_operation"]["status"] == "completed"
    assert published["messages"][-1]["operation_id"] == operation["operation_id"]
    assert published["paths"][-1]["message_ids"][-1] == published["messages"][-1]["id"]
    trace = client.get(f"/api/topics/{topic}/query-traces").json()["traces"][0]
    assert trace["id"] == operation["operation_id"]
    assert trace["status"] == "completed"


def test_failed_regeneration_publishes_incomplete_answer_without_switching_selection(tmp_path):
    client, store, topic, view, body = _regeneration_client(tmp_path, fail=True)
    writes = _capture_writes(store)

    response = client.post(f"/api/topics/{topic}/reprocess", json=body)

    assert _events(response)[-1]["type"] == "error"
    assert len(writes) == 2
    final = writes[-1]
    assert final["active_path_id"] == view["active_path_id"]
    assert final["messages"][-2]["chat_operation"]["status"] == "incomplete"
    assert final["messages"][-1]["incomplete"] is True
    assert final["paths"][-1]["message_ids"][-1] == final["messages"][-1]["id"]
    assert final["paths"][0]["message_ids"] == [message["id"] for message in view["messages"]]


def test_versioned_follow_up_publishes_on_the_selected_path_in_two_writes(tmp_path):
    client, store, topic, _view, body = _regeneration_client(tmp_path)
    assert client.post(f"/api/topics/{topic}/reprocess", json=body).status_code == 200
    current = client.get(f"/api/topics/{topic}/messages?include_versions=true").json()
    writes = _capture_writes(store)

    response = client.post(
        f"/api/topics/{topic}/chat",
        json={
            **payload("Follow-up"),
            "path_id": current["active_path_id"],
            "session_revision": current["session_revision"],
        },
    )

    assert _events(response)[-1]["type"] == "done"
    assert len(writes) == 2
    accepted, published = writes
    selected = next(path for path in accepted["paths"] if path["id"] == current["active_path_id"])
    assert selected["message_ids"][-1] == accepted["messages"][-1]["id"]
    assert accepted["messages"][-1]["chat_operation"]["path_id"] == current["active_path_id"]
    others_before = [path for path in current["paths"] if path["id"] != current["active_path_id"]]
    assert [path for path in published["paths"] if path["id"] != current["active_path_id"]] == others_before
    assert published["active_path_id"] == current["active_path_id"]
