"""Corruption sweep over every file a full journey persists.

`test_every_persisted_file_is_classified` fails when the app starts writing a new kind of file, so each new store is
forced into the sweep. Each case copies a finished journey workspace, damages one file, starts a fresh app and checks
that failures stay visible, JSON-shaped, scoped and non-destructive.
"""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.journeys import (
    ScriptedGateway,
    Workspace,
    chat_body,
    create_topic,
    generation_body,
    learner_views,
    ok,
    running,
    selection,
    stream,
    synthetic_pdf,
    upload_pdf,
    versions,
    workspace,
)
from tests.test_journey_learner import POLICY, Journey, run_learner_journey

GUIDANCE = re.compile(r"restore|rebuild|re-upload|repair|backup", re.IGNORECASE)
MESSAGES_WITHOUT_GUIDANCE = {
    "Saved Docling artifact must contain a JSON object.",
    "Saved prerequisites are unsupported or belong to a different topic or file.",
    "Saved topic progress is unsupported or malformed.",
    "Saved conversation learner-context preferences are unsupported or malformed.",
}
"""Reported: these CorruptData messages give no restore/rebuild guidance. Remove entries as messages gain it."""

JSON_KINDS = ("truncated", "wrong_type")
RAW_KINDS = ("truncated", "garbage")
OPAQUE_KINDS = ("garbage",)


@dataclass(frozen=True)
class Store:
    kinds: tuple[str, ...]
    visible: bool
    shared: bool = False


STORES: dict[str, Store] = {
    "Learning/{topic}/topic.json": Store(JSON_KINDS, visible=True),
    "Learning/{topic}/files.json": Store(JSON_KINDS, visible=True),
    "Learning/{topic}/conversations.json": Store(JSON_KINDS, visible=True),
    "Learning/{topic}/session.json": Store(JSON_KINDS, visible=True),
    "Learning/{topic}/conversation_{conversation}.json": Store(JSON_KINDS, visible=True),
    "Learning/{topic}/learner_context_{conversation}.json": Store(JSON_KINDS, visible=True),
    "Learning/{topic}/{file}.map.json": Store(JSON_KINDS, visible=True),
    "Learning/{topic}/{file}.prerequisites.json": Store(JSON_KINDS, visible=True),
    "Learning/{topic}/progress.json": Store(JSON_KINDS, visible=True),
    "Learning/{topic}/{original}.docling.json": Store(JSON_KINDS, visible=True),
    "Learning/{topic}/{original}.chunks.jsonl": Store(("truncated", "invalid"), visible=True),
    "Learning/{topic}/query_traces.sqlite": Store(RAW_KINDS, visible=True),
    "Learning/{topic}/retrieval.sqlite": Store(RAW_KINDS, visible=True),
    "Profile/profile.json": Store(JSON_KINDS, visible=True, shared=True),
    "Profile/proficiency.json": Store(JSON_KINDS, visible=True, shared=True),
    "Profile/CVs/.records/{cv}/extracted.txt": Store(RAW_KINDS, visible=True, shared=True),
    "Profile/CVs/.records/{cv}/native.json": Store(JSON_KINDS, visible=True, shared=True),
    "state/settings.json": Store(JSON_KINDS, visible=True, shared=True),
    "Learning/{topic}/progress.md": Store(OPAQUE_KINDS, visible=False),
    "Learning/{topic}/{original}.md": Store(OPAQUE_KINDS, visible=False),
    "Learning/{topic}/{original}.parse.json": Store(OPAQUE_KINDS, visible=False),
    "Learning/{topic}/{original}.pdf": Store(OPAQUE_KINDS, visible=False),
    "Learning/{topic}/conversation_{conversation}.json.v1.bak": Store(OPAQUE_KINDS, visible=False),
    "Learning/{topic}/conversation_{conversation}.json.v1.{sha}.bak": Store(OPAQUE_KINDS, visible=False),
    "Learning/{topic}/retrieval.sqlite-wal": Store(OPAQUE_KINDS, visible=False),
    "Learning/{topic}/retrieval.sqlite-shm": Store(OPAQUE_KINDS, visible=False),
    "Learning/{topic}/.topic-progress.lock": Store(OPAQUE_KINDS, visible=False),
    "Learning/{topic}/.conversation-profile.lock": Store(OPAQUE_KINDS, visible=False),
    "Learning/{topic}/.{file}.prerequisites.lock": Store(OPAQUE_KINDS, visible=False),
    "Learning/.learning-lab-workspace.lock": Store(OPAQUE_KINDS, visible=False, shared=True),
    "Profile/.profile.lock": Store(OPAQUE_KINDS, visible=False, shared=True),
    "Profile/CVs/{cv_name}": Store(OPAQUE_KINDS, visible=False, shared=True),
}

KNOWN_BUGS: dict[tuple[str, str], str] = {}


@dataclass(frozen=True)
class Template:
    ws: Workspace
    journey: Journey
    control: str
    names: dict[str, str]
    urls: tuple[str, ...]
    control_views: dict[str, tuple[int, object]]


@pytest.fixture(scope="module")
def template(tmp_path_factory) -> Template:
    ws = workspace(tmp_path_factory.mktemp("corruption-template"), POLICY)
    gateway = ScriptedGateway()
    with running(ws, gateway) as client:
        journey = run_learner_journey(client, gateway)
        control = create_topic(client, "Control")
        upload_pdf(client, control)
        ok(client.put("/api/settings", json={}))
        cv = ok(client.get("/api/profile"))["cvs"][0]
        files = ok(client.get(f"/api/topics/{journey.topic}/files"))["files"][0]
        urls = tuple(learner_views(client, journey.topic))
        control_views = learner_views(client, control)
    names = {
        journey.topic: "{topic}",
        journey.file_id: "{file}",
        journey.named: "{conversation}",
        cv["id"]: "{cv}",
        files["original_name"][:-4]: "{original}",
    }
    return Template(ws, journey, control, {**names, cv["original_name"]: "{cv_name}"}, urls, control_views)


def _normalize(relative: str, template: Template) -> str:
    for value, placeholder in sorted(template.names.items(), key=lambda item: -len(item[0])):
        relative = relative.replace(value, placeholder)
    return re.sub(r"\.v1\.[0-9a-f]{64}\.bak$", ".v1.{sha}.bak", relative)


def _persisted(template: Template) -> dict[str, Path]:
    found: dict[str, Path] = {}
    for path in sorted(template.ws.base.rglob("*")):
        relative = str(path.relative_to(template.ws.base))
        if not path.is_file() or path == template.ws.policy or relative.startswith(f"Learning/{template.control}/"):
            continue
        found.setdefault(_normalize(relative, template), path)
    return found


def _corrupt(data: bytes, kind: str) -> bytes:
    if kind == "truncated":
        return data[: len(data) // 2]
    if kind == "invalid":
        return b'{"unterminated": '
    if kind == "garbage":
        return b"\x00\xffnot a valid record\xfe" * 8
    return b"[]" if isinstance(json.loads(data), dict) else b"{}"


def _problem(response) -> str | None:
    if response.status_code < 500:
        return None
    try:
        payload = response.json()
    except ValueError:
        return f"plain-text {response.status_code}: {response.text[:80]!r}"
    detail = payload.get("detail") if isinstance(payload, dict) else None
    if response.status_code != 500 or not isinstance(detail, str):
        return f"undocumented error shape {response.status_code}: {payload!r}"
    if "Traceback" in detail or "/Users/" in detail or "/private/" in detail:
        return f"detail leaks internals: {detail!r}"
    if not GUIDANCE.search(detail) and detail not in MESSAGES_WITHOUT_GUIDANCE:
        return f"no restore guidance: {detail!r}"
    return None


def _probes(client, journey: Journey) -> dict[str, object]:
    """Exercise write and model paths that GET views do not read, such as the retrieval index and uploads."""
    topic, file_id = journey.topic, journey.file_id
    results: dict[str, object] = {
        "retrieval": client.post(
            f"/api/topics/{topic}/retrieval/trace", json={"query": "calibration", "file_ids": [file_id]}
        )
    }
    view = client.get(f"/api/topics/{topic}/conversations/default/messages?include_versions=true")
    chosen = selection(view.json()) if view.status_code == 200 else {}
    results["chat"] = client.post(f"/api/topics/{topic}/chat", json=chat_body("Again?", file_ids=[file_id], **chosen))
    current = client.get(f"/api/topics/{topic}/files/{file_id}/map")
    revision = current.json()["map"]["revision"] if current.status_code == 200 and current.json()["map"] else "0" * 64
    results["summary"] = client.post(
        f"/api/topics/{topic}/files/{file_id}/map/sections/{journey.section_id}/summary",
        json=generation_body(revision),
    )
    progress = client.get(f"/api/topics/{topic}/progress")
    expected = progress.json()["revision"] if progress.status_code == 200 else 0
    results["progress"] = client.put(
        f"/api/topics/{topic}/progress", json={"expected_revision": expected, "progress": "Edited after damage."}
    )
    results["upload"] = client.post(
        f"/api/topics/{topic}/files",
        files={"file": ("probe.pdf", synthetic_pdf("probe"), "application/pdf")},
        data={"parser": "docling"},
    )
    return results


def _cases():
    for key, store in STORES.items():
        for kind in store.kinds:
            marks = (
                [pytest.mark.xfail(strict=True, reason=KNOWN_BUGS[(key, kind)])] if (key, kind) in KNOWN_BUGS else []
            )
            yield pytest.param(key, kind, id=f"{key.split('/')[-1]}-{kind}", marks=marks)


def test_every_persisted_file_is_classified(template):
    persisted = set(_persisted(template))
    assert persisted - set(STORES) == set(), "classify new persisted files in STORES so the sweep covers them"
    assert set(STORES) - persisted == set(), "the journey no longer writes these classified files"


@pytest.mark.parametrize(("key", "kind"), list(_cases()))
def test_damaged_store_fails_visibly_scoped_and_without_overwrite(template, tmp_path, key, kind):
    store = STORES[key]
    case = Workspace((tmp_path / "case").resolve())
    shutil.copytree(template.ws.base, case.base)
    target = case.base / _persisted(template)[key].relative_to(template.ws.base)
    damaged = _corrupt(target.read_bytes(), kind)
    target.write_bytes(damaged)
    journey = template.journey

    with running(case, ScriptedGateway()) as client:
        views = {url: client.get(url) for url in template.urls}
        if store.visible:
            assert target.read_bytes() == damaged, "reads must preserve damaged data for restore"
        control = learner_views(client, template.control)
        probes = _probes(client, journey)
        assert client.get("/api/health").status_code == 200

    responses = {**views, **{f"probe:{name}": response for name, response in probes.items()}}
    problems = {name: problem for name, response in responses.items() if (problem := _problem(response))}
    assert problems == {}
    if store.visible:
        failed = sorted(name for name, response in responses.items() if response.status_code >= 500)
        assert failed, f"damaging {key} ({kind}) must fail visibly, never read as empty or valid state"

    shared_urls = {"/api/topics", "/api/profile", "/api/profile/proficiency", "/api/settings"}
    for url, (status, body) in control.items():
        if (store.shared or key.endswith("topic.json")) and (url in shared_urls or url.endswith("/prerequisites")):
            continue
        assert (status, body) == template.control_views[url], f"damaging {key} must not affect another topic's {url}"


def test_changed_original_or_native_artifact_marks_the_map_stale_until_rebuilt(template, tmp_path):
    for damaged in ("pdf", "docling"):
        case = Workspace((tmp_path / damaged).resolve())
        shutil.copytree(template.ws.base, case.base)
        journey = template.journey
        key = "Learning/{topic}/{original}.pdf" if damaged == "pdf" else "Learning/{topic}/{original}.docling.json"
        target = case.base / _persisted(template)[key].relative_to(template.ws.base)
        if damaged == "pdf":
            target.write_bytes(target.read_bytes() + b"\n% externally appended\n")
        else:
            document = json.loads(target.read_bytes())
            document["texts"][1]["text"] = "The calibration constant is exactly 43."
            document["texts"][1]["orig"] = document["texts"][1]["text"]
            target.write_text(json.dumps(document), encoding="utf-8")
        base = f"/api/topics/{journey.topic}/files/{journey.file_id}/map"
        with running(case, ScriptedGateway()) as client:
            stale = ok(client.get(base))
            assert stale["status"] == "stale", damaged
            assert stale["map"]["revision"] == journey.revision
            status, events = stream(
                client, f"{base}/sections/{journey.section_id}/summary", generation_body(journey.revision)
            )
            assert status == 409 and "detail" in events[0], (damaged, events)
            previous = ok(client.get(f"{base}/sections/{journey.section_id}"))["section"]["last_summary"]
            assert previous["id"] == journey.summary_id, "stale maps keep earlier summaries visible"
            rebuilt = ok(client.post(base))
            assert rebuilt["status"] == "ready" and rebuilt["map"]["revision"] != journey.revision
            import_replay = client.post(
                f"/api/topics/{journey.topic}/conversations/default/summary-imports",
                json={
                    "file_id": journey.file_id,
                    "revision": journey.revision,
                    "section_id": journey.section_id,
                    "summary_id": journey.summary_id,
                    **selection(versions(client, journey.topic)),
                },
            )
            assert ok(import_replay)["imported"] is False, "exact import replays succeed after a rebuild"


@pytest.mark.parametrize("artifact", ["retrieval.sqlite", "native"])
def test_deleted_required_artifact_is_reported_without_recreation(template, tmp_path, artifact):
    case = Workspace((tmp_path / "deleted").resolve())
    shutil.copytree(template.ws.base, case.base)
    journey = template.journey
    key = (
        "Learning/{topic}/retrieval.sqlite"
        if artifact == "retrieval.sqlite"
        else "Learning/{topic}/{original}.docling.json"
    )
    target = case.base / _persisted(template)[key].relative_to(template.ws.base)
    target.unlink()
    gateway = ScriptedGateway()
    with running(case, gateway) as client:
        if artifact == "retrieval.sqlite":
            response = client.post(
                f"/api/topics/{journey.topic}/retrieval/trace",
                json={"query": "calibration", "file_ids": [journey.file_id]},
            )
            assert response.status_code == 409
            assert response.json() == {
                "detail": "Indexed evidence is unavailable for paper.pdf: the topic retrieval index is missing. "
                "Restore retrieval.sqlite or re-upload the selected files."
            }
        else:
            response = client.get(f"/api/topics/{journey.topic}/files/{journey.file_id}/parsed")
            assert response.status_code == 404
            assert response.json() == {"detail": "File not found."}
        assert not target.exists(), "a read must not recreate a missing artifact"
        assert gateway.requests == []
        assert learner_views(client, template.control) == template.control_views
