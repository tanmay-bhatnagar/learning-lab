from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from lab.storage import read_json
from lab.web.app import create_app


class NoInferenceBackend:
    def __init__(self):
        self.calls = []

    async def stream_chat(self, *_args, **_kwargs):
        self.calls.append("stream_chat")
        raise AssertionError("Progress GET/PUT must not invoke a model.")

    async def embed_texts(self, *_args, **_kwargs):
        self.calls.append("embed_texts")
        raise AssertionError("Progress GET/PUT must not invoke embeddings.")


def _client(tmp_path, *, safe_errors=False):
    backend = NoInferenceBackend()
    app = create_app(
        tmp_path / "Learning",
        tmp_path / "settings.json",
        model_backend=backend,
        profile_root=tmp_path / "Profile",
    )
    client = TestClient(app, raise_server_exceptions=not safe_errors)
    topic_id = app.state.deps.store.create("Synthetic progress API")["id"]
    return app, client, backend, topic_id


def _url(topic_id):
    return f"/api/topics/{topic_id}/progress"


def test_get_put_and_clear_progress_use_exact_record_without_model_call(tmp_path):
    app, client, backend, topic_id = _client(tmp_path)
    url = _url(topic_id)
    topic_path = app.state.deps.store.topic(topic_id)

    initial = client.get(url)
    assert initial.status_code == 200
    assert initial.json() == {"version": 1, "revision": 0, "updated_at": None, "progress": ""}
    assert not (topic_path / "progress.md").exists()
    assert not (topic_path / "progress.json").exists()

    body = "# Current understanding\n\n- Comfortable with variables\n"
    saved = client.put(url, json={"expected_revision": 0, "progress": body})
    assert saved.status_code == 200
    assert saved.json()["progress"] == body
    assert set(saved.json()) == {"version", "revision", "updated_at", "progress"}
    assert (topic_path / "progress.md").read_text(encoding="utf-8") == body
    assert read_json(topic_path / "progress.json") == saved.json()

    unchanged = client.put(url, json={"expected_revision": 1, "progress": body})
    assert unchanged.json() == saved.json()
    cleared = client.put(url, json={"expected_revision": 1, "progress": ""})
    assert cleared.status_code == 200
    assert cleared.json()["revision"] == 2
    assert cleared.json()["progress"] == ""
    assert (topic_path / "progress.md").read_bytes() == b""
    assert backend.calls == []


def test_put_reconciles_external_markdown_before_compare_and_swap(tmp_path):
    app, client, _backend, topic_id = _client(tmp_path)
    url = _url(topic_id)
    first_response = client.put(url, json={"expected_revision": 0, "progress": "first"})
    assert first_response.status_code == 200
    first = first_response.json()
    markdown = app.state.deps.store.topic(topic_id) / "progress.md"
    markdown.write_text("external edit", encoding="utf-8")

    stale = client.put(url, json={"expected_revision": first["revision"], "progress": "stale editor"})

    assert stale.status_code == 409
    assert "refresh" in stale.json()["detail"].lower()
    assert markdown.read_text(encoding="utf-8") == "external edit"
    current = client.get(url).json()
    assert current["progress"] == "external edit"
    assert current["revision"] == first["revision"] + 1


def test_missing_and_archived_topics_return_not_found(tmp_path):
    app, client, _backend, topic_id = _client(tmp_path)

    assert client.get(_url("missing-topic")).status_code == 404
    assert client.put(_url("missing-topic"), json={"expected_revision": 0, "progress": "x"}).status_code == 404
    assert client.delete(f"/api/topics/{topic_id}").status_code == 200
    assert client.get(_url(topic_id)).status_code == 404
    assert client.put(_url(topic_id), json={"expected_revision": 0, "progress": "x"}).status_code == 404
    assert app.state.deps.model_backend.calls == []


def test_put_rejects_busy_topic_but_get_does_not_take_topic_lease(tmp_path):
    app, client, _backend, topic_id = _client(tmp_path)
    lock = asyncio.Lock()
    asyncio.run(lock.acquire())
    app.state.deps.locks[topic_id] = lock

    assert client.get(_url(topic_id)).status_code == 200
    busy = client.put(_url(topic_id), json={"expected_revision": 0, "progress": "busy"})
    assert busy.status_code == 409
    assert client.get(_url(topic_id)).json()["revision"] == 0


def test_markdown_read_io_failure_returns_safe_actionable_error(tmp_path, monkeypatch):
    _app, client, _backend, topic_id = _client(tmp_path, safe_errors=True)

    def fail_read(*_args, **_kwargs):
        raise OSError("SYNTHETIC_PRIVATE_PATH")

    monkeypatch.setattr("lab.topic_progress_store.read_bytes", fail_read)
    response = client.get(_url(topic_id))

    assert response.status_code == 500
    assert "SYNTHETIC_PRIVATE_PATH" not in response.text
    assert "Markdown" in response.json()["detail"]


def test_projection_write_failure_returns_safe_error_after_source_commit(tmp_path, monkeypatch):
    app, client, _backend, topic_id = _client(tmp_path, safe_errors=True)

    def fail_write(*_args, **_kwargs):
        raise OSError("SYNTHETIC_PRIVATE_PATH")

    monkeypatch.setattr("lab.topic_progress_store.write_json", fail_write)
    response = client.put(_url(topic_id), json={"expected_revision": 0, "progress": "saved source"})

    assert response.status_code == 500
    assert "SYNTHETIC_PRIVATE_PATH" not in response.text
    assert "Refresh" in response.json()["detail"]
    assert (app.state.deps.store.topic(topic_id) / "progress.md").read_text(encoding="utf-8") == "saved source"


@pytest.mark.parametrize(
    "payload",
    [
        {"expected_revision": True, "progress": "invalid bool revision"},
        {"expected_revision": 0, "progress": "x", "next": "unexpected"},
        {"expected_revision": 0, "progress": "é" * 8193},
    ],
)
def test_put_rejects_malformed_or_oversized_payloads_without_writing(tmp_path, payload):
    app, client, _backend, topic_id = _client(tmp_path)

    response = client.put(_url(topic_id), json=payload)

    assert response.status_code in {400, 413, 422}
    topic_path = app.state.deps.store.topic(topic_id)
    assert not (topic_path / "progress.md").exists()
    assert not (topic_path / "progress.json").exists()
