"""Wire, admission, prompt, stream and lock contract for explicit topic progress drafts."""

from __future__ import annotations

import asyncio
import json

import pytest
from starlette.requests import Request

from lab.errors import Conflict
from lab.storage import Store, write_json
from lab.topic_progress_store import TopicProgressStore
from lab.web.topic_progress import ProgressDraftInput, ProgressInput, router as progress_router
from tests.test_topic_progress_draft import DraftModel, _app, _draft_url, _seed_messages

_VALID_DRAFT = json.dumps({"progress": "# Draft\n\nDiscussed variables."})


class ScriptedDraftModel:
    """Production-shaped gateway that replays exact provider events under the shared lock."""

    def __init__(self, events: list[dict[str, object]]):
        self.events = events
        self.calls: list[dict[str, object]] = []
        self.closed = False

    async def list_models(self):
        return {"models": [{"name": "local-model"}]}

    async def embed_texts(self, *_args, **_kwargs):
        raise AssertionError("A topic progress draft must not retrieve or embed documents.")

    def stream_chat(
        self, messages, model, think, context_limit, context_metadata=None, *, generation_lock, response_schema=None
    ):
        self.calls.append({"messages": messages, "context_limit": context_limit, "context_metadata": context_metadata})

        async def events():
            try:
                async with generation_lock:
                    for event in self.events:
                        yield event
            finally:
                self.closed = True

        return events()


def _body(**changes: object) -> dict[str, object]:
    return {
        "conversation_id": "default",
        "expected_revision": 0,
        "start_index": 2,
        "end_index": 4,
        "model": "local-model",
        "context_limit": 8192,
        **changes,
    }


def _assert_idle(app, topic_id: str) -> None:
    assert not app.state.deps.model_generation_lock.locked()
    assert not app.state.deps.locks[topic_id].locked()


def _tree(store: Store, topic_id: str) -> dict[str, bytes]:
    root = store.topic(topic_id)
    return {str(path.relative_to(root)): path.read_bytes() for path in sorted(root.rglob("*")) if path.is_file()}


@pytest.mark.parametrize(
    "changes",
    [
        {"extra": "not part of the contract"},
        {"expected_revision": True},
        {"context_limit": 100},
        {"start_index": -1},
        {"end_index": 0},
        {"start_index": "2"},
        {"end_index": 4.0},
        {"expected_revision": -1},
        {"expected_revision": "0"},
        {"context_limit": 1023},
        {"context_limit": 32769},
        {"context_limit": True},
        {"model": ""},
        {"model": "m" * 201},
        {"model": 7},
        {"conversation_id": ""},
        {"conversation_id": "c" * 81},
        {"think": "extreme"},
        {"think": 1},
        {"path_id": "00000000-0000-0000-0000-00000000000A"},
        {"path_id": "not-a-uuid"},
        {"session_revision": "a" * 63},
        {"session_revision": "A" * 64},
        {"message_ids": []},
        {"message_ids": ["00000000-0000-0000-0000-00000000000A"]},
        {"message_ids": ["0000000000000000000000000000000a"]},
        {"message_ids": [7]},
        {"message_ids": [f"00000000-0000-0000-0000-{index:012d}" for index in range(121)]},
    ],
)
def test_draft_rejects_every_malformed_wire_value_before_reading_or_inference(tmp_path, changes):
    app, client, store, topic_id, model = _app(tmp_path)
    _seed_messages(store, topic_id)

    response = client.post(_draft_url(topic_id), json=_body(**changes))

    assert response.status_code == 422, response.text
    assert model.calls == []
    assert not store.file_path(topic_id, ".topic-progress.lock").exists()


@pytest.mark.parametrize(
    ("changes", "status"),
    [({"context_limit": 1024}, 422), ({"context_limit": 32768}, 200), ({"think": True}, 200), ({"think": "high"}, 200)],
)
def test_draft_accepts_documented_wire_bounds(tmp_path, changes, status):
    app, client, store, topic_id, model = _app(tmp_path)
    _seed_messages(store, topic_id)

    response = client.post(_draft_url(topic_id), json=_body(**changes))

    assert response.status_code == status, response.text
    if status == 200:
        assert model.calls[0]["context_limit"] == changes.get("context_limit", 8192)
        assert model.calls[0]["think"] == changes.get("think")
    else:
        assert "do not fit" in response.json()["detail"]


@pytest.mark.anyio
async def test_draft_refuses_a_busy_topic_without_reading_or_inference(tmp_path):
    app, _client, store, topic_id, model = _app(tmp_path)
    _seed_messages(store, topic_id)
    lock = asyncio.Lock()
    await lock.acquire()
    app.state.deps.locks[topic_id] = lock
    endpoint = progress_router(app.state.deps).routes[-1].endpoint

    async def receive():
        await asyncio.Event().wait()

    request = Request(
        {"type": "http", "method": "POST", "path": _draft_url(topic_id), "headers": [], "query_string": b""},
        receive,
    )
    with pytest.raises(Conflict, match="busy"):
        await asyncio.wait_for(endpoint(topic_id, ProgressDraftInput(**_body(think=None)), request), timeout=1)

    assert model.calls == []
    assert lock.locked()
    assert not store.file_path(topic_id, ".topic-progress.lock").exists()
    lock.release()


def test_draft_scope_errors_for_topics_and_conversations(tmp_path):
    app, client, store, topic_id, model = _app(tmp_path)
    _seed_messages(store, topic_id)
    other_topic = store.create("Other synthetic topic")["id"]
    other_conversation = store.create_conversation(other_topic, "Other topic chat")["id"]

    missing_topic = client.post(_draft_url("missing-topic"), json=_body())
    unsafe_topic = client.post(_draft_url("Bad_ID"), json=_body())
    missing_conversation = client.post(_draft_url(topic_id), json=_body(conversation_id="missing-conversation"))
    foreign_conversation = client.post(_draft_url(topic_id), json=_body(conversation_id=other_conversation))
    unsafe_conversation = client.post(_draft_url(topic_id), json=_body(conversation_id="Bad Conversation"))

    assert missing_topic.status_code == 404
    assert unsafe_topic.status_code == 400
    assert missing_conversation.status_code == 404
    assert foreign_conversation.status_code == 404
    assert unsafe_conversation.status_code == 400
    assert model.calls == []
    _assert_idle(app, topic_id)

    assert client.delete(f"/api/topics/{topic_id}").status_code == 200
    assert client.post(_draft_url(topic_id), json=_body()).status_code == 404
    assert model.calls == []


def test_named_conversation_draft_reads_only_that_conversation(tmp_path):
    app, client, store, topic_id, model = _app(tmp_path)
    _seed_messages(store, topic_id)
    named = store.create_conversation(topic_id, "Named synthetic chat")["id"]
    store.save_session(
        topic_id,
        {
            "messages": [
                {"role": "user", "content": "NAMED QUESTION"},
                {"role": "assistant", "content": "NAMED ANSWER"},
            ]
        },
        named,
    )

    response = client.post(_draft_url(topic_id), json=_body(conversation_id=named, start_index=0, end_index=2))

    assert response.status_code == 200, response.text
    prompt = json.dumps(model.calls[0]["messages"], ensure_ascii=False)
    assert "NAMED QUESTION" in prompt and "NAMED ANSWER" in prompt
    assert "Explain variables simply." not in prompt
    assert "PRIVATE OUTSIDE RANGE" not in prompt


def test_draft_prompt_is_exactly_policy_note_and_selected_role_content(tmp_path):
    app, client, store, topic_id, model = _app(tmp_path)
    client.put(f"/api/topics/{topic_id}/learning-goal", json={"learning_goal": "PRIVATE LEARNING GOAL"})
    client.put(
        f"/api/topics/{topic_id}/progress", json={"expected_revision": 0, "progress": 'Saved "note"\nline two'}
    ).raise_for_status()
    selected = [
        {
            "role": "user",
            "content": "Selected question",
            "file_ids": ["PRIVATE-FILE-ID"],
            "chat_operation": {
                "schema_version": 1,
                "operation_id": "bf0a07af-46b7-424a-9cb7-7b1feac48f0b",
                "turn_id": "25334ce7-d5f6-4943-804a-ff51b07f337e",
                "status": "completed",
            },
        },
        {
            "role": "assistant",
            "content": "Selected answer",
            "thinking": "PRIVATE MODEL THINKING",
            "model": "PRIVATE-MODEL-TAG",
            "operation_id": "bf0a07af-46b7-424a-9cb7-7b1feac48f0b",
            "turn_id": "25334ce7-d5f6-4943-804a-ff51b07f337e",
            "retrieval": {"mode": "keyword", "citations": [{"text": "PRIVATE CITATION EXCERPT"}]},
        },
    ]
    store.save_session(topic_id, {"messages": [{"role": "user", "content": "PRIVATE EARLIER"}, *selected]})

    response = client.post(_draft_url(topic_id), json=_body(expected_revision=1, start_index=1, end_index=3))

    assert response.status_code == 200, response.text
    messages = model.calls[0]["messages"]
    assert [message["role"] for message in messages] == ["system", "user"]
    assert all(set(message) == {"role", "content"} for message in messages)
    assert messages[0]["content"].endswith("<runtime-policy>\nSynthetic complete runtime policy.\n</runtime-policy>")
    user = messages[1]["content"]
    assert '<topic-progress-json>{"progress":"Saved \\"note\\"\\nline two"}</topic-progress-json>' in user
    assert user.endswith(
        "<selected-conversation>"
        '[{"role":"user","content":"Selected question"},{"role":"assistant","content":"Selected answer"}]'
        "</selected-conversation>"
    )
    prompt = json.dumps(messages, ensure_ascii=False)
    for private in (
        "PRIVATE EARLIER",
        "PRIVATE LEARNING GOAL",
        "PRIVATE MODEL THINKING",
        "PRIVATE-MODEL-TAG",
        "PRIVATE CITATION EXCERPT",
        "PRIVATE-FILE-ID",
        "bf0a07af",
        '"revision"',
        "updated_at",
        str(tmp_path),
    ):
        assert private not in prompt
    metadata = model.calls[0]["context_metadata"]
    assert set(metadata) == {"used", "limit", "estimated"}
    assert metadata["limit"] == 8192 and metadata["estimated"] is True and metadata["used"] > 0


def test_empty_note_is_an_empty_projection_in_the_draft_prompt(tmp_path):
    app, client, store, topic_id, model = _app(tmp_path)
    _seed_messages(store, topic_id)

    assert client.post(_draft_url(topic_id), json=_body()).status_code == 200

    assert "<topic-progress-json></topic-progress-json>" in model.calls[0]["messages"][1]["content"]


def test_each_draft_reads_the_runtime_policy_fresh(tmp_path):
    app, client, store, topic_id, model = _app(tmp_path)
    _seed_messages(store, topic_id)
    policy = tmp_path / "runtime-policy.md"

    assert client.post(_draft_url(topic_id), json=_body()).status_code == 200
    policy.write_text("UPDATED SYNTHETIC POLICY", encoding="utf-8")
    assert client.post(_draft_url(topic_id), json=_body()).status_code == 200

    assert "Synthetic complete runtime policy." in model.calls[0]["messages"][0]["content"]
    assert "UPDATED SYNTHETIC POLICY" in model.calls[1]["messages"][0]["content"]
    assert "Synthetic complete runtime policy." not in model.calls[1]["messages"][0]["content"]


@pytest.mark.parametrize("policy_text", [None, "   \n"])
def test_missing_or_blank_policy_refuses_before_inference_and_releases_locks(tmp_path, policy_text):
    app, client, store, topic_id, model = _app(tmp_path)
    _seed_messages(store, topic_id)
    policy = tmp_path / "runtime-policy.md"
    if policy_text is None:
        policy.unlink()
    else:
        policy.write_text(policy_text, encoding="utf-8")

    response = client.post(_draft_url(topic_id), json=_body())

    assert response.status_code == 500
    assert response.json()["detail"]
    assert model.calls == []
    _assert_idle(app, topic_id)


def test_corrupt_progress_cache_refuses_before_inference_and_releases_locks(tmp_path):
    app, client, store, topic_id, model = _app(tmp_path)
    _seed_messages(store, topic_id)
    store.file_path(topic_id, "progress.json").write_text("{broken", encoding="utf-8")

    response = client.post(_draft_url(topic_id), json=_body())

    assert response.status_code == 500
    assert "progress.json" in response.json()["detail"]
    assert model.calls == []
    _assert_idle(app, topic_id)


@pytest.mark.parametrize("progress", ["x" * 9_000, None])
def test_fit_check_counts_the_saved_note_and_policy_before_inference(tmp_path, progress):
    app, client, store, topic_id, model = _app(tmp_path)
    _seed_messages(store, topic_id)
    expected_revision = 0
    if progress is None:
        (tmp_path / "runtime-policy.md").write_text("policy " * 2_000, encoding="utf-8")
    else:
        client.put(
            f"/api/topics/{topic_id}/progress", json={"expected_revision": 0, "progress": progress}
        ).raise_for_status()
        expected_revision = 1

    response = client.post(_draft_url(topic_id), json=_body(expected_revision=expected_revision, context_limit=4096))

    assert response.status_code == 422
    assert response.json() == {
        "detail": "The selected conversation, progress note, and runtime policy do not fit the chosen context."
    }
    assert model.calls == []
    _assert_idle(app, topic_id)


def test_successful_draft_changes_no_stored_file(tmp_path):
    app, client, store, topic_id, model = _app(tmp_path)
    _seed_messages(store, topic_id)
    client.put(
        f"/api/topics/{topic_id}/progress", json={"expected_revision": 0, "progress": "approved"}
    ).raise_for_status()
    before = _tree(store, topic_id)

    response = client.post(_draft_url(topic_id), json=_body(expected_revision=1))

    assert response.status_code == 200
    assert response.json()["progress"] != "approved"
    assert _tree(store, topic_id) == before
    assert client.get(f"/api/topics/{topic_id}/progress").json()["progress"] == "approved"


@pytest.mark.parametrize("expected_revision", [1, 5])
def test_draft_with_a_revision_other_than_the_current_one_conflicts(tmp_path, expected_revision):
    app, client, store, topic_id, model = _app(tmp_path)
    _seed_messages(store, topic_id)

    response = client.post(_draft_url(topic_id), json=_body(expected_revision=expected_revision))

    assert response.status_code == 409
    assert response.json() == {"detail": "Topic progress changed. Refresh it before requesting a draft."}
    assert model.calls == []


def test_external_note_edit_after_admission_conflicts_before_inference(tmp_path, monkeypatch):
    app, client, store, topic_id, model = _app(tmp_path)
    _seed_messages(store, topic_id)
    original_read = TopicProgressStore.read
    reads = 0

    def read_then_edit(self, topic):
        nonlocal reads
        reads += 1
        record = original_read(self, topic)
        if reads == 1:
            store.file_path(topic, "progress.md").write_text("edited after admission", encoding="utf-8")
        return record

    monkeypatch.setattr(TopicProgressStore, "read", read_then_edit)
    response = client.post(_draft_url(topic_id), json=_body())

    assert response.status_code == 409
    assert reads == 2
    assert model.calls == []
    _assert_idle(app, topic_id)


def test_coherent_external_rewrite_at_the_same_revision_conflicts_before_inference(tmp_path, monkeypatch):
    app, client, store, topic_id, model = _app(tmp_path)
    _seed_messages(store, topic_id)
    original_read = TopicProgressStore.read
    reads = 0

    def read_then_rewrite_both_files(self, topic):
        nonlocal reads
        reads += 1
        record = original_read(self, topic)
        if reads == 1:
            store.file_path(topic, "progress.md").write_text("rewritten outside the app", encoding="utf-8")
            write_json(
                store.file_path(topic, "progress.json"),
                {**record, "updated_at": "2026-10-20T12:00:00+00:00", "progress": "rewritten outside the app"},
            )
        return record

    monkeypatch.setattr(TopicProgressStore, "read", read_then_rewrite_both_files)
    response = client.post(_draft_url(topic_id), json=_body())

    assert reads == 2
    assert response.status_code == 409
    assert response.json() == {"detail": "Topic progress changed. Refresh it before requesting a draft."}
    assert model.calls == []
    _assert_idle(app, topic_id)


def test_legacy_range_changed_between_planning_and_preflight_conflicts_before_inference(tmp_path, monkeypatch):
    app, client, store, topic_id, model = _app(tmp_path)
    _seed_messages(store, topic_id)
    planned = store.session(topic_id)
    changed = {"messages": [dict(message) for message in planned["messages"]]}
    changed["messages"][3]["content"] = "Answer rewritten after planning."
    original_session = store.session
    reads = 0

    def change_after_plan(topic, conversation_id="default"):
        nonlocal reads
        reads += 1
        return original_session(topic, conversation_id) if reads == 1 else changed

    monkeypatch.setattr(store, "session", change_after_plan)
    response = client.post(_draft_url(topic_id), json=_body())

    assert reads == 2
    assert response.status_code == 409
    assert response.json() == {
        "detail": "The selected conversation range changed. Refresh it before requesting a draft."
    }
    assert model.calls == []
    _assert_idle(app, topic_id)


@pytest.mark.parametrize(
    ("start_index", "end_index"),
    [(5, 3), (3, 3), (5, 6), (0, 6), (6, 7)],
)
def test_empty_reversed_or_out_of_bounds_ranges_are_rejected_before_inference(tmp_path, start_index, end_index):
    app, client, store, topic_id, model = _app(tmp_path)
    _seed_messages(store, topic_id)

    response = client.post(_draft_url(topic_id), json=_body(start_index=start_index, end_index=end_index))

    assert response.status_code == 400
    assert any(
        fragment in response.json()["detail"]
        for fragment in ("nonempty saved conversation range", "no longer available")
    )
    assert model.calls == []
    _assert_idle(app, topic_id)


@pytest.mark.parametrize(("start_index", "end_index"), [(0, 5), (4, 5), (0, 1)])
def test_range_is_start_inclusive_and_end_exclusive(tmp_path, start_index, end_index):
    app, client, store, topic_id, model = _app(tmp_path)
    _seed_messages(store, topic_id)
    saved = store.session(topic_id)["messages"]

    response = client.post(_draft_url(topic_id), json=_body(start_index=start_index, end_index=end_index))

    assert response.status_code == 200, response.text
    assert response.json()["start_index"] == start_index
    assert response.json()["end_index"] == end_index
    supplied = model.calls[0]["messages"][1]["content"].split("<selected-conversation>", 1)[1]
    supplied = json.loads(supplied.removesuffix("</selected-conversation>"))
    assert supplied == [{"role": m["role"], "content": m["content"]} for m in saved[start_index:end_index]]


def test_thinking_is_ignored_and_token_chunks_are_joined(tmp_path):
    model = ScriptedDraftModel(
        [
            {"type": "thinking", "text": "PRIVATE THINKING"},
            {"type": "token", "text": '{"progress":'},
            {"type": "thinking", "text": "MORE PRIVATE THINKING"},
            {"type": "token", "text": '"Joined '},
            {"type": "token", "text": 'draft"}'},
            {"type": "done", "context": {"used": 1, "limit": 8192}},
            {"type": "token", "text": "AFTER DONE"},
        ]
    )
    app, client, store, topic_id, _ = _app(tmp_path, model=model)
    _seed_messages(store, topic_id)

    response = client.post(_draft_url(topic_id), json=_body())

    assert response.status_code == 200, response.text
    assert response.json() == {"revision": 0, "progress": "Joined draft", "start_index": 2, "end_index": 4}
    assert "PRIVATE" not in response.text
    assert model.closed
    _assert_idle(app, topic_id)


@pytest.mark.parametrize(
    ("events", "status", "detail"),
    [
        (
            [{"type": "token", "text": "x" * (100 * 1024 + 1)}, {"type": "done"}],
            413,
            "The model response exceeded the progress draft limit. Retry with a smaller selection.",
        ),
        (
            [{"type": "token", "text": "x" * (100 * 1024)}, {"type": "token", "text": "y"}, {"type": "done"}],
            413,
            "The model response exceeded the progress draft limit. Retry with a smaller selection.",
        ),
        (
            [{"type": "token", "text": None}, {"type": "done"}],
            400,
            "The model returned malformed progress draft text.",
        ),
        (
            [{"type": "token", "text": "\ud800"}, {"type": "done"}],
            400,
            "The model returned malformed progress draft text.",
        ),
        (
            [{"type": "token", "text": _VALID_DRAFT}, {"type": "evidence_status", "stage": "deciding"}],
            400,
            "The model returned an unsupported progress draft event.",
        ),
        (
            [
                {"type": "token", "text": _VALID_DRAFT},
                {"type": "error", "message": "The model reached its response token budget. Partial output is saved."},
            ],
            400,
            "The model could not complete the progress draft. Retry generation.",
        ),
        ([{"type": "token", "text": _VALID_DRAFT}], 400, "stream ended before the progress draft was complete"),
        ([{"type": "done"}], 400, "The model did not return a valid progress draft. Retry generation."),
        (
            [{"type": "token", "text": '{"progress":["list"]}'}, {"type": "done"}],
            400,
            "The model returned an unsupported progress draft. Retry generation.",
        ),
        (
            [{"type": "token", "text": '["progress"]'}, {"type": "done"}],
            400,
            "The model returned an unsupported progress draft. Retry generation.",
        ),
        (
            [{"type": "token", "text": "{}"}, {"type": "done"}],
            400,
            "The model returned an unsupported progress draft. Retry generation.",
        ),
        (
            [{"type": "token", "text": '{"progress":"\\ud800"}'}, {"type": "done"}],
            400,
            "Progress must contain valid Unicode text.",
        ),
        (
            [{"type": "token", "text": json.dumps({"progress": "é" * 8_193})}, {"type": "done"}],
            413,
            "The generated progress draft exceeds the 16 KiB storage limit.",
        ),
    ],
)
def test_invalid_provider_streams_are_refused_with_exact_details(tmp_path, events, status, detail):
    model = ScriptedDraftModel(events)
    app, client, store, topic_id, _ = _app(tmp_path, model=model)
    _seed_messages(store, topic_id)
    before = _tree(store, topic_id)

    response = client.post(_draft_url(topic_id), json=_body())

    assert response.status_code == status, response.text
    assert detail in response.json()["detail"]
    assert model.closed
    _assert_idle(app, topic_id)
    after = _tree(store, topic_id)
    after.pop(".topic-progress.lock", None)
    assert after == before


@pytest.mark.parametrize("progress", ["", "é" * 8_192])
def test_empty_and_exact_limit_drafts_are_valid_candidates(tmp_path, progress):
    model = ScriptedDraftModel([{"type": "token", "text": json.dumps({"progress": progress})}, {"type": "done"}])
    app, client, store, topic_id, _ = _app(tmp_path, model=model)
    _seed_messages(store, topic_id)

    response = client.post(_draft_url(topic_id), json=_body())

    assert response.status_code == 200, response.text
    assert response.json()["progress"] == progress


class LockWaitingDraftModel(DraftModel):
    """Signals when its stream starts waiting for the shared generation lock."""

    def __init__(self):
        super().__init__()
        self.waiting = asyncio.Event()

    def stream_chat(self, messages, model, think, context_limit, context_metadata=None, *, generation_lock, **kwargs):
        inner = super().stream_chat(
            messages, model, think, context_limit, context_metadata, generation_lock=generation_lock, **kwargs
        )

        async def events():
            self.waiting.set()
            try:
                async for event in inner:
                    yield event
            finally:
                await inner.aclose()

        return events()


@pytest.mark.anyio
async def test_disconnect_while_waiting_for_the_shared_generation_lock_releases_only_owned_locks(tmp_path):
    model = LockWaitingDraftModel()
    app, _client, store, topic_id, _ = _app(tmp_path, model=model)
    _seed_messages(store, topic_id)
    generation_lock = app.state.deps.model_generation_lock
    await generation_lock.acquire()
    disconnected = asyncio.Event()

    async def receive():
        await disconnected.wait()
        return {"type": "http.disconnect"}

    request = Request(
        {"type": "http", "method": "POST", "path": _draft_url(topic_id), "headers": [], "query_string": b""},
        receive,
    )
    endpoint = progress_router(app.state.deps).routes[-1].endpoint
    body = ProgressDraftInput(**_body(think=None))
    try:
        request_task = asyncio.create_task(endpoint(topic_id, body, request))
        await asyncio.wait_for(model.waiting.wait(), timeout=1)
        assert app.state.deps.locks[topic_id].locked()
        assert not model.entered.is_set()
        disconnected.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(request_task, timeout=1)

        assert generation_lock.locked()
        assert not app.state.deps.locks[topic_id].locked()
        assert not model.entered.is_set()
        assert model.closed
    finally:
        generation_lock.release()
    assert not store.file_path(topic_id, "progress.md").exists()


@pytest.mark.anyio
async def test_running_draft_holds_the_topic_lease_against_saves_but_not_reads(tmp_path):
    model = DraftModel(block=True)
    app, _client, store, topic_id, _ = _app(tmp_path, model=model)
    _seed_messages(store, topic_id)
    routes = {
        (route.path, next(iter(route.methods))): route.endpoint for route in progress_router(app.state.deps).routes
    }
    draft = routes[("/api/topics/{topic}/progress/draft", "POST")]
    save = routes[("/api/topics/{topic}/progress", "PUT")]
    read = routes[("/api/topics/{topic}/progress", "GET")]

    async def receive():
        await asyncio.Event().wait()

    request = Request(
        {"type": "http", "method": "POST", "path": _draft_url(topic_id), "headers": [], "query_string": b""},
        receive,
    )
    draft_task = asyncio.create_task(draft(topic_id, ProgressDraftInput(**_body(think=None)), request))
    await asyncio.wait_for(model.entered.wait(), timeout=1)

    with pytest.raises(Conflict, match="busy"):
        await asyncio.wait_for(
            save(topic_id, ProgressInput(expected_revision=0, progress="concurrent save")), timeout=1
        )
    assert read(topic_id)["revision"] == 0
    model.release.set()
    result = await asyncio.wait_for(draft_task, timeout=1)

    assert result["revision"] == 0
    assert not store.file_path(topic_id, "progress.md").exists()
    assert not app.state.deps.locks[topic_id].locked()
    saved = await asyncio.wait_for(
        save(topic_id, ProgressInput(expected_revision=0, progress=result["progress"])), timeout=1
    )
    assert saved["revision"] == 1


def test_draft_result_reports_the_revision_after_external_synchronization(tmp_path):
    app, client, store, topic_id, model = _app(tmp_path)
    _seed_messages(store, topic_id)
    client.put(f"/api/topics/{topic_id}/progress", json={"expected_revision": 0, "progress": "one"}).raise_for_status()
    store.file_path(topic_id, "progress.md").write_text("external two", encoding="utf-8")

    stale = client.post(_draft_url(topic_id), json=_body(expected_revision=1))
    current = client.post(_draft_url(topic_id), json=_body(expected_revision=2))

    assert stale.status_code == 409
    assert current.status_code == 200
    assert current.json()["revision"] == 2
    assert "external two" in model.calls[0]["messages"][1]["content"]
