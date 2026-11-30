"""Ordinary chat NDJSON event vocabulary, terminal discipline and saved-answer agreement."""

from __future__ import annotations

import hashlib
import json

import pytest
from fastapi.testclient import TestClient

from tests.chat_stream_support import (
    GENERATION_FAILED_MESSAGE,
    PREMATURE_EOF_MESSAGE,
    STREAM_TYPES,
    TERMINAL_TYPES,
    ScriptedModel,
    chat_body,
    chat_url,
    concat,
    done_event,
    make_app,
    make_client,
    messages_url,
    ndjson,
    new_conversation,
    new_topic,
    traces,
)
from tests.test_evidence_chat import _structured_parser

FRAGMENT_LIMIT = 8192
SAVE_UNCONFIRMED_MESSAGE = "The response save could not be confirmed. Reload history to check whether it was saved."


def _assistant(client, topic, conversation="default"):
    messages = client.get(messages_url(topic, conversation)).json()["messages"]
    assert messages[-1]["role"] == "assistant"
    return messages[-1], messages


def test_success_stream_has_exact_event_shapes_and_matching_saved_record(tmp_path):
    model = ScriptedModel(
        [
            {"type": "thinking", "text": "Reason"},
            {"type": "token", "text": "Hel"},
            {"type": "token", "text": "lo"},
            {"type": "done", "model": "fake:reported", "context": {"used": 77, "limit": 4096, "estimated": False}},
        ]
    )
    client = make_client(tmp_path, model)
    topic = new_topic(client)

    response = client.post(chat_url(topic), json=chat_body("Question", context_limit=4096))

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/x-ndjson")
    assert response.headers["cache-control"] == "no-store"
    events = ndjson(response.text)
    done = {
        "type": "done",
        "model": "fake:reported",
        "retrieval": {"mode": "none", "warning": None, "citations": []},
        "context": {"used": 77, "limit": 4096, "estimated": False, "truncated_messages": 0},
    }
    assert events == [
        {"type": "thinking", "text": "Reason"},
        {"type": "token", "text": "Hel"},
        {"type": "token", "text": "lo"},
        done,
    ]
    body = client.get(messages_url(topic)).json()
    user, assistant = body["messages"]
    assert body["context"] == done["context"]
    assert user["content"] == "Question"
    assert user["chat_operation"]["status"] == "completed"
    assert assistant == {
        "role": "assistant",
        "content": "Hello",
        "thinking": "Reason",
        "model": "fake:reported",
        "retrieval": done["retrieval"],
        "operation_id": user["chat_operation"]["operation_id"],
        "turn_id": user["chat_operation"]["turn_id"],
    }
    [trace] = traces(client, topic)
    assert trace["id"] == user["chat_operation"]["operation_id"]
    assert trace["status"] == "completed"
    assert trace["actual_model"] == "fake:reported"
    assert trace["requested_model"] == "fake"
    assert trace["context_used"] == 77
    assert trace["final_context"] == done["context"]
    assert (trace["output_chars"], trace["thinking_chars"]) == (5, 6)
    assert (trace["user_message_index"], trace["assistant_message_index"]) == (0, 1)
    assert model.closed == 1


OUTCOMES = {
    "completed": (
        lambda: ScriptedModel([{"type": "thinking", "text": "t"}, {"type": "token", "text": "full"}, done_event()]),
        "done",
        None,
        "completed",
        None,
    ),
    "empty_completion": (lambda: ScriptedModel([done_event()]), "done", None, "completed", None),
    "provider_error_event": (
        lambda: ScriptedModel([{"type": "token", "text": "part"}, {"type": "error", "message": "provider says no"}]),
        "error",
        "provider says no",
        "error",
        "provider_error",
    ),
    "provider_error_without_message": (
        lambda: ScriptedModel([{"type": "token", "text": "part"}, {"type": "error", "message": 7}]),
        "error",
        "Model reported a generation error.",
        "error",
        "provider_error",
    ),
    "premature_eof": (
        lambda: ScriptedModel([{"type": "thinking", "text": "t"}, {"type": "token", "text": "part"}]),
        "error",
        PREMATURE_EOF_MESSAGE,
        "error",
        "premature_eof",
    ),
    "mid_stream_exception": (
        lambda: ScriptedModel(
            [{"type": "token", "text": "part"}], raise_after=ConnectionError("SECRET-PROVIDER-DETAIL")
        ),
        "error",
        GENERATION_FAILED_MESSAGE.format("ConnectionError"),
        "error",
        "generation_failed",
    ),
    "close_failure_after_done": (
        lambda: ScriptedModel(
            [{"type": "token", "text": "full"}, done_event()], close_error=OSError("SECRET-CLOSE-DETAIL")
        ),
        "done",
        None,
        "completed",
        None,
    ),
    "events_after_done_are_not_consumed": (
        lambda: ScriptedModel([{"type": "token", "text": "full"}, done_event(), {"type": "token", "text": "LATE"}]),
        "done",
        None,
        "completed",
        None,
    ),
    "events_after_error_are_not_consumed": (
        lambda: ScriptedModel([{"type": "error", "message": "stop"}, {"type": "token", "text": "LATE"}, done_event()]),
        "error",
        "stop",
        "error",
        "provider_error",
    ),
    "malformed_fragments_are_ignored": (
        lambda: ScriptedModel(
            [
                {"type": "token", "text": ""},
                {"type": "token", "text": None},
                {"type": "token"},
                {"type": "thinking", "text": ["not", "text"]},
                {"type": "progress", "text": "unknown event"},
                {"type": "token", "text": "kept"},
                done_event(),
            ]
        ),
        "done",
        None,
        "completed",
        None,
    ),
}


@pytest.mark.parametrize("conversation_route", [False, True], ids=["default", "named"])
@pytest.mark.parametrize("outcome", sorted(OUTCOMES))
def test_every_outcome_ends_with_exactly_one_terminal_event_matching_saved_state(tmp_path, outcome, conversation_route):
    model_factory, terminal_type, message, trace_status, error_code = OUTCOMES[outcome]
    model = model_factory()
    client = make_client(tmp_path, model)
    topic = new_topic(client)
    conversation = new_conversation(client, topic) if conversation_route else "default"

    response = client.post(chat_url(topic, conversation), json=chat_body("Question"))

    assert response.status_code == 200
    events = ndjson(response.text)
    terminals = [event for event in events if event["type"] in TERMINAL_TYPES]
    assert len(terminals) == 1
    assert events[-1] is terminals[0]
    assert events[-1]["type"] == terminal_type
    if message is not None:
        assert events[-1] == {"type": "error", "message": message}
    for event in events[:-1]:
        assert event["type"] in STREAM_TYPES
        assert set(event) == {"type", "text"}
        assert isinstance(event["text"], str) and event["text"]
    assert "LATE" not in response.text
    assistant, messages = _assistant(client, topic, conversation)
    assert [item["role"] for item in messages] == ["user", "assistant"]
    assert assistant["content"] == concat(events, "token")
    assert assistant["thinking"] == concat(events, "thinking")
    assert assistant.get("incomplete", False) is (terminal_type == "error")
    expected_status = "completed" if terminal_type == "done" else "incomplete"
    assert messages[0]["chat_operation"]["status"] == expected_status
    [trace] = traces(client, topic)
    assert trace["conversation_id"] == conversation
    assert trace["status"] == trace_status
    assert trace["stage"] == ("complete" if trace_status == "completed" else "generation")
    assert (trace["error"] or {}).get("code") == error_code
    assert trace["output_chars"] == len(assistant["content"])
    assert trace["thinking_chars"] == len(assistant["thinking"])
    assert trace["user_saved"] is trace["assistant_saved"] is True
    assert "SECRET" not in json.dumps(trace) + response.text
    assert model.opened == model.closed == 1
    assert not client.app.state.deps.locks[topic].locked()
    assert not client.app.state.deps.active_runs._runs


def test_close_failure_after_done_is_a_cleanup_error_not_a_failed_answer(tmp_path, caplog):
    model = OUTCOMES["close_failure_after_done"][0]()
    client = make_client(tmp_path, model)
    topic = new_topic(client)

    client.post(chat_url(topic), json=chat_body())

    [trace] = traces(client, topic)
    assert trace["status"] == "completed"
    assert trace["error"] is None
    assert trace["cleanup_error"] == {
        "stage": "stream_close",
        "code": "stream_close_failed",
        "exception_type": "OSError",
        "summary": "Model stream cleanup failed.",
    }
    assert "SECRET-CLOSE-DETAIL" not in caplog.text


@pytest.mark.parametrize("kind", ["token", "thinking"])
def test_large_fragments_are_split_at_8_kib_without_breaking_code_points(tmp_path, kind):
    text = ("aé🙂中" * 4000) + "END"
    other = "thinking" if kind == "token" else "token"
    model = ScriptedModel([{"type": kind, "text": text}, {"type": other, "text": "x"}, done_event()])
    client = make_client(tmp_path, model)
    topic = new_topic(client)

    events = ndjson(client.post(chat_url(topic), json=chat_body()).text)

    fragments = [event["text"] for event in events if event["type"] == kind]
    assert len(fragments) == -(-len(text.encode()) // FRAGMENT_LIMIT)
    assert all(0 < len(fragment.encode()) <= FRAGMENT_LIMIT for fragment in fragments)
    assert all(
        len(fragment.encode()) + len(following[0].encode()) > FRAGMENT_LIMIT
        for fragment, following in zip(fragments, fragments[1:], strict=False)
    )
    assert "".join(fragments) == text
    assistant, _ = _assistant(client, topic)
    assert assistant["content" if kind == "token" else "thinking"] == text
    [trace] = traces(client, topic)
    assert trace["output_chars" if kind == "token" else "thinking_chars"] == len(text)


@pytest.mark.parametrize(
    ("reported", "expected"),
    [("fake:actual-tag", "fake:actual-tag"), (None, "fake"), ("", "fake"), (3, "fake")],
    ids=["reported", "absent", "empty", "non-string"],
)
def test_answer_model_attribution_prefers_the_reported_model(tmp_path, reported, expected):
    done = {"type": "done", "context": {"used": 1, "limit": 32768, "estimated": True}}
    if reported is not None:
        done["model"] = reported
    client = make_client(tmp_path, ScriptedModel([{"type": "token", "text": "a"}, done]))
    topic = new_topic(client)

    events = ndjson(client.post(chat_url(topic), json=chat_body()).text)

    assert events[-1]["model"] == expected
    assert _assistant(client, topic)[0]["model"] == expected
    if reported != "":
        assert traces(client, topic)[0]["actual_model"] == (reported if isinstance(reported, str) else None)


@pytest.mark.parametrize("terminal", ["error", "eof"])
def test_failed_answers_are_attributed_to_the_requested_model(tmp_path, terminal):
    events = [{"type": "token", "text": "partial"}]
    if terminal == "error":
        events.append({"type": "error", "message": "failed"})
    client = make_client(tmp_path, ScriptedModel(events))
    topic = new_topic(client)

    client.post(chat_url(topic), json=chat_body(model="requested-model"))

    assistant, _ = _assistant(client, topic)
    assert assistant["model"] == "requested-model"
    assert traces(client, topic)[0]["actual_model"] is None


def test_request_settings_reach_the_gateway_unchanged(tmp_path):
    model = ScriptedModel()
    client = make_client(tmp_path, model)
    topic = new_topic(client)

    client.post(chat_url(topic), json=chat_body(model="local-model", think="high", context_limit=16384))

    [call] = model.calls
    assert (call["model"], call["think"], call["context_limit"]) == ("local-model", "high", 16384)
    assert call["context_metadata"]["limit"] == 16384
    assert call["context_metadata"]["estimated"] is True
    trace = traces(client, topic)[0]
    assert (trace["requested_model"], trace["requested_think"], trace["context_limit"]) == (
        "local-model",
        "high",
        16384,
    )
    assert trace["prompt_budget"] == 16384


def _indexed_client(tmp_path, model, hits_by_question):
    calls = []

    async def retriever(store, topic, query, *, file_ids, limit, embedding_model, embedder):
        calls.append((query, tuple(file_ids), limit))
        record = store.file(topic, file_ids[0])
        hits = []
        for index, text in enumerate(hits_by_question[query]):
            hits.append(
                {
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
            )
        return {"hits": hits, "mode": "keyword"}

    client = make_client(tmp_path, model, retriever=retriever, structured_parser=_structured_parser)
    topic = new_topic(client)
    uploaded = client.post(
        f"/api/topics/{topic}/files",
        files={"file": ("paper.pdf", b"%PDF-1.7\nsynthetic evidence", "application/pdf")},
        data={"parser": "docling"},
    )
    assert uploaded.json()["index_status"] == "ready"
    return client, topic, uploaded.json()["id"], calls


def test_retrieval_is_saved_per_answer_and_earlier_sources_survive_later_turns(tmp_path):
    model = ScriptedModel()
    client, topic, file_id, calls = _indexed_client(
        tmp_path,
        model,
        {"First?": ["FIRST-EXCERPT alpha"], "Second?": ["SECOND-EXCERPT beta", "SECOND-EXCERPT gamma"]},
    )

    first = ndjson(client.post(chat_url(topic), json=chat_body("First?", file_ids=[file_id])).text)[-1]
    second = ndjson(client.post(chat_url(topic), json=chat_body("Second?", file_ids=[file_id, file_id])).text)[-1]

    messages = client.get(messages_url(topic)).json()["messages"]
    assistants = [message for message in messages if message["role"] == "assistant"]
    assert [assistant["retrieval"] for assistant in assistants] == [first["retrieval"], second["retrieval"]]
    assert [citation["chunk_id"] for citation in first["retrieval"]["citations"]] == [f"{file_id}:text:000000"]
    assert sorted(citation["chunk_id"] for citation in second["retrieval"]["citations"]) == [
        f"{file_id}:text:000000",
        f"{file_id}:text:000001",
    ]
    assert first["retrieval"]["mode"] == second["retrieval"]["mode"] == "keyword"
    assert all(citation["file_id"] == file_id for citation in second["retrieval"]["citations"])
    assert [call[1] for call in calls] == [(file_id,), (file_id,)]
    second_trace = traces(client, topic)[0]
    assert second_trace["selected_file_ids"] == [file_id]
    assert {item["chunk_id"] for item in second_trace["retained_chunks"]} == {
        citation["chunk_id"] for citation in second["retrieval"]["citations"]
    }


def test_prompt_history_contains_only_role_content_and_thinking(tmp_path):
    model = ScriptedModel(
        [{"type": "thinking", "text": "FIRST-THINKING"}, {"type": "token", "text": "FIRST-ANSWER"}, done_event()]
    )
    client, topic, file_id, _calls = _indexed_client(
        tmp_path, model, {"First?": ["CITATION-EXCERPT-CANARY"], "Second?": []}
    )
    client.post(chat_url(topic), json=chat_body("First?", file_ids=[file_id]))
    saved = client.get(messages_url(topic)).json()["messages"]
    operation = saved[0]["chat_operation"]

    client.post(chat_url(topic), json=chat_body("Second?"))

    prompt = model.calls[-1]["messages"]
    assert prompt[0]["role"] == "system"
    assert prompt[1:] == [
        {"role": "user", "content": "First?"},
        {"role": "assistant", "content": "FIRST-ANSWER", "thinking": "FIRST-THINKING"},
        {"role": "user", "content": "Second?"},
    ]
    serialized = json.dumps(prompt[1:])
    for leaked in (
        "CITATION-EXCERPT-CANARY",
        operation["operation_id"],
        operation["turn_id"],
        file_id,
        "chat_operation",
        "citations",
        "retrieval",
        "file_ids",
        "incomplete",
    ):
        assert leaked not in serialized


def test_incomplete_earlier_answer_is_replayed_as_plain_history(tmp_path):
    model = ScriptedModel([{"type": "token", "text": "CUT-OFF"}, {"type": "error", "message": "stop"}])
    client = make_client(tmp_path, model)
    topic = new_topic(client)
    client.post(chat_url(topic), json=chat_body("First?"))
    model.events = [{"type": "token", "text": "ok"}, done_event()]

    client.post(chat_url(topic), json=chat_body("Second?"))

    assert model.calls[-1]["messages"][1:] == [
        {"role": "user", "content": "First?"},
        {"role": "assistant", "content": "CUT-OFF"},
        {"role": "user", "content": "Second?"},
    ]


def test_named_chat_only_changes_its_own_conversation(tmp_path):
    client = make_client(tmp_path, ScriptedModel())
    topic = new_topic(client)
    first = new_conversation(client, topic, "First")
    second = new_conversation(client, topic, "Second")
    client.post(chat_url(topic), json=chat_body("Default question"))
    default_before = client.get(messages_url(topic)).json()
    second_before = client.get(messages_url(topic, second)).json()

    events = ndjson(client.post(chat_url(topic, first), json=chat_body("Named question")).text)

    assert events[-1]["type"] == "done"
    assert client.get(messages_url(topic)).json() == default_before
    assert client.get(messages_url(topic, second)).json() == second_before
    named = client.get(messages_url(topic, first)).json()["messages"]
    assert [message["content"] for message in named] == ["Named question", "answer"]
    assert {trace["conversation_id"] for trace in traces(client, topic)} == {"default", first}


def test_failed_save_of_a_completed_answer_still_ends_with_one_terminal_error(tmp_path, caplog):
    app = make_app(tmp_path, ScriptedModel())
    store = app.state.deps.store
    original_save = store.save_session

    def fail_assistant_save(topic, session, conversation_id="default"):
        if any(message.get("role") == "assistant" for message in session["messages"]):
            raise OSError("SECRET-SAVE-DETAIL")
        return original_save(topic, session, conversation_id)

    store.save_session = fail_assistant_save
    client = TestClient(app, raise_server_exceptions=False)
    topic = new_topic(client)

    response = client.post(chat_url(topic), json=chat_body("Question"))

    events = ndjson(response.text)
    assert [event["type"] for event in events] == ["token", "error"]
    assert events[-1] == {"type": "error", "message": SAVE_UNCONFIRMED_MESSAGE}
    assert "SECRET-SAVE-DETAIL" not in response.text + caplog.text
    assert not app.state.deps.locks[topic].locked()
    assert not app.state.deps.active_runs._runs
    assert traces(client, topic)[0]["status"] == "started"
    messages = client.get(messages_url(topic)).json()["messages"]
    assert [message["role"] for message in messages] == ["user"]
    assert messages[0]["chat_operation"]["status"] == "interrupted"
    assert traces(client, topic)[0]["status"] == "error"
