"""Which sources each opt-in generation sees, in what order, and under which labels."""

from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from tests.evidence_search_support import (
    IndexRetriever,
    ScriptedGateway,
    build_app,
    chat,
    chunk_id,
    create_topic,
    decision,
    events,
    final,
    saved_messages,
    search_action,
    traces,
    upload,
)

_HEADER = re.compile(r"\[(E\d+)\] Indexed source: ([^;]+); pages (\d+)\.")
TEXTS = {
    "paper.pdf": ["Paper first passage.", "Paper second passage.", "Paper third passage."],
    "appendix.pdf": ["Appendix first passage.", "Appendix second passage.", "Appendix third passage."],
}


def _headers(call) -> list[tuple[str, str, int]]:
    """Source headers in label order (prompt placement order is a separate concern)."""
    text = "\n".join(message["content"] for message in call.messages if isinstance(message.get("content"), str))
    found = [(label, name, int(page)) for label, name, page in _HEADER.findall(text)]
    assert len({label for label, _name, _page in found}) == len(found)
    return sorted(found, key=lambda header: int(header[0][1:]))


def _run(tmp_path, *, top_k: int, initial: list[tuple[str, int]], lookup: list[tuple[str, int]]):
    gateway = ScriptedGateway([decision(search_action())], [final("Balanced answer.")])
    client = TestClient(build_app(tmp_path, gateway, texts_by_filename=TEXTS))
    topic = create_topic(client)
    records = {"paper": upload(client, topic, "paper.pdf"), "appendix": upload(client, topic, "appendix.pdf")}
    settings = client.get("/api/settings").json()
    assert client.put("/api/settings", json={**settings, "retrieval_top_k": top_k}).is_success

    def ids(specs):
        return [chunk_id(records[name], index) for name, index in specs]

    client.app.state.deps.retriever = IndexRetriever([(ids(initial), "hybrid", None), (ids(lookup), "hybrid", None)])
    response = chat(client, topic, [records["paper"]["id"], records["appendix"]["id"]])
    assert events(response)[-1]["type"] == "done", response.text
    return client, topic, gateway, ids


@pytest.mark.parametrize(
    ("top_k", "final_order"),
    [
        (1, [("appendix", 0)]),
        (2, [("appendix", 0), ("paper", 0)]),
        (3, [("appendix", 0), ("paper", 0), ("appendix", 1)]),
        (4, [("appendix", 0), ("paper", 0), ("appendix", 1), ("paper", 1)]),
        (6, [("appendix", 0), ("paper", 0), ("appendix", 1), ("paper", 1), ("appendix", 2), ("paper", 2)]),
    ],
)
def test_final_prompt_alternates_novel_and_initial_sources_within_top_k(tmp_path, top_k, final_order):
    initial = [("paper", 0), ("paper", 1), ("paper", 2)][:top_k]
    lookup = [("paper", 0), ("appendix", 0), ("appendix", 1), ("appendix", 2)]
    client, topic, gateway, ids = _run(tmp_path, top_k=top_k, initial=initial, lookup=lookup)

    names = {"paper": "paper.pdf", "appendix": "appendix.pdf"}
    assert _headers(gateway.calls[0]) == [
        (f"E{position}", names[name], index + 1) for position, (name, index) in enumerate(initial, start=1)
    ]
    assert _headers(gateway.calls[1]) == [
        (f"E{position}", names[name], index + 1) for position, (name, index) in enumerate(final_order, start=1)
    ]

    [assistant] = [message for message in saved_messages(client, topic) if message["role"] == "assistant"]
    citations = assistant["retrieval"]["citations"]
    assert sorted((citation["chunk_id"], citation["source_label"]) for citation in citations) == sorted(
        (chunk, f"E{position}") for position, chunk in enumerate(ids(final_order), start=1)
    )
    metadata = assistant["retrieval"]["evidence_search"]
    novel = ids(lookup[1:])
    assert sorted(metadata["initial_chunk_ids"]) == sorted(ids(initial))
    assert sorted(metadata["returned_chunk_ids"]) == sorted(ids(lookup))
    assert sorted(metadata["new_chunk_ids"]) == sorted(chunk for chunk in ids(lookup) if chunk not in ids(initial))
    assert sorted(metadata["final_chunk_ids"]) == sorted(ids(final_order))
    assert sorted(metadata["retained_new_chunk_ids"]) == sorted(set(ids(final_order)) & set(novel))
    [trace] = traces(client, topic)
    assert sorted(chunk["chunk_id"] for chunk in trace["retained_chunks"]) == sorted(ids(final_order))


def test_lookup_hits_already_supplied_are_not_relabelled_as_new(tmp_path):
    initial = [("paper", 0), ("appendix", 0)]
    lookup = [("appendix", 0), ("paper", 0)]
    client, topic, gateway, ids = _run(tmp_path, top_k=6, initial=initial, lookup=lookup)

    assert _headers(gateway.calls[1]) == _headers(gateway.calls[0])
    metadata = saved_messages(client, topic)[-1]["retrieval"]["evidence_search"]
    assert metadata["new_chunk_ids"] == [] and metadata["retained_new_chunk_ids"] == []
    assert sorted(metadata["final_chunk_ids"]) == sorted(ids(initial))
