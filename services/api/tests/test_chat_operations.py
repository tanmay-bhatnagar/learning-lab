"""Pure identities linking accepted chat turns to their publications."""

from __future__ import annotations

import copy
import uuid

import pytest

from lab.errors import CorruptData
from lab.chat_operations import (
    accept_operation,
    assistant_for_operation,
    publish_operation,
    validate_operations,
)


def _id() -> str:
    return str(uuid.uuid4())


def _accepted(session: dict[str, object] | None = None) -> tuple[dict[str, object], str, str]:
    operation_id = _id()
    turn_id = _id()
    accepted = accept_operation(session or {"messages": []}, "Question", ["file-a"], operation_id, turn_id)
    return accepted, operation_id, turn_id


def test_accept_saves_user_and_running_operation_together_without_mutating_input():
    original: dict[str, object] = {"messages": [{"role": "assistant", "content": "Earlier"}], "context": {"x": 1}}
    before = copy.deepcopy(original)
    operation_id = _id()
    turn_id = _id()

    updated = accept_operation(original, "Question", ["file-a"], operation_id, turn_id)

    assert original == before
    assert updated["context"] == {"x": 1}
    assert updated["messages"] == [
        {"role": "assistant", "content": "Earlier"},
        {
            "role": "user",
            "content": "Question",
            "file_ids": ["file-a"],
            "chat_operation": {
                "schema_version": 1,
                "operation_id": operation_id,
                "turn_id": turn_id,
                "status": "running",
            },
        },
    ]


@pytest.mark.parametrize(
    ("assistant", "expected_status"),
    [
        ({"role": "assistant", "content": "Answer"}, "completed"),
        ({"role": "assistant", "content": "Partial", "incomplete": True}, "incomplete"),
    ],
)
def test_publish_links_assistant_and_updates_operation_atomically(assistant, expected_status):
    accepted, operation_id, turn_id = _accepted()
    before = copy.deepcopy(accepted)

    published = publish_operation(accepted, assistant, operation_id)

    assert accepted == before
    messages = published["messages"]
    assert messages[-1] == {**assistant, "operation_id": operation_id, "turn_id": turn_id}
    assert messages[0]["chat_operation"]["status"] == expected_status


def test_accept_rejects_duplicate_operation_or_turn_identity():
    accepted, operation_id, turn_id = _accepted()

    with pytest.raises(CorruptData, match="(?i)duplicate"):
        accept_operation(accepted, "Question again", [], operation_id, _id())
    with pytest.raises(CorruptData, match="(?i)duplicate"):
        accept_operation(accepted, "Question again", [], _id(), turn_id)


def test_accept_rejects_malformed_existing_operation_markers():
    malformed = {
        "messages": [
            {
                "role": "user",
                "content": "Old",
                "chat_operation": {
                    "schema_version": 9,
                    "operation_id": "broken",
                    "turn_id": "broken",
                    "status": "running",
                },
            }
        ]
    }

    with pytest.raises(CorruptData):
        accept_operation(malformed, "New", [], _id(), _id())


def test_publish_rejects_missing_or_duplicate_operation_links():
    accepted, operation_id, _turn_id = _accepted()
    with pytest.raises(CorruptData):
        publish_operation(accepted, {"role": "assistant", "content": "Answer"}, _id())

    duplicated = {
        "messages": [
            *accepted["messages"],
            {"role": "assistant", "content": "Old answer", "operation_id": operation_id},
        ]
    }
    with pytest.raises(CorruptData):
        publish_operation(duplicated, {"role": "assistant", "content": "Answer"}, operation_id)


def test_publish_does_not_allow_terminal_operation_to_be_published_twice():
    accepted, operation_id, _turn_id = _accepted()
    completed = publish_operation(accepted, {"role": "assistant", "content": "Answer"}, operation_id)

    with pytest.raises(CorruptData):
        publish_operation(completed, {"role": "assistant", "content": "Second answer"}, operation_id)


def test_validator_allows_running_marker_with_exact_saved_assistant_for_recovery():
    accepted, operation_id, turn_id = _accepted()
    messages = list(accepted["messages"])
    messages.append(
        {
            "role": "assistant",
            "content": "Saved before the marker update.",
            "operation_id": operation_id,
            "turn_id": turn_id,
        }
    )
    stale = {**accepted, "messages": messages}

    assert validate_operations(stale)[0]["status"] == "running"
    assert assistant_for_operation(stale, operation_id)["content"] == "Saved before the marker update."
    with pytest.raises(CorruptData, match="already has"):
        publish_operation(stale, {"role": "assistant", "content": "Duplicate"}, operation_id)


@pytest.mark.parametrize(
    "marker",
    [
        {
            "schema_version": True,
            "operation_id": "00000000-0000-4000-8000-000000000001",
            "turn_id": "00000000-0000-4000-8000-000000000002",
            "status": "running",
        },
        {
            "schema_version": 1,
            "operation_id": "00000000-0000-4000-8000-000000000001",
            "turn_id": "00000000-0000-4000-8000-000000000002",
            "status": [],
        },
    ],
)
def test_validator_rejects_malformed_version_and_status_without_type_error(marker):
    with pytest.raises(CorruptData):
        validate_operations(
            {"messages": [{"role": "user", "content": "Question", "file_ids": [], "chat_operation": marker}]}
        )


@pytest.mark.parametrize(
    "assistant",
    [
        {"role": "assistant", "content": None},
        {"role": "assistant", "content": "Answer", "incomplete": "false"},
    ],
)
def test_publish_rejects_invalid_assistant_payload(assistant):
    accepted, operation_id, _turn_id = _accepted()
    with pytest.raises(CorruptData):
        publish_operation(accepted, assistant, operation_id)


_OPERATION = "00000000-0000-4000-8000-0000000000a1"
_TURN = "00000000-0000-4000-8000-0000000000a2"


def _user(status: str, **marker_updates: object) -> dict[str, object]:
    return {
        "role": "user",
        "content": "Question",
        "file_ids": [],
        "chat_operation": {
            "schema_version": 1,
            "operation_id": _OPERATION,
            "turn_id": _TURN,
            "status": status,
            **marker_updates,
        },
    }


def _assistant(**updates: object) -> dict[str, object]:
    return {"role": "assistant", "content": "Answer", "operation_id": _OPERATION, "turn_id": _TURN, **updates}


@pytest.mark.parametrize(
    ("status", "assistant", "valid"),
    [
        ("running", None, True),
        ("running", _assistant(), True),
        ("running", _assistant(incomplete=True), True),
        ("completed", _assistant(), True),
        ("completed", _assistant(incomplete=False), True),
        ("completed", None, False),
        ("completed", _assistant(incomplete=True), False),
        ("incomplete", _assistant(incomplete=True), True),
        ("incomplete", None, False),
        ("incomplete", _assistant(), False),
        ("interrupted", None, True),
        ("interrupted", _assistant(), False),
        ("interrupted", _assistant(incomplete=True), False),
    ],
)
def test_operation_status_must_agree_with_its_linked_assistant(status, assistant, valid):
    session = {"messages": [_user(status), *([assistant] if assistant else [])]}

    if valid:
        assert validate_operations(session)[0]["status"] == status
    else:
        with pytest.raises(CorruptData):
            validate_operations(session)


@pytest.mark.parametrize(
    "messages",
    [
        pytest.param([_user("running"), _assistant(role="user")], id="link-on-user"),
        pytest.param([_user("running"), _assistant(operation_id="op")], id="link-operation-not-uuid"),
        pytest.param([_user("running"), _assistant(turn_id=None)], id="link-missing-turn"),
        pytest.param([_user("running"), _assistant(turn_id=_OPERATION)], id="link-turn-mismatch"),
        pytest.param([_user("running"), _assistant(operation_id=_TURN)], id="link-unknown-operation"),
        pytest.param([_user("running"), _assistant(content=None)], id="assistant-content-not-text"),
        pytest.param([_user("running"), _assistant(incomplete="yes")], id="assistant-incomplete-not-bool"),
        pytest.param([_user("running"), _assistant(), _assistant()], id="duplicate-assistant"),
        pytest.param([_user("running"), _user("running")], id="duplicate-operation"),
        pytest.param([_user("running"), {**_user("running"), "content": None}], id="marker-content-not-text"),
        pytest.param([{**_user("running"), "file_ids": "paper"}], id="marker-file-ids-not-list"),
        pytest.param([{**_user("running"), "file_ids": None}], id="marker-file-ids-missing"),
        pytest.param([{**_user("running"), "role": "assistant"}], id="marker-on-assistant"),
        pytest.param([_user("cancelled")], id="unknown-status"),
        pytest.param([_user("running", recovery_warning="crashed")], id="unknown-warning"),
        pytest.param([_user("running", path_id="path")], id="path-not-uuid"),
        pytest.param([_user("running", reprocessing={"request_id": _OPERATION})], id="partial-reprocessing"),
        pytest.param(["text"], id="message-not-object"),
    ],
)
def test_malformed_operation_links_are_corrupt(messages):
    with pytest.raises(CorruptData):
        validate_operations({"messages": messages})


@pytest.mark.parametrize("warning", ["missing_trace", "conflicting_trace", "trace_unavailable"])
def test_documented_recovery_warnings_are_valid_marker_fields(warning):
    session = {"messages": [_user("interrupted", recovery_warning=warning)]}

    assert validate_operations(session)[0]["recovery_warning"] == warning


def test_unlinked_legacy_messages_stay_valid_without_identity_metadata():
    session = {"messages": [{"role": "user", "content": "Old"}, {"role": "assistant", "content": "Old answer"}]}

    assert validate_operations(session) == ()


def test_validated_operations_are_copies_of_saved_markers():
    session = {"messages": [_user("running")]}

    operation = validate_operations(session)[0]
    operation["status"] = "completed"

    assert session["messages"][0]["chat_operation"]["status"] == "running"


@pytest.mark.parametrize(
    "assistant",
    [
        pytest.param({"role": "user", "content": "Answer"}, id="not-assistant"),
        pytest.param({"role": "assistant", "content": "Answer", "operation_id": _id()}, id="other-operation"),
        pytest.param({"role": "assistant", "content": "Answer", "turn_id": _id()}, id="other-turn"),
    ],
)
def test_publish_rejects_assistant_identity_from_another_turn(assistant):
    accepted, operation_id, _turn_id = _accepted()
    before = copy.deepcopy(accepted)

    with pytest.raises(CorruptData):
        publish_operation(accepted, assistant, operation_id)

    assert accepted == before


@pytest.mark.parametrize("status", ["completed", "incomplete", "interrupted"])
def test_publish_requires_a_running_operation(status):
    assistant = _assistant(incomplete=True) if status == "incomplete" else _assistant()
    messages = [_user(status), *([assistant] if status != "interrupted" else [])]

    with pytest.raises(CorruptData):
        publish_operation({"messages": messages}, {"role": "assistant", "content": "Late"}, _OPERATION)


def test_publish_updates_only_its_own_operation_marker():
    first, first_operation, _ = _accepted()
    second, second_operation, second_turn = _accepted(first)

    published = publish_operation(second, {"role": "assistant", "content": "Second answer"}, second_operation)

    assert published["messages"][0] == second["messages"][0]
    assert published["messages"][0]["chat_operation"]["operation_id"] == first_operation
    assert published["messages"][0]["chat_operation"]["status"] == "running"
    assert published["messages"][1]["chat_operation"]["status"] == "completed"
    assert published["messages"][2]["operation_id"] == second_operation
    assert published["messages"][2]["turn_id"] == second_turn


@pytest.mark.parametrize(
    ("operation_id", "turn_id"),
    [("operation", _id()), (_id(), "turn"), (None, _id()), ("ABCDEF01-2345-4789-ABCD-EF0123456789", _id())],
)
def test_accept_rejects_non_canonical_identities(operation_id, turn_id):
    with pytest.raises(CorruptData):
        accept_operation({"messages": []}, "Question", [], operation_id, turn_id)


@pytest.mark.parametrize(
    ("content", "file_ids"),
    [(None, []), ("Question", None), ("Question", "paper"), ("Question", [1])],
)
def test_accept_rejects_invalid_user_payload(content, file_ids):
    with pytest.raises(CorruptData):
        accept_operation({"messages": []}, content, file_ids, _id(), _id())


def test_legacy_acceptance_refuses_path_selection():
    from lab.errors import InvalidInput

    with pytest.raises(InvalidInput):
        accept_operation({"messages": []}, "Question", [], _id(), _id(), path_id=_id())


def test_accept_copies_caller_file_ids():
    file_ids = ["file-a"]
    accepted = accept_operation({"messages": []}, "Question", file_ids, _id(), _id())

    file_ids.append("file-b")

    assert accepted["messages"][-1]["file_ids"] == ["file-a"]
