from __future__ import annotations

import hashlib
import json
import uuid

from lab.storage import Store
from lab.summary_import import build_summary_import_message
from tests.test_topic_progress_draft import DraftModel, _app, _draft_url


def _id(value: int) -> str:
    return str(uuid.UUID(int=value))


def _revision(session: dict[str, object]) -> str:
    encoded = json.dumps(session, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _versioned_session(active_path_id: str | None = None) -> dict[str, object]:
    base_path_id = _id(210)
    selected_path_id = _id(211)
    selected = [
        {"id": _id(201), "role": "user", "content": "Old question", "file_ids": []},
        {"id": _id(202), "role": "assistant", "content": "OLD ANSWER ONLY ON HIDDEN PATH"},
        {"id": _id(203), "role": "user", "content": "Old follow-up", "file_ids": []},
        {"id": _id(204), "role": "assistant", "content": "Old follow-up answer"},
    ]
    imported_summary = build_summary_import_message(
        "default",
        file_id="paper-a",
        revision="f" * 64,
        section_id="section-a",
        summary={
            "id": "summary-a",
            "section_title": "Synthetic section",
            "model": "local-model",
            "created_at": "2026-10-29T10:00:00+00:00",
            "content": "Saved generated section summary for this path. [S1]",
            "sources": [{"label": "S1", "unit_id": "unit-a", "source_refs": ["source-a"], "pages": [1]}],
        },
        imported_at="2026-10-29T10:01:00+00:00",
    )
    imported_summary["id"] = _id(207)
    alternate = [
        {"id": _id(205), "role": "user", "content": "Edited selected question", "file_ids": []},
        {"id": _id(206), "role": "assistant", "content": "Selected answer"},
        imported_summary,
        {"id": _id(208), "role": "user", "content": "Selected follow-up", "file_ids": []},
        {"id": _id(209), "role": "assistant", "content": "Selected follow-up answer"},
    ]
    return {
        "schema_version": 2,
        "revision": 4,
        "messages": selected + alternate,
        "paths": [
            {"id": base_path_id, "message_ids": [_id(201), _id(202), _id(203), _id(204)]},
            {
                "id": selected_path_id,
                "origin": {"path_id": base_path_id, "question_message_id": _id(201)},
                "message_ids": [_id(205), _id(206), _id(207), _id(208), _id(209)],
            },
        ],
        "active_path_id": active_path_id or selected_path_id,
    }


def _body(session: dict[str, object]) -> dict[str, object]:
    return {
        "conversation_id": "default",
        "expected_revision": 0,
        "start_index": 2,
        "end_index": 5,
        "model": "local-model",
        "context_limit": 8192,
        "think": None,
        "path_id": _id(211),
        "session_revision": _revision(session),
        "message_ids": [_id(207), _id(208), _id(209)],
    }


def test_progress_draft_uses_one_selected_path_and_accepts_import_context(tmp_path):
    model = DraftModel()
    app, client, store, topic_id, _ = _app(tmp_path, model=model)
    session = _versioned_session()
    store.save_session(topic_id, session)
    progress_path = store.topic(topic_id) / "progress.md"
    progress_path.write_text("Approved progress remains unchanged.", encoding="utf-8")

    response = client.post(_draft_url(topic_id), json={**_body(session), "expected_revision": 1})

    assert response.status_code == 200, response.text
    result = response.json()
    assert result["path_id"] == _id(211)
    assert result["message_ids"] == [_id(207), _id(208), _id(209)]
    prompt = json.dumps(model.calls[0]["messages"], ensure_ascii=False)
    assert "Saved generated section summary for this path." in prompt
    assert "Selected follow-up" in prompt
    assert "OLD ANSWER ONLY ON HIDDEN PATH" not in prompt
    assert "Old follow-up" not in prompt
    assert progress_path.read_text(encoding="utf-8") == "Approved progress remains unchanged."


def test_progress_draft_rejects_stale_selected_path_before_model_call(tmp_path):
    model = DraftModel()
    app, client, store, topic_id, _ = _app(tmp_path, model=model)
    captured = _versioned_session()
    store.save_session(topic_id, captured)
    current = {**captured, "active_path_id": _id(210), "revision": 5}
    store.save_session(topic_id, current)

    response = client.post(_draft_url(topic_id), json=_body(captured))

    assert response.status_code == 409
    assert model.calls == []
    assert not (store.topic(topic_id) / "progress.md").exists()


def test_versioned_progress_draft_requires_complete_selection_metadata(tmp_path):
    model = DraftModel()
    app, client, store, topic_id, _ = _app(tmp_path, model=model)
    session = _versioned_session()
    store.save_session(topic_id, session)
    body = _body(session)
    body.pop("message_ids")

    response = client.post(_draft_url(topic_id), json=body)

    assert response.status_code == 409
    assert model.calls == []


def test_versioned_progress_draft_rejects_different_message_ids_for_the_slice(tmp_path):
    model = DraftModel()
    _app_instance, client, store, topic_id, _ = _app(tmp_path, model=model)
    session = _versioned_session()
    store.save_session(topic_id, session)
    body = _body(session)
    body["message_ids"] = [_id(207), _id(209), _id(208)]

    response = client.post(_draft_url(topic_id), json=body)

    assert response.status_code == 409
    assert model.calls == []


def test_progress_draft_rechecks_path_before_generating(tmp_path, monkeypatch):
    model = DraftModel()
    _app_instance, client, store, topic_id, _ = _app(tmp_path, model=model)
    captured = _versioned_session()
    changed = {**captured, "active_path_id": _id(210), "revision": 5}
    store.save_session(topic_id, captured)
    original_session = store.session
    reads = 0

    def change_after_plan(topic, conversation_id="default"):
        nonlocal reads
        reads += 1
        return original_session(topic, conversation_id) if reads == 1 else changed

    monkeypatch.setattr(store, "session", change_after_plan)
    response = client.post(_draft_url(topic_id), json=_body(captured))

    assert response.status_code == 409
    assert reads >= 2
    assert model.calls == []
