"""Shared CV HTTP lifecycle: upload validation, parser outcomes, reads, selection and corruption."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient

import lab.profile_parse as profile_parse
from lab.docling_pipeline import ParseArtifacts, ParserWarning
from lab.web.app import create_app

PDF = b"%PDF-1.7\nsynthetic CV\n%%EOF"
TEXT = "Synthetic Learner\nSkills: Python, statistics\n"
NATIVE = {"source": "synthetic docling", "texts": ["Synthetic Learner"]}
UNSAFE_NAME = "Choose a valid filename without folders, control characters or reserved symbols."
LONG_NAME = "Choose a shorter filename; it exceeds the operating system's filename length limit."
RESERVED_NAME = "Choose a filename that is not reserved by the operating system."
NOT_PDF = "Upload the CV as a PDF file."
BAD_HEADER = "File does not have a valid PDF header."
DUPLICATE = "A file with the same filename already exists. Choose a different name."
NOT_FOUND = "CV version not found."
NOT_PREVIEWABLE = "Only a successfully extracted, non-revoked CV can be previewed."
UNSELECTABLE = "Only an available, successfully extracted CV can be selected."
STALE = "Learner profile changed; reload it before saving this update."


class RecordingParser:
    """Profile parser fake with the production `(bytes, filename, parser) -> dict` interface."""

    def __init__(self, result=None, error: BaseException | None = None):
        self.calls: list[tuple[bytes, str, str]] = []
        self.result = result
        self.error = error

    def __call__(self, data: bytes, filename: str, parser: str):
        self.calls.append((data, filename, parser))
        if self.error is not None:
            raise self.error
        if self.result is not None:
            return self.result
        return {
            "canonical_text": TEXT,
            "native_document": NATIVE,
            "parser": parser,
            "parser_version": "synthetic-1",
            "diagnostics": {"status": "ready", "findings": []},
        }


def _client(tmp_path: Path, parser=None, **kwargs) -> TestClient:
    return TestClient(
        create_app(
            tmp_path / "Learning",
            tmp_path / "state/settings.json",
            profile_root=tmp_path / "Profile",
            profile_parser=parser,
            **kwargs,
        ),
        raise_server_exceptions=False,
    )


def _upload(client: TestClient, name: str | None = "Chosen CV.pdf", data: bytes = PDF, **form):
    fields = dict(form)
    if name is not None:
        fields["original_name"] = name
    return client.post("/api/profile/cvs", files={"file": ("upload.pdf", data, "application/pdf")}, data=fields)


def _profile_files(tmp_path: Path) -> dict[str, bytes]:
    root = tmp_path / "Profile"
    if not root.exists():
        return {}
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file() and path.name != ".profile.lock"
    }


# --- Upload ---------------------------------------------------------------------------------------


def test_upload_returns_complete_identity_hashes_and_profile_revision(tmp_path):
    parser = RecordingParser()
    client = _client(tmp_path, parser)

    response = _upload(client)

    assert response.status_code == 201
    cv = response.json()
    native_bytes = json.dumps(NATIVE, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()
    assert set(cv) == {
        "id",
        "original_name",
        "status",
        "revoked",
        "parser",
        "parser_version",
        "original_sha256",
        "extracted_sha256",
        "native_document_sha256",
        "extraction_diagnostics",
        "created_at",
        "revision",
    }
    assert (cv["original_name"], cv["status"], cv["revoked"], cv["revision"]) == ("Chosen CV.pdf", "ready", False, 1)
    assert (cv["parser"], cv["parser_version"]) == ("docling", "synthetic-1")
    assert cv["original_sha256"] == hashlib.sha256(PDF).hexdigest()
    assert cv["extracted_sha256"] == hashlib.sha256(TEXT.encode()).hexdigest()
    assert cv["native_document_sha256"] == hashlib.sha256(native_bytes).hexdigest()
    assert cv["extraction_diagnostics"] == {
        "status": "ready",
        "findings": [],
        "note": "No parser warnings; extraction fidelity remains unassessed.",
    }
    assert parser.calls == [(PDF, "Chosen CV.pdf", "docling")]

    profile = client.get("/api/profile").json()
    assert set(profile) == {"schema_version", "revision", "active_cv_id", "cvs"}
    assert (profile["schema_version"], profile["revision"], profile["active_cv_id"]) == (1, 1, None)
    assert profile["cvs"] == [{key: value for key, value in cv.items() if key != "revision"}]
    assert TEXT not in json.dumps(profile)
    assert str(tmp_path) not in json.dumps(profile)


@pytest.mark.parametrize("parser_name", ["docling", "markitdown", "anydoc"])
def test_selected_parser_is_forwarded_and_recorded(tmp_path, parser_name):
    parser = RecordingParser()
    response = _upload(_client(tmp_path, parser), parser=parser_name)

    assert response.status_code == 201
    assert response.json()["parser"] == parser_name
    assert parser.calls[0][2] == parser_name


def test_omitted_parser_defaults_to_docling_and_omitted_name_uses_upload_filename(tmp_path):
    parser = RecordingParser()
    client = _client(tmp_path, parser)

    response = client.post("/api/profile/cvs", files={"file": ("From Upload.PDF", PDF, "application/pdf")})

    assert response.status_code == 201
    assert response.json()["original_name"] == "From Upload.PDF"
    assert parser.calls == [(PDF, "From Upload.PDF", "docling")]
    assert (tmp_path / "Profile" / "CVs" / "From Upload.PDF").read_bytes() == PDF


@pytest.mark.parametrize(
    ("name", "detail"),
    [
        ("../Chosen CV.pdf", UNSAFE_NAME),
        ("folder/Chosen CV.pdf", UNSAFE_NAME),
        ("folder\\Chosen CV.pdf", UNSAFE_NAME),
        (" Chosen CV.pdf", UNSAFE_NAME),
        ("Chosen\nCV.pdf", UNSAFE_NAME),
        ("Chosen CV.pdf.", UNSAFE_NAME),
        ("CON.pdf", RESERVED_NAME),
        ("a" * 252 + ".pdf", LONG_NAME),
        ("😀" * 126 + ".pdf", LONG_NAME),
        ("Chosen CV.txt", NOT_PDF),
        ("Chosen CV.pdf.exe", NOT_PDF),
        ("pdf", NOT_PDF),
    ],
)
def test_unsafe_overlong_reserved_or_non_pdf_names_are_refused_before_parsing_or_writing(tmp_path, name, detail):
    parser = RecordingParser()
    response = _upload(_client(tmp_path, parser), name)

    assert response.status_code == 400
    assert response.json() == {"detail": detail}
    assert parser.calls == []
    assert _profile_files(tmp_path) == {}


def test_traversal_in_the_upload_filename_is_refused_when_no_name_is_supplied(tmp_path):
    parser = RecordingParser()
    client = _client(tmp_path, parser)

    response = client.post("/api/profile/cvs", files={"file": ("../escape.pdf", PDF, "application/pdf")})

    assert response.status_code == 400
    assert response.json() == {"detail": UNSAFE_NAME}
    assert parser.calls == []
    assert not (tmp_path / "escape.pdf").exists()


@pytest.mark.parametrize("data", [b"", b"%PDF", b" %PDF-1.7\n", b"PK\x03\x04 zip", b"%pdf-1.7\n"])
def test_bytes_without_a_pdf_header_are_refused_before_parsing_or_writing(tmp_path, data):
    parser = RecordingParser()
    response = _upload(_client(tmp_path, parser), data=data)

    assert response.status_code == 400
    assert response.json() == {"detail": BAD_HEADER}
    assert parser.calls == []
    assert _profile_files(tmp_path) == {}


def test_upload_limit_accepts_exactly_the_configured_bytes_and_refuses_one_more(tmp_path):
    parser = RecordingParser()
    client = _client(tmp_path, parser, max_upload_bytes=64)
    exact = b"%PDF-" + b"x" * 59
    over = b"%PDF-" + b"y" * 60

    accepted = _upload(client, "Exact.pdf", exact)
    refused = _upload(client, "Over.pdf", over)

    assert accepted.status_code == 201
    assert refused.status_code == 413
    assert refused.json() == {"detail": "CV exceeds the 64 byte upload limit."}
    assert [call[1] for call in parser.calls] == ["Exact.pdf"]
    assert not (tmp_path / "Profile" / "CVs" / "Over.pdf").exists()
    assert client.get("/api/profile").json()["revision"] == 1


@pytest.mark.parametrize(
    ("files", "form"),
    [
        (None, {"original_name": "Chosen CV.pdf"}),
        ({"file": ("upload.pdf", PDF, "application/pdf")}, {"parser": "pdfplumber"}),
        ({"file": ("upload.pdf", PDF, "application/pdf")}, {"parser": "Docling"}),
    ],
    ids=["missing-file", "unknown-parser", "parser-case"],
)
def test_malformed_multipart_requests_are_rejected_by_schema_without_parsing(tmp_path, files, form):
    parser = RecordingParser()
    response = _client(tmp_path, parser).post("/api/profile/cvs", files=files, data=form)

    assert response.status_code == 422
    assert parser.calls == []
    assert _profile_files(tmp_path) == {}


@pytest.mark.parametrize(
    ("existing", "candidate"),
    [
        ("Résumé.pdf", "Re\u0301sume\u0301.pdf"),
        ("Re\u0301sume\u0301.pdf", "RÉSUMÉ.PDF"),
        ("Chosen CV.pdf", "chosen cv.PDF"),
    ],
)
def test_unicode_and_case_equivalent_duplicates_are_refused_before_parsing_without_overwrite(
    tmp_path, existing, candidate
):
    parser = RecordingParser()
    client = _client(tmp_path, parser)
    assert _upload(client, existing).status_code == 201
    before = _profile_files(tmp_path)

    response = _upload(client, candidate, b"%PDF-1.7 replacement")

    assert response.status_code == 409
    assert response.json() == {"detail": DUPLICATE}
    assert len(parser.calls) == 1
    assert _profile_files(tmp_path) == before


def test_decomposed_unicode_name_is_preserved_exactly_in_record_listing_and_download(tmp_path):
    name = "Re\u0301sume\u0301 learner.pdf"
    client = _client(tmp_path, RecordingParser())

    cv = _upload(client, name).json()
    download = client.get(f"/api/profile/cvs/{cv['id']}/original")

    assert cv["original_name"] == name
    assert client.get("/api/profile").json()["cvs"][0]["original_name"] == name
    assert unquote(download.headers["content-disposition"].split("filename*=UTF-8''", 1)[1]) == name
    assert name in [path.name for path in (tmp_path / "Profile" / "CVs").iterdir()]


# --- Parser outcomes ------------------------------------------------------------------------------


def _ready(**overrides):
    return {
        "canonical_text": TEXT,
        "native_document": None,
        "parser": "docling",
        "parser_version": "synthetic-1",
        "diagnostics": {"status": "ready", "findings": []},
        **overrides,
    }


@pytest.mark.parametrize(
    ("make_parser", "diagnostics", "parser_version", "native"),
    [
        (
            lambda: RecordingParser(error=ValueError("synthetic unreadable PDF")),
            {"status": "error", "findings": ["synthetic unreadable PDF"]},
            "unknown",
            False,
        ),
        (
            lambda: RecordingParser(result=["not", "a", "mapping"]),
            {"status": "error", "findings": ["CV parser returned invalid data"]},
            "unknown",
            False,
        ),
        (
            lambda: RecordingParser(result=_ready(canonical_text=None)),
            {"status": "error", "findings": ["CV parser returned invalid data"]},
            "unknown",
            False,
        ),
        (
            lambda: RecordingParser(result=_ready(native_document="text")),
            {"status": "error", "findings": ["CV parser returned invalid data"]},
            "unknown",
            False,
        ),
        (
            lambda: RecordingParser(result=_ready(parser="markitdown")),
            {"status": "error", "findings": ["CV parser identity did not match the requested parser"]},
            "unknown",
            False,
        ),
        (
            lambda: RecordingParser(result=_ready(canonical_text=" \n", native_document=NATIVE)),
            {"status": "error", "findings": ["No CV text was extracted."]},
            "synthetic-1",
            True,
        ),
        (
            lambda: RecordingParser(
                result=_ready(native_document=NATIVE, diagnostics={"status": "error", "findings": ["partial_success"]})
            ),
            {"status": "error", "findings": ["partial_success"]},
            "synthetic-1",
            True,
        ),
    ],
    ids=["value-error", "non-mapping", "non-text", "bad-native", "parser-mismatch", "blank-text", "parser-warning"],
)
def test_expected_parser_failures_keep_the_original_as_an_unselectable_error_cv(
    tmp_path, make_parser, diagnostics, parser_version, native
):
    client = _client(tmp_path, make_parser())

    response = _upload(client, "Failed CV.pdf")

    assert response.status_code == 201
    cv = response.json()
    assert (cv["status"], cv["extracted_sha256"], cv["parser_version"], cv["revision"]) == (
        "error",
        None,
        parser_version,
        1,
    )
    assert cv["extraction_diagnostics"] == diagnostics
    assert (cv["native_document_sha256"] is not None) is native
    assert client.get(f"/api/profile/cvs/{cv['id']}/original").content == PDF
    text = client.get(f"/api/profile/cvs/{cv['id']}/text")
    assert (text.status_code, text.json()) == (409, {"detail": NOT_PREVIEWABLE})
    selected = client.post(f"/api/profile/cvs/{cv['id']}/select", json={"expected_revision": 1})
    assert (selected.status_code, selected.json()) == (409, {"detail": UNSELECTABLE})
    assert client.get("/api/profile").json()["active_cv_id"] is None
    assert not (tmp_path / "Profile" / "CVs" / ".records" / cv["id"] / "extracted.txt").exists()


@pytest.mark.parametrize("error", [TypeError("bug"), KeyError("bug"), AttributeError("bug"), RuntimeError("bug")])
def test_parser_programming_errors_fail_visibly_and_save_nothing(tmp_path, error):
    client = _client(tmp_path, RecordingParser(error=error))

    response = _upload(client)

    assert response.status_code == 500
    assert client.get("/api/profile").json() == {"schema_version": 1, "revision": 0, "active_cv_id": None, "cvs": []}
    assert not [name for name in _profile_files(tmp_path) if name.startswith("CVs/")]


def _docling_artifacts(warnings: list[ParserWarning]) -> ParseArtifacts:
    return ParseArtifacts(
        markdown=TEXT,
        docling=NATIVE,
        images=[],
        warnings=warnings,
        parser_version="docling-synthetic",
        document=None,
    )


def test_default_docling_composition_reports_parser_warnings_as_error_and_keeps_native(tmp_path, monkeypatch):
    calls = []

    def fake_docling(data, *, filename, artifacts_path=None):
        calls.append((data, filename))
        return _docling_artifacts([ParserWarning("partial_success", "Docling reported partial_success.")])

    monkeypatch.setattr(profile_parse, "parse_pdf_bytes", fake_docling)
    client = _client(tmp_path)

    cv = _upload(client).json()

    assert calls == [(PDF, "Chosen CV.pdf")]
    assert (cv["status"], cv["parser"], cv["parser_version"]) == ("error", "docling", "docling-synthetic")
    assert cv["extraction_diagnostics"] == {"status": "error", "findings": ["Docling reported partial_success."]}
    assert cv["native_document_sha256"] is not None


def test_default_docling_composition_without_warnings_is_ready_with_unassessed_fidelity(tmp_path, monkeypatch):
    monkeypatch.setattr(
        profile_parse,
        "parse_pdf_bytes",
        lambda data, *, filename, artifacts_path=None: _docling_artifacts([]),
    )
    client = _client(tmp_path)

    cv = _upload(client).json()
    preview = client.get(f"/api/profile/cvs/{cv['id']}/text").json()

    assert cv["status"] == "ready"
    assert cv["extraction_diagnostics"]["note"] == "No parser warnings; extraction fidelity remains unassessed."
    assert preview == {
        "id": cv["id"],
        "original_name": "Chosen CV.pdf",
        "parser": "docling",
        "parser_version": "docling-synthetic",
        "text": TEXT,
    }


@pytest.mark.parametrize(
    ("markdown", "status", "diagnostics"),
    [
        (
            "Fallback text\n",
            "ready",
            {
                "status": "ready",
                "findings": [],
                "note": "Extraction completed; fidelity was not independently assessed.",
            },
        ),
        (
            " \n",
            "error",
            {"status": "error", "findings": ["No complete CV text was extracted by the selected parser."]},
        ),
    ],
)
def test_default_fallback_parser_composition_uses_the_injected_parser_map(tmp_path, markdown, status, diagnostics):
    calls = []

    def converter(data: bytes, parser: str) -> str:
        calls.append((data, parser))
        return markdown

    client = _client(tmp_path, parser_map={"markitdown": converter})

    cv = _upload(client, parser="markitdown").json()

    assert calls == [(PDF, "markitdown")]
    assert (cv["status"], cv["parser"], cv["parser_version"]) == (status, "markitdown", "unknown")
    assert cv["extraction_diagnostics"] == diagnostics
    assert cv["native_document_sha256"] is None


# --- Reads, selection and revocation --------------------------------------------------------------


@pytest.fixture
def lifecycle(tmp_path):
    """Two ready CVs, one failed CV and one revoked CV at profile revision 5."""
    outcomes = iter(
        [
            _ready(),
            _ready(),
            _ready(diagnostics={"status": "error", "findings": ["synthetic"]}),
            _ready(),
        ]
    )
    client = _client(tmp_path, lambda data, name, parser: next(outcomes))
    ids = {name: _upload(client, f"{name}.pdf").json()["id"] for name in ("first", "second", "failed", "revoked")}
    assert client.post(f"/api/profile/cvs/{ids['revoked']}/revoke", json={"expected_revision": 4}).status_code == 200
    return client, ids


def test_text_and_original_status_for_ready_failed_and_revoked_cvs(lifecycle):
    client, ids = lifecycle

    ready_text = client.get(f"/api/profile/cvs/{ids['first']}/text")
    assert ready_text.status_code == 200
    assert ready_text.json() == {
        "id": ids["first"],
        "original_name": "first.pdf",
        "parser": "docling",
        "parser_version": "synthetic-1",
        "text": TEXT,
    }
    for name in ("failed", "revoked"):
        response = client.get(f"/api/profile/cvs/{ids[name]}/text")
        assert (response.status_code, response.json()) == (409, {"detail": NOT_PREVIEWABLE})
    for name in ("first", "failed", "revoked"):
        original = client.get(f"/api/profile/cvs/{ids[name]}/original")
        assert original.status_code == 200
        assert original.content == PDF
        assert original.headers["content-type"] == "application/pdf"


@pytest.mark.parametrize("cv_id", ["0" * 32, "NOT-HEX", "A" * 32, "a" * 31, "%2E%2E"])
def test_unknown_or_malformed_cv_ids_are_not_found_without_path_details(lifecycle, cv_id):
    client, _ids = lifecycle
    for suffix in ("text", "original"):
        response = client.get(f"/api/profile/cvs/{cv_id}/{suffix}")
        assert (response.status_code, response.json()) == (404, {"detail": NOT_FOUND})


def test_selection_and_revocation_each_bump_one_revision_and_track_the_active_cv(lifecycle):
    client, ids = lifecycle

    first = client.post(f"/api/profile/cvs/{ids['first']}/select", json={"expected_revision": 5}).json()
    second = client.post(f"/api/profile/cvs/{ids['second']}/select", json={"expected_revision": 6}).json()
    revoke_other = client.post(f"/api/profile/cvs/{ids['first']}/revoke", json={"expected_revision": 7}).json()
    revoke_active = client.post(f"/api/profile/cvs/{ids['second']}/revoke", json={"expected_revision": 8}).json()

    assert [(state["revision"], state["active_cv_id"]) for state in (first, second, revoke_other, revoke_active)] == [
        (6, ids["first"]),
        (7, ids["second"]),
        (8, ids["second"]),
        (9, None),
    ]
    assert {cv["original_name"]: cv["revoked"] for cv in revoke_active["cvs"]} == {
        "first.pdf": True,
        "second.pdf": True,
        "failed.pdf": False,
        "revoked.pdf": True,
    }
    assert client.get("/api/profile").json() == revoke_active


@pytest.mark.parametrize(
    ("target", "action", "body", "status", "detail"),
    [
        ("failed", "select", {"expected_revision": 5}, 409, UNSELECTABLE),
        ("revoked", "select", {"expected_revision": 5}, 409, UNSELECTABLE),
        (None, "select", {"expected_revision": 5}, 409, UNSELECTABLE),
        (None, "revoke", {"expected_revision": 5}, 409, "CV version is not registered."),
        ("first", "select", {"expected_revision": 4}, 409, STALE),
        ("first", "revoke", {"expected_revision": 6}, 409, STALE),
        ("first", "select", {"expected_revision": -1}, 422, None),
        ("first", "select", {}, 422, None),
        ("first", "revoke", {"expected_revision": 5, "force": True}, 422, None),
        ("first", "select", {"expected_revision": "five"}, 422, None),
    ],
)
def test_refused_selection_and_revocation_leave_the_profile_unchanged(
    tmp_path, lifecycle, target, action, body, status, detail
):
    client, ids = lifecycle
    cv_id = ids[target] if target else "0" * 32
    before = (tmp_path / "Profile" / "profile.json").read_bytes()

    response = client.post(f"/api/profile/cvs/{cv_id}/{action}", json=body)

    assert response.status_code == status
    if detail is not None:
        assert response.json() == {"detail": detail}
    assert (tmp_path / "Profile" / "profile.json").read_bytes() == before


# --- Corruption and legacy records ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("damage", "detail"),
    [
        (
            lambda root: (root / "profile.json").write_text("{", encoding="utf-8"),
            "Invalid saved data in profile.json; restore a backup before retrying.",
        ),
        (
            lambda root: (root / "profile.json").write_text('{"schema_version": 2}', encoding="utf-8"),
            "Unsupported or invalid learner profile; restore a compatible profile backup.",
        ),
        (
            lambda root: (root / "CVs" / "Chosen CV.pdf").write_bytes(b"%PDF-1.7 edited"),
            "A registered CV original failed its integrity check; restore a backup.",
        ),
    ],
    ids=["invalid-json", "unsupported-schema", "changed-original"],
)
def test_corrupt_profile_fails_every_cv_route_with_restore_guidance_and_no_writes(tmp_path, damage, detail):
    parser = RecordingParser()
    client = _client(tmp_path, parser)
    cv_id = _upload(client).json()["id"]
    damage(tmp_path / "Profile")
    before = _profile_files(tmp_path)

    responses = [
        client.get("/api/profile"),
        client.get(f"/api/profile/cvs/{cv_id}/text"),
        client.get(f"/api/profile/cvs/{cv_id}/original"),
        client.post(f"/api/profile/cvs/{cv_id}/select", json={"expected_revision": 1}),
        client.post(f"/api/profile/cvs/{cv_id}/revoke", json={"expected_revision": 1}),
        _upload(client, "Another CV.pdf"),
    ]

    assert [(response.status_code, response.json()) for response in responses] == [(500, {"detail": detail})] * 6
    assert len(parser.calls) == 1
    assert _profile_files(tmp_path) == before
    assert client.get("/api/profile/proficiency").status_code == 200


def test_legacy_cv_without_parser_metadata_lists_as_unknown_without_rewriting(tmp_path):
    client = _client(tmp_path, RecordingParser())
    cv_id = _upload(client).json()["id"]
    path = tmp_path / "Profile" / "profile.json"
    stored = json.loads(path.read_text(encoding="utf-8"))
    del stored["cvs"][0]["parser"], stored["cvs"][0]["parser_version"]
    path.write_text(json.dumps(stored), encoding="utf-8")
    before = path.read_bytes()

    listed = client.get("/api/profile").json()["cvs"][0]

    assert (listed["id"], listed["parser"], listed["parser_version"]) == (cv_id, "unknown", "unknown")
    assert path.read_bytes() == before
