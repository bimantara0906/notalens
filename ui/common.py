"""Helper bersama untuk modul antarmuka Streamlit NotaLens."""

from __future__ import annotations

from datetime import date
import os
from pathlib import Path

import streamlit as st

from core import models, storage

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
