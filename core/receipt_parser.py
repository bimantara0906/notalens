"""Regex & heuristik 1 struk = 1 baris total transaksi."""

from __future__ import annotations

from datetime import date
from functools import lru_cache
import json
from pathlib import Path
import re
from typing import Any

from core.models import (
    AMOUNT_MAX,
    AMOUNT_MIN,
    DEFAULT_CATEGORY,
    ITEM_NAME_MAX,
    DraftResult,
)

_DEFAULT_KEYWORDS_PATH = (
    Path(__file__).resolve().parent / "assets" / "category_keywords.json"
)

_MONTH_MAP: dict[str, int] = {
    "JAN": 1,
    "JANUARI": 1,
    "JANUARY": 1,
    "FEB": 2,
    "FEBRUARI": 2,
    "FEBRUARY": 2,
    "MAR": 3,
    "MARET": 3,
    "MARCH": 3,
    "APR": 4,
    "APRIL": 4,
    "MEI": 5,
    "MAY": 5,
    "JUN": 6,
    "JUNI": 6,
    "JUNE": 6,
    "JUL": 7,
    "JULI": 7,
    "JULY": 7,
    "AGU": 8,
    "AGT": 8,
    "AGS": 8,
    "AGUSTUS": 8,
    "AUG": 8,
    "AUGUST": 8,
    "SEP": 9,
    "SEPT": 9,
    "SEPTEMBER": 9,
    "OKT": 10,
    "OKTOBER": 10,
    "OCT": 10,
    "OCTOBER": 10,
    "NOV": 11,
    "NOVEMBER": 11,
    "NOPEMBER": 11,
    "DES": 12,
    "DESEMBER": 12,
    "DEC": 12,
    "DECEMBER": 12,
}

# Pola tanggal dievaluasi pada teks uppercase agar mudah diporting ke Dart (paritas M-03).
_DATE_ISO_RE = re.compile(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)")
_DATE_NUM_RE = re.compile(r"(?<!\d)(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4}|\d{2})(?!\d)")
_DATE_TEXT_RE = re.compile(r"(?<!\d)(\d{1,2})[\s\-]+([A-Z]+)\.?[\s\-]+(\d{4})(?!\d)")
_TIME_RE = re.compile(r"(?<!\d)\d{1,2}:\d{2}(?::\d{2})?(?!\d)")

_AMOUNT_TOKEN_RE = re.compile(
    r"(?<![\w.,])((?:RP|IDR)\.?\s*)?(\d{1,3}(?:[.,]\d{3})+|\d+)([.,]\d{2})?(,-)?(?!\w)"
)
_RP_TOKEN_RE = re.compile(r"(?<![A-Z0-9])(?:RP|IDR)\.?(?:\s|\d|$)")

_EXCLUSION_KEYWORDS: tuple[str, ...] = (
    "TUNAI",
    "CASH",
    "KEMBALI",
    "CHANGE",
    "HEMAT",
    "DISKON",
    "DISC",
    "POTONGAN",
    "PPN",
    "TAX",
    "SUBTOTAL",
    "SUB TOTAL",
    "NPWP",
)
_PHONE_RE = re.compile(r"(?<![\d.,])0\d{1,3}[\s\-)]*\d{3,4}[\s\-]?\d{3,5}(?![\d.,])")

_TOTAL_KEYWORDS: tuple[str, ...] = (
    "GRAND TOTAL",
    "TOTAL BAYAR",
    "TOTAL BELANJA",
    "TOTAL PEMBAYARAN",
    "JUMLAH BAYAR",
    "HARGA JUAL",
    "TOTAL",
)
_TOTAL_BOUNDARY_RE = re.compile(r"(?<![A-Z])TOTAL(?![A-Z])")

_STATUS_KEYWORDS: tuple[str, ...] = (
    "BERHASIL",
    "SUKSES",
    "SUCCESS",
    "TOTAL TRANSAKSI",
    "TOTAL PEMBAYARAN",
    "NOMINAL",
)

_ITEM_LABEL_RE = re.compile(
    r"^(?:NAMA\s+)?(MERCHANT|TUJUAN|PENERIMA)(?!\s*(?:ID|PAN)\b)\s*[:\-]?\s*(.*)$"
)
_ITEM_SKIP_CONTAINS: tuple[str, ...] = (
    "STRUK",
    "RECEIPT",
    "BERHASIL",
    "SUKSES",
    "SUCCESS",
    "TELP",
    "NPWP",
)
_ITEM_SKIP_PREFIXES: tuple[str, ...] = ("JL.", "JL ", "JALAN")
_LETTER_RE = re.compile(r"[A-Z]")


@lru_cache(maxsize=1)
def _load_default_keywords() -> dict[str, Any]:
    with _DEFAULT_KEYWORDS_PATH.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    return data if isinstance(data, dict) else {}


def load_category_keywords(path: Path | None = None) -> dict[str, Any]:
    """Memuat kamus kata kunci kategori bersama lintas fase."""
    if path is None:
        return _load_default_keywords()
    with Path(path).open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    return data if isinstance(data, dict) else {}


def _clean_lines(lines: list[str] | Any) -> list[str]:
    if not isinstance(lines, (list, tuple)):
        return []
    cleaned: list[str] = []
    for raw in lines:
        if not isinstance(raw, str):
            continue
        stripped = raw.strip()
        if stripped:
            cleaned.append(stripped)
    return cleaned


def _safe_date(year: int, month: int, day: int, today: date) -> str | None:
    try:
        candidate = date(year, month, day)
    except ValueError:
        return None
    if candidate > today:
        return None
    return candidate.isoformat()


def _has_date_match(upper_line: str) -> bool:
    if _DATE_ISO_RE.search(upper_line) or _DATE_NUM_RE.search(upper_line):
        return True
    for match in _DATE_TEXT_RE.finditer(upper_line):
        if match.group(2) in _MONTH_MAP:
            return True
    return False


def extract_date(lines: list[str], today: date | None = None) -> str:
    """Mengekstrak tanggal transaksi pertama yang valid dan <= today."""
    local_today = today if today is not None else date.today()
    for line in _clean_lines(lines):
        upper = line.upper()

        for match in _DATE_ISO_RE.finditer(upper):
            year, month, day = (
                int(match.group(1)),
                int(match.group(2)),
                int(match.group(3)),
            )
            found = _safe_date(year, month, day, local_today)
            if found is not None:
                return found

        for match in _DATE_NUM_RE.finditer(upper):
            day, month, year = (
                int(match.group(1)),
                int(match.group(2)),
                int(match.group(3)),
            )
            if year < 100:
                year += 2000
            found = _safe_date(year, month, day, local_today)
            if found is not None:
                return found

        for match in _DATE_TEXT_RE.finditer(upper):
            month_token = match.group(2)
            month = _MONTH_MAP.get(month_token)
            if month is None:
                continue
            day, year = int(match.group(1)), int(match.group(3))
            found = _safe_date(year, month, day, local_today)
            if found is not None:
                return found

    return local_today.isoformat()


def _parse_amount_match(match: re.Match[str]) -> int | None:
    prefix = match.group(1)
    int_part = match.group(2)
    cents_part = match.group(3)

    has_prefix = prefix is not None
    has_sep = "." in int_part or "," in int_part

    digits = int_part.replace(".", "").replace(",", "")
    if not digits:
        return None
    if not has_prefix and not has_sep and len(digits) >= 7:
        return None

    value = int(digits)
    if cents_part is not None:
        cents = int(cents_part[1:])
        if cents >= 50:
            value += 1

    if value < AMOUNT_MIN or value > AMOUNT_MAX:
        return None
    return value


def normalize_amount(token: str) -> int | None:
    """Menormalisasi satu token nominal Rupiah menjadi bilangan bulat."""
    if not isinstance(token, str):
        return None
    stripped = token.strip().upper()
    if not stripped:
        return None
    match = _AMOUNT_TOKEN_RE.fullmatch(stripped)
    if match is None:
        return None
    return _parse_amount_match(match)


def _is_excluded_amount_line(upper: str) -> bool:
    for kw in _EXCLUSION_KEYWORDS:
        if kw in upper:
            return True
    if "+62" in upper or _PHONE_RE.search(upper):
        return True
    if _has_date_match(upper) or _TIME_RE.search(upper):
        return True
    return False


def _line_amount_candidates(upper: str) -> list[tuple[int, bool]]:
    candidates: list[tuple[int, bool]] = []
    for match in _AMOUNT_TOKEN_RE.finditer(upper):
        value = _parse_amount_match(match)
        if value is not None:
            candidates.append((value, match.group(1) is not None))
    return candidates


def _matches_total_keyword(upper: str, keyword: str) -> bool:
    if keyword == "TOTAL":
        return _TOTAL_BOUNDARY_RE.search(upper) is not None
    return keyword in upper


def extract_amount(lines: list[str]) -> int | None:
    """Mengekstrak satu nominal total transaksi Rupiah (1..1_000_000_000)."""
    cleaned = _clean_lines(lines)
    if not cleaned:
        return None

    uppers = [line.upper() for line in cleaned]
    excluded = [_is_excluded_amount_line(u) for u in uppers]
    candidates_per_line = [
        [] if is_excl else _line_amount_candidates(u)
        for u, is_excl in zip(uppers, excluded)
    ]

    # 1. Prioritas kata kunci struk cetak (ambil kandidat paling kanan per baris).
    for keyword in _TOTAL_KEYWORDS:
        values: list[int] = []
        for idx, upper in enumerate(uppers):
            if excluded[idx] or not candidates_per_line[idx]:
                continue
            if _matches_total_keyword(upper, keyword):
                values.append(candidates_per_line[idx][-1][0])
        if values:
            return max(values)

    # 2. Prioritas screenshot pembayaran: nominal berprefiks Rp/IDR <= 3 baris dari status.
    status_indices = [
        idx
        for idx, upper in enumerate(uppers)
        if any(kw in upper for kw in _STATUS_KEYWORDS)
    ]
    if status_indices:
        nearby_prefixed: list[int] = []
        for idx, cands in enumerate(candidates_per_line):
            if not cands:
                continue
            if any(abs(idx - s_idx) <= 3 for s_idx in status_indices):
                for value, is_prefixed in cands:
                    if is_prefixed:
                        nearby_prefixed.append(value)
        if nearby_prefixed:
            return max(nearby_prefixed)

    # 3. Fallback: nominal berprefiks Rp/IDR terbesar yang lolos filter eksklusi.
    all_prefixed = [
        value
        for cands in candidates_per_line
        for value, is_prefixed in cands
        if is_prefixed
    ]
    if all_prefixed:
        return max(all_prefixed)

    return None


def extract_item_name(lines: list[str]) -> str:
    """Mengekstrak nama merchant/transaksi (maks 120 karakter, fallback '')."""
    cleaned = _clean_lines(lines)
    if not cleaned:
        return ""

    # 1. Cari label Merchant / Tujuan / Penerima pada seluruh baris.
    for idx, line in enumerate(cleaned):
        upper = line.upper()
        match = _ITEM_LABEL_RE.match(upper)
        if match is None:
            continue
        remainder = line[match.start(2) :].strip()
        if remainder:
            return remainder[:ITEM_NAME_MAX]
        if idx + 1 < len(cleaned):
            next_line = cleaned[idx + 1]
            if next_line and _ITEM_LABEL_RE.match(next_line.upper()) is None:
                return next_line[:ITEM_NAME_MAX]

    # 2. Fallback: baris non-generik pertama dari 5 baris teratas.
    for line in cleaned[:5]:
        upper = line.upper()
        if len(_LETTER_RE.findall(upper)) < 3:
            continue
        if any(token in upper for token in _ITEM_SKIP_CONTAINS):
            continue
        if upper.startswith(_ITEM_SKIP_PREFIXES):
            continue
        if (
            _has_date_match(upper)
            or _TIME_RE.search(upper)
            or _RP_TOKEN_RE.search(upper)
        ):
            continue
        return line[:ITEM_NAME_MAX]

    return ""


def _match_category_text(
    upper_text: str, category_entries: list[tuple[str, list[str]]]
) -> str | None:
    if not upper_text:
        return None
    for category, kw_list in category_entries:
        for raw_kw in kw_list:
            kw = raw_kw.strip().upper()
            if not kw:
                continue
            pattern = r"(?<![A-Z0-9])" + re.escape(kw) + r"(?![A-Z0-9])"
            if re.search(pattern, upper_text):
                return category
    return None


def guess_category(
    item_name: str,
    lines: list[str],
    keywords: dict[str, Any] | None = None,
) -> str:
    """Menebak kategori transaksi memakai kamus kata kunci dengan batas kata."""
    kw_map = keywords if keywords is not None else load_category_keywords()
    fallback = kw_map.get("fallback", DEFAULT_CATEGORY)
    if not isinstance(fallback, str) or not fallback:
        fallback = DEFAULT_CATEGORY

    category_entries = [
        (cat, vals)
        for cat, vals in kw_map.items()
        if cat != "fallback" and isinstance(vals, list)
    ]

    item_upper = item_name.upper() if isinstance(item_name, str) else ""
    matched = _match_category_text(item_upper, category_entries)
    if matched is not None:
        return matched

    full_text_upper = "\n".join(_clean_lines(lines)).upper()
    matched = _match_category_text(full_text_upper, category_entries)
    if matched is not None:
        return matched

    return fallback


def parse_receipt(
    lines: list[str],
    today: date | None = None,
    keywords: dict[str, Any] | None = None,
) -> DraftResult:
    """Mengubah daftar baris teks OCR menjadi satu DraftResult siap review."""
    local_today = today if today is not None else date.today()
    cleaned = _clean_lines(lines)
    kw_map = keywords if keywords is not None else load_category_keywords()

    expense_date = extract_date(cleaned, today=local_today)
    item_name = extract_item_name(cleaned)
    amount = extract_amount(cleaned)
    category = guess_category(item_name, cleaned, keywords=kw_map)

    return DraftResult(
        expense_date=expense_date,
        item_name=item_name,
        category=category,
        amount=amount,
    )
