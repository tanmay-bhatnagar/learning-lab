"""Crash, fault and disconnect journeys: what a learner finds after generation or conversion stops early.

A hard kill is modelled by copying the workspace while a request is parked mid-generation (or mid-conversion)
and starting a fresh backend on that copy, so the restarted app sees exactly the durable state a killed
process would leave behind. Provider faults and client disconnects run inside one live backend.
"""

from __future__ import annotations

import asyncio
import shutil
import threading
from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.journeys import (
    MODEL,
    CONTEXT_LIMIT,
    ScriptedGateway,
    Workspace,
    async_client,
    build_app,
    build_map,
    chat_body,
    create_topic,
    disconnect_after_first_chunk,
    generation_body,
    ndjson,
    ok,
    running,
    select_cv,
    selection,
    stream,
    summarize,
    synthetic_pdf,
    synthetic_structured_parser,
    upload_cv,
    upload_pdf,
    versions,
    wait_for,
    workspace,
)

BUSY = "This topic is busy. Wait for its current upload or reply to finish."


@dataclass(frozen=True)
class Prepared:
    ws: Workspace
    topic: str
    file_id: str
    revision: str
    section_id: str
    summary: str


@pytest.fixture(scope="module")
def template(tmp_path_factory) -> Prepared:
    ws = workspace(tmp_path_factory.mktemp("recovery") / "template", "Synthetic recovery policy.")
    with running(ws, ScriptedGateway()) as client:
        topic = create_topic(client, "Recovery")
        file_id = upload_pdf(client, topic)["id"]
        outline = build_map(client, topic, file_id)
        section_id = outline["sections"][0]["id"]
        summary = summarize(client, topic, file_id, outline, section_id)[-1]["attempt"]
        select_cv(client, upload_cv(client)["id"])
        status, events = stream(client, f"/api/topics/{topic}/chat", chat_body("What is the constant?"))
        assert status == 200 and events[-1]["type"] == "done"
    return Prepared(ws, topic, file_id, outline["revision"], section_id, summary["content"])


@pytest.fixture
def prepared(template: Prepared, tmp_path: Path) -> Prepared:
    shutil.copytree(template.ws.base, tmp_path / "live")
    return Prepared(**{**template.__dict__, "ws": Workspace(tmp_path / "live")})


def _summary_path(p: Prepared) -> str:
    return f"/api/topics/{p.topic}/files/{p.file_id}/map/sections/{p.section_id}/summary"


def _prerequisites_path(p: Prepared) -> str:
    return f"/api/topics/{p.topic}/files/{p.file_id}/map/sections/{p.section_id}/prerequisites"


def _section(client, p: Prepared) -> dict:
    return ok(client.get(f"/api/topics/{p.topic}/files/{p.file_id}/map/sections/{p.section_id}"))["section"]


def _prerequisites(client, p: Prepared) -> dict:
    return ok(client.get(f"/api/topics/{p.topic}/files/{p.file_id}/prerequisites?section_id={p.section_id}"))


def _draft(client, topic: str, view: dict, end: int):
    ids = [message["id"] for message in view["messages"]]
    return client.post(
        f"/api/topics/{topic}/progress/draft",
        json={
            "conversation_id": "default",
            "expected_revision": 0,
            "start_index": 0,
            "end_index": end,
            "model": MODEL,
            "context_limit": CONTEXT_LIMIT,
            "think": None,
            "message_ids": ids[:end],
            **selection(view),
        },
    )


def _traces(client, topic: str) -> list[dict]:
    return ok(client.get(f"/api/topics/{topic}/query-traces"))["traces"]


def _hard_kill(
    p: Prepared, gateway: ScriptedGateway, request: dict, *, started=None, release=None, **overrides
) -> Workspace:
    """Copy the workspace while `request` is parked at its hold point, then let the original finish."""
    started = started or gateway.started
    release = release or gateway.release
    target = p.ws.base.parent / "killed"

    async def run() -> None:
        app = build_app(p.ws, gateway, **overrides)
        async with async_client(app) as client:
            task = asyncio.create_task(client.request(**request))
            try:
                await wait_for(started)
                shutil.copytree(p.ws.base, target)
            finally:
                release.set()
            await task

    asyncio.run(run())
    return Workspace(target)


def test_hard_kill_mid_reply_recovers_an_interrupted_question_on_first_read_without_model_calls(prepared):
    p = prepared
    killed = _hard_kill(
        p,
        ScriptedGateway(faults={"chat": "hold"}),
        {"method": "POST", "url": f"/api/topics/{p.topic}/chat", "json": chat_body("Will this survive?")},
    )

    gateway = ScriptedGateway()
    with running(killed, gateway) as client:
        unfinished = _traces(client, p.topic)[0]
        assert unfinished["status"] == "started", "trace-list reads must not repair the abandoned row"

        view = versions(client, p.topic)
        roles = [(message["role"], message["content"]) for message in view["messages"]]
        assert roles[:2] == [("user", "What is the constant?"), ("assistant", roles[1][1])]
        assert roles[2:] == [("user", "Will this survive?")], "no invented blank assistant"
        marker = view["messages"][2]["chat_operation"]
        assert marker["status"] == "interrupted"
        assert marker["operation_id"] == unfinished["id"]
        repaired = next(trace for trace in _traces(client, p.topic) if trace["id"] == unfinished["id"])
        assert (repaired["status"], repaired["error"]["code"]) == ("error", "interrupted")

        assert versions(client, p.topic) == view, "repeated recovery must not append or relabel messages"
        assert gateway.requests == [], "recovery never calls the model"

        rejected = _draft(client, p.topic, view, 3)
        assert rejected.status_code == 400
        assert rejected.json() == {"detail": "The selected range contains an unfinished user turn."}
        assert _draft(client, p.topic, view, 2).status_code == 200

        status, events = stream(client, f"/api/topics/{p.topic}/chat", chat_body("Asking again.", **selection(view)))
        assert status == 200 and events[-1]["type"] == "done", "the recovered topic is not left busy"
        assert [m["content"] for m in versions(client, p.topic)["messages"]][2:4] == [
            "Will this survive?",
            "Asking again.",
        ]


def test_hard_kill_mid_summary_keeps_the_previous_summary_and_marks_the_attempt_interrupted(prepared):
    p = prepared
    killed = _hard_kill(
        p,
        ScriptedGateway(faults={"summary": "hold"}),
        {"method": "POST", "url": _summary_path(p), "json": generation_body(p.revision)},
    )

    gateway = ScriptedGateway(outputs={"summary": "Retried: the constant is 42 [S1]."})
    with running(killed, gateway) as client:
        section = _section(client, p)
        assert section["latest_attempt"]["status"] == "interrupted"
        assert section["last_summary"]["content"] == p.summary
        assert _section(client, p) == section
        assert gateway.requests == []

        status, events = stream(client, _summary_path(p), generation_body(p.revision))
        assert status == 200 and events[-1]["type"] == "done"
        retried = _section(client, p)
        assert retried["latest_attempt"]["status"] == "completed"
        assert retried["last_summary"]["content"] == "Retried: the constant is 42 [S1]."


def test_hard_kill_mid_prerequisites_leaves_no_assessment_and_no_profile_change(prepared):
    p = prepared
    killed = _hard_kill(
        p,
        ScriptedGateway(faults={"prerequisites": "hold"}),
        {"method": "POST", "url": _prerequisites_path(p), "json": generation_body(p.revision)},
    )

    with running(killed, ScriptedGateway()) as client:
        proficiency = ok(client.get("/api/profile/proficiency"))
        saved = _prerequisites(client, p)
        assert [attempt["status"] for attempt in saved["attempts"]] == ["interrupted"]
        assert saved["assessments"] == [] and saved["current_assessment"] is None
        assert ok(client.get("/api/profile/proficiency")) == proficiency
        assert proficiency["entries"] == []

        status, events = stream(client, _prerequisites_path(p), generation_body(p.revision))
        assert status == 200 and events[-1]["type"] == "done"
        retried = _prerequisites(client, p)
        assert [attempt["status"] for attempt in retried["attempts"]] == ["interrupted", "completed"]
        assert retried["current_assessment"] is not None


def test_hard_kill_mid_conversion_keeps_the_original_and_reports_an_interrupted_upload(prepared):
    p = prepared
    started, release = threading.Event(), threading.Event()

    def parked_parser(*args, **kwargs):
        started.set()
        release.wait(10)
        return synthetic_structured_parser(*args, **kwargs)

    data = synthetic_pdf("late")
    killed = _hard_kill(
        p,
        ScriptedGateway(),
        {
            "method": "POST",
            "url": f"/api/topics/{p.topic}/files",
            "files": {"file": ("late.pdf", data, "application/pdf")},
        },
        started=started,
        release=release,
        structured_parser=parked_parser,
    )

    with running(killed, ScriptedGateway()) as client:
        files = ok(client.get(f"/api/topics/{p.topic}/files"))["files"]
        late = next(record for record in files if record["name"] == "late.pdf")
        assert (late["status"], late["interrupted"]) == ("error", True)
        assert "upload the PDF again" in late["error"]
        assert client.get(f"/api/topics/{p.topic}/files/{late['id']}/original").content == data
        assert client.get(f"/api/topics/{p.topic}/files/{late['id']}/markdown").status_code == 409
        assert ok(client.get(f"/api/topics/{p.topic}/files"))["files"] == files

        retried = upload_pdf(client, p.topic, data, "late.pdf")
        assert retried["status"] == "ready" and retried["id"] != late["id"]


def _chat_outcome(client, p: Prepared) -> tuple:
    view = versions(client, p.topic)
    last = view["messages"][-1]
    return (
        [message["role"] for message in view["messages"]][2:],
        last.get("incomplete", False),
        _traces(client, p.topic)[0]["status"],
    )


GENERATIONS = {
    "chat": (
        lambda p: (f"/api/topics/{p.topic}/chat", chat_body("Fault?")),
        lambda client, p: _chat_outcome(client, p),
        {fault: (["user", "assistant"], True, "error") for fault in ("raise", "error", "eof")},
    ),
    "summary": (
        lambda p: (_summary_path(p), generation_body(p.revision)),
        lambda client, p: (
            _section(client, p)["latest_attempt"]["status"],
            _section(client, p)["last_summary"]["content"],
        ),
        {fault: ("error", "<previous>") for fault in ("raise", "error", "eof")},
    ),
    "prerequisites": (
        lambda p: (_prerequisites_path(p), generation_body(p.revision)),
        lambda client, p: (
            [attempt["status"] for attempt in _prerequisites(client, p)["attempts"]],
            ok(client.get("/api/profile/proficiency"))["entries"],
        ),
        {fault: (["error"], []) for fault in ("raise", "error", "eof")},
    ),
}


@pytest.mark.parametrize("fault", ["raise", "error", "eof"])
@pytest.mark.parametrize("kind", sorted(GENERATIONS))
def test_provider_faults_end_the_stream_visibly_save_the_documented_record_and_release_the_topic(prepared, kind, fault):
    request, outcome, expected = GENERATIONS[kind]
    gateway = ScriptedGateway(faults={kind: fault})
    with running(prepared.ws, gateway) as client:
        path, body = request(prepared)
        status, events = stream(client, path, body)
        assert status == 200
        assert events[-1]["type"] == "error" and events[-1]["message"]
        assert "Traceback" not in events[-1]["message"]
        assert not [event for event in events if event["type"] == "done"]
        if kind != "chat":
            assert events[-1]["attempt_id"] == events[0]["attempt_id"]

        assert not client.app.state.deps.locks[prepared.topic].locked(), (
            "failed reply must release its lease before reads"
        )
        observed = outcome(client, prepared)
        want = tuple(prepared.summary if part == "<previous>" else part for part in expected[fault])
        assert observed == want

        gateway.faults.clear()
        path, body = request(prepared)
        status, events = stream(client, path, body)
        assert (status, events[-1]["type"]) == (200, "done"), "a failed generation must not leave the topic busy"
    assert gateway.closed_streams == len(gateway.requests), "every provider stream is closed"


@pytest.mark.parametrize("fault", ["raise", "error", "eof"])
def test_a_failed_progress_draft_saves_nothing_and_releases_the_topic(prepared, fault):
    p = prepared
    gateway = ScriptedGateway(faults={"progress": fault})
    with running(p.ws, gateway) as client:
        before = ok(client.get(f"/api/topics/{p.topic}/progress"))
        view = versions(client, p.topic)
        failed = _draft(client, p.topic, view, 2)
        assert failed.status_code >= 400 and isinstance(failed.json()["detail"], str)
        assert "Traceback" not in failed.json()["detail"]
        assert ok(client.get(f"/api/topics/{p.topic}/progress")) == before

        gateway.faults.clear()
        assert _draft(client, p.topic, view, 2).status_code == 200
        saved = client.put(f"/api/topics/{p.topic}/progress", json={"expected_revision": 0, "progress": "Noted."})
        assert ok(saved)["revision"] == 1


class NonFiniteEmbeddings(ScriptedGateway):
    async def embed_texts(self, texts, model, *, generation_lock):
        async with generation_lock:
            self.embed_calls += 1
            return [[float("nan")] + [float("inf")] * 15 for _ in texts]


def test_non_finite_embeddings_never_reach_the_index_and_chat_falls_back_to_the_document_text(tmp_path):
    ws = workspace(tmp_path / "degraded", "Synthetic recovery policy.")
    gateway = NonFiniteEmbeddings()
    with running(ws, gateway) as client:
        topic = create_topic(client, "Degraded")
        record = upload_pdf(client, topic)
        assert (record["status"], record["index_status"]) == ("ready", "error")
        assert gateway.embed_calls >= 1
        assert "calibration constant" in client.get(f"/api/topics/{topic}/files/{record['id']}/markdown").text

        trace = client.post(
            f"/api/topics/{topic}/retrieval/trace", json={"query": "calibration constant", "file_ids": [record["id"]]}
        )
        assert trace.status_code == 409 and trace.json() == {"detail": "paper.pdf is not indexed."}

        status, events = stream(
            client, f"/api/topics/{topic}/chat", chat_body("What is the constant?", file_ids=[record["id"]])
        )
        assert (status, events[-1]["type"]) == (200, "done")
        assert "The calibration constant is exactly 42." in str(gateway.requests[-1].messages)

    with running(ws, ScriptedGateway()) as client:
        assert client.get(f"/api/topics/{topic}/files").json()["files"][0]["index_status"] == "error"


def test_disconnect_mid_reply_keeps_partial_text_cancels_the_trace_and_frees_the_topic(prepared):
    p = prepared
    gateway = ScriptedGateway(faults={"chat": "hold"})

    async def run() -> None:
        app = build_app(p.ws, gateway)
        async with async_client(app) as client:
            try:
                chunks = await disconnect_after_first_chunk(
                    app, f"/api/topics/{p.topic}/chat", chat_body("Leaving early.")
                )
            finally:
                gateway.release.set()
            assert ndjson(b"".join(chunks).decode())[0]["type"] == "thinking"
            status = (await client.post(f"/api/topics/{p.topic}/chat", json=chat_body("Back again."))).status_code
            assert status == 200, "the disconnected reply must release the topic lease"

    asyncio.run(run())
    assert gateway.closed_streams == len(gateway.requests)

    with running(p.ws, ScriptedGateway()) as client:
        view = versions(client, p.topic, "default")
        messages = view["messages"]
        early = next(index for index, message in enumerate(messages) if message["content"] == "Leaving early.")
        assert messages[early]["chat_operation"]["status"] == "incomplete"
        partial = messages[early + 1]
        assert partial["role"] == "assistant" and partial["incomplete"] is True
        assert partial["content"], "streamed text published before the disconnect is kept"
        cancelled = [trace["status"] for trace in _traces(client, p.topic)]
        assert cancelled.count("cancelled") == 1 and "started" not in cancelled


def test_disconnect_mid_summary_keeps_the_previous_summary_and_frees_the_topic(prepared):
    p = prepared
    gateway = ScriptedGateway(faults={"summary": "hold"})

    async def run() -> None:
        app = build_app(p.ws, gateway)
        async with async_client(app) as client:
            try:
                chunks = await disconnect_after_first_chunk(app, _summary_path(p), generation_body(p.revision))
            finally:
                gateway.release.set()
            assert ndjson(b"".join(chunks).decode())[0]["type"] == "started"
            section_url = f"/api/topics/{p.topic}/files/{p.file_id}/map/sections/{p.section_id}"
            section = (await client.get(section_url)).json()["section"]
            assert section["latest_attempt"]["status"] == "cancelled"
            assert section["latest_attempt"]["content"], "partial attempt text is retained"
            assert section["last_summary"]["content"] == p.summary
            again = await client.post(_summary_path(p), json=generation_body(p.revision))
            assert ndjson(again.text)[-1]["type"] == "done"

    asyncio.run(run())
    assert gateway.closed_streams == len(gateway.requests)


def test_late_summary_publication_error_keeps_attempt_identity_and_releases_topic(prepared, monkeypatch):
    from lab.workflows import summary_publication

    original = summary_publication.write_summary_attempt

    def save_then_lose_acknowledgement(store, topic, file_id, attempt, **kwargs):
        result = original(store, topic, file_id, attempt, **kwargs)
        if attempt["status"] == "completed":
            raise OSError("synthetic acknowledgement failure")
        return result

    monkeypatch.setattr(summary_publication, "write_summary_attempt", save_then_lose_acknowledgement)
    gateway = ScriptedGateway()
    with running(prepared.ws, gateway) as client:
        status, events = stream(client, _summary_path(prepared), generation_body(prepared.revision))
        assert status == 200
        terminal = [event for event in events if event["type"] in {"done", "error"}]
        assert len(terminal) == 1 and terminal[0]["type"] == "error"
        assert terminal[0]["attempt_id"] == events[0]["attempt_id"]
        assert "synthetic acknowledgement" not in terminal[0]["message"]
        assert not client.app.state.deps.locks[prepared.topic].locked()
        assert client.get("/api/health").status_code == 200
    assert gateway.closed_streams == len(gateway.requests) == 1


def test_new_summary_rejects_marker_left_open_at_line_break(prepared):
    gateway = ScriptedGateway(outputs={"summary": "Malformed [S0\nOtherwise cited [S1]."})
    with running(prepared.ws, gateway) as client:
        status, events = stream(client, _summary_path(prepared), generation_body(prepared.revision))
        assert status == 200
        assert events[-1]["type"] == "error"
        assert events[-1]["attempt_id"] == events[0]["attempt_id"]
        assert not [event for event in events if event["type"] == "done"]
        assert not client.app.state.deps.locks[prepared.topic].locked()
        section = _section(client, prepared)
        assert section["latest_attempt"]["status"] == "error"
        assert section["last_summary"]["content"] == prepared.summary


def test_graph_failure_after_saved_summary_reports_the_published_attempt(prepared, monkeypatch):
    from lab.workflows import summary as workflow

    publish = workflow.validate_and_publish

    async def fail_after_publication(state, runtime):
        await publish(state, runtime)
        raise RuntimeError("synthetic post-publication graph failure")

    monkeypatch.setattr(workflow, "validate_and_publish", fail_after_publication)
    with running(prepared.ws, ScriptedGateway()) as client:
        status, events = stream(client, _summary_path(prepared), generation_body(prepared.revision))
        assert status == 200
        assert events[-1] == {
            "type": "error",
            "attempt_id": events[0]["attempt_id"],
            "message": "The summary was saved, but a workflow error occurred afterward.",
        }
        assert not [event for event in events if event["type"] == "done"]
        assert not client.app.state.deps.locks[prepared.topic].locked()
        saved = _section(client, prepared)
        assert saved["latest_attempt"]["status"] == "completed"
        assert saved["last_summary"]["id"] == events[0]["attempt_id"]
