"""Uji kesamaan byte aset bersama antara Fase 1 dan Fase 2 (PRD RK-04)."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_category_keywords_identical() -> None:
    src = ROOT / "core" / "assets" / "category_keywords.json"
    dst = ROOT / "mobile_android" / "assets" / "rules" / "category_keywords.json"
    assert dst.is_file()
    assert src.read_bytes() == dst.read_bytes()


def test_receipt_corpus_identical() -> None:
    src = ROOT / "tests" / "fixtures" / "receipt_corpus.json"
    dst = ROOT / "mobile_android" / "test" / "fixtures" / "receipt_corpus.json"
    assert dst.is_file()
    assert src.read_bytes() == dst.read_bytes()
