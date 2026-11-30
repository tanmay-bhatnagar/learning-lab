"""Operation identity and publication transitions on versioned chat paths."""

from __future__ import annotations

import copy
import uuid

import pytest

from lab.chat_operations import accept_operation, operation_for_request, publish_operation, validate_operations
from lab.chat_paths import active_messages, operation_message_id, start_candidate
from lab.errors import Conflict, CorruptData, InvalidInput


def _id(value: int) -> str:
    return str(uuid.UUID(int=value))


def _v2_session() -> dict[str, object]:
    messages = [
        {"id": _id(1), "role": "user", "content": "Original question", "file_ids": []},
        {"id": _id(2), "role": "assistant", "content": "Original answer"},
        {"id": _id(3), "role": "user", "content": "Follow up", "file_ids": []},
        {"id": _id(4), "role": "assistant", "content": "Follow-up answer"},
    ]
    return {
        "schema_version": 2,
        "revision": 0,
        "messages": messages,
        "paths": [{"id": _id(5), "message_ids": [_id(1), _id(2), _id(3), _id(4)]}],
        "active_path_id": _id(5),
    }


def _reprocessing_identity(
    *,
    request_id: str = _id(20),
    payload_sha256: str = "a" * 64,
    origin_message_id: str = _id(1),
    origin_path_id: str = _id(5),
    candidate_path_id: str = _id(21),
) -> dict[str, str]:
    return {
        "request_id": request_id,
        "payload_sha256": payload_sha256,
        "origin_message_id": origin_message_id,
        "origin_path_id": origin_path_id,
        "candidate_path_id": candidate_path_id,
    }


def _accepted_candidate(session: dict[str, object] | None = None) -> tuple[dict[str, object], str, str, str]:
    session = session or _v2_session()
    operation_id, turn_id, candidate_path_id = _id(22), _id(23), _id(21)
    question = {
        "id": operation_message_id(operation_id, "user"),
        "role": "user",
        "content": "Edited question",
        "file_ids": ["paper-b"],
        "chat_operation": {
            "schema_version": 1,
            "operation_id": operation_id,
            "turn_id": turn_id,
            "status": "running",
            "path_id": candidate_path_id,
            "reprocessing": _reprocessing_identity(candidate_path_id=candidate_path_id),
        },
    }
    accepted = start_candidate(
        session,
        source_path_id=_id(5),
        target_message_id=_id(1),
        question_message=question,
        path_id=candidate_path_id,
    )
    return accepted, operation_id, turn_id, candidate_path_id


def test_operation_message_id_is_stable_role_scoped_uuid():
    user_id = operation_message_id(_id(30), "user")
    assistant_id = operation_message_id(_id(30), "assistant")

    assert user_id == operation_message_id(_id(30), "user")
    assert user_id != assistant_id
    assert str(uuid.UUID(user_id)) == user_id
    assert str(uuid.UUID(assistant_id)) == assistant_id


def test_v2_acceptance_adds_stable_id_and_current_path_reference_without_mutating_input():
    session = _v2_session()
    before = copy.deepcopy(session)

    accepted = accept_operation(session, "Next question", [], _id(30), _id(31), path_id=_id(5))

    assert session == before
    message = accepted["messages"][-1]
    assert message["id"] == operation_message_id(_id(30), "user")
    assert message["chat_operation"]["path_id"] == _id(5)
    assert accepted["paths"][0]["message_ids"][-1] == message["id"]
    assert accepted["active_path_id"] == _id(5)
    assert accepted["revision"] == session["revision"] + 1
    assert [item["content"] for item in active_messages(accepted)][-1] == "Next question"


def test_v2_acceptance_requires_explicit_current_path():
    with pytest.raises((Conflict, CorruptData)):
        accept_operation(_v2_session(), "Next question", [], _id(32), _id(33))


def test_v2_acceptance_rejects_stale_path_without_mutating_session():
    session = _v2_session()
    before = copy.deepcopy(session)

    with pytest.raises(Conflict):
        accept_operation(session, "Next question", [], _id(34), _id(35), path_id=_id(36))

    assert session == before


def test_complete_candidate_publication_attaches_once_and_selects_candidate():
    accepted, operation_id, _turn_id, candidate_path_id = _accepted_candidate()
    before = copy.deepcopy(accepted)

    published = publish_operation(
        accepted,
        {"role": "assistant", "content": "New answer"},
        operation_id,
    )

    assert accepted == before
    assert published["active_path_id"] == candidate_path_id
    assert published["revision"] == accepted["revision"] + 1
    assert published["messages"][-1]["id"] == operation_message_id(operation_id, "assistant")
    assert published["messages"][-1]["operation_id"] == operation_id
    assert published["messages"][-2]["chat_operation"]["status"] == "completed"
    assert published["paths"][1]["message_ids"] == [
        operation_message_id(operation_id, "user"),
        operation_message_id(operation_id, "assistant"),
    ]
    assert [item["content"] for item in active_messages(published)] == ["Edited question", "New answer"]
    assert validate_operations(published)[0]["status"] == "completed"


def test_incomplete_candidate_remains_inspectable_but_does_not_switch_active_path():
    accepted, operation_id, _turn_id, candidate_path_id = _accepted_candidate()

    incomplete = publish_operation(
        accepted,
        {"role": "assistant", "content": "Partial", "incomplete": True},
        operation_id,
    )

    assert incomplete["active_path_id"] == _id(5)
    assert incomplete["messages"][-2]["chat_operation"]["status"] == "incomplete"
    assert incomplete["paths"][1]["message_ids"][-1] == operation_message_id(operation_id, "assistant")
    assert candidate_path_id == incomplete["paths"][1]["id"]
    assert [item["content"] for item in active_messages(incomplete)] == [
        "Original question",
        "Original answer",
        "Follow up",
        "Follow-up answer",
    ]
    assert validate_operations(incomplete)[0]["status"] == "incomplete"


def test_completed_v2_operation_cannot_be_published_twice():
    accepted, operation_id, _turn_id, _candidate_path_id = _accepted_candidate()
    published = publish_operation(accepted, {"role": "assistant", "content": "Answer"}, operation_id)

    with pytest.raises(CorruptData):
        publish_operation(published, {"role": "assistant", "content": "Duplicate"}, operation_id)


def test_reprocessing_request_lookup_is_exact_and_conflicting_payload_is_rejected():
    accepted, _operation_id, _turn_id, _candidate_path_id = _accepted_candidate()
    identity = _reprocessing_identity(candidate_path_id=_candidate_path_id)

    assert operation_for_request(accepted, identity["request_id"], identity["payload_sha256"])["status"] == "running"
    with pytest.raises(Conflict):
        operation_for_request(accepted, identity["request_id"], "b" * 64)


def test_reprocessing_lookup_does_not_match_an_unaccepted_request():
    accepted, _operation_id, _turn_id, _candidate_path_id = _accepted_candidate()

    assert operation_for_request(accepted, _id(99), "c" * 64) is None


def test_versioned_session_accepts_terminal_legacy_operation_without_path_metadata():
    session = _v2_session()
    operation_id, turn_id = _id(40), _id(41)
    user_id, assistant_id = _id(42), _id(43)
    session["messages"].extend(
        [
            {
                "id": user_id,
                "role": "user",
                "content": "Legacy terminal turn",
                "file_ids": [],
                "chat_operation": {
                    "schema_version": 1,
                    "operation_id": operation_id,
                    "turn_id": turn_id,
                    "status": "completed",
                },
            },
            {
                "id": assistant_id,
                "role": "assistant",
                "content": "Legacy answer",
                "operation_id": operation_id,
                "turn_id": turn_id,
            },
        ]
    )

    assert validate_operations(session)[0]["status"] == "completed"


def _published_candidate() -> tuple[dict[str, object], str]:
    accepted, operation_id, _turn_id, _candidate_path_id = _accepted_candidate()
    return publish_operation(accepted, {"role": "assistant", "content": "New answer"}, operation_id), operation_id


def _marker(session: dict[str, object]) -> dict[str, object]:
    return next(message["chat_operation"] for message in session["messages"] if "chat_operation" in message)


def _candidate_assistant(session: dict[str, object]) -> dict[str, object]:
    return next(message for message in session["messages"] if message.get("operation_id"))


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(lambda value: _marker(value).pop("path_id"), id="running-without-path"),
        pytest.param(lambda value: _marker(value).update(path_id=_id(5)), id="user-outside-its-path"),
        pytest.param(lambda value: _marker(value).update(path_id=_id(77)), id="unknown-path"),
        pytest.param(
            lambda value: next(m for m in value["messages"] if "chat_operation" in m).update(id=_id(77)),
            id="user-id-not-operation-derived",
        ),
        pytest.param(
            lambda value: _marker(value)["reprocessing"].update(candidate_path_id=_id(5)),
            id="identity-names-another-candidate",
        ),
        pytest.param(
            lambda value: _marker(value)["reprocessing"].update(origin_message_id=_id(3)),
            id="identity-origin-question-mismatch",
        ),
        pytest.param(
            lambda value: _marker(value)["reprocessing"].update(origin_path_id=_id(21)),
            id="identity-origin-path-mismatch",
        ),
        pytest.param(lambda value: _marker(value)["reprocessing"].update(extra="x"), id="identity-extra-field"),
        pytest.param(
            lambda value: _marker(value)["reprocessing"].update(payload_sha256="A" * 64), id="identity-bad-fingerprint"
        ),
    ],
)
def test_running_versioned_operation_links_must_match_paths_and_origin(mutate):
    accepted, _operation_id, _turn_id, _candidate_path_id = _accepted_candidate()
    validate_operations(accepted)
    mutate(accepted)

    with pytest.raises(CorruptData):
        validate_operations(accepted)


def test_published_versioned_assistant_must_have_its_operation_derived_identity():
    published, operation_id = _published_candidate()
    assistant_id = operation_message_id(operation_id, "assistant")
    _candidate_assistant(published)["id"] = _id(78)
    published["paths"][1]["message_ids"] = [
        _id(78) if item == assistant_id else item for item in published["paths"][1]["message_ids"]
    ]

    with pytest.raises(CorruptData):
        validate_operations(published)


def test_published_versioned_assistant_must_stay_on_its_operation_path():
    published, operation_id = _published_candidate()
    published["paths"][1]["message_ids"].remove(operation_message_id(operation_id, "assistant"))

    with pytest.raises(CorruptData):
        validate_operations(published)


def test_duplicate_reprocessing_request_identity_is_corrupt():
    accepted, _operation_id, _turn_id, _candidate_path_id = _accepted_candidate()
    question = {
        "id": operation_message_id(_id(50), "user"),
        "role": "user",
        "content": "Second edit",
        "file_ids": [],
        "chat_operation": {
            "schema_version": 1,
            "operation_id": _id(50),
            "turn_id": _id(51),
            "status": "running",
            "path_id": _id(52),
            "reprocessing": _reprocessing_identity(candidate_path_id=_id(52)),
        },
    }

    duplicated = copy.deepcopy(accepted)
    duplicated["messages"].append(question)
    duplicated["paths"].append(
        {
            "id": _id(52),
            "origin": {"path_id": _id(5), "question_message_id": _id(1)},
            "message_ids": [question["id"]],
        }
    )
    with pytest.raises(CorruptData, match="(?i)request"):
        validate_operations(duplicated)


@pytest.mark.parametrize(
    ("request_id", "fingerprint", "error"),
    [
        ("request", "a" * 64, CorruptData),
        (_id(20), "A" * 64, InvalidInput),
        (_id(20), "a" * 63, InvalidInput),
        (_id(20), None, InvalidInput),
    ],
)
def test_request_lookup_rejects_malformed_identities(request_id, fingerprint, error):
    accepted, _operation_id, _turn_id, _candidate_path_id = _accepted_candidate()

    with pytest.raises(error):
        operation_for_request(accepted, request_id, fingerprint)


def test_request_lookup_keeps_finding_the_request_after_its_publication():
    published, operation_id = _published_candidate()

    operation = operation_for_request(published, _id(20), "a" * 64)

    assert operation["operation_id"] == operation_id
    assert operation["status"] == "completed"


def test_ordinary_v2_publication_appends_to_its_own_path_without_selecting_another():
    session = _v2_session()
    accepted = accept_operation(session, "Next question", [], _id(60), _id(61), path_id=_id(5))

    published = publish_operation(accepted, {"role": "assistant", "content": "Next answer"}, _id(60))

    assert published["active_path_id"] == _id(5)
    assert published["paths"][0]["message_ids"][-2:] == [
        operation_message_id(_id(60), "user"),
        operation_message_id(_id(60), "assistant"),
    ]
    assert published["revision"] == accepted["revision"] + 1


def test_incomplete_ordinary_v2_publication_stays_on_selected_path():
    accepted = accept_operation(_v2_session(), "Next question", [], _id(62), _id(63), path_id=_id(5))

    published = publish_operation(accepted, {"role": "assistant", "content": "Part", "incomplete": True}, _id(62))

    assert published["active_path_id"] == _id(5)
    assert published["paths"][0]["message_ids"][-1] == operation_message_id(_id(62), "assistant")
    assert validate_operations(published)[0]["status"] == "incomplete"
