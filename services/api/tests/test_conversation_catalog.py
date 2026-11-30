"""Conversation catalog: titles, identities, topic isolation, corruption and orphan recovery."""

from __future__ import annotations

import json
import re
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from lab.web.app import create_app
from tests.conversation_support import legacy_session, regenerate
from lab.session_format import encode_session
from tests.fakes import FakeModel


def _client(tmp_path):
    model = FakeModel()
    app = create_app(
        tmp_path / "Learning", tmp_path / "settings.json", profile_root=tmp_path / "Profile", model_backend=model
    )
    return TestClient(app, raise_server_exceptions=False), app.state.deps.store, model


def _topic(client, name: str = "Catalog") -> str:
    return client.post("/api/topics", json={"name": name}).json()["id"]


def _files(store, topic):
    return {path.name: path.read_bytes() for path in store.topic(topic).iterdir() if path.is_file()}


@pytest.mark.parametrize(
    ("title", "status"),
    [
        ("", 422),
        ("x" * 121, 422),
        ("   ", 400),
        ("Line\nbreak", 400),
        ("Tab\tseparated", 400),
        ("Bell\x07", 400),
        (5, 422),
        (None, 422),
    ],
)
def test_invalid_titles_are_refused_for_create_and_rename_without_catalog_changes(tmp_path, title, status):
    client, store, _model = _client(tmp_path)
    topic = _topic(client)
    created = client.post(f"/api/topics/{topic}/conversations", json={"title": "Keep"}).json()
    before = _files(store, topic)

    created_again = client.post(f"/api/topics/{topic}/conversations", json={"title": title})
    renamed = client.patch(f"/api/topics/{topic}/conversations/{created['id']}", json={"title": title})

    assert created_again.status_code == status
    assert renamed.status_code == status
    assert _files(store, topic) == before
    assert client.get(f"/api/topics/{topic}/conversations").json()["conversations"][-1] == created


@pytest.mark.parametrize(
    ("title", "saved"),
    [("x" * 120, "x" * 120), ("  Padded title  ", "Padded title"), ("Ünïcode ✓", "Ünïcode ✓"), ("A", "A")],
)
def test_valid_titles_are_trimmed_and_persisted(tmp_path, title, saved):
    client, store, _model = _client(tmp_path)
    topic = _topic(client)

    created = client.post(f"/api/topics/{topic}/conversations", json={"title": title})
    renamed = client.patch(f"/api/topics/{topic}/conversations/{created.json()['id']}", json={"title": title})

    assert created.status_code == renamed.status_code == 200
    assert created.json()["title"] == renamed.json()["title"] == saved
    assert json.loads((store.topic(topic) / "conversations.json").read_text())[-1]["title"] == saved


def test_new_conversation_is_a_flat_empty_session_with_a_safe_identity(tmp_path):
    client, store, _model = _client(tmp_path)
    topic = _topic(client)

    created = client.post(f"/api/topics/{topic}/conversations", json={"title": "Fresh"}).json()

    assert re.fullmatch(r"[0-9a-f]{32}", created["id"])
    assert json.loads((store.topic(topic) / f"conversation_{created['id']}.json").read_bytes()) == {"messages": []}
    assert not (store.topic(topic) / "session.json").exists()
    assert client.get(f"/api/topics/{topic}/conversations").json()["conversations"] == [
        {"id": "default", "title": "Default"},
        created,
    ]


def test_default_chat_writes_legacy_session_and_named_chat_writes_only_its_file(tmp_path):
    client, store, _model = _client(tmp_path)
    topic = _topic(client)
    named = client.post(f"/api/topics/{topic}/conversations", json={"title": "Named"}).json()["id"]
    named_path = store.topic(topic) / f"conversation_{named}.json"
    named_before = named_path.read_bytes()
    payload = {"message": "Default question", "file_ids": [], "model": "fake"}

    assert client.post(f"/api/topics/{topic}/chat", json=payload).status_code == 200

    legacy = json.loads((store.topic(topic) / "session.json").read_text())
    assert [message["content"] for message in legacy["messages"]] == ["Default question", "answer"]
    assert named_path.read_bytes() == named_before

    session_before = (store.topic(topic) / "session.json").read_bytes()
    assert client.post(f"/api/topics/{topic}/conversations/{named}/chat", json=payload).status_code == 200
    assert (store.topic(topic) / "session.json").read_bytes() == session_before
    assert (
        client.get(f"/api/topics/{topic}/conversations/default/messages").json()
        == client.get(f"/api/topics/{topic}/messages").json()
    )


@pytest.mark.parametrize("conversation_id", ["Upper", "-leading-dash", "_leading", "a" * 81, "has.dot", "white space"])
def test_unsafe_conversation_ids_are_invalid_input_on_every_route(tmp_path, conversation_id):
    client, store, model = _client(tmp_path)
    topic = _topic(client)
    base = f"/api/topics/{topic}/conversations/{conversation_id}"
    before = _files(store, topic)

    responses = [
        client.get(base + "/messages"),
        client.post(base + "/chat", json={"message": "Question", "file_ids": [], "model": "fake"}),
        client.patch(base, json={"title": "Renamed"}),
        client.put(base + "/path", json={"path_id": str(uuid4()), "session_revision": "0" * 64}),
        client.get(f"/api/topics/{topic}/query-traces", params={"conversation_id": conversation_id}),
    ]

    assert [response.status_code for response in responses] == [400] * len(responses)
    assert {name: data for name, data in _files(store, topic).items() if name != "query_traces.sqlite"} == {
        name: data for name, data in before.items() if name != "query_traces.sqlite"
    }
    assert model.calls == []


@pytest.mark.parametrize("conversation_id", ["..%2F..%2Fsession", "%2e%2e", "%2e%2e%2fsession"])
def test_traversal_shaped_conversation_ids_never_reach_another_file(tmp_path, conversation_id):
    client, store, model = _client(tmp_path)
    topic = _topic(client)
    (store.topic(topic) / "session.json").write_text('{"messages": [{"role": "user", "content": "SECRET_CANARY"}]}')

    response = client.get(f"/api/topics/{topic}/conversations/{conversation_id}/messages")

    assert response.status_code in {400, 404}
    assert "SECRET_CANARY" not in response.text
    assert model.calls == []


def test_conversation_from_another_topic_is_not_found_on_every_route(tmp_path):
    client, store, model = _client(tmp_path)
    first, second = _topic(client, "First"), _topic(client, "Second")
    named = client.post(f"/api/topics/{first}/conversations", json={"title": "Owned"}).json()["id"]
    base = f"/api/topics/{second}/conversations/{named}"
    reprocess = {
        "request_id": str(uuid4()),
        "target_message_id": str(uuid4()),
        "path_id": str(uuid4()),
        "session_revision": "0" * 64,
        "question": "Edited",
        "file_ids": [],
        "model": "fake",
        "context_limit": 32768,
        "extra_search": False,
    }
    before = _files(store, first)

    responses = [
        client.get(base + "/messages"),
        client.get(base + "/messages?include_versions=true"),
        client.post(base + "/chat", json={"message": "Question", "file_ids": [], "model": "fake"}),
        client.post(base + "/reprocess", json=reprocess),
        client.put(base + "/path", json={"path_id": str(uuid4()), "session_revision": "0" * 64}),
        client.patch(base, json={"title": "Stolen"}),
        client.get(f"/api/topics/{second}/query-traces", params={"conversation_id": named}),
    ]

    assert [response.status_code for response in responses] == [404] * len(responses)
    assert _files(store, first) == before
    assert not (store.topic(second) / f"conversation_{named}.json").exists()
    assert model.calls == []


def test_unknown_conversation_in_the_same_topic_is_not_found(tmp_path):
    client, _store, model = _client(tmp_path)
    topic = _topic(client)

    assert client.get(f"/api/topics/{topic}/conversations/abc123/messages").status_code == 404
    assert client.patch(f"/api/topics/{topic}/conversations/abc123", json={"title": "Missing"}).status_code == 404
    assert (
        client.post(
            f"/api/topics/{topic}/conversations/abc123/chat", json={"message": "Q", "file_ids": [], "model": "fake"}
        ).status_code
        == 404
    )
    assert model.calls == []


@pytest.mark.parametrize(
    "catalog",
    [
        pytest.param(b"{not json", id="invalid-json"),
        pytest.param(b'{"id": "default", "title": "Default"}', id="object-not-list"),
        pytest.param(b'["default"]', id="entry-not-object"),
        pytest.param(b'[{"id": "default"}]', id="missing-title"),
        pytest.param(b'[{"id": "default", "title": 7}]', id="title-not-text"),
        pytest.param(b'[{"id": 1, "title": "Default"}]', id="id-not-text"),
        pytest.param(b'[{"id": "default", "title": "Default"}, {"id": "../x", "title": "Up"}]', id="traversal-id"),
        pytest.param(b'[{"id": "other", "title": "Other"}]', id="missing-default"),
        pytest.param(b'[{"id": "default", "title": "A"}, {"id": "default", "title": "B"}]', id="duplicate-default"),
        pytest.param(b"null", id="null"),
    ],
)
def test_corrupt_catalog_is_server_error_on_conversation_routes_without_rewrite(tmp_path, catalog):
    client, store, model = _client(tmp_path)
    topic = _topic(client)
    if b'"other"' in catalog:
        (store.topic(topic) / "conversation_other.json").write_bytes(b'{"messages": []}')
    (store.topic(topic) / "conversations.json").write_bytes(catalog)
    before = _files(store, topic)

    responses = [
        client.get(f"/api/topics/{topic}/conversations"),
        client.post(f"/api/topics/{topic}/conversations", json={"title": "New"}),
        client.get(f"/api/topics/{topic}/messages"),
        client.post(f"/api/topics/{topic}/chat", json={"message": "Question", "file_ids": [], "model": "fake"}),
    ]

    assert [response.status_code for response in responses] == [500] * len(responses)
    assert {name: data for name, data in _files(store, topic).items() if name != "query_traces.sqlite"} == {
        name: data for name, data in before.items() if name != "query_traces.sqlite"
    }
    assert model.calls == []


def test_catalog_entry_whose_session_file_vanished_is_corrupt_without_rewrite(tmp_path):
    client, store, _model = _client(tmp_path)
    topic = _topic(client)
    created = client.post(f"/api/topics/{topic}/conversations", json={"title": "Will vanish"}).json()
    (store.topic(topic) / f"conversation_{created['id']}.json").unlink()
    catalog = (store.topic(topic) / "conversations.json").read_bytes()

    listing = client.get(f"/api/topics/{topic}/conversations")
    messages = client.get(f"/api/topics/{topic}/conversations/{created['id']}/messages")

    assert listing.status_code == messages.status_code == 500
    assert f"conversation_{created['id']}.json" in listing.json()["detail"]
    assert (store.topic(topic) / "conversations.json").read_bytes() == catalog


def test_orphan_sessions_are_recovered_in_filename_order_and_renamable(tmp_path):
    client, store, _model = _client(tmp_path)
    topic = _topic(client)
    path = store.topic(topic)
    existing = client.post(f"/api/topics/{topic}/conversations", json={"title": "Existing"}).json()
    versioned = json.dumps(encode_session(regenerate(legacy_session(1), 0, "New")[0])).encode()
    orphans = {
        "zeta-orphan-chat": b'{"messages": [{"role": "user", "content": "Zeta"}]}',
        "alpha-orphan-chat": versioned,
    }
    for orphan_id, data in orphans.items():
        (path / f"conversation_{orphan_id}.json").write_bytes(data)
    (path / "conversation_Ignored.json").write_bytes(b"not even json")
    (path / "conversation_default.json").write_bytes(b"not even json")

    listing = client.get(f"/api/topics/{topic}/conversations").json()["conversations"]

    assert listing == [
        {"id": "default", "title": "Default"},
        existing,
        {"id": "alpha-orphan-chat", "title": "Recovered chat alpha-or"},
        {"id": "zeta-orphan-chat", "title": "Recovered chat zeta-orp"},
    ]
    assert json.loads((path / "conversations.json").read_text()) == listing
    for orphan_id, data in orphans.items():
        assert (path / f"conversation_{orphan_id}.json").read_bytes() == data
    versions = client.get(f"/api/topics/{topic}/conversations/alpha-orphan-chat/messages?include_versions=true")
    assert [message["content"] for message in versions.json()["messages"]] == ["Edited question", "New"]
    renamed = client.patch(f"/api/topics/{topic}/conversations/zeta-orphan-chat", json={"title": "Named again"})
    assert renamed.json() == {"id": "zeta-orphan-chat", "title": "Named again"}
    assert client.get(f"/api/topics/{topic}/conversations").json()["conversations"][-1] == renamed.json()


@pytest.mark.parametrize(
    "orphan",
    [
        pytest.param(b"{broken", id="invalid-json"),
        pytest.param(b'{"messages": "text"}', id="messages-not-list"),
        pytest.param(b'{"messages": {"schema_version": 9}}', id="unknown-envelope"),
    ],
)
def test_corrupt_orphan_session_fails_listing_without_rewriting_catalog(tmp_path, orphan):
    client, store, _model = _client(tmp_path)
    topic = _topic(client)
    path = store.topic(topic)
    client.get(f"/api/topics/{topic}/conversations")
    catalog = (path / "conversations.json").read_bytes()
    (path / "conversation_orphan.json").write_bytes(orphan)

    response = client.get(f"/api/topics/{topic}/conversations")

    assert response.status_code == 500
    assert (path / "conversations.json").read_bytes() == catalog
    assert (path / "conversation_orphan.json").read_bytes() == orphan


def test_catalog_listing_does_not_rewrite_a_valid_existing_catalog(tmp_path):
    client, store, _model = _client(tmp_path)
    topic = _topic(client)
    client.post(f"/api/topics/{topic}/conversations", json={"title": "One"})
    catalog_path = store.topic(topic) / "conversations.json"
    catalog_path.write_bytes(catalog_path.read_bytes() + b"\n")
    before = catalog_path.read_bytes()
    stat = catalog_path.stat()

    for _ in range(3):
        assert client.get(f"/api/topics/{topic}/conversations").status_code == 200

    assert catalog_path.read_bytes() == before
    assert catalog_path.stat().st_ino == stat.st_ino


@pytest.mark.xfail(
    strict=True,
    reason=(
        "BUG: Store._conversation_title (lab/storage.py) refuses only code points below 32, so DEL, "
        "mid-title C1 controls and U+2028/U+2029 separators pass although its contract and error say "
        "'1–120 printable characters'."
    ),
)
@pytest.mark.parametrize("title", ["Delete\x7fchar", "Next\x85line", "Line\u2028separator", "Para\u2029graph"])
def test_non_printable_control_and_separator_titles_are_refused(tmp_path, title):
    client, _store, _model = _client(tmp_path)
    topic = _topic(client)

    assert client.post(f"/api/topics/{topic}/conversations", json={"title": title}).status_code == 400
