"""Filter, paginasi, edit/ganti nota, hapus, preview, & CSV transaksi."""

from __future__ import annotations

from datetime import date
import math
from pathlib import Path
import sqlite3

import streamlit as st

from core import database, models, storage
from ui.common import (
    MIN_DATE,
    SOURCE_LABELS,
    cached_expenses_csv,
    clear_data_cache,
    format_rupiah,
    set_flash,
    show_validation_errors,
)

_PAGE_SIZE = 50
_PERIOD_ALL = "Semua"
_PERIOD_WEEK = "Minggu Ini"
_PERIOD_MONTH = "Bulan Ini"
_PERIOD_CUSTOM = "Rentang Kustom"
_FILTER_ALL = "Semua"


def _reset_filters() -> None:
    st.session_state["hist_period"] = _PERIOD_ALL
    st.session_state["hist_category"] = _FILTER_ALL
    st.session_state["hist_source"] = _FILTER_ALL
    st.session_state["hist_search"] = ""
    st.session_state["hist_page"] = 1
    st.session_state.pop("hist_custom_dates", None)


def _build_filter(today: date) -> database.ExpenseFilter:
    period = st.session_state.get("hist_period", _PERIOD_ALL)
    start_str: str | None = None
    end_str: str | None = None

    if period == _PERIOD_WEEK:
        s, e = database.week_bounds(today)
        start_str, end_str = s.isoformat(), e.isoformat()
    elif period == _PERIOD_MONTH:
        s, e = database.month_bounds(today)
        start_str, end_str = s.isoformat(), e.isoformat()
    elif period == _PERIOD_CUSTOM:
        custom_val = st.session_state.get("hist_custom_dates")
        if isinstance(custom_val, (tuple, list)) and len(custom_val) == 2:
            d1, d2 = custom_val
            if isinstance(d1, date) and isinstance(d2, date):
                start_str, end_str = min(d1, d2).isoformat(), max(d1, d2).isoformat()

    cat_val = st.session_state.get("hist_category", _FILTER_ALL)
    category = None if cat_val == _FILTER_ALL else cat_val

    src_val = st.session_state.get("hist_source", _FILTER_ALL)
    input_source = None if src_val == _FILTER_ALL else src_val

    search = st.session_state.get("hist_search", "")

    return database.ExpenseFilter(
        start_date=start_str,
        end_date=end_str,
        category=category,
        input_source=input_source,
        search=search,
    )


def _format_expense_option(exp: models.Expense) -> str:
    return f"#{exp.id} · {exp.expense_date} · {exp.item_name} · {format_rupiah(exp.amount)}"


def _render_detail(
    conn: sqlite3.Connection,
    data_dir: Path,
    exp: models.Expense,
    today: date,
) -> None:
    st.divider()
    st.subheader(f"Detail & Edit Transaksi #{exp.id}")

    col_preview, col_edit = st.columns([1, 2])
    with col_preview:
        st.markdown("**Lampiran Foto Nota**")
        if exp.receipt_path:
            receipt_file = data_dir / exp.receipt_path
            if receipt_file.is_file():
                st.image(str(receipt_file), width="stretch")
            else:
                st.info("File gambar nota tidak ditemukan")
        else:
            st.caption("Tidak ada foto nota terlampir.")

    try:
        cur_date = date.fromisoformat(exp.expense_date)
    except ValueError:
        cur_date = today
    cur_date = max(MIN_DATE, min(today, cur_date))
    cat_idx = (
        models.CATEGORIES.index(exp.category)
        if exp.category in models.CATEGORIES
        else 0
    )

    with col_edit:
        st.caption(
            f"Sumber input (tetap): **{SOURCE_LABELS.get(exp.input_source, exp.input_source)}**"
        )
        with st.form(f"hist_edit_form_{exp.id}"):
            e_date = st.date_input(
                "Tanggal",
                value=cur_date,
                min_value=MIN_DATE,
                max_value=today,
                format="DD/MM/YYYY",
                key=f"hist_edit_date_{exp.id}",
            )
            e_name = st.text_input(
                "Nama transaksi / merchant",
                value=exp.item_name,
                max_chars=models.ITEM_NAME_MAX,
                key=f"hist_edit_name_{exp.id}",
            )
            e_cat = st.selectbox(
                "Kategori",
                options=models.CATEGORIES,
                index=cat_idx,
                key=f"hist_edit_cat_{exp.id}",
            )
            e_amount = st.number_input(
                "Nominal (Rp)",
                min_value=models.AMOUNT_MIN,
                max_value=models.AMOUNT_MAX,
                value=exp.amount,
                step=1000,
                key=f"hist_edit_amount_{exp.id}",
            )
            e_notes = st.text_area(
                "Catatan (opsional)",
                value=exp.notes or "",
                max_chars=models.NOTES_MAX,
                key=f"hist_edit_notes_{exp.id}",
            )
            new_photo = st.file_uploader(
                "Ganti / tambah foto nota (opsional, maks 15 MB)",
                type=["jpg", "jpeg", "png", "webp"],
                max_upload_size=storage.MAX_UPLOAD_MB,
                key=f"hist_edit_photo_{exp.id}",
            )
            remove_photo = False
            if exp.receipt_path:
                remove_photo = st.checkbox(
                    "Lepas foto nota",
                    key=f"hist_edit_remove_photo_{exp.id}",
                )
            save_clicked = st.form_submit_button("Simpan perubahan", type="primary")

        if save_clicked:
            new_jpeg: bytes | None = None
            if new_photo is not None:
                try:
                    new_jpeg = storage.compress_receipt_image(
                        new_photo.getvalue(), filename=new_photo.name
                    )
                except storage.ImageValidationError as exc:
                    st.error(str(exc))
                    return

            date_str = e_date.isoformat() if isinstance(e_date, date) else ""
            amt_val: int | None = int(e_amount) if e_amount is not None else None
            try:
                storage.save_expense_update(
                    conn,
                    data_dir,
                    exp.id,
                    expense_date=date_str,
                    item_name=e_name or "",
                    category=e_cat,
                    amount=amt_val,  # type: ignore[arg-type]
                    notes=e_notes,
                    new_receipt_jpeg=new_jpeg,
                    remove_receipt=remove_photo if new_jpeg is None else False,
                    today=today,
                )
            except models.ValidationError as exc:
                show_validation_errors(exc)
            except LookupError as exc:
                st.error(str(exc))
            else:
                clear_data_cache()
                st.session_state.pop("hist_confirm_delete", None)
                set_flash("success", f"Transaksi **#{exp.id}** berhasil diperbarui.")
                st.rerun()

        if st.session_state.get("hist_confirm_delete") == exp.id:
            st.warning(
                f"Yakin ingin menghapus transaksi **#{exp.id} — {exp.item_name}** "
                f"({format_rupiah(exp.amount)})? Tindakan ini tidak dapat dibatalkan."
            )
            c_yes, c_no = st.columns(2)
            with c_yes:
                if st.button(
                    "Ya, hapus",
                    type="primary",
                    key=f"hist_del_yes_{exp.id}",
                ):
                    try:
                        storage.delete_expense_with_receipt(conn, data_dir, exp.id)
                    except LookupError as exc:
                        st.error(str(exc))
                    else:
                        clear_data_cache()
                        st.session_state.pop("hist_confirm_delete", None)
                        set_flash("success", f"Transaksi **#{exp.id}** berhasil dihapus.")
                        st.rerun()
            with c_no:
                if st.button("Batal", key=f"hist_del_no_{exp.id}"):
                    st.session_state.pop("hist_confirm_delete", None)
                    st.rerun()
        else:
            if st.button("Hapus transaksi", key=f"hist_del_ask_{exp.id}"):
                st.session_state["hist_confirm_delete"] = exp.id
                st.rerun()


def render(conn: sqlite3.Connection, data_dir: Path) -> None:
    """Merender tab Riwayat transaksi (filter, tabel, paginasi, edit/hapus, CSV)."""
    today = date.today()
    total_all, _ = database.summarize(conn)
    if total_all == 0:
        st.info("Belum ada transaksi. Tambahkan lewat tab Input.")
        return

    with st.expander("Filter & Pencarian", expanded=True):
        c1, c2, c3, c4 = st.columns([1.2, 1.4, 1.2, 1.8])
        with c1:
            period = st.selectbox(
                "Periode",
                options=[_PERIOD_ALL, _PERIOD_WEEK, _PERIOD_MONTH, _PERIOD_CUSTOM],
                key="hist_period",
            )
        with c2:
            st.selectbox(
                "Kategori",
                options=[_FILTER_ALL, *models.CATEGORIES],
                key="hist_category",
            )
        with c3:
            st.selectbox(
                "Sumber",
                options=[_FILTER_ALL, *models.INPUT_SOURCES],
                format_func=lambda v: _FILTER_ALL
                if v == _FILTER_ALL
                else SOURCE_LABELS.get(v, v),
                key="hist_source",
            )
        with c4:
            st.text_input(
                "Cari nama / catatan",
                placeholder="Ketik kata kunci...",
                key="hist_search",
            )

        if period == _PERIOD_CUSTOM:
            st.date_input(
                "Rentang tanggal (Mulai – Akhir)",
                value=(),
                min_value=MIN_DATE,
                max_value=today,
                format="DD/MM/YYYY",
                key="hist_custom_dates",
            )

        st.button("Reset filter", on_click=_reset_filters, key="hist_reset_btn")

    flt = _build_filter(today)
    filter_sig = (
        flt.start_date,
        flt.end_date,
        flt.category,
        flt.input_source,
        (flt.search or "").strip(),
    )
    if st.session_state.get("hist_filter_sig") != filter_sig:
        st.session_state["hist_filter_sig"] = filter_sig
        st.session_state["hist_page"] = 1

    count, total_amount = database.summarize(conn, flt)
    m1, m2, m3 = st.columns([1, 1.2, 1.2])
    with m1:
        st.metric("Jumlah Transaksi", f"{count:,}".replace(",", "."))
    with m2:
        st.metric("Total Pengeluaran", format_rupiah(total_amount))
    with m3:
        csv_bytes = (
            cached_expenses_csv(str(data_dir / storage.DB_FILENAME), filter_sig)
            if count > 0
            else b""
        )
        st.download_button(
            "Unduh CSV transaksi",
            data=csv_bytes,
            file_name=storage.expenses_csv_filename(today),
            mime="text/csv",
            on_click="ignore",
            disabled=count == 0,
            key="hist_csv_btn",
        )

    if count == 0:
        st.info("Tidak ada transaksi yang cocok dengan filter saat ini.")
        st.button(
            "Reset filter",
            on_click=_reset_filters,
            key="hist_reset_empty_btn",
        )
        return

    total_pages = max(1, math.ceil(count / _PAGE_SIZE))
    current_page = min(max(1, int(st.session_state.get("hist_page", 1))), total_pages)
    if total_pages > 1:
        page = int(
            st.number_input(
                f"Halaman (dari {total_pages})",
                min_value=1,
                max_value=total_pages,
                value=current_page,
                step=1,
                key="hist_page",
            )
        )
    else:
        page = 1

    expenses = database.list_expenses(conn, flt, page=page, page_size=_PAGE_SIZE)
    rows = [
        {
            "Tanggal": exp.expense_date,
            "Nama": exp.item_name,
            "Kategori": exp.category,
            "Nominal": format_rupiah(exp.amount),
            "Sumber": SOURCE_LABELS.get(exp.input_source, exp.input_source),
            "Nota": "📎" if exp.receipt_path else "",
            "Catatan": exp.notes or "",
        }
        for exp in expenses
    ]
    st.dataframe(rows, hide_index=True, width="stretch")

    exp_map = {exp.id: exp for exp in expenses}
    selected_id = st.selectbox(
        "Pilih transaksi untuk pratinjau / edit / hapus",
        options=[exp.id for exp in expenses],
        format_func=lambda eid: _format_expense_option(exp_map[eid]),
        key="hist_select_id",
    )
    if selected_id in exp_map:
        _render_detail(conn, data_dir, exp_map[selected_id], today)
