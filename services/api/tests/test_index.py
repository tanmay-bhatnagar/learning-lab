import math
import sqlite3
from pathlib import Path

import pytest

from lab.hashing import content_hash
from lab.index import IndexInputError, TopicIndex


def _chunk(
    chunk_id: str,
    file_id: str,
    *,
    chunk_index: int,
    text: str,
    file_name: str = "paper.pdf",
    embedding: list[float] | None = None,
) -> dict:
    record = {
        "chunk_id": chunk_id,
        "file_id": file_id,
        "file_name": file_name,
        "chunk_index": chunk_index,
        "text": text,
        "headings": ["Intro"],
        "pages": [chunk_index + 1],
        "bboxes": [[0, 0, 10, 10]],
        "asset_ids": [],
        "content_hash": content_hash(text),
    }
    if embedding is not None:
        record["embedding"] = embedding
    return record


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "topics" / "quantum" / "index.sqlite"


@pytest.fixture
def index(db_path: Path) -> TopicIndex:
    topic_index = TopicIndex(db_path)
    yield topic_index
    topic_index.close()


def test_exact_term_keyword_search(index: TopicIndex) -> None:
    index.replace_file(
        "file-a",
        [
            _chunk("c1", "file-a", chunk_index=0, text="QLoRA uses 4-bit NormalFloat quantization."),
            _chunk("c2", "file-a", chunk_index=1, text="Gradient descent updates model weights."),
        ],
    )
    hits = index.keyword_search("QLoRA")
    assert [hit["chunk_id"] for hit in hits] == ["c1"]
    assert hits[0]["trace"]["keyword"]["rank"] == 1
    assert isinstance(hits[0]["trace"]["keyword"]["score"], float)


def test_read_only_open_does_not_initialize_existing_empty_database(tmp_path: Path) -> None:
    path = tmp_path / "retrieval.sqlite"
    path.touch()
    with pytest.raises(IndexInputError, match="corrupt|schema|empty"):
        TopicIndex(path, read_only=True)
    assert path.stat().st_size == 0


def test_read_only_legacy_index_keeps_keyword_retrieval_without_migrating(tmp_path: Path) -> None:
    path = tmp_path / "retrieval.sqlite"
    with TopicIndex(path) as index:
        index.replace_file("file-a", [_chunk("legacy:0", "file-a", chunk_index=0, text="quantum mechanics")])
    with sqlite3.connect(path) as connection:
        connection.execute("ALTER TABLE chunk_embeddings DROP COLUMN model")
        connection.execute("UPDATE schema_version SET version = 1")

    with TopicIndex(path, read_only=True) as index:
        hits = index.hybrid_search("quantum", [0.1, 0.2], file_ids=["file-a"], vector_model="new-model")
        assert [hit["chunk_id"] for hit in hits] == ["legacy:0"]
        assert hits[0]["trace"]["embedding"]["rank"] is None
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT version FROM schema_version").fetchone()[0] == 1


def test_read_only_open_rejects_index_missing_selected_file(tmp_path: Path) -> None:
    from lab.errors import CorruptData
    from lab.retrieval import search
    from lab.storage import Store

    store = Store(tmp_path / "Learning", tmp_path / "settings.json")
    topic = store.create("Index check")["id"]
    path = store.file_path(topic, "retrieval.sqlite")
    index = TopicIndex(path)
    index.replace_file("other-file", [_chunk("other:0", "other-file", chunk_index=0, text="present")])
    index.close()

    with pytest.raises(CorruptData, match="Indexed evidence is missing"):
        import asyncio

        asyncio.run(search(store, topic, "query", file_ids=["selected-file"]))


def test_fts_special_characters_do_not_break_search(index: TopicIndex) -> None:
    index.replace_file(
        "file-a",
        [_chunk("c1", "file-a", chunk_index=0, text='Use "C++" and (parens) safely.')],
    )
    assert [hit["chunk_id"] for hit in index.keyword_search('C++ (parens) OR "broken"')] == ["c1"]
    hits = index.keyword_search("C++ parens")
    assert [hit["chunk_id"] for hit in hits] == ["c1"]


def test_semantic_vector_search_with_fake_vectors(index: TopicIndex) -> None:
    index.replace_file(
        "file-a",
        [
            _chunk("c1", "file-a", chunk_index=0, text="cats and dogs", embedding=[1.0, 0.0, 0.0]),
            _chunk("c2", "file-a", chunk_index=1, text="quantum physics", embedding=[0.0, 1.0, 0.0]),
        ],
    )
    query = [0.95, 0.05, 0.0]
    hits = index.vector_search(query, limit=2)
    assert [hit["chunk_id"] for hit in hits] == ["c1", "c2"]
    assert hits[0]["trace"]["embedding"]["rank"] == 1
    assert hits[0]["trace"]["embedding"]["cosine"] > hits[1]["trace"]["embedding"]["cosine"]
    assert math.isclose(hits[0]["trace"]["embedding"]["cosine"], 0.9986, rel_tol=1e-3)


def test_hybrid_rrf_fusion(index: TopicIndex) -> None:
    index.replace_file(
        "file-a",
        [
            _chunk("kw-only", "file-a", chunk_index=0, text="exact keyword match", embedding=[0.0, 1.0]),
            _chunk("vec-only", "file-a", chunk_index=1, text="different wording", embedding=[1.0, 0.0]),
            _chunk("both", "file-a", chunk_index=2, text="exact keyword match with overlap", embedding=[1.0, 0.0]),
        ],
    )
    hits = index.hybrid_search("exact keyword", [1.0, 0.0], limit=3)
    assert len(hits) == 3
    by_id = {hit["chunk_id"]: hit for hit in hits}
    assert by_id["both"]["trace"]["keyword"]["rank"] is not None
    assert by_id["both"]["trace"]["embedding"]["rank"] is not None
    assert by_id["both"]["trace"]["fusion"]["score"] > by_id["kw-only"]["trace"]["fusion"]["score"]
    assert by_id["both"]["trace"]["fusion"]["score"] > by_id["vec-only"]["trace"]["fusion"]["score"]
    assert hits[0]["trace"]["fusion"]["rank"] == 1
    assert hits[0]["trace"]["fusion"]["score"] >= hits[1]["trace"]["fusion"]["score"]


def test_file_filtering_in_sql(index: TopicIndex) -> None:
    index.replace_file(
        "file-a",
        [_chunk("a1", "file-a", chunk_index=0, text="shared term alpha", embedding=[1.0, 0.0])],
    )
    index.replace_file(
        "file-b",
        [_chunk("b1", "file-b", chunk_index=0, text="shared term beta", embedding=[0.0, 1.0])],
    )
    assert [hit["chunk_id"] for hit in index.keyword_search("shared", file_ids=["file-a"])] == ["a1"]
    assert [hit["chunk_id"] for hit in index.vector_search([1.0, 0.0], file_ids=["file-b"])] == ["b1"]
    assert [hit["chunk_id"] for hit in index.vector_search([1.0, 0.0], file_ids=["file-a"])] == ["a1"]
    assert index.keyword_search("shared", file_ids=[]) == []
    assert index.get_chunks(file_ids=["file-b"])[0]["file_id"] == "file-b"


def test_reindex_without_duplicates(index: TopicIndex) -> None:
    first = [
        _chunk("c1", "file-a", chunk_index=0, text="first version", embedding=[1.0, 0.0]),
        _chunk("c2", "file-a", chunk_index=1, text="stable chunk", embedding=[0.0, 1.0]),
    ]
    index.replace_file("file-a", first)
    second = [
        _chunk("c1-new", "file-a", chunk_index=0, text="second version", embedding=[1.0, 0.0]),
        _chunk("c2", "file-a", chunk_index=1, text="stable chunk", embedding=[0.0, 1.0]),
    ]
    index.replace_file("file-a", second)
    chunks = index.get_chunks(file_ids=["file-a"])
    assert len(chunks) == 2
    assert [chunk["chunk_id"] for chunk in chunks] == ["c1-new", "c2"]
    assert chunks[0]["text"] == "second version"


def test_persistence_across_reopen(db_path: Path) -> None:
    with TopicIndex(db_path) as index:
        index.replace_file(
            "file-a",
            [_chunk("c1", "file-a", chunk_index=0, text="persist me", embedding=[1.0, 0.0])],
        )
    reopened = TopicIndex(db_path)
    try:
        chunks = reopened.get_chunks(chunk_ids=["c1"])
        assert chunks[0]["text"] == "persist me"
        assert chunks[0]["has_embedding"] is True
        hits = reopened.keyword_search("persist")
        assert hits[0]["chunk_id"] == "c1"
    finally:
        reopened.close()


def test_missing_embeddings_are_skipped_for_vector_search(index: TopicIndex) -> None:
    index.replace_file(
        "file-a",
        [
            _chunk("with", "file-a", chunk_index=0, text="has vector", embedding=[1.0, 0.0]),
            _chunk("without", "file-a", chunk_index=1, text="no vector"),
        ],
    )
    hits = index.vector_search([1.0, 0.0])
    assert [hit["chunk_id"] for hit in hits] == ["with"]
    hybrid = index.hybrid_search("vector", [1.0, 0.0], limit=2)
    assert {hit["chunk_id"] for hit in hybrid} == {"with", "without"}


def test_malformed_embedding_dimensions(index: TopicIndex) -> None:
    with pytest.raises(IndexInputError, match="same dimension"):
        index.replace_file(
            "file-a",
            [
                _chunk("c1", "file-a", chunk_index=0, text="one", embedding=[1.0, 0.0]),
                _chunk("c2", "file-a", chunk_index=1, text="two", embedding=[1.0]),
            ],
        )
    index.replace_file(
        "file-a",
        [_chunk("c1", "file-a", chunk_index=0, text="stored", embedding=[1.0, 0.0])],
    )
    with pytest.raises(IndexInputError, match="dimension"):
        index.vector_search([1.0, 0.0, 0.0])


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
def test_non_finite_vectors_are_rejected_at_the_index_boundary(index: TopicIndex, value: float) -> None:
    with pytest.raises(IndexInputError):
        index.replace_file("file-a", [_chunk("c1", "file-a", chunk_index=0, text="one", embedding=[1.0, value])])
    assert index.get_chunks(file_ids=["file-a"]) == []
    index.replace_file("file-a", [_chunk("c1", "file-a", chunk_index=0, text="one", embedding=[1.0, 0.0])])
    with pytest.raises(IndexInputError):
        index.vector_search([1.0, value])


def test_remove_file(index: TopicIndex) -> None:
    index.replace_file("file-a", [_chunk("c1", "file-a", chunk_index=0, text="remove me")])
    assert index.remove_file("file-a") == 1
    assert index.get_chunks(file_ids=["file-a"]) == []


def test_get_chunks_filters(index: TopicIndex) -> None:
    index.replace_file("file-a", [_chunk("c1", "file-a", chunk_index=0, text="one")])
    index.replace_file("file-b", [_chunk("c2", "file-b", chunk_index=0, text="two")])
    assert [chunk["chunk_id"] for chunk in index.get_chunks(chunk_ids=["c2"])] == ["c2"]


def _rows(path: Path, sql: str) -> list[tuple]:
    with sqlite3.connect(path) as connection:
        return connection.execute(sql).fetchall()


def _downgrade_to_v1(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute("ALTER TABLE chunk_embeddings DROP COLUMN model")
        connection.execute("UPDATE schema_version SET version = 1")


@pytest.mark.parametrize(
    "chunks",
    [
        [_chunk("a:x", "file-a", chunk_index=0, text="one"), _chunk("a:y", "file-a", chunk_index=0, text="two")],
        [_chunk("b:0", "file-a", chunk_index=0, text="steals another file's chunk id")],
    ],
    ids=["duplicate-chunk-index", "chunk-id-owned-by-another-file"],
)
def test_conflicting_chunk_identity_is_input_error_and_keeps_the_previous_version(
    index: TopicIndex, chunks: list[dict]
) -> None:
    index.replace_file("file-a", [_chunk("a:0", "file-a", chunk_index=0, text="original alpha")])
    index.replace_file("file-b", [_chunk("b:0", "file-b", chunk_index=0, text="original beta")])

    with pytest.raises(IndexInputError):
        index.replace_file("file-a", chunks)

    assert [chunk["chunk_id"] for chunk in index.get_chunks()] == ["a:0", "b:0"]
    assert [hit["chunk_id"] for hit in index.keyword_search("original")] in (["a:0", "b:0"], ["b:0", "a:0"])


def test_writable_open_migrates_a_v1_index_and_keeps_its_embeddings(tmp_path: Path) -> None:
    path = tmp_path / "retrieval.sqlite"
    with TopicIndex(path) as index:
        index.replace_file("file-a", [_chunk("a:0", "file-a", chunk_index=0, text="legacy", embedding=[1.0, 0.0])])
    _downgrade_to_v1(path)

    with TopicIndex(path) as index:
        assert [hit["chunk_id"] for hit in index.vector_search([1.0, 0.0])] == ["a:0"]
        assert index.vector_search([1.0, 0.0])[0]["embedding_model"] == ""
        assert index.vector_search([1.0, 0.0], model="current-model") == []

    assert _rows(path, "SELECT version FROM schema_version") == [(2,)]
    assert _rows(path, "SELECT chunk_id, model FROM chunk_embeddings") == [("a:0", "")]
    with TopicIndex(path) as index:
        assert index.get_chunks()[0]["chunk_id"] == "a:0"
    assert _rows(path, "SELECT version FROM schema_version") == [(2,)]


@pytest.mark.parametrize("read_only", [False, True])
@pytest.mark.parametrize(
    ("damage", "message"),
    [
        ("UPDATE schema_version SET version = 3", "nsupported"),
        ("DELETE FROM schema_version", "empty|no version row"),
    ],
    ids=["future-version", "missing-version-row"],
)
def test_unknown_schema_versions_are_refused_without_changes(tmp_path: Path, read_only, damage, message) -> None:
    path = tmp_path / "retrieval.sqlite"
    with TopicIndex(path) as index:
        index.replace_file("file-a", [_chunk("a:0", "file-a", chunk_index=0, text="kept")])
    with sqlite3.connect(path) as connection:
        connection.execute(damage)
    before = _rows(path, "SELECT version FROM schema_version")

    with pytest.raises(IndexInputError, match=message):
        TopicIndex(path, read_only=read_only)

    assert _rows(path, "SELECT version FROM schema_version") == before
    assert _rows(path, "SELECT chunk_id FROM chunks") == [("a:0",)]


@pytest.mark.parametrize(
    ("damage", "message"),
    [
        ("DROP TABLE schema_version", "no schema_version table"),
        ("DROP TABLE chunk_embeddings", "missing required tables"),
        ("ALTER TABLE chunks DROP COLUMN headings_json", "table chunks is incomplete"),
    ],
)
def test_read_only_open_refuses_incomplete_schemas(tmp_path: Path, damage: str, message: str) -> None:
    path = tmp_path / "retrieval.sqlite"
    TopicIndex(path).close()
    with sqlite3.connect(path) as connection:
        connection.execute(damage)

    with pytest.raises(IndexInputError, match=message):
        TopicIndex(path, read_only=True)


def test_read_only_open_refuses_missing_and_non_database_files_without_creating_them(tmp_path: Path) -> None:
    missing = tmp_path / "nested" / "retrieval.sqlite"
    with pytest.raises(IndexInputError, match="missing"):
        TopicIndex(missing, read_only=True)
    assert not missing.parent.exists()

    garbage = tmp_path / "garbage.sqlite"
    garbage.write_bytes(b"not a database" * 64)
    with pytest.raises(IndexInputError, match="corrupt"):
        TopicIndex(garbage, read_only=True)
    assert garbage.read_bytes() == b"not a database" * 64


def test_read_only_index_serves_committed_writes_but_never_writes(tmp_path: Path) -> None:
    path = tmp_path / "retrieval.sqlite"
    writer = TopicIndex(path)
    writer.replace_file("file-a", [_chunk("a:0", "file-a", chunk_index=0, text="committed words")])
    try:
        with TopicIndex(path, read_only=True) as reader:
            assert [hit["chunk_id"] for hit in reader.keyword_search("committed")] == ["a:0"]
            with pytest.raises(sqlite3.OperationalError, match="readonly"):
                reader.replace_file("file-a", [_chunk("a:0", "file-a", chunk_index=0, text="overwritten")])
    finally:
        writer.close()
    assert _rows(path, "SELECT text FROM chunks") == [("committed words",)]


def test_replaced_and_removed_text_leaves_no_stale_matches_or_orphan_vectors(db_path: Path) -> None:
    with TopicIndex(db_path) as index:
        index.replace_file(
            "file-a",
            [
                _chunk("a:0", "file-a", chunk_index=0, text="obsolete phrasing", embedding=[1.0, 0.0]),
                _chunk("a:1", "file-a", chunk_index=1, text="kept phrasing", embedding=[0.0, 1.0]),
            ],
        )
        index.replace_file("file-a", [_chunk("a:0", "file-a", chunk_index=0, text="fresh phrasing")])
        index.replace_file("file-b", [_chunk("b:0", "file-b", chunk_index=0, text="other", embedding=[1.0, 1.0])])

        assert index.keyword_search("obsolete") == []
        assert index.keyword_search("kept") == []
        assert [hit["chunk_id"] for hit in index.keyword_search("fresh")] == ["a:0"]
        assert index.get_chunks(file_ids=["file-a"])[0]["has_embedding"] is False
        assert [hit["chunk_id"] for hit in index.vector_search([1.0, 0.0])] == ["b:0"]

        assert index.remove_file("file-b") == 1
        assert index.remove_file("file-b") == 0
        assert index.keyword_search("other") == []
    assert _rows(db_path, "SELECT COUNT(*) FROM chunk_embeddings") == [(0,)]
    assert _rows(db_path, "SELECT COUNT(*) FROM chunks_fts WHERE chunks_fts MATCH 'obsolete OR kept OR other'") == [
        (0,)
    ]


def test_fusion_scores_are_exact_reciprocal_ranks_with_chunk_id_tie_break(index: TopicIndex) -> None:
    index.replace_file(
        "file-a",
        [
            _chunk("z-keyword", "file-a", chunk_index=0, text="needle"),
            _chunk("a-vector", "file-a", chunk_index=1, text="unrelated", embedding=[1.0, 0.0]),
            _chunk("m-vector", "file-a", chunk_index=2, text="unrelated", embedding=[0.0, 1.0]),
        ],
    )

    hits = index.hybrid_search("needle", [1.0, 0.0], limit=3)

    assert [hit["chunk_id"] for hit in hits] == ["a-vector", "z-keyword", "m-vector"]
    assert [hit["trace"]["fusion"] for hit in hits] == [
        {"rank": 1, "score": 1 / 61},
        {"rank": 2, "score": 1 / 61},
        {"rank": 3, "score": 1 / 62},
    ]
    assert hits[1]["trace"]["embedding"] == {"rank": None, "score": None}
    assert hits[0]["trace"]["keyword"] == {"rank": None, "score": None}
    assert [hit["trace"]["fusion"]["score"] for hit in index.hybrid_search("needle", [1.0, 0.0], rrf_k=1)] == [
        1 / 2,
        1 / 2,
        1 / 3,
    ]
    assert [hit["chunk_id"] for hit in index.hybrid_search("needle", [1.0, 0.0], limit=1)] == ["a-vector"]
    assert index.hybrid_search("needle", [1.0, 0.0], limit=0) == []
    with pytest.raises(IndexInputError, match="rrf_k"):
        index.hybrid_search("needle", [1.0, 0.0], rrf_k=0)


def test_hybrid_candidate_pool_is_five_times_the_limit(index: TopicIndex) -> None:
    chunks = [_chunk(f"k{i}", "file-a", chunk_index=i, text="identical needle text") for i in range(5)]
    chunks.append(_chunk("k5", "file-a", chunk_index=5, text="identical needle text", embedding=[1.0, 0.0]))
    index.replace_file("file-a", chunks)
    assert [hit["chunk_id"] for hit in index.keyword_search("needle", limit=6)] == [f"k{i}" for i in range(6)]

    narrow = index.hybrid_search("needle", [1.0, 0.0], limit=1)
    wide = index.hybrid_search("needle", [1.0, 0.0], limit=2)

    assert [(hit["chunk_id"], hit["trace"]["keyword"]["rank"]) for hit in narrow] == [("k0", 1)]
    assert [(hit["chunk_id"], hit["trace"]["keyword"]["rank"]) for hit in wide] == [("k5", 6), ("k0", 1)]
    assert wide[0]["trace"]["fusion"]["score"] == 1 / 66 + 1 / 61


def test_vector_candidate_pool_stops_before_rank_six_candidate(index: TopicIndex) -> None:
    keyword_hits = [_chunk(f"k{i}", "file-a", chunk_index=i, text="needle") for i in range(5)]
    vector_hits = [
        _chunk(f"v{i}", "file-a", chunk_index=5 + i, text="unrelated", embedding=[1.0, i / 100]) for i in range(5)
    ]
    vector_hits.append(_chunk("k4", "file-a", chunk_index=10, text="needle", embedding=[0.8, 0.6]))
    index.replace_file("file-a", [*keyword_hits[:4], *vector_hits[:5], vector_hits[5]])

    result = index.hybrid_search("needle", [1.0, 0.0], limit=1)

    assert result[0]["chunk_id"] == "k0"
    assert result[0]["trace"]["keyword"]["rank"] == 1
    assert result[0]["trace"]["embedding"]["rank"] is None


def test_keyword_filters_apply_before_the_limit_and_results_are_deterministic(index: TopicIndex) -> None:
    index.replace_file(
        "file-a", [_chunk(f"a:{i}", "file-a", chunk_index=i, text="shared shared shared") for i in range(3)]
    )
    index.replace_file("file-b", [_chunk("b:0", "file-b", chunk_index=0, text="shared but longer filler words")])

    assert [hit["chunk_id"] for hit in index.keyword_search("shared", file_ids=["file-b"], limit=1)] == ["b:0"]
    assert [hit["chunk_id"] for hit in index.keyword_search("shared", limit=2)] == ["a:0", "a:1"]
    assert index.keyword_search("shared", limit=0) == []
    assert index.vector_search([1.0], limit=0) == []
    assert index.keyword_search("shared", file_ids=["file-b", "file-b"]) == index.keyword_search(
        "shared", file_ids=["file-b"]
    )


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("cafe", ["a:0"]),
        ("CAFÉ", ["a:0"]),
        ("naive resume", ["a:0"]),
        ("caf", []),
        ("!!! ???", []),
        ("", []),
        ("NOT", []),
        ("NEAR(a b)", []),
        ('"unbalanced', []),
        ("cafeteria OR", ["a:1"]),
    ],
)
def test_keyword_queries_fold_case_and_diacritics_and_never_become_fts_syntax(
    index: TopicIndex, query: str, expected: list[str]
) -> None:
    index.replace_file(
        "file-a",
        [
            _chunk("a:0", "file-a", chunk_index=0, text="Café naïve résumé"),
            _chunk("a:1", "file-a", chunk_index=1, text="cafeteria"),
        ],
    )
    assert [hit["chunk_id"] for hit in index.keyword_search(query)] == expected


def test_chunk_payloads_round_trip_exactly(index: TopicIndex) -> None:
    record = _chunk("a:0", "file-a", chunk_index=0, text="Ünïcode ✓ text", file_name="Résumé.pdf")
    record.update(headings=["Chapter 1", "§ 2"], pages=[3, 4], bboxes=[[1.5, 2, 3, 4]], asset_ids=["fig-1.png"])
    index.replace_file("file-a", [record])

    (stored,) = index.get_chunks(chunk_ids=["a:0"])

    assert stored == {
        "chunk_id": "a:0",
        "file_id": "file-a",
        "file_name": "Résumé.pdf",
        "chunk_index": 0,
        "text": "Ünïcode ✓ text",
        "headings": ["Chapter 1", "§ 2"],
        "pages": [3, 4],
        "bboxes": [[1.5, 2, 3, 4]],
        "asset_ids": ["fig-1.png"],
        "content_hash": content_hash("Ünïcode ✓ text"),
        "has_embedding": False,
        "embedding_model": "",
    }


def test_get_chunks_orders_by_file_then_position_and_validates_filters(index: TopicIndex) -> None:
    index.replace_file("file-b", [_chunk(f"b:{i}", "file-b", chunk_index=i, text="b") for i in (2, 0, 1)])
    index.replace_file("file-a", [_chunk("a:0", "file-a", chunk_index=0, text="a")])

    assert [chunk["chunk_id"] for chunk in index.get_chunks()] == ["a:0", "b:0", "b:1", "b:2"]
    assert [chunk["chunk_id"] for chunk in index.get_chunks(chunk_ids=["b:1", "a:0"], file_ids=["file-b"])] == ["b:1"]
    assert index.get_chunks(file_ids=[]) == []
    for bad in ({"chunk_ids": []}, {"chunk_ids": "b:1"}, {"file_ids": [""]}, {"file_ids": "file-a"}):
        with pytest.raises(IndexInputError):
            index.get_chunks(**bad)


def _invalid(**changes) -> dict:
    record = _chunk("a:0", "file-a", chunk_index=0, text="valid")
    for key, value in changes.items():
        if value is _MISSING:
            record.pop(key)
        else:
            record[key] = value
    return record


_MISSING = object()


@pytest.mark.parametrize(
    ("file_id", "chunks", "message"),
    [
        ("", [], "file_id must be a non-empty string"),
        ("file-a", {"chunk_id": "a:0"}, "chunks must be a list"),
        ("file-a", ["not a record"], "JSON object"),
        ("file-a", [_invalid(content_hash=_MISSING, text=_MISSING)], "missing required fields: text, content_hash"),
        ("file-a", [_invalid(file_id="file-b")], "share the replace_file file_id"),
        ("file-a", [_invalid(chunk_index=-1)], "non-negative integer"),
        ("file-a", [_invalid(chunk_index="0")], "non-negative integer"),
        ("file-a", [_invalid(text=b"bytes")], "text must be a string"),
        ("file-a", [_invalid(pages="1")], "pages must be a list"),
        ("file-a", [_invalid(embedding=[])], "non-empty list"),
        ("file-a", [_invalid(embedding=["1.0"])], "finite numbers"),
        ("file-a", [_invalid(), _invalid(chunk_index=1)], "chunk_id values must be unique"),
    ],
)
def test_invalid_chunk_batches_are_refused_before_any_write(index: TopicIndex, file_id, chunks, message) -> None:
    index.replace_file("file-a", [_chunk("a:0", "file-a", chunk_index=0, text="previous")])

    with pytest.raises(IndexInputError, match=message):
        index.replace_file(file_id, chunks)

    assert [chunk["text"] for chunk in index.get_chunks()] == ["previous"]
