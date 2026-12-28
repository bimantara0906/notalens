"""Konstanta kategori, validasi, dataclass Expense & helper waktu."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
import re
import sqlite3
from typing import Any

CATEGORIES: tuple[str, ...] = (
    "Makanan & Minuman",
    "Belanja Harian",
    "Transportasi",
    "Tagihan & Utilitas",
    "Kesehatan",
    "Pendidikan",
    "Hiburan",
    "Lainnya",
)
DEFAULT_CATEGORY: str = "Belanja Harian"

INPUT_SOURCES: tuple[str, ...] = ("manual", "camera", "screenshot")

AMOUNT_MIN: int = 1
AMOUNT_MAX: int = 1_000_000_000
ITEM_NAME_MAX: int = 120
NOTES_MAX: int = 500

EXPECTED_COLUMNS: tuple[str, ...] = (
    "id",
    "expense_date",
    "item_name",
    "category",
    "amount",
    "input_source",
    "receipt_path",
    "notes",
    "created_at",
    "updated_at",
)

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class ValidationError(ValueError):
    """Kumpulan kesalahan validasi field pengeluaran."""

    def __init__(self, errors: dict[str, str]) -> None:
        self.errors = dict(errors)
        message = "; ".join(f"{field}: {msg}" for field, msg in self.errors.items())
        super().__init__(message or "Data pengeluaran tidak valid.")


def now_utc_iso() -> str:
    """Mengembalikan timestamp UTC saat ini dalam format YYYY-MM-DDTHH:MM:SSZ."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def validate_input_source(input_source: Any) -> str:
    """Memvalidasi sumber input transaksi."""
    if not isinstance(input_source, str) or input_source not in INPUT_SOURCES:
        raise ValidationError(
            {
                "input_source": (
                    f"Sumber input harus salah satu dari: {', '.join(INPUT_SOURCES)}."
                )
            }
        )
    return input_source


def validate_expense_fields(
    expense_date: Any,
    item_name: Any,
    category: Any,
    amount: Any,
    notes: Any,
    today: date | None = None,
) -> dict[str, Any]:
    """Memvalidasi dan membersihkan field transaksi; mengumpulkan seluruh error sekaligus."""
    local_today = today if today is not None else date.today()
    errors: dict[str, str] = {}
    cleaned_date = ""
    cleaned_name = ""
    cleaned_category = ""
    cleaned_amount = 0
    cleaned_notes: str | None = None

    if not isinstance(expense_date, str) or not _DATE_RE.match(expense_date):
        errors["expense_date"] = "Format tanggal harus YYYY-MM-DD."
    else:
        try:
            parsed_date = date.fromisoformat(expense_date)
        except ValueError:
            errors["expense_date"] = "Tanggal tidak valid pada kalender."
        else:
            if parsed_date > local_today:
                errors["expense_date"] = (
                    "Tanggal transaksi tidak boleh melebihi hari ini."
                )
            else:
                cleaned_date = expense_date

    if not isinstance(item_name, str):
        errors["item_name"] = "Nama transaksi harus berupa teks."
    else:
        stripped = item_name.strip()
        if not stripped:
            errors["item_name"] = "Nama transaksi wajib diisi."
        elif len(stripped) > ITEM_NAME_MAX:
            errors["item_name"] = f"Nama transaksi maksimal {ITEM_NAME_MAX} karakter."
        else:
            cleaned_name = stripped

    if not isinstance(category, str) or category not in CATEGORIES:
        errors["category"] = "Kategori harus salah satu dari 8 kategori baku."
    else:
        cleaned_category = category

    if isinstance(amount, bool) or not isinstance(amount, int):
        errors["amount"] = "Nominal harus berupa bilangan bulat Rupiah."
    elif amount < AMOUNT_MIN or amount > AMOUNT_MAX:
        errors["amount"] = (
            f"Nominal harus berada di antara {AMOUNT_MIN:,} dan {AMOUNT_MAX:,} Rupiah."
        )
    else:
        cleaned_amount = amount

    if notes is None:
        cleaned_notes = None
    elif not isinstance(notes, str):
        errors["notes"] = "Catatan harus berupa teks."
    else:
        stripped_notes = notes.strip()
        if len(stripped_notes) > NOTES_MAX:
            errors["notes"] = f"Catatan maksimal {NOTES_MAX} karakter."
        else:
            cleaned_notes = stripped_notes if stripped_notes else None

    if errors:
        raise ValidationError(errors)

    return {
        "expense_date": cleaned_date,
        "item_name": cleaned_name,
        "category": cleaned_category,
        "amount": cleaned_amount,
        "notes": cleaned_notes,
    }


@dataclass(frozen=True)
class Expense:
    """Representasi satu baris tabel expenses di SQLite."""

    id: int
    expense_date: str
    item_name: str
    category: str
    amount: int
    input_source: str
    receipt_path: str | None
    notes: str | None
    created_at: str
    updated_at: str

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Expense:
        return cls(
            id=int(row["id"]),
            expense_date=str(row["expense_date"]),
            item_name=str(row["item_name"]),
            category=str(row["category"]),
            amount=int(row["amount"]),
            input_source=str(row["input_source"]),
            receipt_path=row["receipt_path"],
            notes=row["notes"],
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )


@dataclass(frozen=True)
class DraftResult:
    """Hasil ekstraksi 1 struk = 1 baris draft (wajib direview pengguna)."""

    expense_date: str
    item_name: str
    category: str
    amount: int | None

