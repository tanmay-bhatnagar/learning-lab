"""Pure opt-in workflow helpers: decision buffering, lookup validation and source bookkeeping."""

from __future__ import annotations

import asyncio
import hashlib

import pytest

from lab.errors import InvalidInput
from lab.evidence_request import MAX_ACTION_BYTES, MAX_SOURCE_REFERENCES, SourceImageReference, build_source_manifest
from lab.evidence_result import (
    FALLBACK_WARNING,
    INVALID_ACTION_WARNING,
    KEYWORD_WARNING,
    LOOKUP_ERROR,
    NO_HITS_WARNING,
    PROVIDER_ERROR,
    INVALID_OUTPUT,
    checked_images,
    checked_scope,
    close_stream,
    consume_decision,
    initial_outcomes,
    merge_images,
    retained_chunks,
    retrieval_warning_for_search_mode,
    union_chunks,
    validate_lookup_result,
)
from tests.evidence_search_support import EVIDENCE_SEARCH_FIELDS


def _chunk(file_id: str = "paper", index: int = 0, text: str | None = None, **overrides) -> dict:
    body = text if text is not None else f"Synthetic {file_id} passage {index}."
    return {
        "chunk_id": f"{file_id}:text:{index:06d}",
        "file_id": file_id,
        "file_name": f"{file_id}.pdf",
        "chunk_index": index,
        "text": body,
        "content_hash": hashlib.sha256(body.encode()).hexdigest(),
        "pages": [index + 1],
        **overrides,
    }


def _image(source: str = "paper:text:000000", asset: str = "figure-1", digest: str = "a" * 64):
    return SourceImageReference(source_id=source, file_id="paper", asset_name=asset, content_sha256=digest)


class Stream:
    """Async provider stream double that records how far it was read and whether it closed."""

    def __init__(self, events, *, close_error: Exception | None = None, raise_after: Exception | None = None):
        self._events = list(events)
        self._close_error = close_error
        self._raise_after = raise_after
        self.pulled = 0
        self.closed = 0

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self.pulled < len(self._events):
            self.pulled += 1
            return self._events[self.pulled - 1]
        if self._raise_after is not None:
            raise self._raise_after
        raise StopAsyncIteration

    async def aclose(self):
        self.closed += 1
        if self._close_error is not None:
            raise self._close_error


DONE = {"type": "done", "model": "actual", "context": {"used": 7}}


def test_user_visible_messages_are_fixed_and_distinct():
    messages = [
        FALLBACK_WARNING,
        NO_HITS_WARNING,
        KEYWORD_WARNING,
        INVALID_ACTION_WARNING,
        PROVIDER_ERROR,
        LOOKUP_ERROR,
        INVALID_OUTPUT,
    ]
    assert len(set(messages)) == len(messages)
    assert all(message.endswith(".") and message[0].isupper() for message in messages)


@pytest.mark.parametrize(
    ("mode", "keyword_warning", "expected"),
    [
        ("fallback", None, FALLBACK_WARNING),
        ("fallback", "provider detail", FALLBACK_WARNING),
        ("none", None, NO_HITS_WARNING),
        ("keyword", "Semantic index offline: secret detail", KEYWORD_WARNING),
        ("keyword", None, None),
        ("keyword", "", None),
        ("hybrid", "anything", None),
        ("unexpected", "anything", None),
    ],
)
def test_search_mode_warnings_are_canonical(mode, keyword_warning, expected):
    assert retrieval_warning_for_search_mode(mode, keyword_warning=keyword_warning) == expected


def test_initial_outcomes_are_the_complete_v1_shape_and_independent_per_call():
    first = initial_outcomes()
    assert set(first) == set(EVIDENCE_SEARCH_FIELDS)
    assert first["schema_version"] == 1 and first["requested"] is True
    assert first["action"] is None and first["outcome"] == "in_progress"
    assert first["generation_count"] == 0 and first["lookup_count"] == 0
    first["initial_chunk_ids"].append("leak")
    assert initial_outcomes()["initial_chunk_ids"] == []


@pytest.mark.parametrize(
    ("events", "content", "completed", "error_code"),
    [
        ([{"type": "thinking", "text": "plan"}, {"type": "token", "text": "{}"}, DONE], "{}", True, None),
        ([{"type": "token", "text": "a"}, {"type": "token", "text": "b"}, DONE], "ab", True, None),
        ([{"type": "token", "text": "partial"}], "partial", False, None),
        ([{"type": "token", "text": 5}], "", False, "invalid_provider_event"),
        ([{"type": "token", "text": "\ud800"}], "", False, "invalid_provider_text"),
        ([{"type": "error", "message": "boom"}], "", False, "provider_failed"),
        (["not a mapping"], "", False, "provider_failed"),
        ([{"type": "done", "model": None, "context": {}}], "", False, "invalid_provider_completion"),
        ([{"type": "done", "model": "m", "context": []}], "", False, "invalid_provider_completion"),
    ],
)
def test_decision_buffering_outcomes(events, content, completed, error_code):
    stream = Stream(events)

    result = asyncio.run(consume_decision(stream))

    assert (result.content, result.completed, result.error_code) == (content, completed, error_code)
    assert stream.closed >= 1
    if completed:
        assert (result.model, result.context) == ("actual", {"used": 7})


def test_decision_stops_reading_at_completion():
    stream = Stream([{"type": "token", "text": "{}"}, DONE, {"type": "token", "text": "ignored"}])

    result = asyncio.run(consume_decision(stream))

    assert result.content == "{}" and result.completed
    assert stream.pulled == 2


def test_decision_byte_limit_counts_utf8_bytes_exactly():
    two_byte = "é"
    exact = two_byte * (MAX_ACTION_BYTES // 2)
    assert len(exact.encode()) == MAX_ACTION_BYTES

    accepted = asyncio.run(consume_decision(Stream([{"type": "token", "text": exact}, DONE])))
    over = Stream([{"type": "token", "text": exact}, {"type": "token", "text": "x"}, DONE])
    rejected = asyncio.run(consume_decision(over))

    assert accepted.completed and accepted.error_code is None
    assert (rejected.completed, rejected.error_code) == (False, "action_too_large")
    assert over.pulled == 2


def test_decision_iterator_failure_and_close_failure_are_provider_errors():
    raised = asyncio.run(consume_decision(Stream([{"type": "token", "text": "x"}], raise_after=RuntimeError("down"))))
    close_failed = asyncio.run(
        consume_decision(Stream([{"type": "token", "text": "{}"}, DONE], close_error=RuntimeError("close")))
    )

    assert (raised.completed, raised.error_code) == (False, "provider_failed")
    assert (close_failed.completed, close_failed.error_code) == (False, "provider_close_failed")


def test_decision_cancellation_propagates_after_closing_the_stream():
    stream = Stream([{"type": "token", "text": "x"}], raise_after=asyncio.CancelledError())

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(consume_decision(stream))
    assert stream.closed == 1


def test_close_stream_reports_only_close_failures():
    class NoClose:
        pass

    assert asyncio.run(close_stream(NoClose())) is None
    assert asyncio.run(close_stream(Stream([]))) is None
    assert asyncio.run(close_stream(Stream([], close_error=OSError("gone")))) == "provider_close_failed"


@pytest.mark.parametrize(
    "scope",
    [(), ["paper"], ("paper", "paper"), ("paper", ""), ("paper", " "), ("paper", 3), "paper", None],
)
def test_checked_scope_rejects_anything_but_a_unique_nonempty_id_tuple(scope):
    with pytest.raises(InvalidInput):
        checked_scope(scope)


def test_checked_scope_keeps_order():
    assert checked_scope(("b", "a")) == ("b", "a")


def test_retained_chunks_follow_the_manifest_and_return_copies():
    available = [_chunk(index=0), _chunk(index=1), _chunk("appendix", 0)]
    manifest = build_source_manifest([available[2], available[0]])

    retained = retained_chunks({"source_manifest": manifest}, available)

    assert [chunk["chunk_id"] for chunk in retained] == ["appendix:text:000000", "paper:text:000000"]
    retained[0]["text"] = "mutated"
    assert available[2]["text"] == "Synthetic appendix passage 0."


@pytest.mark.parametrize(
    "drift",
    [
        {"file_name": "renamed.pdf"},
        {"pages": [9]},
        {"content_hash": "b" * 64},
        {"file_id": "appendix"},
    ],
)
def test_retained_chunks_reject_manifest_drift_from_supplied_records(drift):
    original = _chunk()
    manifest = build_source_manifest([original])

    with pytest.raises(InvalidInput):
        retained_chunks({"source_manifest": manifest}, [{**original, **drift}])


@pytest.mark.parametrize("manifest", [None, "E1", ("not a reference",)])
def test_retained_chunks_reject_malformed_manifests(manifest):
    with pytest.raises(InvalidInput):
        retained_chunks({"source_manifest": manifest}, [_chunk()])


def test_retained_chunks_reject_unknown_and_duplicate_references():
    reference = build_source_manifest([_chunk()])[0]
    with pytest.raises(InvalidInput):
        retained_chunks({"source_manifest": (reference,)}, [_chunk(index=1)])
    with pytest.raises(InvalidInput):
        retained_chunks({"source_manifest": (reference, reference)}, [_chunk()])


def test_image_bookkeeping_rejects_duplicates_and_byte_drift():
    image = _image()
    assert checked_images([image]) == (image,)
    with pytest.raises(InvalidInput):
        checked_images([image, image])
    with pytest.raises(InvalidInput):
        checked_images(["figure-1"])
    with pytest.raises(InvalidInput):
        checked_images(None)

    other = _image(asset="figure-2")
    assert merge_images([image], [image, other]) == (image, other)
    with pytest.raises(InvalidInput):
        merge_images([image], [_image(digest="b" * 64)])


def test_union_keeps_first_seen_order_and_rejects_changed_content():
    first, second = _chunk(index=0), _chunk(index=1)

    assert [chunk["chunk_id"] for chunk in union_chunks([first], [second, first])] == [
        first["chunk_id"],
        second["chunk_id"],
    ]
    with pytest.raises(InvalidInput):
        union_chunks([first], [{**first, "pages": [5]}])


def test_lookup_result_is_deduplicated_scoped_and_warning_sanitized():
    initial = [_chunk(index=0)]
    hits = [_chunk(index=1), _chunk(index=0), _chunk(index=1)]

    returned, mode, warning = validate_lookup_result(
        {"hits": hits, "mode": "keyword", "warning": "embedder at http://internal failed"},
        ("paper",),
        initial,
    )

    assert [chunk["chunk_id"] for chunk in returned] == ["paper:text:000001", "paper:text:000000"]
    assert (mode, warning) == ("keyword", KEYWORD_WARNING)


@pytest.mark.parametrize(
    ("mode", "raw_warning", "expected"),
    [
        ("hybrid", None, None),
        ("hybrid", "ignored detail", None),
        ("keyword", None, None),
        ("fallback", None, FALLBACK_WARNING),
        ("none", "detail", NO_HITS_WARNING),
    ],
)
def test_lookup_modes_map_to_canonical_warnings(mode, raw_warning, expected):
    result = {"hits": [] if mode == "none" else [_chunk()], "mode": mode}
    if raw_warning is not None:
        result["warning"] = raw_warning

    assert validate_lookup_result(result, ("paper",), [])[1:] == (mode, expected)


@pytest.mark.parametrize(
    "result",
    [
        None,
        [],
        {"mode": "hybrid"},
        {"hits": "paper", "mode": "hybrid"},
        {"hits": {}, "mode": "hybrid"},
        {"hits": [], "mode": "semantic"},
        {"hits": [], "mode": None},
        {"hits": [], "mode": "keyword", "warning": 3},
        {"hits": [_chunk("control")], "mode": "hybrid"},
        {"hits": [_chunk(text="Different text", content_hash="0" * 64)], "mode": "hybrid"},
        {"hits": [{**_chunk(), "pages": [0]}], "mode": "hybrid"},
        {"hits": [_chunk(index=i) for i in range(MAX_SOURCE_REFERENCES + 1)], "mode": "hybrid"},
    ],
)
def test_lookup_rejects_malformed_or_out_of_scope_results(result):
    with pytest.raises(InvalidInput):
        validate_lookup_result(result, ("paper",), [])


def test_lookup_rejects_a_hit_that_redefines_an_initial_source():
    initial = [_chunk(index=0)]
    redefined = {**_chunk(index=0, text="Rewritten passage."), "chunk_id": initial[0]["chunk_id"]}

    with pytest.raises(InvalidInput):
        validate_lookup_result({"hits": [redefined], "mode": "hybrid"}, ("paper",), initial)


def test_lookup_rejects_when_initial_plus_returned_sources_exceed_capacity():
    initial = [_chunk("paper", i) for i in range(40)]
    hits = [_chunk("paper", 100 + i) for i in range(MAX_SOURCE_REFERENCES - 39)]

    with pytest.raises(InvalidInput):
        validate_lookup_result({"hits": hits, "mode": "hybrid"}, ("paper",), initial)
