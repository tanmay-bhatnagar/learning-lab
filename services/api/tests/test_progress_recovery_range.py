import pytest

from lab.errors import InvalidInput
from lab.topic_progress_draft import select_saved_range
from tests.test_topic_progress_draft import _app, _draft_url

_OPERATION_ID = "bf0a07af-46b7-424a-9cb7-7b1feac48f0b"
_TURN_ID = "25334ce7-d5f6-4943-804a-ff51b07f337e"


def _linked_user(content: str, status: str) -> dict[str, object]:
    return {
        "role": "user",
        "content": content,
        "file_ids": [],
        "chat_operation": {
            "schema_version": 1,
            "operation_id": _OPERATION_ID,
            "turn_id": _TURN_ID,
            "status": status,
        },
    }


def _linked_assistant(content: str, *, incomplete: bool = False) -> dict[str, object]:
    message: dict[str, object] = {
        "role": "assistant",
        "content": content,
        "operation_id": _OPERATION_ID,
        "turn_id": _TURN_ID,
    }
    if incomplete:
        message["incomplete"] = True
    return message


def test_progress_rejects_known_unfinished_user_only_operation_but_keeps_later_completed_range():
    messages = [
        {
            "role": "user",
            "content": "Interrupted question",
            "chat_operation": {
                "schema_version": 1,
                "operation_id": "bf0a07af-46b7-424a-9cb7-7b1feac48f0b",
                "turn_id": "25334ce7-d5f6-4943-804a-ff51b07f337e",
                "status": "interrupted",
            },
        },
        {"role": "user", "content": "Later question"},
        {"role": "assistant", "content": "Later complete answer"},
    ]
    with pytest.raises(InvalidInput, match="incomplete|interrupted|unfinished"):
        select_saved_range(messages, 0, 1)
    assert select_saved_range(messages, 1, 3) == messages[1:]


@pytest.mark.parametrize("status", ["running", "interrupted", "incomplete", "unknown-status"])
def test_every_linked_user_turn_that_is_not_completed_is_ineligible(status):
    messages = [
        {"role": "user", "content": "Earlier question"},
        {"role": "assistant", "content": "Earlier answer"},
        _linked_user("Unfinished question", status),
    ]

    with pytest.raises(InvalidInput, match="unfinished user turn"):
        select_saved_range(messages, 0, 3)
    with pytest.raises(InvalidInput, match="unfinished user turn"):
        select_saved_range(messages, 2, 3)
    assert select_saved_range(messages, 0, 2) == [
        {"role": "user", "content": "Earlier question"},
        {"role": "assistant", "content": "Earlier answer"},
    ]


def test_completed_linked_turn_and_legacy_unlinked_turns_are_eligible_without_metadata():
    messages = [
        {"role": "user", "content": "Legacy question"},
        {"role": "assistant", "content": "Legacy answer"},
        _linked_user("Linked question", "completed"),
        _linked_assistant("Linked answer"),
        {"role": "user", "content": "Legacy trailing question"},
    ]

    assert select_saved_range(messages, 0, 5) == [
        {"role": message["role"], "content": message["content"]} for message in messages
    ]


def test_incomplete_assistant_is_ineligible_alone_or_through_its_question():
    messages = [
        _linked_user("Question", "incomplete"),
        _linked_assistant("Partial answer", incomplete=True),
        {"role": "user", "content": "Legacy question"},
        {"role": "assistant", "content": "Legacy partial", "incomplete": True},
    ]

    with pytest.raises(InvalidInput, match="incomplete assistant reply"):
        select_saved_range(messages, 1, 2)
    with pytest.raises(InvalidInput, match="incomplete assistant reply"):
        select_saved_range(messages, 3, 4)
    with pytest.raises(InvalidInput, match="user turn with an incomplete assistant reply"):
        select_saved_range(messages, 2, 3)


@pytest.mark.parametrize(
    "message",
    [
        {"role": "system", "content": "System text"},
        {"role": "tool", "content": "Tool text"},
        {"role": "user"},
        {"role": "user", "content": None},
        "not a message",
    ],
)
def test_unsupported_or_malformed_saved_messages_are_ineligible(message):
    messages = [{"role": "user", "content": "Question"}, message]

    with pytest.raises(InvalidInput, match="unsupported saved message|malformed saved message"):
        select_saved_range(messages, 0, 2)


@pytest.mark.parametrize(
    ("start_index", "end_index"),
    [(-1, 1), (1, 1), (2, 1), (0, 3), (True, 1), (0, 1.0)],
)
def test_invalid_index_pairs_are_refused(start_index, end_index):
    messages = [{"role": "user", "content": "Question"}, {"role": "assistant", "content": "Answer"}]

    with pytest.raises(InvalidInput):
        select_saved_range(messages, start_index, end_index)


def test_selected_range_copies_never_alias_saved_messages():
    messages = [{"role": "user", "content": "Question", "file_ids": ["file"]}]

    selected = select_saved_range(messages, 0, 1)
    selected[0]["content"] = "changed"

    assert messages == [{"role": "user", "content": "Question", "file_ids": ["file"]}]


def _crashed_session() -> dict[str, object]:
    return {
        "messages": [
            {"role": "user", "content": "Completed legacy question"},
            {"role": "assistant", "content": "Completed legacy answer"},
            _linked_user("Question accepted before the backend stopped", "running"),
        ]
    }


def _draft_body(start_index: int, end_index: int) -> dict[str, object]:
    return {
        "conversation_id": "default",
        "expected_revision": 0,
        "start_index": start_index,
        "end_index": end_index,
        "model": "local-model",
        "context_limit": 8192,
    }


@pytest.mark.parametrize("reconcile_first", [False, True])
def test_draft_api_refuses_a_crash_left_turn_before_and_after_recovery(tmp_path, reconcile_first):
    app, client, store, topic_id, model = _app(tmp_path)
    store.save_session(topic_id, _crashed_session())
    if reconcile_first:
        history = client.get(f"/api/topics/{topic_id}/messages")
        assert history.status_code == 200
        assert store.session(topic_id)["messages"][2]["chat_operation"]["status"] == "interrupted"
    saved_before = store.session(topic_id)

    refused = client.post(_draft_url(topic_id), json=_draft_body(0, 3))

    assert refused.status_code == 400
    assert refused.json() == {"detail": "The selected range contains an unfinished user turn."}
    assert model.calls == []
    assert not app.state.deps.locks[topic_id].locked()
    assert store.session(topic_id) == saved_before
    assert len(store.session(topic_id)["messages"]) == 3

    accepted = client.post(_draft_url(topic_id), json=_draft_body(0, 2))

    assert accepted.status_code == 200, accepted.text
    prompt = model.calls[0]["messages"][1]["content"]
    assert "Completed legacy answer" in prompt
    assert "Question accepted before the backend stopped" not in prompt
