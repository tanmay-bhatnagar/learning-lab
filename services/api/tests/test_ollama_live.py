"""Live Ollama smoke on an isolated temp root; opt in with LEARNING_LAB_LIVE_OLLAMA=1."""

from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from lab.web.app import create_app

LIVE_MODEL = "qwen3.5:4b-q8_0"


def _installed_models() -> set[str] | None:
    try:
        response = httpx.get("http://localhost:11434/api/tags", timeout=2)
        response.raise_for_status()
        return {item.get("name") or item.get("model") for item in response.json().get("models", [])}
    except (httpx.HTTPError, ValueError):
        return None


@pytest.mark.live_ollama
def test_live_chat_stream_on_isolated_root(tmp_path):
    if LIVE_MODEL not in (_installed_models() or set()):
        pytest.skip(f"Ollama or {LIVE_MODEL} unavailable")
    root = tmp_path / "Learning"
    state = tmp_path / "state"
    state.mkdir()
    settings = state / "settings.json"
    settings.write_text(json.dumps({"model": LIVE_MODEL, "embedding_model": "nomic-embed-text"}))
    app = create_app(root, settings)
    topic = app.state.deps.store.create("Live smoke")["id"]

    client = TestClient(app)
    response = client.post(
        f"/api/topics/{topic}/chat",
        json={"message": "Reply with exactly: pong", "model": LIVE_MODEL, "think": False},
    )
    assert response.status_code == 200
    events = [json.loads(line) for line in response.text.splitlines() if line.strip()]
    assert events[-1]["type"] == "done"
    saved = client.get(f"/api/topics/{topic}/messages").json()
    assert saved["messages"][-1]["role"] == "assistant"
    assert "pong" in saved["messages"][-1]["content"].lower()
