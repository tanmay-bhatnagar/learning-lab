from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

from docling_core.types.doc import DoclingDocument
from fastapi.testclient import TestClient
import pytest

from lab.storage import Store, write_json
from lab.web.app import create_app
from tests.fakes import FakeModel


class SummaryFakeModel(FakeModel):
    def __init__(
        self,
        output: str = "A synthetic statement [S1].",
        behavior: str = "done",
        actual_model: str | None = None,
    ):
        super().__init__()
        self.output = output
        self.behavior = behavior
        self.actual_model = actual_model
        self.summary_requests: list[dict[str, object]] = []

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
        self.summary_requests.append(
            {
                "messages": messages,
                "model": model,
                "think": think,
                "context_limit": context_limit,
                "context_metadata": context_metadata,
                "generation_lock": generation_lock,
            }
        )

        async def events() -> AsyncIterator[dict]:
            async with generation_lock:
                yield {"type": "thinking", "text": "checking sources"}
                yield {"type": "token", "text": self.output}
                if self.behavior == "error":
                    yield {"type": "error", "message": "synthetic provider failure"}
                    return
                if self.behavior == "eof":
                    return
                yield {
                    "type": "done",
                    "context": {"used": 500, "limit": context_limit, "estimated": False},
                    "model": self.actual_model or model,
                }

        return events()


class BlockingSummaryModel(SummaryFakeModel):
    def __init__(self):
        super().__init__()
        self.stream_requested = asyncio.Event()
        self.entered_generation = asyncio.Event()
        self.release_generation = asyncio.Event()

    def stream_chat(self, messages, model, think, context_limit, context_metadata=None, *, generation_lock):
        self.summary_requests.append({"generation_lock": generation_lock})
        self.stream_requested.set()

        async def events():
            async with generation_lock:
                self.entered_generation.set()
                yield {"type": "token", "text": "Partial finding [S1]."}
                await self.release_generation.wait()
                yield {"type": "done", "model": model}

        return events()


def _client(tmp_path, *, model: SummaryFakeModel | None = None, policy: str = "Synthetic full runtime policy."):
    root = tmp_path / "Learning"
    policy_path = tmp_path / "runtime-policy.md"
    policy_path.write_text(policy, encoding="utf-8")
    backend = model or SummaryFakeModel()
    app = create_app(
        root,
        tmp_path / "state" / "settings.json",
        model_backend=backend,
        runtime_policy_path=policy_path,
    )
    client = TestClient(app)
    store: Store = app.state.deps.store
    topic = store.create("Synthetic summary test")["id"]
    topic_path = store.topic(topic)
    write_json(topic_path / "topic.json", {"id": topic, "name": "Synthetic", "learning_goal": "PRIVATE GOAL SENTINEL"})
    document = DoclingDocument(name="Synthetic summary paper")
    heading = document.add_heading("Methods", level=1)
    document.add_text(label="text", text="Synthetic method source text.", parent=heading)
    (topic_path / "paper.pdf").write_bytes(b"%PDF-1.7 synthetic only")
    write_json(topic_path / "paper.docling.json", document.export_to_dict())
    write_json(
        topic_path / "files.json",
        [
            {
                "id": "paper-1",
                "name": "Synthetic paper.pdf",
                "original_name": "paper.pdf",
                "docling_name": "paper.docling.json",
                "parser": "docling",
                "status": "ready",
            }
        ],
    )
    store.save_session(topic, {"messages": [{"role": "user", "content": "PRIVATE HISTORY SENTINEL"}]})
    outline = client.post(f"/api/topics/{topic}/files/paper-1/map").json()["map"]
    return client, store, topic, outline, backend


def _summary_url(topic: str, revision: str, section_id: str) -> str:
    return f"/api/topics/{topic}/files/paper-1/map/sections/{section_id}/summary"


def _events(response) -> list[dict[str, object]]:
    return [json.loads(line) for line in response.text.splitlines() if line]


def test_summary_stream_uses_fresh_policy_and_complete_source_without_chat_context(tmp_path):
    client, store, topic, outline, model = _client(tmp_path)
    section = outline["sections"][0]
    response = client.post(
        _summary_url(topic, outline["revision"], section["id"]),
        json={"revision": outline["revision"], "model": "fake", "context_limit": 8192, "think": False},
    )

    assert response.status_code == 200
    events = _events(response)
    assert [event["type"] for event in events] == ["started", "thinking", "token", "done"]
    assert events[0]["attempt"]["status"] == "generating"
    assert events[-1]["summary"]["content"] == "A synthetic statement [S1]."
    request = model.summary_requests[0]
    messages = request["messages"]
    assert len(messages) == 2
    assert "Synthetic full runtime policy." in messages[0]["content"]
    assert "PRIVATE HISTORY SENTINEL" not in json.dumps(messages)
    assert "PRIVATE GOAL SENTINEL" not in json.dumps(messages)
    assert "Synthetic method source text." in messages[1]["content"]
    assert request["context_metadata"]["truncated_messages"] == 0
    assert request["generation_lock"] is client.app.state.deps.model_generation_lock
    saved = client.get(f"/api/topics/{topic}/files/paper-1/map").json()["map"]["sections"][0]
    assert saved["latest_attempt"]["status"] == "completed"
    assert saved["last_summary"]["content"] == "A synthetic statement [S1]."
    assert store.file_path(topic, "paper-1.map.json").exists()
    assert not client.app.state.deps.locks[topic].locked()
    assert client.app.state.deps.active_document_map_summaries == {}


def test_oversized_full_policy_refuses_without_model_call_or_attempt(tmp_path):
    client, _, topic, outline, model = _client(tmp_path, policy="synthetic policy " * 2000)
    section = outline["sections"][0]
    response = client.post(
        _summary_url(topic, outline["revision"], section["id"]),
        json={"revision": outline["revision"], "model": "fake", "context_limit": 1024, "think": None},
    )

    assert response.status_code == 422
    assert model.summary_requests == []
    saved = client.get(f"/api/topics/{topic}/files/paper-1/map").json()["map"]["sections"][0]
    assert saved["latest_attempt"] is None


def test_failed_regeneration_preserves_previous_durable_summary(tmp_path):
    model = SummaryFakeModel()
    client, _, topic, outline, _ = _client(tmp_path, model=model)
    section = outline["sections"][0]
    url = _summary_url(topic, outline["revision"], section["id"])
    request = {"revision": outline["revision"], "model": "fake", "context_limit": 8192, "think": None}
    first = _events(client.post(url, json=request))
    assert first[-1]["type"] == "done"
    model.output = "New result with no source label."

    failed = _events(client.post(url, json=request))
    assert failed[-1]["type"] == "error"
    saved = client.get(f"/api/topics/{topic}/files/paper-1/map").json()["map"]["sections"][0]
    assert saved["latest_attempt"]["status"] == "error"
    assert saved["last_summary"]["content"] == "A synthetic statement [S1]."


def test_terminal_write_failure_never_emits_done_and_releases_topic(tmp_path, monkeypatch):
    from lab.document_map_summary_store import write_summary_attempt
    from lab.errors import CorruptData
    from tests.test_workflow_summary_execution import _patch_summary_writes

    client, _, topic, outline, model = _client(tmp_path)
    section = outline["sections"][0]

    def fail_summary_write(store, write_topic, file_id, attempt, *, summary=None):
        if summary is not None:
            raise CorruptData("synthetic durable write failure")
        return write_summary_attempt(store, write_topic, file_id, attempt)

    _patch_summary_writes(monkeypatch, fail_summary_write)
    response = client.post(
        _summary_url(topic, outline["revision"], section["id"]),
        json={"revision": outline["revision"], "model": "fake", "context_limit": 8192, "think": None},
    )

    events = _events(response)
    assert events[-1]["type"] == "error"
    assert all(event["type"] != "done" for event in events)
    state = client.get(f"/api/topics/{topic}/files/paper-1/map").json()["map"]["sections"][0]
    assert state["latest_attempt"]["status"] == "error"
    assert state["last_summary"] is None
    assert not client.app.state.deps.locks[topic].locked()
    assert client.app.state.deps.active_document_map_summaries == {}
    assert len(model.summary_requests) == 1


def test_initial_attempt_write_failure_does_not_start_model_or_leak_locks(tmp_path, monkeypatch):
    import lab.workflows.summary as summary_workflow
    from lab.errors import CorruptData

    client, _, topic, outline, model = _client(tmp_path)

    def fail_initial_write(*args, **kwargs):
        raise CorruptData("synthetic initial write failure")

    monkeypatch.setattr(summary_workflow, "write_summary_attempt", fail_initial_write)
    response = client.post(
        _summary_url(topic, outline["revision"], outline["sections"][0]["id"]),
        json={"revision": outline["revision"], "model": "fake", "context_limit": 8192, "think": None},
    )

    assert response.status_code == 500
    assert model.summary_requests == []
    assert not client.app.state.deps.locks[topic].locked()
    assert client.app.state.deps.active_document_map_summaries == {}


def test_stale_source_revision_refuses_summary_before_model_call(tmp_path):
    client, store, topic, outline, model = _client(tmp_path)
    store.file_path(topic, "paper.pdf").write_bytes(b"%PDF-1.7 changed after outline")

    response = client.post(
        _summary_url(topic, outline["revision"], outline["sections"][0]["id"]),
        json={"revision": outline["revision"], "model": "fake", "context_limit": 8192, "think": None},
    )

    assert response.status_code == 409
    assert response.json() == {"detail": "Rebuild the document map before generating a summary."}
    assert model.summary_requests == []
    assert client.app.state.deps.active_document_map_summaries == {}
    assert not client.app.state.deps.locks[topic].locked()


def test_disconnect_before_stream_starts_marks_cancelled_and_releases_topic(tmp_path):
    import lab.web.document_map_summaries as summary_routes
    from lab.web.middleware import FinalizedStreamingResponse
    from lab.web.schemas import SectionSummaryInput
    from starlette.requests import ClientDisconnect

    client, _, topic, outline, model = _client(tmp_path)
    app = client.app
    endpoint = summary_routes.router(app.state.deps).routes[0].endpoint
    section = outline["sections"][0]
    response = asyncio.run(
        endpoint(
            topic,
            "paper-1",
            section["id"],
            SectionSummaryInput(revision=outline["revision"], model="fake", context_limit=8192, think=None),
        )
    )
    assert isinstance(response, FinalizedStreamingResponse)
    assert model.summary_requests == []

    async def run_disconnect():
        async def receive():
            return {"type": "http.disconnect"}

        async def send(message):
            if message["type"] == "http.response.start":
                raise OSError("synthetic disconnect before response body")

        await response(
            {"type": "http", "asgi": {"spec_version": "2.4"}, "method": "POST", "path": "/summary", "headers": []},
            receive,
            send,
        )

    with pytest.raises(ClientDisconnect):
        asyncio.run(run_disconnect())
    saved = client.get(f"/api/topics/{topic}/files/paper-1/map").json()["map"]["sections"][0]
    assert saved["latest_attempt"]["status"] == "cancelled"
    assert not app.state.deps.locks[topic].locked()
    assert app.state.deps.active_document_map_summaries == {}


@pytest.mark.parametrize("phase", ["waiting_for_model_lock", "running_with_partial_token"])
def test_cancel_waiting_or_running_generation_closes_stream_and_releases_locks(tmp_path, phase):
    import lab.web.document_map_summaries as summary_routes
    from lab.web.schemas import SectionSummaryInput

    model = BlockingSummaryModel()
    client, _, topic, outline, _ = _client(tmp_path, model=model)
    deps = client.app.state.deps
    endpoint = summary_routes.router(deps).routes[0].endpoint
    section = outline["sections"][0]
    token_sent = asyncio.Event()

    async def scenario():
        if phase == "waiting_for_model_lock":
            await deps.model_generation_lock.acquire()
        response = await endpoint(
            topic,
            "paper-1",
            section["id"],
            SectionSummaryInput(revision=outline["revision"], model="fake", context_limit=8192, think=None),
        )

        async def receive():
            await asyncio.Event().wait()

        async def send(message):
            if message["type"] == "http.response.body" and b"Partial finding" in message.get("body", b""):
                token_sent.set()

        task = asyncio.create_task(
            response(
                {"type": "http", "asgi": {"spec_version": "2.4"}, "method": "POST", "path": "/summary", "headers": []},
                receive,
                send,
            )
        )
        await asyncio.wait_for(model.stream_requested.wait(), timeout=1)
        if phase == "running_with_partial_token":
            await asyncio.wait_for(token_sent.wait(), timeout=1)
        else:
            assert not model.entered_generation.is_set()
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        if phase == "waiting_for_model_lock":
            deps.model_generation_lock.release()

    asyncio.run(scenario())
    section = client.get(f"/api/topics/{topic}/files/paper-1/map").json()["map"]["sections"][0]
    assert section["latest_attempt"]["status"] == "cancelled"
    if phase == "running_with_partial_token":
        assert section["latest_attempt"]["content"] == "Partial finding [S1]."
    else:
        assert section["latest_attempt"]["content"] == ""
    assert section["last_summary"] is None
    assert not deps.locks[topic].locked()
    assert not deps.model_generation_lock.locked()
    assert deps.active_document_map_summaries == {}


def test_map_read_recovers_abandoned_generating_attempt(tmp_path):
    from lab.document_map_summary_store import write_summary_attempt
    from lab.section_summary import build_section_summary_plan

    client, store, topic, outline, _ = _client(tmp_path)
    section = outline["sections"][0]
    plan = build_section_summary_plan(
        outline,
        section["id"],
        runtime_policy="Synthetic full runtime policy.",
        model="fake",
        context_limit=8192,
        think=None,
        attempt_id="abandoned-attempt",
        started_at="2026-10-05T00:00:00+00:00",
    )
    write_summary_attempt(store, topic, "paper-1", plan["attempt"])

    recovered = client.get(f"/api/topics/{topic}/files/paper-1/map").json()["map"]["sections"][0]
    assert recovered["latest_attempt"]["status"] == "interrupted"
    assert recovered["latest_attempt"]["error"] == "Generation ended before completion. Retry the summary."


@pytest.mark.parametrize(
    ("attempt_field", "summary_field", "replacement"),
    [
        (None, "model", "different-model"),
        (None, "context_limit", 4096),
        (None, "think", True),
        (None, "policy_sha256", "0" * 64),
        (None, "created_at", "2026-10-05T00:00:02+00:00"),
    ],
)
def test_map_read_rejects_conflicting_completion_provenance(tmp_path, attempt_field, summary_field, replacement):
    client, store, topic, outline, _ = _client(tmp_path)
    section_id = outline["sections"][0]["id"]
    client.post(
        _summary_url(topic, outline["revision"], section_id),
        json={"revision": outline["revision"], "model": "fake", "context_limit": 8192, "think": None},
    )
    record = client.get(f"/api/topics/{topic}/files/paper-1/map").json()["map"]
    section = record["sections"][0]
    if attempt_field is not None:
        section["latest_attempt"][attempt_field] = replacement
    section["last_summary"][summary_field] = replacement
    write_json(store.file_path(topic, "paper-1.map.json"), record)

    response = client.get(f"/api/topics/{topic}/files/paper-1/map")
    assert response.status_code == 500
    assert response.json() == {"detail": "Completed section-summary and attempt provenance disagree."}


def test_attempt_preserves_requested_model_while_summary_records_actual_model(tmp_path):
    model = SummaryFakeModel(actual_model="qwen3.5:4b-q8_0")
    client, _, topic, outline, _ = _client(tmp_path, model=model)
    section_id = outline["sections"][0]["id"]
    response = client.post(
        _summary_url(topic, outline["revision"], section_id),
        json={"revision": outline["revision"], "model": "qwen-alias", "context_limit": 8192, "think": None},
    )
    assert _events(response)[-1]["type"] == "done"
    section = client.get(f"/api/topics/{topic}/files/paper-1/map").json()["map"]["sections"][0]
    assert section["latest_attempt"]["model"] == "qwen-alias"
    assert section["latest_attempt"]["actual_model"] == "qwen3.5:4b-q8_0"
    assert section["last_summary"]["model"] == "qwen3.5:4b-q8_0"


class ScriptedSummaryModel(SummaryFakeModel):
    """Replays provider events; an exception instance in the script is raised at that point."""

    def __init__(self, script: list[object]):
        super().__init__()
        self.script = script

    def stream_chat(self, messages, model, think, context_limit, context_metadata=None, *, generation_lock):
        self.summary_requests.append(
            {
                "messages": messages,
                "model": model,
                "think": think,
                "context_limit": context_limit,
                "context_metadata": context_metadata,
            }
        )
        script = list(self.script)

        async def events():
            async with generation_lock:
                for event in script:
                    if isinstance(event, BaseException):
                        raise event
                    yield event

        return events()


def _body(outline: dict[str, object], **overrides: object) -> dict[str, object]:
    return {"revision": outline["revision"], "model": "fake", "context_limit": 8192, "think": None, **overrides}


def _saved_section(client: TestClient, topic: str) -> dict[str, object]:
    return client.get(f"/api/topics/{topic}/files/paper-1/map").json()["map"]["sections"][0]


def _same_attempt(event_attempt: dict[str, object], saved_attempt: dict[str, object]) -> None:
    from datetime import datetime

    timestamps = ("started_at", "finished_at")
    assert {k: v for k, v in event_attempt.items() if k not in timestamps} == {
        k: v for k, v in saved_attempt.items() if k not in timestamps
    }
    for key in timestamps:
        assert datetime.fromisoformat(event_attempt[key]) == datetime.fromisoformat(saved_attempt[key])


def _assert_released(client: TestClient, topic: str) -> None:
    deps = client.app.state.deps
    assert not deps.locks[topic].locked()
    assert not deps.model_generation_lock.locked()
    assert deps.active_document_map_summaries == {}


PRIVATE_PROVIDER_DETAIL = "PRIVATE PROVIDER DETAIL"
STREAM_FAILURES = {
    "provider_error": (
        [{"type": "token", "text": "Partial [S1]."}, {"type": "error", "message": "synthetic provider failure"}],
        "synthetic provider failure",
    ),
    "provider_error_without_message": (
        [{"type": "token", "text": "Partial [S1]."}, {"type": "error", "message": ""}],
        "The model could not complete this summary.",
    ),
    "premature_eof": ([{"type": "token", "text": "Partial [S1]."}], "The model stream ended before completion."),
    "non_text_token": ([{"type": "token", "text": 5}], "The model stream returned malformed text."),
    "unsupported_event": (
        [{"type": "token", "text": "Partial [S1]."}, {"type": "tool_call"}],
        "The model stream returned an unsupported event.",
    ),
    "provider_exception": (
        [{"type": "token", "text": "Partial [S1]."}, RuntimeError(PRIVATE_PROVIDER_DETAIL)],
        "The section summary could not be completed.",
    ),
    "thinking_only": (
        [{"type": "thinking", "text": "Private reasoning [S1]."}, {"type": "done", "model": "fake"}],
        "The model returned an empty section summary.",
    ),
    "whitespace_only": (
        [{"type": "token", "text": "  \n "}, {"type": "done", "model": "fake"}],
        "The model returned an empty section summary.",
    ),
    "no_label": (
        [{"type": "token", "text": "A claim without a citation."}, {"type": "done", "model": "fake"}],
        "The summary did not include source labels; retry to produce verifiable citations.",
    ),
    "zero_label": (
        [{"type": "token", "text": "Supported [S1], fabricated [S0]."}, {"type": "done", "model": "fake"}],
        "The summary contains a malformed source label; retry the summary.",
    ),
    "unknown_label": (
        [{"type": "token", "text": "Cites a missing unit [S9]."}, {"type": "done", "model": "fake"}],
        "The summary cited unknown source label [S9]; retry the summary.",
    ),
    "marker_open_at_line_break": (
        [{"type": "token", "text": "Unterminated [S0\nthen supported [S1]."}, {"type": "done", "model": "fake"}],
        "The summary contains a malformed source label; retry the summary.",
    ),
}


@pytest.mark.parametrize("case", sorted(STREAM_FAILURES))
def test_every_stream_or_validation_failure_publishes_one_error_and_no_summary(tmp_path, case):
    script, message = STREAM_FAILURES[case]
    model = ScriptedSummaryModel(script)
    client, _, topic, outline, _ = _client(tmp_path, model=model)
    section = outline["sections"][0]

    response = client.post(_summary_url(topic, outline["revision"], section["id"]), json=_body(outline))

    assert response.status_code == 200
    events = _events(response)
    assert events[0]["type"] == "started"
    assert [event["type"] for event in events[1:-1]] == [
        item["type"] for item in script if isinstance(item, dict) and item["type"] in {"token", "thinking"}
    ][: len(events) - 2]
    terminal = events[-1]
    assert terminal["type"] == "error"
    assert terminal["message"] == message
    assert {event["attempt_id"] for event in events} == {events[0]["attempt_id"]}
    assert PRIVATE_PROVIDER_DETAIL not in response.text
    saved = _saved_section(client, topic)
    _same_attempt(terminal["attempt"], saved["latest_attempt"])
    assert saved["latest_attempt"]["id"] == events[0]["attempt_id"]
    assert saved["latest_attempt"]["status"] == "error"
    assert saved["latest_attempt"]["error"] == message
    expected_content = "".join(
        item["text"]
        for item in script
        if isinstance(item, dict) and item["type"] == "token" and isinstance(item["text"], str)
    )
    assert saved["latest_attempt"]["content"] == expected_content
    assert saved["last_summary"] is None
    _assert_released(client, topic)


def test_success_events_share_identity_and_match_the_saved_attempt_and_summary(tmp_path):
    model = ScriptedSummaryModel(
        [
            {"type": "thinking", "text": "Private reasoning."},
            {"type": "token", "text": "First claim [S2]. "},
            {"type": "token", "text": "Second claim [S1][S2]."},
            {"type": "done", "model": "provider-reported-model"},
        ]
    )
    client, _, topic, outline, _ = _client(tmp_path, model=model)
    section = outline["sections"][0]

    events = _events(
        client.post(_summary_url(topic, outline["revision"], section["id"]), json=_body(outline, think="high"))
    )

    started, thinking, first, second, done = events
    assert [event["type"] for event in events] == ["started", "thinking", "token", "token", "done"]
    assert {event["attempt_id"] for event in events} == {started["attempt_id"]}
    assert started["revision"] == outline["revision"]
    assert started["section_id"] == section["id"]
    assert started["attempt"]["status"] == "generating"
    assert started["attempt"]["think"] == "high"
    assert thinking["text"] == "Private reasoning."
    assert first["text"] + second["text"] == done["summary"]["content"]
    assert "Private reasoning" not in done["summary"]["content"]
    saved = _saved_section(client, topic)
    _same_attempt(done["attempt"], saved["latest_attempt"])
    assert done["summary"] == saved["last_summary"]
    assert saved["last_summary"]["model"] == "provider-reported-model"
    assert saved["latest_attempt"]["model"] == "fake"
    assert [source["label"] for source in saved["last_summary"]["sources"]] == ["S1", "S2"]
    assert [source["unit_id"] for source in saved["last_summary"]["sources"]] == section["source_unit_ids"]
    assert model.summary_requests[0]["think"] == "high"
    assert model.summary_requests[0]["context_limit"] == 8192
    _assert_released(client, topic)


def test_large_provider_text_streams_in_bounded_fragments_and_saves_exactly(tmp_path):
    text = "é" * 9000 + " [S1]."
    model = ScriptedSummaryModel([{"type": "token", "text": text}, {"type": "done"}])
    client, _, topic, outline, _ = _client(tmp_path, model=model)

    events = _events(
        client.post(_summary_url(topic, outline["revision"], outline["sections"][0]["id"]), json=_body(outline))
    )

    tokens = [event["text"] for event in events if event["type"] == "token"]
    assert len(tokens) > 1
    assert all(len(fragment.encode("utf-8")) <= 8192 for fragment in tokens)
    assert "".join(tokens) == text
    saved = _saved_section(client, topic)
    assert saved["last_summary"]["content"] == text
    assert saved["last_summary"]["model"] == "fake"


def test_successful_regeneration_replaces_the_summary_with_a_new_identity(tmp_path):
    model = SummaryFakeModel()
    client, _, topic, outline, _ = _client(tmp_path, model=model)
    url = _summary_url(topic, outline["revision"], outline["sections"][0]["id"])
    first = _events(client.post(url, json=_body(outline)))[-1]["summary"]
    model.output = "Regenerated claim [S2]."

    second = _events(client.post(url, json=_body(outline)))[-1]["summary"]

    assert second["id"] != first["id"]
    saved = _saved_section(client, topic)
    assert saved["last_summary"] == second
    assert saved["latest_attempt"]["id"] == second["id"]
    assert len(model.summary_requests) == 2


@pytest.mark.parametrize(
    ("overrides", "status"),
    [
        ({"think": "extreme"}, 422),
        ({"context_limit": 1023}, 422),
        ({"context_limit": 32769}, 422),
        ({"revision": "not-a-revision"}, 422),
        ({"model": ""}, 422),
    ],
)
def test_invalid_summary_request_bodies_are_rejected_before_any_attempt(tmp_path, overrides, status):
    client, _, topic, outline, model = _client(tmp_path)

    response = client.post(
        _summary_url(topic, outline["revision"], outline["sections"][0]["id"]), json=_body(outline, **overrides)
    )

    assert response.status_code == status
    assert model.summary_requests == []
    assert _saved_section(client, topic)["latest_attempt"] is None
    _assert_released(client, topic)


def test_summary_admission_refusals_save_no_attempt_and_release_the_topic(tmp_path):
    client, store, topic, outline, model = _client(tmp_path)
    section_id = outline["sections"][0]["id"]
    url = _summary_url(topic, outline["revision"], section_id)

    other_revision = client.post(url, json=_body(outline, revision="0" * 64))
    unknown_section = client.post(_summary_url(topic, outline["revision"], "section-unknown"), json=_body(outline))
    store.file_path(topic, "paper-1.map.json").unlink()
    not_built = client.post(url, json=_body(outline))

    assert (other_revision.status_code, other_revision.json()) == (
        409,
        {"detail": "The selected document map revision changed. Reload it before generating a summary."},
    )
    assert (unknown_section.status_code, unknown_section.json()) == (
        400,
        {"detail": "Section is not present in the current document map."},
    )
    assert (not_built.status_code, not_built.json()) == (
        409,
        {"detail": "Rebuild the document map before generating a summary."},
    )
    assert model.summary_requests == []
    _assert_released(client, topic)


def test_section_without_included_text_refuses_summary(tmp_path):
    client, store, topic, _, model = _client(tmp_path)
    document = DoclingDocument(name="Synthetic empty heading")
    document.add_heading("")
    write_json(store.file_path(topic, "paper.docling.json"), document.export_to_dict())
    outline = client.post(f"/api/topics/{topic}/files/paper-1/map").json()["map"]

    response = client.post(_summary_url(topic, outline["revision"], outline["sections"][0]["id"]), json=_body(outline))

    assert (response.status_code, response.json()) == (
        400,
        {"detail": "This section has no included extracted source text to summarize."},
    )
    assert model.summary_requests == []
    assert _saved_section(client, topic)["latest_attempt"] is None


def test_nested_section_summary_supplies_descendants_once_in_document_order(tmp_path):
    client, store, topic, _, _ = _client(tmp_path)
    document = DoclingDocument(name="Synthetic nested summary paper")
    parent = document.add_heading("Methods", level=1)
    document.add_text(label="text", text="Parent introduction.", parent=parent)
    child = document.add_heading("Training", level=2, parent=parent)
    document.add_text(label="text", text="Child procedure.", parent=child)
    document.add_text(label="text", text="Parent conclusion.", parent=parent)
    write_json(store.file_path(topic, "paper.docling.json"), document.export_to_dict())
    outline = client.post(f"/api/topics/{topic}/files/paper-1/map").json()["map"]
    model = ScriptedSummaryModel([{"type": "token", "text": "Summary [S1]."}, {"type": "done"}])
    client.app.state.deps.model_backend = model

    client.post(_summary_url(topic, outline["revision"], outline["sections"][0]["id"]), json=_body(outline))

    user = model.summary_requests[0]["messages"][1]["content"]
    texts = ["Methods", "Parent introduction.", "Training", "Child procedure.", "Parent conclusion."]
    positions = [user.index(f"\n{text}") for text in texts]
    assert positions == sorted(positions)
    assert all(user.count(f"\n{text}") == 1 for text in texts)
    assert [f"[S{index}]" in user for index in range(1, 6)] == [True] * 5
    assert "[S6]" not in user


def test_busy_topic_refuses_summary_without_attempt_or_model_call(tmp_path):
    from lab.web.document_map_summaries import router
    from lab.web.schemas import SectionSummaryInput

    model = BlockingSummaryModel()
    client, _, topic, outline, _ = _client(tmp_path, model=model)
    deps = client.app.state.deps
    endpoint = router(deps).routes[0].endpoint
    section_id = outline["sections"][0]["id"]
    request = SectionSummaryInput(revision=outline["revision"], model="fake", context_limit=8192)

    async def scenario():
        from lab.errors import Conflict

        first = await endpoint(topic, "paper-1", section_id, request)
        consumer = asyncio.create_task(_drain(first))
        await asyncio.wait_for(model.entered_generation.wait(), timeout=5)
        [(attempt_id, active)] = deps.active_document_map_summaries.items()
        assert (active.topic, active.file_id, active.revision, active.section_id) == (
            topic,
            "paper-1",
            outline["revision"],
            section_id,
        )
        assert _saved_section(client, topic)["latest_attempt"]["id"] == attempt_id
        with pytest.raises(Conflict, match="This topic is busy"):
            await asyncio.wait_for(endpoint(topic, "paper-1", section_id, request), timeout=5)
        assert len(model.summary_requests) == 1
        model.release_generation.set()
        return await asyncio.wait_for(consumer, timeout=5)

    lines = asyncio.run(scenario())

    assert json.loads(lines[-1])["type"] == "done"
    assert _saved_section(client, topic)["last_summary"]["content"] == "Partial finding [S1]."
    _assert_released(client, topic)


async def _drain(response) -> list[str]:
    lines = []
    async for chunk in response.body_iterator:
        lines.extend(line for line in (chunk if isinstance(chunk, str) else chunk.decode()).splitlines() if line)
    await response.on_close()
    return lines
