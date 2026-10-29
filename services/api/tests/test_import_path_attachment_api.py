from __future__ import annotations

import hashlib
import json
import uuid

from fastapi.testclient import TestClient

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

    repeated = client.post(
        url,
        json={**payload, "path_id": _id(111), "session_revision": result["session_revision"]},
    )
    assert repeated.status_code == 200
    saved = store.session(topic, conversation_id)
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
