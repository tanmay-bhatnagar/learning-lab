"""Capture the JSON and NDJSON payloads the browser consumes from the real FastAPI app.

The app runs its production routes in an isolated temporary workspace with the backend journey harness:
a synthetic structured parser, a synthetic CV parser and a scripted model gateway. No personal topic, Ollama
or Docling model is used. The result is written to `backendCapture.json` beside this script and is read by
`apps/web/tests/backendCapture.test.ts`, which validates every payload against the browser's zod schemas.
The app's OpenAPI route table is written to `backendRoutes.json` for `apps/web/tests/routeParity.test.ts`.

Run from the Code root after backend changes:

    PYTHONPATH=services/api .venv/bin/python apps/web/tests/fixtures/capture_backend_payloads.py
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / "services/api"), str(ROOT / "services/api/tests")]

from lab.models import OllamaGateway
from journeys import (
    CONTEXT_LIMIT,
    MODEL,
    ScriptedGateway,
    build_map,
    chat_body,
    create_topic,
    generation_body,
    new_request_id,
    ok,
    build_app,
    running,
    selection,
    stream,
    synthetic_cv_parser,
    synthetic_pdf,
    upload_pdf,
    versions,
    workspace,
)

OUTPUT = Path(__file__).with_name("backendCapture.json")
ROUTES_OUTPUT = Path(__file__).with_name("backendRoutes.json")
GOAL = "Understand instrument calibration."


def cv_parser(data: bytes, filename: str, parser: str) -> dict[str, object]:
    """Synthetic CV parser that rejects bodies marked broken, like a parser ValueError on a real PDF."""
    if b"broken" in data:
        raise ValueError("Synthetic CV parser could not read this PDF.")
    return synthetic_cv_parser(data, filename, parser)


OLLAMA_TAGS = [
    {"name": "qwen3.5:9b-q4_K_M", "model": "qwen3.5:9b-q4_K_M", "size": 6_600_000_000, "details": {}},
    {"name": "gpt-oss:20b", "model": "gpt-oss:20b", "size": 13_000_000_000, "details": {}},
    {"name": "deepseek-r1:8b", "model": "deepseek-r1:8b", "size": 5_200_000_000, "details": {}},
    {"name": "gemma3:4b", "model": "gemma3:4b", "size": 3_300_000_000, "details": {}},
    {"name": "nomic-embed-text:latest", "model": "nomic-embed-text:latest", "size": 270_000_000, "details": {}},
    {"name": "qwen3.5:cloud", "model": "qwen3.5:cloud", "size": 0, "details": {}},
]
OLLAMA_SHOW = {
    "qwen3.5:9b-q4_K_M": (["completion", "thinking"], "Q4_K_M", "9.7B"),
    "gpt-oss:20b": (["completion", "thinking"], "MXFP4", "20.9B"),
    "deepseek-r1:8b": (["completion", "thinking"], "Q4_K_M", "8.2B"),
    "gemma3:4b": (["completion", "vision"], "Q4_K_M", "4.3B"),
    "nomic-embed-text:latest": (["embedding"], "F16", "137M"),
}


class MockedOllama(OllamaGateway):
    """The production Ollama adapter talking to a synthetic Ollama HTTP API."""

    def __init__(self, handler: Callable[[httpx.Request], httpx.Response]) -> None:
        super().__init__("http://ollama.invalid")
        self._handler = handler

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=self._base_url, transport=httpx.MockTransport(self._handler))


def synthetic_ollama(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/api/tags":
        return httpx.Response(200, json={"models": OLLAMA_TAGS})
    name = json.loads(request.content)["model"]
    capabilities, quantization, parameters = OLLAMA_SHOW[name]
    details = {"quantization_level": quantization, "parameter_size": parameters}
    return httpx.Response(200, json={"capabilities": capabilities, "details": details})


def unreachable_ollama(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("connection refused", request=request)


def capture() -> dict[str, Any]:
    payloads: dict[str, Any] = {
        "models.ollama": {"status": 200, "body": asyncio.run(MockedOllama(synthetic_ollama).list_models())},
        "models.ollamaUnavailable": {
            "status": 200,
            "body": asyncio.run(MockedOllama(unreachable_ollama).list_models()),
        },
    }

    def keep(name: str, status: int, body: Any) -> Any:
        payloads[name] = {"status": status, "body": body}
        return body

    def get(client, name: str, url: str, status: int = 200) -> Any:
        response = client.get(url)
        assert response.status_code == status, f"GET {url}: {response.status_code} {response.text}"
        return keep(name, response.status_code, response.json())

    def send(client, name: str, method: str, url: str, status: int = 200, **kwargs: Any) -> Any:
        response = client.request(method, url, **kwargs)
        assert response.status_code == status, f"{method} {url}: {response.status_code} {response.text}"
        return keep(name, response.status_code, response.json())

    def events(client, name: str, url: str, body: dict[str, Any]) -> list[dict[str, Any]]:
        status, items = stream(client, url, body)
        assert status == 200, items
        keep(name, status, items)
        return items

    ws = workspace(Path(tempfile.mkdtemp(prefix="ll-web-capture-")) / "ws")
    gateway = ScriptedGateway()
    with running(ws, gateway, profile_parser=cv_parser) as client:
        get(client, "settings.get", "/api/settings")
        settings = {
            "model": MODEL,
            "context_limit": CONTEXT_LIMIT,
            "parser": "docling",
            "embedding_model": "nomic-embed-text",
            "retrieval_top_k": 6,
        }
        send(client, "settings.put", "PUT", "/api/settings", json=settings)

        topic = create_topic(client, "Calibration study")
        get(client, "topics.list", "/api/topics")
        get(client, "topic.get.withoutGoal", f"/api/topics/{topic}")
        send(client, "topic.goal.put", "PUT", f"/api/topics/{topic}/learning-goal", json={"learning_goal": GOAL})
        get(client, "topic.get.withGoal", f"/api/topics/{topic}")
        send(client, "topic.create", "POST", "/api/topics", 201, json={"name": "Second topic"})

        record = keep("files.upload.docling", 201, upload_pdf(client, topic, synthetic_pdf()))
        file_id = record["id"]
        failed = client.post(
            f"/api/topics/{topic}/files",
            files={"file": ("broken.pdf", synthetic_pdf("bad", fail="parse"), "application/pdf")},
            data={"parser": "docling"},
        )
        keep("files.upload.parseError", failed.status_code, failed.json())
        get(client, "files.list", f"/api/topics/{topic}/files")
        get(client, "file.markdown", f"/api/topics/{topic}/files/{file_id}/markdown")
        get(client, "file.chunks", f"/api/topics/{topic}/files/{file_id}/chunks")
        send(
            client,
            "retrieval.trace",
            "POST",
            f"/api/topics/{topic}/retrieval/trace",
            json={"query": "calibration constant", "file_ids": [file_id], "top_k": 6},
        )

        named = send(
            client, "conversation.create", "POST", f"/api/topics/{topic}/conversations", json={"title": "Deep"}
        )["id"]
        send(
            client,
            "conversation.rename",
            "PATCH",
            f"/api/topics/{topic}/conversations/{named}",
            json={"title": "Deep dive"},
        )
        get(client, "conversations.list", f"/api/topics/{topic}/conversations")
        get(client, "messages.empty", f"/api/topics/{topic}/conversations/{named}/messages")

        chat_url = f"/api/topics/{topic}/conversations/{named}/chat"
        events(client, "chat.stream.ordinary", chat_url, chat_body("What is the constant?", file_ids=[file_id]))
        events(
            client,
            "chat.stream.extraSearch",
            f"/api/topics/{topic}/conversations/default/chat",
            chat_body("Where is calibration described?", file_ids=[file_id], extra_search=True),
        )
        decisions = {
            "chat.stream.extraSearch.direct": json.dumps(
                {"action": "answer", "answer": "Direct answer [E1].", "source_labels": ["E1"], "query": ""}
            ),
            "chat.stream.extraSearch.invalidAction": "not a JSON action",
        }
        for name, decision in decisions.items():
            gateway.outputs["decision"] = decision
            events(
                client,
                name,
                f"/api/topics/{topic}/conversations/default/chat",
                chat_body("Where is calibration described?", file_ids=[file_id], extra_search=True),
            )
        gateway.outputs.clear()
        gateway.faults["chat"] = "error"
        events(
            client,
            "chat.stream.providerError",
            f"/api/topics/{topic}/conversations/default/chat",
            chat_body("This answer fails.", **selection(versions(client, topic))),
        )
        gateway.faults.clear()
        get(client, "messages.legacy", f"/api/topics/{topic}/conversations/{named}/messages")
        get(client, "messages.legacyDefault", f"/api/topics/{topic}/conversations/default/messages")
        view = get(
            client, "messages.versions", f"/api/topics/{topic}/conversations/{named}/messages?include_versions=true"
        )

        reprocess = {
            "request_id": new_request_id(),
            "target_message_id": view["messages"][0]["id"],
            **selection(view),
            "question": "What exactly is the constant?",
            "file_ids": [file_id],
            "model": MODEL,
            "context_limit": CONTEXT_LIMIT,
            "extra_search": False,
        }
        events(client, "reprocess.stream", f"/api/topics/{topic}/conversations/{named}/reprocess", reprocess)
        send(
            client,
            "reprocess.alreadyAccepted",
            "POST",
            f"/api/topics/{topic}/conversations/{named}/reprocess",
            json=reprocess,
        )
        send(
            client,
            "reprocess.changedRequest.error",
            "POST",
            f"/api/topics/{topic}/conversations/{named}/reprocess",
            409,
            json={**reprocess, "question": "Another question"},
        )
        after = get(
            client,
            "messages.versions.afterReprocess",
            f"/api/topics/{topic}/conversations/{named}/messages?include_versions=true",
        )
        old_path = next(item["path_id"] for item in after["versions"][0]["alternatives"] if not item["selected"])
        send(
            client,
            "path.select",
            "PUT",
            f"/api/topics/{topic}/conversations/{named}/path",
            json={"path_id": old_path, "session_revision": after["session_revision"]},
        )
        send(
            client,
            "path.select.stale.error",
            "PUT",
            f"/api/topics/{topic}/conversations/{named}/path",
            409,
            json={"path_id": old_path, "session_revision": after["session_revision"]},
        )

        get(client, "map.notBuilt", f"/api/topics/{topic}/files/{file_id}/map")
        keep("map.build", 200, {"status": "ready", "map": build_map(client, topic, file_id)})
        outline = get(client, "map.ready", f"/api/topics/{topic}/files/{file_id}/map")["map"]
        section_id = outline["sections"][0]["id"]
        get(client, "map.section.fresh", f"/api/topics/{topic}/files/{file_id}/map/sections/{section_id}")
        summary_url = f"/api/topics/{topic}/files/{file_id}/map/sections/{section_id}/summary"
        summary_events = events(client, "summary.stream.done", summary_url, generation_body(outline["revision"]))
        gateway.faults["summary"] = "error"
        events(client, "summary.stream.providerError", summary_url, generation_body(outline["revision"]))
        gateway.faults.clear()
        get(client, "map.section.summarized", f"/api/topics/{topic}/files/{file_id}/map/sections/{section_id}")
        get(client, "map.summarized", f"/api/topics/{topic}/files/{file_id}/map")
        default_view = versions(client, topic)
        send(
            client,
            "summaryImport",
            "POST",
            f"/api/topics/{topic}/conversations/default/summary-imports",
            json={
                "file_id": file_id,
                "revision": outline["revision"],
                "section_id": section_id,
                "summary_id": summary_events[-1]["summary"]["id"],
                **selection(default_view),
            },
        )

        get(client, "profile.empty", "/api/profile")
        get(client, "proficiency.empty", "/api/profile/proficiency")
        cv = send(
            client,
            "cv.upload.ready",
            "POST",
            "/api/profile/cvs",
            201,
            files={"file": ("cv.pdf", b"%PDF-1.7\nCV body", "application/pdf")},
            data={"original_name": "Synthetic CV.pdf", "parser": "docling"},
        )
        send(
            client,
            "cv.upload.parseError",
            "POST",
            "/api/profile/cvs",
            201,
            files={"file": ("broken.pdf", b"%PDF-1.7\nbroken", "application/pdf")},
            data={"original_name": "Broken CV.pdf", "parser": "docling"},
        )
        revision = ok(client.get("/api/profile"))["revision"]
        send(client, "cv.select", "POST", f"/api/profile/cvs/{cv['id']}/select", json={"expected_revision": revision})
        get(client, "cv.text", f"/api/profile/cvs/{cv['id']}/text")
        get(client, "profile.withCvs", "/api/profile")

        learner_url = f"/api/topics/{topic}/conversations/{named}/learner-context"
        preferences = get(client, "learnerContext.default", learner_url)
        prerequisite_url = f"/api/topics/{topic}/files/{file_id}/map/sections/{section_id}/prerequisites"
        prerequisite_events = events(
            client, "prerequisites.stream.done", prerequisite_url, generation_body(outline["revision"], goal=GOAL)
        )
        gateway.faults["prerequisites"] = "error"
        events(client, "prerequisites.stream.providerError", prerequisite_url, generation_body(outline["revision"]))
        gateway.faults.clear()
        assessment = prerequisite_events[-1]["assessment"]
        get(
            client,
            "prerequisites.current",
            f"/api/topics/{topic}/files/{file_id}/prerequisites?section_id={section_id}",
        )
        get(
            client,
            "prerequisites.saved",
            f"/api/topics/{topic}/files/{file_id}/prerequisites?assessment_id={assessment['assessment_id']}",
        )
        proficiency = get(client, "proficiency.withPending", "/api/profile/proficiency")
        pending = next(entry for entry in proficiency["entries"] if entry["source_kind"] == "model_requirement")
        proficiency = send(
            client,
            "proficiency.put",
            "PUT",
            "/api/profile/proficiency",
            json={
                "expected_revision": proficiency["revision"],
                "additions": [{"concept": "Linear algebra", "comfort": "comfortable", "notes": "Took a course."}],
                "updates": [{"id": pending["id"], "comfort": "refresher"}],
            },
        )
        proficiency = send(
            client,
            "proficiency.entry.create",
            "POST",
            "/api/profile/proficiency/entries",
            201,
            json={"concept": "Statistics", "comfort": "new", "notes": "", "expected_revision": proficiency["revision"]},
        )
        manual = next(entry for entry in proficiency["entries"] if entry["concept"] == "Statistics")
        send(
            client,
            "proficiency.entry.update",
            "PATCH",
            f"/api/profile/proficiency/entries/{manual['id']}",
            json={"comfort": "unsure", "expected_revision": proficiency["revision"]},
        )
        send(
            client,
            "proficiency.stale.error",
            "PUT",
            "/api/profile/proficiency",
            409,
            json={"expected_revision": 0, "additions": [], "updates": []},
        )
        named_view = versions(client, topic, named)
        imported = send(
            client,
            "prerequisiteImport",
            "POST",
            f"/api/topics/{topic}/conversations/{named}/prerequisite-imports",
            json={
                "file_id": file_id,
                "assessment_id": assessment["assessment_id"],
                "revision": outline["revision"],
                "section_id": section_id,
                "expected_revision": preferences["revision"],
                **selection(named_view),
            },
        )
        send(
            client,
            "learnerContext.patch",
            "PATCH",
            learner_url,
            json={"expected_revision": imported["learner_context"]["revision"], "include_cv": True},
        )
        get(
            client,
            "messages.versions.afterImport",
            f"/api/topics/{topic}/conversations/{named}/messages?include_versions=true",
        )

        get(client, "progress.empty", f"/api/topics/{topic}/progress")
        named_view = versions(client, topic, named)
        ids = [message["id"] for message in named_view["messages"]]
        draft = send(
            client,
            "progress.draft",
            "POST",
            f"/api/topics/{topic}/progress/draft",
            json={
                "conversation_id": named,
                "expected_revision": 0,
                "start_index": 0,
                "end_index": len(ids),
                "model": MODEL,
                "context_limit": CONTEXT_LIMIT,
                "think": None,
                **selection(named_view),
                "message_ids": ids,
            },
        )
        send(
            client,
            "progress.put",
            "PUT",
            f"/api/topics/{topic}/progress",
            json={"expected_revision": 0, "progress": draft["progress"]},
        )
        send(
            client,
            "progress.stale.error",
            "PUT",
            f"/api/topics/{topic}/progress",
            409,
            json={"expected_revision": 0, "progress": "Stale edit."},
        )
        send(client, "cv.revoke", "POST", f"/api/profile/cvs/{cv['id']}/revoke", json={"expected_revision": 3})

        get(client, "topic.missing.error", "/api/topics/missing-topic", 404)
        send(client, "topic.create.validation.error", "POST", "/api/topics", 422, json={})
        send(
            client,
            "chat.versionedWithoutSelection.error",
            "POST",
            chat_url,
            409,
            json=chat_body("Missing selection"),
        )
    return payloads


def routes() -> dict[str, list[str]]:
    app = build_app(workspace(Path(tempfile.mkdtemp(prefix="ll-web-routes-")) / "ws"), ScriptedGateway())
    return {
        path: sorted(method.upper() for method in operations) for path, operations in app.openapi()["paths"].items()
    }


if __name__ == "__main__":
    OUTPUT.write_text(json.dumps(capture(), indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    ROUTES_OUTPUT.write_text(json.dumps(routes(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Wrote {OUTPUT.relative_to(ROOT)} and {ROUTES_OUTPUT.relative_to(ROOT)}")
