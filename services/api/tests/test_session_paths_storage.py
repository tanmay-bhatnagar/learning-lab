"""Stored-format boundaries preserve originals and refuse incompatible writers."""

import json
from uuid import uuid4

import pytest

from lab.errors import CorruptData
from lab.storage import Store


def fixture_store(tmp_path):
    store = Store(tmp_path / "Learning", tmp_path / "settings.json")
    topic = store.create("Versioned storage")["id"]
    return store, topic


def versioned():
    message_id, path_id = str(uuid4()), str(uuid4())
    return {
        "schema_version": 2,
        "revision": 1,
        "messages": [{"id": message_id, "role": "user", "content": "Original question", "file_ids": []}],
        "paths": [{"id": path_id, "message_ids": [message_id]}],
        "active_path_id": path_id,
    }


def test_legacy_read_is_byte_preserving_without_backup_or_upgrade(tmp_path):
    store, topic = fixture_store(tmp_path)
    path = store.topic(topic) / "session.json"
    original = b'{ "messages" : [{"role":"user","content":"Old"}] }\n'
    path.write_bytes(original)
    assert store.session(topic)["messages"][0]["content"] == "Old"
    assert path.read_bytes() == original
    assert not path.with_name(path.name + ".v1.bak").exists()


@pytest.mark.parametrize("named", [False, True])
def test_first_v2_save_preserves_exact_legacy_bytes_and_publishes_envelope(tmp_path, named):
    store, topic = fixture_store(tmp_path)
    conversation = store.create_conversation(topic, "Named")["id"] if named else "default"
    name = "session.json" if not named else f"conversation_{conversation}.json"
    path = store.topic(topic) / name
    original = b'{"messages": [{"role": "user", "content": "Original question", "file_ids": []}]}\n'
    path.write_bytes(original)
    session = versioned()
    store.save_session(topic, session, conversation)
    persisted = json.loads(path.read_text())
    assert isinstance(persisted["messages"], dict)
    assert persisted["messages"]["schema_version"] == 2
    assert path.with_name(path.name + ".v1.bak").read_bytes() == original
    assert store.session(topic, conversation) == session
    with pytest.raises((TypeError, AttributeError)):
        [message["role"] for message in persisted["messages"]]


def test_v2_rewrite_keeps_original_backup_and_ledger(tmp_path):
    store, topic = fixture_store(tmp_path)
    store.save_session(topic, {"messages": []})
    path = store.topic(topic) / "session.json"
    original = path.read_bytes()
    session = versioned()
    store.save_session(topic, session)
    store.save_session(topic, {**session, "revision": 2})
    assert path.with_name(path.name + ".v1.bak").read_bytes() == original
    assert store.session(topic)["revision"] == 2


def test_conflicting_backup_blocks_upgrade_without_replacing_any_bytes(tmp_path):
    store, topic = fixture_store(tmp_path)
    store.save_session(topic, {"messages": []})
    path = store.topic(topic) / "session.json"
    original = path.read_bytes()
    backup = path.with_name(path.name + ".v1.bak")
    backup.write_bytes(b"different prior backup")
    with pytest.raises(CorruptData, match="backup"):
        store.save_session(topic, versioned())
    assert path.read_bytes() == original
    assert backup.read_bytes() == b"different prior backup"


def test_unknown_envelope_is_rejected_without_rewrite(tmp_path):
    store, topic = fixture_store(tmp_path)
    path = store.topic(topic) / "session.json"
    original = b'{"messages":{"schema_version":99,"records":[]}}'
    path.write_bytes(original)
    with pytest.raises(CorruptData):
        store.session(topic)
    assert path.read_bytes() == original
