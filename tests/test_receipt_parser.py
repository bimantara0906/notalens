"""Uji akurasi >= 90% nominal & >= 85% tanggal pada receipt_corpus.json."""

from __future__ import annotations

from datetime import date
import io
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
import pytest

from core.models import AMOUNT_MAX, AMOUNT_MIN, CATEGORIES, DEFAULT_CATEGORY
from core.ocr_engine import extract_lines, group_boxes_into_lines
from core.receipt_parser import (
    extract_amount,
    extract_date,
    extract_item_name,
    guess_category,
    normalize_amount,
    parse_receipt,
)

CORPUS_PATH = Path(__file__).parent / "fixtures" / "receipt_corpus.json"


def _load_corpus() -> dict:
    with CORPUS_PATH.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def test_corpus_structure_and_accuracy() -> None:
    corpus = _load_corpus()
    samples = corpus["samples"]
    assert len(samples) >= 24

    ids = [sample["id"] for sample in samples]
    assert len(ids) == len(set(ids)), "ID sampel korpus harus unik"

    today = date.fromisoformat(corpus["today"])
    amount_misses: list[str] = []
    date_misses: list[str] = []

    for sample in samples:
        result = parse_receipt(sample["lines"], today=today)
        expected = sample["expected"]
        assert result.category in CATEGORIES
        assert result.amount is None or (AMOUNT_MIN <= result.amount <= AMOUNT_MAX)

        if result.amount != expected["amount"]:
            amount_misses.append(
                f"{sample['id']} (got={result.amount}, expected={expected['amount']})"
            )
        if result.expense_date != expected["expense_date"]:
            date_misses.append(
                f"{sample['id']} (got={result.expense_date}, expected={expected['expense_date']})"
            )

    amount_acc = (len(samples) - len(amount_misses)) / len(samples)
    date_acc = (len(samples) - len(date_misses)) / len(samples)

    assert amount_acc >= 0.90, (
        f"Akurasi nominal {amount_acc:.2%} < 90%; miss: {amount_misses}"
    )
    assert date_acc >= 0.85, (
        f"Akurasi tanggal {date_acc:.2%} < 85%; miss: {date_misses}"
    )


@pytest.mark.parametrize(
    "lines",
    [
        [],
        [""],
        ["   "],
        ["@@@###"],
        ["Rp"],
        ["Rp 99.999.999.999"],
        ["x" * 5000],
        ["☕🧾✨ こんにちは", "Rp 15.000"],
    ],
)
def test_parse_receipt_edge_inputs_no_exception(lines: list[str]) -> None:
    result = parse_receipt(lines, today=date(2026, 12, 28))
    assert result.category in CATEGORIES
    assert result.amount is None or (AMOUNT_MIN <= result.amount <= AMOUNT_MAX)


@pytest.mark.parametrize(
    ("token", "expected"),
    [
        ("Rp 25.000", 25000),
        ("25.000,00", 25000),
        ("Rp12.345,50", 12346),
        ("12.345,49", 12345),
        ("1,250,000.00", 1250000),
        ("25.000,-", 25000),
        ("IDR 7.500", 7500),
    ],
)
def test_normalize_amount_rules(token: str, expected: int) -> None:
    assert normalize_amount(token) == expected


def test_extract_amount_exclusions() -> None:
    lines = [
        "TOKO CONTOH",
        "SUBTOTAL 100.000",
        "TOTAL TUNAI 100.000",
        "TOTAL KEMBALI 20.000",
        "TOTAL 1234567890",
        "TOTAL 2.000.000.000",
    ]
    assert extract_amount(lines) is None


@pytest.mark.parametrize(
    "line",
    [
        "24 Des 2026",
        "24 Desember 2026",
        "24 Dec 2026",
        "24/12/26",
        "2026-12-24",
        "24.12.2026",
    ],
)
def test_extract_date_formats(line: str) -> None:
    assert extract_date([line], today=date(2026, 12, 28)) == "2026-12-24"


def test_extract_date_future_and_invalid_fallback_to_today() -> None:
    today = date(2026, 12, 28)
    assert extract_date(["05/01/2027"], today=today) == "2026-12-28"
    assert extract_date(["31/02/2026"], today=today) == "2026-12-28"


def test_guess_category_word_boundaries() -> None:
    assert guess_category("", ["TOTAL 10.000"]) == DEFAULT_CATEGORY
    assert guess_category("SPBU PERTAMINA", ["SPBU PERTAMINA"]) == "Transportasi"


def test_extract_item_name_skips_headers_and_reads_label() -> None:
    assert (
        extract_item_name(["STRUK PEMBELIAN", "JL. CONTOH NO. 1", "TOKO CONTOH"])
        == "TOKO CONTOH"
    )
    assert (
        extract_item_name(["SUCCESS", "TOKO LAUNDRY CONTOH", "25/12/2026"])
        == "TOKO LAUNDRY CONTOH"
    )
    assert (
        extract_item_name(["Pembayaran Berhasil", "Merchant: Kopi Dummy"])
        == "Kopi Dummy"
    )


def test_group_boxes_into_lines_synthetic() -> None:
    assert group_boxes_into_lines(None) == []
    assert group_boxes_into_lines([]) == []

    # Dua kotak pada baris sama (urut kanan lalu kiri) + satu kotak baris baru (>50% tinggi).
    boxes = [
        [[[200, 10], [320, 10], [320, 30], [200, 30]], "25.000", 0.99],
        [[[10, 14], [100, 14], [100, 34], [10, 34]], "TOTAL", 0.99],
        [[[10, 50], [150, 50], [150, 70], [10, 70]], "24/12/2026", 0.99],
    ]
    assert group_boxes_into_lines(boxes) == ["TOTAL 25.000", "24/12/2026"]


def test_extract_lines_invalid_bytes_returns_empty() -> None:
    assert extract_lines(b"not an image") == []


def test_extract_lines_and_parse_integration() -> None:
    pytest.importorskip("rapidocr_onnxruntime")

    try:
        font = ImageFont.load_default(size=40)
        img = Image.new("RGB", (1200, 600), "white")
        draw = ImageDraw.Draw(img)
        draw.text((60, 80), "TOKO DUMMY", fill="black", font=font)
        draw.text((60, 200), "24/12/2026", fill="black", font=font)
        draw.text((60, 320), "TOTAL 25.000", fill="black", font=font)
    except TypeError:
        img = Image.new("RGB", (400, 200), "white")
        draw = ImageDraw.Draw(img)
        draw.text((20, 25), "TOKO DUMMY", fill="black")
        draw.text((20, 70), "24/12/2026", fill="black")
        draw.text((20, 115), "TOTAL 25.000", fill="black")
        img = img.resize((1200, 600))

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    lines = extract_lines(buf.getvalue())
    # RapidOCR pada font default Pillow dapat menggabungkan spasi (mis. "TOTAL25.000").
    assert any("TOTAL" in line.upper() for line in lines)

    draft = parse_receipt(lines, today=date(2026, 12, 28))
    assert draft.expense_date == "2026-12-24"
    assert draft.category in CATEGORIES
    assert draft.amount is None or (AMOUNT_MIN <= draft.amount <= AMOUNT_MAX)
