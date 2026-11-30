"""Corrupt saved conversations fail visibly on every conversation route without being rewritten."""

from __future__ import annotations

import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from lab.chat_paths import operation_message_id
from lab.session_format import encode_session
from lab.web.app import create_app
from tests.conversation_support import legacy_session, regenerate
from tests.fakes import FakeModel

_OPERATION = "00000000-0000-4000-8000-0000000000c1"
_TURN = "00000000-0000-4000-8000-0000000000c2"


def _envelope() -> dict[str, object]:
    session, _operation_id = regenerate(legacy_session(2), 2, "New later answer")
    return encode_session(session)


def _records(value: dict[str, object]) -> list[dict[str, object]]:
    return value["messages"]["records"]


def _first_marker(value: dict[str, object]) -> dict[str, object]:
    return next(record["chat_operation"] for record in _records(value) if "chat_operation" in record)


def _linked_assistant(value: dict[str, object]) -> dict[str, object]:
    return next(record for record in _records(value) if record.get("operation_id"))


def _mutated(mutate) -> bytes:
    value = _envelope()
    mutate(value)
    return json.dumps(value).encode()


def _legacy_with(*messages: dict[str, object]) -> bytes:
    return json.dumps({"messages": list(messages)}).encode()


def _marker(status: str = "running", **updates: object) -> dict[str, object]:
    return {"schema_version": 1, "operation_id": _OPERATION, "turn_id": _TURN, "status": status, **updates}


def _user(**marker_updates: object) -> dict[str, object]:
    return {"role": "user", "content": "Question", "file_ids": [], "chat_operation": _marker(**marker_updates)}


def _assistant(**updates: object) -> dict[str, object]:
    return {"role": "assistant", "content": "Answer", "operation_id": _OPERATION, "turn_id": _TURN, **updates}


CORRUPTIONS = {
    "truncated-json": b'{"messages": [',
    "invalid-utf8": b"\xff\xfe\x00",
    "top-level-list": b"[]",
    "top-level-string": b'"messages"',
    "messages-string": b'{"messages": "text"}',
    "messages-number": b'{"messages": 5}',
    "messages-missing": b'{"context": {}}',
    "legacy-schema-2": b'{"schema_version": 2, "messages": []}',
    "legacy-schema-3": b'{"schema_version": 3, "messages": []}',
    "legacy-schema-string": b'{"schema_version": "1", "messages": []}',
    "legacy-schema-boolean": b'{"schema_version": true, "messages": []}',
    "legacy-message-not-object": _legacy_with("text"),
    "legacy-unknown-status": _legacy_with(_user(status="paused")),
    "legacy-unknown-warning": _legacy_with(_user(status="interrupted", recovery_warning="provider said no")),
    "legacy-marker-on-assistant": _legacy_with({**_assistant(), "chat_operation": _marker()}),
    "legacy-duplicate-assistants": _legacy_with(_user(), _assistant(), _assistant()),
    "legacy-assistant-without-operation": _legacy_with(_assistant()),
    "legacy-turn-mismatch": _legacy_with(_user(), _assistant(turn_id=_OPERATION)),
    "legacy-completed-without-answer": _legacy_with(_user(status="completed")),
    "legacy-interrupted-with-answer": _legacy_with(_user(status="interrupted"), _assistant()),
    "legacy-incomplete-with-complete-answer": _legacy_with(_user(status="incomplete"), _assistant()),
    "envelope-unknown-version": _mutated(lambda value: value["messages"].update(schema_version=3)),
    "envelope-string-version": _mutated(lambda value: value["messages"].update(schema_version="2")),
    "envelope-missing-records": _mutated(lambda value: value["messages"].pop("records")),
    "envelope-extra-field": _mutated(lambda value: value["messages"].update(note="extra")),
    "envelope-conflicting-paths": _mutated(lambda value: value.update(paths=[])),
    "envelope-conflicting-version": _mutated(lambda value: value.update(schema_version=2)),
    "envelope-records-object": _mutated(lambda value: value["messages"].update(records={})),
    "envelope-negative-revision": _mutated(lambda value: value["messages"].update(revision=-1)),
    "dangling-path-reference": _mutated(
        lambda value: value["messages"]["paths"][0]["message_ids"].append(str(uuid4()))
    ),
    "duplicate-message-id": _mutated(lambda value: _records(value)[1].update(id=_records(value)[0]["id"])),
    "shadowing-duplicate-message-id": _mutated(
        lambda value: _records(value).append({**_records(value)[0], "content": "Shadow"})
    ),
    "duplicate-path-reference": _mutated(
        lambda value: value["messages"]["paths"][0]["message_ids"].append(
            value["messages"]["paths"][0]["message_ids"][0]
        )
    ),
    "active-path-missing": _mutated(lambda value: value["messages"].update(active_path_id=str(uuid4()))),
    "origin-parent-missing": _mutated(
        lambda value: value["messages"]["paths"][1]["origin"].update(path_id=str(uuid4()))
    ),
    "origin-cycle": _mutated(
        lambda value: value["messages"]["paths"][0].update(
            origin={
                "path_id": value["messages"]["paths"][1]["id"],
                "question_message_id": value["messages"]["paths"][1]["message_ids"][2],
            }
        )
    ),
    "operation-path-dangling": _mutated(lambda value: _first_marker(value).update(path_id=str(uuid4()))),
    "operation-identity-mismatch": _mutated(
        lambda value: _first_marker(value)["reprocessing"].update(origin_message_id=str(uuid4()))
    ),
    "assistant-turn-mismatch": _mutated(lambda value: _linked_assistant(value).update(turn_id=str(uuid4()))),
    "assistant-unknown-operation": _mutated(
        lambda value: _linked_assistant(value).update(operation_id=_OPERATION, turn_id=_TURN)
    ),
    "duplicate-assistant-per-operation": _mutated(
        lambda value: _records(value).append(
            {
                **_linked_assistant(value),
                "id": operation_message_id(_OPERATION, "assistant"),
            }
        )
    ),
    "completed-without-answer": _mutated(lambda value: _records(value).remove(_linked_assistant(value))),
}


def _setup(tmp_path, named: bool):
    model = FakeModel()
    app = create_app(
        tmp_path / "Learning", tmp_path / "settings.json", profile_root=tmp_path / "Profile", model_backend=model
    )
    store = app.state.deps.store
    topic = store.create("Corruption")["id"]
    conversation = store.create_conversation(topic, "Named")["id"] if named else "default"
    store.conversations(topic)
    name = f"conversation_{conversation}.json" if named else "session.json"
    base = f"/api/topics/{topic}" + (f"/conversations/{conversation}" if named else "")
    return TestClient(app, raise_server_exceptions=False), store, topic, store.topic(topic) / name, base, model


def _requests(base: str):
    path_id = str(uuid4())
    revision = "0" * 64
    return [
        ("get", base + "/messages", None),
        ("get", base + "/messages?include_versions=true", None),
        ("post", base + "/chat", {"message": "Question", "file_ids": [], "model": "fake"}),
        (
            "post",
            base + "/reprocess",
            {
                "request_id": str(uuid4()),
                "target_message_id": str(uuid4()),
                "path_id": path_id,
                "session_revision": revision,
                "question": "Edited",
                "file_ids": [],
                "model": "fake",
                "context_limit": 32768,
                "extra_search": False,
            },
        ),
        ("put", base + "/path", {"path_id": path_id, "session_revision": revision}),
    ]


@pytest.mark.parametrize("named", [False, True], ids=["default", "named"])
@pytest.mark.parametrize("corruption", sorted(CORRUPTIONS))
def test_corrupt_saved_conversation_is_server_error_without_rewrite(tmp_path, named, corruption):
    client, _store, _topic, session_path, base, model = _setup(tmp_path, named)
    session_path.write_bytes(CORRUPTIONS[corruption])
    before = {path.name: path.read_bytes() for path in session_path.parent.iterdir() if path.is_file()}

    for method, url, body in _requests(base):
        response = getattr(client, method)(url, **({"json": body} if body is not None else {}))
        assert response.status_code == 500, (method, url, response.text)
        assert response.json()["detail"]

    after = {path.name: path.read_bytes() for path in session_path.parent.iterdir() if path.is_file()}
    assert after.get(session_path.name) == CORRUPTIONS[corruption]
    assert {name: data for name, data in after.items() if name != "query_traces.sqlite"} == before
    assert model.calls == []


def test_valid_fixture_envelope_is_readable_as_control(tmp_path):
    client, _store, _topic, session_path, base, _model = _setup(tmp_path, named=False)
    session_path.write_bytes(json.dumps(_envelope()).encode())

    response = client.get(base + "/messages?include_versions=true")

    assert response.status_code == 200
    assert [message["content"] for message in response.json()["messages"]] == [
        "Question 0",
        "Answer 0",
        "Edited question",
        "New later answer",
    ]


@pytest.mark.parametrize(
    "corruption",
    ["truncated-json", "envelope-unknown-version", "dangling-path-reference", "legacy-duplicate-assistants"],
)
def test_corrupt_named_conversation_does_not_block_other_conversations(tmp_path, corruption):
    client, store, topic, session_path, _base, _model = _setup(tmp_path, named=True)
    session_path.write_bytes(CORRUPTIONS[corruption])
    other = store.create_conversation(topic, "Healthy")["id"]

    assert client.get(f"/api/topics/{topic}/conversations/{other}/messages").json() == {"messages": []}
    assert client.get(f"/api/topics/{topic}/messages").json() == {"messages": []}
    assert session_path.read_bytes() == CORRUPTIONS[corruption]
