from __future__ import annotations

import multiprocessing
import os
from concurrent.futures import ProcessPoolExecutor

import pytest

from lab.errors import Conflict, CorruptData, Forbidden, InvalidInput, NotFound, TooLarge
from lab.storage import Store, read_json, write_json
from lab.topic_progress import (
    empty_progress,
    progress_context_json,
    project_progress_context,
    validate_progress,
    validate_progress_text,
)
from lab.topic_progress_store import TopicProgressStore


def _topic(tmp_path):
    store = Store(tmp_path / "Learning", tmp_path / "settings.json")
    topic_id = store.create("Synthetic progress")["id"]
    return store, topic_id


def _save_from_process(root, settings, topic_id, progress):
    store = Store(root, settings)
    try:
        TopicProgressStore(store).save(topic_id, progress=progress, expected_revision=0)
    except Conflict:
        return os.getpid(), "conflict"
    return os.getpid(), "success"


def test_empty_progress_and_model_projection_are_compact_and_exact():
    record = empty_progress()
    assert record == {"version": 1, "revision": 0, "updated_at": None, "progress": ""}
    assert project_progress_context(record) is None

    text = "Knows basic algebra; still unsure about fractions.\n"
    assert project_progress_context({**record, "progress": text}) == {"progress": text}
    assert set(validate_progress(record)) == {"version", "revision", "updated_at", "progress"}


@pytest.mark.parametrize(
    "value",
    [
        {"version": 2, "revision": 0, "updated_at": None, "progress": ""},
        {"version": 1, "revision": True, "updated_at": None, "progress": ""},
        {"version": 1, "revision": 0, "updated_at": "not-a-date", "progress": ""},
        {"version": 1, "revision": 0, "updated_at": None, "progress": 1},
        {"version": 1, "revision": 0, "updated_at": None, "progress": "", "next": "invented"},
        None,
        [],
        "progress",
        {"version": 1, "revision": 0, "updated_at": None},
        {"version": "1", "revision": 0, "updated_at": None, "progress": ""},
        {"version": True, "revision": 0, "updated_at": None, "progress": ""},
        {"version": 1, "revision": -1, "updated_at": None, "progress": ""},
        {"version": 1, "revision": 1.0, "updated_at": None, "progress": ""},
        {"version": 1, "revision": 0, "updated_at": "2026-10-20T12:00:00", "progress": ""},
        {"version": 1, "revision": 0, "updated_at": 0, "progress": ""},
        {"version": 1, "revision": 0, "updated_at": None, "progress": None},
        {"version": 1, "revision": 0, "updated_at": None, "progress": "x" * 16_385},
    ],
)
def test_progress_schema_rejects_invalid_or_extra_fields(value):
    with pytest.raises(CorruptData):
        validate_progress(value)


@pytest.mark.parametrize(
    ("text", "fits"),
    [
        ("a" * 16_384, True),
        ("a" * 16_385, False),
        ("é" * 8_192, True),
        ("é" * 8_192 + "a", False),
        ("€" * 5_461 + "a", True),
        ("€" * 5_462, False),
        ("🙂" * 4_096, True),
        ("🙂" * 4_095 + "abcde", False),
    ],
)
def test_progress_limit_counts_utf8_bytes_at_the_exact_boundary(text, fits):
    if fits:
        assert validate_progress_text(text) == text
    else:
        with pytest.raises(TooLarge, match="16 KiB"):
            validate_progress_text(text)


@pytest.mark.parametrize("value", [None, 1, b"bytes", ["list"]])
def test_progress_text_must_be_a_string(value):
    with pytest.raises(InvalidInput, match="Markdown text"):
        validate_progress_text(value)


def test_progress_text_rejects_lone_surrogates_instead_of_cutting_them():
    with pytest.raises(InvalidInput, match="valid Unicode"):
        validate_progress_text("before \ud800 after")


def test_progress_text_rejects_unencodable_unicode():
    with pytest.raises(CorruptData):
        validate_progress({"version": 1, "revision": 0, "updated_at": None, "progress": "\ud800"})


def test_progress_schema_accepts_aware_timestamps_and_returns_a_fresh_exact_record():
    value = {"version": 1, "revision": 4, "updated_at": "2026-10-20T12:00:00Z", "progress": "note"}

    validated = validate_progress(value)

    assert validated == value
    assert validated is not value


def test_progress_context_json_is_compact_unescaped_and_empty_for_empty_notes():
    record = {**empty_progress(), "revision": 3, "updated_at": "2026-10-20T12:00:00+00:00"}

    assert progress_context_json(record) == ""
    assert progress_context_json({**record, "progress": 'Ünïcode "quoted"\n'}) == (
        '{"progress":"Ünïcode \\"quoted\\"\\n"}'
    )
    with pytest.raises(CorruptData):
        progress_context_json({**record, "extra": True})


def test_read_defaults_without_creating_progress_files(tmp_path):
    store, topic_id = _topic(tmp_path)
    progress_store = TopicProgressStore(store)
    topic_path = store.topic(topic_id)

    assert progress_store.read(topic_id) == empty_progress()
    assert not (topic_path / "progress.md").exists()
    assert not (topic_path / "progress.json").exists()


def test_save_keeps_markdown_verbatim_and_same_text_does_not_bump_revision(tmp_path):
    store, topic_id = _topic(tmp_path)
    progress_store = TopicProgressStore(store)
    body = "# Progress\n\n- Comfortable: variables\n- Unsure: loops  \n"

    saved = progress_store.save(topic_id, progress=body, expected_revision=0)

    assert saved["progress"] == body
    assert (store.topic(topic_id) / "progress.md").read_bytes() == body.encode("utf-8")
    assert read_json(store.topic(topic_id) / "progress.json") == saved
    assert progress_store.save(topic_id, progress=body, expected_revision=1) == saved


def test_external_markdown_edits_sync_on_read_and_missing_markdown_clears_cache(tmp_path):
    store, topic_id = _topic(tmp_path)
    progress_store = TopicProgressStore(store)
    initial = progress_store.save(topic_id, progress="old note", expected_revision=0)
    markdown = store.topic(topic_id) / "progress.md"
    markdown.write_text("external edit\n", encoding="utf-8")

    external = progress_store.read(topic_id)
    assert external == {**initial, "revision": 2, "updated_at": external["updated_at"], "progress": "external edit\n"}
    assert read_json(store.topic(topic_id) / "progress.json") == external

    markdown.unlink()
    cleared = progress_store.read(topic_id)
    assert cleared["revision"] == 3
    assert cleared["progress"] == ""
    assert progress_store.read(topic_id) == cleared


def test_stale_save_reconciles_external_markdown_before_revision_check(tmp_path):
    store, topic_id = _topic(tmp_path)
    progress_store = TopicProgressStore(store)
    original = progress_store.save(topic_id, progress="original", expected_revision=0)
    markdown = store.topic(topic_id) / "progress.md"
    markdown.write_text("external update", encoding="utf-8")

    with pytest.raises(Conflict):
        progress_store.save(topic_id, progress="stale editor", expected_revision=original["revision"])

    current = progress_store.read(topic_id)
    assert current["progress"] == "external update"
    assert current["revision"] == original["revision"] + 1


def test_deleted_json_cache_cannot_reuse_revision_and_accept_stale_editor(tmp_path):
    store, topic_id = _topic(tmp_path)
    progress_store = TopicProgressStore(store)
    first = progress_store.save(topic_id, progress="version one", expected_revision=0)
    second = progress_store.save(topic_id, progress="version two", expected_revision=first["revision"])
    (store.topic(topic_id) / "progress.json").unlink()

    repaired = progress_store.read(topic_id)
    assert repaired["progress"] == "version two"
    assert repaired["revision"] > second["revision"]
    with pytest.raises(Conflict):
        progress_store.save(topic_id, progress="stale editor", expected_revision=first["revision"])
    assert progress_store.read(topic_id)["progress"] == "version two"


def test_cache_loss_allocates_fresh_revision_when_markdown_is_empty(tmp_path):
    store, topic_id = _topic(tmp_path)
    progress_store = TopicProgressStore(store)
    first = progress_store.save(topic_id, progress="nonempty", expected_revision=0)
    cleared = progress_store.save(topic_id, progress="", expected_revision=first["revision"])
    (store.topic(topic_id) / "progress.json").unlink()

    rebuilt = progress_store.read(topic_id)

    assert rebuilt["progress"] == ""
    assert rebuilt["revision"] > cleared["revision"]


def test_deleting_both_public_files_does_not_reset_revision(tmp_path):
    store, topic_id = _topic(tmp_path)
    progress_store = TopicProgressStore(store)
    saved = progress_store.save(topic_id, progress="saved progress", expected_revision=0)
    topic_path = store.topic(topic_id)
    (topic_path / "progress.json").unlink()
    (topic_path / "progress.md").unlink()

    current = progress_store.read(topic_id)

    assert current["progress"] == ""
    assert current["revision"] > saved["revision"]


def test_read_bootstraps_anchor_for_existing_json_before_cache_removal(tmp_path):
    store, topic_id = _topic(tmp_path)
    progress_store = TopicProgressStore(store)
    topic_path = store.topic(topic_id)
    cached = {"version": 1, "revision": 7, "updated_at": "2026-10-20T12:00:00+00:00", "progress": "legacy"}
    (topic_path / "progress.md").write_text("legacy", encoding="utf-8")
    write_json(topic_path / "progress.json", cached)

    assert progress_store.read(topic_id) == cached
    (topic_path / "progress.json").unlink()
    rebuilt = progress_store.read(topic_id)

    assert rebuilt["progress"] == "legacy"
    assert rebuilt["revision"] > cached["revision"]


def test_corrupt_revision_anchor_fails_visibly(tmp_path):
    store, topic_id = _topic(tmp_path)
    progress_store = TopicProgressStore(store)
    lock_path = store.topic(topic_id) / ".topic-progress.lock"
    lock_path.write_bytes(b"not-a-revision\n")

    with pytest.raises(CorruptData):
        progress_store.read(topic_id)


def test_revision_is_reserved_before_markdown_publication_and_not_rolled_back(tmp_path, monkeypatch):
    store, topic_id = _topic(tmp_path)
    progress_store = TopicProgressStore(store)
    topic_path = store.topic(topic_id)
    lock_path = topic_path / ".topic-progress.lock"

    def fail_source_write(*_args, **_kwargs):
        assert lock_path.read_bytes() == b"1\n"
        raise OSError("SYNTHETIC_PRIVATE_PATH")

    monkeypatch.setattr("lab.topic_progress_store.write_text", fail_source_write)
    with pytest.raises(CorruptData) as error:
        progress_store.save(topic_id, progress="not published", expected_revision=0)
    assert "SYNTHETIC_PRIVATE_PATH" not in error.value.message

    monkeypatch.undo()
    recovered = progress_store.read(topic_id)
    assert recovered["progress"] == ""
    assert recovered["revision"] > 1


def test_corrupt_cache_fails_visibly_without_changing_markdown_source(tmp_path):
    store, topic_id = _topic(tmp_path)
    progress_store = TopicProgressStore(store)
    progress_store.save(topic_id, progress="recoverable source", expected_revision=0)
    markdown = store.topic(topic_id) / "progress.md"
    original = markdown.read_bytes()
    (store.topic(topic_id) / "progress.json").write_text("{broken", encoding="utf-8")

    with pytest.raises(CorruptData):
        progress_store.read(topic_id)
    assert markdown.read_bytes() == original


def test_stale_revision_and_failed_cache_write_preserve_recoverable_source(tmp_path, monkeypatch):
    store, topic_id = _topic(tmp_path)
    progress_store = TopicProgressStore(store)
    saved = progress_store.save(topic_id, progress="first", expected_revision=0)

    with pytest.raises(Conflict):
        progress_store.save(topic_id, progress="stale edit", expected_revision=0)
    assert progress_store.read(topic_id) == saved

    def fail_cache_write(*_args, **_kwargs):
        raise OSError("SYNTHETIC_PRIVATE_PATH cache failure")

    monkeypatch.setattr("lab.topic_progress_store.write_json", fail_cache_write)
    with pytest.raises(CorruptData) as error:
        progress_store.save(topic_id, progress="new markdown source", expected_revision=1)
    assert "Refresh the progress note" in error.value.message
    assert "SYNTHETIC_PRIVATE_PATH" not in error.value.message
    assert (store.topic(topic_id) / "progress.md").read_text(encoding="utf-8") == "new markdown source"

    monkeypatch.undo()
    repaired = progress_store.read(topic_id)
    assert repaired["progress"] == "new markdown source"
    assert repaired["revision"] > 2
    with pytest.raises(Conflict):
        progress_store.save(topic_id, progress="stale editor", expected_revision=saved["revision"])


def test_progress_files_reject_symlinks(tmp_path):
    store, topic_id = _topic(tmp_path)
    progress_store = TopicProgressStore(store)
    target = tmp_path / "outside.md"
    target.write_text("outside", encoding="utf-8")
    (store.topic(topic_id) / "progress.md").symlink_to(target)

    with pytest.raises(Forbidden):
        progress_store.read(topic_id)


@pytest.mark.parametrize("name", ["progress.json", ".topic-progress.lock"])
def test_cache_and_lock_symlinks_are_refused_without_following_them(tmp_path, name):
    store, topic_id = _topic(tmp_path)
    target = tmp_path / "outside-target"
    target.write_bytes(b"outside")
    (store.topic(topic_id) / name).symlink_to(target)

    with pytest.raises(Forbidden):
        TopicProgressStore(store).read(topic_id)
    with pytest.raises(Forbidden):
        TopicProgressStore(store).save(topic_id, progress="refused", expected_revision=0)
    assert target.read_bytes() == b"outside"
    assert not (store.topic(topic_id) / "progress.md").exists()


@pytest.mark.parametrize("kind", ["directory", "fifo"])
def test_lock_path_that_is_not_a_regular_file_is_refused(tmp_path, kind):
    store, topic_id = _topic(tmp_path)
    lock_path = store.topic(topic_id) / ".topic-progress.lock"
    if kind == "directory":
        lock_path.mkdir()
    else:
        os.mkfifo(lock_path)

    with pytest.raises(Forbidden):
        TopicProgressStore(store).read(topic_id)
    with pytest.raises(Forbidden):
        TopicProgressStore(store).save(topic_id, progress="refused", expected_revision=0)
    assert not (store.topic(topic_id) / "progress.md").exists()


@pytest.mark.parametrize("topic_id", ["../escape", "Upper", "", "a/b", ".hidden"])
def test_unsafe_topic_ids_are_refused_before_any_file_access(tmp_path, topic_id):
    store, _topic_id = _topic(tmp_path)
    progress_store = TopicProgressStore(store)

    with pytest.raises(InvalidInput, match="Invalid ID"):
        progress_store.read(topic_id)
    with pytest.raises(InvalidInput, match="Invalid ID"):
        progress_store.save(topic_id, progress="x", expected_revision=0)
    assert not list(tmp_path.rglob(".topic-progress.lock"))


def test_missing_and_archived_topics_are_not_found_and_get_no_progress_files(tmp_path):
    store, topic_id = _topic(tmp_path)
    progress_store = TopicProgressStore(store)
    with pytest.raises(NotFound):
        progress_store.read("missing-topic")
    assert not (store.root / "missing-topic").exists()

    metadata = read_json(store.topic(topic_id) / "topic.json")
    write_json(store.root / topic_id / "topic.json", {**metadata, "archived": True})
    with pytest.raises(NotFound):
        progress_store.save(topic_id, progress="x", expected_revision=0)
    assert not (store.root / topic_id / "progress.md").exists()


@pytest.mark.parametrize("expected_revision", [-1, True, 1.0, "0", None])
def test_save_rejects_non_integer_or_negative_expected_revision_before_locking(tmp_path, expected_revision):
    store, topic_id = _topic(tmp_path)

    with pytest.raises(InvalidInput, match="expected_revision"):
        TopicProgressStore(store).save(topic_id, progress="x", expected_revision=expected_revision)
    assert not (store.topic(topic_id) / ".topic-progress.lock").exists()
    assert not (store.topic(topic_id) / "progress.md").exists()


def test_oversized_or_non_text_save_is_refused_without_touching_any_file(tmp_path):
    store, topic_id = _topic(tmp_path)
    progress_store = TopicProgressStore(store)
    saved = progress_store.save(topic_id, progress="kept", expected_revision=0)
    topic_path = store.topic(topic_id)
    before = {
        name: (topic_path / name).read_bytes() for name in ("progress.md", "progress.json", ".topic-progress.lock")
    }

    with pytest.raises(TooLarge):
        progress_store.save(topic_id, progress="a" * 16_385, expected_revision=1)
    with pytest.raises(InvalidInput):
        progress_store.save(topic_id, progress="\udfff", expected_revision=1)

    assert {name: (topic_path / name).read_bytes() for name in before} == before
    assert (
        progress_store.save(topic_id, progress="a" * 16_384, expected_revision=1)["revision"] == saved["revision"] + 1
    )


def test_invalid_utf8_markdown_fails_visibly_without_repairing_either_file(tmp_path):
    store, topic_id = _topic(tmp_path)
    progress_store = TopicProgressStore(store)
    progress_store.save(topic_id, progress="valid", expected_revision=0)
    topic_path = store.topic(topic_id)
    (topic_path / "progress.md").write_bytes(b"\xff\xfe not utf-8")
    cache = (topic_path / "progress.json").read_bytes()

    with pytest.raises(CorruptData, match="not valid UTF-8"):
        progress_store.read(topic_id)
    with pytest.raises(CorruptData, match="not valid UTF-8"):
        progress_store.save(topic_id, progress="refused", expected_revision=1)
    assert (topic_path / "progress.md").read_bytes() == b"\xff\xfe not utf-8"
    assert (topic_path / "progress.json").read_bytes() == cache


def test_externally_oversized_markdown_is_refused_and_never_cut(tmp_path):
    store, topic_id = _topic(tmp_path)
    progress_store = TopicProgressStore(store)
    progress_store.save(topic_id, progress="valid", expected_revision=0)
    topic_path = store.topic(topic_id)
    oversized = "x" * 16_385
    (topic_path / "progress.md").write_text(oversized, encoding="utf-8")
    cache = (topic_path / "progress.json").read_bytes()

    with pytest.raises(TooLarge, match="16 KiB"):
        progress_store.read(topic_id)
    assert (topic_path / "progress.md").read_text(encoding="utf-8") == oversized
    assert (topic_path / "progress.json").read_bytes() == cache


@pytest.mark.parametrize(
    "cache",
    [
        b"[]",
        b"null",
        b'{"version":1,"revision":1,"updated_at":null}',
        b'{"version":1,"revision":1,"updated_at":"2026-10-20T12:00:00","progress":"valid"}',
        b'{"version":2,"revision":1,"updated_at":null,"progress":"valid"}',
        b"\xff",
    ],
)
def test_wrong_shape_cache_is_corrupt_never_silently_empty_or_rebuilt(tmp_path, cache):
    store, topic_id = _topic(tmp_path)
    progress_store = TopicProgressStore(store)
    progress_store.save(topic_id, progress="valid", expected_revision=0)
    topic_path = store.topic(topic_id)
    (topic_path / "progress.json").write_bytes(cache)

    with pytest.raises(CorruptData):
        progress_store.read(topic_id)
    with pytest.raises(CorruptData):
        progress_store.save(topic_id, progress="refused", expected_revision=1)
    assert (topic_path / "progress.json").read_bytes() == cache
    assert (topic_path / "progress.md").read_text(encoding="utf-8") == "valid"


def test_two_processes_cannot_save_the_same_revision(tmp_path):
    store, topic_id = _topic(tmp_path)

    with ProcessPoolExecutor(max_workers=2, mp_context=multiprocessing.get_context("spawn")) as pool:
        results = list(
            pool.map(
                _save_from_process,
                [store.root, store.root],
                [store.settings, store.settings],
                [topic_id, topic_id],
                ["writer one", "writer two"],
            )
        )

    assert sum(result == "success" for _, result in results) == 1
    assert sum(result == "conflict" for _, result in results) == 1
    assert len({process_id for process_id, _ in results}) == 2
    assert TopicProgressStore(store).read(topic_id)["revision"] == 1
