"""Helper bersama untuk modul antarmuka Streamlit NotaLens."""

from __future__ import annotations

from datetime import date
import os
from pathlib import Path
from typing import Any

import streamlit as st

from core import database, models, ocr_engine, storage

PROJECT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("NOTALENS_DATA_DIR") or PROJECT_DIR / "app_data")
DB_PATH = DATA_DIR / storage.DB_FILENAME

MIN_DATE = date(1900, 1, 1)

FIELD_LABELS: dict[str, str] = {
    "expense_date": "Tanggal",
    "item_name": "Nama transaksi",
    "category": "Kategori",
    "amount": "Nominal",
    "notes": "Catatan",
    "input_source": "Sumber",
}

SOURCE_LABELS: dict[str, str] = {
    "manual": "Manual",
    "camera": "Kamera",
    "screenshot": "Screenshot/Upload",
}


def format_rupiah(amount: int) -> str:
    """Memformat bilangan bulat Rupiah menjadi 'Rp 12.345' atau '-Rp 1.000'."""
    if amount < 0:
        return f"-Rp {abs(amount):,}".replace(",", ".")
    return f"Rp {amount:,}".replace(",", ".")


def show_validation_errors(err: models.ValidationError) -> None:
    """Menampilkan satu pesan st.error untuk setiap field yang gagal validasi."""
    if not err.errors:
        st.error(str(err))
        return
    for field, message in err.errors.items():
        label = FIELD_LABELS.get(field, field)
        st.error(f"**{label}:** {message}")


def set_flash(kind: str, message: str) -> None:
    """Menyimpan notifikasi lintas rerun di session_state."""
    st.session_state["flash"] = (kind, message)


def show_flash() -> None:
    """Menampilkan dan menghapus notifikasi flash bila tersedia."""
    flash = st.session_state.pop("flash", None)
    if not flash:
        return
    kind, message = flash
    if kind == "success":
        st.success(message)
    elif kind == "warning":
        st.warning(message)
    else:
        st.error(message)


@st.cache_resource(show_spinner=False)
def get_ocr_engine() -> Any:
    """Menyimpan instance RapidOCR di cache resource Streamlit lintas rerun."""
    return ocr_engine.get_engine()


@st.cache_data(show_spinner=False, ttl=300)
def cached_expenses_csv(
    db_path: str,
    filter_sig: tuple[str | None, str | None, str | None, str | None, str],
) -> bytes:
    """Menghasilkan byte CSV transaksi terfilter dengan cache lintas rerun."""
    start_date, end_date, category, input_source, search = filter_sig
    flt = database.ExpenseFilter(
        start_date=start_date,
        end_date=end_date,
        category=category,
        input_source=input_source,
        search=search,
    )
    conn = database.connect(Path(db_path))
    try:
        return storage.expenses_csv_bytes(database.iter_all_expenses(conn, flt))
    finally:
        conn.close()


@st.cache_data(show_spinner=False, ttl=300)
def cached_category_csv(
    db_path: str,
    period_label: str,
    start_iso: str,
    end_iso: str,
) -> bytes:
    """Menghasilkan byte CSV rekap kategori dengan cache lintas rerun."""
    conn = database.connect(Path(db_path))
    try:
        cat_rows = database.category_summary(
            conn, date.fromisoformat(start_iso), date.fromisoformat(end_iso)
        )
        return storage.category_summary_csv_bytes(period_label, cat_rows)
    finally:
        conn.close()


def clear_data_cache() -> None:
    """Menghapus cache CSV setiap kali data transaksi berubah."""
    cached_expenses_csv.clear()
    cached_category_csv.clear()
