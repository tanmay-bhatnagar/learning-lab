"""Contract sweeps over every API operation, enumerated from the app's own OpenAPI schema.

A new route fails `test_every_operation_is_classified` until it is added to `ROUTES`, which forces it through the
unknown-topic, unsafe-identifier, malformed-body, oversize-body and browser-boundary sweeps below.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from typing import Any

import pytest

from tests.journeys import (
    CONTEXT_LIMIT,
    MODEL,
    ScriptedGateway,
    build_map,
    chat_body,
    create_topic,
    generation_body,
    ok,
    running,
    select_cv,
    synthetic_pdf,
    upload_cv,
    upload_pdf,
    workspace,
)

UUID = str(uuid.UUID(int=1))
SHA = "0" * 64
MIB = 1024 * 1024


@dataclass(frozen=True)
class Ref:
    """A body value taken from the seeded workspace, such as its current map or profile revision."""

    name: str


@dataclass(frozen=True)
class Route:
    """How to call one operation with a schema-valid request; `body` is JSON unless `upload` is set."""

    body: dict[str, Any] | None = None
    upload: bool = False
    query: dict[str, str] = field(default_factory=dict)


def _reprocess() -> dict[str, Any]:
    return {
        "request_id": UUID,
        "target_message_id": UUID,
        "path_id": UUID,
        "session_revision": SHA,
        "question": "q",
        "file_ids": [],
        "model": MODEL,
        "context_limit": CONTEXT_LIMIT,
        "extra_search": False,
    }


ROUTES: dict[tuple[str, str], Route] = {
    ("GET", "/api/health"): Route(),
    ("GET", "/api/settings"): Route(),
    ("PUT", "/api/settings"): Route({}),
    ("GET", "/api/models"): Route(),
    ("GET", "/api/profile"): Route(),
    ("POST", "/api/profile/cvs"): Route(upload=True),
    ("GET", "/api/profile/cvs/{cv_id}/text"): Route(),
    ("GET", "/api/profile/cvs/{cv_id}/original"): Route(),
    ("POST", "/api/profile/cvs/{cv_id}/select"): Route({"expected_revision": Ref("profile_revision")}),
    ("POST", "/api/profile/cvs/{cv_id}/revoke"): Route({"expected_revision": Ref("profile_revision")}),
    ("GET", "/api/profile/proficiency"): Route(),
    ("PUT", "/api/profile/proficiency"): Route({"expected_revision": 0}),
    ("POST", "/api/profile/proficiency/entries"): Route({"expected_revision": 0, "concept": "c", "comfort": "new"}),
    ("PATCH", "/api/profile/proficiency/entries/{entry_id}"): Route(
        {"expected_revision": Ref("proficiency_revision"), "notes": "n"}
    ),
    ("GET", "/api/topics/{topic}/conversations/{conversation_id}/learner-context"): Route(),
    ("PATCH", "/api/topics/{topic}/conversations/{conversation_id}/learner-context"): Route(
        {"expected_revision": 0, "include_cv": False}
    ),
    ("GET", "/api/topics/{topic}/progress"): Route(),
    ("PUT", "/api/topics/{topic}/progress"): Route({"expected_revision": 0, "progress": "p"}),
    ("POST", "/api/topics/{topic}/progress/draft"): Route(
        {
            "conversation_id": "default",
            "expected_revision": 0,
            "start_index": 0,
            "end_index": 1,
            "model": MODEL,
            "context_limit": CONTEXT_LIMIT,
            "think": None,
        }
    ),
    ("GET", "/api/topics/{topic}/files/{file_id}/prerequisites"): Route(),
    ("POST", "/api/topics/{topic}/files/{file_id}/map/sections/{section_id}/prerequisites"): Route(
        generation_body(Ref("revision"))
    ),
    ("POST", "/api/topics/{topic}/conversations/{conversation_id}/prerequisite-imports"): Route(
        {"file_id": "f", "assessment_id": "a", "revision": SHA, "section_id": "s", "expected_revision": 0}
    ),
    ("GET", "/api/topics"): Route(),
    ("POST", "/api/topics"): Route({"name": "Swept"}),
    ("GET", "/api/topics/{topic}"): Route(),
    ("PUT", "/api/topics/{topic}"): Route({"name": "Renamed"}),
    ("PATCH", "/api/topics/{topic}"): Route({"name": "Renamed"}),
    ("DELETE", "/api/topics/{topic}"): Route(),
    ("PUT", "/api/topics/{topic}/learning-goal"): Route({"learning_goal": "g"}),
    ("GET", "/api/topics/{topic}/files"): Route(),
    ("POST", "/api/topics/{topic}/files"): Route(upload=True),
    ("GET", "/api/topics/{topic}/files/{file_id}/markdown"): Route(),
    ("GET", "/api/topics/{topic}/files/{file_id}/original"): Route(),
    ("GET", "/api/topics/{topic}/files/{file_id}/parsed"): Route(),
    ("GET", "/api/topics/{topic}/files/{file_id}/chunks"): Route(),
    ("GET", "/api/topics/{topic}/files/{file_id}/assets/{asset_id}"): Route(),
    ("POST", "/api/topics/{topic}/retrieval/trace"): Route({"query": "q"}),
    ("GET", "/api/topics/{topic}/files/{file_id}/map"): Route(),
    ("POST", "/api/topics/{topic}/files/{file_id}/map"): Route(),
    ("GET", "/api/topics/{topic}/files/{file_id}/map/sections/{section_id}"): Route(),
    ("POST", "/api/topics/{topic}/files/{file_id}/map/sections/{section_id}/summary"): Route(
        generation_body(Ref("revision"))
    ),
    ("POST", "/api/topics/{topic}/conversations/{conversation_id}/summary-imports"): Route(
        {"file_id": "f", "revision": SHA, "section_id": "s", "summary_id": "x"}
    ),
    ("GET", "/api/topics/{topic}/messages"): Route(),
    ("GET", "/api/topics/{topic}/conversations/{conversation_id}/messages"): Route(),
    ("POST", "/api/topics/{topic}/chat"): Route(chat_body("hi")),
    ("POST", "/api/topics/{topic}/conversations/{conversation_id}/chat"): Route(chat_body("hi")),
    ("POST", "/api/topics/{topic}/reprocess"): Route(_reprocess()),
    ("POST", "/api/topics/{topic}/conversations/{conversation_id}/reprocess"): Route(_reprocess()),
    ("PUT", "/api/topics/{topic}/path"): Route({"path_id": UUID, "session_revision": SHA}),
    ("PUT", "/api/topics/{topic}/conversations/{conversation_id}/path"): Route(
        {"path_id": UUID, "session_revision": SHA}
    ),
    ("GET", "/api/topics/{topic}/query-traces"): Route(),
    ("GET", "/api/topics/{topic}/conversations"): Route(),
    ("POST", "/api/topics/{topic}/conversations"): Route({"title": "t"}),
    ("PATCH", "/api/topics/{topic}/conversations/{conversation_id}"): Route({"title": "t"}),
}

MISSING_ID_DEVIATIONS: dict[tuple[str, str, str], int] = {
    ("POST", "/api/profile/cvs/{cv_id}/select", "cv_id"): 409,
    ("POST", "/api/profile/cvs/{cv_id}/revoke", "cv_id"): 409,
    ("POST", "/api/topics/{topic}/files/{file_id}/map/sections/{section_id}/prerequisites", "section_id"): 400,
    ("POST", "/api/topics/{topic}/files/{file_id}/map/sections/{section_id}/summary", "section_id"): 400,
}
"""Reported taxonomy disagreements: these missing IDs are 404 on the matching read routes. Remove an entry once the
route returns 404; the sweep fails if a listed status changes or a new deviation appears."""

# Literal "." and ".." segments are collapsed by HTTP clients before sending; only encoded forms reach the server.
UNSAFE_SEGMENTS = [
    "%2e%2e",
    "%2e",
    "%2E%2E%2Fescape",
    "..%2F..%2Fescape",
    "%2Fetc%2Fpasswd",
    "UPPER",
    "a" * 81,
    ".hidden",
    "-leading",
    "nul%00byte",
    "space%20id",
    "%E2%80%AEevil",
    "topic.json",
    "back%5Cslash",
]
ESCAPE_CANARY = "ESCAPED-CANARY-7f3a"


def _operations(app) -> set[tuple[str, str]]:
    return {(method.upper(), path) for path, item in app.openapi()["paths"].items() for method in item}


def _fill(path: str, values: dict[str, str]) -> str:
    return re.sub(r"\{(\w+)\}", lambda match: values[match.group(1)], path)


def _resolve(body: dict[str, Any], ids: dict[str, Any]) -> dict[str, Any]:
    return {key: ids.get(value.name, SHA) if isinstance(value, Ref) else value for key, value in body.items()}


def _call(client, method: str, path: str, route: Route, *, upload: bytes | None = None, headers=None, ids=None):
    url = path + ("?" + "&".join(f"{k}={v}" for k, v in route.query.items()) if route.query else "")
    if route.upload:
        files = {"file": ("swept.pdf", upload if upload is not None else synthetic_pdf(), "application/pdf")}
        return client.request(method, url, files=files, data={"parser": "docling"}, headers=headers)
    if route.body is None:
        return client.request(method, url, headers=headers)
    return client.request(method, url, json=_resolve(route.body, ids or {}), headers=headers)


def _error_shape(response) -> str | None:
    """Return a description of the problem when an error response leaves the documented JSON `detail` shape."""
    if response.status_code >= 500 and response.status_code != 500:
        return f"unexpected {response.status_code}"
    try:
        payload = response.json()
    except ValueError:
        return f"non-JSON error body {response.text[:80]!r}"
    if not isinstance(payload, dict) or "detail" not in payload:
        return f"error body without detail: {payload!r}"
    detail = payload["detail"]
    if response.status_code == 422 and isinstance(detail, list):
        return None
    if not isinstance(detail, str) or not detail.strip():
        return f"detail is not a message: {detail!r}"
    if "Traceback" in detail or "/Users/" in detail or "/private/" in detail:
        return f"detail leaks internals: {detail!r}"
    return None


@pytest.fixture
def seeded(tmp_path):
    """A running app with one indexed file, built map, named conversation, CV and proficiency entry."""
    ws = workspace(tmp_path)
    (ws.base / "topic.json").write_text(f'{{"id": "..", "name": "{ESCAPE_CANARY}"}}', encoding="utf-8")
    (ws.base / "files.json").write_text(f'[{{"id": "x", "name": "{ESCAPE_CANARY}"}}]', encoding="utf-8")
    with running(ws, ScriptedGateway(), max_upload_bytes=4 * MIB) as client:
        topic = create_topic(client, "Sweep")
        file_id = upload_pdf(client, topic)["id"]
        outline = build_map(client, topic, file_id)
        conversation = ok(client.post(f"/api/topics/{topic}/conversations", json={"title": "Named"}))["id"]
        cv_id = upload_cv(client)["id"]
        select_cv(client, cv_id)
        entry = ok(
            client.post(
                "/api/profile/proficiency/entries", json={"expected_revision": 0, "concept": "c", "comfort": "new"}
            ),
            201,
        )
        ids = {
            "topic": topic,
            "file_id": file_id,
            "section_id": outline["sections"][0]["id"],
            "conversation_id": conversation,
            "cv_id": cv_id,
            "entry_id": entry["entries"][0]["id"],
            "asset_id": "missing-asset",
            "revision": outline["revision"],
            "profile_revision": ok(client.get("/api/profile"))["revision"],
            "proficiency_revision": entry["revision"],
        }
        yield client, ws, ids


def _outside_snapshot(ws) -> dict[str, bytes]:
    return {
        str(path.relative_to(ws.base)): path.read_bytes()
        for path in ws.base.rglob("*")
        if path.is_file() and path.parent == ws.base
    }


def test_every_operation_is_classified(seeded):
    client, _, _ = seeded
    operations = _operations(client.app)
    assert operations - set(ROUTES) == set(), "classify new routes in ROUTES so every sweep covers them"
    assert set(ROUTES) - operations == set(), "remove routes from ROUTES that the app no longer serves"


def test_unknown_topic_is_404_with_the_documented_detail_on_every_topic_route(seeded):
    client, ws, ids = seeded
    topics_before = sorted(path.name for path in ws.learning.iterdir())
    failures = []
    for (method, path), route in ROUTES.items():
        if "{topic}" not in path:
            continue
        response = _call(client, method, _fill(path, {**ids, "topic": "missing-topic"}), route)
        if response.status_code != 404 or response.json() != {"detail": "Topic not found."}:
            failures.append((method, path, response.status_code, response.text[:160]))
    assert not failures, "\n".join(map(repr, failures))
    assert sorted(path.name for path in ws.learning.iterdir()) == topics_before, "no route creates a missing topic"


def test_unsafe_identifiers_are_rejected_without_500_or_filesystem_escape(seeded):
    client, ws, ids = seeded
    outside_before = _outside_snapshot(ws)
    learning_before = sorted(path.name for path in ws.learning.iterdir())
    failures = []
    for (method, path), route in ROUTES.items():
        for parameter in re.findall(r"\{(\w+)\}", path):
            for segment in UNSAFE_SEGMENTS:
                response = _call(client, method, _fill(path, {**ids, parameter: segment}), route)
                problem = None
                if response.status_code < 400 or response.status_code >= 500 or response.status_code == 413:
                    problem = f"status {response.status_code}"
                elif ESCAPE_CANARY in response.text:
                    problem = "served data from outside the workspace root"
                else:
                    problem = _error_shape(response)
                if problem:
                    failures.append((method, path, parameter, segment, problem, response.text[:120]))
    assert not failures, "\n".join(map(repr, failures))
    assert _outside_snapshot(ws) == outside_before
    assert sorted(path.name for path in ws.learning.iterdir()) == learning_before


def test_missing_resource_identifiers_are_404_on_every_route(seeded):
    client, ws, ids = seeded
    saved_before = {str(path.relative_to(ws.base)): path.read_bytes() for path in ws.base.rglob("*.json")}
    failures = []
    for (method, path), route in ROUTES.items():
        for parameter in re.findall(r"\{(\w+)\}", path):
            if parameter == "topic":
                continue
            response = _call(client, method, _fill(path, {**ids, parameter: "missing-id"}), route, ids=ids)
            expected = MISSING_ID_DEVIATIONS.get((method, path, parameter), 404)
            if response.status_code != expected or _error_shape(response):
                failures.append((method, path, parameter, response.status_code, response.text[:160]))
    assert not failures, "\n".join(map(repr, failures))
    saved_after = {str(path.relative_to(ws.base)): path.read_bytes() for path in ws.base.rglob("*.json")}
    assert saved_after == saved_before, "requests for missing resources never change saved state"


@pytest.mark.parametrize(
    "payload",
    [b"{", b"not json", b'{"a": 1,}', b"\xff\xfe", b"[]", b"null", b'"text"', b"42"],
    ids=["truncated", "text", "trailing-comma", "bad-utf8", "array", "null", "string", "number"],
)
def test_malformed_json_bodies_are_422_json_errors_on_every_json_route(seeded, payload):
    client, ws, ids = seeded
    learning_before = {
        str(path.relative_to(ws.base)): path.read_bytes() for path in ws.learning.rglob("*.json") if path.is_file()
    }
    failures = []
    for (method, path), route in ROUTES.items():
        if route.body is None or route.upload:
            continue
        response = client.request(
            method, _fill(path, ids), content=payload, headers={"Content-Type": "application/json"}
        )
        problem = None if response.status_code == 422 else f"status {response.status_code}"
        problem = problem or _error_shape(response)
        if problem:
            failures.append((method, path, problem, response.text[:120]))
    assert not failures, "\n".join(map(repr, failures))
    after = {
        str(path.relative_to(ws.base)): path.read_bytes() for path in ws.learning.rglob("*.json") if path.is_file()
    }
    assert after == learning_before, "rejected bodies never change saved state"


def test_json_bodies_over_the_generic_cap_are_413_on_every_json_route(seeded):
    client, _, ids = seeded
    oversized = b'{"pad": "' + b"x" * (2 * MIB) + b'"}'
    failures = []
    for (method, path), route in ROUTES.items():
        if route.body is None or route.upload:
            continue
        response = client.request(
            method, _fill(path, ids), content=oversized, headers={"Content-Type": "application/json"}
        )
        if response.status_code != 413 or _error_shape(response):
            failures.append((method, path, response.status_code, response.text[:120]))
    assert not failures, "\n".join(map(repr, failures))


def test_upload_routes_accept_their_configured_limit_and_reject_beyond_it(seeded):
    client, _, ids = seeded
    upload_routes = [(method, path) for (method, path), route in ROUTES.items() if route.upload]
    assert len(upload_routes) == 2
    for index, (method, path) in enumerate(upload_routes):
        large = synthetic_pdf(f"large-{index}") + b"%" + b"x" * (3 * MIB)
        accepted = client.request(
            method,
            _fill(path, ids),
            files={"file": (f"large-{index}.pdf", large, "application/pdf")},
            data={"parser": "docling", "original_name": f"Large {index}.pdf"},
        )
        assert accepted.status_code == 201, (path, accepted.status_code, accepted.text[:200])
        rejected = _call(
            client, method, _fill(path, ids), ROUTES[(method, path)], upload=b"%PDF-1.7\n" + b"x" * 5 * MIB
        )
        assert rejected.status_code == 413, (path, rejected.status_code)
        assert _error_shape(rejected) is None


HOSTILE_FILENAMES = (
    "a" * 300 + ".pdf",
    "é" * 200 + ".pdf",
    "../escape.pdf",
    "dir/inner.pdf",
    "..\\escape.pdf",
    ".pdf",
    "x\x00.pdf",
    "CON.pdf",
    " .pdf",
    "\u202etxt.pdf",
)


def test_upload_routes_answer_hostile_filenames_without_500_or_escaping_their_folder(seeded):
    client, ws, ids = seeded
    outside = _outside_snapshot(ws)
    failures = []
    for method, path in [(method, path) for (method, path), route in ROUTES.items() if route.upload]:
        for name in HOSTILE_FILENAMES:
            data = synthetic_pdf("hostile") if path.endswith("/files") else b"%PDF-1.7\nhostile cv\n"
            response = client.request(method, _fill(path, ids), files={"file": (name, data, "application/pdf")})
            if response.status_code >= 500 or (response.status_code >= 400 and _error_shape(response)):
                failures.append((path, name[:20], response.status_code, response.text[:120]))
            elif response.status_code == 201:
                stored = response.json()["original_name"]
                if "/" in stored or "\\" in stored or stored in {".", ".."} or "\x00" in stored:
                    failures.append((path, name[:20], "unsafe stored name", stored))
    assert not failures, "\n".join(map(repr, failures))
    assert _outside_snapshot(ws) == outside
    assert not list(ws.base.rglob("escape.pdf")), "a traversal name never becomes a stored file"


def test_foreign_browser_origins_are_refused_on_every_route(seeded):
    client, _, ids = seeded
    failures = []
    for (method, path), route in ROUTES.items():
        response = _call(client, method, _fill(path, ids), route, headers={"Origin": "http://evil.example"})
        if response.status_code != 403 or response.json() != {"detail": "Browser origin is not allowed."}:
            failures.append((method, path, response.status_code))
    assert not failures, "\n".join(map(repr, failures))


def test_non_local_host_headers_are_refused(seeded):
    client, _, _ = seeded
    assert client.get("/api/health", headers={"Host": "evil.example"}).status_code == 400
    assert client.get("/api/health", headers={"Host": "localhost"}).status_code == 200
