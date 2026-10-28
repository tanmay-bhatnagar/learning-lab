import pytest

from lab.errors import InvalidInput
from lab.topic_progress_draft import select_saved_range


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
