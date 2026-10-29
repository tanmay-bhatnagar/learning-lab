"""Stored-format boundaries preserve originals and refuse incompatible writers."""

import json
from uuid import uuid4

import pytest

from lab.errors import CorruptData
from lab.session_format import decode_session, encode_session
from lab.storage import Store
import lab.storage as storage_module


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


def test_failed_first_v2_publish_does_not_block_later_v1_edits_and_upgrade(tmp_path, monkeypatch):
    store, topic = fixture_store(tmp_path)
    path = store.topic(topic) / "session.json"
    original = b'{"messages": [{"role": "user", "content": "First version"}]}\n'
    path.write_bytes(original)
    real_write_json = storage_module.write_json

    def fail_session_publish(target, data):
        if target == path:
            raise OSError("synthetic session publication failure")
        real_write_json(target, data)

    with monkeypatch.context() as patch:
        patch.setattr(storage_module, "write_json", fail_session_publish)
        with pytest.raises(OSError, match="synthetic"):
            store.save_session(topic, versioned())

    assert path.read_bytes() == original
    first_backup = path.with_name(path.name + ".v1.bak")
    assert first_backup.read_bytes() == original

    store.save_session(
        topic,
        {"messages": [{"role": "user", "content": "Later legacy edit", "file_ids": []}]},
    )
    latest_legacy = path.read_bytes()
    replacement = versioned()
    replacement["revision"] = 2
    store.save_session(topic, replacement)

    assert store.session(topic) == replacement
    backups = {
        candidate.read_bytes()
        for candidate in path.parent.iterdir()
        if candidate.name.startswith(path.name + ".v1") and candidate.name.endswith(".bak")
    }
    assert original in backups
    assert latest_legacy in backups


def test_failed_backup_publication_preserves_original_for_later_upgrade(tmp_path, monkeypatch):
    store, topic = fixture_store(tmp_path)
    path = store.topic(topic) / "session.json"
    original = b'{"messages": [{"role": "user", "content": "Before backup failure"}]}\n'
    path.write_bytes(original)
    real_write_new_bytes = storage_module.write_new_bytes

    def fail_fixed_backup(target, data):
        if target.name.endswith(".v1.bak"):
            raise OSError("synthetic backup publication failure")
        real_write_new_bytes(target, data)

    with monkeypatch.context() as patch:
        patch.setattr(storage_module, "write_new_bytes", fail_fixed_backup)
        with pytest.raises(OSError, match="synthetic"):
            store.save_session(topic, versioned())

    assert path.read_bytes() == original
    store.save_session(
        topic,
        {"messages": [{"role": "user", "content": "After backup failure", "file_ids": []}]},
    )
    latest_legacy = path.read_bytes()
    replacement = versioned()
    replacement["revision"] = 3
    store.save_session(topic, replacement)

    backups = {
        candidate.read_bytes()
        for candidate in path.parent.iterdir()
        if candidate.name.startswith(path.name + ".v1") and candidate.name.endswith(".bak")
    }
    assert original in backups
    assert latest_legacy in backups
    assert store.session(topic) == replacement


@pytest.mark.parametrize(
    "value",
    [
        {"schema_version": True, "messages": []},
        {"schema_version": True, "messages": [{"role": "user", "content": "Legacy"}]},
    ],
)
def test_session_codec_rejects_boolean_legacy_schema_version(value):
    with pytest.raises(CorruptData):
        decode_session(value)
    with pytest.raises(CorruptData):
        encode_session(value)
