from __future__ import annotations

import asyncio
import json

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from lab.storage import Store
from lab.web.app import create_app
from lab.web.topic_progress import ProgressDraftInput, router as progress_router


class DraftModel:
    def __init__(
        self,
        *,
        block: bool = False,
        response: str | None = None,
        terminal: str = "done",
        close_error: bool = False,
    ):
        self.calls: list[dict[str, object]] = []
        self.requested = asyncio.Event()
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.block = block
        self.response = (
            response if response is not None else json.dumps({"progress": "# Python\n\nComfortable with variables."})
        )
        self.terminal = terminal
        self.close_error = close_error
        self.closed = False

    async def list_models(self):
        return {"models": [{"name": "local-model"}]}

    async def embed_texts(self, *_args, **_kwargs):
        raise AssertionError("A topic progress draft must not retrieve or embed documents.")

    def stream_chat(
        self, messages, model, think, context_limit, context_metadata=None, *, generation_lock, response_schema=None
    ):
        self.calls.append(
            {
                "messages": messages,
                "model": model,
                "think": think,
                "context_limit": context_limit,
                "context_metadata": context_metadata,
                "generation_lock": generation_lock,
                "response_schema": response_schema,
            }
        )
        self.requested.set()

        async def events():
            try:
                async with generation_lock:
                    self.entered.set()
                    if self.block:
                        await self.release.wait()
                    yield {"type": "token", "text": self.response}
                    if self.terminal == "error":
                        yield {"type": "error", "message": "SYNTHETIC_PRIVATE_PROVIDER_FAILURE"}
                    elif self.terminal == "raise":
                        raise OSError("SYNTHETIC_PRIVATE_PROVIDER_FAILURE")
                    elif self.terminal == "done":
                        yield {"type": "done", "model": model, "context": {"used": 128, "limit": context_limit}}
            finally:
                self.closed = True
                if self.close_error:
                    raise OSError("SYNTHETIC_PRIVATE_CLOSE_FAILURE")

        return events()


def _app(tmp_path, *, model: DraftModel | None = None):
    policy = tmp_path / "runtime-policy.md"
    policy.write_text("Synthetic complete runtime policy.", encoding="utf-8")
    backend = model or DraftModel()
    app = create_app(
        tmp_path / "Learning",
        tmp_path / "settings.json",
        model_backend=backend,
        runtime_policy_path=policy,
        profile_root=tmp_path / "Profile",
    )
    client = TestClient(app)
    store: Store = app.state.deps.store
    topic_id = store.create("Synthetic topic progress")["id"]
    return app, client, store, topic_id, backend


def _draft_url(topic_id: str) -> str:
    return f"/api/topics/{topic_id}/progress/draft"


def _seed_messages(store: Store, topic_id: str, conversation_id: str = "default") -> None:
    store.save_session(
        topic_id,
        {
            "messages": [
                {"role": "user", "content": "PRIVATE OUTSIDE RANGE"},
                {"role": "assistant", "content": "PRIVATE OLD ANSWER"},
                {"role": "user", "content": "Explain variables simply."},
                {"role": "assistant", "content": "A variable names a value."},
                {"role": "user", "content": "I am confused about reassignment."},
            ]
        },
        conversation_id,
    )


def test_draft_uses_only_selected_saved_range_and_never_saves_progress_or_chat(tmp_path):
    app, client, store, topic_id, model = _app(tmp_path)
    _seed_messages(store, topic_id)
    other_conversation = store.create_conversation(topic_id, "Other chat")
    store.save_session(
        topic_id,
        {"messages": [{"role": "user", "content": "PRIVATE OTHER CONVERSATION"}]},
        other_conversation["id"],
    )
    store.topic(topic_id).joinpath("progress.md").write_text("Existing learner note.", encoding="utf-8")
    original_session = store.session(topic_id)

    response = client.post(
        _draft_url(topic_id),
        json={
            "conversation_id": "default",
            "expected_revision": 1,
            "start_index": 2,
            "end_index": 5,
            "model": "local-model",
            "context_limit": 8192,
            "think": "low",
        },
    )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "revision": 1,
        "progress": "# Python\n\nComfortable with variables.",
        "start_index": 2,
        "end_index": 5,
    }
    assert len(model.calls) == 1
    call = model.calls[0]
    assert call["model"] == "local-model"
    assert call["think"] == "low"
    assert call["generation_lock"] is app.state.deps.model_generation_lock
    assert call["response_schema"] == {
        "type": "object",
        "properties": {"progress": {"type": "string"}},
        "required": ["progress"],
        "additionalProperties": False,
    }
    prompt = json.dumps(call["messages"], ensure_ascii=False)
    assert "Synthetic complete runtime policy." in prompt
    assert f"Learning/{topic_id}/" in prompt
    assert "Existing learner note." in prompt
    assert "Explain variables simply." in prompt
    assert "I am confused about reassignment." in prompt
    assert "PRIVATE OUTSIDE RANGE" not in prompt
    assert "PRIVATE OLD ANSWER" not in prompt
    assert "PRIVATE OTHER CONVERSATION" not in prompt
    current_progress = client.get(f"/api/topics/{topic_id}/progress").json()
    assert current_progress["revision"] == 1
    assert current_progress["progress"] == "Existing learner note."
    assert store.session(topic_id) == original_session


@pytest.mark.anyio
async def test_disconnect_cancels_owned_draft_and_releases_generation_and_topic_locks(tmp_path):
    model = DraftModel(block=True)
    app, _client, store, topic_id, _ = _app(tmp_path, model=model)
    _seed_messages(store, topic_id)
    disconnected = asyncio.Event()

    async def receive():
        await disconnected.wait()
        return {"type": "http.disconnect"}

    request = Request(
        {"type": "http", "method": "POST", "path": _draft_url(topic_id), "headers": [], "query_string": b""},
        receive,
    )
    endpoint = progress_router(app.state.deps).routes[-1].endpoint
    body = ProgressDraftInput(
        conversation_id="default",
        expected_revision=0,
        start_index=2,
        end_index=4,
        model="local-model",
        context_limit=8192,
        think=None,
    )
    request_task = asyncio.create_task(endpoint(topic_id, body, request))
    await asyncio.wait_for(model.requested.wait(), timeout=1)
    await asyncio.wait_for(model.entered.wait(), timeout=1)
    disconnected.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(request_task, timeout=1)

    assert not app.state.deps.model_generation_lock.locked()
    assert not app.state.deps.locks[topic_id].locked()
    assert not store.file_path(topic_id, "progress.md").exists()
    assert store.session(topic_id)["messages"][-1]["content"] == "I am confused about reassignment."
    assert model.closed


@pytest.mark.parametrize(
    ("response", "terminal", "expected_status", "detail_fragment"),
    [
        ('{"progress":"one","progress":"two"}', "done", 400, "valid progress draft"),
        ('{"progress":"one","extra":true}', "done", 400, "unsupported progress draft"),
        ("not JSON", "done", 400, "valid progress draft"),
        (json.dumps({"progress": "x" * 16_385}), "done", 413, "16 KiB"),
        (json.dumps({"progress": "valid-looking but no done"}), "eof", 400, "stream ended before"),
        (json.dumps({"progress": "partial"}), "error", 400, "could not complete"),
        (json.dumps({"progress": "partial"}), "raise", 400, "could not complete"),
    ],
)
def test_draft_rejects_bad_structured_output_or_incomplete_provider_stream(
    tmp_path, response, terminal, expected_status, detail_fragment
):
    model = DraftModel(response=response, terminal=terminal)
    app, client, store, topic_id, _ = _app(tmp_path, model=model)
    _seed_messages(store, topic_id)

    result = client.post(
        _draft_url(topic_id),
        json={
            "conversation_id": "default",
            "expected_revision": 0,
            "start_index": 2,
            "end_index": 4,
            "model": "local-model",
            "context_limit": 8192,
        },
    )

    assert result.status_code == expected_status
    assert detail_fragment in result.json()["detail"]
    assert "SYNTHETIC_PRIVATE_PROVIDER_FAILURE" not in result.text
    assert model.closed
    assert not app.state.deps.model_generation_lock.locked()
    assert not app.state.deps.locks[topic_id].locked()
    assert not store.file_path(topic_id, "progress.md").exists()


def test_draft_close_failure_after_provider_done_is_not_reported_as_success(tmp_path):
    model = DraftModel(close_error=True)
    app, client, _store, topic_id, _ = _app(tmp_path, model=model)
    _seed_messages(app.state.deps.store, topic_id)

    result = client.post(
        _draft_url(topic_id),
        json={
            "conversation_id": "default",
            "expected_revision": 0,
            "start_index": 2,
            "end_index": 4,
            "model": "local-model",
            "context_limit": 8192,
        },
    )

    assert result.status_code == 400
    assert "could not be closed" in result.json()["detail"]
    assert "SYNTHETIC_PRIVATE_CLOSE_FAILURE" not in result.text
    assert model.closed
    assert not app.state.deps.model_generation_lock.locked()
    assert not app.state.deps.locks[topic_id].locked()


@pytest.mark.parametrize(
    ("start_index", "end_index", "incomplete"),
    [(4, 4, False), (2, 8, False), (1, 2, True)],
)
def test_draft_rejects_invalid_or_incomplete_saved_range_before_model_call(
    tmp_path, start_index, end_index, incomplete
):
    app, client, store, topic_id, model = _app(tmp_path)
    _seed_messages(store, topic_id)
    if incomplete:
        session = store.session(topic_id)
        session["messages"][1]["incomplete"] = True
        store.save_session(topic_id, session)

    result = client.post(
        _draft_url(topic_id),
        json={
            "conversation_id": "default",
            "expected_revision": 0,
            "start_index": start_index,
            "end_index": end_index,
            "model": "local-model",
            "context_limit": 8192,
        },
    )

    assert result.status_code == 400
    assert model.calls == []
    assert not app.state.deps.model_generation_lock.locked()
    assert not app.state.deps.locks[topic_id].locked()


def test_draft_rejects_user_turn_whose_assistant_reply_is_incomplete_even_when_reply_is_outside_range(tmp_path):
    app, client, store, topic_id, model = _app(tmp_path)
    _seed_messages(store, topic_id)
    session = store.session(topic_id)
    session["messages"][3]["incomplete"] = True
    store.save_session(topic_id, session)

    result = client.post(
        _draft_url(topic_id),
        json={
            "conversation_id": "default",
            "expected_revision": 0,
            "start_index": 2,
            "end_index": 3,
            "model": "local-model",
            "context_limit": 8192,
        },
    )

    assert result.status_code == 400
    assert "incomplete assistant reply" in result.json()["detail"]
    assert model.calls == []
    assert not app.state.deps.locks[topic_id].locked()


def test_draft_refuses_to_trim_selected_history_that_does_not_fit(tmp_path):
    app, client, store, topic_id, model = _app(tmp_path)
    _seed_messages(store, topic_id)
    session = store.session(topic_id)
    session["messages"][2]["content"] = "selected complete message " * 200
    store.save_session(topic_id, session)

    result = client.post(
        _draft_url(topic_id),
        json={
            "conversation_id": "default",
            "expected_revision": 0,
            "start_index": 2,
            "end_index": 4,
            "model": "local-model",
            "context_limit": 1024,
        },
    )

    assert result.status_code == 422
    assert "do not fit" in result.json()["detail"]
    assert model.calls == []


def test_draft_rejects_stale_progress_before_model_call(tmp_path):
    app, client, store, topic_id, model = _app(tmp_path)
    _seed_messages(store, topic_id)
    response = client.put(f"/api/topics/{topic_id}/progress", json={"expected_revision": 0, "progress": "latest"})
    assert response.status_code == 200

    result = client.post(
        _draft_url(topic_id),
        json={
            "conversation_id": "default",
            "expected_revision": 0,
            "start_index": 2,
            "end_index": 4,
            "model": "local-model",
            "context_limit": 8192,
        },
    )

    assert result.status_code == 409
    assert "changed" in result.json()["detail"]
    assert model.calls == []


@pytest.mark.parametrize(
    "payload_changes",
    [
        {"expected_revision": True},
        {"extra": "not part of the contract"},
        {"context_limit": 100},
    ],
)
def test_draft_rejects_invalid_wire_values_before_model_call(tmp_path, payload_changes):
    app, client, store, topic_id, model = _app(tmp_path)
    _seed_messages(store, topic_id)
    payload = {
        "conversation_id": "default",
        "expected_revision": 0,
        "start_index": 2,
        "end_index": 4,
        "model": "local-model",
        "context_limit": 8192,
    }
    payload.update(payload_changes)

    result = client.post(_draft_url(topic_id), json=payload)

    assert result.status_code == 422
    assert model.calls == []
    assert not store.file_path(topic_id, "progress.md").exists()
