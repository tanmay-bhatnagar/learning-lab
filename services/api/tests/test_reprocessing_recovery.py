"""Recovery contracts for accepted regeneration attempts."""

from uuid import uuid4

from fastapi.testclient import TestClient

from lab.chat_reprocessing import ReprocessSpec, accept_reprocessing
from lab.web.app import create_app
from tests.fakes import FakeModel


def _setup(tmp_path):
    model = FakeModel(token_text="FRESH_ANSWER")
    app = create_app(tmp_path / "Learning", tmp_path / "settings.json", model_backend=model)
    store = app.state.deps.store
    topic = store.create("Synthetic reprocessing recovery")["id"]
    store.save_session(
        topic,
        {
            "messages": [
                {"role": "user", "content": "Original question", "file_ids": []},
                {"role": "assistant", "content": "Original answer"},
                {"role": "user", "content": "Later question", "file_ids": []},
            ]
        },
    )
    client = TestClient(app)
    base = f"/api/topics/{topic}"
    view = client.get(base + "/messages?include_versions=true").json()
    body = {
        "request_id": str(uuid4()),
        "target_message_id": view["messages"][0]["id"],
        "path_id": view["active_path_id"],
        "session_revision": view["session_revision"],
        "question": "Edited question",
        "file_ids": [],
        "model": "fake",
        "context_limit": 32768,
        "extra_search": False,
    }
    return client, store, topic, base, model, view, body


def _accept_without_dispatch(store, topic, body):
    session = store.session(topic)
    accepted = accept_reprocessing(
        session,
        ReprocessSpec(
            request_id=body["request_id"],
            target_message_id=body["target_message_id"],
            path_id=body["path_id"],
            session_revision=body["session_revision"],
            question=body["question"],
            file_ids=tuple(body["file_ids"]),
            model=body["model"],
            think=None,
            context_limit=body["context_limit"],
            extra_search=False,
        ),
        operation_id=str(uuid4()),
        turn_id=str(uuid4()),
    )
    store.save_session(topic, accepted)
    return accepted


def test_interrupted_candidate_replay_never_dispatches_and_new_id_creates_one_attempt(tmp_path):
    client, store, topic, base, model, original, body = _setup(tmp_path)
    _accept_without_dispatch(store, topic, body)

    recovered = client.get(base + "/messages?include_versions=true").json()

    assert recovered["active_path_id"] == original["active_path_id"]
    assert [message["content"] for message in recovered["messages"]] == [
        "Original question",
        "Original answer",
        "Later question",
    ]
    assert recovered["versions"][0]["alternatives"][-1]["status"] == "interrupted"
    before_replay = store.session(topic)
    replay = client.post(base + "/reprocess", json=body)

    assert replay.status_code == 200
    assert replay.json()["already_accepted"] is True
    assert replay.json()["status"] == "interrupted"
    assert model.calls == []
    assert store.session(topic) == before_replay
    assert client.get(base + "/messages?include_versions=true").json() == recovered
    assert model.calls == []

    current = client.get(base + "/messages?include_versions=true").json()
    fresh_body = {
        **body,
        "request_id": str(uuid4()),
        "target_message_id": current["messages"][0]["id"],
        "path_id": current["active_path_id"],
        "session_revision": current["session_revision"],
    }
    generated = client.post(base + "/reprocess", json=fresh_body)

    assert generated.status_code == 200
    assert len(model.calls) == 1
    selected = client.get(base + "/messages?include_versions=true").json()
    assert selected["active_path_id"] != original["active_path_id"]
    assert selected["messages"][-1]["content"] == "FRESH_ANSWER"
    assert len(store.session(topic)["messages"]) == 6


def test_completed_replay_after_lost_ack_does_not_regenerate_or_reselect(tmp_path):
    client, store, topic, base, model, original, body = _setup(tmp_path)
    completed = client.post(base + "/reprocess", json=body)
    assert completed.status_code == 200
    selected = client.get(base + "/messages?include_versions=true").json()
    switched = client.put(
        base + "/path",
        json={"path_id": original["active_path_id"], "session_revision": selected["session_revision"]},
    )
    assert switched.status_code == 200

    replay = client.post(base + "/reprocess", json=body)

    assert replay.status_code == 200
    assert replay.json()["already_accepted"] is True
    assert replay.json()["status"] == "completed"
    assert len(model.calls) == 1
    assert client.get(base + "/messages?include_versions=true").json()["active_path_id"] == original["active_path_id"]
    assert len(store.session(topic)["messages"]) == 5


def test_interrupted_request_id_reused_with_changed_inputs_conflicts_without_dispatch(tmp_path):
    client, store, topic, base, model, _original, body = _setup(tmp_path)
    _accept_without_dispatch(store, topic, body)
    client.get(base + "/messages?include_versions=true")
    saved = store.session(topic)

    for changes in ({"question": "Changed"}, {"file_ids": ["other"]}, {"think": True}, {"extra_search": True}):
        assert client.post(base + "/reprocess", json={**body, **changes}).status_code == 409

    assert store.session(topic) == saved
    assert model.calls == []
