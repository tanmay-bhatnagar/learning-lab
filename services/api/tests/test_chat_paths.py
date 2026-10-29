"""Pure validation and transitions for versioned conversation paths."""

from __future__ import annotations

import copy
import hashlib
import json
import uuid

import pytest

from lab.errors import CorruptData, InvalidInput
from lab.chat_paths import (
    active_messages,
    append_to_active_path,
    append_to_path,
    operation_message_id,
    start_candidate,
    prefix_before,
    publish_candidate,
    select_path,
    session_revision,
    upgrade_session,
    validate_session,
)


def _id(value: int) -> str:
    return str(uuid.UUID(int=value))


def _accepted_question(path_id: str, content: str, file_ids: list[str] | None = None) -> dict[str, object]:
    return {
        "id": operation_message_id(_id(11), "user"),
        "role": "user",
        "content": content,
        "file_ids": file_ids or [],
        "chat_operation": {
            "schema_version": 1,
            "operation_id": _id(11),
            "turn_id": _id(12),
            "status": "running",
            "path_id": path_id,
        },
    }


def _legacy() -> dict[str, object]:
    return {
        "messages": [
            {"role": "user", "content": "Question", "file_ids": ["paper-a"]},
            {"role": "assistant", "content": "Answer", "model": "local"},
            {"role": "user", "content": "Follow-up", "file_ids": []},
            {"role": "assistant", "content": "Follow-up answer"},
        ],
        "context": {"limit": 8192},
    }


def _v2() -> dict[str, object]:
    return {
        "schema_version": 2,
        "revision": 3,
        "messages": [
            {"id": _id(1), "role": "user", "content": "Question", "file_ids": []},
            {"id": _id(2), "role": "assistant", "content": "Answer"},
            {"id": _id(3), "role": "user", "content": "Follow-up", "file_ids": []},
            {"id": _id(4), "role": "assistant", "content": "Follow-up answer"},
        ],
        "paths": [{"id": _id(5), "message_ids": [_id(1), _id(2), _id(3), _id(4)]}],
        "active_path_id": _id(5),
        "context": {"limit": 8192},
    }


def test_upgrade_projects_legacy_session_deterministically_without_mutating_it():
    legacy = _legacy()
    before = copy.deepcopy(legacy)

    first = upgrade_session(legacy)
    second = upgrade_session(legacy)

    assert legacy == before
    assert first == second
    assert first["schema_version"] == 2
    assert first["revision"] == 0
    assert first["context"] == legacy["context"]
    assert [message["content"] for message in active_messages(first)] == [
        message["content"] for message in legacy["messages"]
    ]
    ids = [message["id"] for message in first["messages"]]
    assert len(ids) == len(set(ids)) == len(legacy["messages"])
    assert all(str(uuid.UUID(message_id)) == message_id for message_id in ids)
    assert first["paths"][0]["message_ids"] == ids


def test_legacy_ids_use_operation_and_import_identities_not_mutable_status_fields():
    legacy = {
        "messages": [
            {
                "role": "user",
                "content": "Question",
                "file_ids": [],
                "chat_operation": {
                    "schema_version": 1,
                    "operation_id": _id(21),
                    "turn_id": _id(22),
                    "status": "running",
                    "recovery_warning": "missing_trace",
                },
            },
            {
                "role": "user",
                "content": "Imported summary",
                "summary_import": {"import_id": "summary-id"},
            },
        ]
    }
    changed = copy.deepcopy(legacy)
    changed["messages"][0]["chat_operation"].update(status="interrupted", recovery_warning="trace_unavailable")

    assert [item["id"] for item in upgrade_session(legacy)["messages"]] == [
        item["id"] for item in upgrade_session(changed)["messages"]
    ]


def test_legacy_message_content_change_changes_content_derived_identity():
    legacy = _legacy()
    changed = copy.deepcopy(legacy)
    changed["messages"][0]["content"] = "Different question"

    assert upgrade_session(legacy)["messages"][0]["id"] != upgrade_session(changed)["messages"][0]["id"]


def test_revision_hash_covers_canonical_full_session_not_only_active_view():
    session = _v2()
    hidden = copy.deepcopy(session)
    hidden["messages"].append({"id": _id(6), "role": "tool", "content": "hidden record"})

    assert (
        session_revision(session)
        == hashlib.sha256(
            json.dumps(session, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
    )
    assert session_revision(hidden) != session_revision(session)


def test_active_projection_and_prefix_are_selected_path_only():
    session = _v2()
    other_path_id = _id(8)
    session["messages"].extend(
        [
            {"id": _id(6), "role": "user", "content": "Alternative question", "file_ids": []},
            {"id": _id(7), "role": "assistant", "content": "Alternative answer"},
        ]
    )
    session["paths"].append(
        {
            "id": other_path_id,
            "origin": {"path_id": _id(5), "question_message_id": _id(1)},
            "message_ids": [_id(6), _id(7)],
        }
    )

    assert [message["id"] for message in active_messages(session)] == [_id(1), _id(2), _id(3), _id(4)]
    assert [message["id"] for message in prefix_before(session, _id(5), _id(3))] == [_id(1), _id(2)]


def test_new_candidate_preserves_old_active_path_and_uses_edited_question_copy():
    original = _v2()
    before = copy.deepcopy(original)

    candidate = start_candidate(
        original,
        source_path_id=_id(5),
        target_message_id=_id(1),
        question_message=_accepted_question(_id(10), "Edited question copy", ["paper-b"]),
        path_id=_id(10),
    )

    assert original == before
    assert candidate["active_path_id"] == _id(5)
    assert candidate["paths"][1]["message_ids"] == [operation_message_id(_id(11), "user")]
    new_question = candidate["messages"][-1]
    assert new_question["content"] == "Edited question copy"
    assert new_question["file_ids"] == ["paper-b"]
    assert candidate["paths"][1]["origin"] == {"path_id": _id(5), "question_message_id": _id(1)}


def test_candidate_publication_selects_only_after_assistant_is_complete():
    candidate = start_candidate(
        _v2(),
        source_path_id=_id(5),
        target_message_id=_id(1),
        question_message=_accepted_question(_id(10), "Edited copy"),
        path_id=_id(10),
    )
    before = copy.deepcopy(candidate)

    completed_question = copy.deepcopy(candidate)
    completed_question["messages"][-1]["chat_operation"]["status"] = "completed"
    published = publish_candidate(
        completed_question,
        _id(10),
        {
            "id": operation_message_id(_id(11), "assistant"),
            "role": "assistant",
            "content": "New answer",
            "operation_id": _id(11),
            "turn_id": _id(12),
        },
    )

    assert candidate == before
    assert candidate["active_path_id"] == _id(5)
    assert published["active_path_id"] == _id(10)
    assert [message["content"] for message in active_messages(published)] == ["Edited copy", "New answer"]


def test_candidate_failure_does_not_change_active_path_or_append_to_other_branch():
    candidate = start_candidate(
        _v2(),
        source_path_id=_id(5),
        target_message_id=_id(1),
        question_message=_accepted_question(_id(10), "Edited copy"),
        path_id=_id(10),
    )
    incomplete = append_to_path(
        {
            **candidate,
            "messages": [
                *candidate["messages"][:-1],
                {
                    **candidate["messages"][-1],
                    "chat_operation": {**candidate["messages"][-1]["chat_operation"], "status": "incomplete"},
                },
                {
                    "id": operation_message_id(_id(11), "assistant"),
                    "role": "assistant",
                    "content": "Partial",
                    "operation_id": _id(11),
                    "turn_id": _id(12),
                    "incomplete": True,
                },
            ],
        },
        _id(10),
        operation_message_id(_id(11), "assistant"),
    )

    assert incomplete["active_path_id"] == _id(5)
    assert incomplete["paths"][1]["message_ids"] == [
        operation_message_id(_id(11), "user"),
        operation_message_id(_id(11), "assistant"),
    ]


def test_append_to_active_path_adds_reference_to_existing_full_ledger_message():
    session = _v2()
    session["messages"].append({"id": _id(6), "role": "user", "content": "Next", "file_ids": []})

    updated = append_to_active_path(session, _id(6))

    assert updated["paths"][0]["message_ids"] == [_id(1), _id(2), _id(3), _id(4), _id(6)]
    assert session["paths"][0]["message_ids"] == [_id(1), _id(2), _id(3), _id(4)]


def test_attaching_existing_import_reference_is_idempotent():
    session = _v2()
    with_import = {
        **session,
        "messages": [*session["messages"], {"id": _id(6), "role": "user", "content": "Summary import"}],
        "paths": [{**session["paths"][0], "message_ids": [*session["paths"][0]["message_ids"], _id(6)]}],
    }

    updated = append_to_active_path(with_import, _id(6))

    assert updated == with_import


@pytest.mark.parametrize(
    "mutate",
    [
        lambda value: value.update(schema_version=True),
        lambda value: value.update(schema_version=3),
        lambda value: value.update(active_path_id=_id(99)),
        lambda value: value["paths"][0].update(message_ids=[_id(1), _id(1)]),
        lambda value: value["paths"][0].update(message_ids=[_id(1), _id(99)]),
        lambda value: value["messages"][1].update(id=_id(1)),
        lambda value: value["messages"][0].update(id="not-a-uuid"),
    ],
)
def test_v2_validation_rejects_bad_versions_ids_and_references(mutate):
    session = _v2()
    mutate(session)

    with pytest.raises(CorruptData):
        validate_session(session)


def test_v2_validation_rejects_unhashable_message_role_as_domain_corruption():
    session = _v2()
    session["messages"][0]["role"] = ["user"]

    with pytest.raises(CorruptData):
        validate_session(session)


def test_v2_validation_rejects_cyclic_path_origins():
    session = _v2()
    first, second = _id(8), _id(9)
    session["messages"].extend(
        [
            {"id": _id(6), "role": "user", "content": "First candidate", "file_ids": []},
            {"id": _id(7), "role": "user", "content": "Second candidate", "file_ids": []},
        ]
    )
    session["paths"].extend(
        [
            {
                "id": first,
                "origin": {"path_id": second, "question_message_id": _id(7)},
                "message_ids": [_id(6)],
            },
            {
                "id": second,
                "origin": {"path_id": first, "question_message_id": _id(6)},
                "message_ids": [_id(7)],
            },
        ]
    )

    with pytest.raises(CorruptData):
        validate_session(session)


def test_v2_validation_rejects_generated_context_as_candidate_question():
    session = _v2()
    session["messages"].append(
        {
            "id": _id(6),
            "role": "user",
            "content": "Imported summary",
            "summary_import": {"import_id": "summary-id"},
        }
    )
    session["paths"].append(
        {
            "id": _id(8),
            "origin": {"path_id": _id(5), "question_message_id": _id(1)},
            "message_ids": [_id(6)],
        }
    )

    with pytest.raises(CorruptData):
        validate_session(session)


def test_prefix_target_must_be_a_learner_question_on_the_selected_path():
    with pytest.raises(InvalidInput):
        prefix_before(_v2(), _id(5), _id(2))
    with pytest.raises(InvalidInput):
        prefix_before(_v2(), _id(5), _id(99))


def test_path_selection_requires_existing_path_without_mutating_session():
    session = _v2()
    before = copy.deepcopy(session)

    with pytest.raises(InvalidInput):
        select_path(session, _id(99))

    assert session == before
