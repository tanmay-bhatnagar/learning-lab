"""Pure contracts for bounded answer-or-search evidence requests."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json

import pytest

from lab.errors import InvalidInput
from lab.evidence_request import (
    MAX_ACTION_BYTES,
    MAX_ANSWER_BYTES,
    MAX_SEARCH_QUERY_CHARS,
    MAX_SOURCE_REFERENCES,
    AnswerAction,
    SearchSelectedAction,
    SourceReference,
    build_source_manifest,
    evidence_action_schema,
    merge_scoped_sources,
    parse_evidence_action,
)


def _source(chunk_id: str, file_id: str, text: str) -> dict[str, str]:
    return {
        "chunk_id": chunk_id,
        "file_id": file_id,
        "file_name": f"{file_id}.pdf",
        "chunk_index": 0,
        "text": text,
        "content_hash": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "headings": [],
        "pages": [1],
        "bboxes": [],
        "asset_ids": [],
    }


def _manifest():
    return build_source_manifest(
        [
            _source("chunk-a", "paper-a", "Initial evidence A."),
            _source("chunk-b", "paper-b", "Initial evidence B."),
        ]
    )


def test_schema_is_one_strict_object_with_manifest_scoped_references():
    schema = evidence_action_schema([item.label for item in _manifest()])

    assert schema["type"] == "object"
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == {"action", "answer", "source_labels", "query"}
    assert schema["properties"]["action"]["enum"] == ["answer", "search_selected"]
    assert list(schema["properties"]["source_labels"]["items"]["enum"]) == ["E1", "E2"]
    assert schema["properties"]["query"]["maxLength"] == MAX_SEARCH_QUERY_CHARS == 500
    assert schema["properties"]["answer"]["maxLength"] == MAX_ANSWER_BYTES
    assert schema["properties"]["source_labels"]["uniqueItems"] is True
    assert schema["properties"]["source_labels"]["maxItems"] == 2


def test_complete_answer_resolves_only_exact_initial_manifest_and_preserves_text():
    manifest = _manifest()
    markdown = "## Result\n\nThe estimate is 2.0 [E1].\n\n### Caveat\n\nSmall sample [E2]."
    raw = json.dumps({"action": "answer", "answer": markdown, "source_labels": ["E1", "E2"], "query": ""})

    result = parse_evidence_action(raw, manifest, can_search=True)

    assert result == AnswerAction(markdown=markdown, references=(manifest[0], manifest[1]))
    assert result.markdown == markdown
    assert result.references[0].source_id == "chunk-a"
    assert result.references[1].content_sha256 == hashlib.sha256(b"Initial evidence B.").hexdigest()


def test_unverifiable_answer_can_abstain_without_claiming_source_references():
    result = parse_evidence_action(
        {
            "action": "answer",
            "answer": "The selected passages do not establish this.",
            "source_labels": [],
            "query": "",
        },
        _manifest(),
        can_search=True,
    )

    assert result == AnswerAction(markdown="The selected passages do not establish this.", references=())


def test_source_labels_are_explicit_references_even_without_inline_markers():
    manifest = _manifest()
    result = parse_evidence_action(
        {
            "action": "answer",
            "answer": "Method A produced a mean output of 12 units.",
            "source_labels": ["E1"],
            "query": "",
        },
        manifest,
        can_search=True,
    )

    assert result.references == (manifest[0],)


@pytest.mark.parametrize(
    "payload",
    [
        {"action": "answer", "answer": " ", "source_labels": ["E1"], "query": ""},
        {"action": "answer", "answer": "A [E1]", "source_labels": ["unknown"], "query": ""},
        {"action": "answer", "answer": "A [E0]", "source_labels": [], "query": ""},
        {"action": "answer", "answer": "A [Eoutsider]", "source_labels": [], "query": ""},
        {"action": "answer", "answer": "A [E1]", "source_labels": ["E1", "E1"], "query": ""},
        {"action": "answer", "answer": "A [E1]", "source_labels": [], "query": ""},
        {"action": "answer", "answer": "A [E1]", "source_labels": ["E1"], "query": "search too"},
        {"action": "answer", "answer": "A [E1]", "source_labels": ["E1"], "query": "", "file_id": "paper-a"},
        {"action": "search_selected", "answer": "not blank", "source_labels": [], "query": "term"},
        {"action": "search_selected", "answer": "", "source_labels": ["E1"], "query": "term"},
        {"action": "search_selected", "answer": "", "source_labels": [], "query": " "},
        {"action": "search_selected", "answer": "", "source_labels": [], "query": "q" * 501},
        {"action": "search_selected", "answer": "", "source_labels": [], "query": "q\nforbidden"},
        {"action": "arbitrary_operation", "answer": "", "source_labels": [], "query": ""},
    ],
)
def test_rejects_mixed_empty_unknown_or_out_of_scope_actions(payload):
    with pytest.raises(InvalidInput):
        parse_evidence_action(payload, _manifest(), can_search=True)


def test_rejects_truncated_malformed_oversized_and_controlled_json():
    manifest = _manifest()
    with pytest.raises(InvalidInput):
        parse_evidence_action('{"action":"answer","answer":"partial', manifest, can_search=True)
    with pytest.raises(InvalidInput):
        parse_evidence_action("not json", manifest, can_search=True)
    with pytest.raises(InvalidInput):
        parse_evidence_action(
            '{"action":"answer","action":"search_selected","answer":"x","source_labels":[],"query":""}',
            manifest,
            can_search=True,
        )
    with pytest.raises(InvalidInput):
        parse_evidence_action(
            {"action": "answer", "answer": "A\x00 [E1]", "source_labels": ["E1"], "query": ""},
            manifest,
            can_search=True,
        )
    with pytest.raises(InvalidInput):
        parse_evidence_action(
            {"action": "answer", "answer": "A\ud800", "source_labels": [], "query": ""},
            manifest,
            can_search=True,
        )
    with pytest.raises(InvalidInput):
        parse_evidence_action(
            {"action": "answer", "answer": "A [E1]" * 20_000, "source_labels": ["E1"], "query": ""},
            manifest,
            can_search=True,
        )


@pytest.mark.parametrize("representation", ["json", "object"])
def test_rejects_deeply_nested_response_as_domain_error(representation):
    nested = 0
    for _ in range(12_000):
        nested = [nested]
    if representation == "json":
        response = '{"action":"answer","answer":' + "[" * 12_000 + "0" + "]" * 12_000
        response += ',"source_labels":[],"query":""}'
        assert len(response.encode("utf-8")) < 25_000
    else:
        response = {"action": "answer", "answer": nested, "source_labels": [], "query": ""}

    with pytest.raises(InvalidInput):
        parse_evidence_action(response, _manifest(), can_search=True)


def test_search_action_is_one_bounded_query_and_requires_nonempty_selected_scope():
    result = parse_evidence_action(
        {"action": "search_selected", "answer": "", "source_labels": [], "query": "Appendix B comparison"},
        (),
        can_search=True,
    )

    assert result == SearchSelectedAction(query="Appendix B comparison")
    with pytest.raises(InvalidInput):
        parse_evidence_action(
            {"action": "search_selected", "answer": "", "source_labels": [], "query": "Appendix B"},
            (),
            can_search=False,
        )

    empty_source_schema = evidence_action_schema([])
    assert empty_source_schema["properties"]["source_labels"]["maxItems"] == 0
    assert "enum" not in empty_source_schema["properties"]["source_labels"]["items"]


def test_merge_deduplicates_by_stable_id_preserves_order_and_does_not_mutate_inputs():
    initial = [_source("chunk-a", "paper-a", "Initial evidence A.")]
    additional = [
        _source("chunk-a", "paper-a", "Initial evidence A."),
        _source("chunk-b", "paper-a", "Follow-up evidence B."),
    ]
    initial_before, additional_before = deepcopy(initial), deepcopy(additional)

    merged = merge_scoped_sources(
        initial,
        additional,
        selected_file_ids=frozenset({"paper-a"}),
        max_sources=3,
    )

    assert [item["chunk_id"] for item in merged] == ["chunk-a", "chunk-b"]
    assert initial == initial_before
    assert additional == additional_before


@pytest.mark.parametrize("selected_file_ids", [None, frozenset(), frozenset({"paper-a", ""})])
def test_merge_rejects_empty_or_invalid_selected_file_scope(selected_file_ids):
    with pytest.raises(InvalidInput):
        merge_scoped_sources(
            [_source("chunk-a", "paper-a", "Initial evidence A.")],
            [],
            selected_file_ids=selected_file_ids,
            max_sources=3,
        )


def test_merge_rejects_out_of_scope_changed_identity_and_capacity_overflow():
    initial = [_source("chunk-a", "paper-a", "Initial evidence A.")]
    with pytest.raises(InvalidInput):
        merge_scoped_sources(
            initial,
            [_source("chunk-b", "paper-b", "Outside selected files.")],
            selected_file_ids=frozenset({"paper-a"}),
            max_sources=3,
        )
    with pytest.raises(InvalidInput):
        merge_scoped_sources(
            initial,
            [_source("chunk-a", "paper-a", "Changed evidence.")],
            selected_file_ids=frozenset({"paper-a"}),
            max_sources=3,
        )
    with pytest.raises(InvalidInput):
        merge_scoped_sources(
            initial,
            [_source("chunk-b", "paper-a", "Follow-up evidence B.")],
            selected_file_ids=frozenset({"paper-a"}),
            max_sources=1,
        )


def _answer(answer: str, labels: list[str] | None = None) -> dict[str, object]:
    return {"action": "answer", "answer": answer, "source_labels": labels or [], "query": ""}


def _search(query: str) -> dict[str, object]:
    return {"action": "search_selected", "answer": "", "source_labels": [], "query": query}


def test_answer_limit_counts_utf8_bytes_at_the_exact_boundary():
    exact = "é" * (MAX_ANSWER_BYTES // 2)

    assert parse_evidence_action(_answer(exact), _manifest(), can_search=True).markdown == exact
    with pytest.raises(InvalidInput):
        parse_evidence_action(_answer(exact + "x"), _manifest(), can_search=True)


def test_query_limit_counts_characters_at_the_exact_boundary():
    exact = "é" * MAX_SEARCH_QUERY_CHARS

    assert parse_evidence_action(_search(exact), (), can_search=True) == SearchSelectedAction(query=exact)
    with pytest.raises(InvalidInput):
        parse_evidence_action(_search(exact + "é"), (), can_search=True)


def test_whole_action_limit_applies_to_raw_text_at_the_exact_boundary():
    compact = json.dumps(_answer("Short answer."), separators=(",", ":"))
    padded = compact[:-1] + " " * (MAX_ACTION_BYTES - len(compact)) + "}"
    assert len(padded.encode("utf-8")) == MAX_ACTION_BYTES

    assert parse_evidence_action(padded, _manifest(), can_search=True).markdown == "Short answer."
    with pytest.raises(InvalidInput):
        parse_evidence_action(padded[:-1] + " }", _manifest(), can_search=True)


@pytest.mark.parametrize("can_search", [1, 0, None, "true"])
def test_search_availability_must_be_an_explicit_boolean(can_search):
    with pytest.raises(InvalidInput):
        parse_evidence_action(_answer("Answer."), _manifest(), can_search=can_search)


def test_unavailable_search_still_allows_answers():
    assert parse_evidence_action(_answer("Answer [E1].", ["E1"]), _manifest(), can_search=False).references == (
        _manifest()[0],
    )


def test_labels_resolve_against_a_noncontiguous_retained_manifest():
    first, _second, third = build_source_manifest(
        [
            _source("chunk-a", "paper-a", "Initial evidence A."),
            _source("chunk-b", "paper-a", "Initial evidence B."),
            _source("chunk-c", "paper-a", "Initial evidence C."),
        ]
    )
    retained = (first, third)

    result = parse_evidence_action(_answer("Supported [E3].", ["E3"]), retained, can_search=True)

    assert result.references == (third,)
    with pytest.raises(InvalidInput):
        parse_evidence_action(_answer("Trimmed [E2].", ["E2"]), retained, can_search=True)
    assert evidence_action_schema([item.label for item in retained])["properties"]["source_labels"]["items"][
        "enum"
    ] == ("E1", "E3")


def test_declared_labels_keep_model_order_and_need_not_appear_inline():
    manifest = _manifest()

    result = parse_evidence_action(_answer("Both support this [E2].", ["E2", "E1"]), manifest, can_search=True)

    assert result.references == (manifest[1], manifest[0])


@pytest.mark.parametrize(
    "labels",
    [["E01"], ["e1"], ["E1 "], ["E1\n"], ["E-1"], [1], "E1", {"E1": True}, [f"E{i}" for i in range(1, 66)]],
)
def test_rejects_malformed_or_unbounded_source_labels(labels):
    with pytest.raises(InvalidInput):
        parse_evidence_action(
            {"action": "answer", "answer": "Answer.", "source_labels": labels, "query": ""},
            _manifest(),
            can_search=True,
        )


@pytest.mark.parametrize("answer", ["Padded [E1 ] marker", "Undeclared [E2] marker", "Grouped [E1,E2] marker"])
def test_inline_markers_must_be_declared_well_formed_labels(answer):
    with pytest.raises(InvalidInput):
        parse_evidence_action(_answer(answer, ["E1"]), _manifest(), can_search=True)


@pytest.mark.parametrize("text", ["Tabs\tand\r\nnewlines are fine.", "Unicode ✓ façade"])
def test_answers_keep_ordinary_whitespace_and_unicode(text):
    assert parse_evidence_action(_answer(text), _manifest(), can_search=True).markdown == text


@pytest.mark.parametrize("query", ["tab\tseparated", "delete\x7fchar", "carriage\rreturn"])
def test_queries_reject_every_ascii_control_character(query):
    with pytest.raises(InvalidInput):
        parse_evidence_action(_search(query), (), can_search=True)


@pytest.mark.parametrize(
    "response",
    [{"action": "answer", "answer": {"a"}, "source_labels": [], "query": ""}, ["answer"], None, 3],
)
def test_rejects_non_object_or_non_json_compatible_responses(response):
    with pytest.raises(InvalidInput):
        parse_evidence_action(response, _manifest(), can_search=True)


def _reference(label: str = "E1", **overrides) -> SourceReference:
    values = {
        "label": label,
        "source_id": f"chunk-{label}",
        "file_id": "paper-a",
        "file_name": "paper-a.pdf",
        "content_sha256": "a" * 64,
        "pages": (1,),
        **overrides,
    }
    return SourceReference(**values)


@pytest.mark.parametrize(
    "manifest",
    [
        "E1",
        [{"label": "E1"}],
        [_reference(label="E0")],
        [_reference(content_sha256="A" * 64)],
        [_reference(pages=[1])],
        [_reference(pages=(0,))],
        [_reference(source_id=" ")],
        [_reference("E1"), _reference("E2", source_id="chunk-E1")],
        [_reference("E1"), _reference("E1", source_id="chunk-other")],
        [_reference(f"E{i}") for i in range(1, MAX_SOURCE_REFERENCES + 2)],
    ],
)
def test_parse_rejects_an_invalid_retained_manifest(manifest):
    with pytest.raises(InvalidInput):
        parse_evidence_action(_answer("Answer."), manifest, can_search=True)


def test_manifest_labels_follow_supplied_order_and_copy_source_identity():
    chunks = [_source(f"chunk-{i}", "paper-a", f"Evidence {i}.") for i in range(MAX_SOURCE_REFERENCES)]

    manifest = build_source_manifest(chunks)

    assert [item.label for item in manifest] == [f"E{i}" for i in range(1, MAX_SOURCE_REFERENCES + 1)]
    assert manifest[5] == SourceReference(
        label="E6",
        source_id="chunk-5",
        file_id="paper-a",
        file_name="paper-a.pdf",
        content_sha256=hashlib.sha256(b"Evidence 5.").hexdigest(),
        pages=(1,),
    )


@pytest.mark.parametrize(
    "chunks",
    [
        "chunk-a",
        [_source("chunk-a", "paper-a", "A."), _source("chunk-a", "paper-a", "A.")],
        [_source(f"chunk-{i}", "paper-a", f"E{i}.") for i in range(MAX_SOURCE_REFERENCES + 1)],
        [{**_source("chunk-a", "paper-a", "A."), "content_hash": "0" * 64}],
        [{**_source("chunk-a", "paper-a", "A."), "pages": [True]}],
        [{**_source("chunk-a", "paper-a", "A."), "pages": [0]}],
        [{**_source("chunk-a", "paper-a", "A."), "pages": (1,)}],
        [_source("chunk-a", "paper-a", "   ")],
        [{**_source("chunk-a", "paper-a", "A."), "file_name": ""}],
    ],
)
def test_manifest_rejects_invalid_or_excess_sources(chunks):
    with pytest.raises(InvalidInput):
        build_source_manifest(chunks)


@pytest.mark.parametrize("labels", [["E0"], ["E1", "E1"], [f"E{i}" for i in range(1, MAX_SOURCE_REFERENCES + 2)]])
def test_schema_rejects_labels_it_could_not_enforce(labels):
    with pytest.raises(InvalidInput):
        evidence_action_schema(labels)


@pytest.mark.parametrize("max_sources", [True, 0, MAX_SOURCE_REFERENCES + 1, 2.0])
def test_merge_requires_a_bounded_integer_limit(max_sources):
    with pytest.raises(InvalidInput):
        merge_scoped_sources(
            [_source("chunk-a", "paper-a", "A.")], [], selected_file_ids=frozenset({"paper-a"}), max_sources=max_sources
        )


@pytest.mark.parametrize("selected_file_ids", ["paper-a", ["paper-a"], frozenset({3})])
def test_merge_requires_an_explicit_set_of_file_ids(selected_file_ids):
    with pytest.raises(InvalidInput):
        merge_scoped_sources(
            [_source("chunk-a", "paper-a", "A.")], [], selected_file_ids=selected_file_ids, max_sources=3
        )


def test_merge_rejects_one_id_claimed_by_two_files_and_counts_capacity_after_dedup():
    first = _source("chunk-a", "paper-a", "A.")
    with pytest.raises(InvalidInput):
        merge_scoped_sources(
            [first],
            [{**first, "file_id": "paper-b"}],
            selected_file_ids=frozenset({"paper-a", "paper-b"}),
            max_sources=3,
        )

    merged = merge_scoped_sources([first], [first, first], selected_file_ids=frozenset({"paper-a"}), max_sources=1)
    assert [item["chunk_id"] for item in merged] == ["chunk-a"]
