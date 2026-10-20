from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from lab.storage import Store
from lab.web.app import create_app


class DraftModel:
    def __init__(self, *, block: bool = False):
        self.calls: list[dict[str, object]] = []
        self.requested = asyncio.Event()
        self.release = asyncio.Event()
        self.block = block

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
            async with generation_lock:
                if self.block:
                    await self.release.wait()
                yield {"type": "token", "text": '{"progress":"# Python\n\nComfortable with variables."}'}
                yield {"type": "done", "model": model, "context": {"used": 128, "limit": context_limit}}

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

    assert response.status_code == 200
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
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        request = asyncio.create_task(
            client.post(
                _draft_url(topic_id),
                json={
                    "conversation_id": "default",
                    "expected_revision": 0,
                    "start_index": 2,
                    "end_index": 4,
                    "model": "local-model",
                    "context_limit": 8192,
                    "think": None,
                },
            )
        )
        await asyncio.wait_for(model.requested.wait(), timeout=1)
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request

    assert not app.state.deps.model_generation_lock.locked()
    assert not app.state.deps.locks[topic_id].locked()
    assert not store.file_path(topic_id, "progress.md").exists()
    assert store.session(topic_id)["messages"][-1]["content"] == "I am confused about reassignment."
