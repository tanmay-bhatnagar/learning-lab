"""Production-boundary contracts for on-demand evidence prompt snapshots."""

from __future__ import annotations

import base64
import hashlib
import json
import sqlite3

import pytest

from lab.conversation_profile import save_conversation_profile
from lab.errors import Conflict, InvalidInput
from lab.evidence_prompt import build_initial_evidence_prompt
from lab.evidence_request import SourceImageReference
from lab.evidence_snapshot import (
    bind_retained_sources,
    capture_prompt_context,
    revalidate_evidence_snapshot,
)
from lab.index import TopicIndex
from lab.profile_store import ProfileStore
from lab.retrieval import evidence_messages
from lab.storage import Store, write_json, write_text
from lab.topic_progress_store import TopicProgressStore

_PNG_A = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00\xc9\xfe\x92\xef\x00\x00\x00\x00IEND\xaeB`\x82"
_PNG_B = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc``\xf8\x0f\x00\x01\x03\x01\x00\x08\x89\xc2\xec\x00\x00\x00\x00IEND\xaeB`\x82"


@pytest.fixture
def snapshot_workspace(tmp_path):
    store = Store(tmp_path / "topics", tmp_path / "settings.json")
    topic = store.create("Synthetic evidence snapshot")
    topic_path = store.topic(topic["id"])
    write_json(
        topic_path / "topic.json",
        {"id": topic["id"], "name": topic["name"], "learning_goal": "Understand synthetic methods."},
    )
    write_json(
        topic_path / "files.json",
        [
            {"id": "paper", "name": "Paper.pdf", "status": "ready", "index_status": "ready"},
            {
                "id": "notes",
                "name": "Notes.md",
                "status": "ready",
                "index_status": "unindexed",
                "markdown_name": "notes.md",
            },
        ],
    )
    write_text(store.file_path(topic["id"], "notes.md"), "Synthetic unindexed notes.\n")
    chunk = {
        "chunk_id": "paper-chunk-1",
        "file_id": "paper",
        "file_name": "Paper.pdf",
        "chunk_index": 0,
        "text": "Synthetic indexed passage.",
        "content_hash": hashlib.sha256(b"Synthetic indexed passage.").hexdigest(),
        "headings": ["Methods"],
        "pages": [3],
        "bboxes": [{"page": 3, "l": 0.1, "t": 0.2, "r": 0.8, "b": 0.9, "coord_origin": "TOPLEFT"}],
        "asset_ids": ["figure-1"],
    }
    with TopicIndex(topic_path / "retrieval.sqlite") as index:
        index.replace_file("paper", [chunk])
    profile_store = ProfileStore(tmp_path / "profile")
    policy = tmp_path / "AGENTS.md"
    policy.write_text("Synthetic runtime policy.\n", encoding="utf-8")
    return {
        "store": store,
        "topic_id": topic["id"],
        "topic_path": topic_path,
        "profile_store": profile_store,
        "policy": policy,
        "chunk": chunk,
    }


def _capture(workspace, selected_file_ids=("paper", "notes")):
    return capture_prompt_context(
        store=workspace["store"],
        profile_store=workspace["profile_store"],
        topic_id=workspace["topic_id"],
        conversation_id="default",
        selected_file_ids=frozenset(selected_file_ids),
        runtime_policy_path=workspace["policy"],
    )


def _revalidate(workspace, snapshot):
    return revalidate_evidence_snapshot(
        snapshot,
        store=workspace["store"],
        profile_store=workspace["profile_store"],
        runtime_policy_path=workspace["policy"],
    )


def test_capture_keeps_ephemeral_text_out_of_immutable_snapshot(snapshot_workspace):
    captured = _capture(snapshot_workspace)

    assert captured.prompt_context["runtime_policy"] == "Synthetic runtime policy.\n"
    assert captured.prompt_context["learning_goal"] == "Understand synthetic methods."
    assert captured.prompt_context["attachments"]["notes"] == "Synthetic unindexed notes.\n"
    assert "Synthetic runtime policy" not in repr(captured.snapshot)
    assert "Synthetic unindexed notes" not in repr(captured.snapshot)
    assert captured.snapshot.include_cv is False
    assert captured.snapshot.selected_file_ids == frozenset({"paper", "notes"})


def test_cv_off_capture_and_revalidation_never_read_cv_registry_or_artifacts(snapshot_workspace, monkeypatch):
    profile_store = snapshot_workspace["profile_store"]

    def forbidden(*_args, **_kwargs):
        pytest.fail("CV-off evidence snapshots must not read CV registry or artifacts")

    monkeypatch.setattr(profile_store, "read_profile", forbidden)
    monkeypatch.setattr(profile_store, "read_extracted_text", forbidden)
    monkeypatch.setattr(profile_store, "read_active_cv_text", forbidden)

    captured = _capture(snapshot_workspace)
    _revalidate(snapshot_workspace, captured.snapshot)


def test_cv_off_to_on_preference_change_conflicts_before_any_cv_read(snapshot_workspace, monkeypatch):
    captured = _capture(snapshot_workspace)
    profile_store = snapshot_workspace["profile_store"]

    def forbidden(*_args, **_kwargs):
        pytest.fail("An off-to-on stale snapshot must stop before CV registry or artifact reads")

    monkeypatch.setattr(profile_store, "read_profile", forbidden)
    monkeypatch.setattr(profile_store, "read_extracted_text", forbidden)
    save_conversation_profile(
        snapshot_workspace["store"],
        snapshot_workspace["topic_id"],
        "default",
        updates={"include_cv": True},
        expected_revision=0,
    )

    with pytest.raises(Conflict):
        _revalidate(snapshot_workspace, captured.snapshot)


def test_bound_indexed_and_unindexed_sources_revalidate_the_actual_supplied_content(snapshot_workspace):
    captured = _capture(snapshot_workspace)
    bound = bind_retained_sources(
        captured.snapshot,
        [snapshot_workspace["chunk"]],
    )
    assert len(bound.supplied_sources) == 1

    _revalidate(snapshot_workspace, bound)

    with TopicIndex(snapshot_workspace["topic_path"] / "retrieval.sqlite") as index:
        changed = {**snapshot_workspace["chunk"], "text": "Changed indexed passage."}
        changed["content_hash"] = hashlib.sha256(changed["text"].encode()).hexdigest()
        index.replace_file("paper", [changed])

    with pytest.raises(Conflict):
        _revalidate(snapshot_workspace, bound)


def test_retained_sources_accumulate_and_same_id_cannot_change_projection(snapshot_workspace):
    captured = _capture(snapshot_workspace)
    first = bind_retained_sources(captured.snapshot, [snapshot_workspace["chunk"]])
    later_source = {
        **snapshot_workspace["chunk"],
        "chunk_id": "paper-chunk-2",
        "chunk_index": 1,
        "text": "Synthetic follow-up passage.",
        "content_hash": hashlib.sha256(b"Synthetic follow-up passage.").hexdigest(),
    }
    both = bind_retained_sources(first, [later_source])

    assert {item.chunk_id for item in both.supplied_sources} == {"paper-chunk-1", "paper-chunk-2"}
    changed_identity = {**snapshot_workspace["chunk"], "pages": [99]}
    with pytest.raises(InvalidInput):
        bind_retained_sources(both, [changed_identity])


def test_empty_manifest_does_not_query_unfiltered_index(snapshot_workspace, monkeypatch):
    captured = _capture(snapshot_workspace, selected_file_ids=("paper",))
    bound = bind_retained_sources(captured.snapshot, [])

    def forbidden(*_args, **_kwargs):
        pytest.fail("Empty retained-source manifests must not query the index")

    monkeypatch.setattr(TopicIndex, "get_chunks", forbidden)
    _revalidate(snapshot_workspace, bound)


def test_unindexed_markdown_bytes_are_rechecked(snapshot_workspace):
    captured = _capture(snapshot_workspace)

    write_text(snapshot_workspace["store"].file_path(snapshot_workspace["topic_id"], "notes.md"), "Changed notes.\n")

    with pytest.raises(Conflict):
        _revalidate(snapshot_workspace, captured.snapshot)


@pytest.mark.parametrize("change", ["policy", "goal", "focus", "proficiency", "progress"])
def test_material_prompt_context_changes_conflict(snapshot_workspace, change):
    captured = _capture(snapshot_workspace)
    if change == "progress":
        TopicProgressStore(snapshot_workspace["store"]).save(
            snapshot_workspace["topic_id"], progress="Approved synthetic progress.", expected_revision=0
        )
    elif change == "policy":
        snapshot_workspace["policy"].write_text("Changed synthetic runtime policy.\n", encoding="utf-8")
    elif change == "goal":
        topic_path = snapshot_workspace["store"].topic(snapshot_workspace["topic_id"])
        topic = json.loads((topic_path / "topic.json").read_text(encoding="utf-8"))
        write_json(topic_path / "topic.json", {**topic, "learning_goal": "A different learning goal."})
    elif change == "focus":
        save_conversation_profile(
            snapshot_workspace["store"],
            snapshot_workspace["topic_id"],
            "default",
            updates={
                "active_assessment": {
                    "file_id": "paper",
                    "assessment_id": "assessment-1",
                    "map_revision": "a" * 64,
                    "section_id": "section-1",
                    "goal": "A focused learning goal.",
                }
            },
            expected_revision=0,
        )
    else:
        snapshot_workspace["profile_store"].add_proficiency(
            concept="Synthetic probability",
            comfort="new",
            notes="Not yet studied.",
            expected_revision=0,
        )

    with pytest.raises(Conflict):
        _revalidate(snapshot_workspace, captured.snapshot)


def test_unrelated_proficiency_revision_does_not_conflict(snapshot_workspace):
    captured = _capture(snapshot_workspace)
    write_json(
        snapshot_workspace["profile_store"].proficiency_path, {"schema_version": 1, "revision": 17, "entries": []}
    )

    _revalidate(snapshot_workspace, captured.snapshot)


@pytest.mark.parametrize("change", ["add", "update"])
def test_unrelated_topic_model_requirement_does_not_change_effective_context(snapshot_workspace, change):
    captured = _capture(snapshot_workspace)
    state = snapshot_workspace["profile_store"].read_proficiency()
    entry = {
        "id": "1" * 32,
        "concept": "Unrelated synthetic prerequisite",
        "comfort": None,
        "notes": "Pending in another topic.",
        "source_kind": "model_requirement",
        "topic_id": "another-topic",
        "assessment_id": "another-assessment",
        "requirement_id": "another-requirement",
    }
    if change == "update":
        state["entries"].append(entry)
    else:
        state["entries"].append(entry)
    state["revision"] += 1
    write_json(snapshot_workspace["profile_store"].proficiency_path, state)
    if change == "update":
        state["entries"][0]["notes"] = "Updated, still in another topic."
        state["entries"][0]["comfort"] = "new"
        state["revision"] += 1
        write_json(snapshot_workspace["profile_store"].proficiency_path, state)

    _revalidate(snapshot_workspace, captured.snapshot)


def test_unrelated_index_rows_and_embedding_metadata_do_not_conflict(snapshot_workspace):
    captured = _capture(snapshot_workspace)
    bound = bind_retained_sources(captured.snapshot, [snapshot_workspace["chunk"]])
    embedded_source = {**snapshot_workspace["chunk"], "embedding": [0.1, 0.2], "embedding_model": "synthetic"}
    unrelated_chunk = {
        **snapshot_workspace["chunk"],
        "chunk_id": "paper-chunk-unrelated",
        "chunk_index": 1,
        "text": "Unrelated synthetic index row.",
        "content_hash": hashlib.sha256(b"Unrelated synthetic index row.").hexdigest(),
    }
    with TopicIndex(snapshot_workspace["topic_path"] / "retrieval.sqlite") as index:
        index.replace_file("paper", [embedded_source, unrelated_chunk])

    _revalidate(snapshot_workspace, bound)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("file_name", "Renamed.pdf"),
        ("chunk_index", 8),
        ("headings", ["Different heading"]),
        ("pages", [4]),
        ("bboxes", [{"page": 3, "l": 0.2, "t": 0.2, "r": 0.8, "b": 0.9, "coord_origin": "TOPLEFT"}]),
        ("asset_ids", ["figure-2"]),
    ],
)
def test_changed_source_identity_or_location_metadata_conflicts(snapshot_workspace, field, value):
    captured = _capture(snapshot_workspace)
    bound = bind_retained_sources(captured.snapshot, [snapshot_workspace["chunk"]])
    changed = {**snapshot_workspace["chunk"], field: value}
    with TopicIndex(snapshot_workspace["topic_path"] / "retrieval.sqlite") as index:
        index.replace_file("paper", [changed])

    with pytest.raises(Conflict):
        _revalidate(snapshot_workspace, bound)


def test_missing_retained_chunk_conflicts(snapshot_workspace):
    captured = _capture(snapshot_workspace)
    bound = bind_retained_sources(captured.snapshot, [snapshot_workspace["chunk"]])
    with TopicIndex(snapshot_workspace["topic_path"] / "retrieval.sqlite") as index:
        index.remove_file("paper")

    with pytest.raises(Conflict):
        _revalidate(snapshot_workspace, bound)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda source: {**source, "text": "changed without changing its hash"},
        lambda source: {**source, "content_hash": "0" * 64},
        lambda source: {key: value for key, value in source.items() if key != "pages"},
    ],
)
def test_malformed_or_inconsistent_supplied_source_is_rejected(snapshot_workspace, mutate):
    captured = _capture(snapshot_workspace)

    with pytest.raises(InvalidInput):
        bind_retained_sources(captured.snapshot, [mutate(snapshot_workspace["chunk"])])


def test_valid_legacy_file_record_without_original_hash_or_parser_fields_is_accepted(snapshot_workspace):
    captured = _capture(snapshot_workspace, selected_file_ids=("paper",))
    bound = bind_retained_sources(captured.snapshot, [snapshot_workspace["chunk"]])

    assert captured.snapshot.selected_file_ids == frozenset({"paper"})
    _revalidate(snapshot_workspace, bound)


def test_valid_legacy_schema_v1_index_is_revalidated_read_only(snapshot_workspace):
    captured = _capture(snapshot_workspace, selected_file_ids=("paper",))
    bound = bind_retained_sources(captured.snapshot, [snapshot_workspace["chunk"]])
    index_path = snapshot_workspace["topic_path"] / "retrieval.sqlite"
    with sqlite3.connect(index_path) as connection:
        connection.execute("ALTER TABLE chunk_embeddings DROP COLUMN model")
        connection.execute("UPDATE schema_version SET version = 1")

    _revalidate(snapshot_workspace, bound)

    with sqlite3.connect(index_path) as connection:
        assert connection.execute("SELECT version FROM schema_version").fetchone()[0] == 1


def test_changed_source_text_with_unchanged_stored_hash_conflicts(snapshot_workspace):
    captured = _capture(snapshot_workspace)
    bound = bind_retained_sources(captured.snapshot, [snapshot_workspace["chunk"]])
    index_path = snapshot_workspace["topic_path"] / "retrieval.sqlite"
    with sqlite3.connect(index_path) as connection:
        connection.execute("UPDATE chunks SET text = ? WHERE chunk_id = ?", ("unhashed changed text", "paper-chunk-1"))

    with pytest.raises(Conflict):
        _revalidate(snapshot_workspace, bound)


def _image_evidence_plan(workspace, *, include_images):
    messages, citations = evidence_messages(
        workspace["store"],
        workspace["topic_id"],
        [workspace["chunk"]],
        include_images=include_images,
    )
    return build_initial_evidence_prompt(
        prompt_kwargs={
            "history": [],
            "evidence": messages,
            "citations": citations,
            "attachments": [],
            "question": "Describe the supplied synthetic source.",
            "active_topic": workspace["topic_id"],
            "learning_goal": "",
            "runtime_policy": "Synthetic policy.",
            "context_limit": 8192,
            "retrieval_record": {},
        },
        source_chunks=[workspace["chunk"]],
        selected_file_ids=frozenset({"paper"}),
    )


def test_supplied_image_bytes_change_invalidates_snapshot(snapshot_workspace):
    asset_path = snapshot_workspace["store"].file_path(snapshot_workspace["topic_id"], "figure-1")
    asset_path.write_bytes(_PNG_A)
    plan = _image_evidence_plan(snapshot_workspace, include_images=True)
    captured = _capture(snapshot_workspace, selected_file_ids=("paper",))
    bound = bind_retained_sources(
        captured.snapshot,
        [snapshot_workspace["chunk"]],
        supplied_images=plan["supplied_images"],
    )
    assert base64.b64encode(_PNG_A).decode("ascii") not in repr(bound)

    asset_path.write_bytes(_PNG_B)

    with pytest.raises(Conflict):
        _revalidate(snapshot_workspace, bound)


def test_text_only_retained_source_does_not_read_image_assets(snapshot_workspace, monkeypatch):
    import lab.evidence_snapshot as snapshots

    plan = _image_evidence_plan(snapshot_workspace, include_images=False)
    assert plan["supplied_images"] == ()
    captured = _capture(snapshot_workspace, selected_file_ids=("paper",))
    bound = bind_retained_sources(
        captured.snapshot,
        [snapshot_workspace["chunk"]],
        supplied_images=plan["supplied_images"],
    )

    def forbidden(*_args, **_kwargs):
        pytest.fail("Text-only snapshot revalidation must not read source image files")

    monkeypatch.setattr(snapshots, "read_bytes", forbidden)

    _revalidate(snapshot_workspace, bound)


@pytest.mark.parametrize("mutation", ["delete", "repoint", "invalid_utf8"])
def test_selected_markdown_deletion_repoint_or_malformed_bytes_conflicts(snapshot_workspace, mutation):
    captured = _capture(snapshot_workspace)
    markdown_path = snapshot_workspace["store"].file_path(snapshot_workspace["topic_id"], "notes.md")
    if mutation == "delete":
        markdown_path.unlink()
    elif mutation == "repoint":
        topic_path = snapshot_workspace["store"].topic(snapshot_workspace["topic_id"])
        files = json.loads((topic_path / "files.json").read_text(encoding="utf-8"))
        write_json(topic_path / "files.json", [{**files[0]}, {**files[1], "markdown_name": "missing.md"}])
    else:
        markdown_path.write_bytes(b"\xff\xfe")

    with pytest.raises(Conflict):
        _revalidate(snapshot_workspace, captured.snapshot)


def test_midload_off_to_on_preference_race_never_reads_cv_registry(snapshot_workspace, monkeypatch):
    import lab.evidence_snapshot as snapshots

    actual_get_preferences = snapshots.get_conversation_profile
    calls = 0

    def change_after_initial_read(store, topic_id, conversation_id):
        nonlocal calls
        calls += 1
        preferences = actual_get_preferences(store, topic_id, conversation_id)
        if calls == 1:
            save_conversation_profile(
                store,
                topic_id,
                conversation_id,
                updates={"include_cv": True},
                expected_revision=preferences["revision"],
            )
        return preferences

    monkeypatch.setattr(snapshots, "get_conversation_profile", change_after_initial_read)

    def forbidden(*_args, **_kwargs):
        pytest.fail("An off-to-on capture race must not read the CV registry or artifact")

    monkeypatch.setattr(snapshot_workspace["profile_store"], "read_profile", forbidden)
    monkeypatch.setattr(snapshot_workspace["profile_store"], "read_extracted_text", forbidden)

    with pytest.raises(Conflict):
        _capture(snapshot_workspace)


def _rewrite_records(workspace, rewrite) -> None:
    topic_path = workspace["topic_path"]
    records = json.loads((topic_path / "files.json").read_text(encoding="utf-8"))
    write_json(topic_path / "files.json", rewrite(records))


@pytest.mark.parametrize(
    "rewrite",
    [
        lambda records: [record for record in records if record["id"] != "paper"],
        lambda records: [{**record, "status": "error"} if record["id"] == "paper" else record for record in records],
        lambda records: [
            {**record, "index_status": "stale", "markdown_name": "notes.md"} if record["id"] == "paper" else record
            for record in records
        ],
        lambda records: [
            {**record, "name": "Renamed.pdf"} if record["id"] == "paper" else record for record in records
        ],
        lambda records: [
            {**record, "content_sha256": "c" * 64} if record["id"] == "paper" else record for record in records
        ],
        lambda records: [
            {**record, "index_status": "ready"} if record["id"] == "notes" else record for record in records
        ],
    ],
    ids=["removed", "not_ready", "no_longer_indexed", "renamed", "new_original_hash", "attachment_became_indexed"],
)
def test_selected_file_record_changes_conflict(snapshot_workspace, rewrite):
    captured = _capture(snapshot_workspace)
    _rewrite_records(snapshot_workspace, rewrite)

    with pytest.raises(Conflict):
        _revalidate(snapshot_workspace, captured.snapshot)


def test_unselected_file_record_changes_do_not_conflict(snapshot_workspace):
    captured = _capture(snapshot_workspace, selected_file_ids=("paper",))
    _rewrite_records(
        snapshot_workspace,
        lambda records: [
            *[{**record, "name": "Renamed notes.md"} if record["id"] == "notes" else record for record in records],
            {"id": "later", "name": "Later.pdf", "status": "processing", "index_status": "pending"},
        ],
    )
    write_text(snapshot_workspace["store"].file_path(snapshot_workspace["topic_id"], "notes.md"), "Unselected edit.\n")

    _revalidate(snapshot_workspace, captured.snapshot)


@pytest.mark.parametrize("selected_file_ids", ["paper", ["paper"], {""}, {" "}, {3}])
def test_capture_requires_an_explicit_set_of_nonempty_ids(snapshot_workspace, selected_file_ids):
    with pytest.raises(InvalidInput):
        capture_prompt_context(
            store=snapshot_workspace["store"],
            profile_store=snapshot_workspace["profile_store"],
            topic_id=snapshot_workspace["topic_id"],
            conversation_id="default",
            selected_file_ids=selected_file_ids,
            runtime_policy_path=snapshot_workspace["policy"],
        )


@pytest.mark.parametrize("selection", [("missing",), ("paper", "missing")])
def test_capture_refuses_selected_files_that_are_not_in_the_topic(snapshot_workspace, selection):
    with pytest.raises(Conflict):
        _capture(snapshot_workspace, selected_file_ids=selection)


def test_capture_records_only_ready_indexed_files_as_search_scope(snapshot_workspace):
    captured = _capture(snapshot_workspace)

    assert captured.snapshot.indexed_file_ids == frozenset({"paper"})
    assert [item[0] for item in captured.snapshot.markdown_projections] == ["notes"]
    assert captured.snapshot.supplied_sources == () and captured.snapshot.supplied_images == ()


def test_digest_is_deterministic_and_binding_is_pure(snapshot_workspace):
    first = _capture(snapshot_workspace).snapshot
    second = _capture(snapshot_workspace).snapshot
    paper_only = _capture(snapshot_workspace, selected_file_ids=("paper",)).snapshot

    assert first.digest == second.digest
    assert paper_only.digest != first.digest

    bound = bind_retained_sources(first, [snapshot_workspace["chunk"]])
    rebound = bind_retained_sources(bound, [snapshot_workspace["chunk"]])

    assert first.supplied_sources == () and first.digest == second.digest
    assert bound.digest != first.digest
    assert rebound == bound
    assert bind_retained_sources(first, []) == first


def test_binding_refuses_sources_outside_the_captured_indexed_scope(snapshot_workspace):
    captured = _capture(snapshot_workspace, selected_file_ids=("paper",))
    notes_chunk = {**snapshot_workspace["chunk"], "chunk_id": "notes-chunk", "file_id": "notes"}

    with pytest.raises(InvalidInput):
        bind_retained_sources(captured.snapshot, [notes_chunk])
    with pytest.raises(InvalidInput):
        bind_retained_sources(captured.snapshot, "paper-chunk-1")


@pytest.mark.parametrize(
    "image",
    [
        SourceImageReference("paper-chunk-1", "paper", "figure-9", "a" * 64),
        SourceImageReference("other-chunk", "paper", "figure-1", "a" * 64),
        SourceImageReference("paper-chunk-1", "notes", "figure-1", "a" * 64),
        SourceImageReference("paper-chunk-1", "paper", "figure-1", "A" * 64),
        SourceImageReference("paper-chunk-1", "paper", "figure-1", "a" * 63),
        "figure-1",
    ],
)
def test_binding_refuses_images_not_owned_by_a_retained_source(snapshot_workspace, image):
    captured = _capture(snapshot_workspace, selected_file_ids=("paper",))

    with pytest.raises(InvalidInput):
        bind_retained_sources(captured.snapshot, [snapshot_workspace["chunk"]], supplied_images=[image])


def test_supplied_image_deletion_conflicts(snapshot_workspace):
    asset_path = snapshot_workspace["store"].file_path(snapshot_workspace["topic_id"], "figure-1")
    asset_path.write_bytes(_PNG_A)
    plan = _image_evidence_plan(snapshot_workspace, include_images=True)
    captured = _capture(snapshot_workspace, selected_file_ids=("paper",))
    bound = bind_retained_sources(
        captured.snapshot, [snapshot_workspace["chunk"]], supplied_images=plan["supplied_images"]
    )
    _revalidate(snapshot_workspace, bound)

    asset_path.unlink()

    with pytest.raises(Conflict):
        _revalidate(snapshot_workspace, bound)


def test_rebinding_the_same_image_with_new_bytes_is_refused(snapshot_workspace):
    image = SourceImageReference("paper-chunk-1", "paper", "figure-1", "a" * 64)
    captured = _capture(snapshot_workspace, selected_file_ids=("paper",))
    bound = bind_retained_sources(captured.snapshot, [snapshot_workspace["chunk"]], supplied_images=[image])

    with pytest.raises(InvalidInput):
        bind_retained_sources(
            bound,
            [snapshot_workspace["chunk"]],
            supplied_images=[SourceImageReference("paper-chunk-1", "paper", "figure-1", "b" * 64)],
        )


@pytest.mark.parametrize("index_status", ["stale", "error", "pending"])
def test_only_ready_indexes_join_the_bindable_search_scope(snapshot_workspace, index_status):
    _rewrite_records(
        snapshot_workspace,
        lambda records: [
            {**record, "index_status": index_status, "markdown_name": "notes.md"} if record["id"] == "paper" else record
            for record in records
        ],
    )

    captured = _capture(snapshot_workspace, selected_file_ids=("paper",))

    assert captured.snapshot.indexed_file_ids == frozenset()
    assert captured.prompt_context["attachments"] == {"paper": "Synthetic unindexed notes.\n"}
    with pytest.raises(InvalidInput):
        bind_retained_sources(captured.snapshot, [snapshot_workspace["chunk"]])
