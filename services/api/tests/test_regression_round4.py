"""Round-4 audit regressions: existing contracts hold on previously untested boundaries."""

from __future__ import annotations

from fastapi.testclient import TestClient

from lab.web.app import create_app

MIB = 1024 * 1024


def _ready_cv(data: bytes, filename: str, parser: str):
    return {
        "canonical_text": "synthetic CV text\n",
        "native_document": {"text": "synthetic CV text\n"},
        "parser": parser,
        "parser_version": "synthetic-1",
        "diagnostics": {"status": "ready", "findings": []},
    }


def test_cv_upload_uses_configured_upload_limit_rather_than_generic_body_cap(tmp_path):
    client = TestClient(
        create_app(
            tmp_path / "Learning",
            tmp_path / "state/settings.json",
            profile_root=tmp_path / "Profile",
            profile_parser=_ready_cv,
            max_upload_bytes=4 * MIB,
        )
    )
    response = client.post(
        "/api/profile/cvs",
        files={"file": ("cv.pdf", b"%PDF-1.7\n" + b"x" * (3 * MIB), "application/pdf")},
        data={"original_name": "Large CV.pdf", "parser": "docling"},
    )
    assert response.status_code == 201, response.text
    assert response.json()["status"] == "ready"
