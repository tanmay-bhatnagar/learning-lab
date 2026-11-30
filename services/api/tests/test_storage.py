import json
import os

import pytest

from lab import storage
from lab.errors import CorruptData, Forbidden, InvalidInput, NotFound
from lab.storage import (
    Store,
    checked,
    read_bytes,
    read_json,
    valid_id,
    write_bytes,
    write_json,
    write_new_bytes,
    write_text,
)


def test_write_new_bytes_creates_once_and_never_overwrites(tmp_path):
    path = tmp_path.resolve() / "original.pdf"
    write_new_bytes(path, b"%PDF-1.7 first")
    with pytest.raises(FileExistsError):
        write_new_bytes(path, b"%PDF-1.7 second")
    assert path.read_bytes() == b"%PDF-1.7 first"
    assert [item.name for item in path.parent.iterdir()] == ["original.pdf"]


def test_write_new_bytes_leaves_no_partial_file_when_the_write_fails(tmp_path, monkeypatch):
    path = tmp_path.resolve() / "original.pdf"

    def fail(_fd):
        raise OSError("disk full")

    monkeypatch.setattr(storage.os, "fsync", fail)
    with pytest.raises(OSError, match="disk full"):
        write_new_bytes(path, b"%PDF-1.7 data")
    monkeypatch.setattr(storage.os, "fsync", os.fsync)
    assert list(path.parent.iterdir()) == []


def test_write_new_bytes_rejects_non_bytes(tmp_path):
    with pytest.raises(TypeError):
        write_new_bytes(tmp_path.resolve() / "original.pdf", "text")


@pytest.fixture
def root(tmp_path):
    return tmp_path.resolve()


@pytest.mark.parametrize("value", ["a", "0", "topic-1", "a_b", "a" * 80, "abc123-def456_ghi"])
def test_valid_ids_are_lowercase_slugs_up_to_80_characters(value):
    assert valid_id(value) == value


@pytest.mark.parametrize(
    "value",
    ["", "-a", "_a", "A", "a" * 81, "a b", "a.b", "a/b", "..", "é", "a\n", "\na", "a\x00"],
)
def test_invalid_ids_are_rejected_as_invalid_input(value):
    with pytest.raises(InvalidInput):
        valid_id(value)


def test_checked_refuses_a_symlink_anywhere_in_the_path(root):
    real = root / "real"
    (real / "nested").mkdir(parents=True)
    (root / "link").symlink_to(real, target_is_directory=True)
    assert checked(real / "nested" / "file.json") == real / "nested" / "file.json"
    for path in (root / "link", root / "link" / "nested", root / "link" / "nested" / "file.json"):
        with pytest.raises(Forbidden):
            checked(path)


def test_read_bytes_distinguishes_missing_irregular_and_linked_files(root):
    with pytest.raises(NotFound):
        read_bytes(root / "missing.pdf")
    (root / "folder").mkdir()
    with pytest.raises(Forbidden, match="regular files"):
        read_bytes(root / "folder")
    os.mkfifo(root / "pipe")
    with pytest.raises(Forbidden, match="regular files"):
        read_bytes(root / "pipe")
    (root / "target.pdf").write_bytes(b"%PDF-")
    (root / "alias.pdf").symlink_to(root / "target.pdf")
    with pytest.raises(Forbidden, match="Symlink"):
        read_bytes(root / "alias.pdf")
    assert read_bytes(root / "target.pdf") == b"%PDF-"


@pytest.mark.parametrize("raw", [b"{not json", b"\xff\xfe\x00", b""])
def test_unreadable_saved_json_is_corrupt_data_naming_the_file(root, raw):
    (root / "files.json").write_bytes(raw)
    with pytest.raises(CorruptData, match="files.json; restore a backup"):
        read_json(root / "files.json")


def test_missing_json_returns_the_default_without_creating_a_file(root):
    sentinel = object()
    assert read_json(root / "absent.json", sentinel) is sentinel
    assert read_json(root / "absent.json") is None
    assert list(root.iterdir()) == []


def test_write_json_round_trips_unicode_and_leaves_no_temporary_files(root):
    write_json(root / "topic.json", {"name": "Quantenmechanik · 量子"})
    assert read_json(root / "topic.json") == {"name": "Quantenmechanik · 量子"}
    assert "量子" in (root / "topic.json").read_text(encoding="utf-8")
    assert [path.name for path in root.iterdir()] == ["topic.json"]


@pytest.mark.parametrize("writer", [write_json, write_bytes])
def test_failed_replacement_keeps_the_previous_file_and_removes_the_temporary(root, monkeypatch, writer):
    path = root / "files.json"
    path.write_text('[{"id": "kept"}]')

    def fail(_source, _target):
        raise OSError("rename failed")

    monkeypatch.setattr(storage.os, "replace", fail)
    with pytest.raises(OSError, match="rename failed"):
        writer(path, [] if writer is write_json else b"[]")
    assert path.read_text() == '[{"id": "kept"}]'
    assert [item.name for item in root.iterdir()] == ["files.json"]


def test_writers_refuse_to_follow_a_symlinked_target(root):
    outside = root / "outside.json"
    outside.write_text("SECRET")
    (root / "settings.json").symlink_to(outside)
    for write in (lambda: write_json(root / "settings.json", {}), lambda: write_text(root / "settings.json", "x")):
        with pytest.raises(Forbidden):
            write()
    assert outside.read_text() == "SECRET"


def test_writers_reject_values_of_the_wrong_type(root):
    with pytest.raises(TypeError):
        write_bytes(root / "a.bin", "text")
    with pytest.raises(TypeError):
        write_text(root / "a.md", b"bytes")
    assert list(root.iterdir()) == []


def test_store_root_may_not_be_a_symlink(root):
    (root / "real").mkdir()
    (root / "link").symlink_to(root / "real", target_is_directory=True)
    with pytest.raises(Forbidden):
        Store(root / "link", root / "settings.json")


def test_created_topic_ids_are_unique_valid_slugs(root):
    store = Store(root / "Learning", root / "settings.json")
    first = store.create("Quantum Physics!")
    second = store.create("Quantum Physics!")
    unicode_only = store.create("量子")
    long = store.create("x" * 120)
    assert first["id"].startswith("quantum-physics-") and first["id"] != second["id"]
    assert unicode_only["id"].startswith("topic-")
    assert long["id"].startswith("x" * 55 + "-") and len(long["id"]) == 55 + 1 + 12
    for record in (first, second, unicode_only, long):
        assert valid_id(record["id"]) == record["id"]
        assert read_json(root / "Learning" / record["id"] / "topic.json") == record


def test_topic_listing_skips_archived_unsafe_and_incomplete_directories(root):
    learning = root / "Learning"
    store = Store(learning, root / "settings.json")
    beta = store.create("beta")
    alpha = store.create("Alpha")
    archived = store.create("archived")
    write_json(learning / archived["id"] / "topic.json", {**archived, "archived": True})
    (learning / "no-metadata").mkdir()
    (learning / "Upper").mkdir()
    write_json(learning / "Upper" / "topic.json", {"id": "Upper", "name": "Upper"})
    (learning / "stray.json").write_text("{}")
    outside = root / "outside"
    outside.mkdir()
    write_json(outside / "topic.json", {"id": "linked", "name": "Linked"})
    (learning / "linked").symlink_to(outside, target_is_directory=True)

    assert store.topics() == [alpha, beta]
    with pytest.raises(NotFound):
        store.topic(archived["id"])
    with pytest.raises(NotFound):
        store.topic("no-metadata")
    with pytest.raises(Forbidden):
        store.topic("linked")


def test_topics_listing_of_a_missing_root_is_empty_and_creates_nothing(root):
    assert Store(root / "Learning", root / "settings.json").topics() == []
    assert not (root / "Learning").exists()


@pytest.mark.parametrize("name", ["", ".", "..", "a/b", "../x", "a\\b", "/etc/passwd", None, 7])
def test_stored_filenames_must_be_plain_names(root, name):
    store = Store(root / "Learning", root / "settings.json")
    topic = store.create("Files")["id"]
    with pytest.raises(Forbidden, match="Invalid stored filename"):
        store.file_path(topic, name)


def test_file_lookup_validates_the_id_and_stays_within_the_topic(root):
    store = Store(root / "Learning", root / "settings.json")
    first = store.create("First")["id"]
    second = store.create("Second")["id"]
    write_json(root / "Learning" / first / "files.json", [{"id": "abc", "name": "a.pdf"}])
    assert store.file(first, "abc") == {"id": "abc", "name": "a.pdf"}
    with pytest.raises(NotFound, match="Attachment not found"):
        store.file(second, "abc")
    with pytest.raises(InvalidInput):
        store.file(first, "../abc")


@pytest.mark.parametrize(
    "metadata", [[], [1], "topic", 7, True], ids=["empty-list", "list", "string", "number", "boolean"]
)
def test_non_object_topic_metadata_is_corrupt_data_not_a_crash(root, metadata):
    store = Store(root / "Learning", root / "settings.json")
    topic = store.create("Corrupt")["id"]
    write_json(root / "Learning" / topic / "topic.json", metadata)
    with pytest.raises(CorruptData, match="topic.json"):
        store.topic(topic)
    with pytest.raises(CorruptData, match="topic.json"):
        store.topics()


def test_topic_listing_reports_metadata_without_a_name_as_corrupt_data(root):
    store = Store(root / "Learning", root / "settings.json")
    topic = store.create("Nameless")["id"]
    write_json(root / "Learning" / topic / "topic.json", {"id": topic})
    with pytest.raises(CorruptData, match="topic.json"):
        store.topics()


@pytest.mark.parametrize(
    "records",
    [{"id": "abc"}, "files", [1], [{"name": "a.pdf"}], [{"id": 7}]],
    ids=["object", "string", "non-object-record", "record-without-id", "non-text-id"],
)
def test_malformed_file_records_are_corrupt_data_not_a_crash(root, records):
    store = Store(root / "Learning", root / "settings.json")
    topic = store.create("Files")["id"]
    write_json(root / "Learning" / topic / "files.json", records)
    with pytest.raises(CorruptData, match="files.json"):
        store.files(topic)
    with pytest.raises(CorruptData, match="files.json"):
        store.file(topic, "abc")


def test_storage_helpers_accept_the_string_paths_their_signatures_allow(root):
    write_json(str(root / "data.json"), {"ok": True})
    write_bytes(str(root / "data.bin"), b"bytes")
    write_text(str(root / "data.md"), "text")
    assert read_json(str(root / "data.json")) == {"ok": True}
    assert read_json(str(root / "absent.json"), []) == []
    assert read_bytes(str(root / "data.bin")) == b"bytes"
    assert (root / "data.md").read_text() == "text"
