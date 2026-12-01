"""Explicit prerequisite handoff to an existing main conversation."""

from copy import deepcopy

import pytest
from fastapi.testclient import TestClient

from lab.conversation_profile import get_conversation_profile
from lab.prerequisite_store import write_prerequisite_attempt
from lab.storage import write_json
from lab.web.app import create_app
from tests.test_prerequisite_store import _assessment, _attempt


def _prepared(tmp_path, monkeypatch):
    app = create_app(tmp_path / "Learning", tmp_path / "settings.json", profile_root=tmp_path / "Profile")
    client = TestClient(app)
    store = app.state.deps.store
    topic = store.create("Synthetic prerequisite handoff")["id"]
    write_json(
        store.topic(topic) / "files.json", [{"id": "synthetic-paper", "name": "synthetic.pdf", "status": "ready"}]
    )
    attempt = {
        **_attempt(status="completed", finished_at="2026-10-12T10:01:00+00:00"),
        "topic_id": topic,
        "started_at": "2026-10-12T10:00:00+00:00",
    }
    assessment = {**_assessment(), "topic_id": topic, "finished_at": attempt["finished_at"]}
    write_prerequisite_attempt(
        store, topic, "synthetic-paper", {**attempt, "status": "generating", "finished_at": None}
    )
    write_prerequisite_attempt(store, topic, "synthetic-paper", attempt, assessment=assessment)
    module = __import__("lab.web.prerequisite_imports", fromlist=["router"])
    monkeypatch.setattr(
        module,
        "get_document_map",
        lambda *_args: {
            "status": "ready",
            "map": {
                "revision": "a" * 64,
                "sections": [{"id": "section-1", "title": "Synthetic Methods", "children": []}],
            },
        },
    )
    if not any(
        getattr(route, "path", None).endswith("/prerequisite-imports")
        for route in app.routes
        if getattr(route, "path", None)
    ):
        app.include_router(module.router(app.state.deps))
    return app, client, topic


def _payload(**updates):
    return {
        "file_id": "synthetic-paper",
        "assessment_id": "assessment-1",
        "revision": "a" * 64,
        "section_id": "section-1",
        "expected_revision": 0,
        **updates,
    }


def test_handoff_uses_captured_existing_destination_idempotently_without_inference(tmp_path, monkeypatch):
    app, client, topic = _prepared(tmp_path, monkeypatch)
    dest = app.state.deps.store.create_conversation(topic, "Main chat")["id"]
    old_default = deepcopy(app.state.deps.store.session(topic))
    url = f"/api/topics/{topic}/conversations/{dest}/prerequisite-imports"
    first = client.post(url, json=_payload())
    assert first.status_code == 200
    assert first.json()["imported"] is True
    assert first.json()["conversation_id"] == dest
    assert len(first.json()["messages"]) == 1
    assert "model-inferred" in first.json()["message"]["content"]
    prefs = get_conversation_profile(app.state.deps.store, topic, dest)
    assert prefs["include_cv"] is False
    assert prefs["active_assessment"]["assessment_id"] == "assessment-1"
    assert prefs["active_assessment"]["goal"] == "Understand synthetic section"
    second = client.post(url, json=_payload(expected_revision=prefs["revision"]))
    assert second.status_code == 200 and second.json()["imported"] is False
    assert second.json()["messages"] == first.json()["messages"]
    assert app.state.deps.store.session(topic) == old_default
    assert (
        client.post(f"/api/topics/{topic}/conversations/unknown/prerequisite-imports", json=_payload()).status_code
        == 404
    )


def test_stale_or_invalid_handoff_has_no_message_or_focus_write(tmp_path, monkeypatch):
    app, client, topic = _prepared(tmp_path, monkeypatch)
    url = f"/api/topics/{topic}/conversations/default/prerequisite-imports"
    before = deepcopy(app.state.deps.store.session(topic))
    for updates in [{"revision": "b" * 64}, {"assessment_id": "missing"}, {"expected_revision": 2}]:
        response = client.post(url, json=_payload(**updates))
        assert response.status_code in {404, 409}
        assert app.state.deps.store.session(topic) == before
        assert get_conversation_profile(app.state.deps.store, topic)["active_assessment"] is None


def test_focus_save_failure_can_retry_without_duplicate_snapshot(tmp_path, monkeypatch):
    app, client, topic = _prepared(tmp_path, monkeypatch)
    module = __import__("lab.web.prerequisite_imports", fromlist=["save_conversation_profile"])
    original = module.save_conversation_profile

    def fail(*_args, **_kwargs):
        raise OSError("Synthetic preference publication failure")

    monkeypatch.setattr(module, "save_conversation_profile", fail)
    url = f"/api/topics/{topic}/conversations/default/prerequisite-imports"
    with TestClient(app, raise_server_exceptions=False) as safeclient:
        assert safeclient.post(url, json=_payload()).status_code == 500
    assert len(app.state.deps.store.session(topic)["messages"]) == 1
    assert get_conversation_profile(app.state.deps.store, topic)["active_assessment"] is None
    monkeypatch.setattr(module, "save_conversation_profile", original)
    retry = client.post(url, json=_payload())
    assert retry.status_code == 200 and retry.json()["imported"] is False
    assert len(retry.json()["messages"]) == 1
    assert get_conversation_profile(app.state.deps.store, topic)["active_assessment"]["assessment_id"] == "assessment-1"


def test_versioned_import_requires_current_path_revision_and_preserves_session_on_refusal(tmp_path, monkeypatch):
    from lab.chat_reprocessing import session_revision

    app, client, topic = _prepared(tmp_path, monkeypatch)
    conversation = app.state.deps.store.create_conversation(topic, "Versioned")["id"]
    question, answer, path = (
        "00000000-0000-0000-0000-000000000001",
        "00000000-0000-0000-0000-000000000002",
        "00000000-0000-0000-0000-000000000003",
    )
    session = {
        "schema_version": 2,
        "revision": 1,
        "messages": [
            {"id": question, "role": "user", "content": "Question", "file_ids": []},
            {"id": answer, "role": "assistant", "content": "Answer"},
        ],
        "paths": [{"id": path, "message_ids": [question, answer]}],
        "active_path_id": path,
    }
    store = app.state.deps.store
    store.save_session(topic, session, conversation)
    session_path = store.topic(topic) / f"conversation_{conversation}.json"
    before = session_path.read_bytes()
    url = f"/api/topics/{topic}/conversations/{conversation}/prerequisite-imports"

    stale = client.post(url, json={**_payload(), "path_id": path, "session_revision": "0" * 64})

    assert stale.status_code == 409
    assert stale.json() == {
        "detail": "The conversation changed. Refresh it before generating or selecting an answer version."
    }
    assert session_path.read_bytes() == before
    assert not app.state.deps.locks[topic].locked()

    current = store.session(topic, conversation)
    result = client.post(
        url,
        json={**_payload(), "path_id": path, "session_revision": session_revision(current)},
    )
    assert result.status_code == 200
    saved = store.session(topic, conversation)
    imported_id = result.json()["message"]["id"]
    assert saved["paths"] == [{"id": path, "message_ids": [question, answer, imported_id]}]
    assert result.json()["session_revision"] == session_revision(saved)


def test_handoff_refuses_when_assessment_section_identity_changed(tmp_path, monkeypatch):
    app, client, topic = _prepared(tmp_path, monkeypatch)
    before = deepcopy(app.state.deps.store.session(topic))

    response = client.post(
        f"/api/topics/{topic}/conversations/default/prerequisite-imports",
        json=_payload(section_id="different-section"),
    )

    assert (response.status_code, response.json()) == (
        409,
        {"detail": "The selected prerequisite assessment source identity changed."},
    )
    assert app.state.deps.store.session(topic) == before
    assert get_conversation_profile(app.state.deps.store, topic)["active_assessment"] is None


def test_handoff_refuses_when_document_map_revision_is_stale(tmp_path, monkeypatch):
    app, client, topic = _prepared(tmp_path, monkeypatch)
    before = deepcopy(app.state.deps.store.session(topic))
    from lab.web import prerequisite_imports as routes

    monkeypatch.setattr(
        routes,
        "get_document_map",
        lambda *_args: {
            "status": "ready",
            "map": {
                "revision": "b" * 64,
                "sections": [{"id": "section-1", "title": "Synthetic Methods", "children": []}],
            },
        },
    )

    response = client.post(f"/api/topics/{topic}/conversations/default/prerequisite-imports", json=_payload())

    assert (response.status_code, response.json()) == (
        409,
        {"detail": "Reload the current document map before adding prerequisites."},
    )
    assert app.state.deps.store.session(topic) == before
    assert get_conversation_profile(app.state.deps.store, topic)["active_assessment"] is None


def test_handoff_refuses_a_busy_topic_without_writing_the_conversation(tmp_path, monkeypatch):
    import asyncio

    from lab.errors import Conflict
    from lab.web.locks import acquire_topic_lock
    from lab.web.prerequisite_imports import PrerequisiteImportInput, router

    app, _client, topic = _prepared(tmp_path, monkeypatch)
    deps = app.state.deps
    before = deepcopy(deps.store.session(topic))
    endpoint = router(deps).routes[0].endpoint
    body = PrerequisiteImportInput(**_payload())

    async def import_while_busy():
        lease = await acquire_topic_lock(deps.locks, topic)
        try:
            with pytest.raises(Conflict, match="This topic is busy"):
                await asyncio.wait_for(endpoint(topic, "default", body), timeout=1)
        finally:
            lease.release()

    asyncio.run(import_while_busy())

    assert deps.store.session(topic) == before
    assert get_conversation_profile(deps.store, topic)["active_assessment"] is None
    assert not deps.locks[topic].locked()
