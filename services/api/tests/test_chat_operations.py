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
