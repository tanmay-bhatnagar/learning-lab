"""Public topic and settings route contracts."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from lab.web.app import create_app


@pytest.fixture
def workspace(tmp_path):
    root = tmp_path.resolve() / "Learning"
    settings = tmp_path.resolve() / "state" / "settings.json"
    return (
        TestClient(
            create_app(
                root,
                settings,
                parser_map={"markitdown": lambda _data, _parser: "# Synthetic notes"},
            )
        ),
        root,
        settings,
    )


@pytest.mark.parametrize("method", ["put", "patch"])
def test_rename_preserves_learning_goal(workspace, method):
    client, _, _ = workspace
    topic = client.post("/api/topics", json={"name": "  Linear Algebra  "}).json()
    topic_id = topic["id"]
    assert topic["name"] == "Linear Algebra"
    assert client.put(f"/api/topics/{topic_id}/learning-goal", json={"learning_goal": "Vectors"}).status_code == 200

    response = getattr(client, method)(f"/api/topics/{topic_id}", json={"name": "  Matrix Methods  "})

    assert response.status_code == 200
    assert response.json()["name"] == "Matrix Methods"
    assert response.json()["learning_goal"] == "Vectors"


@pytest.mark.parametrize(
    "name",
    [
        "",
        "   ",
        "ba\x1fd",
        pytest.param("ba\x7fd", marks=pytest.mark.xfail(strict=True, reason="BUG: DEL is accepted by TopicInput")),
        "x" * 121,
    ],
)
def test_topic_name_refusals(workspace, name):
    client, _, _ = workspace
    assert client.post("/api/topics", json={"name": name}).status_code == 422


def test_topic_name_maximum_length_is_accepted(workspace):
    client, _, _ = workspace
    name = "x" * 120
    response = client.post("/api/topics", json={"name": name})
    assert response.status_code == 201
    assert response.json()["name"] == name


@pytest.mark.parametrize("goal", ["", "   ", "line one\n\tline two"])
def test_learning_goal_normalizes_blank_and_allows_newline_tab(workspace, goal):
    client, _, _ = workspace
    topic = client.post("/api/topics", json={"name": "Goal"}).json()["id"]
    response = client.put(f"/api/topics/{topic}/learning-goal", json={"learning_goal": goal})
    assert response.status_code == 200
    assert response.json() == {"learning_goal": goal.strip()}


@pytest.mark.parametrize(
    "goal",
    [
        "x" * 2000,
        "x" * 2001,
        "bad\x01",
        pytest.param(
            "bad\x7f", marks=pytest.mark.xfail(strict=True, reason="BUG: DEL is accepted by LearningGoalInput")
        ),
    ],
)
def test_learning_goal_bounds_and_control_validation(workspace, goal):
    client, _, _ = workspace
    topic = client.post("/api/topics", json={"name": "Goal"}).json()["id"]
    response = client.put(f"/api/topics/{topic}/learning-goal", json={"learning_goal": goal})
    assert response.status_code == (200 if len(goal) == 2000 else 422)


def test_archive_hides_topic_routes_and_preserves_files(workspace):
    client, root, _ = workspace
    topic = client.post("/api/topics", json={"name": "Archive"}).json()["id"]
    upload = client.post(
        f"/api/topics/{topic}/files",
        files={"file": ("notes.pdf", b"%PDF-1.7\nsynthetic", "application/pdf")},
        data={"parser": "markitdown"},
    ).json()
    original = (root / topic / upload["original_name"]).read_bytes()

    assert client.delete(f"/api/topics/{topic}").json() == {"id": topic, "archived": True}
    assert client.get(f"/api/topics/{topic}/files").status_code == 404
    assert client.patch(f"/api/topics/{topic}", json={"name": "Renamed"}).status_code == 404
    assert client.put(f"/api/topics/{topic}/learning-goal", json={"learning_goal": "Goal"}).status_code == 404
    assert (root / topic / upload["original_name"]).read_bytes() == original


def test_settings_defaults_do_not_create_file_then_put_fills_defaults(workspace):
    client, _, settings = workspace
    defaults = {
        "model": "",
        "context_limit": 32768,
        "parser": "docling",
        "embedding_model": "nomic-embed-text",
        "retrieval_top_k": 6,
    }
    assert client.get("/api/settings").json() == defaults
    assert not settings.exists()
    assert client.put("/api/settings", json={"model": "fake"}).json() == {**defaults, "model": "fake"}
    assert json.loads(settings.read_text()) == {**defaults, "model": "fake"}


@pytest.mark.parametrize(
    "field,value,status",
    [
        ("context_limit", 1023, 422),
        ("context_limit", 1024, 200),
        ("context_limit", 32768, 200),
        ("context_limit", 32769, 422),
        ("retrieval_top_k", 0, 422),
        ("retrieval_top_k", 1, 200),
        ("retrieval_top_k", 20, 200),
        ("retrieval_top_k", 21, 422),
        ("model", "m" * 200, 200),
        ("model", "m" * 201, 422),
    ],
)
def test_settings_field_boundaries(workspace, field, value, status):
    client, _, _ = workspace
    assert client.put("/api/settings", json={field: value}).status_code == status
