"""Chat workflow wiring for atomic operation identities."""

from __future__ import annotations

import json
from copy import deepcopy

from fastapi.testclient import TestClient

from lab.web.app import create_app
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
