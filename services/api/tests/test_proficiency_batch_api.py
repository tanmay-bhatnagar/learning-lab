"""My proficiency HTTP contract: batch/manual validation, boundaries, capacity and corruption."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from lab.web.app import create_app

STALE = "Learner profile changed; reload it before saving this update."
CONCEPT_RULE = "Concept must contain 1–160 printable characters."
NOTES_RULE = "Proficiency notes must be at most 240 printable characters."
COMFORT_CHOICES = "Choose Comfortable, Needs a refresher, New to me, or Not sure."
DUPLICATE = "This concept is already in My proficiency."
CAPACITY = "My proficiency supports up to 500 entries."
MODEL_TEXT = "Model-proposed requirement text and source identity cannot be edited."
MANUAL_ID = f"{1:032x}"
OTHER_ID = f"{2:032x}"
MODEL_ID = f"{3:032x}"
SEEDED_AT = "2026-11-30T00:00:00+00:00"


def _manual(entry_id: str, concept: str, comfort: str = "new", notes: str = "") -> dict:
    return {
        "id": entry_id,
        "concept": concept,
        "comfort": comfort,
        "notes": notes,
        "source_kind": "user_manual",
        "updated_at": SEEDED_AT,
    }


def _model(entry_id: str, concept: str, comfort: str | None = None, notes: str = "") -> dict:
    return {
        "id": entry_id,
        "concept": concept,
        "comfort": comfort,
        "notes": notes,
        "source_kind": "model_requirement",
        "topic_id": "topic-one",
        "assessment_id": "assessment-one",
        "requirement_id": "req-" + "0" * 24,
        "updated_at": SEEDED_AT,
    }


def _seed(tmp_path: Path, entries: list[dict], revision: int = 3) -> Path:
    path = tmp_path / "Profile" / "proficiency.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"schema_version": 1, "revision": revision, "entries": entries}), encoding="utf-8")
    return path


def _client(tmp_path: Path) -> TestClient:
    return TestClient(
        create_app(tmp_path / "Learning", tmp_path / "state/settings.json", profile_root=tmp_path / "Profile")
    )


@pytest.fixture
def seeded(tmp_path):
    path = _seed(
        tmp_path,
        [
            _manual(MANUAL_ID, "Python", "refresher", "Original note"),
            _manual(OTHER_ID, "Statistics"),
            _model(MODEL_ID, "Probability", "comfortable", "Model row note"),
        ],
    )
    return _client(tmp_path), path


def _put(client: TestClient, additions=(), updates=(), expected_revision: int = 3, **extra):
    body = {"expected_revision": expected_revision, "additions": list(additions), "updates": list(updates), **extra}
    return client.put("/api/profile/proficiency", json=body)


def _addition(concept: str = "Regression", comfort="new", notes: str = "", **extra) -> dict:
    return {"concept": concept, "comfort": comfort, "notes": notes, **extra}


def test_initial_proficiency_read_returns_version_one_default_without_creating_the_file(tmp_path):
    client = _client(tmp_path)

    response = client.get("/api/profile/proficiency")

    assert response.json() == {"schema_version": 1, "revision": 0, "entries": []}
    assert not (tmp_path / "Profile" / "proficiency.json").exists()


def test_actual_api_save_accepts_unchanged_legacy_control_values_from_editor(tmp_path):
    manual_id = MANUAL_ID
    legacy_concept = "Legacy\x7f concept"
    legacy_note = "Legacy\x85 note"
    path = _seed(tmp_path, [_manual(manual_id, legacy_concept, notes=legacy_note)])
    client = _client(tmp_path)

    loaded = client.get("/api/profile/proficiency")
    assert loaded.status_code == 200
    [entry] = loaded.json()["entries"]
    response = _put(
        client,
        updates=[{"id": entry["id"], "concept": entry["concept"], "notes": entry["notes"], "comfort": "comfortable"}],
    )

    assert response.status_code == 200
    [saved] = response.json()["entries"]
    assert saved["concept"] == legacy_concept
    assert saved["notes"] == legacy_note
    assert json.loads(path.read_text(encoding="utf-8"))["entries"][0]["concept"] == legacy_concept


@pytest.mark.parametrize(
    ("request_kwargs", "status", "detail"),
    [
        ({"additions": [_addition("x" * 161)]}, 400, CONCEPT_RULE),
        ({"additions": [_addition("   ")]}, 400, CONCEPT_RULE),
        ({"additions": [_addition("line\nbreak")]}, 400, CONCEPT_RULE),
        ({"additions": [_addition(notes="n" * 241)]}, 400, NOTES_RULE),
        ({"additions": [_addition(notes="bell\x07")]}, 400, NOTES_RULE),
        ({"additions": [_addition(" python ")]}, 409, DUPLICATE),
        ({"additions": [_addition("Bayes"), _addition("BAYES")]}, 409, DUPLICATE),
        ({"additions": [_addition()], "expected_revision": 2}, 409, STALE),
        ({"additions": [_addition()], "expected_revision": 4}, 409, STALE),
        ({"updates": [{"id": "0" * 32, "comfort": "new"}]}, 404, "Proficiency entry not found."),
        (
            {"updates": [{"id": MANUAL_ID, "comfort": "new"}, {"id": MANUAL_ID, "notes": "again"}]},
            400,
            "Each proficiency entry can be updated only once per save.",
        ),
        ({"updates": [{"id": MANUAL_ID}]}, 400, "A proficiency update has unsupported or empty fields."),
        ({"updates": [{"id": MANUAL_ID, "comfort": None}]}, 400, COMFORT_CHOICES),
        ({"updates": [{"id": MANUAL_ID, "concept": None}]}, 400, "Concept must be text."),
        ({"updates": [{"id": MANUAL_ID, "concept": "statistics"}]}, 409, DUPLICATE),
        ({"updates": [{"id": MODEL_ID, "concept": "Renamed"}]}, 400, MODEL_TEXT),
        ({"updates": [{"id": MODEL_ID, "notes": "n" * 241}]}, 400, NOTES_RULE),
        ({"updates": [{"id": MODEL_ID, "notes": None}]}, 400, "Proficiency notes must be text."),
        (
            {"additions": [_addition("Valid one")], "updates": [{"id": "0" * 32, "comfort": "new"}]},
            404,
            "Proficiency entry not found.",
        ),
        (
            {
                "additions": [_addition("Valid one")],
                "updates": [{"id": MANUAL_ID, "comfort": "comfortable"}, {"id": MODEL_ID, "concept": "Edited"}],
            },
            400,
            MODEL_TEXT,
        ),
    ],
)
def test_invalid_batches_are_refused_with_exact_detail_and_leave_the_file_byte_identical(
    seeded, request_kwargs, status, detail
):
    client, path = seeded
    before = path.read_bytes()

    response = _put(client, **request_kwargs)

    assert (response.status_code, response.json()) == (status, {"detail": detail})
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    "request_kwargs",
    [
        {"additions": [_addition(comfort=None)]},
        {"additions": [_addition(comfort="pending")]},
        {"additions": [_addition(source_kind="model_requirement")]},
        {"additions": [_addition(topic_id="topic-one", assessment_id="a", requirement_id="r")]},
        {"additions": [{"comfort": "new"}]},
        {"additions": [_addition()], "source_kind": "model_requirement"},
        {"additions": [_addition()] * 501},
        {"updates": [{"id": MODEL_ID, "comfort": "pending"}]},
        {"updates": [{"id": MODEL_ID, "comfort": "new", "source_kind": "user_manual"}]},
        {"updates": [{"comfort": "new"}]},
        {"additions": [_addition()], "expected_revision": -1},
    ],
    ids=[
        "null-addition-comfort",
        "unknown-comfort",
        "claims-model-provenance",
        "claims-assessment-identity",
        "missing-concept",
        "top-level-extra",
        "too-many-additions",
        "unknown-update-comfort",
        "update-extra",
        "update-without-id",
        "negative-revision",
    ],
)
def test_schema_invalid_batches_are_rejected_before_storage(seeded, request_kwargs):
    client, path = seeded
    before = path.read_bytes()

    response = _put(client, **request_kwargs)

    assert response.status_code == 422
    assert path.read_bytes() == before


def test_missing_expected_revision_is_a_schema_error(seeded):
    client, path = seeded
    before = path.read_bytes()
    response = client.put("/api/profile/proficiency", json={"additions": [_addition()]})
    assert response.status_code == 422
    assert path.read_bytes() == before


def test_valid_mixed_batch_writes_one_revision_with_one_timestamp_and_survives_reload(seeded, tmp_path):
    client, path = seeded

    response = _put(
        client,
        additions=[_addition("  Linear algebra ", "unsure", " Matrices\n\tand vectors ")],
        updates=[{"id": MANUAL_ID, "comfort": "comfortable"}, {"id": MODEL_ID, "comfort": None}],
    )

    assert response.status_code == 200
    saved = response.json()
    assert saved["revision"] == 4
    assert [(entry["concept"], entry["comfort"], entry["notes"]) for entry in saved["entries"]] == [
        ("Python", "comfortable", "Original note"),
        ("Statistics", "new", ""),
        ("Probability", None, "Model row note"),
        ("Linear algebra", "unsure", "Matrices\n\tand vectors"),
    ]
    changed = [saved["entries"][index]["updated_at"] for index in (0, 2, 3)]
    assert len(set(changed)) == 1 and changed[0] != SEEDED_AT
    assert saved["entries"][1]["updated_at"] == SEEDED_AT
    assert saved["entries"][3]["source_kind"] == "user_manual"
    assert not {"topic_id", "assessment_id", "requirement_id"} & set(saved["entries"][3])
    assert json.loads(path.read_text(encoding="utf-8")) == saved
    assert _client(tmp_path).get("/api/profile/proficiency").json() == saved


def test_model_row_notes_only_update_keeps_the_learner_answer(seeded):
    client, _path = seeded

    saved = _put(client, updates=[{"id": MODEL_ID, "notes": "Only the note changes"}]).json()

    model = next(entry for entry in saved["entries"] if entry["id"] == MODEL_ID)
    assert (model["comfort"], model["notes"], model["concept"]) == (
        "comfortable",
        "Only the note changes",
        "Probability",
    )


def test_manual_row_partial_batch_update_keeps_unmentioned_fields(seeded):
    client, _path = seeded

    saved = _put(client, updates=[{"id": MANUAL_ID, "notes": "New note only"}]).json()

    manual = saved["entries"][0]
    assert (manual["concept"], manual["comfort"], manual["notes"]) == ("Python", "refresher", "New note only")


def test_text_limits_accept_exact_boundaries_after_trimming(seeded):
    client, _path = seeded

    saved = _put(client, additions=[_addition("  " + "c" * 160 + "  ", notes=" " + "n" * 240 + "\n")]).json()

    assert (saved["entries"][-1]["concept"], saved["entries"][-1]["notes"]) == ("c" * 160, "n" * 240)


def test_capacity_accepts_the_500th_entry_and_refuses_the_next_without_writing(tmp_path):
    path = _seed(tmp_path, [_manual(f"{index:032x}", f"Concept {index}") for index in range(1, 500)], revision=8)
    client = _client(tmp_path)
    two = [_addition("Five hundredth"), _addition("Overflow")]

    refused_pair = _put(client, additions=two, expected_revision=8)
    assert (refused_pair.status_code, refused_pair.json()) == (400, {"detail": CAPACITY})
    filled = _put(client, additions=two[:1], expected_revision=8)
    assert filled.status_code == 200
    assert len(filled.json()["entries"]) == 500
    full_bytes = path.read_bytes()
    for response in (
        _put(client, additions=[_addition("Overflow")], expected_revision=9),
        client.post(
            "/api/profile/proficiency/entries",
            json={"expected_revision": 9, "concept": "Overflow", "comfort": "new"},
        ),
    ):
        assert (response.status_code, response.json()) == (400, {"detail": CAPACITY})
    assert path.read_bytes() == full_bytes


def test_answering_rows_at_full_capacity_remains_possible(tmp_path):
    entries = [_manual(f"{index:032x}", f"Concept {index}") for index in range(1, 500)]
    _seed(tmp_path, [*entries, _model(f"{999:032x}", "Pending at capacity")], revision=2)
    client = _client(tmp_path)

    saved = _put(client, updates=[{"id": f"{999:032x}", "comfort": "new"}], expected_revision=2)

    assert saved.status_code == 200
    assert saved.json()["entries"][-1]["comfort"] == "new"


# --- Manual single-entry compatibility routes -----------------------------------------------------


def test_manual_post_defaults_notes_and_patch_changes_only_supplied_fields(tmp_path):
    client = _client(tmp_path)

    created = client.post(
        "/api/profile/proficiency/entries",
        json={"expected_revision": 0, "concept": " Calculus ", "comfort": "new"},
    )
    entry = created.json()["entries"][0]
    patched = client.patch(
        f"/api/profile/proficiency/entries/{entry['id']}",
        json={"expected_revision": 1, "notes": "Derivatives first"},
    )

    assert created.status_code == 201
    assert (entry["concept"], entry["comfort"], entry["notes"]) == ("Calculus", "new", "")
    assert patched.status_code == 200
    updated = patched.json()["entries"][0]
    assert (updated["concept"], updated["comfort"], updated["notes"], patched.json()["revision"]) == (
        "Calculus",
        "new",
        "Derivatives first",
        2,
    )


@pytest.mark.parametrize(
    ("body", "status", "detail"),
    [
        ({"expected_revision": 3, "concept": "c" * 161, "comfort": "new"}, 400, CONCEPT_RULE),
        ({"expected_revision": 3, "concept": "Chemistry", "comfort": "new", "notes": "n" * 241}, 400, NOTES_RULE),
        ({"expected_revision": 3, "concept": "PYTHON", "comfort": "new"}, 409, DUPLICATE),
        ({"expected_revision": 2, "concept": "Chemistry", "comfort": "new"}, 409, STALE),
        ({"expected_revision": 3, "concept": "Chemistry"}, 422, None),
        ({"expected_revision": 3, "concept": "Chemistry", "comfort": None}, 422, None),
        ({"expected_revision": 3, "concept": "Chemistry", "comfort": "new", "source_kind": "user_manual"}, 422, None),
        ({"concept": "Chemistry", "comfort": "new"}, 422, None),
    ],
)
def test_manual_post_refusals_leave_the_file_byte_identical(seeded, body, status, detail):
    client, path = seeded
    before = path.read_bytes()

    response = client.post("/api/profile/proficiency/entries", json=body)

    assert response.status_code == status
    if detail is not None:
        assert response.json() == {"detail": detail}
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    ("entry_id", "body", "status", "detail"),
    [
        (MANUAL_ID, {"expected_revision": 3}, 400, "Update at least one concept, proficiency or note field."),
        (MANUAL_ID, {"expected_revision": 3, "comfort": None}, 400, COMFORT_CHOICES),
        (MANUAL_ID, {"expected_revision": 3, "concept": None}, 400, "Concept must be text."),
        (MANUAL_ID, {"expected_revision": 3, "concept": " "}, 400, CONCEPT_RULE),
        (MANUAL_ID, {"expected_revision": 3, "concept": "STATISTICS"}, 409, DUPLICATE),
        (MANUAL_ID, {"expected_revision": 2, "comfort": "new"}, 409, STALE),
        (MODEL_ID, {"expected_revision": 3, "comfort": "new"}, 404, "Manual proficiency entry not found."),
        ("0" * 32, {"expected_revision": 3, "comfort": "new"}, 404, "Manual proficiency entry not found."),
        (MANUAL_ID, {"expected_revision": 3, "comfort": "pending"}, 422, None),
        (MANUAL_ID, {"expected_revision": 3, "comfort": "new", "source_kind": "model_requirement"}, 422, None),
    ],
)
def test_manual_patch_refusals_leave_the_file_byte_identical(seeded, entry_id, body, status, detail):
    client, path = seeded
    before = path.read_bytes()

    response = client.patch(f"/api/profile/proficiency/entries/{entry_id}", json=body)

    assert response.status_code == status
    if detail is not None:
        assert response.json() == {"detail": detail}
    assert path.read_bytes() == before


# --- Corruption -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("contents", "detail"),
    [
        ("{", "Invalid saved data in proficiency.json; restore a backup before retrying."),
        ('{"schema_version": 2}', "Unsupported or invalid My proficiency data; restore a compatible backup."),
        (
            json.dumps({"schema_version": 1, "revision": 1, "entries": [_manual(MANUAL_ID, " Python ")]}),
            "Proficiency entry is not in canonical form; restore a compatible backup.",
        ),
        (
            json.dumps(
                {"schema_version": 1, "revision": 1, "entries": [_manual(MANUAL_ID, "A"), _manual(OTHER_ID, "a")]}
            ),
            "Duplicate manual proficiency concept; restore a compatible backup.",
        ),
    ],
    ids=["invalid-json", "unsupported-schema", "non-canonical", "duplicate-label"],
)
def test_corrupt_proficiency_fails_every_route_with_detail_and_never_rewrites(tmp_path, contents, detail):
    path = tmp_path / "Profile" / "proficiency.json"
    path.parent.mkdir(parents=True)
    path.write_text(contents, encoding="utf-8")
    client = _client(tmp_path)

    responses = [
        client.get("/api/profile/proficiency"),
        _put(client, additions=[_addition()], expected_revision=1),
        client.post(
            "/api/profile/proficiency/entries", json={"expected_revision": 1, "concept": "A", "comfort": "new"}
        ),
        client.patch(f"/api/profile/proficiency/entries/{MANUAL_ID}", json={"expected_revision": 1, "comfort": "new"}),
    ]

    assert [(response.status_code, response.json()) for response in responses] == [(500, {"detail": detail})] * 4
    assert path.read_text(encoding="utf-8") == contents
    assert client.get("/api/profile").status_code == 200


def test_legacy_rows_without_notes_remain_readable_and_answerable(tmp_path):
    manual = _manual(MANUAL_ID, "Python")
    pending = _model(MODEL_ID, "Probability")
    del manual["notes"], pending["notes"]
    _seed(tmp_path, [manual, pending], revision=1)
    client = _client(tmp_path)

    listed = client.get("/api/profile/proficiency")
    answered = _put(client, updates=[{"id": MODEL_ID, "comfort": "refresher"}], expected_revision=1)

    assert listed.status_code == 200
    assert answered.status_code == 200
    assert [(entry["comfort"], entry["notes"]) for entry in answered.json()["entries"]] == [
        ("new", ""),
        ("refresher", ""),
    ]
