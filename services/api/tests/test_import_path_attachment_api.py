from __future__ import annotations

import hashlib
import json
import uuid

from fastapi.testclient import TestClient

from lab.conversation_profile import get_conversation_profile, save_conversation_profile
from lab.storage import Store
from tests.test_prerequisite_import_api import _payload, _prepared
from tests.test_summary_imports_api import _body, _client, _import_path


def _id(value: int) -> str:
    return str(uuid.UUID(int=value))


def _revision(session: dict[str, object]) -> str:
    encoded = json.dumps(session, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _hidden_import_session(message: dict[str, object]) -> dict[str, object]:
    question_id, answer_id, alternative_question_id, alternative_answer_id, imported_id = (
        _id(number) for number in range(101, 106)
    )
    message["id"] = imported_id
    return {
        "schema_version": 2,
        "revision": 2,
        "messages": [
            {"id": question_id, "role": "user", "content": "Original question", "file_ids": []},
            {"id": answer_id, "role": "assistant", "content": "Original answer"},
            {"id": alternative_question_id, "role": "user", "content": "Alternative question", "file_ids": []},
            {"id": alternative_answer_id, "role": "assistant", "content": "Alternative answer"},
            message,
        ],
        "paths": [
            {"id": _id(111), "message_ids": [question_id, answer_id]},
            {
                "id": _id(112),
                "origin": {"path_id": _id(111), "question_message_id": question_id},
                "message_ids": [alternative_question_id, alternative_answer_id, imported_id],
            },
        ],
        "active_path_id": _id(111),
        "context": {"limit": 8192},
    }


def test_summary_import_attaches_existing_hidden_record_to_active_path_once(tmp_path):
    client, store, topic, outline, section_id, summary, _model = _client(tmp_path)
    conversation_id = store.create_conversation(topic, "Synthetic versions")["id"]
    url = _import_path(topic, conversation_id)
    payload = _body(outline, section_id, summary)
    initial = client.post(url, json=payload)
    assert initial.status_code == 200
    snapshot = initial.json()["message"]
    session = _hidden_import_session(snapshot)
    store.save_session(topic, session, conversation_id)

    request = {**payload, "path_id": _id(111), "session_revision": _revision(session)}
    attached = client.post(url, json=request)

    assert attached.status_code == 200, attached.text
    result = attached.json()
    assert result["imported"] is False
    assert result["active_path_id"] == _id(111)
    assert [message["id"] for message in result["messages"]] == [_id(101), _id(102), _id(105)]
    saved = store.session(topic, conversation_id)
    assert (
        sum(
            message.get("summary_import", {}).get("import_id") == snapshot["summary_import"]["import_id"]
            for message in saved["messages"]
        )
        == 1
    )
    assert saved["paths"][0]["message_ids"] == [_id(101), _id(102), _id(105)]
    assert saved["paths"][1]["message_ids"] == [_id(103), _id(104), _id(105)]

    before_replay = store.session(topic, conversation_id)
    repeated = client.post(url, json=request)
    assert repeated.status_code == 200
    saved = store.session(topic, conversation_id)
    assert saved == before_replay
    assert saved["paths"][0]["message_ids"].count(_id(105)) == 1
    assert saved["active_path_id"] == _id(111)


def test_prerequisite_import_attaches_hidden_snapshot_without_recopy_or_path_switch(tmp_path, monkeypatch):
    app, client, topic = _prepared(tmp_path, monkeypatch)
    store: Store = app.state.deps.store
    conversation_id = store.create_conversation(topic, "Synthetic versions")["id"]
    source = client.post(
        f"/api/topics/{topic}/conversations/{conversation_id}/prerequisite-imports",
        json=_payload(),
    )
    assert source.status_code == 200
    snapshot = source.json()["message"]
    session = _hidden_import_session(snapshot)
    store.save_session(topic, session, conversation_id)

    request = {
        **_payload(expected_revision=source.json()["learner_context"]["revision"]),
        "path_id": _id(111),
        "session_revision": _revision(session),
    }
    attached = client.post(
        f"/api/topics/{topic}/conversations/{conversation_id}/prerequisite-imports",
        json=request,
    )

    assert attached.status_code == 200, attached.text
    result = attached.json()
    assert result["imported"] is False
    assert result["active_path_id"] == _id(111)
    assert [message["id"] for message in result["messages"]] == [_id(101), _id(102), _id(105)]
    saved = store.session(topic, conversation_id)
    assert (
        sum(
            message.get("prerequisite_import", {}).get("import_id") == snapshot["prerequisite_import"]["import_id"]
            for message in saved["messages"]
        )
        == 1
    )
    assert saved["active_path_id"] == _id(111)
    assert saved["paths"][0]["message_ids"] == [_id(101), _id(102), _id(105)]
    assert saved["paths"][1]["message_ids"] == [_id(103), _id(104), _id(105)]


def test_prerequisite_lost_focus_ack_can_retry_same_attached_import_without_session_write(tmp_path, monkeypatch):
    app, client, topic = _prepared(tmp_path, monkeypatch)
    store: Store = app.state.deps.store
    conversation_id = store.create_conversation(topic, "Synthetic versions")["id"]
    url = f"/api/topics/{topic}/conversations/{conversation_id}/prerequisite-imports"
    initial = client.post(url, json=_payload())
    assert initial.status_code == 200
    snapshot = initial.json()["message"]
    preference = get_conversation_profile(store, topic, conversation_id)
    preference = save_conversation_profile(
        store,
        topic,
        conversation_id,
        updates={"active_assessment": None},
        expected_revision=preference["revision"],
    )
    session = _hidden_import_session(snapshot)
    store.save_session(topic, session, conversation_id)
    request = {
        **_payload(expected_revision=preference["revision"]),
        "path_id": _id(111),
        "session_revision": _revision(session),
    }
    import_module = __import__("lab.web.prerequisite_imports", fromlist=["save_conversation_profile"])
    original_save_focus = import_module.save_conversation_profile

    def fail_focus_save(*_args, **_kwargs):
        raise OSError("Synthetic focus acknowledgement failure")

    monkeypatch.setattr(import_module, "save_conversation_profile", fail_focus_save)
    safe_client = TestClient(app, raise_server_exceptions=False)
    failed = safe_client.post(url, json=request)
    assert failed.status_code == 500
    after_message_commit = store.session(topic, conversation_id)
    assert after_message_commit["paths"][0]["message_ids"] == [_id(101), _id(102), _id(105)]
    assert get_conversation_profile(store, topic, conversation_id)["active_assessment"] is None

    monkeypatch.setattr(import_module, "save_conversation_profile", original_save_focus)
    retry = client.post(url, json=request)

    assert retry.status_code == 200, retry.text
    assert retry.json()["imported"] is False
    assert store.session(topic, conversation_id) == after_message_commit
    assert (
        get_conversation_profile(store, topic, conversation_id)["active_assessment"]["assessment_id"] == "assessment-1"
    )


def test_prerequisite_stale_path_does_not_attach_hidden_import_or_change_focus(tmp_path, monkeypatch):
    app, client, topic = _prepared(tmp_path, monkeypatch)
    store: Store = app.state.deps.store
    conversation_id = store.create_conversation(topic, "Synthetic versions")["id"]
    url = f"/api/topics/{topic}/conversations/{conversation_id}/prerequisite-imports"
    initial = client.post(url, json=_payload())
    assert initial.status_code == 200
    snapshot = initial.json()["message"]
    preference = get_conversation_profile(store, topic, conversation_id)
    preference = save_conversation_profile(
        store,
        topic,
        conversation_id,
        updates={"active_assessment": None},
        expected_revision=preference["revision"],
    )
    session = _hidden_import_session(snapshot)
    session["active_path_id"] = _id(112)
    store.save_session(topic, session, conversation_id)
    before = store.session(topic, conversation_id)
    request = {
        **_payload(expected_revision=preference["revision"]),
        "path_id": _id(111),
        "session_revision": _revision(session),
    }

    response = client.post(url, json=request)

    assert response.status_code == 409
    assert store.session(topic, conversation_id) == before
    assert get_conversation_profile(store, topic, conversation_id)["active_assessment"] is None
