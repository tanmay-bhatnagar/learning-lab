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


_LETTERED = str(uuid.UUID(int=0xABCDEF0123456789ABCDEF0123456789))


def _uppercase_first_message_identity(session: dict[str, object]) -> None:
    session["messages"][0]["id"] = _LETTERED.upper()
    for path in session["paths"]:
        path["message_ids"] = [_LETTERED.upper() if item == _id(1) else item for item in path["message_ids"]]


def _with_candidate() -> dict[str, object]:
    session = _v2()
    session["messages"].extend(
        [
            {"id": _id(6), "role": "user", "content": "Edited follow-up", "file_ids": []},
            {"id": _id(7), "role": "assistant", "content": "New follow-up answer"},
        ]
    )
    session["paths"].append(
        {
            "id": _id(8),
            "origin": {"path_id": _id(5), "question_message_id": _id(3)},
            "message_ids": [_id(1), _id(2), _id(6), _id(7)],
        }
    )
    return session


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(lambda value: value.update(revision=-1), id="negative-revision"),
        pytest.param(lambda value: value.update(revision=True), id="boolean-revision"),
        pytest.param(lambda value: value.update(revision="3"), id="string-revision"),
        pytest.param(lambda value: value.update(messages={}), id="messages-not-list"),
        pytest.param(lambda value: value.update(paths={}), id="paths-not-list"),
        pytest.param(lambda value: value["messages"].append("text"), id="message-not-object"),
        pytest.param(lambda value: value["paths"].append("path"), id="path-not-object"),
        pytest.param(lambda value: value["messages"][0].update(role="robot"), id="unknown-role"),
        pytest.param(lambda value: value["messages"][0].update(content=5), id="content-not-text"),
        pytest.param(lambda value: value["messages"][0].update(file_ids="paper"), id="file-ids-not-list"),
        pytest.param(lambda value: value["messages"][0].update(file_ids=[1]), id="file-id-not-text"),
        pytest.param(_uppercase_first_message_identity, id="non-canonical-uuid"),
        pytest.param(
            lambda value: value["messages"].append({**value["messages"][0], "content": "Shadow"}),
            id="duplicate-message-id",
        ),
        pytest.param(lambda value: value["paths"][0].update(id="path"), id="path-id-not-uuid"),
        pytest.param(lambda value: value["paths"][1].update(id=_id(5)), id="duplicate-path-id"),
        pytest.param(lambda value: value["paths"][0].update(message_ids=None), id="message-ids-not-list"),
        pytest.param(lambda value: value.update(active_path_id=None), id="active-path-missing"),
        pytest.param(lambda value: value["paths"][1].update(origin="path"), id="origin-not-object"),
        pytest.param(lambda value: value["paths"][1]["origin"].update(path_id=_id(99)), id="origin-parent-missing"),
        pytest.param(
            lambda value: value["paths"][1]["origin"].update(question_message_id="question"), id="origin-question-id"
        ),
        pytest.param(
            lambda value: value["paths"][1]["origin"].update(question_message_id=_id(6)),
            id="origin-question-outside-parent",
        ),
        pytest.param(
            lambda value: value["paths"][1]["origin"].update(question_message_id=_id(4)),
            id="origin-question-is-assistant",
        ),
        pytest.param(
            lambda value: value["paths"][1].update(message_ids=[_id(2), _id(1), _id(6), _id(7)]),
            id="prefix-not-preserved",
        ),
        pytest.param(lambda value: value["paths"][1].update(message_ids=[_id(1), _id(2)]), id="no-replacement"),
        pytest.param(
            lambda value: value["paths"][1].update(message_ids=[_id(1), _id(2), _id(3), _id(7)]),
            id="replacement-is-origin-question",
        ),
        pytest.param(
            lambda value: value["paths"][1].update(message_ids=[_id(1), _id(2), _id(7)]),
            id="replacement-is-assistant",
        ),
    ],
)
def test_v2_validation_rejects_each_corrupt_ledger_or_origin_shape(mutate):
    session = _with_candidate()
    validate_session(session)
    mutate(session)

    with pytest.raises(CorruptData):
        validate_session(session)


def test_v2_validation_rejects_self_referencing_origin_cycle():
    session = _with_candidate()
    session["paths"][1]["origin"] = {"path_id": _id(8), "question_message_id": _id(6)}
    session["paths"][1]["message_ids"] = [_id(1), _id(2), _id(6), _id(7)]

    with pytest.raises(CorruptData):
        validate_session(session)


@pytest.mark.parametrize(
    "value",
    [None, [], "session", {"schema_version": "2", "messages": []}, {"schema_version": 1.0, "messages": []}],
)
def test_upgrade_rejects_non_session_values_and_non_integer_versions(value):
    with pytest.raises(CorruptData):
        upgrade_session(value)


@pytest.mark.parametrize(
    "messages",
    [None, {}, ["text"], [{"role": "user"}], [{"content": "Answer"}], [{"role": 1, "content": "x"}]],
)
def test_upgrade_rejects_malformed_legacy_messages(messages):
    with pytest.raises(CorruptData):
        upgrade_session({"messages": messages})


def test_upgrade_of_validated_v2_returns_independent_copy():
    session = _with_candidate()

    upgraded = upgrade_session(session)
    upgraded["messages"][0]["content"] = "Changed copy"
    upgraded["paths"][0]["message_ids"].append(_id(6))

    assert session == _with_candidate()


@pytest.mark.parametrize(
    ("target", "expected"),
    [(_id(1), []), (_id(3), [_id(1), _id(2)])],
)
def test_prefix_is_exactly_the_messages_strictly_before_each_question(target, expected):
    session = _with_candidate()
    before = copy.deepcopy(session)

    prefix = prefix_before(session, _id(5), target)
    prefix[0:0] = [{"id": "mutated"}]

    assert [message["id"] for message in prefix[1:]] == expected
    assert session == before


def test_prefix_on_candidate_path_shares_original_records_before_the_replacement():
    session = _with_candidate()

    assert [message["id"] for message in prefix_before(session, _id(8), _id(6))] == [_id(1), _id(2)]
    with pytest.raises(InvalidInput):
        prefix_before(session, _id(8), _id(3))
    with pytest.raises(InvalidInput):
        prefix_before(session, _id(99), _id(1))


def test_prefix_refuses_generated_imports_as_targets():
    session = _v2()
    for marker in ("summary_import", "prerequisite_import"):
        imported = copy.deepcopy(session)
        imported["messages"].append(
            {"id": _id(6), "role": "user", "content": "Imported", marker: {"import_id": "synthetic"}}
        )
        imported["paths"][0]["message_ids"].append(_id(6))

        with pytest.raises(InvalidInput):
            prefix_before(imported, _id(5), _id(6))


def test_active_messages_reads_an_explicit_path_and_returns_copies():
    session = _with_candidate()

    selected = active_messages(session, _id(8))
    selected[0]["content"] = "Changed copy"

    assert [message["id"] for message in active_messages(session, _id(8))] == [_id(1), _id(2), _id(6), _id(7)]
    assert session["messages"][0]["content"] == "Question"
    with pytest.raises(InvalidInput):
        active_messages(session, _id(99))


def test_selecting_the_active_path_is_a_no_op_and_another_path_bumps_revision_once():
    session = _with_candidate()

    same = select_path(session, _id(5))
    other = select_path(session, _id(8))

    assert same == session
    assert same is not session
    assert other["active_path_id"] == _id(8)
    assert other["revision"] == session["revision"] + 1
    assert {key: value for key, value in other.items() if key not in {"active_path_id", "revision"}} == {
        key: value for key, value in session.items() if key not in {"active_path_id", "revision"}
    }


def test_appending_to_one_path_leaves_every_other_path_unchanged():
    session = _with_candidate()
    session["messages"].append({"id": _id(9), "role": "user", "content": "Next", "file_ids": []})

    updated = append_to_path(session, _id(8), _id(9))

    assert updated["paths"][0] == session["paths"][0]
    assert updated["paths"][1]["message_ids"] == [_id(1), _id(2), _id(6), _id(7), _id(9)]
    assert updated["revision"] == session["revision"] + 1
    with pytest.raises(InvalidInput):
        append_to_path(session, _id(8), _id(99))
    with pytest.raises(InvalidInput):
        append_to_path(session, _id(99), _id(9))


@pytest.mark.parametrize(
    ("operation_id", "role"),
    [("operation", "user"), (_LETTERED.upper(), "user"), (_id(11), "system"), (_id(11), None), (None, "user")],
)
def test_operation_message_id_requires_canonical_operation_and_chat_role(operation_id, role):
    with pytest.raises(InvalidInput):
        operation_message_id(operation_id, role)


def _candidate_kwargs(**updates):
    values = {
        "source_path_id": _id(5),
        "target_message_id": _id(1),
        "question_message": _accepted_question(_id(10), "Edited copy"),
        "path_id": _id(10),
    }
    return {**values, **updates}


def _question_with(**updates):
    question = _accepted_question(_id(10), "Edited copy")
    question.update(updates)
    return question


def _marker_with(**updates):
    question = _accepted_question(_id(10), "Edited copy")
    question["chat_operation"] = {**question["chat_operation"], **updates}
    return question


@pytest.mark.parametrize(
    "updates",
    [
        pytest.param({"source_path_id": _id(99)}, id="unknown-source-path"),
        pytest.param({"target_message_id": _id(2)}, id="assistant-target"),
        pytest.param({"target_message_id": _id(99)}, id="unknown-target"),
        pytest.param({"path_id": _id(5)}, id="existing-path-id"),
        pytest.param({"path_id": "candidate"}, id="path-id-not-uuid"),
        pytest.param({"question_message": _question_with(role="assistant")}, id="assistant-question"),
        pytest.param({"question_message": _question_with(id=_id(1))}, id="reused-message-id"),
        pytest.param({"question_message": _question_with(id="new")}, id="message-id-not-uuid"),
        pytest.param({"question_message": _question_with(content=None)}, id="content-not-text"),
        pytest.param({"question_message": _question_with(file_ids="paper")}, id="file-ids-not-list"),
        pytest.param({"question_message": _question_with(file_ids=[3])}, id="file-id-not-text"),
        pytest.param({"question_message": _question_with(chat_operation=None)}, id="missing-marker"),
        pytest.param({"question_message": _marker_with(status="completed")}, id="terminal-marker"),
        pytest.param({"question_message": _marker_with(schema_version=True)}, id="boolean-marker-version"),
        pytest.param({"question_message": _marker_with(operation_id="op")}, id="marker-operation-not-uuid"),
    ],
)
def test_start_candidate_refuses_invalid_targets_and_question_records(updates):
    session = _v2()
    before = copy.deepcopy(session)

    with pytest.raises(InvalidInput):
        start_candidate(session, **_candidate_kwargs(**updates))

    assert session == before


def test_start_candidate_refuses_reused_operation_or_turn_identity():
    candidate = start_candidate(_v2(), **_candidate_kwargs())
    for marker_updates in ({"turn_id": _id(40)}, {"operation_id": _id(41)}):
        question = _marker_with(**marker_updates)
        question["id"] = _id(42)

        with pytest.raises(InvalidInput):
            start_candidate(candidate, **_candidate_kwargs(question_message=question, path_id=_id(43)))


def test_start_candidate_from_regenerated_question_records_its_own_origin():
    first = start_candidate(_v2(), **_candidate_kwargs())
    nested_question = _accepted_question(_id(20), "Edited again")
    nested_question["id"] = _id(21)
    nested_question["chat_operation"] = {
        **nested_question["chat_operation"],
        "operation_id": _id(22),
        "turn_id": _id(23),
    }

    nested = start_candidate(
        first,
        source_path_id=_id(10),
        target_message_id=operation_message_id(_id(11), "user"),
        question_message=nested_question,
        path_id=_id(20),
    )

    assert nested["paths"][-1] == {
        "id": _id(20),
        "origin": {"path_id": _id(10), "question_message_id": operation_message_id(_id(11), "user")},
        "message_ids": [_id(21)],
    }
    assert nested["active_path_id"] == _id(5)
    assert nested["revision"] == first["revision"] + 1


def _completed_candidate() -> dict[str, object]:
    candidate = start_candidate(_v2(), **_candidate_kwargs())
    candidate["messages"][-1]["chat_operation"]["status"] = "completed"
    return candidate


def _candidate_answer(**updates):
    answer = {
        "id": operation_message_id(_id(11), "assistant"),
        "role": "assistant",
        "content": "New answer",
        "operation_id": _id(11),
        "turn_id": _id(12),
    }
    answer.update(updates)
    return answer


@pytest.mark.parametrize(
    ("path_id", "answer"),
    [
        pytest.param(_id(5), _candidate_answer(), id="original-path-has-no-origin"),
        pytest.param(_id(99), _candidate_answer(), id="unknown-path"),
        pytest.param(_id(10), _candidate_answer(incomplete=True), id="incomplete-answer"),
        pytest.param(_id(10), _candidate_answer(role="user"), id="not-assistant"),
        pytest.param(_id(10), _candidate_answer(content=None), id="content-not-text"),
        pytest.param(_id(10), _candidate_answer(id=_id(1)), id="reused-assistant-id"),
        pytest.param(_id(10), _candidate_answer(id="answer"), id="assistant-id-not-uuid"),
        pytest.param(_id(10), _candidate_answer(operation_id=_id(98)), id="other-operation"),
        pytest.param(_id(10), _candidate_answer(turn_id=_id(98)), id="other-turn"),
    ],
)
def test_publish_candidate_refuses_unrelated_or_unfinished_answers(path_id, answer):
    session = _completed_candidate()
    before = copy.deepcopy(session)

    with pytest.raises(InvalidInput):
        publish_candidate(session, path_id, answer)

    assert session == before


def test_publish_candidate_requires_a_completed_question_marker():
    running = start_candidate(_v2(), **_candidate_kwargs())

    with pytest.raises(InvalidInput):
        publish_candidate(running, _id(10), _candidate_answer())


def test_publish_candidate_appends_answer_to_candidate_only_and_selects_it():
    session = _completed_candidate()

    published = publish_candidate(session, _id(10), _candidate_answer())

    assert published["paths"][0] == session["paths"][0]
    assert published["paths"][1]["message_ids"] == [
        operation_message_id(_id(11), "user"),
        operation_message_id(_id(11), "assistant"),
    ]
    assert published["active_path_id"] == _id(10)
    assert published["revision"] == session["revision"] + 1
    assert published["messages"][:-1] == session["messages"]
