"""Where an opt-in turn notices prompt-relevant changes, and which changes it ignores."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass

import pytest
from fastapi.testclient import TestClient

from lab.conversation_profile import save_conversation_profile
from lab.evidence_result import INVALID_OUTPUT
from lab.storage import write_json, write_text
from lab.topic_progress_store import TopicProgressStore
from tests.evidence_search_support import (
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
    status_events,
    topic_unlocked,
    traces,
    upload,
)


@dataclass
class World:
    client: TestClient
    topic: str
    other_topic: str
    paper: dict
    notes: dict
    control: dict
    gateway: ScriptedGateway
    retriever: IndexRetriever

    @property
    def store(self):
        return self.client.app.state.deps.store


def _world(tmp_path, decisions, finals, lookups) -> World:
    gateway = ScriptedGateway(decisions, finals)
    client = TestClient(build_app(tmp_path, gateway, texts_by_filename={"paper.pdf": ["Paper one.", "Paper two."]}))
    topic = create_topic(client)
    other_topic = create_topic(client, "Unrelated topic")
    paper = upload(client, topic, "paper.pdf")
    notes = upload(client, topic, "notes.pdf", parser="markitdown")
    control = upload(client, topic, "control.pdf")
    retriever = IndexRetriever([([chunk_id(paper)], "keyword", None), *lookups])
    client.app.state.deps.retriever = retriever
    return World(client, topic, other_topic, paper, notes, control, gateway, retriever)


def _set_goal(world: World, topic: str) -> None:
    path = world.store.topic(topic) / "topic.json"
    write_json(path, {**json.loads(path.read_text(encoding="utf-8")), "learning_goal": "A different goal."})


def _rewrite_file_record(world: World, file_id: str, **changes) -> None:
    records = world.store.files(world.topic)
    write_json(
        world.store.topic(world.topic) / "files.json",
        [{**record, **changes} if record["id"] == file_id else record for record in records],
    )


def _rewrite_chunk_text(world: World, record: dict, index: int, text: str) -> None:
    with sqlite3.connect(world.store.topic(world.topic) / "retrieval.sqlite") as connection:
        changed = connection.execute(
            "UPDATE chunks SET text = ? WHERE chunk_id = ?", (text, chunk_id(record, index))
        ).rowcount
    assert changed == 1


MATERIAL: dict[str, Callable[[World], None]] = {
    "runtime_policy": lambda w: w.client.app.state.deps.config.runtime_policy_path.write_text(
        "Changed synthetic policy.\n", encoding="utf-8"
    ),
    "learning_goal": lambda w: _set_goal(w, w.topic),
    "topic_progress": lambda w: TopicProgressStore(w.store).save(
        w.topic, progress="Changed approved progress.", expected_revision=0
    ),
    "proficiency": lambda w: w.client.app.state.deps.profile_store.add_proficiency(
        concept="Synthetic concept", comfort="new", notes="", expected_revision=0
    ),
    "conversation_cv_preference": lambda w: save_conversation_profile(
        w.store, w.topic, "default", updates={"include_cv": True}, expected_revision=0
    ),
    "selected_file_record": lambda w: _rewrite_file_record(w, w.paper["id"], content_sha256="f" * 64),
    "selected_file_unindexed": lambda w: _rewrite_file_record(w, w.paper["id"], index_status="stale"),
    "selected_attachment_bytes": lambda w: write_text(
        w.store.file_path(w.topic, w.notes["markdown_name"]), "Changed attachment.\n"
    ),
    "supplied_chunk_text": lambda w: _rewrite_chunk_text(w, w.paper, 0, "Silently changed passage."),
}

UNRELATED: dict[str, Callable[[World], None]] = {
    "unselected_file_record": lambda w: _rewrite_file_record(w, w.control["id"], name="Renamed control.pdf"),
    "unselected_chunk_text": lambda w: _rewrite_chunk_text(w, w.control, 0, "Changed control passage."),
    "unsupplied_selected_chunk_text": lambda w: _rewrite_chunk_text(w, w.paper, 1, "Changed second paper passage."),
    "other_topic_goal": lambda w: _set_goal(w, w.other_topic),
}


def _select(world: World) -> list[str]:
    return [world.paper["id"], world.notes["id"]]


def _assert_stopped(world: World, response, *, statuses, gateway_calls, retriever_calls, lookup_count):
    assert response.status_code == 200
    stream = events(response)
    assert status_events(stream) == statuses
    assert stream[-1] == {"type": "error", "message": INVALID_OUTPUT}
    assert not [event for event in stream if event["type"] in {"token", "done"}]
    assert len(world.gateway.calls) == gateway_calls
    assert len(world.retriever.calls) == retriever_calls
    user, assistant = saved_messages(world.client, world.topic)
    assert user["chat_operation"]["status"] == "incomplete"
    assert assistant["incomplete"] is True and assistant["content"] == ""
    assert assistant["retrieval"]["evidence_search"]["outcome"] == "error"
    assert assistant["retrieval"]["evidence_search"]["lookup_count"] == lookup_count
    [trace] = traces(world.client, world.topic)
    assert trace["status"] == "error"
    assert trace["error"]["code"] == "snapshot_changed"
    assert topic_unlocked(world.client, world.topic)


@pytest.mark.parametrize("change", sorted(set(MATERIAL) - {"supplied_chunk_text"}))
def test_change_during_initial_retrieval_stops_before_any_model_call(tmp_path, change):
    world = _world(tmp_path, [], [], [])
    world.retriever.before_call = lambda index: MATERIAL[change](world)

    response = chat(world.client, world.topic, _select(world))

    _assert_stopped(world, response, statuses=[("deciding", None)], gateway_calls=0, retriever_calls=1, lookup_count=0)


def test_retrieved_text_that_no_longer_matches_its_stored_hash_is_refused_before_any_model_call(tmp_path):
    world = _world(tmp_path, [], [], [])
    _rewrite_chunk_text(world, world.paper, 0, "Silently changed passage.")

    response = chat(world.client, world.topic, _select(world))

    assert response.status_code == 400
    assert world.gateway.calls == []
    assert saved_messages(world.client, world.topic) == []
    assert topic_unlocked(world.client, world.topic)


@pytest.mark.parametrize("change", sorted(MATERIAL))
def test_change_during_decision_stops_before_the_follow_up_lookup(tmp_path, change):
    world = _world(tmp_path, [], [final()], [([], "none", None)])

    def script(_index):
        MATERIAL[change](world)
        return decision(search_action())

    world.gateway.decisions.append(script)

    response = chat(world.client, world.topic, _select(world))

    _assert_stopped(world, response, statuses=[("deciding", None)], gateway_calls=1, retriever_calls=1, lookup_count=0)


@pytest.mark.parametrize("change", sorted(MATERIAL))
def test_change_during_decision_stops_before_the_invalid_action_fallback(tmp_path, change):
    world = _world(tmp_path, [], [final()], [])

    def script(_index):
        MATERIAL[change](world)
        return decision("not an action")

    world.gateway.decisions.append(script)

    response = chat(world.client, world.topic, _select(world))

    _assert_stopped(world, response, statuses=[("deciding", None)], gateway_calls=1, retriever_calls=1, lookup_count=0)


@pytest.mark.parametrize("change", sorted(MATERIAL))
def test_change_during_lookup_stops_before_the_final_answer(tmp_path, change):
    world = _world(tmp_path, [decision(search_action())], [final()], [([], "none", None)])
    world.retriever.before_call = lambda index: MATERIAL[change](world) if index == 1 else None

    response = chat(world.client, world.topic, _select(world))

    _assert_stopped(
        world,
        response,
        statuses=[("deciding", None), ("searching", None)],
        gateway_calls=1,
        retriever_calls=2,
        lookup_count=1,
    )


@pytest.mark.parametrize("change", sorted(UNRELATED))
def test_unrelated_changes_during_lookup_do_not_invalidate_the_turn(tmp_path, change):
    world = _world(tmp_path, [decision(search_action())], [final("Fresh final.")], [([], "none", None)])
    world.retriever.before_call = lambda index: UNRELATED[change](world) if index == 1 else None

    response = chat(world.client, world.topic, _select(world))

    assert events(response)[-1]["type"] == "done"
    assert len(world.gateway.calls) == 2
    assert saved_messages(world.client, world.topic)[-1]["content"] == "Fresh final."
    [trace] = traces(world.client, world.topic)
    assert trace["status"] == "completed"


def test_direct_answer_publishes_what_the_decision_saw_without_a_second_check(tmp_path):
    world = _world(tmp_path, [], [], [])

    def script(_index):
        _set_goal(world, world.topic)
        return decision(answer_action("Direct.", ["E1"]))

    world.gateway.decisions.append(script)

    response = chat(world.client, world.topic, _select(world))

    assert events(response)[-1]["type"] == "done"
    assert saved_messages(world.client, world.topic)[-1]["retrieval"]["evidence_search"]["outcome"] == "direct_answer"
