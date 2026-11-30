"""Every checked-in retrieval gold set stays loadable against its tracked, hash-registered public PDF."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))

from evals.retrieval.manifest import load_manifest


EVALS = REPO / "evals/retrieval"
GOLD_SETS = sorted(EVALS.glob("*.v1.json"))


@pytest.mark.parametrize("gold_set", GOLD_SETS, ids=lambda path: path.name)
def test_checked_in_gold_set_loads_with_its_registered_pdf(gold_set: Path):
    loaded = load_manifest(gold_set, REPO)
    assert loaded.source_bytes.startswith(b"%PDF-")
    assert gold_set.name in (EVALS / "README.md").read_text(encoding="utf-8"), "README lists every gold set"


def test_each_registered_pdf_has_exactly_one_gold_set():
    registry = json.loads((REPO / "docs/eval_pdf_selection.json").read_text(encoding="utf-8"))
    sources = [json.loads(path.read_text(encoding="utf-8"))["source"]["path"] for path in GOLD_SETS]
    assert sorted(sources) == sorted(entry["path"] for entry in registry["files"])
