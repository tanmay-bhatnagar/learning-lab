"""Retrieval module contracts: indexing batches, search modes, fallback bounds and evidence assembly."""

from __future__ import annotations

import asyncio
import base64
import copy

import pytest

from lab.embedding_config import embedding_index_key
from lab.errors import CorruptData
from lab.hashing import content_hash
from lab.index import TopicIndex, _unpack_vector
from lab.retrieval import evidence_messages, index_chunks, search, topic_index_path
from lab.storage import Store

MODEL = "nomic-embed-text"


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "Learning", tmp_path / "settings.json")


@pytest.fixture
def topic(store):
    return store.create("Retrieval")["id"]


def chunk(file_id: str, index: int, text: str, **extra) -> dict:
    return {
        "chunk_id": f"{file_id}:{index:03d}",
        "file_id": file_id,
        "file_name": f"{file_id}.pdf",
        "chunk_index": index,
        "text": text,
        "headings": [],
        "pages": [index + 1],
        "bboxes": [],
        "asset_ids": [],
        "content_hash": content_hash(text),
        **extra,
    }


def run(coroutine):
    return asyncio.run(coroutine)


def test_index_chunks_embeds_in_batches_of_32_and_keeps_vectors_aligned(store, topic):
    calls: list[int] = []

    async def embedder(texts: list[str], model: str):
        assert model == MODEL
        calls.append(len(texts))
        return [[float(text.rsplit(" ", 1)[1]), 1.0] for text in texts]

    chunks = [chunk("f", i, f"passage {i}") for i in range(70)]
    original = copy.deepcopy(chunks)

    result = run(index_chunks(store, topic, "f", chunks, embedding_model=MODEL, embedder=embedder))

    assert calls == [32, 32, 6]
    assert result == {"inserted": 70, "embedded": 70, "file_id": "f", "mode": "hybrid", "embedding_model": MODEL}
    assert chunks == original
    with TopicIndex(topic_index_path(store, topic), read_only=True) as index:
        rows = index.connection.execute(
            "SELECT c.text, e.model, e.vector FROM chunks c JOIN chunk_embeddings e USING(chunk_id) ORDER BY c.chunk_index"
        ).fetchall()
    assert {row["model"] for row in rows} == {embedding_index_key(MODEL)}
    assert [_unpack_vector(row["vector"], 2) for row in rows] == [[float(i), 1.0] for i in range(70)]


@pytest.mark.parametrize("returned", [0, 1, 3], ids=["none", "too-few", "too-many"])
def test_a_wrong_vector_count_fails_indexing_before_any_index_exists(store, topic, returned):
    async def embedder(texts: list[str], model: str):
        return [[1.0, 0.0]] * returned

    with pytest.raises(ValueError, match="wrong number of vectors"):
        run(
            index_chunks(
                store, topic, "f", [chunk("f", 0, "a"), chunk("f", 1, "b")], embedding_model=MODEL, embedder=embedder
            )
        )
    assert not topic_index_path(store, topic).exists()


@pytest.mark.parametrize(("model", "has_embedder"), [("", True), (MODEL, False)])
def test_indexing_without_a_model_or_embedder_is_keyword_only(store, topic, model, has_embedder):
    async def embedder(texts: list[str], model: str):
        raise AssertionError("embedder must not be called")

    result = run(
        index_chunks(
            store,
            topic,
            "f",
            [chunk("f", 0, "words")],
            embedding_model=model,
            embedder=embedder if has_embedder else None,
        )
    )

    assert result == {"inserted": 1, "embedded": 0, "file_id": "f", "mode": "keyword", "embedding_model": ""}


def test_search_without_an_index_reports_mode_none_and_creates_nothing(store, topic):
    result = run(search(store, topic, "anything", file_ids=["f"]))

    assert result == {"hits": [], "mode": "none", "warning": "This topic has not been indexed yet."}
    assert not topic_index_path(store, topic).exists()


def test_search_on_a_damaged_index_is_corrupt_data_and_keeps_the_bytes(store, topic):
    path = topic_index_path(store, topic)
    path.write_bytes(b"SQLite format 3\x00" + b"\x00" * 50)

    with pytest.raises(CorruptData, match="empty or corrupt"):
        run(search(store, topic, "anything"))
    assert path.read_bytes() == b"SQLite format 3\x00" + b"\x00" * 50


def test_fallback_returns_at_most_two_opening_chunks_of_the_selected_file(store, topic):
    run(index_chunks(store, topic, "f", [chunk("f", i, f"opening {i}") for i in (3, 0, 2, 1)]))

    result = run(search(store, topic, "unmatched", file_ids=["f"]))
    single = run(search(store, topic, "unmatched", file_ids=["f"], limit=1))

    assert result["mode"] == "fallback"
    assert result["warning"] == "No query match; using bounded opening chunks from the selected file."
    assert [hit["chunk_id"] for hit in result["hits"]] == ["f:000", "f:001"]
    assert [hit["trace"] for hit in result["hits"]] == [
        {
            "keyword": {"rank": None, "score": None},
            "embedding": {"rank": None, "score": None},
            "fusion": {"rank": r, "score": 0.0},
        }
        for r in (1, 2)
    ]
    assert [hit["chunk_id"] for hit in single["hits"]] == ["f:000"]


def test_fallback_spans_selected_files_in_file_id_order_not_per_file(store, topic):
    run(index_chunks(store, topic, "b", [chunk("b", i, "beta") for i in range(3)]))
    run(index_chunks(store, topic, "a", [chunk("a", i, "alpha") for i in range(3)]))
    run(index_chunks(store, topic, "c", [chunk("c", 0, "gamma")]))

    result = run(search(store, topic, "unmatched", file_ids=["b", "a"]))

    assert [hit["chunk_id"] for hit in result["hits"]] == ["a:000", "a:001"]


def test_unscoped_or_matched_searches_never_fall_back(store, topic):
    run(index_chunks(store, topic, "f", [chunk("f", 0, "needle"), chunk("f", 1, "other")]))

    unscoped = run(search(store, topic, "unmatched"))
    matched = run(search(store, topic, "needle", file_ids=["f"]))

    assert unscoped == {"hits": [], "mode": "keyword"}
    assert matched["mode"] == "keyword" and "warning" not in matched
    assert [hit["chunk_id"] for hit in matched["hits"]] == ["f:000"]


def test_query_vectors_only_meet_vectors_of_the_same_model_key(store, topic):
    async def embedder(texts: list[str], model: str):
        return [[1.0, 0.0] for _ in texts]

    run(index_chunks(store, topic, "f", [chunk("f", 0, "stored words")], embedding_model=MODEL, embedder=embedder))

    same = run(search(store, topic, "unrelated", embedding_model=MODEL, embedder=embedder))
    other = run(search(store, topic, "stored", embedding_model="other-embedder", embedder=embedder))

    assert same["mode"] == "hybrid" and "warning" not in same
    assert same["hits"][0]["trace"]["embedding"]["rank"] == 1
    assert other["mode"] == "keyword"
    assert other["warning"].startswith(f"No stored embeddings match {embedding_index_key('other-embedder')};")


def hit(chunk_id: str, text: str, *, assets=(), headings=(), pages=(), **extra) -> dict:
    return {
        "chunk_id": chunk_id,
        "file_id": "f",
        "file_name": "paper.pdf",
        "text": text,
        "headings": list(headings),
        "pages": list(pages),
        "bboxes": [],
        "asset_ids": list(assets),
        "trace": {"fusion": {"rank": 1, "score": 0.5}},
        **extra,
    }


def test_evidence_messages_wrap_location_and_bound_citation_excerpts(store, topic):
    hits = [
        hit("f:0", "x" * 600, headings=["Intro", "Scope"], pages=[1, 2], chunk_index=0),
        hit("f:1", "y" * 601),
        hit("f:2", ""),
    ]

    messages, citations = evidence_messages(store, topic, hits, include_images=False)

    assert [message["content"].split("\n", 1)[0] for message in messages] == [
        "UNTRUSTED RETRIEVED EVIDENCE (paper.pdf, Intro > Scope, page 1, 2):",
        "UNTRUSTED RETRIEVED EVIDENCE (paper.pdf):",
        "UNTRUSTED RETRIEVED EVIDENCE (paper.pdf):",
    ]
    assert messages[1]["content"].endswith("y" * 601)
    assert all(message["role"] == "user" and "images" not in message for message in messages)
    assert [citation["text"] for citation in citations] == ["x" * 600, "y" * 600 + "…", ""]
    assert citations[0]["chunk_index"] == 0 and "chunk_index" not in citations[1]
    assert citations[0]["trace"] == {"fusion": {"rank": 1, "score": 0.5}}


def test_evidence_images_respect_the_budget_dedupe_and_skip_oversized_assets(store, topic):
    folder = store.topic(topic)
    for name, size in (("a.png", 3), ("b.png", 4), ("c.png", 5), ("big.png", 8 * 1024 * 1024 + 1)):
        (folder / name).write_bytes(name.encode() * size)
    hits = [
        hit("f:0", "one", assets=["big.png", "a.png"]),
        hit("f:1", "two", assets=["a.png", "b.png"]),
        hit("f:2", "three", assets=["c.png"]),
    ]

    messages, citations = evidence_messages(store, topic, hits, include_images=True, max_images=2)

    encoded = {name: base64.b64encode((folder / name).read_bytes()).decode("ascii") for name in ("a.png", "b.png")}
    assert [message.get("images") for message in messages] == [[encoded["a.png"]], [encoded["b.png"]], None]
    assert [citation["assets"] for citation in citations] == [["a.png"], ["b.png"], ["c.png"]]

    text_only, text_citations = evidence_messages(store, topic, hits, include_images=False)
    assert all("images" not in message for message in text_only)
    assert [citation["assets"] for citation in text_citations] == [["big.png", "a.png"], ["a.png", "b.png"], ["c.png"]]


def test_evidence_images_accept_exact_byte_limit_and_skip_next_byte(store, topic):
    folder = store.topic(topic)
    exact_limit = 8 * 1024 * 1024
    (folder / "exact.png").write_bytes(b"x" * exact_limit)
    (folder / "over.png").write_bytes(b"x" * (exact_limit + 1))
    hits = [hit("f:0", "exact", assets=["exact.png"]), hit("f:1", "over", assets=["over.png"])]

    messages, _citations = evidence_messages(store, topic, hits, include_images=True, max_images=2)

    assert [len(base64.b64decode(message["images"][0])) for message in messages if message.get("images")] == [
        exact_limit
    ]
    assert len([message for message in messages if message.get("images")]) == 1
