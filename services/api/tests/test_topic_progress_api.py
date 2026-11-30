from __future__ import annotations

import asyncio
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from lab.errors import Conflict
from lab.storage import read_json
from lab.web.app import create_app
from lab.web.topic_progress import ProgressInput, router as progress_router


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


@pytest.mark.anyio
async def test_put_rejects_busy_topic_but_get_does_not_take_topic_lease(tmp_path):
    app, _client_unused, _backend, topic_id = _client(tmp_path)
    lock = asyncio.Lock()
    await lock.acquire()
    app.state.deps.locks[topic_id] = lock
    routes = {
        (route.path, next(iter(route.methods))): route.endpoint for route in progress_router(app.state.deps).routes
    }
    read = routes[("/api/topics/{topic}/progress", "GET")]
    save = routes[("/api/topics/{topic}/progress", "PUT")]

    assert read(topic_id)["revision"] == 0
    with pytest.raises(Conflict, match="busy"):
        await asyncio.wait_for(save(topic_id, ProgressInput(expected_revision=0, progress="busy")), timeout=1)
    assert read(topic_id)["revision"] == 0
    assert not (app.state.deps.store.topic(topic_id) / "progress.md").exists()

    (app.state.deps.store.topic(topic_id) / "progress.md").write_text("external during chat", encoding="utf-8")
    synchronized = read(topic_id)
    assert synchronized["progress"] == "external during chat"
    assert synchronized["revision"] == 1
    assert lock.locked()
    lock.release()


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
    assert response.json() == {
        "detail": "Progress Markdown was saved but its JSON projection could not be updated. "
        "Refresh the progress note to repair the projection."
    }
    assert (app.state.deps.store.topic(topic_id) / "progress.md").read_text(encoding="utf-8") == "saved source"
    assert not (app.state.deps.store.topic(topic_id) / "progress.json").exists()

    monkeypatch.undo()
    repaired = client.get(_url(topic_id))
    assert repaired.status_code == 200
    assert repaired.json()["progress"] == "saved source"
    assert repaired.json()["revision"] == 2
    assert read_json(app.state.deps.store.topic(topic_id) / "progress.json") == repaired.json()
    stale = client.put(_url(topic_id), json={"expected_revision": 1, "progress": "editor saw revision one"})
    assert stale.status_code == 409


@pytest.mark.parametrize(
    ("payload", "status"),
    [
        ({"expected_revision": True, "progress": "invalid bool revision"}, 422),
        ({"expected_revision": 0, "progress": "x", "next": "unexpected"}, 422),
        ({"expected_revision": "0", "progress": "string revision"}, 422),
        ({"expected_revision": 0.0, "progress": "float revision"}, 422),
        ({"expected_revision": -1, "progress": "negative revision"}, 422),
        ({"expected_revision": None, "progress": "null revision"}, 422),
        ({"progress": "missing revision"}, 422),
        ({"expected_revision": 0}, 422),
        ({"expected_revision": 0, "progress": None}, 422),
        ({"expected_revision": 0, "progress": 7}, 422),
        ({"expected_revision": 0, "progress": ["list"]}, 422),
        ([], 422),
        ({"expected_revision": 0, "progress": "é" * 8193}, 413),
        ({"expected_revision": 0, "progress": "a" * 16_385}, 413),
    ],
)
def test_put_rejects_malformed_or_oversized_payloads_without_writing(tmp_path, payload, status):
    app, client, _backend, topic_id = _client(tmp_path)

    response = client.put(_url(topic_id), json=payload)

    assert response.status_code == status, response.text
    if status == 413:
        assert response.json() == {"detail": "Topic progress exceeds the 16 KiB storage limit."}
    topic_path = app.state.deps.store.topic(topic_id)
    assert not (topic_path / "progress.md").exists()
    assert not (topic_path / "progress.json").exists()


@pytest.mark.parametrize("progress", ["a" * 16_384, "é" * 8_192, "🙂" * 4_096])
def test_put_accepts_exactly_sixteen_kib_of_utf8_verbatim(tmp_path, progress):
    app, client, _backend, topic_id = _client(tmp_path)

    response = client.put(_url(topic_id), json={"expected_revision": 0, "progress": progress})

    assert response.status_code == 200, response.text
    assert response.json()["progress"] == progress
    markdown = app.state.deps.store.topic(topic_id) / "progress.md"
    assert markdown.read_bytes() == progress.encode("utf-8")
    assert len(markdown.read_bytes()) == 16_384


def test_put_refuses_lone_surrogate_text_instead_of_cutting_it(tmp_path):
    app, client, _backend, topic_id = _client(tmp_path)

    response = client.put(
        _url(topic_id),
        content=b'{"expected_revision":0,"progress":"before \\ud800 after"}',
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 400
    assert response.json() == {"detail": "Progress must contain valid Unicode text."}
    assert not (app.state.deps.store.topic(topic_id) / "progress.md").exists()


def test_get_and_put_return_an_aware_timestamp_and_exact_keys(tmp_path):
    _app, client, _backend, topic_id = _client(tmp_path)

    saved = client.put(_url(topic_id), json={"expected_revision": 0, "progress": "note"}).json()
    current = client.get(_url(topic_id)).json()

    assert current == saved
    assert list(current) == ["version", "revision", "updated_at", "progress"]
    assert current["version"] == 1
    assert current["revision"] == 1
    assert datetime.fromisoformat(current["updated_at"]).utcoffset() is not None


def test_stale_put_returns_conflict_detail_and_keeps_saved_files(tmp_path):
    app, client, _backend, topic_id = _client(tmp_path)
    client.put(_url(topic_id), json={"expected_revision": 0, "progress": "one"}).raise_for_status()
    client.put(_url(topic_id), json={"expected_revision": 1, "progress": "two"}).raise_for_status()
    topic_path = app.state.deps.store.topic(topic_id)
    before = (topic_path / "progress.md").read_bytes(), (topic_path / "progress.json").read_bytes()

    stale = client.put(_url(topic_id), json={"expected_revision": 1, "progress": "two"})
    ahead = client.put(_url(topic_id), json={"expected_revision": 9, "progress": "future"})

    assert stale.status_code == 409
    assert stale.json() == {"detail": "Topic progress changed; refresh it before saving your edit."}
    assert ahead.status_code == 409
    assert ((topic_path / "progress.md").read_bytes(), (topic_path / "progress.json").read_bytes()) == before


def test_unsafe_topic_id_is_refused_for_get_and_put(tmp_path):
    _app, client, backend, _topic_id = _client(tmp_path)

    for response in (
        client.get(_url("Bad_ID")),
        client.put(_url("Bad_ID"), json={"expected_revision": 0, "progress": "x"}),
    ):
        assert response.status_code == 400
        assert "Invalid ID" in response.json()["detail"]
    assert client.get("/api/topics/..%2Fescape/progress").status_code == 404
    assert backend.calls == []


@pytest.mark.parametrize(
    ("name", "content", "detail_fragment"),
    [
        ("progress.json", b"{broken", "Invalid saved data in progress.json"),
        ("progress.json", b"[]", "unsupported or malformed"),
        (
            "progress.json",
            b'{"version":1,"revision":1,"updated_at":"2026-10-20T12:00:00","progress":"saved"}',
            "timezone",
        ),
        ("progress.md", b"\xff\xfe", "not valid UTF-8"),
        (".topic-progress.lock", b"x\n", "revision history is malformed"),
    ],
)
def test_corrupt_saved_progress_returns_500_detail_for_get_and_put_without_repair(
    tmp_path, name, content, detail_fragment
):
    app, client, _backend, topic_id = _client(tmp_path, safe_errors=True)
    client.put(_url(topic_id), json={"expected_revision": 0, "progress": "saved"}).raise_for_status()
    topic_path = app.state.deps.store.topic(topic_id)
    (topic_path / name).write_bytes(content)
    snapshot = {
        path.name: path.read_bytes() for path in topic_path.iterdir() if path.name.startswith(("progress", "."))
    }

    for response in (
        client.get(_url(topic_id)),
        client.put(_url(topic_id), json={"expected_revision": 1, "progress": "replacement"}),
    ):
        assert response.status_code == 500
        assert detail_fragment in response.json()["detail"]
    assert {
        path.name: path.read_bytes() for path in topic_path.iterdir() if path.name.startswith(("progress", "."))
    } == snapshot
