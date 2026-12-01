"""Black-box journey harness: isolated workspaces, a synthetic Docling parser and a scripted model gateway.

Everything here implements production interfaces (`ModelGateway`, the structured-parser callable, the CV
profile parser) so the real FastAPI app runs its production paths. No network, Ollama or Docling model is used.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import threading
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from docling_core.types.doc import BoundingBox, DoclingDocument, ProvenanceItem, Size
from fastapi.testclient import TestClient

from lab.errors import EmbeddingUnavailable
from lab.hashing import content_hash
from lab.storage import write_json, write_text
from lab.web.app import create_app

MODEL = "journey-model"
CONTEXT_LIMIT = 32768
SYNTHETIC_MARKER = b"%LL-SYNTHETIC "
DEFAULT_SECTIONS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Methods", ("The calibration constant is exactly 42.", "Samples were cooled slowly overnight.")),
    ("Results", ("Accuracy improved to 97 percent after calibration.",)),
)
SUMMARY_SYSTEM_MARKER = "exact source labels such as [S1]"


def synthetic_pdf(
    tag: str = "v1",
    sections: tuple[tuple[str, tuple[str, ...]], ...] = DEFAULT_SECTIONS,
    *,
    fail: str | None = None,
) -> bytes:
    """Return bytes with a valid PDF header whose embedded spec drives `synthetic_structured_parser`."""
    spec = {"tag": tag, "sections": [[title, list(texts)] for title, texts in sections], "fail": fail}
    return b"%PDF-1.7\n" + SYNTHETIC_MARKER + json.dumps(spec).encode("utf-8") + b"\n%%EOF\n"


def _spec(data: bytes) -> dict[str, Any]:
    for line in data.splitlines():
        if line.startswith(SYNTHETIC_MARKER):
            return json.loads(line[len(SYNTHETIC_MARKER) :])
    raise ValueError("Synthetic parser received a PDF without a journey spec.")


def synthetic_document(spec: dict[str, Any]) -> DoclingDocument:
    """Build a native Docling document with one page per section and real provenance."""
    document = DoclingDocument(name=f"synthetic-{spec['tag']}")
    for page_no, (title, texts) in enumerate(spec["sections"], start=1):
        document.add_page(page_no=page_no, size=Size(width=600, height=800))
        heading = document.add_heading(
            title,
            level=1,
            prov=ProvenanceItem(page_no=page_no, bbox=BoundingBox(l=40, t=40, r=500, b=70), charspan=(0, len(title))),
        )
        for offset, text in enumerate(texts):
            top = 90 + offset * 60
            document.add_text(
                label="text",
                text=text,
                parent=heading,
                prov=ProvenanceItem(
                    page_no=page_no,
                    bbox=BoundingBox(l=40, t=top, r=560, b=top + 50),
                    charspan=(0, len(text)),
                ),
            )
    return document


def synthetic_structured_parser(
    store,
    topic: str,
    *,
    data: bytes,
    filename: str,
    original_name: str,
    file_id: str,
    embedding_model: str = "",
    artifacts_path=None,
    tokenizer_root=None,
):
    """Deterministic stand-in for `parse_and_persist` writing the same artifact set and returning chunks."""
    spec = _spec(data)
    if spec.get("fail") == "parse":
        raise ValueError("Synthetic parser could not read this PDF.")
    base = original_name[:-4]
    names = {
        "markdown_name": f"{base}.md",
        "docling_name": f"{base}.docling.json",
        "chunks_name": f"{base}.chunks.jsonl",
        "parse_name": f"{base}.parse.json",
    }
    document = synthetic_document(spec)
    chunks = []
    for page_no, (title, texts) in enumerate(spec["sections"], start=1):
        for text in texts:
            body = f"{title}\n{text}"
            chunks.append(
                {
                    "chunk_id": f"{file_id}:text:{len(chunks):06d}",
                    "file_id": file_id,
                    "file_name": filename,
                    "chunk_index": len(chunks),
                    "text": body,
                    "headings": [title],
                    "pages": [page_no],
                    "bboxes": [{"page": page_no, "l": 40.0, "t": 90.0, "r": 560.0, "b": 140.0}],
                    "asset_ids": [],
                    "content_hash": content_hash(body),
                }
            )
    markdown = "\n\n".join(f"# {title}\n\n" + "\n\n".join(texts) for title, texts in spec["sections"])
    write_text(store.file_path(topic, names["markdown_name"]), markdown)
    write_json(store.file_path(topic, names["docling_name"]), document.export_to_dict())
    write_text(
        store.file_path(topic, names["chunks_name"]),
        "".join(json.dumps({**chunk, "contextualized_text": chunk["text"]}) + "\n" for chunk in chunks),
    )
    diagnostics = {"status": "unassessed", "note": "Synthetic parser.", "findings": []}
    source_sha256 = hashlib.sha256(data).hexdigest()
    write_json(
        store.file_path(topic, names["parse_name"]),
        {
            "schema_version": 2,
            "source_sha256": source_sha256,
            "parser": "docling",
            "parser_version": "synthetic-1",
            "options": {},
            **{key: names[key] for key in ("markdown_name", "docling_name", "chunks_name")},
            "assets": [],
            "warnings": [],
            "extraction_diagnostics": diagnostics,
        },
    )
    updates = {
        **names,
        "content_sha256": source_sha256,
        "parser_version": "synthetic-1",
        "page_count": len(spec["sections"]),
        "asset_count": 0,
        "assets": [],
        "warnings": [],
        "extraction_diagnostics": diagnostics,
    }
    return updates, chunks


def synthetic_cv_parser(data: bytes, filename: str, parser: str) -> dict[str, object]:
    """Profile parser returning literal CV text derived from the uploaded bytes."""
    text = "Synthetic CV: built calibration rigs in Python.\n" + data.decode("latin-1").splitlines()[-1] + "\n"
    return {
        "canonical_text": text,
        "native_document": {"text": text},
        "parser": parser,
        "parser_version": "synthetic-cv-1",
        "diagnostics": {"status": "ready", "findings": []},
    }


@dataclass
class GatewayRequest:
    kind: str
    messages: list[dict]
    model: str
    response_schema: dict | None
    context_limit: int


Fault = str
"""One of `raise` (exception mid-stream), `error` (provider error event), `eof` (no terminal event) or `hold`."""


@dataclass
class ScriptedGateway:
    """`ModelGateway` whose output is chosen per request kind; faults and holds are scripted per kind.

    `hold` blocks after the first token until `release` is set, using a thread-safe event because TestClient runs
    the app on its own event-loop thread.
    """

    embeddings: bool = True
    outputs: dict[str, str | Callable[[GatewayRequest], str]] = field(default_factory=dict)
    faults: dict[str, Fault] = field(default_factory=dict)
    requests: list[GatewayRequest] = field(default_factory=list)
    embed_calls: int = 0
    started: threading.Event = field(default_factory=threading.Event)
    release: threading.Event = field(default_factory=threading.Event)
    closed_streams: int = 0

    async def supports_tools(self, model):
        return False

    async def list_models(self) -> dict[str, object]:
        return {"models": [{"id": MODEL, "vision": False}]}

    async def embed_texts(self, texts: list[str], model: str, *, generation_lock: asyncio.Lock) -> list[list[float]]:
        if not self.embeddings:
            raise EmbeddingUnavailable("embedding disabled in journey gateway")
        async with generation_lock:
            self.embed_calls += 1
            return [_bag_of_words(text) for text in texts]

    def kinds(self) -> list[str]:
        return [request.kind for request in self.requests]

    def stream_chat(
        self,
        messages: list[dict],
        model: str,
        think: bool | str | None,
        context_limit: int,
        context_metadata: dict | None = None,
        *,
        generation_lock: asyncio.Lock,
        response_schema: dict | None = None,
    ) -> AsyncIterator[dict]:
        request = GatewayRequest(_kind(messages, response_schema), messages, model, response_schema, context_limit)
        self.requests.append(request)
        output = self._output(request)
        fault = self.faults.get(request.kind)

        async def events() -> AsyncIterator[dict]:
            try:
                async with generation_lock:
                    yield {"type": "thinking", "text": "private reasoning"}
                    half = len(output) // 2
                    yield {"type": "token", "text": output[:half]}
                    if fault == "hold":
                        self.started.set()
                        await asyncio.to_thread(self.release.wait, 10)
                    if fault == "raise":
                        raise RuntimeError("synthetic provider crash")
                    if fault == "error":
                        yield {"type": "error", "message": "Synthetic provider failure"}
                        return
                    yield {"type": "token", "text": output[half:]}
                    if fault == "eof":
                        return
                    yield {
                        "type": "done",
                        "model": model,
                        "context": {
                            "used": 64,
                            "limit": context_limit,
                            "estimated": True,
                            "truncated_messages": (context_metadata or {}).get("truncated_messages", 0),
                        },
                    }
            finally:
                self.closed_streams += 1

        return events()

    def _output(self, request: GatewayRequest) -> str:
        scripted = self.outputs.get(request.kind)
        if callable(scripted):
            return scripted(request)
        if scripted is not None:
            return scripted
        return _default_output(request, sum(1 for item in self.requests if item.kind == request.kind))


def _kind(messages: list[dict], schema: dict | None) -> str:
    properties = (schema or {}).get("properties", {})
    if "overview" in properties:
        return "prerequisites"
    if "action" in properties:
        return "decision"
    if "progress" in properties:
        return "progress"
    if messages and messages[0].get("role") == "system" and SUMMARY_SYSTEM_MARKER in messages[0].get("content", ""):
        return "summary"
    return "chat"


def _default_output(request: GatewayRequest, ordinal: int) -> str:
    if request.kind == "summary":
        return f"Summary {ordinal}: the calibration constant is 42 [S1]."
    if request.kind == "prerequisites":
        label = request.response_schema["properties"]["requirements"]["items"]["properties"]["source_labels"]["items"][
            "enum"
        ][0]
        return json.dumps(
            {
                "overview": "Calibration needs basic measurement skills.",
                "requirements": [
                    {
                        "concept": "Measurement calibration",
                        "reason": "The section depends on a calibration constant.",
                        "source_labels": [label],
                        "cv_background": "not_stated",
                        "cv_source_labels": [],
                        "cv_quote": "",
                    }
                ],
            }
        )
    if request.kind == "decision":
        return json.dumps(
            {"action": "search_selected", "answer": "", "source_labels": [], "query": "calibration constant"}
        )
    if request.kind == "progress":
        return json.dumps({"progress": "Discussed the calibration constant (42)."})
    return f"Chat answer {ordinal} about calibration."


def _bag_of_words(text: str, dimensions: int = 16) -> list[float]:
    vector = [0.0] * dimensions
    for word in text.lower().split():
        vector[int(hashlib.sha256(word.encode()).hexdigest(), 16) % dimensions] += 1.0
    return vector if any(vector) else [1.0] + [0.0] * (dimensions - 1)


@dataclass(frozen=True)
class Workspace:
    """Isolated roots for one journey; separate app instances on the same roots model a restart."""

    base: Path

    @property
    def learning(self) -> Path:
        return self.base / "Learning"

    @property
    def profile(self) -> Path:
        return self.base / "Profile"

    @property
    def settings(self) -> Path:
        return self.base / "state" / "settings.json"

    @property
    def policy(self) -> Path:
        return self.base / "runtime-policy.md"

    def topic_dir(self, topic: str) -> Path:
        return self.learning / topic


def workspace(base: Path, policy: str = "Synthetic journey runtime policy.") -> Workspace:
    base.mkdir(parents=True, exist_ok=True)
    ws = Workspace(base.resolve())
    ws.policy.write_text(policy, encoding="utf-8")
    return ws


def build_app(ws: Workspace, gateway: ScriptedGateway, **overrides: Any):
    return create_app(
        ws.learning,
        ws.settings,
        model_backend=gateway,
        structured_parser=overrides.pop("structured_parser", synthetic_structured_parser),
        runtime_policy_path=ws.policy,
        profile_root=ws.profile,
        profile_parser=overrides.pop("profile_parser", synthetic_cv_parser),
        **overrides,
    )


@contextmanager
def running(ws: Workspace, gateway: ScriptedGateway | None = None, **overrides: Any) -> Iterator[TestClient]:
    """Serve one app instance with its lifespan (workspace ownership) for the duration of the block."""
    app = build_app(ws, gateway or ScriptedGateway(), **overrides)
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


@asynccontextmanager
async def async_client(app) -> AsyncIterator[httpx.AsyncClient]:
    """Serve one app on the current event loop, with its lifespan, for truly concurrent requests."""
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield client


async def wait_for(event: threading.Event, timeout: float = 5) -> None:
    if not await asyncio.to_thread(event.wait, timeout):
        raise TimeoutError("the scripted gateway never reached its hold point")


async def disconnect_after_first_chunk(app, path: str, body: dict[str, Any]) -> list[bytes]:
    """Call the ASGI app directly and report a client disconnect once the first body chunk arrives."""
    payload = json.dumps(body).encode()
    chunks: list[bytes] = []
    first_chunk = asyncio.Event()
    delivered = False

    async def receive() -> dict[str, Any]:
        nonlocal delivered
        if not delivered:
            delivered = True
            return {"type": "http.request", "body": payload, "more_body": False}
        await first_chunk.wait()
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        if message["type"] == "http.response.body" and message.get("body"):
            chunks.append(message["body"])
            first_chunk.set()

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [(b"host", b"testserver"), (b"content-type", b"application/json")],
        "client": ("127.0.0.1", 50000),
        "server": ("testserver", 80),
    }
    await app(scope, receive, send)
    return chunks


def ndjson(text: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def stream(client: TestClient, path: str, body: dict[str, Any]) -> tuple[int, list[dict[str, Any]]]:
    response = client.post(path, json=body)
    if not response.headers.get("content-type", "").startswith("application/x-ndjson"):
        return response.status_code, [response.json()]
    return response.status_code, ndjson(response.text)


def ok(response, status: int = 200) -> Any:
    assert response.status_code == status, f"{response.request.method} {response.request.url}: {response.text}"
    return response.json()


def chat_body(message: str, **extra: Any) -> dict[str, Any]:
    return {"message": message, "file_ids": [], "model": MODEL, "context_limit": CONTEXT_LIMIT, **extra}


def generation_body(revision: str, **extra: Any) -> dict[str, Any]:
    return {"revision": revision, "model": MODEL, "context_limit": CONTEXT_LIMIT, "think": None, **extra}


def new_request_id() -> str:
    return str(uuid.uuid4())


def create_topic(client: TestClient, name: str = "Journey") -> str:
    return ok(client.post("/api/topics", json={"name": name}), 201)["id"]


def upload_pdf(client: TestClient, topic: str, data: bytes | None = None, name: str = "paper.pdf") -> dict[str, Any]:
    return ok(
        client.post(
            f"/api/topics/{topic}/files",
            files={"file": (name, data if data is not None else synthetic_pdf(), "application/pdf")},
            data={"parser": "docling"},
        ),
        201,
    )


def build_map(client: TestClient, topic: str, file_id: str) -> dict[str, Any]:
    built = ok(client.post(f"/api/topics/{topic}/files/{file_id}/map"))
    assert built["status"] == "ready", built
    return built["map"]


def upload_cv(client: TestClient, name: str = "Synthetic CV.pdf", body: bytes = b"%PDF-1.7\nCV body") -> dict:
    return ok(
        client.post(
            "/api/profile/cvs",
            files={"file": ("cv.pdf", body, "application/pdf")},
            data={"original_name": name, "parser": "docling"},
        ),
        201,
    )


def select_cv(client: TestClient, cv_id: str) -> dict[str, Any]:
    revision = ok(client.get("/api/profile"))["revision"]
    return ok(client.post(f"/api/profile/cvs/{cv_id}/select", json={"expected_revision": revision}))


def summarize(client: TestClient, topic: str, file_id: str, outline: dict, section_id: str) -> list[dict]:
    status, events = stream(
        client,
        f"/api/topics/{topic}/files/{file_id}/map/sections/{section_id}/summary",
        generation_body(outline["revision"]),
    )
    assert status == 200, events
    return events


def versions(client: TestClient, topic: str, conversation: str = "default") -> dict[str, Any]:
    return ok(client.get(f"/api/topics/{topic}/conversations/{conversation}/messages?include_versions=true"))


def selection(view: dict[str, Any]) -> dict[str, str]:
    return {"path_id": view["active_path_id"], "session_revision": view["session_revision"]}


def prompt_text(request: GatewayRequest) -> str:
    return "\n".join(str(message.get("content", "")) for message in request.messages)


def section_ids(sections: list[dict[str, Any]]) -> list[str]:
    return [item for section in sections for item in (section["id"], *section_ids(section.get("children", [])))]


def learner_views(client: TestClient, topic: str) -> dict[str, tuple[int, Any]]:
    """Every read-only learner view of one topic plus shared profile state, keyed by URL."""
    urls = [
        "/api/topics",
        f"/api/topics/{topic}",
        f"/api/topics/{topic}/files",
        f"/api/topics/{topic}/conversations",
        f"/api/topics/{topic}/progress",
        f"/api/topics/{topic}/query-traces",
        "/api/profile",
        "/api/profile/proficiency",
        "/api/settings",
    ]
    files = ok(client.get(f"/api/topics/{topic}/files"))["files"]
    for record in files:
        base = f"/api/topics/{topic}/files/{record['id']}"
        urls += [f"{base}/markdown", f"{base}/chunks", f"{base}/parsed", f"{base}/prerequisites", f"{base}/map"]
        current = ok(client.get(f"{base}/map"))
        if current["map"] is not None:
            urls += [f"{base}/map/sections/{section}" for section in section_ids(current["map"]["sections"])]
    for conversation in ok(client.get(f"/api/topics/{topic}/conversations"))["conversations"]:
        prefix = f"/api/topics/{topic}/conversations/{conversation['id']}"
        urls += [f"{prefix}/messages", f"{prefix}/messages?include_versions=true", f"{prefix}/learner-context"]
    views = {}
    for url in urls:
        response = client.get(url)
        views[url] = (response.status_code, response.json())
    return views


def saved_json_files(ws: Workspace) -> dict[str, bytes]:
    """Bytes of every saved JSON/Markdown/text record under the workspace, excluding SQLite and lock files."""
    return {
        str(path.relative_to(ws.base)): path.read_bytes()
        for path in sorted(ws.base.rglob("*"))
        if path.is_file() and path.suffix in {".json", ".md", ".jsonl", ".txt", ".bak"} and path != ws.policy
    }
