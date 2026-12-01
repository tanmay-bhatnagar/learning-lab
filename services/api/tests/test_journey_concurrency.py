"""Concurrency journeys: overlapping requests on one backend leave one consistent, explainable state.

Requests run concurrently on a single event loop. A scripted gateway parks a reply mid-generation, so every
overlap is deterministic: requests issued while it is parked meet a held topic lease and generation lock.
"""

from __future__ import annotations

import asyncio
import shutil
from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.journeys import (
    CONTEXT_LIMIT,
    MODEL,
    ScriptedGateway,
    Workspace,
    async_client,
    build_app,
    build_map,
    chat_body,
    create_topic,
    generation_body,
    ndjson,
    new_request_id,
    running,
    select_cv,
    selection,
    stream,
    synthetic_cv_parser,
    synthetic_pdf,
    upload_cv,
    upload_pdf,
    versions,
    wait_for,
    workspace,
)

BUSY = {"detail": "This topic is busy. Wait for its current upload or reply to finish."}
PARKED = 0.1


@dataclass(frozen=True)
class Prepared:
    ws: Workspace
    topic: str
    other: str
    file_id: str
    revision: str
    section_id: str


@pytest.fixture(scope="module")
def template(tmp_path_factory) -> Prepared:
    ws = workspace(tmp_path_factory.mktemp("concurrency") / "template", "Synthetic concurrency policy.")
    with running(ws, ScriptedGateway()) as client:
        topic = create_topic(client, "Alpha")
        other = create_topic(client, "Beta")
        file_id = upload_pdf(client, topic)["id"]
        outline = build_map(client, topic, file_id)
        select_cv(client, upload_cv(client)["id"])
        status, events = stream(client, f"/api/topics/{topic}/chat", chat_body("First question?"))
        assert status == 200 and events[-1]["type"] == "done"
    return Prepared(ws, topic, other, file_id, outline["revision"], outline["sections"][0]["id"])


@pytest.fixture
def prepared(template: Prepared, tmp_path: Path) -> Prepared:
    shutil.copytree(template.ws.base, tmp_path / "live")
    return Prepared(**{**template.__dict__, "ws": Workspace(tmp_path / "live")})


async def _still_waiting(task: asyncio.Task) -> bool:
    done, _ = await asyncio.wait({task}, timeout=PARKED)
    return not done


async def _view(client, topic: str, conversation: str = "default") -> dict:
    response = await client.get(f"/api/topics/{topic}/conversations/{conversation}/messages?include_versions=true")
    assert response.status_code == 200, response.text
    return response.json()


def _done(response) -> bool:
    return response.status_code == 200 and ndjson(response.text)[-1]["type"] == "done"


def test_a_running_reply_rejects_same_topic_writers_and_saves_exactly_one_turn(prepared):
    p = prepared
    gateway = ScriptedGateway(faults={"chat": "hold"})

    async def run() -> None:
        async with async_client(build_app(p.ws, gateway)) as client:
            before = await _view(client, p.topic)
            reply = asyncio.create_task(client.post(f"/api/topics/{p.topic}/chat", json=chat_body("Second question?")))
            await wait_for(gateway.started)
            try:
                section = f"/api/topics/{p.topic}/files/{p.file_id}/map/sections/{p.section_id}"
                group = before["versions"][0]
                writers = {
                    "chat": client.post(f"/api/topics/{p.topic}/chat", json=chat_body("Overlapping?")),
                    "summary": client.post(f"{section}/summary", json=generation_body(p.revision)),
                    "prerequisites": client.post(f"{section}/prerequisites", json=generation_body(p.revision)),
                    "progress": client.put(
                        f"/api/topics/{p.topic}/progress", json={"expected_revision": 0, "progress": "Racing."}
                    ),
                    "path": client.put(
                        f"/api/topics/{p.topic}/path",
                        json={
                            "path_id": group["alternatives"][0]["path_id"],
                            "session_revision": before["session_revision"],
                        },
                    ),
                    "reprocess": client.post(
                        f"/api/topics/{p.topic}/reprocess",
                        json={
                            "request_id": new_request_id(),
                            "target_message_id": group["question_message_id"],
                            **selection(before),
                            "question": "Rephrased first question?",
                            "file_ids": [],
                            "model": MODEL,
                            "context_limit": CONTEXT_LIMIT,
                            "extra_search": False,
                        },
                    ),
                }
                rejected = {name: await request for name, request in writers.items()}
                assert {name: (r.status_code, r.json()) for name, r in rejected.items()} == {
                    name: (409, BUSY) for name in writers
                }

                for read in (
                    f"/api/topics/{p.topic}",
                    f"/api/topics/{p.topic}/files",
                    f"/api/topics/{p.topic}/files/{p.file_id}/map",
                    f"/api/topics/{p.topic}/progress",
                    f"/api/topics/{p.topic}/query-traces",
                    "/api/profile",
                ):
                    assert (await client.get(read)).status_code == 200, read
            finally:
                gateway.release.set()
            assert _done(await reply)

            after = await _view(client, p.topic)
            contents = [message["content"] for message in after["messages"]]
            assert contents[: len(before["messages"])] == [m["content"] for m in before["messages"]]
            assert contents[len(before["messages"]) :] == ["Second question?", contents[-1]]
            assert len(after["versions"]) == len(before["versions"]) + 1, "a rejected reprocess adds no alternative"
            traces = (await client.get(f"/api/topics/{p.topic}/query-traces")).json()["traces"]
            assert sorted(trace["status"] for trace in traces) == ["completed", "completed", "rejected", "rejected"]
            assert _done(await client.post(f"/api/topics/{p.topic}/chat", json=chat_body("Third?", **selection(after))))

    asyncio.run(run())


def test_queued_reads_and_edits_apply_after_the_running_reply_finishes(prepared):
    p = prepared
    gateway = ScriptedGateway(faults={"chat": "hold"})

    async def run() -> None:
        async with async_client(build_app(p.ws, gateway)) as client:
            reply = asyncio.create_task(client.post(f"/api/topics/{p.topic}/chat", json=chat_body("Queued behind?")))
            await wait_for(gateway.started)
            try:
                history = asyncio.create_task(client.get(f"/api/topics/{p.topic}/messages"))
                goal = asyncio.create_task(
                    client.put(f"/api/topics/{p.topic}/learning-goal", json={"learning_goal": "Queued goal."})
                )
                assert await _still_waiting(history), "message reads wait so finalization is visible"
                assert not goal.done()
            finally:
                gateway.release.set()
            assert _done(await reply)
            messages = (await history).json()["messages"]
            assert [m["role"] for m in messages][-2:] == ["user", "assistant"]
            assert messages[-2]["content"] == "Queued behind?" and not messages[-1].get("incomplete")
            assert (await goal).status_code == 200
            topic = (await client.get(f"/api/topics/{p.topic}")).json()
            assert topic["learning_goal"] == "Queued goal."

    asyncio.run(run())


def test_archiving_during_a_reply_waits_for_the_answer_to_be_saved(prepared):
    p = prepared
    gateway = ScriptedGateway(faults={"chat": "hold"}, outputs={"chat": "Saved before the archive."})

    async def run() -> None:
        async with async_client(build_app(p.ws, gateway)) as client:
            reply = asyncio.create_task(client.post(f"/api/topics/{p.topic}/chat", json=chat_body("Before archive?")))
            await wait_for(gateway.started)
            try:
                archive = asyncio.create_task(client.delete(f"/api/topics/{p.topic}"))
                assert await _still_waiting(archive)
            finally:
                gateway.release.set()
            assert _done(await reply)
            assert (await archive).status_code == 200
            assert (await client.get(f"/api/topics/{p.topic}")).status_code == 404

    asyncio.run(run())
    saved = (p.ws.topic_dir(p.topic) / "session.json").read_text(encoding="utf-8")
    assert "Before archive?" in saved and "Saved before the archive." in saved


def test_other_topics_are_admitted_while_one_generates_and_generation_is_serialized(prepared):
    p = prepared
    gateway = ScriptedGateway(faults={"chat": "hold"}, outputs={"chat": lambda request: "Answer."})

    async def run() -> None:
        async with async_client(build_app(p.ws, gateway)) as client:
            alpha = asyncio.create_task(client.post(f"/api/topics/{p.topic}/chat", json=chat_body("Alpha?")))
            await wait_for(gateway.started)
            gateway.faults.clear()
            try:
                beta = asyncio.create_task(client.post(f"/api/topics/{p.other}/chat", json=chat_body("Beta?")))
                assert await _still_waiting(beta), "Beta is admitted, then waits for the shared model"
                assert gateway.closed_streams == 0
            finally:
                gateway.release.set()
            assert _done(await alpha) and _done(await beta)
            for topic, question in ((p.topic, "Alpha?"), (p.other, "Beta?")):
                assert [m["content"] for m in (await _view(client, topic))["messages"]][-2:] == [question, "Answer."]

    asyncio.run(run())
    assert [request.kind for request in gateway.requests] == ["chat", "chat"]
    assert "Alpha?" in str(gateway.requests[0].messages) and "Beta?" in str(gateway.requests[1].messages)


def test_parallel_uploads_to_one_topic_are_serialized_without_losing_records(prepared):
    p = prepared
    tags = [f"part{index}" for index in range(4)]

    async def run() -> list:
        async with async_client(build_app(p.ws, ScriptedGateway())) as client:
            uploads = [
                client.post(
                    f"/api/topics/{p.topic}/files",
                    files={"file": (f"{tag}.pdf", synthetic_pdf(tag), "application/pdf")},
                )
                for tag in tags
            ]
            return await asyncio.gather(*uploads)

    responses = asyncio.run(run())
    assert [response.status_code for response in responses] == [201] * len(tags)
    created = [response.json() for response in responses]
    assert len({record["id"] for record in created}) == len(tags)

    with running(p.ws, ScriptedGateway()) as client:
        files = client.get(f"/api/topics/{p.topic}/files").json()["files"]
        assert sorted(record["name"] for record in files) == sorted([f"{tag}.pdf" for tag in tags] + ["paper.pdf"])
        assert {record["status"] for record in files} == {"ready"}
        for record in created:
            chunks = client.get(f"/api/topics/{p.topic}/files/{record['id']}/chunks").json()["chunks"]
            assert chunks and {chunk["file_id"] for chunk in chunks} == {record["id"]}


def _race(p: Prepared, requests) -> list:
    async def run() -> list:
        async with async_client(build_app(p.ws, ScriptedGateway())) as client:
            return await asyncio.gather(*(request(client) for request in requests))

    return asyncio.run(run())


def test_racing_optimistic_writes_accept_exactly_one_and_keep_the_winner(prepared):
    p = prepared
    texts = [f"Progress draft {index}." for index in range(5)]
    responses = _race(
        p,
        [
            lambda client, text=text: client.put(
                f"/api/topics/{p.topic}/progress", json={"expected_revision": 0, "progress": text}
            )
            for text in texts
        ],
    )
    winners = [text for text, response in zip(texts, responses, strict=True) if response.status_code == 200]
    assert len(winners) == 1 and sorted(r.status_code for r in responses) == [200] + [409] * 4

    concepts = [f"concept {index}" for index in range(5)]
    entries = _race(
        p,
        [
            lambda client, concept=concept: client.post(
                "/api/profile/proficiency/entries",
                json={"expected_revision": 0, "concept": concept, "comfort": "new"},
            )
            for concept in concepts
        ],
    )
    assert sorted(response.status_code for response in entries) == [201] + [409] * 4

    with running(p.ws, ScriptedGateway()) as client:
        progress = client.get(f"/api/topics/{p.topic}/progress").json()
        assert (progress["revision"], progress["progress"]) == (1, winners[0])
        saved = client.get("/api/profile/proficiency").json()
        assert saved["revision"] == 1 and len(saved["entries"]) == 1


def test_parallel_creation_of_topics_and_conversations_loses_nothing(prepared):
    p = prepared
    conversations = _race(
        p,
        [
            lambda client, index=index: client.post(
                f"/api/topics/{p.topic}/conversations", json={"title": f"Thread {index}"}
            )
            for index in range(8)
        ],
    )
    topics = _race(p, [lambda client: client.post("/api/topics", json={"name": "Twin"}) for _ in range(5)])
    assert {response.status_code for response in conversations} == {200}
    assert {response.status_code for response in topics} == {201}

    with running(p.ws, ScriptedGateway()) as client:
        listed = client.get(f"/api/topics/{p.topic}/conversations").json()["conversations"]
        created = {response.json()["id"] for response in conversations}
        assert len(created) == 8 and created <= {conversation["id"] for conversation in listed}
        twins = {topic["id"] for topic in client.get("/api/topics").json()["topics"] if topic["name"] == "Twin"}
        assert twins == {response.json()["id"] for response in topics} and len(twins) == 5


def test_parallel_cv_uploads_with_one_filename_never_overwrite_each_other(prepared):
    p = prepared
    bodies = [f"CV revision {index}".encode() for index in range(3)]
    responses = _race(
        p,
        [
            lambda client, body=body: client.post(
                "/api/profile/cvs", files={"file": ("twin_cv.pdf", b"%PDF-1.7\n" + body, "application/pdf")}
            )
            for body in bodies
        ],
    )
    assert sorted(response.status_code for response in responses) == [201, 409, 409]
    winner = next(index for index, response in enumerate(responses) if response.status_code == 201)
    assert {response.json()["detail"] for response in responses if response.status_code == 409} == {
        "A file with the same filename already exists. Choose a different name."
    }

    with running(p.ws, ScriptedGateway(), profile_parser=synthetic_cv_parser) as client:
        cvs = [cv for cv in client.get("/api/profile").json()["cvs"] if "twin_cv" in cv["original_name"]]
        assert len(cvs) == 1
        stored = (p.ws.profile / "CVs" / cvs[0]["original_name"]).read_bytes()
        assert stored == b"%PDF-1.7\n" + bodies[winner], "losers never overwrite the accepted CV"


def test_lifespan_shutdown_cancels_a_held_reply_and_releases_resources(prepared):
    p = prepared
    gateway = ScriptedGateway(faults={"chat": "hold"})
    app = build_app(p.ws, gateway)

    async def run():
        manager = async_client(app)
        client = await manager.__aenter__()
        reply = asyncio.create_task(client.post(f"/api/topics/{p.topic}/chat", json=chat_body("Shutdown?")))
        try:
            await wait_for(gateway.started)
            await asyncio.wait_for(manager.__aexit__(None, None, None), timeout=5)
            response = await asyncio.wait_for(reply, timeout=5)
            assert response.status_code == 200
            assert not app.state.deps.locks[p.topic].locked()
            assert not app.state.deps.model_generation_lock.locked()
            assert not app.state.deps.active_runs._runs
            assert gateway.closed_streams == 1
        finally:
            gateway.release.set()
            if not reply.done():
                reply.cancel()
                await asyncio.gather(reply, return_exceptions=True)

    asyncio.run(run())
    with running(p.ws, ScriptedGateway()) as client:
        saved = versions(client, p.topic)["messages"]
        assert saved[-2]["content"] == "Shutdown?"
        assert saved[-1]["incomplete"] is True


def test_concurrent_reprocess_replay_never_dispatches_a_second_generation(prepared):
    p = prepared
    gateway = ScriptedGateway(faults={"chat": "hold"})

    async def run():
        async with async_client(build_app(p.ws, gateway)) as client:
            before = await _view(client, p.topic)
            body = {
                "request_id": new_request_id(),
                "target_message_id": before["messages"][0]["id"],
                **selection(before),
                "question": "One accepted revision?",
                "file_ids": [],
                "model": MODEL,
                "context_limit": CONTEXT_LIMIT,
                "extra_search": False,
            }
            url = f"/api/topics/{p.topic}/reprocess"
            first = asyncio.create_task(client.post(url, json=body))
            await wait_for(gateway.started)
            try:
                overlaps = await asyncio.gather(*(client.post(url, json=body) for _ in range(3)))
                assert all(response.status_code == 200 for response in overlaps)
                assert all(response.json()["already_accepted"] for response in overlaps)
                assert {response.json()["status"] for response in overlaps} == {"running"}
                assert len({response.json()["operation_id"] for response in overlaps}) == 1
                running_id = overlaps[0].json()["operation_id"]
                assert len(gateway.requests) == 1
            finally:
                gateway.release.set()
            assert _done(await asyncio.wait_for(first, timeout=5))
            after = await _view(client, p.topic)
            replays = await asyncio.gather(*(client.post(url, json=body) for _ in range(3)))
            assert all(response.status_code == 200 for response in replays)
            assert all(response.json()["already_accepted"] for response in replays)
            assert {response.json()["status"] for response in replays} == {"completed"}
            assert {response.json()["operation_id"] for response in replays} == {running_id}
            assert after["messages"][-2]["chat_operation"]["operation_id"] == running_id
            assert len(gateway.requests) == 1
            assert await _view(client, p.topic) == after

    asyncio.run(run())
