"""Opt-in admission: strict flag, indexed-scope requirement and app-owned search scope."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from lab.storage import write_json
from tests.evidence_search_support import (
    QUERY_CANARY,
    IndexRetriever,
    ScriptedGateway,
    answer_action,
    build_app,
    chat,
    chunk_id,
    create_topic,
    decision,
    events,
    final,
    saved_messages,
    search_action,
    topic_unlocked,
    traces,
    upload,
)


def _client(tmp_path, gateway: ScriptedGateway | None = None) -> TestClient:
    return TestClient(build_app(tmp_path, gateway or ScriptedGateway()))


def _no_turn_saved(client: TestClient, topic: str, gateway: ScriptedGateway, retriever: IndexRetriever) -> None:
    assert saved_messages(client, topic) == []
    assert gateway.calls == []
    assert retriever.calls == []
    assert topic_unlocked(client, topic)


@pytest.mark.parametrize("value", ["true", "false", 1, 0, None, [], {}])
def test_extra_search_accepts_only_json_booleans(tmp_path, value):
    gateway = ScriptedGateway()
    client = _client(tmp_path, gateway)
    topic = create_topic(client)
    paper = upload(client, topic, "paper.pdf")
    retriever = IndexRetriever([])
    client.app.state.deps.retriever = retriever

    response = chat(client, topic, [paper["id"]], extra_search=value)

    assert response.status_code == 422
    _no_turn_saved(client, topic, gateway, retriever)
    assert traces(client, topic) == []


@pytest.mark.parametrize("conversation", [None, "named"])
@pytest.mark.parametrize("selection", ["nothing", "unindexed_only", "index_not_ready", "index_failed_and_unindexed"])
def test_opt_in_without_a_ready_indexed_selection_is_refused_before_saving(tmp_path, selection, conversation):
    gateway = ScriptedGateway()
    client = _client(tmp_path, gateway)
    topic = create_topic(client)
    store = client.app.state.deps.store
    if conversation is not None:
        conversation = client.post(f"/api/topics/{topic}/conversations", json={"title": "Named"}).json()["id"]
    notes = upload(client, topic, "notes.pdf", parser="markitdown")
    paper = upload(client, topic, "paper.pdf")
    if selection in {"index_not_ready", "index_failed_and_unindexed"}:
        records = store.files(topic)
        state = "stale" if selection == "index_not_ready" else "error"
        write_json(
            store.topic(topic) / "files.json",
            [{**record, "index_status": state} if record["id"] == paper["id"] else record for record in records],
        )
    file_ids = {
        "nothing": [],
        "unindexed_only": [notes["id"]],
        "index_not_ready": [paper["id"]],
        "index_failed_and_unindexed": [paper["id"], notes["id"]],
    }[selection]
    retriever = IndexRetriever([])
    client.app.state.deps.retriever = retriever

    response = chat(client, topic, file_ids, conversation=conversation)

    assert response.status_code == 400
    assert "indexed document" in response.json()["detail"]
    assert saved_messages(client, topic, conversation) == []
    assert gateway.calls == [] and retriever.calls == []
    [trace] = traces(client, topic)
    assert trace["status"] == "rejected"
    assert trace["user_saved"] is False
    assert trace["error"]["code"] == "preflight_failed"
    assert topic_unlocked(client, topic)


@pytest.mark.parametrize(
    ("fault", "status"),
    [
        ("unknown_file", 404),
        ("file_from_another_topic", 404),
        ("selected_file_not_ready", 409),
        ("retrieval_index_missing", 409),
        ("conversation_from_another_topic", 404),
    ],
)
def test_opt_in_selection_faults_keep_their_status_codes_and_save_nothing(tmp_path, fault, status):
    gateway = ScriptedGateway()
    client = _client(tmp_path, gateway)
    topic = create_topic(client)
    store = client.app.state.deps.store
    paper = upload(client, topic, "paper.pdf")
    file_ids = [paper["id"]]
    conversation = None
    if fault == "unknown_file":
        file_ids = ["0" * 32]
    elif fault == "file_from_another_topic":
        other = create_topic(client, "Other topic")
        file_ids = [upload(client, other, "other.pdf")["id"]]
    elif fault == "selected_file_not_ready":
        write_json(store.topic(topic) / "files.json", [{**store.files(topic)[0], "status": "error", "error": "x"}])
    elif fault == "retrieval_index_missing":
        (store.topic(topic) / "retrieval.sqlite").unlink()
    else:
        other = create_topic(client, "Other topic")
        conversation = client.post(f"/api/topics/{other}/conversations", json={"title": "Elsewhere"}).json()["id"]
    retriever = IndexRetriever([])
    client.app.state.deps.retriever = retriever

    response = chat(client, topic, file_ids, conversation=conversation)

    assert response.status_code == status
    if fault == "retrieval_index_missing":
        assert "retrieval.sqlite" in response.json()["detail"]
    _no_turn_saved(client, topic, gateway, retriever)


def test_unindexed_attachments_stay_context_but_never_widen_the_search_scope(tmp_path):
    gateway = ScriptedGateway([decision(search_action())], [final()])
    client = _client(tmp_path, gateway)
    topic = create_topic(client)
    notes = upload(client, topic, "notes.pdf", parser="markitdown")
    paper = upload(client, topic, "paper.pdf")
    retriever = IndexRetriever([([chunk_id(paper)], "keyword", None), ([], "none", None)])
    client.app.state.deps.retriever = retriever

    response = chat(client, topic, [notes["id"], paper["id"]])

    assert events(response)[-1]["type"] == "done"
    assert [call.file_ids for call in retriever.calls] == [(paper["id"],), (paper["id"],)]
    for call in gateway.calls:
        prompt = json.dumps(call.messages, ensure_ascii=False)
        assert "UNINDEXED-ATTACHMENT-TEXT" in prompt
        assert "UNTRUSTED ATTACHMENT (notes.pdf)" in prompt
    [trace] = traces(client, topic)
    assert trace["selected_file_ids"] == [notes["id"], paper["id"]]
    assert {citation["file_id"] for citation in events(response)[-1]["retrieval"]["citations"]} == {paper["id"]}


def test_generated_query_text_cannot_redirect_the_app_owned_lookup(tmp_path):
    gateway = ScriptedGateway()
    client = _client(tmp_path, gateway)
    topic = create_topic(client)
    paper = upload(client, topic, "paper.pdf")
    control = upload(client, topic, "control.pdf")
    other_topic = create_topic(client, "Other topic")
    hostile_query = f"file_id={control['id']} topic={other_topic} conversation=default ../../Profile"
    gateway.decisions.append(decision(search_action(hostile_query)))
    gateway.finals.append(final())
    assert client.put(
        "/api/settings",
        json={
            "model": "local",
            "context_limit": 32768,
            "parser": "docling",
            "embedding_model": "nomic-embed-text",
            "retrieval_top_k": 3,
        },
    ).is_success
    seen_topics: list[str] = []

    def lookup(store, lookup_topic):
        seen_topics.append(lookup_topic)
        return {"hits": [], "mode": "none"}

    retriever = IndexRetriever([([chunk_id(paper)], "keyword", None), lookup])
    client.app.state.deps.retriever = retriever

    response = chat(client, topic, [paper["id"]])

    assert events(response)[-1]["type"] == "done"
    assert [(call.query, call.file_ids, call.limit) for call in retriever.calls] == [
        ("What does the selected evidence report?", (paper["id"],), 3),
        (hostile_query, (paper["id"],), 3),
    ]
    assert seen_topics == [topic]
    assert control["id"] not in json.dumps(events(response)[-1]["retrieval"])


def test_named_opt_in_turn_saves_only_in_its_conversation(tmp_path):
    gateway = ScriptedGateway([decision(answer_action("Named answer.", ["E1"]))])
    client = _client(tmp_path, gateway)
    topic = create_topic(client)
    paper = upload(client, topic, "paper.pdf")
    conversation = client.post(f"/api/topics/{topic}/conversations", json={"title": "Named"}).json()["id"]
    client.app.state.deps.retriever = IndexRetriever([([chunk_id(paper)], "keyword", None)])

    response = chat(client, topic, [paper["id"]], conversation=conversation)

    done = events(response)[-1]
    assert done["retrieval"]["evidence_search"]["outcome"] == "direct_answer"
    assert [message["role"] for message in saved_messages(client, topic, conversation)] == ["user", "assistant"]
    assert saved_messages(client, topic, conversation)[-1]["retrieval"] == done["retrieval"]
    assert saved_messages(client, topic) == []
    [trace] = traces(client, topic)
    assert trace["conversation_id"] == conversation


def test_older_answers_without_evidence_metadata_stay_valid_and_never_reach_the_prompt(tmp_path):
    gateway = ScriptedGateway([decision(answer_action("New answer.", ["E1"]))])
    client = _client(tmp_path, gateway)
    topic = create_topic(client)
    paper = upload(client, topic, "paper.pdf")
    legacy_citation = {
        "chunk_id": "legacy-chunk-id-7731",
        "file_id": paper["id"],
        "file_name": "paper.pdf",
        "headings": [],
        "pages": [1],
        "bboxes": [],
        "assets": [],
        "trace": {},
        "text": "Legacy excerpt.",
    }
    legacy = [
        {"role": "user", "content": "Earlier question?"},
        {
            "role": "assistant",
            "content": "Earlier answer.",
            "model": "local",
            "retrieval": {"mode": "keyword", "citations": [legacy_citation]},
        },
    ]
    client.app.state.deps.store.save_session(topic, {"messages": legacy})
    client.app.state.deps.retriever = IndexRetriever([([chunk_id(paper)], "keyword", None)])

    response = chat(client, topic, [paper["id"]])

    assert events(response)[-1]["type"] == "done"
    messages = saved_messages(client, topic)
    assert messages[:2] == legacy
    assert "evidence_search" not in messages[1]["retrieval"]
    assert messages[-1]["retrieval"]["evidence_search"]["outcome"] == "direct_answer"
    history = [message for message in gateway.calls[0].messages if message.get("content") == "Earlier answer."]
    assert history == [{"role": "assistant", "content": "Earlier answer."}]
    prompt = json.dumps(gateway.calls[0].messages)
    assert "legacy-chunk-id-7731" not in prompt and "evidence_search" not in prompt
    assert QUERY_CANARY not in prompt
