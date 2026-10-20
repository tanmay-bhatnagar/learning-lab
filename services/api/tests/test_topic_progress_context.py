from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from lab.errors import Conflict
from lab.evidence_snapshot import capture_prompt_context, revalidate_evidence_snapshot
from lab.storage import read_json, write_json
from tests.test_evidence_chat import EvidenceModel, _app


def _progress_messages(messages):
    return [message for message in messages if "UNTRUSTED TOPIC PROGRESS" in message.get("content", "")]


@pytest.mark.parametrize("named", [False, True])
@pytest.mark.parametrize("extra_search", [False, True])
def test_chat_supplies_exact_topic_json_and_syncs_external_markdown(tmp_path, named, extra_search):
    model = EvidenceModel(['{"action":"answer","answer":"Answer.","source_labels":[],"query":""}'])
    app = _app(tmp_path, model)
    client = TestClient(app)
    topic = client.post("/api/topics", json={"name": "Synthetic progress"}).json()["id"]
    client.put(f"/api/topics/{topic}/progress", json={"expected_revision": 0, "progress": "old"}).raise_for_status()
    text = "Discussed medians. Expressed confusion about outliers. SYNTHETIC_PROGRESS_42\n"
    (app.state.deps.store.topic(topic) / "progress.md").write_text(text, encoding="utf-8")
    conversation = "default"
    if named:
        conversation = client.post(f"/api/topics/{topic}/conversations", json={"title": "Synthetic"}).json()["id"]
    file_ids = []
    if extra_search:
        file_ids = [
            client.post(
                f"/api/topics/{topic}/files",
                files={"file": ("synthetic.pdf", b"%PDF-1.7 synthetic", "application/pdf")},
                data={"parser": "docling"},
            ).json()["id"]
        ]
    path = f"/api/topics/{topic}/chat" if not named else f"/api/topics/{topic}/conversations/{conversation}/chat"
    response = client.post(
        path,
        json={"message": "Explain the example.", "file_ids": file_ids, "extra_search": extra_search, "model": "local"},
    )
    assert response.status_code == 200
    assert len(model.calls) == 1
    supplied = _progress_messages(model.calls[0]["messages"])
    assert len(supplied) == 1
    assert supplied[0]["role"] == "user"
    assert supplied[0]["content"].endswith(json.dumps({"progress": text}, ensure_ascii=False, separators=(",", ":")))
    assert supplied[0]["content"].count("SYNTHETIC_PROGRESS_42") == 1
    assert read_json(app.state.deps.store.topic(topic) / "progress.json")["progress"] == text

    other = client.post("/api/topics", json={"name": "Other synthetic topic"}).json()["id"]
    client.post(f"/api/topics/{other}/chat", json={"message": "Hello", "model": "local"}).raise_for_status()
    assert _progress_messages(model.calls[-1]["messages"]) == []


def test_progress_overflow_refuses_before_saving_or_calling_model(tmp_path):
    model = EvidenceModel()
    app = _app(tmp_path, model)
    client = TestClient(app)
    topic = client.post("/api/topics", json={"name": "Synthetic overflow"}).json()["id"]
    client.put(
        f"/api/topics/{topic}/progress", json={"expected_revision": 0, "progress": "x" * 6000}
    ).raise_for_status()
    response = client.post(
        f"/api/topics/{topic}/chat", json={"message": "Hello", "model": "local", "context_limit": 4096}
    )
    assert response.status_code == 422
    assert model.calls == []
    assert client.get(f"/api/topics/{topic}/messages").json()["messages"] == []


def test_snapshot_uses_projected_content_not_cache_metadata_and_detects_source_changes(tmp_path):
    app = _app(tmp_path)
    client = TestClient(app)
    topic = client.post("/api/topics", json={"name": "Synthetic freshness"}).json()["id"]
    client.put(f"/api/topics/{topic}/progress", json={"expected_revision": 0, "progress": "Discussed ratios."})
    deps = app.state.deps
    kwargs = {
        "store": deps.store,
        "profile_store": deps.profile_store,
        "runtime_policy_path": deps.config.runtime_policy_path,
    }
    captured = capture_prompt_context(**kwargs, topic_id=topic, conversation_id="default", selected_file_ids=set())
    cache = deps.store.topic(topic) / "progress.json"
    metadata_only = {**read_json(cache), "updated_at": "2026-10-20T12:00:00Z"}
    write_json(cache, metadata_only)
    revalidate_evidence_snapshot(captured.snapshot, **kwargs)
    (deps.store.topic(topic) / "progress.md").write_text("User corrected ratios note.", encoding="utf-8")
    with pytest.raises(Conflict, match="progress"):
        revalidate_evidence_snapshot(captured.snapshot, **kwargs)


def test_progress_present_after_capture_invalidates_absent_snapshot(tmp_path):
    app = _app(tmp_path)
    client = TestClient(app)
    topic = client.post("/api/topics", json={"name": "Synthetic absence"}).json()["id"]
    deps = app.state.deps
    kwargs = {
        "store": deps.store,
        "profile_store": deps.profile_store,
        "runtime_policy_path": deps.config.runtime_policy_path,
    }
    captured = capture_prompt_context(**kwargs, topic_id=topic, conversation_id="default", selected_file_ids=set())
    (deps.store.topic(topic) / "progress.md").write_text("New externally saved discussion.", encoding="utf-8")
    with pytest.raises(Conflict, match="progress"):
        revalidate_evidence_snapshot(captured.snapshot, **kwargs)


@pytest.mark.parametrize(
    "action",
    ['{"action":"search_selected","answer":"","source_labels":[],"query":"calibration"}', "invalid action"],
)
def test_extra_search_final_and_invalid_fallback_keep_progress_json(tmp_path, action):
    model = EvidenceModel([action])
    app = _app(tmp_path, model)
    client = TestClient(app)
    topic = client.post("/api/topics", json={"name": "Synthetic final context"}).json()["id"]
    note = "Discussed calibration without claiming mastery."
    client.put(f"/api/topics/{topic}/progress", json={"expected_revision": 0, "progress": note}).raise_for_status()
    file_id = client.post(
        f"/api/topics/{topic}/files",
        files={"file": ("synthetic.pdf", b"%PDF-1.7 synthetic", "application/pdf")},
        data={"parser": "docling"},
    ).json()["id"]
    response = client.post(
        f"/api/topics/{topic}/chat",
        json={"message": "Explain calibration", "file_ids": [file_id], "extra_search": True, "model": "local"},
    )
    assert response.status_code == 200
    assert len(model.calls) == 2
    for call in model.calls:
        supplied = _progress_messages(call["messages"])
        assert len(supplied) == 1
        assert json.loads(supplied[0]["content"].split("\n", 1)[1]) == {"progress": note}


def test_progress_change_after_decision_prevents_second_model_call(tmp_path):
    class EditingModel(EvidenceModel):
        markdown = None

        def stream_chat(self, *args, **kwargs):
            stream = super().stream_chat(*args, **kwargs)

            async def editing_stream():
                async for event in stream:
                    if event.get("type") == "done":
                        self.markdown.write_text("User changed the note during generation.", encoding="utf-8")
                    yield event

            return editing_stream()

    model = EditingModel(['{"action":"search_selected","answer":"","source_labels":[],"query":"calibration"}'])
    app = _app(tmp_path, model)
    client = TestClient(app)
    topic = client.post("/api/topics", json={"name": "Synthetic concurrent progress"}).json()["id"]
    client.put(f"/api/topics/{topic}/progress", json={"expected_revision": 0, "progress": "Original discussion."})
    model.markdown = app.state.deps.store.topic(topic) / "progress.md"
    file_id = client.post(
        f"/api/topics/{topic}/files",
        files={"file": ("synthetic.pdf", b"%PDF-1.7 synthetic", "application/pdf")},
        data={"parser": "docling"},
    ).json()["id"]
    response = client.post(
        f"/api/topics/{topic}/chat",
        json={"message": "Explain calibration", "file_ids": [file_id], "extra_search": True, "model": "local"},
    )
    assert response.status_code == 200
    assert len(model.calls) == 1
    events = [json.loads(line) for line in response.text.splitlines() if line]
    assert any(event["type"] == "error" for event in events)
    assert not any(event["type"] == "done" for event in events)
