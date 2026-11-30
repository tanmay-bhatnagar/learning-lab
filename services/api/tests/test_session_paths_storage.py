"""Stored-format boundaries preserve originals and refuse incompatible writers."""

import copy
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


def _published():
    from tests.conversation_support import legacy_session, regenerate

    session = legacy_session(2)
    session["context"] = {"used": 1, "limit": 2048}
    return regenerate(session, 2, "New answer")[0]


def test_encoded_envelope_has_exact_fields_and_round_trips_extra_session_data():
    session = _published()

    encoded = encode_session(session)

    assert set(encoded) == {"messages", "context"}
    assert set(encoded["messages"]) == {"schema_version", "revision", "records", "paths", "active_path_id"}
    assert encoded["messages"]["schema_version"] == 2
    assert encoded["messages"]["records"] == session["messages"]
    assert decode_session(json.loads(json.dumps(encoded))) == session


def test_codec_returns_independent_copies():
    session = _published()
    snapshot = copy.deepcopy(session)

    encoded = encode_session(session)
    encoded["messages"]["records"][0]["content"] = "Changed"
    decoded = decode_session(encode_session(session))
    decoded["paths"][0]["message_ids"].clear()

    assert session == snapshot


@pytest.mark.parametrize(
    "legacy", [{"messages": []}, {"schema_version": 1, "messages": [{"role": "user", "content": "x"}]}]
)
def test_legacy_shapes_encode_and_decode_unchanged(legacy):
    snapshot = copy.deepcopy(legacy)

    assert encode_session(legacy) == legacy
    assert decode_session(legacy) == legacy
    encode_session(legacy)["messages"].append({"role": "user", "content": "Encoded"})
    decode_session(legacy)["messages"].append({"role": "user", "content": "Decoded"})

    assert legacy == snapshot


@pytest.mark.parametrize("version", [0, 3, "1", 1.0])
def test_session_codec_refuses_unknown_legacy_schema_versions(version):
    legacy = {"schema_version": version, "messages": []}

    with pytest.raises(CorruptData):
        decode_session(legacy)
    with pytest.raises(CorruptData):
        encode_session(legacy)


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(lambda records: records[-2]["chat_operation"].update(status="interrupted"), id="status-conflict"),
        pytest.param(
            lambda records: records.append({**records[-1], "id": str(uuid4())}), id="duplicate-operation-assistant"
        ),
        pytest.param(lambda records: records[-1].update(turn_id=str(uuid4())), id="turn-mismatch"),
    ],
)
def test_decoder_refuses_operation_corruption_inside_a_valid_path_ledger(mutate):
    encoded = encode_session(_published())
    mutate(encoded["messages"]["records"])

    with pytest.raises(CorruptData):
        decode_session(encoded)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda session: session.update(active_path_id=str(uuid4())),
        lambda session: session["paths"][0]["message_ids"].append(str(uuid4())),
        lambda session: session["messages"].append(
            {
                "role": "assistant",
                "content": "x",
                "id": str(uuid4()),
                "operation_id": str(uuid4()),
                "turn_id": str(uuid4()),
            }
        ),
    ],
)
def test_encoder_refuses_to_write_an_invalid_versioned_session(mutate):
    session = _published()
    mutate(session)

    with pytest.raises(CorruptData):
        encode_session(session)


def test_invalid_versioned_save_leaves_existing_bytes_untouched(tmp_path):
    store, topic = fixture_store(tmp_path)
    path = store.topic(topic) / "session.json"
    original = b'{"messages": [{"role": "user", "content": "Keep"}]}\n'
    path.write_bytes(original)
    session = _published()
    session["active_path_id"] = str(uuid4())

    with pytest.raises(CorruptData):
        store.save_session(topic, session)

    assert path.read_bytes() == original
    assert sorted(item.name for item in path.parent.iterdir() if item.name.startswith("session.json")) == [
        "session.json"
    ]


def test_first_versioned_save_without_prior_file_creates_no_backup(tmp_path):
    store, topic = fixture_store(tmp_path)
    session = versioned()

    store.save_session(topic, session)

    names = sorted(item.name for item in store.topic(topic).iterdir() if item.name.startswith("session.json"))
    assert names == ["session.json"]
    assert store.session(topic) == session


def test_versioned_reads_and_rewrites_never_add_or_replace_backups(tmp_path):
    store, topic = fixture_store(tmp_path)
    path = store.topic(topic) / "session.json"
    original = b'{"messages": []}\n'
    path.write_bytes(original)
    session = versioned()
    store.save_session(topic, session)
    backups = {item.name: (item.read_bytes(), item.stat().st_ino) for item in path.parent.glob("session.json.v1*")}
    assert {data for data, _inode in backups.values()} == {original}

    store.session(topic)
    store.save_session(topic, {**session, "revision": 5})
    store.save_session(topic, {**session, "revision": 6})

    assert {
        item.name: (item.read_bytes(), item.stat().st_ino) for item in path.parent.glob("session.json.v1*")
    } == backups


@pytest.mark.parametrize("named", [False, True])
def test_hash_identified_backup_with_unexpected_bytes_blocks_upgrade(tmp_path, named):
    import hashlib

    store, topic = fixture_store(tmp_path)
    conversation = store.create_conversation(topic, "Named")["id"] if named else "default"
    name = f"conversation_{conversation}.json" if named else "session.json"
    path = store.topic(topic) / name
    original = b'{"messages": [{"role": "user", "content": "Original"}]}\n'
    path.write_bytes(original)
    tampered = path.with_name(f"{name}.v1.{hashlib.sha256(original).hexdigest()}.bak")
    tampered.write_bytes(b"tampered")

    with pytest.raises(CorruptData):
        store.save_session(topic, versioned(), conversation)

    assert path.read_bytes() == original
    assert tampered.read_bytes() == b"tampered"
    assert not path.with_name(name + ".v1.bak").exists()
