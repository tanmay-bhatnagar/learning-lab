"""Seeded property checks for ephemeral prompt budgeting and chat prompt assembly."""

from __future__ import annotations

import copy
import random

import pytest

from lab.chat_prompt import SYSTEM_RULES, build_chat_prompt
from lab.context import estimate_messages, prepare_context_details, response_token_reserve
from lab.errors import DoesNotFit
from tests.chat_stream_support import ScriptedModel, chat_body, chat_url, make_client, messages_url, ndjson, new_topic

SEEDS = range(40)
LIMITS = [256, 300, 512, 1024, 2048, 4096]


def _text(rng, label, low=1, high=900):
    alphabet = "abcdefghij ąé☃😀"
    return f"{label}:" + "".join(rng.choice(alphabet) for _ in range(rng.randint(low, high)))


def _history(rng, turns):
    messages = []
    for turn in range(turns):
        messages.append({"role": "user", "content": _text(rng, f"u{turn}")})
        for reply in range(rng.randint(0, 2)):
            role = rng.choice(["assistant", "tool"])
            messages.append({"role": role, "content": _text(rng, f"{role[0]}{turn}.{reply}")})
        if rng.random() < 0.15:
            messages.append({"role": "system", "content": _text(rng, f"s{turn}", 1, 30)})
    return messages


def _turns(messages):
    """User-bounded turns as the documented atomic unit; system messages stand alone."""
    turns: list[list[int]] = []
    for index, message in enumerate(messages):
        if message["role"] == "system":
            continue
        if message["role"] == "user" or not turns:
            turns.append([])
        turns[-1].append(index)
    return turns


def _random_case(seed):
    rng = random.Random(seed)
    messages = [{"role": "system", "content": _text(rng, "sys", 10, 60)}, *_history(rng, rng.randint(0, 6))]
    messages.append({"role": "user", "content": _text(rng, "attachment", 1, 1500)})
    messages.append({"role": "user", "content": _text(rng, "question", 1, 120)})
    non_system = [index for index, message in enumerate(messages) if message["role"] != "system"]
    atomic = {index for index in non_system[:-2] if rng.random() < 0.2}
    return messages, atomic, rng.choice(LIMITS)


@pytest.mark.parametrize("seed", SEEDS)
def test_budgeting_preserves_system_messages_turns_and_suffixes_and_fits(seed):
    messages, atomic, limit = _random_case(seed)
    original = copy.deepcopy(messages)
    try:
        prompt, context, reserve, retained = prepare_context_details(messages, limit, atomic_indices=atomic)
    except ValueError:
        assert messages == original
        minimum = [message for message in messages if message["role"] == "system"] + [{"role": "user", "content": ""}]
        assert estimate_messages(minimum) > limit - response_token_reserve(limit)
        return

    assert messages == original
    assert reserve == response_token_reserve(limit)
    assert context["used"] == estimate_messages(prompt) <= limit - reserve
    assert (context["limit"], context["estimated"]) == (limit, True)
    assert list(retained) == sorted(set(retained))
    assert len(prompt) == len(retained)
    systems = [index for index, message in enumerate(messages) if message["role"] == "system"]
    assert set(systems) <= set(retained)
    changed = 0
    for index, kept in zip(retained, prompt, strict=True):
        source = messages[index]
        assert kept["role"] == source["role"]
        assert source["content"].endswith(kept["content"])
        if index in atomic or source["role"] == "system":
            assert kept == source
        changed += kept != source
    assert context["truncated_messages"] == changed + len(messages) - len(retained)
    latest = len(messages) - 1
    assert retained[-1] == latest
    attachment = latest - 1
    removed_turns = [turn for turn in _turns(messages) if not set(turn) & set(retained)]
    partial_turns = [turn for turn in _turns(messages) if set(turn) & set(retained) and not set(turn) <= set(retained)]
    assert partial_turns == []
    kept_turns = [turn for turn in _turns(messages) if set(turn) <= set(retained)]
    if removed_turns and kept_turns:
        assert max(removed_turns)[0] < min(kept_turns)[0]
    shortened = [index for index, kept in zip(retained, prompt, strict=True) if kept != messages[index]]
    assert set(shortened) <= {attachment, latest}
    if latest in shortened:
        assert attachment not in retained


@pytest.mark.parametrize("seed", SEEDS)
def test_protected_messages_are_kept_whole_or_the_whole_request_is_refused(seed):
    messages, _atomic, limit = _random_case(seed)
    rng = random.Random(seed + 1000)
    candidates = [index for index, message in enumerate(messages) if message["role"] != "system"]
    protected = set(rng.sample(candidates, k=min(len(candidates), rng.randint(1, 3))))
    original = copy.deepcopy(messages)

    try:
        prompt, _context, _reserve, retained = prepare_context_details(messages, limit, protected_indices=protected)
    except ValueError:
        assert messages == original
        return

    assert protected <= set(retained)
    by_index = dict(zip(retained, prompt, strict=True))
    for index in protected:
        assert by_index[index] == messages[index]


@pytest.mark.parametrize(
    ("limit", "reserve"),
    [(256, 64), (300, 75), (1024, 256), (8191, 2047), (8192, 2048), (32768, 2048)],
)
def test_response_reserve_is_a_quarter_of_the_window_clamped_to_64_and_2048(limit, reserve):
    assert response_token_reserve(limit) == reserve
    assert prepare_context_details([], limit)[2] == reserve


@pytest.mark.parametrize(
    ("messages", "kwargs"),
    [
        ([], {"context_limit": 255}),
        ([], {"context_limit": 32769}),
        ([], {"context_limit": True}),
        ([], {"context_limit": 1024.0}),
        ([{"role": "user", "content": "x"}], {"atomic_indices": {1}}),
        ([{"role": "user", "content": "x"}], {"protected_indices": {-1}}),
        ([{"role": "developer", "content": "x"}], {}),
        ([{"role": "user", "content": ["x"]}], {}),
    ],
    ids=["below-min", "above-max", "bool-limit", "float-limit", "atomic-oob", "protected-negative", "role", "content"],
)
def test_invalid_budget_inputs_are_refused(messages, kwargs):
    with pytest.raises(ValueError):
        prepare_context_details(messages, **kwargs)


def _evidence(rank, size):
    return {"role": "user", "content": f"EVIDENCE-RANK-{rank} " + "e" * size}


def _citation(rank):
    return {"chunk_id": f"chunk-{rank}", "file_id": "file", "file_name": "paper.pdf", "pages": [rank]}


def _prompt_case(seed):
    rng = random.Random(seed)
    count = rng.randint(0, 6)
    evidence = [_evidence(rank, rng.randint(10, 900)) for rank in range(1, count + 1)]
    return {
        "history": _history(rng, rng.randint(0, 4)),
        "evidence": evidence,
        "citations": [_citation(rank) for rank in range(1, count + 1)],
        "attachments": [{"role": "user", "content": _text(rng, "attached", 1, 1200)}] if rng.random() < 0.4 else [],
        "question": _text(rng, "question", 1, 200),
        "active_topic": "synthetic-topic",
        "learning_goal": _text(rng, "goal", 1, 80) if rng.random() < 0.5 else "",
        "runtime_policy": "Synthetic policy.",
        "context_limit": rng.choice([2048, 3072, 4096, 8192]),
        "retrieval_record": {"mode": "keyword" if count else "none", "warning": None, "citations": []},
        "learner_context": _text(rng, "learner", 1, 200) if rng.random() < 0.4 else "",
        "topic_progress_json": _text(rng, "progress", 1, 200) if rng.random() < 0.3 else "",
        "cv_text": _text(rng, "cv", 1, 300) if rng.random() < 0.3 else None,
    }


@pytest.mark.parametrize("seed", SEEDS)
def test_chat_prompt_keeps_whole_top_ranked_evidence_aligned_with_citations(seed):
    kwargs = _prompt_case(seed)
    if kwargs["cv_text"] is not None:
        kwargs["cv_name"] = "Synthetic CV.pdf"
    original = copy.deepcopy(kwargs)

    try:
        plan = build_chat_prompt(**kwargs)
    except DoesNotFit as exc:
        assert kwargs == original
        assert str(exc).startswith("The selected material does not fit this context limit:")
        return

    assert kwargs == original
    prompt = plan["prompt"]
    assert prompt[0]["role"] == "system" and prompt[0]["content"].startswith(SYSTEM_RULES)
    assert "Synthetic policy." in prompt[0]["content"]
    assert prompt[-1] == {"role": "user", "content": kwargs["question"]}
    contents = [message["content"] for message in prompt]
    for protected in (kwargs["learner_context"], kwargs["topic_progress_json"], kwargs["cv_text"]):
        if protected:
            assert sum(protected in content for content in contents) == 1
    supplied = {message["content"]: rank for rank, message in enumerate(kwargs["evidence"], start=1)}
    in_prompt = [supplied[content] for content in contents if content in supplied]
    assert sorted(in_prompt) == list(range(1, len(in_prompt) + 1))
    assert in_prompt == sorted(in_prompt, reverse=True)
    assert all(content in supplied for content in contents if content.startswith("EVIDENCE-RANK-")), (
        "evidence must never be shortened"
    )
    assert [citation["chunk_id"] for citation in plan["citations"]] == [f"chunk-{rank}" for rank in in_prompt]
    assert plan["retrieval_record"]["citations"] == plan["citations"]
    assert plan["prompt_context"]["used"] <= kwargs["context_limit"] - response_token_reserve(kwargs["context_limit"])
    if kwargs["learner_context"]:
        assert plan["prompt_context"]["learner_context_tokens"] == len(kwargs["learner_context"].encode())
    if kwargs["cv_text"] is not None:
        assert plan["prompt_context"]["cv_text_tokens"] == len(kwargs["cv_text"].encode())


def test_evidence_is_dropped_lowest_rank_first_before_any_protected_context():
    kwargs = {
        **_prompt_case(0),
        "history": [],
        "attachments": [],
        "learning_goal": "",
        "topic_progress_json": "",
        "cv_text": None,
        "learner_context": "LEARNER",
        "evidence": [_evidence(rank, 900) for rank in (1, 2, 3)],
        "citations": [_citation(rank) for rank in (1, 2, 3)],
        "question": "QUESTION",
        "context_limit": 4096,
    }

    plan = build_chat_prompt(**kwargs)

    contents = [message["content"] for message in plan["prompt"]]
    assert [content.split()[0] for content in contents if content.startswith("EVIDENCE")] == ["EVIDENCE-RANK-1"]
    assert [citation["chunk_id"] for citation in plan["citations"]] == ["chunk-1"]
    assert any(content.endswith("LEARNER") for content in contents)
    assert plan["prompt_context"]["truncated_messages"] == 2


def test_trimmed_prompt_history_leaves_saved_history_complete_and_reports_trimming(tmp_path):
    model = ScriptedModel()
    client = make_client(tmp_path, model)
    topic = new_topic(client)
    for turn in range(6):
        assert client.post(chat_url(topic), json=chat_body(f"OLD-{turn} " + "h" * 600)).status_code == 200
    before = client.get(messages_url(topic)).json()["messages"]

    response = client.post(chat_url(topic), json=chat_body("LATEST question", context_limit=2048))

    done = ndjson(response.text)[-1]
    prompt = model.calls[-1]["messages"]
    sent = [message["content"] for message in prompt[1:]]
    assert sent[-1] == "LATEST question"
    assert not any(content.startswith("OLD-0 ") for content in sent)
    removed = len(before) - (len(prompt) - 2)
    assert removed > 0
    assert done["context"]["truncated_messages"] == removed
    after = client.get(messages_url(topic)).json()["messages"]
    assert after[: len(before)] == before
    assert [message["content"] for message in after[len(before) :]] == ["LATEST question", "answer"]


def test_protected_question_that_cannot_fit_is_refused_rather_than_shortened():
    kwargs = {**_prompt_case(1), "question": "q" * 4000, "context_limit": 2048, "cv_text": None}

    with pytest.raises(DoesNotFit):
        build_chat_prompt(**kwargs)
