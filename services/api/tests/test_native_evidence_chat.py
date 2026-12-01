"""Public HTTP contracts for bounded native selected-document tool exchange."""

from copy import deepcopy
import json

import pytest
from fastapi.testclient import TestClient

from tests.test_evidence_chat import EvidenceModel, _app, _retriever, _topic_with_index
from tests.test_query_traces import payload


class NativeModel(EvidenceModel):
    def __init__(self, mode="search"):
        super().__init__()
        self.mode = mode
        self.capability_calls = 0

    async def supports_tools(self, model):
        self.capability_calls += 1
        return True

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
        tools=None,
    ):
        self.calls.append(
            {"messages": deepcopy(messages), "tools": deepcopy(tools), "response_schema": response_schema}
        )
        first = len(self.calls) == 1

        async def stream():
            async with generation_lock:
                if first and self.mode == "direct":
                    yield {"type": "token", "text": "Calibration is 42 [E1]. What value was specified?"}
                elif first:
                    call = {
                        "id": "call_synthetic",
                        "function": {
                            "index": 0,
                            "name": "search_selected_documents",
                            "arguments": {"query": "calibration value"},
                        },
                    }
                    if self.mode == "unknown":
                        call["function"]["name"] = "read_other_topic"
                    if self.mode == "scope":
                        call["function"]["arguments"]["file_ids"] = ["outside"]
                    yield {"type": "thinking", "text": "private planner [E1]"}
                    yield {"type": "tool_calls", "calls": [call, deepcopy(call)] if self.mode == "multiple" else [call]}
                    if self.mode == "cutoff":
                        return
                elif self.mode == "repeat":
                    yield {
                        "type": "tool_calls",
                        "calls": [{"function": {"name": "search_selected_documents", "arguments": {"query": "again"}}}],
                    }
                else:
                    yield {"type": "token", "text": "The calibration value is 42. What does it represent?"}
                yield {
                    "type": "done",
                    "model": model,
                    "context": {"used": 100, "limit": context_limit, "estimated": False},
                }

        return stream()


def _run(tmp_path, mode="search"):
    model = NativeModel(mode)
    app = _app(tmp_path, model)
    lookups = []
    app.state.deps.retriever = _retriever(lookups)
    client = TestClient(app)
    topic, record = _topic_with_index(client)
    response = client.post(
        f"/api/topics/{topic}/chat",
        json={**payload(message="What calibration value?"), "file_ids": [record["id"]], "extra_search": True},
    )
    return model, lookups, [json.loads(line) for line in response.text.splitlines() if line], client, topic, record


def test_native_search_uses_real_pair_same_model_and_captured_scope(tmp_path):
    model, lookups, events, client, topic, record = _run(tmp_path)
    assert events[-1]["type"] == "done"
    assert model.capability_calls == 1
    assert len(model.calls) == 2
    assert model.calls[0]["tools"][0]["function"]["name"] == "search_selected_documents"
    assert model.calls[0]["response_schema"] is None
    final = model.calls[1]
    assert final["tools"] is None
    assert final["messages"][-2]["role"] == "assistant"
    assert final["messages"][-2]["thinking"] == "private planner [E1]"
    assert final["messages"][-1]["role"] == "tool"
    assert final["messages"][-1]["tool_name"] == "search_selected_documents"
    assert len(lookups) == 2
    assert all(scope == (record["id"],) for _, scope in lookups)
    saved = client.get(f"/api/topics/{topic}/messages").json()["messages"]
    assert len(saved) == 2
    assert "private planner" not in json.dumps(saved)
    assert "call_synthetic" not in json.dumps(saved)
    assert saved[1]["retrieval"]["tool_transport"] == "native"


def test_native_direct_answer_needs_no_lookup_or_second_generation(tmp_path):
    model, lookups, events, *_ = _run(tmp_path, "direct")
    assert events[-1]["type"] == "done"
    assert len(model.calls) == len(lookups) == 1


@pytest.mark.parametrize("mode", ["unknown", "multiple", "scope", "cutoff"])
def test_invalid_or_incomplete_native_decision_never_dispatches_or_retries(tmp_path, mode):
    model, lookups, events, *_ = _run(tmp_path, mode)
    assert events[-1]["type"] == "error"
    assert len(model.calls) == len(lookups) == 1


def test_final_unsolicited_call_is_error_without_another_lookup(tmp_path):
    model, lookups, events, *_ = _run(tmp_path, "repeat")
    assert events[-1]["type"] == "error"
    assert len(model.calls) == len(lookups) == 2


@pytest.mark.parametrize("named", [False, True])
@pytest.mark.parametrize("mode", ["search", "unknown"])
def test_native_regeneration_keeps_prefix_scope_and_replay_never_dispatches(tmp_path, named, mode):
    from uuid import uuid4

    model = NativeModel(mode)
    app = _app(tmp_path, model)
    lookups = []
    app.state.deps.retriever = _retriever(lookups)
    client = TestClient(app)
    topic, record = _topic_with_index(client)
    store = app.state.deps.store
    conversation = store.create_conversation(topic, "Native versions")["id"] if named else "default"
    original_messages = [
        {"role": "user", "content": "OLD_QUESTION_CANARY", "file_ids": []},
        {"role": "assistant", "content": "OLD_ANSWER_CANARY", "thinking": "OLD_REASONING_CANARY"},
        {"role": "user", "content": "LATER_QUESTION_CANARY", "file_ids": []},
        {"role": "assistant", "content": "LATER_ANSWER_CANARY"},
    ]
    store.save_session(topic, {"messages": original_messages}, conversation)
    base = f"/api/topics/{topic}" + (f"/conversations/{conversation}" if named else "")
    original = client.get(base + "/messages?include_versions=true").json()
    body = {
        "request_id": str(uuid4()),
        "target_message_id": original["messages"][0]["id"],
        "path_id": original["active_path_id"],
        "session_revision": original["session_revision"],
        "question": "New calibration question",
        "file_ids": [record["id"]],
        "model": "local",
        "context_limit": 32768,
        "extra_search": True,
    }
    response = client.post(base + "/reprocess", json=body)
    terminal = json.loads(response.text.splitlines()[-1])
    assert terminal["type"] == ("done" if mode == "search" else "error")
    current = client.get(base + "/messages?include_versions=true").json()
    assert (current["active_path_id"] != original["active_path_id"]) == (mode == "search")
    if mode == "unknown":
        assert [m["content"] for m in current["messages"]] == [m["content"] for m in original_messages]
    prompt = json.dumps(model.calls[0]["messages"])
    assert "New calibration question" in prompt
    assert all(m["content"] not in prompt for m in original_messages)
    assert "OLD_REASONING_CANARY" not in prompt
    counts = len(model.calls), len(lookups), model.capability_calls
    assert counts == ((2, 2, 1) if mode == "search" else (1, 1, 1))
    repeated = client.post(base + "/reprocess", json=body)
    assert repeated.json()["already_accepted"] is True
    assert (len(model.calls), len(lookups), model.capability_calls) == counts
    assert not app.state.deps.locks[topic].locked()
    assert not app.state.deps.model_generation_lock.locked()


def test_native_capability_failure_is_actionable_before_acceptance(tmp_path):
    from lab.errors import ModelMetadataUnavailable

    class UnavailableNativeModel(NativeModel):
        async def supports_tools(self, model):
            raise ModelMetadataUnavailable("private provider diagnostic")

    model = UnavailableNativeModel()
    app = _app(tmp_path, model)
    app.state.deps.retriever = _retriever([])
    client = TestClient(app, raise_server_exceptions=False)
    topic, record = _topic_with_index(client)
    response = client.post(
        f"/api/topics/{topic}/chat", json={**payload(), "file_ids": [record["id"]], "extra_search": True}
    )
    assert response.status_code == 409
    assert "model" in response.json()["detail"].lower()
    assert "private provider diagnostic" not in response.text
    assert client.get(f"/api/topics/{topic}/messages").json()["messages"] == []
    assert model.calls == []
    assert not app.state.deps.locks[topic].locked()
