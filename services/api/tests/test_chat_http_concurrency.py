"""Topic lease and shared generation lock under overlapping chat requests in one event loop."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from tests.chat_stream_support import (
    ScriptedModel,
    chat_body,
    chat_url,
    done_event,
    make_client,
    messages_url,
    ndjson,
    new_conversation,
    new_topic,
    run_asgi,
    traces,
)

BUSY = {"detail": "This topic is busy. Wait for its current upload or reply to finish."}


class _Stream:
    """One raw ASGI chat whose response start and body chunks are observable while it runs."""

    def __init__(self, app, path, message):
        self.body = json.dumps(chat_body(message)).encode()
        self.started = asyncio.Event()
        self.status: int | None = None
        self.chunks: list[bytes] = []
        self.task = asyncio.create_task(self._run(app, path))

    async def _run(self, app, path):
        pending = [{"type": "http.request", "body": self.body, "more_body": False}]

        async def receive():
            if pending:
                return pending.pop(0)
            await asyncio.Event().wait()

        async def send(message):
            if message["type"] == "http.response.start":
                self.status = message["status"]
                self.started.set()
            elif message["type"] == "http.response.body":
                self.chunks.append(message.get("body", b""))

        await run_asgi(app, path, self.body, receive=receive, send=send, spec_version="2.4")

    def events(self):
        return ndjson(b"".join(self.chunks).decode())


def _setup(tmp_path, model):
    client = make_client(tmp_path, model)
    topic = new_topic(client, "Busy")
    conversation = new_conversation(client, topic)
    return client, topic, conversation


SECOND_REQUESTS = {
    "default-chat": lambda topic, conversation: ("POST", chat_url(topic), chat_body("Second")),
    "named-chat": lambda topic, conversation: ("POST", chat_url(topic, conversation), chat_body("Second")),
    "learner-context-read": lambda topic, conversation: (
        "GET",
        f"/api/topics/{topic}/conversations/{conversation}/learner-context",
        None,
    ),
    "learner-context-update": lambda topic, conversation: (
        "PATCH",
        f"/api/topics/{topic}/conversations/{conversation}/learner-context",
        {"expected_revision": 0, "include_cv": False},
    ),
}


@pytest.mark.parametrize("second", SECOND_REQUESTS, ids=list(SECOND_REQUESTS))
def test_a_streaming_chat_makes_its_topic_busy_without_losing_its_lease(tmp_path, second):
    model = ScriptedModel([{"type": "token", "text": "first"}, done_event()], hold_after=1)
    client, topic, conversation = _setup(tmp_path, model)
    method, path, body = SECOND_REQUESTS[second](topic, conversation)
    lock = client.app.state.deps.locks

    async def scenario():
        first = _Stream(client.app, chat_url(topic), "First")
        await model.held.wait()
        transport = httpx.ASGITransport(app=client.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http:
            refused = await http.request(method, path, json=body)
            again = await http.request(method, path, json=body)
            still_held = lock[topic].locked()
            model.release.set()
            await first.task
            accepted = await http.request(method, path, json=body)
        return first, refused, again, still_held, accepted

    first, refused, again, still_held, accepted = asyncio.run(scenario())

    assert (refused.status_code, refused.json()) == (409, BUSY)
    assert (again.status_code, again.json()) == (409, BUSY)
    assert still_held is True
    assert [event["type"] for event in first.events()] == ["token", "done"]
    assert accepted.status_code == 200, accepted.text
    assert not lock[topic].locked()
    first_messages = client.get(messages_url(topic)).json()["messages"]
    assert [(message["role"], message["content"]) for message in first_messages[:2]] == [
        ("user", "First"),
        ("assistant", "first"),
    ]
    assert "incomplete" not in first_messages[1]
    busy_traces = [row for row in traces(client, topic) if row["status"] == "rejected"]
    if method == "POST":
        assert len(busy_traces) == 2
        assert {row["error"]["code"] for row in busy_traces} == {"topic_busy"}
    else:
        assert busy_traces == []
        assert client.get(path).json()["revision"] == (1 if method == "PATCH" else 0)


def test_other_topics_are_admitted_while_one_streams_but_generation_is_serialized(tmp_path):
    model = ScriptedModel([{"type": "token", "text": "shared"}, done_event()], hold_after=1)
    client = make_client(tmp_path, model)
    first_topic = new_topic(client, "First")
    second_topic = new_topic(client, "Second")

    async def scenario():
        first = _Stream(client.app, chat_url(first_topic), "First question")
        await model.held.wait()
        second = _Stream(client.app, chat_url(second_topic), "Second question")
        await second.started.wait()
        for _ in range(20):
            await asyncio.sleep(0)
        observed = {
            "second_status": second.status,
            "opened_while_first_holds": model.opened,
            "second_user_saved": [
                message["role"] for message in client.app.state.deps.store.session(second_topic)["messages"]
            ],
            "second_events_while_waiting": second.events(),
        }
        model.release.set()
        await asyncio.gather(first.task, second.task)
        return first, second, observed

    first, second, observed = asyncio.run(scenario())

    assert observed == {
        "second_status": 200,
        "opened_while_first_holds": 1,
        "second_user_saved": ["user"],
        "second_events_while_waiting": [],
    }
    assert model.opened == model.closed == 2
    assert [call["messages"][-1]["content"] for call in model.calls] == ["First question", "Second question"]
    for stream in (first, second):
        assert [event["type"] for event in stream.events()] == ["token", "done"]
    for topic in (first_topic, second_topic):
        assert not client.app.state.deps.locks[topic].locked()
        assert [row["status"] for row in traces(client, topic)] == ["completed"]
