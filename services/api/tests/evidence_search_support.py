"""Synthetic HTTP fixtures for opt-in answer-or-search (``extra_search``) chat tests.

The gateway and retriever implement the production call signatures. The retriever
returns rows read from the topic's real retrieval index, so hashes, pages and
identities match what the production evidence assembly validates.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from lab.index import TopicIndex
from lab.storage import write_json, write_text
from lab.web.app import create_app

MODEL = "local"
DEFAULT_TEXT = "Calibration\nThe calibration value is exactly 42."
PLANNER_THINKING = "PLANNER-THINKING-CANARY-5521"
QUERY_CANARY = "QUERY-CANARY-8812 appendix comparison"
PROVIDER_CANARY = "PROVIDER-DETAIL-CANARY-3307"

EVIDENCE_SEARCH_FIELDS = frozenset(
    {
        "schema_version",
        "requested",
        "action",
        "outcome",
        "generation_count",
        "lookup_count",
        "initial_available_chunk_ids",
        "initial_chunk_ids",
        "returned_chunk_ids",
        "new_chunk_ids",
        "retained_new_chunk_ids",
        "final_chunk_ids",
        "declared_source_labels",
        "search_mode",
        "search_warning",
        "warning",
    }
)
CHUNK_ID_FIELDS = (
    "initial_available_chunk_ids",
    "initial_chunk_ids",
    "returned_chunk_ids",
    "new_chunk_ids",
    "retained_new_chunk_ids",
    "final_chunk_ids",
)


class Raise:
    """Script step that makes the provider iterator raise instead of yielding."""

    def __init__(self, error: BaseException):
        self.error = error


def token(text: str) -> dict[str, object]:
    return {"type": "token", "text": text}


def thinking(text: str) -> dict[str, object]:
    return {"type": "thinking", "text": text}


def done(used: int = 77, model: str = MODEL) -> dict[str, object]:
    return {"type": "done", "model": model, "context": {"used": used, "estimated": False}}


def answer_action(text: str, labels: Sequence[str] = ()) -> str:
    return json.dumps({"action": "answer", "answer": text, "source_labels": list(labels), "query": ""})


def search_action(query: str = QUERY_CANARY) -> str:
    return json.dumps({"action": "search_selected", "answer": "", "source_labels": [], "query": query})


def decision(action_text: str) -> list[object]:
    return [thinking(PLANNER_THINKING), token(action_text), done(used=55)]


def final(text: str = "Final grounded answer.", *, reasoning: str | None = None) -> list[object]:
    events: list[object] = [thinking(reasoning)] if reasoning else []
    return [*events, token(text), done(used=99)]


@dataclass
class GatewayCall:
    messages: list[dict[str, Any]]
    model: str
    think: bool | str | None
    context_limit: int
    context_metadata: dict[str, Any] | None
    response_schema: dict[str, Any] | None
    closed: bool = False


class ScriptedGateway:
    """ModelGateway double: schema calls consume ``decisions``, prose calls consume ``finals``.

    A script is a list of events and ``Raise`` steps, or a callable returning one
    (called with the call index, so a test can mutate stores mid-generation).
    ``factory_errors`` maps a zero-based call index to an exception raised by
    ``stream_chat`` itself, before any iterator exists.
    """

    def __init__(
        self,
        decisions: Iterable[object] = (),
        finals: Iterable[object] = (),
        *,
        vision: bool = False,
        factory_errors: dict[int, BaseException] | None = None,
    ):
        self.decisions = list(decisions)
        self.finals = list(finals)
        self.vision = vision
        self.factory_errors = dict(factory_errors or {})
        self.calls: list[GatewayCall] = []
        self.embed_calls = 0

    async def supports_tools(self, model):
        return False

    async def list_models(self) -> dict[str, object]:
        return {"models": [{"id": MODEL, "vision": self.vision}]}

    async def embed_texts(self, texts, model, *, generation_lock):
        async with generation_lock:
            self.embed_calls += 1
            return [[0.1] for _ in texts]

    def stream_chat(
        self,
        messages,
        model,
        think=None,
        context_limit=8192,
        context_metadata=None,
        *,
        generation_lock,
        response_schema=None,
    ):
        call = GatewayCall(
            messages=messages,
            model=model,
            think=think,
            context_limit=context_limit,
            context_metadata=context_metadata,
            response_schema=response_schema,
        )
        index = len(self.calls)
        self.calls.append(call)
        if index in self.factory_errors:
            raise self.factory_errors[index]
        queue = self.decisions if response_schema is not None else self.finals
        if not queue:
            raise AssertionError(f"Unscripted {'decision' if response_schema else 'final'} call {index}")
        script = queue.pop(0)
        if callable(script):
            script = script(index)

        async def stream():
            try:
                async with generation_lock:
                    for step in script:
                        if isinstance(step, Raise):
                            raise step.error
                        yield step
            finally:
                call.closed = True

        return stream()

    @property
    def schema_flags(self) -> list[bool]:
        return [call.response_schema is not None for call in self.calls]


@dataclass
class LookupCall:
    query: str
    file_ids: tuple[str, ...]
    limit: int


@dataclass
class IndexRetriever:
    """Retriever double that answers each call from the real topic index.

    Each response is ``(chunk_ids, mode, warning)`` or a callable returning the raw
    result dict (for malformed results), or an exception to raise. ``before_call``
    hooks run with the call index before the response is produced.
    """

    responses: list[object]
    calls: list[LookupCall] = field(default_factory=list)
    before_call: Callable[[int], None] | None = None

    async def __call__(self, store, topic, query, *, file_ids, limit, embedding_model, embedder):
        index = len(self.calls)
        self.calls.append(LookupCall(query=query, file_ids=tuple(file_ids), limit=limit))
        if self.before_call is not None:
            self.before_call(index)
        if index >= len(self.responses):
            raise AssertionError(f"Unscripted retriever call {index}")
        response = self.responses[index]
        if isinstance(response, BaseException):
            raise response
        if callable(response):
            return response(store, topic)
        chunk_ids, mode, warning = response
        rows: dict[str, dict[str, Any]] = {}
        if chunk_ids:
            with TopicIndex(store.file_path(topic, "retrieval.sqlite"), read_only=True) as topic_index:
                rows = {row["chunk_id"]: row for row in topic_index.get_chunks(chunk_ids=list(chunk_ids))}
        hits = [{**rows[chunk_id], "trace": {"rank": rank}} for rank, chunk_id in enumerate(chunk_ids, start=1)]
        result: dict[str, object] = {"hits": hits, "mode": mode}
        if warning is not None:
            result["warning"] = warning
        return result


def chunk_parser(texts_by_filename: dict[str, Sequence[str]] | None = None):
    """Structured-parser double producing distinct indexed chunks per uploaded filename."""
    configured = dict(texts_by_filename or {})

    def parse(store, topic, *, data, filename, original_name, file_id, embedding_model="", **kwargs):
        texts = list(configured.get(filename, [DEFAULT_TEXT]))
        base = original_name[:-4]
        names = {
            "markdown_name": base + ".md",
            "docling_name": base + ".docling.json",
            "chunks_name": base + ".chunks.jsonl",
            "parse_name": base + ".parse.json",
        }
        write_text(store.file_path(topic, names["markdown_name"]), "\n\n".join(texts))
        write_json(store.file_path(topic, names["docling_name"]), {"name": filename, "texts": []})
        chunks = [
            {
                "chunk_id": f"{file_id}:text:{index:06d}",
                "file_id": file_id,
                "file_name": filename,
                "chunk_index": index,
                "text": text,
                "headings": [f"Section {index + 1}"],
                "pages": [index + 1],
                "bboxes": [],
                "asset_ids": [],
                "content_hash": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            }
            for index, text in enumerate(texts)
        ]
        write_text(
            store.file_path(topic, names["chunks_name"]),
            "".join(
                json.dumps({"chunk_id": chunk["chunk_id"], "contextualized_text": chunk["text"]}) + "\n"
                for chunk in chunks
            ),
        )
        write_json(store.file_path(topic, names["parse_name"]), {"parser": "docling"})
        metadata = {
            **names,
            "content_sha256": hashlib.sha256(data).hexdigest(),
            "parser_version": "test",
            "page_count": len(texts),
            "asset_count": 0,
            "assets": [],
            "warnings": [],
        }
        return metadata, chunks

    return parse


def markdown_parser(data: bytes, parser: str) -> str:
    return "UNINDEXED-ATTACHMENT-TEXT from " + parser


def build_app(tmp_path: Path, gateway, *, texts_by_filename: dict[str, Sequence[str]] | None = None):
    return create_app(
        tmp_path / "Learning",
        tmp_path / "settings.json",
        model_backend=gateway,
        structured_parser=chunk_parser(texts_by_filename),
        parser_map={"markitdown": markdown_parser, "anydoc": markdown_parser},
    )


def create_topic(client: TestClient, name: str = "Evidence search") -> str:
    response = client.post("/api/topics", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def upload(client: TestClient, topic: str, filename: str, *, parser: str = "docling") -> dict[str, Any]:
    response = client.post(
        f"/api/topics/{topic}/files",
        files={"file": (filename, b"%PDF-1.7\nsynthetic " + filename.encode(), "application/pdf")},
        data={"parser": parser},
    )
    assert response.status_code == 201, response.text
    record = response.json()
    assert record["status"] == "ready"
    if parser == "docling":
        assert record["index_status"] == "ready"
    return record


def chunk_id(record: dict[str, Any], index: int = 0) -> str:
    return f"{record['id']}:text:{index:06d}"


def chat(client: TestClient, topic: str, file_ids: Sequence[str], *, conversation: str | None = None, **body: Any):
    url = (
        f"/api/topics/{topic}/chat"
        if conversation is None
        else f"/api/topics/{topic}/conversations/{conversation}/chat"
    )
    payload = {"message": "What does the selected evidence report?", "file_ids": list(file_ids), "model": MODEL}
    payload.update({"extra_search": True, **body})
    return client.post(url, json=payload)


def events(response) -> list[dict[str, Any]]:
    return [json.loads(line) for line in response.text.splitlines() if line.strip()]


def status_events(stream: Sequence[dict[str, Any]]) -> list[tuple[str, str | None]]:
    return [(event["stage"], event.get("warning")) for event in stream if event["type"] == "evidence_status"]


def saved_messages(client: TestClient, topic: str, conversation: str | None = None) -> list[dict[str, Any]]:
    url = (
        f"/api/topics/{topic}/messages"
        if conversation is None
        else f"/api/topics/{topic}/conversations/{conversation}/messages"
    )
    response = client.get(url)
    assert response.status_code == 200, response.text
    return response.json()["messages"]


def traces(client: TestClient, topic: str) -> list[dict[str, Any]]:
    response = client.get(f"/api/topics/{topic}/query-traces")
    assert response.status_code == 200, response.text
    return response.json()["traces"]


def raw_trace_bytes(client: TestClient, topic: str) -> bytes:
    path = client.app.state.deps.store.topic(topic) / "query_traces.sqlite"
    return path.read_bytes() if path.exists() else b""


def normalized(metadata: dict[str, Any]) -> dict[str, Any]:
    """Metadata with chunk-ID lists sorted: membership is the contract, ordering is not."""
    return {key: sorted(value) if key in CHUNK_ID_FIELDS else value for key, value in metadata.items()}


def assert_versioned_metadata(metadata: dict[str, Any]) -> None:
    assert set(metadata) == EVIDENCE_SEARCH_FIELDS
    assert metadata["schema_version"] == 1
    assert metadata["requested"] is True
    assert metadata["action"] in {None, "answer", "search_selected", "invalid"}
    assert metadata["outcome"] in {
        "in_progress",
        "direct_answer",
        "searched",
        "invalid_action_fallback",
        "error",
        "cancelled",
    }
    assert type(metadata["generation_count"]) is int and 0 <= metadata["generation_count"] <= 2
    assert type(metadata["lookup_count"]) is int and 0 <= metadata["lookup_count"] <= 1
    for key in CHUNK_ID_FIELDS:
        assert isinstance(metadata[key], list) and all(isinstance(item, str) for item in metadata[key])
        assert len(set(metadata[key])) == len(metadata[key])
    assert set(metadata["new_chunk_ids"]) <= set(metadata["returned_chunk_ids"])
    assert not set(metadata["new_chunk_ids"]) & set(metadata["initial_available_chunk_ids"])
    assert set(metadata["retained_new_chunk_ids"]) <= set(metadata["new_chunk_ids"])
    assert set(metadata["retained_new_chunk_ids"]) <= set(metadata["final_chunk_ids"])
    assert set(metadata["initial_chunk_ids"]) <= set(metadata["initial_available_chunk_ids"])


def assert_no_private_planning(client: TestClient, topic: str, response, *secrets: str) -> None:
    """Planner thinking, generated queries and provider text stay out of every public surface."""
    surfaces = {
        "stream": response.text,
        "messages": json.dumps(saved_messages(client, topic), ensure_ascii=False),
        "traces": json.dumps(traces(client, topic), ensure_ascii=False),
        "trace_db": raw_trace_bytes(client, topic).decode("utf-8", errors="replace"),
    }
    for secret in (PLANNER_THINKING, QUERY_CANARY, PROVIDER_CANARY, '"source_labels"', '{"action"', *secrets):
        for name, text in surfaces.items():
            assert secret not in text, f"{secret!r} leaked into {name}"


def topic_unlocked(client: TestClient, topic: str) -> bool:
    lock = client.app.state.deps.locks.get(topic)
    return lock is None or not lock.locked()
