"""Pure-input contract for high/medium prerequisite planning."""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy

import pytest

from lab.context import estimate_messages, response_token_reserve
from lab.errors import DoesNotFit, InvalidInput
from lab.prerequisites import (
    MAX_REQUIREMENTS,
    MAX_RESPONSE_BYTES,
    PREREQUISITE_PROMPT_VERSION,
    build_prerequisite_plan,
    prerequisite_response_schema,
    validate_prerequisite_response,
)
from lab.section_summary import source_digest

CV_TEXT = "Experience: Python basics.\nRepeat marker.\nRepeat marker.\n"
SELECT_CV = "Select a successfully extracted, non-revoked CV before generating prerequisites."
DOES_NOT_FIT = (
    "The complete section, CV and runtime policy do not fit this model context. "
    "Choose a smaller section or a larger supported context."
)


def _map_record():
    return {
        "revision": "map-revision-1",
        "file_id": "synthetic-paper",
        "source_revision": {"pdf_sha256": "a" * 64, "docling_sha256": "b" * 64},
        "sections": [
            {
                "id": "section-root",
                "title": "Methods",
                "source_unit_ids": ["header", "body", "table", "formula", "child"],
                "children": [
                    {
                        "id": "section-child",
                        "title": "Estimation",
                        "source_unit_ids": ["child"],
                        "children": [],
                    }
                ],
                "summary": "must not be used as source",
            }
        ],
        "units": [
            {
                "id": "header",
                "source_refs": ["#/texts/0"],
                "pages": [1],
                "kind": "text",
                "text": "Methods",
                "included": True,
            },
            {
                "id": "body",
                "source_refs": ["#/texts/1"],
                "pages": [1],
                "kind": "text",
                "text": "The method estimates a relationship.",
                "included": True,
            },
            {
                "id": "table",
                "source_refs": ["#/tables/0"],
                "pages": [2],
                "kind": "table",
                "text": "| Estimate | Error |\n| --- | --- |\n| 2 | 0.1 |",
                "included": True,
            },
            {
                "id": "formula",
                "source_refs": ["#/texts/2"],
                "pages": [2],
                "kind": "formula",
                "text": "y = βx + ε",
                "included": True,
            },
            {
                "id": "child",
                "source_refs": ["#/texts/3"],
                "pages": [3],
                "kind": "text",
                "text": "The estimator uses a matrix inverse.",
                "included": True,
            },
        ],
        "latest_attempt": {"content": "untrusted generated summary"},
        "chat_history": [{"content": "must not enter the new request"}],
    }


def _cv_record(text: str = CV_TEXT):
    return {
        "id": "cv-version-1",
        "original_name": "CV.pdf",
        "status": "ready",
        "revoked": False,
        "original_sha256": "c" * 64,
        "extracted_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
    }


def _options(**updates):
    return {
        "selected_cv": _cv_record(),
        "cv_text": CV_TEXT,
        "runtime_policy": "Complete runtime policy.",
        "goal": "Understand the method",
        "model": "local-model",
        "context_limit": 8192,
        "think": False,
        "assessment_id": "assessment-1",
        "attempt_id": "attempt-1",
        "started_at": "2026-10-12T00:00:00+00:00",
        **updates,
    }


def _plan(*, context_limit: int = 8192, cv_text: str = CV_TEXT, runtime_policy: str = "Complete runtime policy."):
    return build_prerequisite_plan(
        _map_record(),
        "section-root",
        selected_cv=_cv_record(cv_text),
        cv_text=cv_text,
        runtime_policy=runtime_policy,
        goal="Understand the method",
        model="local-model",
        context_limit=context_limit,
        think=False,
        assessment_id="assessment-1",
        attempt_id="attempt-1",
        started_at="2026-10-12T00:00:00+00:00",
    )


def _model_response():
    return {
        "overview": "A high-level understanding of regression is useful here.",
        "requirements": [
            {
                "concept": "Basic Python",
                "reason": "It can help reproduce the described analysis.",
                "source_labels": ["S2", "S5"],
                "cv_background": "mentioned",
                "cv_source_labels": ["CV1"],
                "cv_quote": "Experience: Python basics.",
            }
        ],
    }


def _requirement(**updates):
    return {**_model_response()["requirements"][0], **updates}


def _validate(response, **updates):
    options = {"sources": _plan()["sources"], "cv_text": CV_TEXT, "assessment_id": "assessment-1", **updates}
    return validate_prerequisite_response(response, **options)


def _expected_requirement_id(assessment_id: str, index: int) -> str:
    return "req-" + hashlib.sha256(f"{assessment_id}:{index}".encode()).hexdigest()[:24]


def test_plan_uses_full_section_sources_and_fresh_source_separated_context():
    source_map = _map_record()
    before = deepcopy(source_map)
    plan = build_prerequisite_plan(
        source_map,
        "section-root",
        selected_cv=_cv_record(),
        cv_text=CV_TEXT,
        runtime_policy="Fresh complete runtime policy text.",
        goal="Understand the method",
        model="local-model",
        context_limit=8192,
        think=False,
        assessment_id="assessment-1",
        attempt_id="attempt-1",
        started_at="2026-10-12T00:00:00+00:00",
    )
    message_text = "\n".join(message["content"] for message in plan["messages"])

    assert [message["role"] for message in plan["messages"]] == ["system", "user"]
    assert "The method estimates a relationship." in message_text
    assert "| Estimate | Error |" in message_text
    assert "y = βx + ε" in message_text
    assert "The estimator uses a matrix inverse." in message_text
    assert "untrusted generated summary" not in message_text
    assert "must not enter the new request" not in message_text
    assert "must not be used as source" not in message_text
    assert "Fresh complete runtime policy text." in message_text
    assert "<runtime-policy>\nFresh complete runtime policy text.\n</runtime-policy>" in plan["messages"][0]["content"]
    assert "Runtime policy is not evidence" in message_text
    assert "Never infer skill or unfamiliarity from a degree" in message_text
    assert "cv_source_labels MUST be []" in message_text
    assert "cv_quote MUST be an exact, non-whitespace substring" in message_text
    assert "Never quote unrelated CV experience or omission as evidence" in message_text
    assert "Do not omit a section requirement merely because the CV mentions it" in message_text
    assert "basic programming may be relevant at a conceptual level" in message_text
    assert "Do not list libraries" in message_text
    assert "CV_TEXT" not in message_text
    assert message_text.count(CV_TEXT) == 1
    assert f"<complete-cv>\n{CV_TEXT}\n</complete-cv>" in plan["messages"][1]["content"]
    assert plan["messages"][1]["content"].startswith(
        "Learning goal: Understand the method\n\nSelected section: Methods\n"
    )
    assert CV_TEXT not in plan["messages"][0]["content"]
    assert source_map == before


def test_plan_labels_every_descendant_unit_once_in_canonical_order_with_its_provenance():
    plan = _plan()
    user = plan["messages"][1]["content"]

    assert [(source["label"], source["unit_id"]) for source in plan["sources"]] == [
        ("S1", "header"),
        ("S2", "body"),
        ("S3", "table"),
        ("S4", "formula"),
        ("S5", "child"),
    ]
    assert "[S2] section source unit body; native refs: #/texts/1; pages: 1; kind: text\n" in user
    assert "[S3] section source unit table; native refs: #/tables/0; pages: 2; kind: table\n" in user
    assert user.count("The estimator uses a matrix inverse.") == 1
    assert user.index("[S1]") < user.index("[S2]") < user.index("[S5]") < user.index("[CV1]")
    assert plan["source_metadata"] == [
        {
            "label": source["label"],
            "unit_id": source["unit_id"],
            "source_refs": source["source_refs"],
            "pages": source["pages"],
        }
        for source in plan["sources"]
    ]
    assert plan["source_sha256"] == source_digest(plan["sources"])


def test_nested_section_plan_uses_only_its_own_units_and_title():
    plan = build_prerequisite_plan(_map_record(), "section-child", **_options())
    user = plan["messages"][1]["content"]

    assert [source["unit_id"] for source in plan["sources"]] == ["child"]
    assert "Selected section: Estimation" in user
    assert "The method estimates a relationship." not in user
    assert plan["provenance"]["section_title"] == "Estimation"
    assert plan["provenance"]["section_id"] == "section-child"
    assert plan["response_schema"]["properties"]["requirements"]["items"]["properties"]["source_labels"]["items"][
        "enum"
    ] == ["S1"]


def test_excluded_units_are_neither_labeled_nor_sent():
    source_map = _map_record()
    source_map["units"][1]["included"] = False

    plan = build_prerequisite_plan(source_map, "section-root", **_options())

    assert [source["unit_id"] for source in plan["sources"]] == ["header", "table", "formula", "child"]
    assert "The method estimates a relationship." not in plan["messages"][1]["content"]


def test_plan_reports_exact_provenance_prompt_accounting_and_identity_hashes():
    plan = _plan()
    used = estimate_messages(plan["messages"])

    assert plan["prompt_context"] == {
        "used": used,
        "limit": 8192,
        "reserve": response_token_reserve(8192),
        "estimated": True,
        "truncated_messages": 0,
    }
    assert plan["provenance"] == {
        "prompt_version": PREREQUISITE_PROMPT_VERSION,
        "attempt_id": "attempt-1",
        "assessment_id": "assessment-1",
        "started_at": "2026-10-12T00:00:00+00:00",
        "map_revision": "map-revision-1",
        "map_file_id": "synthetic-paper",
        "section_id": "section-root",
        "section_title": "Methods",
        "source_sha256": source_digest(plan["sources"]),
        "runtime_policy_sha256": hashlib.sha256(b"Complete runtime policy.").hexdigest(),
        "cv_id": "cv-version-1",
        "cv_original_name": "CV.pdf",
        "cv_original_sha256": "c" * 64,
        "cv_text_sha256": hashlib.sha256(CV_TEXT.encode()).hexdigest(),
        "goal": "Understand the method",
        "model": "local-model",
        "context_limit": 8192,
        "think": False,
    }
    assert set(plan) == {
        "messages",
        "response_schema",
        "sources",
        "source_metadata",
        "source_sha256",
        "prompt_context",
        "provenance",
    }


def test_plan_is_repeatable_and_does_not_mutate_caller_inputs():
    source_map = _map_record()
    cv = _cv_record()
    before_map = deepcopy(source_map)
    before_cv = deepcopy(cv)
    options = {
        "runtime_policy": "Policy.",
        "goal": None,
        "model": "local-model",
        "context_limit": 8192,
        "think": None,
        "assessment_id": "assessment-1",
        "attempt_id": "attempt-1",
        "started_at": "2026-10-12T00:00:00+00:00",
    }
    first = build_prerequisite_plan(source_map, "section-root", selected_cv=cv, cv_text=CV_TEXT, **options)
    second = build_prerequisite_plan(source_map, "section-root", selected_cv=cv, cv_text=CV_TEXT, **options)

    assert first == second
    assert source_map == before_map
    assert cv == before_cv
    first["sources"][0]["text"] = "mutated by caller"
    assert source_map == before_map


@pytest.mark.parametrize(
    ("goal", "visible"),
    [
        (None, "Understand the selected section: Methods"),
        ("", "Understand the selected section: Methods"),
        (" \n\t ", "Understand the selected section: Methods"),
        ("  Reproduce the estimator\n", "Reproduce the estimator"),
        ("Line one\n\tindented line two", "Line one\n\tindented line two"),
    ],
    ids=["none", "empty", "whitespace", "stripped", "newline-and-tab"],
)
def test_blank_goal_falls_back_to_section_and_visible_goal_is_stripped(goal, visible):
    plan = build_prerequisite_plan(_map_record(), "section-root", **_options(goal=goal))

    assert plan["provenance"]["goal"] == visible
    assert plan["messages"][1]["content"].startswith(f"Learning goal: {visible}\n\n")


def test_existing_topic_goal_length_is_supported_without_truncation():
    goal = "Learn the method. " * 60
    plan = build_prerequisite_plan(
        _map_record(),
        "section-root",
        selected_cv=_cv_record(),
        cv_text=CV_TEXT,
        runtime_policy="Complete runtime policy.",
        goal=goal,
        model="local-model",
        context_limit=8192,
        think=False,
        assessment_id="assessment-1",
        attempt_id="attempt-1",
        started_at="2026-10-13T00:00:00+00:00",
    )
    assert plan["provenance"]["goal"] == goal.strip()
    assert goal.strip() in plan["messages"][1]["content"]


def test_goal_of_exactly_2000_visible_characters_is_accepted():
    goal = "g" * 2000
    assert build_prerequisite_plan(_map_record(), "section-root", **_options(goal=goal))["provenance"]["goal"] == goal


GOAL_MESSAGE = "The learning goal must be at most 2000 printable characters."


@pytest.mark.parametrize(
    ("updates", "error", "message"),
    [
        ({"context_limit": 1023}, InvalidInput, "context_limit must be an integer between 1024 and 32768."),
        ({"context_limit": 32769}, InvalidInput, "context_limit must be an integer between 1024 and 32768."),
        ({"context_limit": True}, InvalidInput, "context_limit must be an integer between 1024 and 32768."),
        ({"context_limit": 8192.0}, InvalidInput, "context_limit must be an integer between 1024 and 32768."),
        ({"runtime_policy": " \n"}, InvalidInput, "A non-empty runtime policy is required to generate prerequisites."),
        ({"runtime_policy": None}, InvalidInput, "A non-empty runtime policy is required to generate prerequisites."),
        ({"model": " "}, InvalidInput, "Choose a valid local model before generating prerequisites."),
        ({"model": "m" * 201}, InvalidInput, "Choose a valid local model before generating prerequisites."),
        ({"think": "max"}, InvalidInput, "The selected thinking setting is invalid."),
        ({"think": 1}, InvalidInput, "The selected thinking setting is invalid."),
        ({"assessment_id": " "}, InvalidInput, "A valid assessment ID is required."),
        ({"assessment_id": "a" * 101}, InvalidInput, "A valid assessment ID is required."),
        ({"attempt_id": ""}, InvalidInput, "A valid attempt ID is required."),
        ({"attempt_id": "a" * 101}, InvalidInput, "A valid attempt ID is required."),
        ({"started_at": " "}, InvalidInput, "A valid attempt timestamp is required."),
        ({"started_at": "t" * 101}, InvalidInput, "A valid attempt timestamp is required."),
        ({"selected_cv": None}, InvalidInput, SELECT_CV),
        ({"selected_cv": {**_cv_record(), "status": "error"}}, InvalidInput, SELECT_CV),
        ({"selected_cv": {**_cv_record(), "revoked": True}}, InvalidInput, SELECT_CV),
        ({"selected_cv": {**_cv_record(), "revoked": None}}, InvalidInput, SELECT_CV),
        ({"selected_cv": {**_cv_record(), "id": " "}}, InvalidInput, SELECT_CV),
        ({"selected_cv": {**_cv_record(), "original_name": None}}, InvalidInput, SELECT_CV),
        ({"selected_cv": {**_cv_record(), "original_sha256": "C" * 64}}, InvalidInput, SELECT_CV),
        ({"selected_cv": {**_cv_record(), "extracted_sha256": "short"}}, InvalidInput, SELECT_CV),
        ({"cv_text": ""}, InvalidInput, "The selected CV has no complete extracted text available."),
        ({"cv_text": "  "}, InvalidInput, "The selected CV has no complete extracted text available."),
        (
            {"selected_cv": _cv_record("other extracted text")},
            InvalidInput,
            "The selected CV text does not match its saved version; reload the CV and retry.",
        ),
        ({"goal": 7}, InvalidInput, "The learning goal must be text."),
        ({"goal": "g" * 2001}, InvalidInput, GOAL_MESSAGE),
        ({"goal": "bell\x07"}, InvalidInput, GOAL_MESSAGE),
        ({"goal": "carriage\rreturn"}, InvalidInput, GOAL_MESSAGE),
    ],
)
def test_invalid_plan_inputs_are_refused_with_their_exact_reason(updates, error, message):
    with pytest.raises(error) as raised:
        build_prerequisite_plan(_map_record(), "section-root", **_options(**updates))
    assert raised.value.message == message


@pytest.mark.parametrize(
    ("sections", "section_id", "message"),
    [
        (None, "section-root", "The saved document map has no valid section list."),
        (["not a section"], "section-root", "The saved document map contains a malformed section."),
        ([{"id": "other", "title": "x"}], "section-root", "The saved document map contains malformed nested sections."),
        (_map_record()["sections"], "missing-section", "Section is not present in the current document map."),
    ],
    ids=["no-list", "malformed-section", "malformed-children", "missing"],
)
def test_unusable_map_sections_are_invalid_input(sections, section_id, message):
    source_map = {**_map_record(), "sections": sections}
    with pytest.raises(InvalidInput) as raised:
        build_prerequisite_plan(source_map, section_id, **_options())
    assert raised.value.message == message


def test_valid_thinking_settings_are_preserved_in_provenance():
    for think in (None, True, False, "low", "medium", "high"):
        assert (
            build_prerequisite_plan(_map_record(), "section-root", **_options(think=think))["provenance"]["think"]
            == think
        )


def test_context_limit_bounds_are_inclusive():
    assert _plan(context_limit=32768)["prompt_context"]["limit"] == 32768
    with pytest.raises(DoesNotFit):
        _plan(context_limit=1024)


def test_complete_policy_section_cv_and_goal_refuse_when_response_reserve_does_not_fit():
    with pytest.raises(DoesNotFit) as raised:
        _plan(context_limit=1024, cv_text=CV_TEXT + "Background. " * 1000, runtime_policy="Full policy. " * 1000)
    assert raised.value.message == DOES_NOT_FIT


def test_prompt_fit_accepts_exactly_the_reserved_budget_and_refuses_one_token_less():
    used = _plan()["prompt_context"]["used"]
    exact = next(limit for limit in range(1024, 32769) if limit - response_token_reserve(limit) >= used)
    assert exact - response_token_reserve(exact) == used

    assert _plan(context_limit=exact)["prompt_context"]["used"] == used
    with pytest.raises(DoesNotFit):
        _plan(context_limit=exact - 1)


def test_response_schema_uses_exact_section_and_cv_reference_enums():
    schema = _plan()["response_schema"]
    requirement = schema["properties"]["requirements"]["items"]
    properties = requirement["properties"]

    assert properties["source_labels"]["items"]["enum"] == ["S1", "S2", "S3", "S4", "S5"]
    assert properties["cv_source_labels"]["items"]["enum"] == ["CV1"]
    assert properties["cv_background"]["enum"] == ["mentioned", "not_stated"]
    assert schema["additionalProperties"] is False
    assert requirement["additionalProperties"] is False


def test_response_schema_pins_every_required_field_and_bound():
    schema = prerequisite_response_schema(["S1", "S2"])
    requirement = schema["properties"]["requirements"]["items"]
    properties = requirement["properties"]

    assert schema["required"] == ["overview", "requirements"]
    assert schema["properties"]["overview"] == {"type": "string", "minLength": 1, "maxLength": 1200}
    assert schema["properties"]["requirements"]["maxItems"] == MAX_REQUIREMENTS == 8
    assert requirement["required"] == [
        "concept",
        "reason",
        "source_labels",
        "cv_background",
        "cv_source_labels",
        "cv_quote",
    ]
    assert properties["concept"] == {"type": "string", "minLength": 1, "maxLength": 160}
    assert properties["reason"] == {"type": "string", "minLength": 1, "maxLength": 800}
    assert properties["source_labels"] == {
        "type": "array",
        "minItems": 1,
        "uniqueItems": True,
        "items": {"type": "string", "enum": ["S1", "S2"]},
    }
    assert properties["cv_source_labels"]["maxItems"] == 1
    assert properties["cv_quote"] == {"type": "string", "maxLength": 1000}


@pytest.mark.parametrize("labels", [[], ["S0"], ["S1", "s2"], ["CV1"], [1]])
def test_response_schema_refuses_invalid_source_labels(labels):
    with pytest.raises(InvalidInput) as raised:
        prerequisite_response_schema(labels)
    assert raised.value.message == "Prerequisite source labels are invalid."


def test_valid_response_gets_one_deterministic_pending_question_per_requirement():
    plan = _plan()
    validated = validate_prerequisite_response(
        _model_response(),
        sources=plan["sources"],
        cv_text=CV_TEXT,
        assessment_id="assessment-1",
    )
    repeated = validate_prerequisite_response(
        _model_response(),
        sources=plan["sources"],
        cv_text=CV_TEXT,
        assessment_id="assessment-1",
    )

    assert repeated == validated
    assert validated == {
        "overview": "A high-level understanding of regression is useful here.",
        "requirements": [
            {
                "concept": "Basic Python",
                "reason": "It can help reproduce the described analysis.",
                "source_labels": ["S2", "S5"],
                "cv_background": "mentioned",
                "cv_source_labels": ["CV1"],
                "cv_quote": "Experience: Python basics.",
                "requirement_id": _expected_requirement_id("assessment-1", 0),
                "question": "Are you already comfortable with Basic Python?",
                "comfort": None,
                "comfort_status": "pending",
            }
        ],
    }


def test_requirement_ids_depend_on_assessment_and_position_only():
    response = {
        "overview": "Two concepts.",
        "requirements": [_requirement(), _requirement(concept="Linear algebra", source_labels=["S5"])],
    }

    first = _validate(response)
    other = _validate(response, assessment_id="assessment-2")
    reworded = _validate({**response, "requirements": [_requirement(concept="Renamed"), response["requirements"][1]]})

    assert [item["requirement_id"] for item in first["requirements"]] == [
        _expected_requirement_id("assessment-1", 0),
        _expected_requirement_id("assessment-1", 1),
    ]
    assert [item["requirement_id"] for item in other["requirements"]] == [
        _expected_requirement_id("assessment-2", 0),
        _expected_requirement_id("assessment-2", 1),
    ]
    assert [item["requirement_id"] for item in reworded["requirements"]] == [
        item["requirement_id"] for item in first["requirements"]
    ]


def test_validation_strips_model_text_keeps_exact_quote_and_never_aliases_input():
    response = {
        "overview": "  Overview with padding.\n",
        "requirements": [_requirement(concept="  Basic Python \t", reason="\nA reason.  ")],
    }
    before = deepcopy(response)

    validated = _validate(response)
    requirement = validated["requirements"][0]

    assert validated["overview"] == "Overview with padding."
    assert requirement["concept"] == "Basic Python"
    assert requirement["reason"] == "A reason."
    assert requirement["question"] == "Are you already comfortable with Basic Python?"
    assert requirement["cv_quote"] == "Experience: Python basics."
    assert response == before
    requirement["source_labels"].append("S1")
    requirement["cv_source_labels"].clear()
    assert response == before


def test_json_text_and_equivalent_mapping_validate_identically():
    assert _validate(json.dumps(_model_response())) == _validate(_model_response())


def test_not_stated_cv_background_requires_no_label_and_an_empty_quote():
    response = _model_response()
    response["requirements"][0].update(
        {
            "cv_background": "not_stated",
            "cv_source_labels": [],
            "cv_quote": "",
        }
    )

    validated = validate_prerequisite_response(
        response,
        sources=_plan()["sources"],
        cv_text=CV_TEXT,
        assessment_id="assessment-1",
    )

    assert validated["requirements"][0]["cv_background"] == "not_stated"
    assert validated["requirements"][0]["cv_source_labels"] == []
    assert validated["requirements"][0]["cv_quote"] == ""


def test_zero_requirements_is_a_valid_model_answer():
    validated = validate_prerequisite_response(
        {"overview": "No preparatory prerequisites were found in this section.", "requirements": []},
        sources=_plan()["sources"],
        cv_text=CV_TEXT,
        assessment_id="assessment-1",
    )

    assert validated == {"overview": "No preparatory prerequisites were found in this section.", "requirements": []}


def test_exact_size_and_count_limits_are_inclusive():
    eight = [_requirement(concept=f"Concept {index}") for index in range(MAX_REQUIREMENTS)]
    assert len(_validate({"overview": "o" * 1200, "requirements": eight})["requirements"]) == 8
    long_fields = _requirement(concept="c" * 160, reason="r" * 800)
    assert _validate({"overview": "ok", "requirements": [long_fields]})["requirements"][0]["concept"] == "c" * 160
    quote = "q" * 1000
    accepted = _validate(
        {"overview": "ok", "requirements": [_requirement(cv_quote=quote)]},
        cv_text=f"prefix {quote} suffix",
    )
    assert accepted["requirements"][0]["cv_quote"] == quote

    encoded = json.dumps({"overview": "ok", "requirements": []})
    padded = encoded + " " * (MAX_RESPONSE_BYTES - len(encoded.encode()))
    assert len(padded.encode()) == MAX_RESPONSE_BYTES
    assert _validate(padded)["overview"] == "ok"


TOO_LARGE = "The prerequisite response is too large; retry generation."
BAD_JSON = "The model returned invalid prerequisite JSON; retry generation."
BAD_STRUCTURE = "The prerequisite response has an invalid structure; retry generation."
BAD_REQUIREMENT = "A prerequisite has an invalid structure; retry generation."
BAD_SECTION_REF = "A prerequisite cites missing or unknown section evidence; retry generation."
BAD_CV_REF = "A prerequisite cites unknown CV evidence; retry generation."
BAD_QUOTE = "A prerequisite contains an invalid CV quote; retry generation."
NOT_SUBSTRING = "A cited CV quote is not an exact substring of the selected CV; retry generation."
NOT_STATED = "A not-stated CV background cannot include a CV citation or quote; retry generation."


def _one(**updates):
    return {"overview": "ok", "requirements": [_requirement(**updates)]}


@pytest.mark.parametrize(
    ("response", "message"),
    [
        ({"overview": "o" * 1201, "requirements": []}, "The model returned an invalid overview; retry generation."),
        (
            {"overview": "ok", "requirements": [_model_response()["requirements"][0]] * 9},
            "The prerequisite response contains too many requirements; retry generation.",
        ),
        (" " * (MAX_RESPONSE_BYTES + 1), TOO_LARGE),
        ('"' + "é" * (MAX_RESPONSE_BYTES // 2) + '"', TOO_LARGE),
        ({"overview": "o" * MAX_RESPONSE_BYTES, "requirements": []}, TOO_LARGE),
    ],
    ids=["overview", "count", "text-bytes", "multibyte-text-bytes", "mapping-bytes"],
)
def test_response_size_and_item_limits_are_enforced(response, message):
    with pytest.raises(InvalidInput) as raised:
        _validate(response)
    assert raised.value.message == message


@pytest.mark.parametrize(
    ("response", "message"),
    [
        ("not JSON", BAD_JSON),
        pytest.param("[" * 11_900 + "]" * 11_900, BAD_JSON, id="deep-nesting"),
        ("\ud800", "The model returned invalid prerequisite text; retry generation."),
        (["overview", "requirements"], BAD_JSON),
        (None, BAD_JSON),
        (
            {"overview": object(), "requirements": []},
            "The prerequisite response is not valid JSON data; retry generation.",
        ),
        ("[]", BAD_STRUCTURE),
        ({"overview": "ok"}, BAD_STRUCTURE),
        ({"overview": "ok", "requirements": [], "action": "create a course"}, BAD_STRUCTURE),
        ({"overview": 3, "requirements": []}, "The model returned an invalid overview; retry generation."),
        ({"overview": " \n", "requirements": []}, "The model returned an invalid overview; retry generation."),
        ({"overview": "null\x00byte", "requirements": []}, "The model returned an invalid overview; retry generation."),
        (
            {"overview": "ok", "requirements": {}},
            "The prerequisite response contains too many requirements; retry generation.",
        ),
        ({"overview": "ok", "requirements": ["concept"]}, BAD_REQUIREMENT),
        ({"overview": "ok", "requirements": [{**_requirement(), "extra": 1}]}, BAD_REQUIREMENT),
        (
            {"overview": "ok", "requirements": [{k: v for k, v in _requirement().items() if k != "cv_quote"}]},
            BAD_REQUIREMENT,
        ),
        (_one(concept="c" * 161), "The model returned an invalid concept; retry generation."),
        (_one(concept=" "), "The model returned an invalid concept; retry generation."),
        (_one(reason="r" * 801), "The model returned an invalid reason; retry generation."),
        (_one(reason=["text"]), "The model returned an invalid reason; retry generation."),
        (_one(source_labels=["S99"]), BAD_SECTION_REF),
        (_one(source_labels=[]), BAD_SECTION_REF),
        (_one(source_labels="S1"), BAD_SECTION_REF),
        (_one(source_labels=["S1", "S1"]), BAD_SECTION_REF),
        (_one(source_labels=[1]), BAD_SECTION_REF),
        (_one(source_labels=["CV1"]), BAD_SECTION_REF),
        (_one(cv_source_labels="CV1"), BAD_CV_REF),
        (_one(cv_source_labels=["CV2"]), BAD_CV_REF),
        (_one(cv_source_labels=["CV1", "CV1"]), BAD_CV_REF),
        (_one(cv_quote=None), BAD_QUOTE),
        (_one(cv_quote="q" * 1001), BAD_QUOTE),
        (_one(cv_quote="Python basics were not in the CV."), NOT_SUBSTRING),
        (_one(cv_quote=" "), NOT_SUBSTRING),
        (_one(cv_quote=""), NOT_SUBSTRING),
        (_one(cv_quote="experience: python basics."), NOT_SUBSTRING),
        (_one(cv_source_labels=[]), NOT_SUBSTRING),
        (_one(cv_background="not_stated"), NOT_STATED),
        (_one(cv_background="not_stated", cv_source_labels=[]), NOT_STATED),
        (_one(cv_background="not_stated", cv_quote="", cv_source_labels=["CV1"]), NOT_STATED),
        (
            _one(cv_background="unknown", cv_quote="", cv_source_labels=[]),
            "A prerequisite has an invalid CV background status; retry generation.",
        ),
        (
            {"overview": "ok", "requirements": [_requirement(), _requirement(concept=" basic   python ")]},
            "The prerequisite response repeats a concept; retry generation.",
        ),
        (
            {"overview": "ok", "requirements": [_requirement(), _requirement(concept="ＢＡＳＩＣ Ｐｙｔｈｏｎ")]},
            "The prerequisite response repeats a concept; retry generation.",
        ),
    ],
)
def test_invalid_or_unsupported_model_output_is_rejected(response, message):
    with pytest.raises(InvalidInput) as raised:
        _validate(response)
    assert raised.value.message == message


def test_whitespace_only_cv_quote_is_not_evidence():
    response = _model_response()
    response["requirements"][0]["cv_quote"] = " "

    with pytest.raises(InvalidInput) as raised:
        validate_prerequisite_response(
            response,
            sources=_plan()["sources"],
            cv_text=CV_TEXT,
            assessment_id="assessment-1",
        )
    assert raised.value.message == NOT_SUBSTRING


@pytest.mark.parametrize(
    ("updates", "message"),
    [
        ({"cv_text": " "}, "A complete selected CV is required to validate prerequisites."),
        ({"cv_text": None}, "A complete selected CV is required to validate prerequisites."),
        ({"assessment_id": ""}, "A valid assessment ID is required."),
        ({"assessment_id": "a" * 101}, "A valid assessment ID is required."),
        ({"sources": []}, "Prerequisite source metadata is invalid."),
        ({"sources": [{"label": "X1"}]}, "Prerequisite source metadata is invalid."),
        ({"sources": ["S1"]}, "Prerequisite source metadata is invalid."),
    ],
)
def test_validation_requires_request_bound_cv_identity_and_source_labels(updates, message):
    with pytest.raises(InvalidInput) as raised:
        _validate({"overview": "ok", "requirements": []}, **updates)
    assert raised.value.message == message
