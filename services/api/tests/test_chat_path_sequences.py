"""Invariants of pure conversation transitions over generated operation sequences."""

from __future__ import annotations

import copy
import random

import pytest

from lab.chat_operations import (
    accept_operation,
    operation_for_request,
    publish_operation,
    validate_operations,
)
from lab.chat_paths import active_messages, append_to_active_path, select_path, session_revision, upgrade_session
from lab.chat_reprocessing import accept_reprocessing, canonical_view, prepare_reprocessing, request_fingerprint
from lab.chat_session import history_messages
from lab.errors import Conflict
from lab.session_format import decode_session, encode_session
from tests.conversation_support import interrupt, legacy_session, random_id, reprocess_spec

SEEDS = range(40)
STEPS = 24
OUTCOMES = ("completed", "incomplete", "interrupted")


def _visible_question_indexes(session: dict[str, object]) -> list[int]:
    return [
        index
        for index, message in enumerate(active_messages(session))
        if message.get("role") == "user" and "summary_import" not in message and "prerequisite_import" not in message
    ]


def _publish(session: dict[str, object], operation_id: str, outcome: str, rng: random.Random) -> dict[str, object]:
    if outcome == "interrupted":
        return interrupt(session, operation_id)
    assistant: dict[str, object] = {"role": "assistant", "content": f"answer {rng.getrandbits(16)}"}
    if outcome == "incomplete":
        assistant["incomplete"] = True
    return publish_operation(session, assistant, operation_id)


def _step(session: dict[str, object], rng: random.Random, accepted_requests: list[tuple[str, str]]):
    """Apply one generated action and return (action, details, updated session)."""
    is_v2 = session.get("schema_version") == 2
    actions = ["follow_up", "regenerate", "import"] + (["select", "select", "replay"] if is_v2 else [])
    action = rng.choice(actions)
    questions = _visible_question_indexes(session)
    if action == "regenerate" and not questions:
        action = "follow_up"
    if action == "replay" and not accepted_requests:
        action = "select"

    if action == "follow_up":
        operation_id, outcome = random_id(rng), rng.choice(OUTCOMES)
        path_id = session["active_path_id"] if is_v2 else None
        accepted = accept_operation(session, "follow-up", [], operation_id, random_id(rng), path_id=path_id)
        return action, {"outcome": outcome}, _publish(accepted, operation_id, outcome, rng)
    if action == "regenerate":
        target_index = rng.choice(questions)
        spec = reprocess_spec(session, target_index, request_id=random_id(rng), question=f"edit {rng.getrandbits(16)}")
        plan = prepare_reprocessing(session, spec)
        assert list(plan.history) == active_messages(session)[:target_index]
        operation_id, outcome = random_id(rng), rng.choice(OUTCOMES)
        accepted = accept_reprocessing(session, spec, operation_id=operation_id, turn_id=random_id(rng))
        accepted_requests.append((spec.request_id, request_fingerprint(spec)))
        details = {"outcome": outcome, "candidate": operation_id, "target_index": target_index, "accepted": accepted}
        return action, details, _publish(accepted, operation_id, outcome, rng)
    if action == "import":
        current = upgrade_session(session)
        record = {
            "id": random_id(rng),
            "role": "user",
            "content": "Saved section summary",
            "summary_import": {"import_id": random_id(rng)},
        }
        with_record = {**current, "messages": [*current["messages"], record]}
        return action, {}, append_to_active_path(with_record, record["id"])
    if action == "select":
        path_id = rng.choice(session["paths"])["id"]
        return action, {"path_id": path_id}, select_path(session, path_id)
    request_id, fingerprint = rng.choice(accepted_requests)
    assert operation_for_request(session, request_id, fingerprint)["reprocessing"]["request_id"] == request_id
    with pytest.raises(Conflict):
        operation_for_request(session, request_id, "0" * 64)
    return action, {}, session


def _assert_view_invariants(session: dict[str, object]) -> None:
    view = canonical_view(session)
    visible = view["messages"]
    paths = {path["id"]: path["message_ids"] for path in view["paths"]}
    records = {message["id"]: message for message in upgrade_session(session)["messages"]}
    assert [message["id"] for message in visible] == paths[view["active_path_id"]]
    question_indexes = _visible_question_indexes(session)
    assert [version["question_message_id"] for version in view["versions"]] == [
        visible[index]["id"] for index in question_indexes
    ]
    for index, version in zip(question_indexes, view["versions"], strict=True):
        selected = [alternative for alternative in version["alternatives"] if alternative["selected"]]
        assert len(selected) == 1
        assert selected[0]["message_id"] == version["question_message_id"]
        assert selected[0]["path_id"] == view["active_path_id"]
        message_ids = [alternative["message_id"] for alternative in version["alternatives"]]
        assert len(message_ids) == len(set(message_ids))
        for alternative in version["alternatives"]:
            alternative_path = paths[alternative["path_id"]]
            assert alternative_path[index] == alternative["message_id"]
            assert alternative_path[:index] == paths[view["active_path_id"]][:index]
            marker = records[alternative["message_id"]].get("chat_operation")
            assert alternative["status"] == (marker["status"] if marker else "saved")
    for message in history_messages({"messages": visible}):
        assert set(message) <= {"role", "content", "thinking"}


def _assert_transition(before: dict[str, object], after: dict[str, object], action: str, details: dict) -> None:
    old, new = upgrade_session(before), upgrade_session(after)
    changed = after != before
    assert (session_revision(after) != session_revision(before)) is changed
    if before.get("schema_version") == 2:
        assert (new["revision"] > old["revision"]) is changed
    new_records = {message["id"]: message for message in new["messages"]}
    for record in old["messages"]:
        kept = new_records[record["id"]]
        if "chat_operation" in record and record["chat_operation"]["status"] == "running":
            continue
        assert kept == record
    if before.get("schema_version") != 2 and after.get("schema_version") != 2:
        return
    old_paths = {path["id"]: path for path in old["paths"]}
    new_paths = {path["id"]: path for path in new["paths"]}
    assert set(old_paths) <= set(new_paths)
    for path_id, path in old_paths.items():
        assert new_paths[path_id]["message_ids"][: len(path["message_ids"])] == path["message_ids"]
        assert new_paths[path_id].get("origin") == path.get("origin")
    if before.get("schema_version") == 2:
        if action in {"follow_up", "import"}:
            for path_id, path in old_paths.items():
                if path_id != old["active_path_id"]:
                    assert new_paths[path_id] == path
        if action == "select":
            assert new["active_path_id"] == details["path_id"]
        elif action == "regenerate" and details["outcome"] == "completed":
            assert new["active_path_id"] == details["candidate"]
        else:
            assert new["active_path_id"] == old["active_path_id"]
    elif action == "regenerate":
        expected = details["candidate"] if details["outcome"] == "completed" else old["active_path_id"]
        assert new["active_path_id"] == expected
    if action == "regenerate":
        accepted = details["accepted"]
        assert accepted["active_path_id"] == old["active_path_id"]
        candidate = next(path for path in new["paths"] if path["id"] == details["candidate"])
        target = details["target_index"]
        assert candidate["message_ids"][:target] == [message["id"] for message in active_messages(before)][:target]
        assert candidate["origin"]["question_message_id"] == active_messages(before)[target]["id"]


@pytest.mark.parametrize("seed", SEEDS)
def test_generated_operation_sequences_preserve_ledger_paths_and_selection(seed):
    rng = random.Random(seed)
    session: dict[str, object] = legacy_session(rng.randint(0, 2))
    accepted_requests: list[tuple[str, str]] = []
    for _ in range(STEPS):
        before = copy.deepcopy(session)
        action, details, updated = _step(session, rng, accepted_requests)
        assert session == before, action
        validate_operations(updated)
        if updated.get("schema_version") == 2:
            assert decode_session(encode_session(updated)) == updated
        _assert_view_invariants(updated)
        _assert_transition(before, updated, action, details)
        session = updated
    assert session.get("schema_version") == 2 or not accepted_requests


def test_sequence_generator_reaches_nested_regeneration_and_selection():
    reached: set[str] = set()
    for seed in SEEDS:
        rng = random.Random(seed)
        session: dict[str, object] = legacy_session(rng.randint(0, 2))
        accepted: list[tuple[str, str]] = []
        for _ in range(STEPS):
            action, details, session = _step(session, rng, accepted)
            reached.add(action if action != "regenerate" else f"regenerate_{details['outcome']}")
        if session.get("schema_version") == 2 and any(path.get("origin") for path in session["paths"]):
            origins = {path["origin"]["path_id"] for path in session["paths"] if path.get("origin")}
            if origins & {path["id"] for path in session["paths"] if path.get("origin")}:
                reached.add("nested_origin")
    assert reached >= {
        "follow_up",
        "import",
        "select",
        "replay",
        "regenerate_completed",
        "regenerate_incomplete",
        "regenerate_interrupted",
        "nested_origin",
    }
