"""Entrypoint utama aplikasi Streamlit NotaLens (Fase Major 1)."""

from __future__ import annotations

import sqlite3

import streamlit as st

from core import database, storage
from ui import tab_history, tab_input, tab_reports
from ui.common import DATA_DIR, DB_PATH, show_flash

st.set_page_config(page_title="NotaLens", page_icon="🧾", layout="wide")
st.title("🧾 NotaLens")
st.caption("Pencatat pengeluaran harian lokal & offline.")

try:
    conn = database.connect(DB_PATH)
except (RuntimeError, sqlite3.DatabaseError) as exc:
    st.error(f"Gagal membuka database lokal: {exc}")
    st.stop()

try:
    if not st.session_state.get("_pruned"):
        try:
            storage.prune_old_receipts(conn, DATA_DIR)
        except Exception as exc:
            st.warning(f"Pembersihan otomatis foto nota lama gagal: {exc}")
        st.session_state["_pruned"] = True

    show_flash()

    t_input, t_history, t_reports = st.tabs(["Input", "Riwayat", "Laporan"])
    with t_input:
        tab_input.render(conn, DATA_DIR)
    with t_history:
        tab_history.render(conn, DATA_DIR)
    with t_reports:
        tab_reports.render(conn, DATA_DIR)
finally:
    conn.close()
