"""ProfileStore boundary: integrity checks, refusal without writes and exact on-disk names."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime

import pytest

from lab.errors import Conflict, CorruptData, InvalidInput, NotFound
from lab.profile_store import ProfileStore
from lab.storage import write_json

READY = {"status": "ready", "findings": []}


@pytest.fixture
def store(tmp_path):
    return ProfileStore(tmp_path / "Profile")


def _register(store: ProfileStore, name: str = "CV.pdf", text: str = "Synthetic CV text\n", **kwargs) -> dict:
    return store.register_cv(name, f"%PDF-1.7 {name}".encode(), text, dict(READY), **kwargs)


def _select(store: ProfileStore, cv_id: str) -> dict:
    return store.select_cv(cv_id, store.read_profile()["revision"])


def _files(store: ProfileStore) -> dict[str, bytes]:
    if not store.root.exists():
        return {}
    return {
        str(path.relative_to(store.root)): path.read_bytes()
        for path in sorted(store.root.rglob("*"))
        if path.is_file() and path.name != ".profile.lock"
    }


def _profile_reads(store: ProfileStore, cv_id: str):
    return [
        store.read_profile,
        lambda: store.check_filename_available("Another.pdf"),
        lambda: _register(store, "Another.pdf"),
        lambda: store.read_extracted_text(cv_id),
        store.read_active_cv_text,
        lambda: store.read_original(cv_id),
        lambda: store.read_native_document(cv_id),
        lambda: store.select_cv(cv_id, 2),
        lambda: store.revoke_cv(cv_id, 2),
    ]


def _assert_every_profile_operation_refuses(store: ProfileStore, cv_id: str, message: str) -> None:
    before = _files(store)
    for operation in _profile_reads(store, cv_id):
        with pytest.raises(CorruptData) as error:
            operation()
        assert error.value.message == message
    assert _files(store) == before


def test_invalid_profile_json_blocks_every_profile_operation_without_writing(store):
    cv = _register(store)
    store.profile_path.write_text("{not json", encoding="utf-8")

    _assert_every_profile_operation_refuses(
        store, cv["id"], "Invalid saved data in profile.json; restore a backup before retrying."
    )


@pytest.mark.parametrize(
    ("damage", "message"),
    [
        (lambda root, cv_id: (root / "CVs" / "CV.pdf").unlink(), "A registered CV original is missing"),
        (
            lambda root, cv_id: (root / "CVs" / "CV.pdf").write_bytes(b"%PDF-1.7 replaced"),
            "A registered CV original failed its integrity check",
        ),
        (
            lambda root, cv_id: (root / "CVs" / ".records" / cv_id / "extracted.txt").unlink(),
            "A registered CV extraction is missing",
        ),
        (
            lambda root, cv_id: (root / "CVs" / ".records" / cv_id / "extracted.txt").write_text("partial"),
            "A registered CV extraction failed its integrity check",
        ),
        (
            lambda root, cv_id: (root / "CVs" / ".records" / cv_id / "native.json").unlink(),
            "A registered CV parser artifact is missing",
        ),
        (
            lambda root, cv_id: (root / "CVs" / ".records" / cv_id / "native.json").write_text("{}"),
            "A registered CV parser artifact failed its integrity check",
        ),
    ],
    ids=["original-missing", "original-changed", "text-missing", "text-changed", "native-missing", "native-changed"],
)
def test_damaged_cv_artifacts_block_every_profile_operation_without_writing(store, damage, message):
    cv = _register(store, native_document={"source": "synthetic"})
    _select(store, cv["id"])
    damage(store.root, cv["id"])

    before = _files(store)
    for operation in _profile_reads(store, cv["id"]):
        with pytest.raises(CorruptData) as error:
            operation()
        assert error.value.message.startswith(message)
    assert _files(store) == before


def test_extraction_with_matching_hash_but_invalid_utf8_is_corrupt(store):
    cv = _register(store)
    invalid = b"\xff\xfe not utf-8"
    (store.cv_root / ".records" / cv["id"] / "extracted.txt").write_bytes(invalid)
    profile = json.loads(store.profile_path.read_text(encoding="utf-8"))
    profile["cvs"][0]["extracted_sha256"] = hashlib.sha256(invalid).hexdigest()
    store.profile_path.write_text(json.dumps(profile), encoding="utf-8")

    with pytest.raises(CorruptData) as error:
        store.read_profile()
    assert error.value.message == "A registered CV extraction is not valid UTF-8; restore a backup."


def test_registration_records_exact_hashes_layout_and_one_revision_per_cv(store):
    text = "Résumé\n  exact spacing\n"
    native = {"b": [1, 2], "a": "é"}
    first = _register(store, "First.pdf", text, parser="docling", parser_version="synthetic-1", native_document=native)
    failed = store.register_cv("Failed.pdf", b"%PDF-1.7 failed", "", {"status": "error", "findings": ["no text"]})

    profile = store.read_profile()
    native_bytes = json.dumps(native, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()
    assert profile["revision"] == 2
    assert profile["active_cv_id"] is None
    assert [cv["id"] for cv in profile["cvs"]] == [first["id"], failed["id"]]
    assert first["original_sha256"] == hashlib.sha256(b"%PDF-1.7 First.pdf").hexdigest()
    assert first["extracted_sha256"] == hashlib.sha256(text.encode()).hexdigest()
    assert first["native_document_sha256"] == hashlib.sha256(native_bytes).hexdigest()
    assert (first["parser"], first["parser_version"], first["status"], first["revoked"]) == (
        "docling",
        "synthetic-1",
        "ready",
        False,
    )
    assert datetime.fromisoformat(first["created_at"]).tzinfo is not None
    assert (failed["status"], failed["extracted_sha256"], failed["parser"]) == ("error", None, "unknown")
    assert failed["extraction_diagnostics"] == {"status": "error", "findings": ["no text"]}
    assert set(_files(store)) == {
        "profile.json",
        "CVs/First.pdf",
        "CVs/Failed.pdf",
        f"CVs/.records/{first['id']}/extracted.txt",
        f"CVs/.records/{first['id']}/native.json",
    }
    assert store.read_native_document(first["id"]) == native
    assert store.read_native_document(failed["id"]) is None


def test_failed_extraction_keeps_native_artifact_but_no_extracted_text(store):
    cv = store.register_cv(
        "Warned.pdf",
        b"%PDF-1.7 warned",
        "Text that must not become eligible",
        {"status": "error", "findings": ["partial_success"]},
        parser="docling",
        native_document={"source": "synthetic"},
    )

    assert cv["status"] == "error"
    assert cv["extracted_sha256"] is None
    assert not (store.cv_root / ".records" / cv["id"] / "extracted.txt").exists()
    assert store.read_native_document(cv["id"]) == {"source": "synthetic"}
    with pytest.raises(Conflict) as error:
        store.read_extracted_text(cv["id"])
    assert error.value.message == "Only a successfully extracted, non-revoked CV can be previewed."


def test_ready_diagnostics_with_blank_text_are_saved_as_error_with_a_finding(store):
    cv = store.register_cv("Blank.pdf", b"%PDF-1.7 blank", "\n \t", {"status": "ready", "findings": ["kept"]})

    assert cv["status"] == "error"
    assert cv["extraction_diagnostics"] == {
        "status": "error",
        "findings": ["kept", "No extracted CV text is available."],
    }


@pytest.mark.parametrize(
    ("arguments", "keywords", "message"),
    [
        (("CV.pdf", b"", "text", READY), {}, "The uploaded CV must contain non-empty original bytes."),
        (("CV.pdf", "not bytes", "text", READY), {}, "The uploaded CV must contain non-empty original bytes."),
        (("CV.pdf", b"%PDF", None, READY), {}, "CV extraction data is invalid."),
        (("CV.pdf", b"%PDF", "text", ["ready"]), {}, "CV extraction data is invalid."),
        (("CV.pdf", b"%PDF", "text", READY), {"parser": ""}, "CV extraction data is invalid."),
        (("CV.pdf", b"%PDF", "text", READY), {"parser_version": None}, "CV extraction data is invalid."),
        (
            ("CV.pdf", b"%PDF", "text", {"status": "ready", "extra": {1, 2}}),
            {},
            "CV parser artifacts must contain JSON-compatible values.",
        ),
        (
            ("CV.pdf", b"%PDF", "text", READY),
            {"native_document": {"bytes": b"raw"}},
            "CV parser artifacts must contain JSON-compatible values.",
        ),
        (("../CV.pdf", b"%PDF", "text", READY), {}, None),
    ],
)
def test_invalid_registration_inputs_are_refused_before_any_write(store, arguments, keywords, message):
    with pytest.raises(InvalidInput) as error:
        store.register_cv(*arguments, **keywords)
    if message is not None:
        assert error.value.message == message
    assert _files(store) == {}


@pytest.mark.parametrize(
    "filename",
    ["😀" * 125 + "a.pdf", "e\u0301" * 125 + "a.pdf", "é" * 251 + ".pdf", "a" * 251 + ".pdf"],
    ids=["astral", "nfd", "nfc-multibyte", "ascii"],
)
def test_longest_accepted_names_are_stored_and_listed_exactly_on_the_real_filesystem(store, filename):
    cv = _register(store, filename)

    assert cv["original_name"] == filename
    assert filename in os.listdir(store.cv_root)
    assert store.read_original(cv["id"]) == f"%PDF-1.7 {filename}".encode()
    assert store.read_profile()["cvs"][0]["original_name"] == filename


@pytest.mark.parametrize(
    ("existing", "candidate"),
    [
        ("Résumé.pdf", "re\u0301sume\u0301.PDF"),
        ("Re\u0301sume\u0301.pdf", "RÉSUMÉ.pdf"),
        ("CV.pdf", "cv.PDF"),
        ("STRASSE.pdf", "straße.pdf"),
        ("FF.pdf", "\ufb00.pdf"),
    ],
)
def test_equivalent_name_of_a_registered_cv_is_refused_and_the_original_is_kept(store, existing, candidate):
    _register(store, existing)
    before = _files(store)

    with pytest.raises(Conflict) as check:
        store.check_filename_available(candidate)
    with pytest.raises(Conflict) as register:
        store.register_cv(candidate, b"%PDF-1.7 replacement", "other", dict(READY))

    assert check.value.message == register.value.message
    assert register.value.message == "A file with the same filename already exists. Choose a different name."
    assert _files(store) == before


def test_unregistered_original_on_disk_blocks_an_equivalent_name(store):
    store.cv_root.mkdir(parents=True)
    (store.cv_root / "Manual Copy.pdf").write_bytes(b"user file")

    with pytest.raises(Conflict):
        store.check_filename_available("manual copy.PDF")
    with pytest.raises(Conflict):
        _register(store, "MANUAL COPY.pdf")
    assert (store.cv_root / "Manual Copy.pdf").read_bytes() == b"user file"
    assert not store.profile_path.exists()


def test_unrelated_invalid_names_in_cv_folder_do_not_block_registration(store):
    store.cv_root.mkdir(parents=True)
    (store.cv_root / "colon:name.pdf").write_bytes(b"ignored")
    (store.cv_root / " spaced.pdf").write_bytes(b"ignored")

    store.check_filename_available("Fresh.pdf")
    assert _register(store, "Fresh.pdf")["status"] == "ready"


def test_active_text_requires_an_available_selection(store):
    with pytest.raises(Conflict) as none_selected:
        store.read_active_cv_text()
    cv = _register(store, text="Exact active text\n")
    _select(store, cv["id"])

    assert none_selected.value.message == "Select an available CV before using its extracted text."
    assert store.read_active_cv_text() == "Exact active text\n"
    store.revoke_cv(cv["id"], store.read_profile()["revision"])
    with pytest.raises(Conflict) as revoked:
        store.read_active_cv_text()
    assert revoked.value.message == "Select an available CV before using its extracted text."


def test_unknown_cv_versions_are_not_found_for_reads(store):
    _register(store)
    for operation in (store.read_extracted_text, store.read_original, store.read_native_document):
        with pytest.raises(NotFound) as error:
            operation("0" * 32)
        assert error.value.message == "CV version not found."


def test_revocation_keeps_original_and_extraction_files_and_original_remains_readable(store):
    cv = _register(store, native_document={"source": "synthetic"})
    _select(store, cv["id"])
    files_before = _files(store)

    revoked = store.revoke_cv(cv["id"], store.read_profile()["revision"])

    assert revoked["cvs"][0]["revoked"] is True
    assert {name: data for name, data in _files(store).items() if name != "profile.json"} == {
        name: data for name, data in files_before.items() if name != "profile.json"
    }
    assert store.read_original(cv["id"]) == f"%PDF-1.7 {cv['original_name']}".encode()
    with pytest.raises(Conflict):
        store.read_extracted_text(cv["id"])


def test_refused_select_and_revoke_leave_profile_bytes_unchanged(store):
    ready = _register(store, "Ready.pdf")
    failed = store.register_cv("Failed.pdf", b"%PDF-1.7 failed", "", {"status": "error", "findings": []})
    before = store.profile_path.read_bytes()

    for operation in (
        lambda: store.select_cv(ready["id"], 1),
        lambda: store.select_cv(failed["id"], 2),
        lambda: store.select_cv("0" * 32, 2),
        lambda: store.revoke_cv(ready["id"], 1),
        lambda: store.revoke_cv("0" * 32, 2),
    ):
        with pytest.raises(Conflict):
            operation()
    assert store.profile_path.read_bytes() == before


def test_reading_a_legacy_profile_never_rewrites_it(store):
    _register(store)
    legacy = json.loads(store.profile_path.read_text(encoding="utf-8"))
    del legacy["cvs"][0]["parser"], legacy["cvs"][0]["parser_version"]
    store.profile_path.write_text(json.dumps(legacy), encoding="utf-8")
    before = store.profile_path.read_bytes()

    profile = store.read_profile()

    assert (profile["cvs"][0]["parser"], profile["cvs"][0]["parser_version"]) == ("unknown", "unknown")
    assert store.profile_path.read_bytes() == before


# --- My proficiency persistence -------------------------------------------------------------------


def test_invalid_proficiency_json_blocks_reads_and_writes_without_changing_bytes(store):
    store.root.mkdir(parents=True)
    store.proficiency_path.write_text("[", encoding="utf-8")
    message = "Invalid saved data in proficiency.json; restore a backup before retrying."

    for operation in (
        store.read_proficiency,
        lambda: store.add_proficiency(concept="A", comfort="new", notes="", expected_revision=0),
        lambda: store.update_proficiency("0" * 32, updates={"comfort": "new"}, expected_revision=0),
        lambda: store.save_proficiency_batch(additions=[], updates=[], expected_revision=0),
        lambda: store.discard_unpublished_pending(topic_id="topic-one", assessment_id="assessment-one"),
    ):
        with pytest.raises(CorruptData) as error:
            operation()
        assert error.value.message == message
    assert store.proficiency_path.read_text(encoding="utf-8") == "["


def test_proficiency_and_cv_profile_corruption_are_independent(store):
    _register(store)
    store.add_proficiency(concept="Python", comfort="new", notes="", expected_revision=0)
    profile_bytes = store.profile_path.read_bytes()
    store.profile_path.write_text("{", encoding="utf-8")

    added = store.add_proficiency(concept="Statistics", comfort="unsure", notes="", expected_revision=1)
    assert [entry["concept"] for entry in added["entries"]] == ["Python", "Statistics"]

    store.profile_path.write_bytes(profile_bytes)
    write_json(store.proficiency_path, {"schema_version": 7})
    assert store.read_profile()["cvs"][0]["original_name"] == "CV.pdf"
    with pytest.raises(CorruptData):
        store.read_proficiency()


def test_empty_or_refused_batches_never_create_or_change_the_proficiency_file(store):
    assert store.save_proficiency_batch(additions=[], updates=[], expected_revision=0)["revision"] == 0
    assert not store.proficiency_path.exists()
    with pytest.raises(InvalidInput):
        store.save_proficiency_batch(
            additions=[{"concept": "A", "comfort": "new", "notes": "n" * 241}], updates=[], expected_revision=0
        )
    assert not store.proficiency_path.exists()

    store.add_proficiency(concept="Python", comfort="new", notes="", expected_revision=0)
    before = store.proficiency_path.read_bytes()
    with pytest.raises(NotFound):
        store.save_proficiency_batch(
            additions=[{"concept": "B", "comfort": "new", "notes": ""}],
            updates=[{"id": "0" * 32, "comfort": "new"}],
            expected_revision=1,
        )
    assert store.proficiency_path.read_bytes() == before


def test_store_assigns_distinct_server_identities_and_aware_timestamps(store):
    saved = store.save_proficiency_batch(
        additions=[
            {"concept": "A", "comfort": "new", "notes": ""},
            {"concept": "B", "comfort": "unsure", "notes": ""},
        ],
        updates=[],
        expected_revision=0,
    )
    added = store.add_proficiency(concept="C", comfort="refresher", notes="", expected_revision=1)

    ids = [entry["id"] for entry in added["entries"]]
    assert len(set(ids)) == 3
    assert all(len(entry_id) == 32 for entry_id in ids)
    assert all(datetime.fromisoformat(entry["updated_at"]).tzinfo is not None for entry in added["entries"])
    assert saved["entries"][0]["updated_at"] == saved["entries"][1]["updated_at"]
    assert json.loads(store.proficiency_path.read_text(encoding="utf-8")) == added
