"""Revision allocation log and Markdown/JSON reconciliation edge cases for the progress store."""

from __future__ import annotations

import pytest

from lab.errors import Conflict, CorruptData
from lab.storage import Store, read_json, write_json
from lab.topic_progress_store import TopicProgressStore


def _topic(tmp_path):
    store = Store(tmp_path / "Learning", tmp_path / "settings.json")
    topic_id = store.create("Synthetic revision log")["id"]
    return store, TopicProgressStore(store), store.topic(topic_id), topic_id


def _log(topic_path) -> bytes:
    return (topic_path / ".topic-progress.lock").read_bytes()


def test_each_published_revision_is_appended_to_the_log_before_cache_matches_it(tmp_path):
    _store, progress_store, topic_path, topic_id = _topic(tmp_path)

    first = progress_store.save(topic_id, progress="one", expected_revision=0)
    second = progress_store.save(topic_id, progress="two", expected_revision=1)
    third = progress_store.save(topic_id, progress="", expected_revision=2)

    assert [first["revision"], second["revision"], third["revision"]] == [1, 2, 3]
    assert _log(topic_path) == b"1\n2\n3\n"
    assert read_json(topic_path / "progress.json") == third
    assert (topic_path / "progress.md").read_bytes() == b""


def test_unchanged_save_and_plain_reads_do_not_allocate_or_rewrite(tmp_path):
    _store, progress_store, topic_path, topic_id = _topic(tmp_path)
    saved = progress_store.save(topic_id, progress="stable", expected_revision=0)
    cache_bytes = (topic_path / "progress.json").read_bytes()

    assert progress_store.save(topic_id, progress="stable", expected_revision=1) == saved
    assert progress_store.read(topic_id) == saved
    assert progress_store.read(topic_id) == saved

    assert _log(topic_path) == b"1\n"
    assert (topic_path / "progress.json").read_bytes() == cache_bytes


def test_same_content_with_stale_revision_is_still_a_conflict(tmp_path):
    _store, progress_store, topic_path, topic_id = _topic(tmp_path)
    progress_store.save(topic_id, progress="first", expected_revision=0)
    progress_store.save(topic_id, progress="second", expected_revision=1)

    with pytest.raises(Conflict, match="refresh it before saving"):
        progress_store.save(topic_id, progress="second", expected_revision=1)
    assert _log(topic_path) == b"1\n2\n"


def test_torn_final_allocation_is_ignored_and_replaced_by_the_next_reservation(tmp_path):
    _store, progress_store, topic_path, topic_id = _topic(tmp_path)
    progress_store.save(topic_id, progress="one", expected_revision=0)
    progress_store.save(topic_id, progress="two", expected_revision=1)
    (topic_path / ".topic-progress.lock").write_bytes(b"1\n2\n9")

    assert progress_store.read(topic_id)["revision"] == 2
    saved = progress_store.save(topic_id, progress="three", expected_revision=2)

    assert saved["revision"] == 3
    assert _log(topic_path) == b"1\n2\n3\n"


@pytest.mark.parametrize(
    ("log", "message"),
    [
        (b"1\n01\n", "malformed"),
        (b"1\n-2\n", "malformed"),
        (b"1\n\n2\n", "malformed"),
        (b"1\n 2\n", "malformed"),
        (b"2\n2\n", "not increasing"),
        (b"3\n2\n", "not increasing"),
    ],
)
def test_malformed_or_non_increasing_log_fails_visibly_for_read_and_save(tmp_path, log, message):
    _store, progress_store, topic_path, topic_id = _topic(tmp_path)
    (topic_path / ".topic-progress.lock").write_bytes(log)

    with pytest.raises(CorruptData, match=message):
        progress_store.read(topic_id)
    with pytest.raises(CorruptData, match=message):
        progress_store.save(topic_id, progress="refused", expected_revision=0)
    assert not (topic_path / "progress.md").exists()
    assert not (topic_path / "progress.json").exists()
    assert _log(topic_path) == log


def test_burned_revision_is_never_handed_to_a_later_save(tmp_path, monkeypatch):
    _store, progress_store, topic_path, topic_id = _topic(tmp_path)
    progress_store.save(topic_id, progress="kept", expected_revision=0)

    def fail_source_write(*_args, **_kwargs):
        raise OSError("synthetic storage failure")

    monkeypatch.setattr("lab.topic_progress_store.write_text", fail_source_write)
    with pytest.raises(CorruptData, match="could not be saved"):
        progress_store.save(topic_id, progress="lost", expected_revision=1)
    monkeypatch.undo()

    assert _log(topic_path) == b"1\n2\n"
    assert (topic_path / "progress.md").read_text(encoding="utf-8") == "kept"
    current = progress_store.read(topic_id)
    assert current["progress"] == "kept"
    assert current["revision"] >= 2
    with pytest.raises(Conflict):
        progress_store.save(topic_id, progress="stale editor", expected_revision=1)
    following = progress_store.save(topic_id, progress="next", expected_revision=current["revision"])
    assert following["revision"] == current["revision"] + 1


def test_external_markdown_creation_without_cache_starts_at_revision_one(tmp_path):
    _store, progress_store, topic_path, topic_id = _topic(tmp_path)
    (topic_path / "progress.md").write_text("Written outside the app.\n", encoding="utf-8")

    record = progress_store.read(topic_id)

    assert record["revision"] == 1
    assert record["progress"] == "Written outside the app.\n"
    assert record["updated_at"] is not None
    assert read_json(topic_path / "progress.json") == record
    assert _log(topic_path) == b"1\n"


def test_empty_external_markdown_without_cache_publishes_an_empty_projection(tmp_path):
    _store, progress_store, topic_path, topic_id = _topic(tmp_path)
    (topic_path / "progress.md").write_bytes(b"")

    record = progress_store.read(topic_id)

    assert record["revision"] == 1
    assert record["progress"] == ""
    assert read_json(topic_path / "progress.json") == record


def test_external_edit_back_to_identical_text_does_not_bump_revision(tmp_path):
    _store, progress_store, topic_path, topic_id = _topic(tmp_path)
    saved = progress_store.save(topic_id, progress="same text", expected_revision=0)
    (topic_path / "progress.md").write_text("same text", encoding="utf-8")

    assert progress_store.read(topic_id) == saved
    assert _log(topic_path) == b"1\n"


def test_cache_restored_from_an_older_backup_cannot_lower_the_revision(tmp_path):
    _store, progress_store, topic_path, topic_id = _topic(tmp_path)
    progress_store.save(topic_id, progress="A", expected_revision=0)
    progress_store.save(topic_id, progress="B", expected_revision=1)
    progress_store.save(topic_id, progress="A", expected_revision=2)
    write_json(
        topic_path / "progress.json",
        {"version": 1, "revision": 1, "updated_at": "2026-10-20T12:00:00+00:00", "progress": "A"},
    )

    current = progress_store.read(topic_id)

    assert current["progress"] == "A"
    assert current["revision"] >= 3
    with pytest.raises(Conflict):
        progress_store.save(topic_id, progress="stale editor", expected_revision=2)


@pytest.mark.xfail(
    strict=True,
    reason=(
        "BUG: restoring an older coherent backup of both progress.md and progress.json reuses the log high-water "
        "revision for different content, so an editor holding that revision overwrites the restored note unseen"
    ),
)
def test_restored_backup_of_both_public_files_gets_a_fresh_revision(tmp_path):
    _store, progress_store, topic_path, topic_id = _topic(tmp_path)
    backup = progress_store.save(topic_id, progress="A", expected_revision=0)
    progress_store.save(topic_id, progress="B", expected_revision=1)
    (topic_path / "progress.md").write_text("A", encoding="utf-8")
    write_json(topic_path / "progress.json", backup)

    restored = progress_store.read(topic_id)

    assert restored["progress"] == "A"
    assert restored["revision"] > 2
    with pytest.raises(Conflict):
        progress_store.save(topic_id, progress="editor based on B", expected_revision=2)
