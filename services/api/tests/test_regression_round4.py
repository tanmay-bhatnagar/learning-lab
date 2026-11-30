"""Round-4 audit regressions: existing contracts hold on previously untested boundaries."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from lab.web.app import create_app
from tests.fakes import UnavailableEmbedFakeModel
from tests.test_retrieval_api import fake_structured_parser

MIB = 1024 * 1024


def _indexed_topic(tmp_path):
    client = TestClient(
        create_app(
            tmp_path / "Learning",
            tmp_path / "state/settings.json",
            model_backend=UnavailableEmbedFakeModel(),
            structured_parser=fake_structured_parser,
        )
    )
    topic = client.post("/api/topics", json={"name": "Audit"}).json()["id"]
    record = client.post(
        f"/api/topics/{topic}/files",
        files={"file": ("paper.pdf", b"%PDF-1.7\nexample", "application/pdf")},
        data={"parser": "docling"},
    ).json()
    assert record["index_status"] == "ready"
    return client, topic, record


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


def test_retrieval_trace_for_selected_ready_file_fails_visibly_when_topic_index_is_missing(tmp_path):
    client, topic, record = _indexed_topic(tmp_path)
    (tmp_path / "Learning" / topic / "retrieval.sqlite").unlink()

    response = client.post(
        f"/api/topics/{topic}/retrieval/trace", json={"query": "calibration", "file_ids": [record["id"]]}
    )

    assert response.status_code == 409, response.text
    assert "retrieval.sqlite" in response.json()["detail"]


def test_parsed_route_reports_missing_structured_artifact_like_sibling_artifact_routes(tmp_path):
    client, topic, record = _indexed_topic(tmp_path)
    (tmp_path / "Learning" / topic / record["docling_name"]).unlink()
    (tmp_path / "Learning" / topic / record["markdown_name"]).unlink()

    parsed = client.get(f"/api/topics/{topic}/files/{record['id']}/parsed")
    markdown = client.get(f"/api/topics/{topic}/files/{record['id']}/markdown")

    assert markdown.status_code == 404
    assert parsed.status_code == 404, parsed.text
    assert parsed.json() == markdown.json()


@pytest.mark.parametrize("name", ["a" * 300 + ".pdf", "é" * 252 + ".pdf"])
def test_overlong_cv_filename_is_rejected_before_parsing(tmp_path, name):
    calls = []

    def parser(data, filename, parser_name):
        calls.append(filename)
        return _ready_cv(data, filename, parser_name)

    client = TestClient(
        create_app(
            tmp_path / "Learning",
            tmp_path / "state/settings.json",
            profile_root=tmp_path / "Profile",
            profile_parser=parser,
        ),
        raise_server_exceptions=False,
    )
    response = client.post(
        "/api/profile/cvs",
        files={"file": ("cv.pdf", b"%PDF-1.7\nsynthetic", "application/pdf")},
        data={"original_name": name, "parser": "docling"},
    )

    assert response.status_code == 400, response.text
    assert calls == []
    assert not list((tmp_path / "Profile").rglob("*.pdf"))


def test_longest_portable_cv_filename_still_uploads(tmp_path):
    name = "a" * 251 + ".pdf"
    client = TestClient(
        create_app(
            tmp_path / "Learning",
            tmp_path / "state/settings.json",
            profile_root=tmp_path / "Profile",
            profile_parser=_ready_cv,
        )
    )
    response = client.post(
        "/api/profile/cvs",
        files={"file": ("cv.pdf", b"%PDF-1.7\nsynthetic", "application/pdf")},
        data={"original_name": name, "parser": "docling"},
    )
    assert response.status_code == 201, response.text
    assert response.json()["original_name"] == name


@pytest.mark.parametrize("saved", ['{"context_limit": "bad"}', '{"retrieval_top_k": 0}', "[]"])
def test_schema_invalid_saved_settings_fail_as_corrupt_data_with_json_detail(tmp_path, saved):
    settings = tmp_path / "state/settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(saved, encoding="utf-8")
    client = TestClient(create_app(tmp_path / "Learning", settings), raise_server_exceptions=False)

    response = client.get("/api/settings")

    assert response.status_code == 500
    assert "settings.json" in response.json()["detail"]
