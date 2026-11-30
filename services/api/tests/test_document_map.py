from __future__ import annotations

from copy import deepcopy

import pytest
from docling_core.types.doc import (
    BoundingBox,
    DocItemLabel,
    DoclingDocument,
    ProvenanceItem,
    PageItem,
    Size,
    TableCell,
    TableData,
)
from docling_core.types.doc.common.content_layer import ContentLayer

from lab.document_map import build_document_map


def _document() -> dict[str, object]:
    document = DoclingDocument(name="synthetic")
    document.add_text(label="text", text="Preamble", prov=None)
    first = document.add_heading("Repeated", level=1)
    document.add_text(label="text", text="Parent introduction", parent=first)
    child = document.add_heading("Child", level=2, parent=first)
    document.add_text(label="text", text="Child text", parent=child)
    document.add_text(label="text", text="Parent conclusion", parent=first)
    document.add_heading("Repeated", level=1)
    document.add_heading("", level=1)
    document.add_text(label="text", text="Trailing text")
    return document.export_to_dict()


def _build(data: dict[str, object]) -> dict[str, object]:
    return build_document_map(
        data,
        file_id="paper",
        source_revision={"pdf_sha256": "pdf-rev", "docling_sha256": "doc-rev"},
    )


def test_native_outline_preserves_occurrences_preamble_and_parent_intro() -> None:
    result = _build(_document())

    assert result["outline_mode"] == "headings"
    sections = result["sections"]
    assert [section["title"] for section in sections] == ["Preamble", "Repeated", "Repeated", "Untitled section"]
    repeated = [section for section in sections if section["title"] == "Repeated"]
    assert repeated[0]["id"] != repeated[1]["id"]
    assert repeated[0]["children"][0]["title"] == "Child"
    assert "Parent introduction" in repeated[0]["text"]
    assert "Child text" not in repeated[0]["text"]
    assert "Parent conclusion" in repeated[0]["text"]
    assert "Child text" in repeated[0]["children"][0]["text"]
    assert "Trailing text" in sections[-1]["text"]


def test_page_fallback_allocates_multipage_items_once_and_keeps_full_span() -> None:
    document = DoclingDocument(name="pages")
    box = BoundingBox(l=0, t=0, r=10, b=10)
    document.pages = {
        1: PageItem(page_no=1, size=Size(width=100, height=100)),
        2: PageItem(page_no=2, size=Size(width=100, height=100)),
    }
    document.add_text(
        label=DocItemLabel.TEXT,
        text="Across pages",
        prov=ProvenanceItem(page_no=1, bbox=box, charspan=(0, 13)),
    )
    item = document.texts[0]
    item.prov.append(ProvenanceItem(page_no=2, bbox=box, charspan=(0, 13)))
    result = _build(document.export_to_dict())

    assert result["outline_mode"] == "pages"
    assert [section["title"] for section in result["sections"]] == ["Page 1"]
    assert result["sections"][0]["text"] == "Across pages"
    assert result["units"][0]["pages"] == [1, 2]
    assert result["coverage"]["total_units"] == result["coverage"]["accounted_units"]


def test_native_serializer_includes_table_formula_and_list_content() -> None:
    document = DoclingDocument(name="structured")
    document.add_heading("Results", level=1)
    document.add_table(
        TableData(
            num_rows=2,
            num_cols=2,
            table_cells=[
                TableCell(
                    text="Measure",
                    start_row_offset_idx=0,
                    end_row_offset_idx=1,
                    start_col_offset_idx=0,
                    end_col_offset_idx=1,
                ),
                TableCell(
                    text="Value",
                    start_row_offset_idx=0,
                    end_row_offset_idx=1,
                    start_col_offset_idx=1,
                    end_col_offset_idx=2,
                ),
                TableCell(
                    text="Accuracy",
                    start_row_offset_idx=1,
                    end_row_offset_idx=2,
                    start_col_offset_idx=0,
                    end_col_offset_idx=1,
                ),
                TableCell(
                    text="0.9",
                    start_row_offset_idx=1,
                    end_row_offset_idx=2,
                    start_col_offset_idx=1,
                    end_col_offset_idx=2,
                ),
            ],
        )
    )
    document.add_formula(text="x = y + 1")
    document.add_list_item(text="First result", marker="1.", enumerated=True)

    result = _build(document.export_to_dict())
    serialized = "\n".join(unit["text"] for unit in result["units"])

    assert "Accuracy" in serialized and "0.9" in serialized
    assert "x = y + 1" in serialized
    assert "1. First result" in serialized
    assert result["coverage"]["accounted_units"] == len(result["units"])


def test_caption_is_owned_by_table_once_and_furniture_is_accounted_as_excluded() -> None:
    document = DoclingDocument(name="caption-and-furniture")
    caption = document.add_text(label=DocItemLabel.CAPTION, text="Table caption")
    document.add_table(
        TableData(
            num_rows=1,
            num_cols=1,
            table_cells=[
                TableCell(
                    text="Value",
                    start_row_offset_idx=0,
                    end_row_offset_idx=1,
                    start_col_offset_idx=0,
                    end_col_offset_idx=1,
                )
            ],
        ),
        caption=caption,
    )
    document.add_text(
        label=DocItemLabel.TEXT,
        text="Repeated page header",
        content_layer=ContentLayer.FURNITURE,
        parent=document.__dict__["furniture"],
    )

    result = _build(document.export_to_dict())
    assert result["coverage"]["total_source_items"] == 3
    assert result["coverage"]["accounted_source_items"] == 3
    assert result["coverage"]["total_units"] == 2
    table = next(unit for unit in result["units"] if unit["kind"] == "table")
    assert "Table caption" in table["text"]
    assert table["source_refs"] == [table["source_ref"], caption.self_ref]
    furniture = next(
        unit for unit in result["units"] if any("Furniture content" in warning for warning in unit["warnings"])
    )
    assert furniture["included"] is False
    assert all(furniture["id"] not in section["direct_unit_ids"] for section in result["sections"])


def test_parent_aggregate_ids_follow_canonical_source_unit_order() -> None:
    result = _build(_document())
    parent = next(section for section in result["sections"] if section["title"] == "Repeated")
    ids_in_document_order = [unit["id"] for unit in result["units"]]
    expected = [unit_id for unit_id in ids_in_document_order if unit_id in parent["source_unit_ids"]]

    assert parent["source_unit_ids"] == expected


def test_shared_caption_reference_is_rejected_instead_of_duplicated() -> None:
    from lab.errors import CorruptData

    document = DoclingDocument(name="shared-caption")
    caption = document.add_text(label=DocItemLabel.CAPTION, text="Shared caption")
    table_data = TableData(
        num_rows=1,
        num_cols=1,
        table_cells=[
            TableCell(
                text="Value", start_row_offset_idx=0, end_row_offset_idx=1, start_col_offset_idx=0, end_col_offset_idx=1
            )
        ],
    )
    document.add_table(table_data, caption=caption)
    document.add_table(table_data, caption=caption)

    with pytest.raises(CorruptData, match="caption"):
        _build(document.export_to_dict())


def test_body_attached_furniture_layer_is_covered_as_excluded() -> None:
    document = DoclingDocument(name="body-furniture")
    document.add_text(
        label=DocItemLabel.TEXT,
        text="Header in body tree",
        content_layer=ContentLayer.FURNITURE,
        parent=document.body,
    )

    result = _build(document.export_to_dict())
    assert result["coverage"]["total_source_items"] == 1
    assert result["coverage"]["excluded_units"] == 1
    assert result["units"][0]["content_layer"] == "furniture"


def test_caption_page_provenance_is_included_in_table_span() -> None:
    document = DoclingDocument(name="caption-page-span")
    document.pages = {
        1: PageItem(page_no=1, size=Size(width=100, height=100)),
        2: PageItem(page_no=2, size=Size(width=100, height=100)),
    }
    caption = document.add_text(
        label=DocItemLabel.CAPTION,
        text="Caption on page two",
        prov=ProvenanceItem(
            page_no=2,
            bbox=BoundingBox(l=0, t=0, r=10, b=10),
            charspan=(0, 20),
        ),
    )
    document.add_table(
        TableData(
            num_rows=1,
            num_cols=1,
            table_cells=[
                TableCell(
                    text="Value",
                    start_row_offset_idx=0,
                    end_row_offset_idx=1,
                    start_col_offset_idx=0,
                    end_col_offset_idx=1,
                )
            ],
        ),
        caption=caption,
        prov=ProvenanceItem(
            page_no=1,
            bbox=BoundingBox(l=0, t=0, r=10, b=10),
            charspan=(0, 5),
        ),
    )

    result = _build(document.export_to_dict())
    table = next(unit for unit in result["units"] if unit["kind"] == "table")
    assert table["pages"] == [1, 2]


def test_invalid_native_schema_fails_instead_of_returning_empty_map() -> None:
    from lab.errors import CorruptData

    with pytest.raises(CorruptData):
        _build({"schema_name": "not-docling", "texts": []})


def test_dangling_native_body_reference_fails_as_corrupt_data() -> None:
    from lab.errors import CorruptData

    data = _document()
    data["body"]["children"].append({"$ref": "#/texts/9999"})

    with pytest.raises(CorruptData, match="reference"):
        _build(data)


def test_page_provenance_outside_saved_page_set_fails_visibly() -> None:
    from lab.errors import CorruptData

    document = DoclingDocument(name="bad-page")
    document.pages = {1: PageItem(page_no=1, size=Size(width=100, height=100))}
    document.add_text(
        label=DocItemLabel.TEXT,
        text="Unknown page text",
        prov=ProvenanceItem(
            page_no=999,
            bbox=BoundingBox(l=0, t=0, r=10, b=10),
            charspan=(0, 18),
        ),
    )

    with pytest.raises(CorruptData, match="page"):
        _build(document.export_to_dict())


def test_source_units_and_revision_are_deterministic_and_inputs_are_immutable() -> None:
    data = _document()
    before = deepcopy(data)

    first = _build(data)
    second = _build(data)
    changed = build_document_map(
        data,
        file_id="paper",
        source_revision={"pdf_sha256": "different", "docling_sha256": "doc-rev"},
    )

    assert data == before
    assert first == second
    assert first["revision"] != changed["revision"]


SYNTHETIC_REVISION = {"pdf_sha256": "a" * 64, "docling_sha256": "b" * 64}


def _outline(sections: list[dict[str, object]]) -> list[tuple[str, int, list[object]]]:
    return [(section["title"], section["level"], _outline(section["children"])) for section in sections]


def test_heading_outline_nests_by_saved_level_with_skipped_levels_title_preamble_and_code() -> None:
    document = DoclingDocument(name="levels")
    document.add_title("Synthetic paper title")
    document.add_heading("A", level=1)
    document.add_text(label="text", text="a body")
    document.add_heading("A.deep", level=3)
    document.add_text(label="text", text="deep body")
    document.add_heading("A.two", level=2)
    document.add_text(label="text", text="two body")
    document.add_heading("B", level=1)
    document.add_code("print('synthetic')")

    result = _build(document.export_to_dict())

    assert _outline(result["sections"]) == [
        ("Preamble", 1, []),
        ("A", 1, [("A.deep", 3, []), ("A.two", 2, [])]),
        ("B", 1, []),
    ]
    preamble, first, second = result["sections"]
    assert preamble["text"] == "Synthetic paper title"
    assert first["text"] == "A\n\na body"
    assert first["children"][0]["text"] == "A.deep\n\ndeep body"
    assert second["text"] == "B\n\nprint('synthetic')"
    units = {unit["id"]: unit for unit in result["units"]}
    assert [units[unit_id]["text"] for unit_id in first["source_unit_ids"]] == [
        "A",
        "a body",
        "A.deep",
        "deep body",
        "A.two",
        "two body",
    ]
    assert first["direct_unit_ids"] == first["source_unit_ids"][:2]


def test_native_parent_ownership_follows_groups_to_their_heading() -> None:
    document = DoclingDocument(name="groups")
    heading = document.add_heading("Grouped", level=1)
    group = document.add_group(name="synthetic group", parent=heading)
    document.add_text(label="text", text="inside group", parent=group)
    document.add_heading("Next", level=1)
    document.add_text(label="text", text="after next")

    result = _build(document.export_to_dict())

    grouped, following = result["sections"]
    assert grouped["text"] == "Grouped\n\ninside group"
    assert following["text"] == "Next\n\nafter next"


def test_pictures_keep_caption_text_and_uncaptioned_pictures_stay_accounted_as_excluded() -> None:
    document = DoclingDocument(name="pictures")
    document.add_heading("Figures", level=1)
    caption = document.add_text(label=DocItemLabel.CAPTION, text="Figure 1: synthetic caption")
    document.add_picture(caption=caption)
    document.add_picture()

    result = _build(document.export_to_dict())

    pictures = [unit for unit in result["units"] if unit["kind"] == "picture"]
    assert [(unit["included"], unit["text"]) for unit in pictures] == [
        (True, "Figure 1: synthetic caption"),
        (False, ""),
    ]
    assert all(
        unit["warnings"] == ["Figure image content is not included; only extracted caption text is available."]
        for unit in pictures
    )
    assert pictures[0]["source_refs"] == [pictures[0]["source_ref"], caption.self_ref]
    section = result["sections"][0]
    assert section["direct_unit_ids"] == [unit["id"] for unit in result["units"]]
    assert result["coverage"] == {
        "total_units": 3,
        "included_units": 2,
        "excluded_units": 1,
        "accounted_units": 3,
        "total_source_items": 4,
        "accounted_source_items": 4,
    }
    assert result["warnings"] == [
        f"{unit['source_ref']}: Figure image content is not included; only extracted caption text is available."
        for unit in pictures
    ]


def test_page_outline_orders_pages_puts_unlocated_last_and_skips_furniture() -> None:
    document = DoclingDocument(name="page-order")
    document.pages = {page: PageItem(page_no=page, size=Size(width=100, height=100)) for page in (1, 2, 3)}
    box = BoundingBox(l=0, t=0, r=10, b=10)
    document.add_text(label=DocItemLabel.TEXT, text="third", prov=ProvenanceItem(page_no=3, bbox=box, charspan=(0, 5)))
    document.add_text(label=DocItemLabel.TEXT, text="nowhere")
    document.add_text(label=DocItemLabel.TEXT, text="first", prov=ProvenanceItem(page_no=1, bbox=box, charspan=(0, 5)))
    document.add_text(
        label=DocItemLabel.TEXT,
        text="running header",
        prov=ProvenanceItem(page_no=2, bbox=box, charspan=(0, 14)),
        content_layer=ContentLayer.FURNITURE,
    )

    result = _build(document.export_to_dict())

    assert result["outline_mode"] == "pages"
    assert [(section["title"], section["pages"], section["text"]) for section in result["sections"]] == [
        ("Page 1", [1], "first"),
        ("Page 3", [3], "third"),
        ("Unlocated content", [], "nowhere"),
    ]
    furniture = next(unit for unit in result["units"] if unit["content_layer"] == "furniture")
    assert furniture["text"] == ""
    assert furniture["included"] is False
    assert all(furniture["id"] not in section["source_unit_ids"] for section in result["sections"])


def test_empty_document_builds_an_empty_fully_accounted_outline() -> None:
    result = _build(DoclingDocument(name="empty").export_to_dict())

    assert result["outline_mode"] == "pages"
    assert result["sections"] == []
    assert result["units"] == []
    assert set(result["coverage"].values()) == {0}


@pytest.mark.parametrize(
    ("data", "file_id", "source_revision", "message"),
    [
        ({}, "", SYNTHETIC_REVISION, "file ID is required"),
        ({}, "paper", {}, "Source revision must identify"),
        ({}, "paper", {"pdf_sha256": "", "docling_sha256": "b" * 64}, "Source revision must identify"),
        ([], "paper", SYNTHETIC_REVISION, "must be an object"),
    ],
)
def test_build_rejects_missing_identity_or_non_object_input(data, file_id, source_revision, message) -> None:
    from lab.errors import InvalidInput

    native = DoclingDocument(name="valid").export_to_dict() if data == {} else data
    with pytest.raises(InvalidInput, match=message):
        build_document_map(native, file_id=file_id, source_revision=source_revision)


def _table_document_data() -> dict[str, object]:
    document = DoclingDocument(name="table")
    document.add_table(TableData(num_rows=0, num_cols=0, table_cells=[]))
    return document.export_to_dict()


@pytest.mark.parametrize(
    ("caption_ref", "message"),
    [
        ("#/tables/0", "caption reference has an invalid target"),
        ("#/texts/77", "caption reference cannot be resolved"),
    ],
)
def test_caption_reference_must_resolve_to_a_text_item(caption_ref, message) -> None:
    from lab.errors import CorruptData

    data = _table_document_data()
    data["tables"][0]["captions"] = [{"$ref": caption_ref}]

    with pytest.raises(CorruptData, match=message):
        _build(data)


def test_duplicate_native_item_reference_fails_as_corrupt_data() -> None:
    from lab.errors import CorruptData

    document = DoclingDocument(name="duplicate")
    document.add_text(label="text", text="one")
    document.add_text(label="text", text="two")
    data = document.export_to_dict()
    data["texts"][1]["self_ref"] = data["texts"][0]["self_ref"]

    with pytest.raises(CorruptData):
        _build(data)


def test_revision_and_every_identity_change_with_file_identity_or_source_bytes() -> None:
    data = _document()
    base = build_document_map(data, file_id="paper", source_revision=SYNTHETIC_REVISION)
    variants = [
        build_document_map(data, file_id="other-paper", source_revision=SYNTHETIC_REVISION),
        build_document_map(data, file_id="paper", source_revision={**SYNTHETIC_REVISION, "pdf_sha256": "c" * 64}),
        build_document_map(data, file_id="paper", source_revision={**SYNTHETIC_REVISION, "docling_sha256": "c" * 64}),
    ]

    def identities(record: dict[str, object]) -> set[str]:
        sections = []
        pending = list(record["sections"])
        while pending:
            section = pending.pop()
            sections.append(section["id"])
            pending.extend(section["children"])
        return {record["revision"], *sections, *(unit["id"] for unit in record["units"])}

    for variant in variants:
        assert identities(base).isdisjoint(identities(variant))
        assert _outline(variant["sections"]) == _outline(base["sections"])
