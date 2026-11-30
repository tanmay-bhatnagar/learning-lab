"""Ordinary chat disconnect and cancellation at every stage: honest saved state, trace status and released ownership."""

from __future__ import annotations

import asyncio
import json

import pytest

from tests.chat_stream_support import (
    ScriptedModel,
    chat_body,
    chat_scope,
    chat_url,
    done_event,
    indexed_client,
    make_client,
    messages_url,
    ndjson,
    new_topic,
    run_asgi,
    traces,
    without_http_middleware,
)

SPECS = ["2.3", "2.4"]
MIDDLEWARE = [pytest.param(True, id="middleware"), pytest.param(False, id="no-middleware")]


def _client(tmp_path, model, http_middleware=True):
    client = make_client(tmp_path, model)
    if not http_middleware:
        without_http_middleware(client.app)
    return client, new_topic(client, "Disconnect")


async def _drive(app, topic, *, spec, on_send, disconnect=None, message="Explain"):
    """Run one raw ASGI chat; ``receive`` reports disconnect once ``disconnect`` is set."""
    body = json.dumps(chat_body(message)).encode()
    pending = [{"type": "http.request", "body": body, "more_body": False}]
    disconnect = disconnect or asyncio.Event()
    sent = []

    async def receive():
        if pending:
            return pending.pop(0)
        await disconnect.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)
        await on_send(message, disconnect)

    await run_asgi(app, chat_url(topic), body, receive=receive, send=send, spec_version=spec)
    return [
        chunk for message in sent if message["type"] == "http.response.body" for chunk in [message.get("body", b"")]
    ]


def _streamed(chunks):
    return ndjson(b"".join(chunks).decode())


def _assert_released(client, topic, model):
    deps = client.app.state.deps
    assert not deps.locks[topic].locked()
    assert deps.active_runs._runs == set()
    assert model.opened == model.closed
    model.hold_after = None
    follow_up = client.post(chat_url(topic), json=chat_body("Follow-up"))
    assert follow_up.status_code == 200, follow_up.text
    assert ndjson(follow_up.text)[-1]["type"] == "done"


def _turn(client, topic):
    assert not client.app.state.deps.locks[topic].locked(), "message reads would wait for a leaked lease"
    messages = client.get(messages_url(topic)).json()["messages"]
    [trace] = traces(client, topic)
    return messages, trace


def _assert_cancelled_answer(client, topic, *, content_prefix_of="answer", partial=None):
    messages, trace = _turn(client, topic)
    assert [message["role"] for message in messages] == ["user", "assistant"]
    user, assistant = messages
    assert user["chat_operation"]["status"] == "incomplete"
    assert assistant["incomplete"] is True
    if partial is not None:
        assert assistant["content"] == partial
    else:
        assert content_prefix_of.startswith(assistant["content"])
    assert trace["status"] == "cancelled"
    assert trace["stage"] == "generation"
    assert trace["error"] is None
    assert trace["user_saved"] is trace["assistant_saved"] is True
    assert (trace["user_message_index"], trace["assistant_message_index"]) == (0, 1)
    assert trace["output_chars"] == len(assistant["content"])
    assert trace["finished_at"] is not None
    return assistant


@pytest.mark.parametrize("http_middleware", MIDDLEWARE)
@pytest.mark.parametrize("spec", SPECS)
def test_disconnect_before_headers_saves_an_incomplete_answer_and_cancelled_trace(tmp_path, spec, http_middleware):
    model = ScriptedModel()
    client, topic = _client(tmp_path, model, http_middleware)

    async def on_send(message, _disconnect):
        if message["type"] == "http.response.start":
            raise OSError("client went away")

    asyncio.run(_drive(client.app, topic, spec=spec, on_send=on_send))

    _assert_cancelled_answer(client, topic)
    _assert_released(client, topic, model)


@pytest.mark.parametrize("http_middleware", MIDDLEWARE)
def test_disconnect_after_provider_completion_before_publication_is_cancelled_not_failed(
    tmp_path, monkeypatch, http_middleware
):
    model = ScriptedModel()
    client, topic = _client(tmp_path, model, http_middleware)
    preparing = asyncio.Event()

    async def blocked_prepare(bundle, observer):
        preparing.set()
        await asyncio.Event().wait()

    monkeypatch.setattr("lab.workflows.chat.prepare_ordinary_publication", blocked_prepare)

    async def on_send(message, _disconnect):
        return None

    async def scenario():
        disconnect = asyncio.Event()

        async def disconnect_once_prepared():
            await preparing.wait()
            disconnect.set()

        watcher = asyncio.create_task(disconnect_once_prepared())
        chunks = await _drive(client.app, topic, spec="2.4", on_send=on_send, disconnect=disconnect)
        await watcher
        return chunks

    chunks = asyncio.run(scenario())

    assert [event["type"] for event in _streamed(chunks)] == ["token"]
    _assert_cancelled_answer(client, topic, partial="answer")
    monkeypatch.undo()
    _assert_released(client, topic, model)


def test_a_prepared_done_that_the_consumer_never_pulled_is_not_a_completed_answer(tmp_path, monkeypatch):
    from lab.workflows import chat as chat_workflow

    model = ScriptedModel()
    client, topic = _client(tmp_path, model, http_middleware=False)
    prepared = asyncio.Event()
    real_prepare = chat_workflow.prepare_ordinary_publication

    async def observed_prepare(bundle, observer):
        outcome = await real_prepare(bundle, observer)
        prepared.set()
        return outcome

    monkeypatch.setattr(chat_workflow, "prepare_ordinary_publication", observed_prepare)

    async def on_send(message, disconnect):
        if message["type"] == "http.response.body" and message.get("body"):
            await prepared.wait()
            disconnect.set()
            await asyncio.Event().wait()

    chunks = asyncio.run(_drive(client.app, topic, spec="2.4", on_send=on_send))

    assert b'"done"' not in b"".join(chunks)
    _assert_cancelled_answer(client, topic, partial="answer")
    monkeypatch.undo()
    _assert_released(client, topic, model)


def test_cancellation_during_admission_saves_nothing_and_traces_a_cancelled_preflight(tmp_path):
    model = ScriptedModel()
    entered = asyncio.Event()

    async def blocking_retriever(store, topic, query, **_kwargs):
        entered.set()
        await asyncio.Event().wait()

    client, topic, file_id = indexed_client(tmp_path, model, blocking_retriever)
    body = json.dumps(chat_body(file_ids=[file_id])).encode()

    async def scenario():
        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}

        async def send(_message):
            raise AssertionError("no response may start for a cancelled admission")

        task = asyncio.create_task(client.app(chat_scope(chat_url(topic), body), receive, send))
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())

    messages, trace = _turn(client, topic)
    assert messages == []
    assert trace["status"] == "cancelled"
    assert trace["stage"] == "preflight"
    assert trace["user_saved"] is trace["assistant_saved"] is False
    assert trace["user_message_index"] is trace["assistant_message_index"] is None
    assert trace["finished_at"] is not None
    assert model.calls == []
    assert not client.app.state.deps.locks[topic].locked()
    assert not client.app.state.deps.active_runs._runs


@pytest.mark.parametrize("http_middleware", MIDDLEWARE)
@pytest.mark.parametrize("spec", SPECS)
def test_disconnect_after_the_first_token_keeps_exactly_the_delivered_partial(tmp_path, spec, http_middleware):
    model = ScriptedModel([{"type": "token", "text": "partial"}, done_event()], hold_after=1)
    client, topic = _client(tmp_path, model, http_middleware)

    async def on_send(message, disconnect):
        if message["type"] == "http.response.body" and message.get("body"):
            if spec == "2.3":
                raise OSError("client went away")
            disconnect.set()

    chunks = asyncio.run(_drive(client.app, topic, spec=spec, on_send=on_send))

    assert _streamed(chunks) == [{"type": "token", "text": "partial"}]
    _assert_cancelled_answer(client, topic, partial="partial")
    _assert_released(client, topic, model)


@pytest.mark.parametrize("http_middleware", MIDDLEWARE)
def test_disconnect_while_the_provider_is_silent_is_observed_without_a_send(tmp_path, http_middleware):
    model = ScriptedModel(hold_after=0)
    client, topic = _client(tmp_path, model, http_middleware)

    async def on_send(message, disconnect):
        if message["type"] == "http.response.start":
            disconnect.set()

    async def bounded():
        drive = asyncio.create_task(_drive(client.app, topic, spec="2.4", on_send=on_send))
        await model.held.wait()
        return await drive

    chunks = asyncio.run(bounded())

    assert _streamed(chunks) == []
    _assert_cancelled_answer(client, topic, partial="")
    _assert_released(client, topic, model)


@pytest.mark.parametrize("http_middleware", MIDDLEWARE)
@pytest.mark.parametrize("spec", SPECS)
def test_disconnect_after_done_was_pulled_keeps_the_completed_answer(tmp_path, spec, http_middleware):
    model = ScriptedModel()
    client, topic = _client(tmp_path, model, http_middleware)

    async def on_send(message, _disconnect):
        if message["type"] == "http.response.body" and b'"done"' in message.get("body", b""):
            raise OSError("client went away after done")

    asyncio.run(_drive(client.app, topic, spec=spec, on_send=on_send))

    messages, trace = _turn(client, topic)
    assert [(message["role"], message["content"]) for message in messages] == [
        ("user", "Explain"),
        ("assistant", "answer"),
    ]
    assert messages[0]["chat_operation"]["status"] == "completed"
    assert "incomplete" not in messages[1]
    assert trace["status"] == "completed"
    assert trace["stage"] == "complete"
    assert trace["error"] is None
    _assert_released(client, topic, model)
