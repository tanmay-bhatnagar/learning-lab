"""Shared synthetic fixtures for ordinary chat HTTP, NDJSON, disconnect and trace contract tests."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from starlette.requests import ClientDisconnect

from lab.web.app import create_app

TERMINAL_TYPES = frozenset({"done", "error"})
STREAM_TYPES = frozenset({"thinking", "token"})
GENERATION_FAILED_MESSAGE = "Chat failed ({}). Check the local model service and retry; your message is saved."
PREMATURE_EOF_MESSAGE = (
    "Model stream ended before completion. Partial output was saved; retry when the local model service is ready."
)


def chat_body(message: str = "Explain", **updates: object) -> dict[str, object]:
    return {"message": message, "file_ids": [], "model": "fake", **updates}


def chat_url(topic: str, conversation: str = "default") -> str:
    if conversation == "default":
        return f"/api/topics/{topic}/chat"
    return f"/api/topics/{topic}/conversations/{conversation}/chat"


def messages_url(topic: str, conversation: str = "default") -> str:
    if conversation == "default":
        return f"/api/topics/{topic}/messages"
    return f"/api/topics/{topic}/conversations/{conversation}/messages"


def ndjson(text: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def concat(events: Iterable[dict[str, Any]], kind: str) -> str:
    return "".join(event["text"] for event in events if event["type"] == kind)


def done_event(model: str | None = "fake", **context: object) -> dict[str, object]:
    event: dict[str, object] = {
        "type": "done",
        "context": {"used": 42, "limit": 32768, "estimated": True, **context},
    }
    if model is not None:
        event["model"] = model
    return event


class ScriptedModel:
    """Production-signature model gateway that replays one provider event script per call.

    ``hold_after`` pauses the provider after that many events until ``release`` is
    set or the stream is closed; ``raise_after`` raises once the script is exhausted;
    ``close_error`` raises from the provider's ``finally`` block when it is closed.
    """

    def __init__(
        self,
        events: list[dict[str, object]] | None = None,
        *,
        raise_after: BaseException | None = None,
        close_error: BaseException | None = None,
        hold_after: int | None = None,
        vision: bool = False,
    ) -> None:
        self.events = list(events if events is not None else [{"type": "token", "text": "answer"}, done_event()])
        self.raise_after = raise_after
        self.close_error = close_error
        self.hold_after = hold_after
        self.vision = vision
        self.calls: list[dict[str, Any]] = []
        self.opened = 0
        self.closed = 0
        self.held = asyncio.Event()
        self.release = asyncio.Event()

    async def list_models(self) -> dict[str, object]:
        return {"models": [{"id": "fake", "vision": self.vision}]}

    async def embed_texts(self, texts: list[str], model: str, *, generation_lock: asyncio.Lock) -> list[list[float]]:
        async with generation_lock:
            return [[0.1, 0.2, 0.3] for _ in texts]

    def stream_chat(
        self,
        messages: list[dict],
        model: str,
        think: bool | str | None,
        context_limit: int,
        context_metadata: dict | None = None,
        *,
        generation_lock: asyncio.Lock,
    ) -> AsyncIterator[dict]:
        self.calls.append(
            {
                "messages": messages,
                "model": model,
                "think": think,
                "context_limit": context_limit,
                "context_metadata": context_metadata,
            }
        )

        async def stream() -> AsyncIterator[dict]:
            async with generation_lock:
                self.opened += 1
                try:
                    for index, event in enumerate(self.events):
                        if self.hold_after is not None and index == self.hold_after:
                            self.held.set()
                            await self.release.wait()
                        yield dict(event)
                    if self.hold_after is not None and self.hold_after >= len(self.events):
                        self.held.set()
                        await self.release.wait()
                    if self.raise_after is not None:
                        raise self.raise_after
                finally:
                    self.closed += 1
                    if self.close_error is not None:
                        raise self.close_error

        return stream()


def make_app(tmp_path: Path, model: object | None = None, **kwargs: Any):
    return create_app(
        tmp_path / "Learning",
        tmp_path / "state" / "settings.json",
        model_backend=model if model is not None else ScriptedModel(),
        profile_root=tmp_path / "Profile",
        **kwargs,
    )


def make_client(tmp_path: Path, model: object | None = None, **kwargs: Any) -> TestClient:
    return TestClient(make_app(tmp_path, model, **kwargs), raise_server_exceptions=False)


def new_topic(client: TestClient, name: str = "Synthetic chat") -> str:
    response = client.post("/api/topics", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def new_conversation(client: TestClient, topic: str, title: str = "Named") -> str:
    response = client.post(f"/api/topics/{topic}/conversations", json={"title": title})
    assert response.status_code == 200, response.text
    return response.json()["id"]


def synthetic_hit(record: dict[str, Any], index: int, text: str) -> dict[str, Any]:
    return {
        "chunk_id": f"{record['id']}:text:{index:06d}",
        "file_id": record["id"],
        "file_name": record["name"],
        "chunk_index": index,
        "text": text,
        "headings": ["Synthetic"],
        "pages": [index + 1],
        "bboxes": [],
        "asset_ids": [],
        "content_hash": hashlib.sha256(text.encode()).hexdigest(),
        "trace": {"fusion": {"rank": index + 1, "score": 1.0 / (index + 1)}},
    }


def indexed_client(tmp_path: Path, model: object, retriever: Callable[..., Any]) -> tuple[TestClient, str, str]:
    """Return a client, topic and one indexed PDF whose chat retrieval is served by ``retriever``."""
    from tests.test_evidence_chat import _structured_parser

    client = make_client(tmp_path, model, retriever=retriever, structured_parser=_structured_parser)
    topic = new_topic(client)
    uploaded = client.post(
        f"/api/topics/{topic}/files",
        files={"file": ("paper.pdf", b"%PDF-1.7\nsynthetic evidence", "application/pdf")},
        data={"parser": "docling"},
    )
    assert uploaded.json()["index_status"] == "ready", uploaded.text
    return client, topic, uploaded.json()["id"]


def traces(client: TestClient, topic: str, **params: object) -> list[dict[str, Any]]:
    response = client.get(f"/api/topics/{topic}/query-traces", params=params)
    assert response.status_code == 200, response.text
    return response.json()["traces"]


def trace_store_bytes(topic_path: Path) -> bytes:
    """Return every byte the trace database and its journals currently hold on disk."""
    chunks = []
    for suffix in ("", "-journal", "-wal", "-shm"):
        path = topic_path / f"query_traces.sqlite{suffix}"
        if path.exists():
            chunks.append(path.read_bytes())
    return b"".join(chunks)


def chat_scope(path: str, body: bytes, spec_version: str = "2.4") -> dict[str, object]:
    return {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": spec_version},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [
            (b"host", b"testserver"),
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode()),
        ],
        "client": ("127.0.0.1", 50000),
        "server": ("testserver", 80),
    }


Receive = Callable[[], Awaitable[dict[str, object]]]
Send = Callable[[dict[str, object]], Awaitable[None]]


async def run_asgi(app: Any, path: str, body: bytes, *, receive: Receive, send: Send, spec_version: str) -> None:
    """Drive one raw ASGI request, swallowing only the disconnect error the transport would see."""
    try:
        await asyncio.wait_for(app(chat_scope(path, body, spec_version), receive, send), timeout=5)
    except TimeoutError:
        raise AssertionError("the ASGI request did not finish within 5 seconds") from None
    except (OSError, ClientDisconnect):
        pass


def without_http_middleware(app: Any) -> Any:
    app.user_middleware = [item for item in app.user_middleware if item.cls.__name__ != "BaseHTTPMiddleware"]
    app.middleware_stack = None
    return app
