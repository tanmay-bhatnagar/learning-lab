"""Store-level contracts for saved document maps and section-summary attempt transitions."""

from __future__ import annotations

import json
from collections.abc import Callable
from copy import deepcopy

import pytest
from docling_core.types.doc import DoclingDocument

from lab.document_map_store import build_or_rebuild_document_map, get_document_map, get_document_map_section
from lab.document_map_summary_store import recover_interrupted_attempts, write_summary_attempt
from lab.errors import Conflict, CorruptData, NotFound
from lab.section_summary import build_section_summary_plan, saved_source_metadata
from lab.storage import Store, write_json

FILE_ID = "paper-1"
MAP_NAME = f"{FILE_ID}.map.json"
STARTED_AT = "2026-10-05T00:00:00+00:00"
FINISHED_AT = "2026-10-05T00:00:01+00:00"
SAVED_FINISHED_AT = "2026-10-05T00:00:01Z"


def _nested_document() -> dict[str, object]:
    document = DoclingDocument(name="Synthetic nested paper")
    parent = document.add_heading("Methods", level=1)
    document.add_text(label="text", text="Parent introduction.", parent=parent)
    child = document.add_heading("Training", level=2, parent=parent)
    document.add_text(label="text", text="Child procedure.", parent=child)
    return document.export_to_dict()


def _store(tmp_path, native: dict[str, object] | None = None) -> tuple[Store, str]:
    store = Store(tmp_path / "Learning", tmp_path / "state" / "settings.json")
    topic = store.create("Synthetic map store")["id"]
    (store.topic(topic) / "paper.pdf").write_bytes(b"%PDF-1.7 synthetic store source")
    write_json(store.file_path(topic, "paper.docling.json"), native or _nested_document())
    write_json(
        store.topic(topic) / "files.json",
        [
            {
                "id": FILE_ID,
                "name": "paper.pdf",
                "original_name": "paper.pdf",
                "docling_name": "paper.docling.json",
                "parser": "docling",
                "status": "ready",
            }
        ],
    )
    return store, topic


def _plan(map_record: dict[str, object], section_id: str, attempt_id: str = "attempt-1") -> dict[str, object]:
    return build_section_summary_plan(
        map_record,
        section_id,
        runtime_policy="Synthetic store policy.",
        model="fake",
        context_limit=8192,
        think=None,
        attempt_id=attempt_id,
        started_at=STARTED_AT,
    )


def _completed(plan: dict[str, object], content: str = "Saved result [S1].") -> tuple[dict, dict]:
    attempt = {**plan["attempt"], "status": "completed", "finished_at": FINISHED_AT, "content": content}
    summary = {
        "id": attempt["id"],
        "revision": attempt["revision"],
        "section_id": attempt["section_id"],
        "section_title": plan["section"]["title"],
        "content": content,
        "model": "fake",
        "created_at": FINISHED_AT,
        "policy_sha256": attempt["policy_sha256"],
        "prompt_version": attempt["prompt_version"],
        "source_sha256": attempt["source_sha256"],
        "sources": saved_source_metadata(plan["sources"]),
        "context_limit": attempt["context_limit"],
        "think": None,
    }
    return attempt, summary


def _summarized_store(tmp_path) -> tuple[Store, str, dict[str, object]]:
    store, topic = _store(tmp_path)
    outline = build_or_rebuild_document_map(store, topic, FILE_ID)["map"]
    plan = _plan(outline, outline["sections"][0]["id"])
    write_summary_attempt(store, topic, FILE_ID, plan["attempt"])
    attempt, summary = _completed(plan)
    write_summary_attempt(store, topic, FILE_ID, attempt, summary=summary)
    return store, topic, get_document_map(store, topic, FILE_ID)["map"]


def _set(path: str, value: object) -> Callable[[dict], None]:
    keys = path.split(".")

    def mutate(record: dict) -> None:
        target = record
        for key in keys[:-1]:
            target = target[int(key)] if isinstance(target, list) else target[key]
        last = keys[-1]
        if isinstance(target, list):
            target[int(last)] = value
        else:
            target[last] = value

    return mutate


def _apply(*mutations: Callable[[dict], None]) -> Callable[[dict], None]:
    def mutate(record: dict) -> None:
        for mutation in mutations:
            mutation(record)

    return mutate


def _duplicate_first_unit_id(record: dict) -> None:
    record["units"][1]["id"] = record["units"][0]["id"]


def _duplicate_source_ref(record: dict) -> None:
    record["units"][1]["source_refs"].append(record["units"][0]["source_ref"])


def _child_reuses_parent_id(record: dict) -> None:
    record["sections"][0]["children"][0]["id"] = record["sections"][0]["id"]


def _repeat_scoped_unit(record: dict) -> None:
    scope = record["sections"][0]["source_unit_ids"]
    scope.append(scope[0])


def _direct_unit_missing(record: dict) -> None:
    record["sections"][0]["direct_unit_ids"][0] = "unit-missing"


def _scope_unit_missing(record: dict) -> None:
    record["sections"][0]["source_unit_ids"].append("unit-missing")


def _scope_out_of_canonical_order(record: dict) -> None:
    record["sections"][0]["source_unit_ids"].reverse()


def _unit_owned_by_two_sections(record: dict) -> None:
    parent, child = record["sections"][0], record["sections"][0]["children"][0]
    stolen = parent["direct_unit_ids"][0]
    order = [unit["id"] for unit in record["units"]]
    child["direct_unit_ids"].append(stolen)
    child["source_unit_ids"] = [unit_id for unit_id in order if unit_id in {stolen, *child["source_unit_ids"]}]


def _history_from_other_file(record: dict) -> None:
    snapshot = {key: deepcopy(value) for key, value in record.items() if key != "history"}
    snapshot["file_id"] = "another-paper"
    record["history"] = [snapshot]


def _corrupt_history_revision(record: dict) -> None:
    snapshot = {key: deepcopy(value) for key, value in record.items() if key != "history"}
    snapshot["revision"] = "0" * 64
    record["history"] = [snapshot]


MAP_CORRUPTIONS: dict[str, tuple[Callable[[dict], None], str]] = {
    "unknown_schema_version": (_set("schema_version", 2), "unsupported or malformed"),
    "unknown_top_level_field": (_set("unexpected", True), "unsupported or malformed"),
    "unknown_section_field": (_set("sections.0.unexpected", True), "unsupported or malformed"),
    "zero_section_level": (_set("sections.0.level", 0), "unsupported or malformed"),
    "unknown_outline_mode": (_set("outline_mode", "chapters"), "unsupported or malformed"),
    "negative_coverage": (_set("coverage.excluded_units", -1), "unsupported or malformed"),
    "other_file": (_set("file_id", "another-paper"), "different file"),
    "extra_source_identity": (_set("source_revision.extra_sha256", "c" * 64), "invalid source identity"),
    "non_hex_source_identity": (_set("source_revision.pdf_sha256", "Z" * 64), "invalid source identity"),
    "forged_revision": (_set("revision", "0" * 64), "revision does not match its source identity"),
    "unknown_builder": (_set("builder_version", "document-map-v0"), "revision does not match its source identity"),
    "duplicate_unit_id": (_duplicate_first_unit_id, "duplicate source-unit identities"),
    "duplicate_source_ref": (_duplicate_source_ref, "more than once"),
    "alias_mismatch": (_set("units.0.source_ref", "#/texts/999"), "source aliases"),
    "duplicate_section_id": (_child_reuses_parent_id, "duplicate section identities"),
    "repeated_scope_unit": (_repeat_scoped_unit, "repeats a scoped source unit"),
    "missing_direct_unit": (_direct_unit_missing, "refers to a missing source unit"),
    "missing_scope_unit": (_scope_unit_missing, "scope refers to a missing source unit"),
    "scope_order": (_scope_out_of_canonical_order, "inconsistent with its children"),
    "unit_in_two_sections": (_unit_owned_by_two_sections, "multiple sections"),
    "total_units": (_set("coverage.total_units", 99), "coverage accounting"),
    "accounted_units": (_set("coverage.accounted_units", 99), "coverage accounting"),
    "total_source_items": (_set("coverage.total_source_items", 99), "coverage accounting"),
    "accounted_source_items": (_set("coverage.accounted_source_items", 99), "coverage accounting"),
    "history_other_file": (_history_from_other_file, "history belongs to a different file"),
    "history_forged_revision": (_corrupt_history_revision, "revision does not match its source identity"),
}


@pytest.mark.parametrize("case", sorted(MAP_CORRUPTIONS))
def test_every_saved_map_inconsistency_is_corrupt_data_on_read_build_and_section(tmp_path, case):
    store, topic = _store(tmp_path)
    record = build_or_rebuild_document_map(store, topic, FILE_ID)["map"]
    section_id = record["sections"][0]["id"]
    mutation, message = MAP_CORRUPTIONS[case]
    corrupted = deepcopy(record)
    mutation(corrupted)
    path = store.file_path(topic, MAP_NAME)
    write_json(path, corrupted)
    saved = path.read_bytes(), path.stat().st_ino

    with pytest.raises(CorruptData, match=message):
        get_document_map(store, topic, FILE_ID)
    with pytest.raises(CorruptData, match=message):
        get_document_map_section(store, topic, FILE_ID, section_id)
    with pytest.raises(CorruptData, match=message):
        build_or_rebuild_document_map(store, topic, FILE_ID)
    assert (path.read_bytes(), path.stat().st_ino) == saved


def _summary_section(record: dict) -> dict:
    return record["sections"][0]


SUMMARY_CORRUPTIONS: dict[str, tuple[Callable[[dict], None], str]] = {
    "attempt_other_revision": (
        _set("sections.0.latest_attempt.revision", "0" * 64),
        "attempt does not match its map revision",
    ),
    "attempt_other_section": (
        _set("sections.0.latest_attempt.section_id", "section-other"),
        "attempt does not match its map revision",
    ),
    "attempt_other_sources": (
        _set("sections.0.latest_attempt.source_sha256", "0" * 64),
        "attempt does not match its map revision",
    ),
    "completed_without_finish": (
        _set("sections.0.latest_attempt.finished_at", None),
        "attempt does not match its map revision",
    ),
    "generating_with_finish": (
        _set("sections.0.latest_attempt.status", "generating"),
        "attempt does not match its map revision",
    ),
    "context_disagrees": (
        _set("sections.0.latest_attempt.prompt_context.limit", 4096),
        "attempt context does not match",
    ),
    "attempt_unknown_label": (
        _apply(
            _set("sections.0.latest_attempt.content", "Changed [S9]."),
            _set("sections.0.last_summary.content", "Changed [S9]."),
        ),
        "Completed section-summary attempt has invalid source labels",
    ),
    "completed_without_summary": (_set("sections.0.last_summary", None), "missing its durable summary"),
    "completed_content_differs": (
        _set("sections.0.last_summary.content", "Different saved text [S1]."),
        "missing its durable summary",
    ),
    "provenance_model": (_set("sections.0.last_summary.model", "other-model"), "provenance disagree"),
    "provenance_policy": (_set("sections.0.last_summary.policy_sha256", "0" * 64), "provenance disagree"),
    "provenance_context": (_set("sections.0.last_summary.context_limit", 4096), "provenance disagree"),
    "provenance_think": (_set("sections.0.last_summary.think", True), "provenance disagree"),
    "provenance_time": (
        _set("sections.0.last_summary.created_at", "2026-10-05T00:00:02+00:00"),
        "provenance disagree",
    ),
    "summary_title": (_set("sections.0.last_summary.section_title", "Renamed"), "source provenance"),
    "summary_sources": (_set("sections.0.last_summary.sources.0.pages", [7]), "source provenance"),
    "summary_revision": (_set("sections.0.last_summary.revision", "0" * 64), "source provenance"),
    "summary_points_at_failed_attempt": (
        _apply(
            _set("sections.0.latest_attempt.status", "error"),
            _set("sections.0.latest_attempt.error", "synthetic"),
        ),
        "points at a non-completed attempt",
    ),
    "summary_unknown_label": (
        _apply(
            _set("sections.0.latest_attempt", None),
            _set("sections.0.last_summary.content", "Changed [S9]."),
        ),
        "Saved section summary has invalid source labels",
    ),
    "naive_attempt_timestamp": (
        _set("sections.0.latest_attempt.started_at", "2026-10-05T00:00:00"),
        "unsupported or malformed",
    ),
    "unknown_attempt_status": (_set("sections.0.latest_attempt.status", "paused"), "unsupported or malformed"),
    "empty_summary_sources": (_set("sections.0.last_summary.sources", []), "unsupported or malformed"),
}


@pytest.mark.parametrize("case", sorted(SUMMARY_CORRUPTIONS))
def test_every_saved_summary_inconsistency_is_corrupt_data(tmp_path, case):
    store, topic, record = _summarized_store(tmp_path)
    mutation, message = SUMMARY_CORRUPTIONS[case]
    corrupted = deepcopy(record)
    mutation(corrupted)
    write_json(store.file_path(topic, MAP_NAME), corrupted)

    with pytest.raises(CorruptData, match=message):
        get_document_map(store, topic, FILE_ID)


def test_saved_summary_with_text_accepted_before_the_generation_check_stays_readable(tmp_path):
    store, topic, record = _summarized_store(tmp_path)
    legacy_text = "Unterminated [S0\nthen a valid source [S1]."
    section = _summary_section(record)
    section["latest_attempt"]["content"] = legacy_text
    section["last_summary"]["content"] = legacy_text
    write_json(store.file_path(topic, MAP_NAME), record)

    loaded = get_document_map(store, topic, FILE_ID)

    assert loaded["status"] == "ready"
    assert _summary_section(loaded["map"])["last_summary"]["content"] == legacy_text


def test_attempt_without_actual_model_remains_readable_with_requested_model_provenance(tmp_path):
    store, topic, record = _summarized_store(tmp_path)
    section = _summary_section(record)
    section["latest_attempt"].pop("actual_model", None)
    section["latest_attempt"]["model"] = "fake"
    write_json(store.file_path(topic, MAP_NAME), record)

    assert _summary_section(get_document_map(store, topic, FILE_ID)["map"])["last_summary"]["model"] == "fake"


def test_identical_rebuild_preserves_summary_state_and_stale_rebuilds_accumulate_history(tmp_path):
    store, topic, first = _summarized_store(tmp_path)
    path = store.file_path(topic, MAP_NAME)

    same = build_or_rebuild_document_map(store, topic, FILE_ID)["map"]
    assert same == first
    assert same["history"] == []

    (store.topic(topic) / "paper.pdf").write_bytes(b"%PDF-1.7 second synthetic source")
    second = build_or_rebuild_document_map(store, topic, FILE_ID)["map"]
    (store.topic(topic) / "paper.pdf").write_bytes(b"%PDF-1.7 third synthetic source")
    third = build_or_rebuild_document_map(store, topic, FILE_ID)["map"]

    assert len({first["revision"], second["revision"], third["revision"]}) == 3
    assert [snapshot["revision"] for snapshot in third["history"]] == [first["revision"], second["revision"]]
    assert all("history" not in snapshot for snapshot in third["history"])
    assert _summary_section(third["history"][0])["last_summary"] == _summary_section(first)["last_summary"]
    assert _summary_section(third)["last_summary"] is None
    assert {unit["id"] for unit in third["units"]}.isdisjoint(unit["id"] for unit in first["units"])
    assert json.loads(path.read_text(encoding="utf-8")) == third


def test_map_and_section_reads_never_write_or_build(tmp_path):
    store, topic = _store(tmp_path)
    path = store.file_path(topic, MAP_NAME)

    assert get_document_map(store, topic, FILE_ID) == {"status": "not_built", "map": None}
    with pytest.raises(Conflict, match="Build the document outline"):
        get_document_map_section(store, topic, FILE_ID, "section-any")
    assert not path.exists()

    record = build_or_rebuild_document_map(store, topic, FILE_ID)["map"]
    saved = path.read_bytes(), path.stat().st_ino
    assert get_document_map(store, topic, FILE_ID) == {"status": "ready", "map": record}
    (store.topic(topic) / "paper.pdf").write_bytes(b"%PDF-1.7 changed synthetic source")
    assert get_document_map(store, topic, FILE_ID) == {"status": "stale", "map": record}
    section = get_document_map_section(store, topic, FILE_ID, record["sections"][0]["children"][0]["id"])

    assert section["status"] == "stale"
    assert [unit["id"] for unit in section["source_units"]] == section["section"]["source_unit_ids"]
    with pytest.raises(NotFound, match="Section not found"):
        get_document_map_section(store, topic, FILE_ID, "section-unknown")
    assert (path.read_bytes(), path.stat().st_ino) == saved


@pytest.mark.parametrize(
    ("change", "error", "message"),
    [
        ("missing_original", NotFound, "File not found"),
        ("missing_artifact", NotFound, "File not found"),
        ("artifact_not_json", CorruptData, "paper.docling.json"),
        ("artifact_not_object", CorruptData, "must contain a JSON object"),
        ("record_without_names", CorruptData, "missing its original or structured artifact name"),
        ("record_error", Conflict, "synthetic conversion failure"),
    ],
)
def test_map_source_failures_use_the_domain_taxonomy(tmp_path, change, error, message):
    store, topic = _store(tmp_path)
    folder = store.topic(topic)
    if change == "missing_original":
        (folder / "paper.pdf").unlink()
    elif change == "missing_artifact":
        (folder / "paper.docling.json").unlink()
    elif change == "artifact_not_json":
        (folder / "paper.docling.json").write_text("{not json", encoding="utf-8")
    elif change == "artifact_not_object":
        write_json(folder / "paper.docling.json", [])
    else:
        records = store.files(topic)
        if change == "record_without_names":
            records[0]["original_name"] = None
        else:
            records[0].update(status="error", error="synthetic conversion failure")
        write_json(folder / "files.json", records)

    with pytest.raises(error, match=message):
        build_or_rebuild_document_map(store, topic, FILE_ID)
    with pytest.raises(error, match=message):
        get_document_map(store, topic, FILE_ID)
    assert not store.file_path(topic, MAP_NAME).exists()


def _write_rejected(store: Store, topic: str, attempt: dict, **kwargs) -> None:
    path = store.file_path(topic, MAP_NAME)
    before = path.read_bytes() if path.exists() else None
    try:
        write_summary_attempt(store, topic, FILE_ID, attempt, **kwargs)
    finally:
        assert (path.read_bytes() if path.exists() else None) == before


def test_attempt_transitions_require_a_current_map_and_section(tmp_path):
    store, topic = _store(tmp_path)
    record = build_or_rebuild_document_map(store, topic, FILE_ID)["map"]
    plan = _plan(record, record["sections"][0]["id"])
    store.file_path(topic, MAP_NAME).unlink()

    with pytest.raises(Conflict, match="Build the document map"):
        _write_rejected(store, topic, plan["attempt"])

    build_or_rebuild_document_map(store, topic, FILE_ID)
    with pytest.raises(NotFound, match="Section is not present"):
        _write_rejected(store, topic, {**plan["attempt"], "section_id": "section-unknown"})
    with pytest.raises(Conflict, match="out of date"):
        _write_rejected(store, topic, {**plan["attempt"], "revision": "0" * 64})

    (store.topic(topic) / "paper.pdf").write_bytes(b"%PDF-1.7 changed synthetic source")
    with pytest.raises(Conflict, match="out of date"):
        _write_rejected(store, topic, plan["attempt"])


def test_attempt_transitions_enforce_one_generating_attempt_and_single_finish(tmp_path):
    store, topic = _store(tmp_path)
    record = build_or_rebuild_document_map(store, topic, FILE_ID)["map"]
    section_id = record["sections"][0]["id"]
    first = _plan(record, section_id, "attempt-1")
    second = _plan(record, section_id, "attempt-2")
    write_summary_attempt(store, topic, FILE_ID, first["attempt"])

    with pytest.raises(Conflict, match="already generating"):
        _write_rejected(store, topic, second["attempt"])

    cancelled = {**first["attempt"], "status": "cancelled", "finished_at": FINISHED_AT, "error": "stopped"}
    assert write_summary_attempt(store, topic, FILE_ID, cancelled)["status"] == "cancelled"
    with pytest.raises(Conflict, match="already finished"):
        _write_rejected(store, topic, {**cancelled, "status": "error"})
    with pytest.raises(Conflict, match="already finished"):
        _write_rejected(store, topic, first["attempt"])

    assert write_summary_attempt(store, topic, FILE_ID, second["attempt"])["id"] == "attempt-2"


def test_attempt_transitions_reject_malformed_records_without_writing(tmp_path):
    store, topic = _store(tmp_path)
    record = build_or_rebuild_document_map(store, topic, FILE_ID)["map"]
    plan = _plan(record, record["sections"][0]["id"])
    attempt, summary = _completed(plan)

    with pytest.raises(CorruptData, match="attempt is malformed"):
        _write_rejected(store, topic, {**plan["attempt"], "status": "paused"})
    with pytest.raises(CorruptData, match="cannot have a finish time"):
        _write_rejected(store, topic, {**plan["attempt"], "finished_at": FINISHED_AT})
    with pytest.raises(CorruptData, match="must have a finish time"):
        _write_rejected(store, topic, {**plan["attempt"], "status": "error"})

    write_summary_attempt(store, topic, FILE_ID, plan["attempt"])
    with pytest.raises(CorruptData, match="summary is malformed"):
        _write_rejected(store, topic, attempt, summary={**summary, "sources": []})
    with pytest.raises(CorruptData, match="Only a completed attempt"):
        _write_rejected(store, topic, {**attempt, "status": "error"}, summary=summary)
    with pytest.raises(CorruptData, match="Only a completed attempt"):
        _write_rejected(store, topic, attempt, summary={**summary, "id": "attempt-other"})
    with pytest.raises(CorruptData, match="missing its durable summary"):
        _write_rejected(store, topic, attempt)

    write_summary_attempt(store, topic, FILE_ID, attempt, summary=summary)
    saved = _summary_section(get_document_map(store, topic, FILE_ID)["map"])["last_summary"]
    assert saved == {**summary, "created_at": SAVED_FINISHED_AT}


def test_recovery_relabels_only_abandoned_generating_attempts_including_history(tmp_path):
    store, topic = _store(tmp_path)
    record = build_or_rebuild_document_map(store, topic, FILE_ID)["map"]
    parent_id = record["sections"][0]["id"]
    child_id = record["sections"][0]["children"][0]["id"]
    write_summary_attempt(store, topic, FILE_ID, _plan(record, parent_id, "abandoned")["attempt"])
    write_summary_attempt(store, topic, FILE_ID, _plan(record, child_id, "live")["attempt"])
    path = store.file_path(topic, MAP_NAME)
    saved = path.read_bytes(), path.stat().st_ino

    assert (
        recover_interrupted_attempts(
            store, topic, FILE_ID, active_attempt_ids={"abandoned", "live"}, finished_at=FINISHED_AT
        )
        is False
    )
    assert (path.read_bytes(), path.stat().st_ino) == saved

    assert recover_interrupted_attempts(store, topic, FILE_ID, active_attempt_ids={"live"}, finished_at=FINISHED_AT)
    current = get_document_map(store, topic, FILE_ID)["map"]
    parent = _summary_section(current)
    assert parent["latest_attempt"] == {
        **_plan(record, parent_id, "abandoned")["attempt"],
        "status": "interrupted",
        "finished_at": SAVED_FINISHED_AT,
        "error": "Generation ended before completion. Retry the summary.",
    }
    assert parent["children"][0]["latest_attempt"]["status"] == "generating"

    (store.topic(topic) / "paper.pdf").write_bytes(b"%PDF-1.7 rebuilt synthetic source")
    rebuilt = build_or_rebuild_document_map(store, topic, FILE_ID)["map"]
    assert rebuilt["history"][0]["sections"][0]["children"][0]["latest_attempt"]["status"] == "generating"
    assert recover_interrupted_attempts(store, topic, FILE_ID, active_attempt_ids=set(), finished_at=FINISHED_AT)
    history = get_document_map(store, topic, FILE_ID)["map"]["history"][0]
    assert history["sections"][0]["children"][0]["latest_attempt"]["status"] == "interrupted"


def test_recovery_without_a_saved_map_is_a_no_op(tmp_path):
    store, topic = _store(tmp_path)

    assert (
        recover_interrupted_attempts(store, topic, FILE_ID, active_attempt_ids=set(), finished_at=FINISHED_AT) is False
    )
    assert not store.file_path(topic, MAP_NAME).exists()
