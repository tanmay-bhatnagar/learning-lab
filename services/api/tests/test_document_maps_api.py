from __future__ import annotations

import json

import pytest
from docling_core.types.doc import DoclingDocument
from fastapi.testclient import TestClient

from lab.storage import Store, write_json
from lab.section_summary import build_section_summary_plan, saved_source_metadata
from lab.web.app import create_app
from tests.fakes import FakeModel


def _client(tmp_path):
    root = tmp_path / "Learning"
    app = create_app(root, tmp_path / "state" / "settings.json", model_backend=FakeModel())
    client = TestClient(app)
    store: Store = app.state.deps.store
    topic = store.create("Map")["id"]
    other_topic = store.create("Other")["id"]
    file_id = "paper-1"
    original_name = "paper.pdf"
    docling_name = "paper.docling.json"
    document = DoclingDocument(name="synthetic research paper")
    document.add_heading("Methods", level=1)
    document.add_text(label="text", text="A synthetic method.")
    (store.topic(topic) / original_name).write_bytes(b"%PDF-1.7 synthetic")
    write_json(store.file_path(topic, docling_name), document.export_to_dict())
    write_json(
        store.topic(topic) / "files.json",
        [
            {
                "id": file_id,
                "name": "paper.pdf",
                "original_name": original_name,
                "docling_name": docling_name,
                "parser": "docling",
                "status": "ready",
            }
        ],
    )
    return client, store, topic, other_topic, file_id


def test_map_get_is_on_demand_and_build_returns_section_source_metadata(tmp_path):
    client, store, topic, _, file_id = _client(tmp_path)
    base = f"/api/topics/{topic}/files/{file_id}/map"

    before = client.get(base)
    assert before.status_code == 200
    assert before.json() == {"status": "not_built", "map": None}
    assert not store.file_path(topic, f"{file_id}.map.json").exists()
    assert not (store.topic(topic) / "retrieval.sqlite").exists()
    assert client.app.state.deps.model_backend.calls == []

    built = client.post(base)
    assert built.status_code == 200
    assert built.json()["status"] == "ready"
    outline = built.json()["map"]
    assert outline["outline_mode"] == "headings"
    assert outline["sections"][0]["title"] == "Methods"
    section = client.get(f"{base}/sections/{outline['sections'][0]['id']}")
    assert section.status_code == 200
    assert section.json()["section"]["text"] == "Methods\n\nA synthetic method."
    assert section.json()["section"]["source_unit_ids"] == outline["sections"][0]["source_unit_ids"]
    assert section.json()["section"]["last_summary"] is None
    assert client.app.state.deps.model_backend.calls == []


def test_nested_map_persists_source_ordered_parent_scope(tmp_path):
    client, store, topic, _, file_id = _client(tmp_path)
    document = DoclingDocument(name="nested synthetic paper")
    parent = document.add_heading("Methods", level=1)
    document.add_text(label="text", text="Parent introduction", parent=parent)
    child = document.add_heading("Training", level=2, parent=parent)
    document.add_text(label="text", text="Child procedure", parent=child)
    document.add_text(label="text", text="Parent conclusion", parent=parent)
    write_json(store.file_path(topic, "paper.docling.json"), document.export_to_dict())

    response = client.post(f"/api/topics/{topic}/files/{file_id}/map")
    assert response.status_code == 200
    outline = response.json()["map"]
    section = outline["sections"][0]
    source_order = [unit["id"] for unit in outline["units"]]
    expected = [unit_id for unit_id in source_order if unit_id in section["source_unit_ids"]]
    assert section["source_unit_ids"] == expected
    assert section["children"][0]["title"] == "Training"


def test_empty_heading_sections_remain_valid_and_map_without_summary_state(tmp_path):
    client, store, topic, _, file_id = _client(tmp_path)
    document = DoclingDocument(name="Synthetic paper with empty heading")
    document.add_heading("")
    write_json(store.file_path(topic, "paper.docling.json"), document.export_to_dict())

    response = client.post(f"/api/topics/{topic}/files/{file_id}/map")
    assert response.status_code == 200
    section = response.json()["map"]["sections"][0]
    assert section["title"] == "Untitled section"
    assert section["latest_attempt"] is None
    assert section["last_summary"] is None


def test_map_is_idempotent_preserves_saved_summary_and_stale_rebuild_keeps_history(tmp_path):
    client, store, topic, _, file_id = _client(tmp_path)
    base = f"/api/topics/{topic}/files/{file_id}/map"
    first = client.post(base).json()["map"]
    section = first["sections"][0]
    plan = build_section_summary_plan(
        first,
        section["id"],
        runtime_policy="Synthetic runtime policy.",
        model="fake",
        context_limit=8192,
        think=None,
        attempt_id="saved-attempt",
        started_at="2026-10-05T00:00:00+00:00",
    )
    attempt = {
        **plan["attempt"],
        "status": "completed",
        "finished_at": "2026-10-05T00:00:01+00:00",
        "content": "Saved result [S1].",
    }
    section["latest_attempt"] = attempt
    section["last_summary"] = {
        "id": attempt["id"],
        "revision": attempt["revision"],
        "section_id": section["id"],
        "section_title": section["title"],
        "content": attempt["content"],
        "model": "fake",
        "created_at": attempt["finished_at"],
        "policy_sha256": attempt["policy_sha256"],
        "prompt_version": attempt["prompt_version"],
        "source_sha256": attempt["source_sha256"],
        "sources": saved_source_metadata(plan["sources"]),
        "context_limit": attempt["context_limit"],
        "think": None,
    }
    write_json(store.file_path(topic, f"{file_id}.map.json"), first)

    same = client.post(base).json()["map"]
    assert same["sections"][0]["last_summary"]["content"] == "Saved result [S1]."
    (store.topic(topic) / "paper.pdf").write_bytes(b"%PDF-1.7 changed source")
    stale = client.get(base).json()
    assert stale["status"] == "stale"
    assert stale["map"]["revision"] == first["revision"]

    rebuilt = client.post(base).json()["map"]
    assert rebuilt["revision"] != first["revision"]
    assert rebuilt["sections"][0]["last_summary"] is None
    assert rebuilt["history"][0]["sections"][0]["last_summary"]["content"] == "Saved result [S1]."


MALFORMED_MAP = "Saved document map is unsupported or malformed; rebuild it to continue."


def _nested_children_not_list(record):
    record["sections"][0]["children"] = "not-a-list"


def _unknown_schema_version(record):
    record["schema_version"] = 999


def _other_file_identity(record):
    record["file_id"] = "another-paper"


def _repeated_direct_unit(record):
    section = record["sections"][0]
    section["direct_unit_ids"].append(section["direct_unit_ids"][0])


def _orphaned_body_units(record):
    record["sections"][0]["direct_unit_ids"] = []
    record["sections"][0]["source_unit_ids"] = []


def _false_coverage_counts(record):
    record["coverage"]["included_units"] += 1
    record["coverage"]["excluded_units"] -= 1


@pytest.mark.parametrize(
    ("mutate", "detail"),
    [
        (_nested_children_not_list, MALFORMED_MAP),
        (_unknown_schema_version, MALFORMED_MAP),
        (_other_file_identity, "Saved document map belongs to a different file."),
        (_repeated_direct_unit, "Saved document map section repeats a direct source unit."),
        (_orphaned_body_units, "Saved document map leaves body source units without a section owner."),
        (_false_coverage_counts, MALFORMED_MAP),
    ],
)
def test_corrupt_saved_map_fails_visibly_on_every_route_without_being_replaced(tmp_path, mutate, detail):
    client, store, topic, _, file_id = _client(tmp_path)
    base = f"/api/topics/{topic}/files/{file_id}/map"
    record = client.post(base).json()["map"]
    section_id = record["sections"][0]["id"]
    path = store.file_path(topic, f"{file_id}.map.json")
    corrupt = json.loads(json.dumps(record))
    mutate(corrupt)
    write_json(path, corrupt)
    saved = path.read_bytes()

    for response in (client.get(base), client.get(f"{base}/sections/{section_id}"), client.post(base)):
        assert (response.status_code, response.json()) == (500, {"detail": detail})
    assert path.read_bytes() == saved


@pytest.mark.parametrize(
    ("changes", "detail"),
    [
        ({"parser": "markitdown"}, "A ready Docling structured artifact is required to build a document map."),
        ({"docling_name": None}, "A ready Docling structured artifact is required to build a document map."),
        ({"status": "processing"}, "Document conversion is not complete."),
        ({"status": "error", "error": "Synthetic conversion failure."}, "Synthetic conversion failure."),
    ],
)
def test_map_requires_a_ready_docling_file(tmp_path, changes, detail):
    client, store, topic, _, file_id = _client(tmp_path)
    records = store.files(topic)
    records[0].update(changes)
    write_json(store.topic(topic) / "files.json", records)

    built = client.post(f"/api/topics/{topic}/files/{file_id}/map")
    read = client.get(f"/api/topics/{topic}/files/{file_id}/map")

    assert (built.status_code, built.json()) == (409, {"detail": detail})
    assert (read.status_code, read.json()) == (409, {"detail": detail})
    assert not store.file_path(topic, f"{file_id}.map.json").exists()


def test_map_file_and_paths_remain_topic_scoped(tmp_path):
    client, store, topic, other_topic, file_id = _client(tmp_path)
    built = client.post(f"/api/topics/{topic}/files/{file_id}/map").json()["map"]
    section_id = built["sections"][0]["id"]
    missing = (404, {"detail": "Attachment not found in the selected topic."})
    unsafe = (400, {"detail": "Invalid ID: use lowercase letters, digits, hyphens or underscores."})
    unknown_section = (404, {"detail": "Section not found in the selected document map."})
    cases = [
        ("POST", f"/api/topics/{other_topic}/files/{file_id}/map", missing),
        ("GET", f"/api/topics/{other_topic}/files/{file_id}/map", missing),
        ("GET", f"/api/topics/{other_topic}/files/{file_id}/map/sections/{section_id}", missing),
        ("GET", f"/api/topics/{topic}/files/Bad.ID/map", unsafe),
        ("POST", f"/api/topics/{topic}/files/Bad.ID/map", unsafe),
        ("GET", f"/api/topics/missing-topic/files/{file_id}/map", (404, {"detail": "Topic not found."})),
        ("GET", f"/api/topics/{topic}/files/{file_id}/map/sections/section-unknown", unknown_section),
        ("GET", f"/api/topics/{topic}/files/{file_id}/map/sections/Bad.ID", unknown_section),
    ]

    for method, url, expected in cases:
        response = client.request(method, url)
        assert (response.status_code, response.json()) == expected, (method, url)
    assert not (store.topic(other_topic) / f"{file_id}.map.json").exists()


def test_section_read_before_build_conflicts_without_building(tmp_path):
    client, store, topic, _, file_id = _client(tmp_path)

    response = client.get(f"/api/topics/{topic}/files/{file_id}/map/sections/section-any")

    assert (response.status_code, response.json()) == (
        409,
        {"detail": "Build the document outline before opening a section."},
    )
    assert not store.file_path(topic, f"{file_id}.map.json").exists()
    assert client.app.state.deps.model_backend.calls == []


def _abandoned_attempt(client, store, topic, file_id):
    from lab.document_map_summary_store import write_summary_attempt

    outline = client.post(f"/api/topics/{topic}/files/{file_id}/map").json()["map"]
    section = outline["sections"][0]
    plan = build_section_summary_plan(
        outline,
        section["id"],
        runtime_policy="Synthetic runtime policy.",
        model="fake",
        context_limit=8192,
        think=None,
        attempt_id="abandoned-attempt",
        started_at="2026-10-05T00:00:00+00:00",
    )
    write_summary_attempt(store, topic, file_id, plan["attempt"])
    return outline, section["id"]


def test_idle_section_read_recovers_an_abandoned_attempt_once(tmp_path):
    client, store, topic, _, file_id = _client(tmp_path)
    _, section_id = _abandoned_attempt(client, store, topic, file_id)
    url = f"/api/topics/{topic}/files/{file_id}/map/sections/{section_id}"

    first = client.get(url)
    path = store.file_path(topic, f"{file_id}.map.json")
    saved = (path.read_bytes(), path.stat().st_ino)
    second = client.get(url)

    attempt = first.json()["section"]["latest_attempt"]
    assert (attempt["id"], attempt["status"]) == ("abandoned-attempt", "interrupted")
    assert attempt["error"] == "Generation ended before completion. Retry the summary."
    assert first.json()["section"]["last_summary"] is None
    assert second.json() == first.json()
    assert (path.read_bytes(), path.stat().st_ino) == saved
    assert not client.app.state.deps.locks[topic].locked()
    assert client.app.state.deps.model_backend.calls == []


def test_live_attempt_is_not_relabeled_by_reads(tmp_path):
    from lab.web.deps import ActiveSummary

    client, store, topic, _, file_id = _client(tmp_path)
    outline, section_id = _abandoned_attempt(client, store, topic, file_id)
    client.app.state.deps.active_document_map_summaries["abandoned-attempt"] = ActiveSummary(
        topic=topic, file_id=file_id, revision=outline["revision"], section_id=section_id
    )
    path = store.file_path(topic, f"{file_id}.map.json")
    saved = path.read_bytes()

    mapped = client.get(f"/api/topics/{topic}/files/{file_id}/map").json()["map"]
    section = client.get(f"/api/topics/{topic}/files/{file_id}/map/sections/{section_id}").json()["section"]

    assert mapped["sections"][0]["latest_attempt"]["status"] == "generating"
    assert section["latest_attempt"]["status"] == "generating"
    assert path.read_bytes() == saved


def test_reads_on_a_busy_topic_return_promptly_without_recovery(tmp_path):
    import asyncio

    from lab.web import document_maps
    from lab.web.locks import acquire_topic_lock

    client, store, topic, _, file_id = _client(tmp_path)
    _, section_id = _abandoned_attempt(client, store, topic, file_id)
    deps = client.app.state.deps
    endpoints = {route.name: route.endpoint for route in document_maps.router(deps).routes}
    path = store.file_path(topic, f"{file_id}.map.json")
    saved = path.read_bytes()

    async def read_while_busy():
        lease = await acquire_topic_lock(deps.locks, topic)
        try:
            mapped = await asyncio.wait_for(endpoints["read_map"](topic, file_id), timeout=5)
            section = await asyncio.wait_for(endpoints["read_section"](topic, file_id, section_id), timeout=5)
        finally:
            lease.release()
        return mapped, section

    mapped, section = asyncio.run(read_while_busy())

    assert mapped["map"]["sections"][0]["latest_attempt"]["status"] == "generating"
    assert section["section"]["latest_attempt"]["status"] == "generating"
    assert path.read_bytes() == saved
    assert not deps.locks[topic].locked()


def test_failed_atomic_map_write_does_not_replace_existing_record(tmp_path, monkeypatch):
    import lab.document_map_store as map_store

    client, store, topic, _, file_id = _client(tmp_path)
    base = f"/api/topics/{topic}/files/{file_id}/map"
    assert client.post(base).status_code == 200
    path = store.file_path(topic, f"{file_id}.map.json")
    before = path.read_bytes()

    def fail_write(*_args, **_kwargs):
        raise OSError("synthetic disk failure")

    monkeypatch.setattr(map_store, "write_json", fail_write)
    isolated_client = TestClient(client.app, raise_server_exceptions=False)
    response = isolated_client.post(base)

    assert response.status_code == 500
    assert path.read_bytes() == before


def test_map_content_and_revision_come_from_the_same_structured_artifact_bytes(tmp_path, monkeypatch):
    import hashlib

    import lab.document_map_store as map_store

    client, _, topic, _, file_id = _client(tmp_path)
    captured = DoclingDocument(name="captured version")
    captured.add_heading("Captured results", level=1)
    captured_bytes = json.dumps(captured.export_to_dict()).encode("utf-8")
    original_read_bytes = map_store.read_bytes

    def read_captured(path):
        return captured_bytes if path.name == "paper.docling.json" else original_read_bytes(path)

    monkeypatch.setattr(map_store, "read_bytes", read_captured)
    built = client.post(f"/api/topics/{topic}/files/{file_id}/map").json()["map"]

    assert built["source_revision"]["docling_sha256"] == hashlib.sha256(captured_bytes).hexdigest()
    assert [section["title"] for section in built["sections"]] == ["Captured results"]
