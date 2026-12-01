"""Pure learner-profile rules: filenames, profile/proficiency validation and immutable transitions."""

from __future__ import annotations

import copy
import hashlib

import pytest

from lab.errors import Conflict, CorruptData, InvalidInput, NotFound
from lab.learner_profile import (
    MAX_FILENAME_UNITS,
    MAX_PROFICIENCY_ENTRIES,
    add_cv_record,
    add_manual_proficiency,
    apply_proficiency_batch,
    discard_unpublished_pending,
    empty_profile,
    empty_proficiency,
    filename_collision_key,
    proficiency_context,
    proficiency_label_key,
    register_model_requirements_state,
    revoke_cv_record,
    select_cv_record,
    update_manual_proficiency,
    validate_cv_filename,
    validate_profile,
    validate_proficiency,
)

UNSAFE_NAME = "Choose a valid filename without folders, control characters or reserved symbols."
LONG_NAME = "Choose a shorter filename; it exceeds the operating system's filename length limit."
RESERVED_NAME = "Choose a filename that is not reserved by the operating system."
STALE = "Learner profile changed; reload it before saving this update."
UNSELECTABLE = "Only an available, successfully extracted CV can be selected."
COMFORT_CHOICES = "Choose Comfortable, Needs a refresher, New to me, or Not sure."
CONCEPT_RULE = "Concept must contain 1–160 printable characters."
NOTES_RULE = "Proficiency notes must be at most 240 printable characters."
DUPLICATE_CONCEPT = "This concept is already in My proficiency."
CAPACITY = f"My proficiency supports up to {MAX_PROFICIENCY_ENTRIES} entries."
MODEL_TEXT = "Model-proposed requirement text and source identity cannot be edited."
NOW = "2026-12-01T00:00:00+00:00"
LATER = "2026-12-02T00:00:00+00:00"

CV_A, CV_B, CV_C = "a" * 32, "b" * 32, "c" * 32


def _cv(cv_id: str, name: str, *, status: str = "ready", revoked: bool = False) -> dict:
    return {
        "id": cv_id,
        "original_name": name,
        "status": status,
        "revoked": revoked,
        "parser": "docling",
        "parser_version": "synthetic-1",
        "original_sha256": "0" * 64,
        "extracted_sha256": "1" * 64 if status == "ready" else None,
    }


def _profile(*cvs: dict, revision: int = 3, active: str | None = None) -> dict:
    return {"schema_version": 1, "revision": revision, "active_cv_id": active, "cvs": list(cvs)}


def _manual(index: int, concept: str, comfort: str | None = "new", notes: str = "") -> dict:
    return {
        "id": f"{index:032x}",
        "concept": concept,
        "comfort": comfort,
        "notes": notes,
        "source_kind": "user_manual",
        "updated_at": NOW,
    }


def _model(index: int, concept: str, comfort: str | None = None, notes: str = "", **identity: str) -> dict:
    return {
        "id": f"{index:032x}",
        "concept": concept,
        "comfort": comfort,
        "notes": notes,
        "source_kind": "model_requirement",
        "topic_id": identity.get("topic_id", "topic-one"),
        "assessment_id": identity.get("assessment_id", "assessment-one"),
        "requirement_id": identity.get("requirement_id", f"req-{index:024x}"),
        "updated_at": NOW,
    }


def _state(*entries: dict, revision: int = 2) -> dict:
    return {"schema_version": 1, "revision": revision, "entries": list(entries)}


def _requirement_id(assessment_id: str, index: int) -> str:
    return "req-" + hashlib.sha256(f"{assessment_id}:{index}".encode()).hexdigest()[:24]


# --- CV filenames ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "filename",
    [
        " leading.pdf",
        "trailing.pdf ",
        "trailing-dot.pdf.",
        'quote".pdf',
        "less<than.pdf",
        "greater>than.pdf",
        "colon:name.pdf",
        "pipe|name.pdf",
        "question?.pdf",
        "star*.pdf",
        "nul\x00byte.pdf",
        "unit\x1fseparator.pdf",
        "tab\tinside.pdf",
        "carriage\rreturn.pdf",
    ],
)
def test_cv_filename_rejects_reserved_symbols_whitespace_edges_and_control_characters(filename):
    with pytest.raises(InvalidInput) as error:
        validate_cv_filename(filename)
    assert error.value.message == UNSAFE_NAME


@pytest.mark.parametrize("filename", ["delete\x7f.pdf", "next-line\x85.pdf", "csi\x9b.pdf"])
def test_cv_filename_rejects_del_and_c1_control_characters(filename):
    with pytest.raises(InvalidInput):
        validate_cv_filename(filename)


@pytest.mark.parametrize("filename", [None, b"cv.pdf", 5, ["cv.pdf"]])
def test_cv_filename_rejects_non_text_values_as_invalid_input(filename):
    with pytest.raises(InvalidInput) as error:
        validate_cv_filename(filename)
    assert error.value.message == UNSAFE_NAME


def test_profile_reads_legacy_cv_filename_controls_without_rewriting_them():
    legacy = _profile(_cv(CV_A, "legacy\x7f.pdf"), active=CV_A)
    assert validate_profile(legacy) == legacy


def test_adding_cv_record_rejects_new_control_character_filename():
    with pytest.raises(InvalidInput):
        add_cv_record(empty_profile(), _cv(CV_A, "new\x7f.pdf"), expected_revision=0)


@pytest.mark.parametrize("filename", ["CON.pdf", "con.PDF", "Nul.pdf", "aux", "COM1.pdf", "lpt9.pdf", "prn.tar.pdf"])
def test_cv_filename_rejects_windows_reserved_device_names(filename):
    with pytest.raises(InvalidInput) as error:
        validate_cv_filename(filename)
    assert error.value.message == RESERVED_NAME


@pytest.mark.parametrize(
    "filename", ["console.pdf", "com0.pdf", "com10.pdf", "lpt.pdf", "my con.pdf", ".hidden CV.pdf", "CV.PDF"]
)
def test_cv_filename_accepts_names_that_only_resemble_reserved_or_hidden_forms(filename):
    assert validate_cv_filename(filename) == filename


@pytest.mark.parametrize(
    ("filename", "units"),
    [
        ("a" * 251 + ".pdf", 255),
        ("é" * 251 + ".pdf", 255),
        ("e\u0301" * 125 + "a.pdf", 255),
        ("😀" * 125 + "a.pdf", 255),
    ],
)
def test_cv_filename_accepts_exactly_255_utf16_units_including_multibyte_and_astral(filename, units):
    assert len(filename.encode("utf-16-le")) // 2 == units == MAX_FILENAME_UNITS
    assert validate_cv_filename(filename) == filename


@pytest.mark.parametrize(
    "filename",
    [
        "a" * 252 + ".pdf",
        "é" * 252 + ".pdf",
        "e\u0301" * 126 + ".pdf",
        "😀" * 125 + "ab.pdf",
    ],
)
def test_cv_filename_rejects_one_utf16_unit_over_the_component_limit(filename):
    assert len(filename.encode("utf-16-le")) // 2 == MAX_FILENAME_UNITS + 1
    with pytest.raises(InvalidInput) as error:
        validate_cv_filename(filename)
    assert error.value.message == LONG_NAME


def test_astral_filename_limit_counts_utf16_units_not_code_points():
    filename = "😀" * 126 + ".pdf"
    assert len(filename) == 130
    with pytest.raises(InvalidInput) as error:
        validate_cv_filename(filename)
    assert error.value.message == LONG_NAME


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("Résumé.pdf", "Re\u0301sume\u0301.pdf"),
        ("CV 2026.PDF", "cv 2026.pdf"),
        ("STRASSE.pdf", "straße.pdf"),
    ],
)
def test_filename_collision_key_treats_unicode_and_case_equivalents_as_one_name(left, right):
    assert left != right
    assert filename_collision_key(left) == filename_collision_key(right)


def test_filename_collision_key_keeps_distinct_names_distinct_and_validates_input():
    assert filename_collision_key("CV one.pdf") != filename_collision_key("CV  one.pdf")
    with pytest.raises(InvalidInput):
        filename_collision_key("../CV.pdf")


# --- Profile validation and CV transitions --------------------------------------------------------


def test_empty_profile_is_valid_version_one_state():
    assert validate_profile(empty_profile()) == {"schema_version": 1, "revision": 0, "active_cv_id": None, "cvs": []}


@pytest.mark.parametrize(
    ("value", "message"),
    [
        (None, "Unsupported or invalid learner profile; restore a compatible profile backup."),
        ([], "Unsupported or invalid learner profile; restore a compatible profile backup."),
        ({"schema_version": 2, "revision": 0, "active_cv_id": None, "cvs": []}, "Unsupported or invalid"),
        ({"revision": 0, "active_cv_id": None, "cvs": []}, "Unsupported or invalid"),
        (_profile(revision=-1), "Invalid learner profile; restore a compatible profile backup."),
        (_profile(revision="1"), "Invalid learner profile; restore"),
        (_profile(revision=True), "Invalid learner profile; restore"),
        ({**_profile(), "cvs": {}}, "Invalid learner profile; restore"),
        (_profile(active="A" * 32), "Invalid learner profile selection"),
        (_profile(active="../a"), "Invalid learner profile selection"),
        (_profile("not a record"), "Invalid CV record in learner profile"),
        (_profile({**_cv(CV_A, "A.pdf"), "id": "A" * 32}), "Invalid CV record in learner profile"),
        (_profile(_cv(CV_A, "A.pdf"), _cv(CV_A, "B.pdf")), "Invalid CV record in learner profile"),
        (_profile({**_cv(CV_A, "A.pdf"), "original_name": 7}), "Invalid CV record in learner profile"),
        (_profile({**_cv(CV_A, "A.pdf"), "status": "processing"}), "Invalid CV record in learner profile"),
        (_profile({**_cv(CV_A, "A.pdf"), "revoked": 0}), "Invalid CV record in learner profile"),
        (_profile(_cv(CV_A, "../A.pdf")), "Invalid CV filename in learner profile"),
        (_profile(_cv(CV_A, "Résumé.pdf"), _cv(CV_B, "re\u0301sume\u0301.PDF")), "Duplicate CV filename"),
        (_profile({**_cv(CV_A, "A.pdf"), "extracted_sha256": None}), "Ready CV record has no extracted-text"),
        (_profile({**_cv(CV_A, "A.pdf", status="error"), "extracted_sha256": "1" * 64}), "Failed CV record"),
        (_profile(_cv(CV_A, "A.pdf"), active=CV_B), "Selected CV is missing, failed or revoked"),
        (_profile(_cv(CV_A, "A.pdf", status="error"), active=CV_A), "Selected CV is missing, failed or revoked"),
        (_profile(_cv(CV_A, "A.pdf", revoked=True), active=CV_A), "Selected CV is missing, failed or revoked"),
    ],
)
def test_validate_profile_reports_each_corruption_as_corrupt_data_with_restore_guidance(value, message):
    with pytest.raises(CorruptData) as error:
        validate_profile(value)
    assert error.value.message.startswith(message)
    assert "restore" in error.value.message


def test_validate_profile_defaults_legacy_parser_metadata_without_mutating_or_aliasing_input():
    legacy = _cv(CV_A, "Legacy.pdf")
    del legacy["parser"], legacy["parser_version"]
    raw = _profile(legacy, active=CV_A)
    before = copy.deepcopy(raw)

    validated = validate_profile(raw)
    validated["cvs"][0]["original_name"] = "changed.pdf"

    assert (validated["cvs"][0]["parser"], validated["cvs"][0]["parser_version"]) == ("unknown", "unknown")
    assert raw == before


def test_add_cv_record_appends_a_copy_with_one_revision_and_leaves_inputs_unchanged():
    profile = _profile(_cv(CV_A, "First.pdf"), revision=4)
    record = _cv(CV_B, "Second.pdf")
    profile_before, record_before = copy.deepcopy(profile), copy.deepcopy(record)

    updated = add_cv_record(profile, record, 4)
    record["original_name"] = "mutated.pdf"

    assert updated["revision"] == 5
    assert [item["original_name"] for item in updated["cvs"]] == ["First.pdf", "Second.pdf"]
    assert updated["active_cv_id"] is None
    assert profile == profile_before
    assert add_cv_record(profile, record_before, 4) == updated


@pytest.mark.parametrize(
    ("record", "expected_revision", "message"),
    [
        (_cv(CV_B, "Second.pdf"), 3, STALE),
        (_cv(CV_B, "Second.pdf"), True, STALE),
        (_cv(CV_A, "Other.pdf"), 4, "This CV version is already registered."),
        (_cv(CV_B, "FIRST.PDF"), 4, "A CV with the same filename is already registered."),
    ],
)
def test_add_cv_record_rejects_stale_revision_duplicate_identity_and_equivalent_name(
    record, expected_revision, message
):
    profile = _profile(_cv(CV_A, "First.pdf"), revision=4)
    before = copy.deepcopy(profile)
    with pytest.raises(Conflict) as error:
        add_cv_record(profile, record, expected_revision)
    assert error.value.message == message
    assert profile == before


def test_select_cv_record_switches_selection_with_one_revision_without_mutating_input():
    profile = _profile(_cv(CV_A, "A.pdf"), _cv(CV_B, "B.pdf"), revision=7, active=CV_A)
    before = copy.deepcopy(profile)

    selected = select_cv_record(profile, CV_B, 7)

    assert (selected["active_cv_id"], selected["revision"]) == (CV_B, 8)
    assert selected["cvs"] == validate_profile(before)["cvs"]
    assert profile == before


@pytest.mark.parametrize("cv_id", [CV_B, CV_C, "0" * 32, "not-an-id"])
def test_select_cv_record_refuses_failed_revoked_and_unknown_versions(cv_id):
    profile = _profile(_cv(CV_A, "A.pdf"), _cv(CV_B, "B.pdf", status="error"), _cv(CV_C, "C.pdf", revoked=True))
    with pytest.raises(Conflict) as error:
        select_cv_record(profile, cv_id, 3)
    assert error.value.message == UNSELECTABLE


def test_select_cv_record_reports_stale_revision_before_inspecting_the_target():
    profile = _profile(_cv(CV_A, "A.pdf"), revision=1)
    with pytest.raises(Conflict) as error:
        select_cv_record(profile, "0" * 32, True)
    assert error.value.message == STALE


def test_revoking_the_active_cv_clears_selection_and_preserves_other_records():
    profile = _profile(_cv(CV_A, "A.pdf"), _cv(CV_B, "B.pdf"), revision=2, active=CV_A)
    before = copy.deepcopy(profile)

    revoked = revoke_cv_record(profile, CV_A, 2)

    assert revoked["active_cv_id"] is None
    assert revoked["revision"] == 3
    assert [(item["id"], item["revoked"]) for item in revoked["cvs"]] == [(CV_A, True), (CV_B, False)]
    assert profile == before


def test_revoking_another_cv_keeps_the_active_selection():
    profile = _profile(_cv(CV_A, "A.pdf"), _cv(CV_B, "B.pdf", status="error"), revision=2, active=CV_A)

    revoked = revoke_cv_record(profile, CV_B, 2)

    assert revoked["active_cv_id"] == CV_A
    assert [item["revoked"] for item in revoked["cvs"]] == [False, True]


def test_revoke_cv_record_refuses_unknown_and_stale_requests():
    profile = _profile(_cv(CV_A, "A.pdf"), revision=2)
    with pytest.raises(Conflict) as unknown:
        revoke_cv_record(profile, CV_B, 2)
    with pytest.raises(Conflict) as stale:
        revoke_cv_record(profile, CV_A, 1)
    assert unknown.value.message == "CV version is not registered."
    assert stale.value.message == STALE


# --- Proficiency validation -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "message"),
    [
        (None, "Unsupported or invalid My proficiency data"),
        ({"schema_version": 2, "revision": 0, "entries": []}, "Unsupported or invalid My proficiency data"),
        (_state(revision=-1), "Invalid My proficiency data"),
        (_state(revision=False), "Invalid My proficiency data"),
        ({"schema_version": 1, "revision": 0, "entries": {}}, "Invalid My proficiency data"),
        (_state("entry"), "Invalid proficiency entry; restore"),
        (_state({**_manual(1, "A"), "id": "short"}), "Invalid proficiency entry; restore"),
        (_state(_manual(1, "A"), {**_manual(1, "B")}), "Invalid proficiency entry; restore"),
        (_state({**_manual(1, "A"), "concept": 3}), "Invalid proficiency entry; restore"),
        (_state({**_manual(1, "A"), "notes": None}), "Invalid proficiency entry; restore"),
        (_state({**_manual(1, "A"), "source_kind": "model"}), "Invalid proficiency entry; restore"),
        (_state(_manual(1, "")), "Invalid proficiency entry text"),
        (_state(_manual(1, "x" * 161)), "Invalid proficiency entry text"),
        (_state(_manual(1, "line\nbreak")), "Invalid proficiency entry text"),
        (_state(_manual(1, "A", notes="n" * 241)), "Invalid proficiency entry text"),
        (_state(_manual(1, "A", comfort=None)), "Invalid manual proficiency level"),
        (_state(_manual(1, "A", comfort="pending")), "Invalid manual proficiency level"),
        (_state({**_manual(1, "A"), "topic_id": "topic-one"}), "Manual proficiency cannot carry model assessment"),
        (_state(_manual(1, "Résumé"), _manual(2, " re\u0301sume\u0301 ".strip())), "Duplicate manual proficiency"),
        (_state(_manual(1, "Machine learning"), _manual(2, "MACHINE   learning")), "Duplicate manual proficiency"),
        (_state({**_model(1, "A"), "assessment_id": ""}), "Invalid model requirement provenance"),
        (_state({**_model(1, "A"), "topic_id": None}), "Invalid model requirement provenance"),
        (_state(_model(1, "A", comfort="pending")), "Invalid model requirement provenance"),
        (_state(_manual(1, " padded")), "Proficiency entry is not in canonical form"),
        (_state(_manual(1, "A", notes="padded ")), "Proficiency entry is not in canonical form"),
    ],
)
def test_validate_proficiency_reports_each_corruption_as_corrupt_data(value, message):
    with pytest.raises(CorruptData) as error:
        validate_proficiency(value)
    assert error.value.message.startswith(message)


def test_validate_proficiency_accepts_exact_capacity_and_rejects_one_more():
    entries = [_manual(index, f"Concept {index}") for index in range(1, MAX_PROFICIENCY_ENTRIES + 1)]
    assert len(validate_proficiency(_state(*entries))["entries"]) == MAX_PROFICIENCY_ENTRIES
    with pytest.raises(CorruptData) as error:
        validate_proficiency(_state(*entries, _manual(MAX_PROFICIENCY_ENTRIES + 1, "Overflow")))
    assert error.value.message.startswith("My proficiency exceeds its supported entry limit")


def test_manual_and_model_rows_may_share_a_label_and_validation_does_not_alias_input():
    state = _state(_manual(1, "Probability", "comfortable"), _model(2, "probability"))
    before = copy.deepcopy(state)

    validated = validate_proficiency(state)
    validated["entries"][0]["comfort"] = "new"

    assert [entry["concept"] for entry in validate_proficiency(state)["entries"]] == ["Probability", "probability"]
    assert state == before


# --- Manual proficiency entries -------------------------------------------------------------------


def _add(state: dict, **overrides) -> dict:
    inputs = {
        "concept": "Python",
        "comfort": "new",
        "notes": "",
        "expected_revision": state["revision"],
        "entry_id": "f" * 32,
        "updated_at": NOW,
    }
    return add_manual_proficiency(state, **{**inputs, **overrides})


@pytest.mark.parametrize(
    ("concept", "stored"),
    [("x" * 160, "x" * 160), ("  " + "y" * 160 + "\t", "y" * 160), ("  Bayes  rule ", "Bayes  rule")],
)
def test_manual_concept_is_trimmed_and_accepts_160_characters_after_trimming(concept, stored):
    assert _add(empty_proficiency(), concept=concept)["entries"][0]["concept"] == stored


@pytest.mark.parametrize("concept", ["", "   ", "x" * 161, "line\nbreak", "tab\tinside", "nul\x00"])
def test_manual_concept_rejects_empty_overlong_and_control_characters(concept):
    with pytest.raises(InvalidInput) as error:
        _add(empty_proficiency(), concept=concept)
    assert error.value.message == CONCEPT_RULE


@pytest.mark.parametrize(
    ("notes", "stored"),
    [("n" * 240, "n" * 240), ("  " + "m" * 240 + "\n", "m" * 240), ("Line one\n\tLine two", "Line one\n\tLine two")],
)
def test_manual_notes_are_trimmed_allow_newlines_and_tabs_and_accept_240_characters(notes, stored):
    assert _add(empty_proficiency(), notes=notes)["entries"][0]["notes"] == stored


@pytest.mark.parametrize("notes", ["n" * 241, "bell\x07", "escape\x1b"])
def test_manual_notes_reject_overlong_text_and_other_control_characters(notes):
    with pytest.raises(InvalidInput) as error:
        _add(empty_proficiency(), notes=notes)
    assert error.value.message == NOTES_RULE


@pytest.mark.parametrize(("field", "value"), [("concept", "Delete\x7f"), ("notes", "next-line\x85")])
def test_manual_text_rejects_del_and_c1_control_characters(field, value):
    with pytest.raises(InvalidInput):
        _add(empty_proficiency(), **{field: value})


def test_proficiency_reads_legacy_control_text_without_rewriting_it():
    legacy = _state(_manual(1, "Legacy\x7f concept", notes="Legacy\x85 note"))
    assert validate_proficiency(legacy) == legacy


def test_manual_update_can_change_comfort_on_a_legacy_control_concept():
    legacy = _state(_manual(1, "Legacy\x7f concept", notes="Legacy note"), revision=4)
    saved = update_manual_proficiency(
        legacy,
        f"{1:032x}",
        updates={"comfort": "comfortable"},
        expected_revision=4,
        updated_at=LATER,
    )
    assert saved["entries"][0]["concept"] == "Legacy\x7f concept"
    assert saved["entries"][0]["comfort"] == "comfortable"


def test_manual_update_preserves_identical_legacy_control_fields_when_resubmitted():
    legacy = _state(_manual(1, "Legacy\x7f concept", notes="Legacy\x85 note"), revision=4)
    saved = update_manual_proficiency(
        legacy,
        f"{1:032x}",
        updates={"concept": "Legacy\x7f concept", "notes": "Legacy\x85 note", "comfort": "comfortable"},
        expected_revision=4,
        updated_at=LATER,
    )
    assert saved["entries"][0]["concept"] == "Legacy\x7f concept"
    assert saved["entries"][0]["notes"] == "Legacy\x85 note"


def test_batch_can_update_legacy_control_row_without_rewriting_unchanged_text():
    legacy = _state(_manual(1, "Legacy\x7f concept", notes="Legacy\x85 note"), revision=4)
    saved = _batch(legacy, updates=[{"id": f"{1:032x}", "comfort": "comfortable"}])
    assert saved["entries"][0]["concept"] == "Legacy\x7f concept"
    assert saved["entries"][0]["notes"] == "Legacy\x85 note"
    assert saved["entries"][0]["comfort"] == "comfortable"


def test_batch_can_update_model_comfort_with_legacy_unchanged_note():
    legacy = _state(_model(1, "Legacy requirement", notes="Legacy\x85 note"), revision=4)
    saved = _batch(
        legacy,
        updates=[{"id": f"{1:032x}", "comfort": "comfortable", "notes": "Legacy\x85 note"}],
    )
    assert saved["entries"][0]["notes"] == "Legacy\x85 note"
    assert saved["entries"][0]["comfort"] == "comfortable"


def test_batch_preserves_identical_legacy_control_fields_when_resubmitted():
    legacy = _state(_manual(1, "Legacy\x7f concept", notes="Legacy\x85 note"), revision=4)
    saved = _batch(
        legacy,
        updates=[
            {
                "id": f"{1:032x}",
                "concept": "Legacy\x7f concept",
                "notes": "Legacy\x85 note",
                "comfort": "comfortable",
            }
        ],
    )
    assert saved["entries"][0]["concept"] == "Legacy\x7f concept"
    assert saved["entries"][0]["notes"] == "Legacy\x85 note"


@pytest.mark.parametrize(
    ("field", "value"), [("concept", "Changed\x7f concept"), ("notes", "Changed\x85 note")]
)
def test_batch_rejects_genuinely_changed_control_text(field, value):
    state = _state(_manual(1, "Legacy concept", notes="Legacy note"), revision=4)
    with pytest.raises(InvalidInput):
        _batch(state, updates=[{"id": f"{1:032x}", field: value}])


@pytest.mark.parametrize("comfort", [None, "pending", "Comfortable", ""])
def test_manual_entry_requires_one_of_the_four_comfort_choices(comfort):
    with pytest.raises(InvalidInput) as error:
        _add(empty_proficiency(), comfort=comfort)
    assert error.value.message == COMFORT_CHOICES


@pytest.mark.parametrize("duplicate", ["résumé writing", " RÉSUMÉ WRITING ", "Re\u0301sume\u0301   writing"])
def test_manual_entry_rejects_unicode_case_and_whitespace_equivalent_duplicate_concepts(duplicate):
    state = _add(empty_proficiency(), concept="Résumé writing")
    with pytest.raises(Conflict) as error:
        _add(state, concept=duplicate, entry_id="e" * 32)
    assert error.value.message == DUPLICATE_CONCEPT


def test_label_key_normalizes_unicode_case_and_internal_whitespace():
    assert proficiency_label_key(" Re\u0301sume\u0301   WRITING ") == proficiency_label_key("résumé writing")


def test_manual_entry_capacity_allows_the_500th_entry_and_refuses_the_501st():
    full_minus_one = _state(*(_manual(index, f"Concept {index}") for index in range(1, MAX_PROFICIENCY_ENTRIES)))

    full = _add(full_minus_one, concept="Last one")

    assert len(full["entries"]) == MAX_PROFICIENCY_ENTRIES
    with pytest.raises(InvalidInput) as error:
        _add(full, concept="Overflow", entry_id="e" * 32)
    assert error.value.message == CAPACITY


def test_manual_entry_refuses_stale_revision():
    with pytest.raises(Conflict) as error:
        _add(empty_proficiency(), expected_revision=1)
    assert error.value.message == STALE


def test_manual_update_changes_only_requested_fields_and_does_not_mutate_inputs():
    state = _state(_manual(1, "Python", "new", "Original note"), _manual(2, "Statistics"))
    updates = {"comfort": "refresher"}
    state_before, updates_before = copy.deepcopy(state), dict(updates)

    updated = update_manual_proficiency(state, f"{1:032x}", updates=updates, expected_revision=2, updated_at=LATER)

    changed = updated["entries"][0]
    assert (changed["concept"], changed["comfort"], changed["notes"], changed["updated_at"]) == (
        "Python",
        "refresher",
        "Original note",
        LATER,
    )
    assert updated["entries"][1] == state["entries"][1]
    assert updated["revision"] == 3
    assert state == state_before
    assert updates == updates_before


def test_manual_update_may_recase_its_own_concept_but_not_take_another_label():
    state = _state(_manual(1, "Python"), _manual(2, "Statistics"))

    recased = update_manual_proficiency(
        state, f"{1:032x}", updates={"concept": "PYTHON"}, expected_revision=2, updated_at=LATER
    )
    assert recased["entries"][0]["concept"] == "PYTHON"
    with pytest.raises(Conflict) as error:
        update_manual_proficiency(
            state, f"{1:032x}", updates={"concept": " statistics"}, expected_revision=2, updated_at=LATER
        )
    assert error.value.message == DUPLICATE_CONCEPT


@pytest.mark.parametrize(
    ("entry_id", "updates", "error_type", "message"),
    [
        (f"{1:032x}", {}, InvalidInput, "Update at least one concept, proficiency or note field."),
        (f"{1:032x}", {"source_kind": "model_requirement"}, InvalidInput, "Update at least one concept"),
        (f"{1:032x}", {"comfort": None}, InvalidInput, COMFORT_CHOICES),
        (f"{1:032x}", {"concept": None}, InvalidInput, "Concept must be text."),
        (f"{1:032x}", {"notes": "n" * 241}, InvalidInput, NOTES_RULE),
        (f"{2:032x}", {"comfort": "new"}, NotFound, "Manual proficiency entry not found."),
        ("0" * 32, {"comfort": "new"}, NotFound, "Manual proficiency entry not found."),
    ],
)
def test_manual_update_rejects_invalid_fields_model_rows_and_unknown_entries(entry_id, updates, error_type, message):
    state = _state(_manual(1, "Python"), _model(2, "Probability"))
    with pytest.raises(error_type) as error:
        update_manual_proficiency(state, entry_id, updates=updates, expected_revision=2, updated_at=LATER)
    assert error.value.message.startswith(message)


# --- Batch saves ----------------------------------------------------------------------------------


def _batch(state: dict, *, additions=(), updates=(), entry_ids=None, **overrides) -> dict:
    additions = list(additions)
    inputs = {
        "additions": additions,
        "updates": list(updates),
        "expected_revision": state["revision"],
        "entry_ids": entry_ids if entry_ids is not None else [f"{0xF00 + i:032x}" for i in range(len(additions))],
        "updated_at": LATER,
    }
    return apply_proficiency_batch(state, **{**inputs, **overrides})


def test_mixed_batch_applies_additions_manual_and_model_updates_as_one_revision():
    state = _state(_manual(1, "Python", "new", "keep"), _model(2, "Probability", "comfortable"), revision=6)
    additions = [{"concept": "Regression", "comfort": "refresher", "notes": " review "}]
    updates = [
        {"id": f"{1:032x}", "comfort": "comfortable"},
        {"id": f"{2:032x}", "comfort": None, "notes": "Revisit"},
    ]
    inputs_before = copy.deepcopy((state, additions, updates))

    saved = _batch(state, additions=additions, updates=updates, entry_ids=["d" * 32])

    assert saved["revision"] == 7
    assert [(entry["id"], entry["concept"], entry["comfort"], entry["notes"]) for entry in saved["entries"]] == [
        (f"{1:032x}", "Python", "comfortable", "keep"),
        (f"{2:032x}", "Probability", None, "Revisit"),
        ("d" * 32, "Regression", "refresher", "review"),
    ]
    assert {entry["updated_at"] for entry in saved["entries"]} == {LATER}
    assert saved["entries"][1]["requirement_id"] == state["entries"][1]["requirement_id"]
    assert (state, additions, updates) == inputs_before
    assert _batch(state, additions=additions, updates=updates, entry_ids=["d" * 32]) == saved


def test_batch_can_rename_manual_concept_and_reuse_freed_label():
    state = _state(_manual(1, "Linear algebra"), revision=4)
    saved = _batch(
        state,
        additions=[{"concept": "Linear algebra", "comfort": "comfortable", "notes": ""}],
        updates=[{"id": f"{1:032x}", "concept": "Matrix algebra"}],
        entry_ids=["d" * 32],
    )
    assert saved["revision"] == 5
    assert [(item["id"], item["concept"]) for item in saved["entries"]] == [
        (f"{1:032x}", "Matrix algebra"),
        ("d" * 32, "Linear algebra"),
    ]


def test_batch_can_swap_manual_concept_labels():
    state = _state(_manual(1, "Linear algebra"), _manual(2, "Statistics"), revision=7)
    saved = _batch(
        state,
        updates=[
            {"id": f"{1:032x}", "concept": "Statistics"},
            {"id": f"{2:032x}", "concept": "Linear algebra"},
        ],
    )
    assert saved["revision"] == 8
    assert [item["concept"] for item in saved["entries"]] == ["Statistics", "Linear algebra"]


def test_batch_rejects_duplicate_labels_in_final_manual_state_atomically():
    state = _state(_manual(1, "Linear algebra"), _manual(2, "Statistics"), revision=7)
    before = copy.deepcopy(state)
    with pytest.raises(Conflict, match="already in My proficiency"):
        _batch(state, updates=[{"id": f"{1:032x}", "concept": "Statistics"}])
    assert state == before


def test_model_requirement_notes_only_update_preserves_the_learner_answer():
    state = _state(_model(1, "Probability", "comfortable"))
    saved = _batch(state, updates=[{"id": f"{1:032x}", "notes": "Only a note"}])
    assert (saved["entries"][0]["comfort"], saved["entries"][0]["notes"]) == ("comfortable", "Only a note")


def test_empty_batch_returns_current_state_without_a_revision_change():
    state = _state(_manual(1, "Python"), revision=9)
    assert _batch(state) == validate_proficiency(state)


@pytest.mark.parametrize(
    "entry_ids", [[], ["d" * 32, "e" * 32], [7], ["d" * 32, "d" * 32]], ids=["short", "long", "non-text", "duplicate"]
)
def test_batch_requires_one_unique_server_identity_per_addition(entry_ids):
    additions = [{"concept": "A", "comfort": "new", "notes": ""}]
    if entry_ids == ["d" * 32, "d" * 32]:
        additions = [*additions, {"concept": "B", "comfort": "new", "notes": ""}]
    with pytest.raises(InvalidInput) as error:
        _batch(empty_proficiency(), additions=additions, entry_ids=entry_ids)
    assert error.value.message == "Server-generated proficiency entry identities do not match the additions."


@pytest.mark.parametrize(
    "addition",
    [
        {"concept": "A", "comfort": "new"},
        {"concept": "A", "comfort": "new", "notes": "", "source_kind": "model_requirement"},
        {"concept": "A", "comfort": "new", "notes": "", "topic_id": "topic-one"},
        "A",
    ],
)
def test_batch_additions_cannot_omit_fields_or_claim_model_provenance(addition):
    with pytest.raises(InvalidInput) as error:
        _batch(empty_proficiency(), additions=[addition])
    assert error.value.message == "Manual proficiency additions cannot set source identity or assessment fields."


def test_batch_additions_may_fill_capacity_exactly_but_not_exceed_it():
    near_full = _state(*(_manual(index, f"Concept {index}") for index in range(1, MAX_PROFICIENCY_ENTRIES)))
    one = [{"concept": "Last", "comfort": "new", "notes": ""}]
    two = [*one, {"concept": "Overflow", "comfort": "new", "notes": ""}]

    assert len(_batch(near_full, additions=one)["entries"]) == MAX_PROFICIENCY_ENTRIES
    with pytest.raises(InvalidInput) as error:
        _batch(near_full, additions=two)
    assert error.value.message == CAPACITY


@pytest.mark.parametrize(
    ("updates", "error_type", "message"),
    [
        (["not an object"], InvalidInput, "My proficiency updates must be objects."),
        ([{"comfort": "new"}], InvalidInput, "Each proficiency entry can be updated only once per save."),
        ([{"id": "", "comfort": "new"}], InvalidInput, "Each proficiency entry can be updated only once per save."),
        (
            [{"id": f"{1:032x}", "comfort": "new"}, {"id": f"{1:032x}", "notes": "x"}],
            InvalidInput,
            "Each proficiency entry can be updated only once per save.",
        ),
        ([{"id": f"{1:032x}"}], InvalidInput, "A proficiency update has unsupported or empty fields."),
        (
            [{"id": f"{1:032x}", "updated_at": NOW}],
            InvalidInput,
            "A proficiency update has unsupported or empty fields.",
        ),
        ([{"id": "0" * 32, "comfort": "new"}], NotFound, "Proficiency entry not found."),
        ([{"id": f"{1:032x}", "comfort": None}], InvalidInput, COMFORT_CHOICES),
        ([{"id": f"{2:032x}", "concept": "Renamed"}], InvalidInput, MODEL_TEXT),
        ([{"id": f"{2:032x}", "comfort": "pending"}], InvalidInput, COMFORT_CHOICES),
        ([{"id": f"{2:032x}", "notes": "n" * 241}], InvalidInput, NOTES_RULE),
        ([{"id": f"{2:032x}", "notes": None}], InvalidInput, "Proficiency notes must be text."),
    ],
)
def test_batch_updates_reject_malformed_unknown_and_model_text_edits(updates, error_type, message):
    state = _state(_manual(1, "Python"), _model(2, "Probability"))
    before = copy.deepcopy(state)
    with pytest.raises(error_type) as error:
        _batch(state, updates=updates)
    assert error.value.message == message
    assert state == before


def test_batch_rejects_stale_revision_and_missing_timestamp():
    additions = [{"concept": "A", "comfort": "new", "notes": ""}]
    with pytest.raises(Conflict):
        _batch(_state(revision=2), additions=additions, expected_revision=1)
    with pytest.raises(InvalidInput) as error:
        _batch(_state(revision=2), additions=additions, updated_at="")
    assert error.value.message == "A valid proficiency update timestamp is required."


# --- Model requirement registration, cleanup and chat projection ----------------------------------


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"topic_id": "Topic One"}, "Prerequisite registration identity is invalid."),
        ({"assessment_id": ""}, "Prerequisite registration identity is invalid."),
        ({"assessment_id": "x" * 101}, "Prerequisite registration identity is invalid."),
        ({"entry_ids": ["8" * 32]}, "Prerequisite requirements and server entry identities do not match."),
        ({"entry_ids": ["8" * 32, "NOT-HEX"]}, "Server-generated proficiency entry identities are invalid."),
        ({"updated_at": ""}, "A valid proficiency update timestamp is required."),
    ],
)
def test_requirement_registration_validates_identity_entry_ids_and_timestamp(overrides, message):
    requirements = [
        {"requirement_id": _requirement_id("assessment-one", index), "concept": f"Concept {index}"}
        for index in range(2)
    ]
    inputs = {
        "topic_id": "topic-one",
        "assessment_id": "assessment-one",
        "entry_ids": ["8" * 32, "9" * 32],
        "updated_at": NOW,
        "expected_revision": 0,
    }
    with pytest.raises(InvalidInput) as error:
        register_model_requirements_state(empty_proficiency(), requirements, **{**inputs, **overrides})
    assert error.value.message == message


def test_requirement_registration_refuses_out_of_order_ids_and_reused_entry_ids():
    swapped = [
        {"requirement_id": _requirement_id("assessment-one", 1), "concept": "B"},
        {"requirement_id": _requirement_id("assessment-one", 0), "concept": "A"},
    ]
    with pytest.raises(InvalidInput) as order:
        register_model_requirements_state(
            empty_proficiency(),
            swapped,
            topic_id="topic-one",
            assessment_id="assessment-one",
            entry_ids=["8" * 32, "9" * 32],
            updated_at=NOW,
            expected_revision=0,
        )
    assert order.value.message == "Prerequisite requirement identity is invalid or out of order."

    existing = _state(_manual(1, "Python"))
    with pytest.raises(Conflict) as reused:
        register_model_requirements_state(
            existing,
            [{"requirement_id": _requirement_id("assessment-one", 0), "concept": "A"}],
            topic_id="topic-one",
            assessment_id="assessment-one",
            entry_ids=[f"{1:032x}"],
            updated_at=NOW,
            expected_revision=2,
        )
    assert reused.value.message == "Server-generated proficiency entry identity is already in use."


def test_discard_unpublished_pending_returns_same_revision_when_nothing_matches_and_validates_identity():
    state = _state(_model(1, "Probability", "comfortable"), revision=4)
    assert discard_unpublished_pending(state, topic_id="topic-one", assessment_id="assessment-one") == state
    with pytest.raises(InvalidInput):
        discard_unpublished_pending(state, topic_id="../topic", assessment_id="assessment-one")


def test_entries_saved_without_notes_are_projected_and_cleaned_as_empty_notes():
    manual = _manual(1, "Python", "refresher")
    pending = _model(2, "Probability")
    del manual["notes"], pending["notes"]
    state = _state(manual, pending)

    context = proficiency_context(state, topic_id="topic-one", active_assessment_id="assessment-one")
    cleaned = discard_unpublished_pending(state, topic_id="topic-one", assessment_id="assessment-one")

    assert context == "My proficiency (self-reported):\n- Python: refresher\n- Probability: pending"
    assert [entry["id"] for entry in cleaned["entries"]] == [f"{1:032x}"]


def test_proficiency_context_includes_manual_rows_and_only_the_exact_active_assessment():
    state = _state(
        _manual(1, "Python", "refresher", "Some practice"),
        _model(2, "Probability", "new", topic_id="topic-one", assessment_id="assessment-one"),
        _model(3, "Calculus", None, topic_id="topic-two", assessment_id="assessment-one"),
        _model(4, "Algebra", "comfortable", topic_id="topic-one", assessment_id="assessment-two"),
    )
    before = copy.deepcopy(state)

    assert proficiency_context(state) == "My proficiency (self-reported):\n- Python: refresher — Some practice"
    assert proficiency_context(state, topic_id="topic-one", active_assessment_id="assessment-one") == (
        "My proficiency (self-reported):\n- Python: refresher — Some practice\n- Probability: new"
    )
    assert proficiency_context(state, topic_id="topic-one") == proficiency_context(state)
    assert proficiency_context(empty_proficiency(), topic_id="topic-one", active_assessment_id="assessment-one") == ""
    assert state == before
