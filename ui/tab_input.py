"""Form manual, kamera/upload, & Form Review Draft OCR."""

from __future__ import annotations

from datetime import date
from pathlib import Path
import sqlite3
from typing import Any
import uuid

import streamlit as st

from core import models, ocr_engine, receipt_parser, storage
from ui.common import (
    MIN_DATE,
    SOURCE_LABELS,
    clear_data_cache,
    format_rupiah,
    get_ocr_engine,
    set_flash,
    show_validation_errors,
)

_METHOD_MANUAL = "Teks Manual"
_METHOD_CAMERA = "Foto Kamera"
_METHOD_UPLOAD = "Upload Gambar"


def build_draft(data: bytes, filename: str | None, source: str) -> dict[str, Any]:
    """Mengompres gambar nota, menjalankan OCR, dan mem-parse menjadi draft siap review.

    Fungsi ini bebas dari pemanggilan Streamlit agar mudah diuji secara terisolasi.
    ImageValidationError dibiarkan naik ke pemanggil.
    """
    jpeg = storage.compress_receipt_image(data, filename=filename)
    ocr_failed = False
    try:
        lines = ocr_engine.extract_lines(jpeg)
    except Exception:
        lines = []
        ocr_failed = True
    result = receipt_parser.parse_receipt(lines)
    return {
        "id": uuid.uuid4().hex,
        "source": source,
        "jpeg": jpeg,
        "result": result,
        "lines": lines,
        "ocr_failed": ocr_failed,
    }


def _clear_draft() -> None:
    st.session_state.pop("inp_draft", None)
    st.session_state.pop("inp_draft_file_id", None)
    st.session_state.pop("inp_draft_errors", None)
    st.session_state["inp_draft_saving"] = False


def _mark_draft_saving() -> None:
    st.session_state["inp_draft_saving"] = True


def _parse_draft_date(raw: str, today: date) -> date:
    try:
        parsed = date.fromisoformat(raw)
    except ValueError:
        return today
    if parsed < MIN_DATE:
        return MIN_DATE
    if parsed > today:
        return today
    return parsed


def _render_manual_form(conn: sqlite3.Connection, data_dir: Path) -> None:
    today = date.today()
    with st.form("inp_manual_form", clear_on_submit=True):
        col_date, col_cat = st.columns(2)
        with col_date:
            exp_date = st.date_input(
                "Tanggal",
                value=today,
                min_value=MIN_DATE,
                max_value=today,
                format="DD/MM/YYYY",
                key="inp_manual_date",
            )
        with col_cat:
            category = st.selectbox(
                "Kategori",
                options=models.CATEGORIES,
                index=models.CATEGORIES.index(models.DEFAULT_CATEGORY),
                key="inp_manual_category",
            )

        item_name = st.text_input(
            "Nama transaksi / merchant",
            max_chars=models.ITEM_NAME_MAX,
            placeholder="Contoh: Makan siang Warung Padang",
            key="inp_manual_name",
        )
        amount = st.number_input(
            "Nominal (Rp)",
            min_value=models.AMOUNT_MIN,
            max_value=models.AMOUNT_MAX,
            value=None,
            step=1000,
            key="inp_manual_amount",
        )
        notes = st.text_area(
            "Catatan (opsional)",
            max_chars=models.NOTES_MAX,
            key="inp_manual_notes",
        )
        submitted = st.form_submit_button("Simpan transaksi", type="primary")

    if submitted:
        date_str = exp_date.isoformat() if isinstance(exp_date, date) else ""
        amt_val: int | None = int(amount) if amount is not None else None
        try:
            storage.save_new_expense(
                conn,
                data_dir,
                expense_date=date_str,
                item_name=item_name or "",
                category=category,
                amount=amt_val,  # type: ignore[arg-type]
                input_source="manual",
                notes=notes,
                today=today,
            )
        except models.ValidationError as exc:
            show_validation_errors(exc)
        else:
            clear_data_cache()
            set_flash(
                "success",
                f"Transaksi **{item_name.strip()}** ({format_rupiah(amt_val or 0)}) berhasil disimpan.",
            )
            st.rerun()


def _handle_incoming_file(uploaded: Any, source: str) -> None:
    if uploaded is None:
        return
    file_id = getattr(uploaded, "file_id", None)
    if file_id and file_id == st.session_state.get("inp_draft_file_id"):
        return

    with st.spinner("Mengompres & membaca nota..."):
        try:
            get_ocr_engine()
            draft = build_draft(
                uploaded.getvalue(),
                getattr(uploaded, "name", None),
                source,
            )
        except storage.ImageValidationError as exc:
            _clear_draft()
            st.error(str(exc))
            return

    st.session_state["inp_draft"] = draft
    st.session_state["inp_draft_file_id"] = file_id
    st.session_state.pop("inp_draft_errors", None)
    st.session_state["inp_draft_saving"] = False


def _render_draft_review(conn: sqlite3.Connection, data_dir: Path) -> None:
    draft: dict[str, Any] | None = st.session_state.get("inp_draft")
    if not draft:
        return

    st.divider()
    source_label = SOURCE_LABELS.get(draft["source"], draft["source"])
    st.subheader(f"Review Draft Nota ({source_label})")
    st.caption(
        "Periksa dan koreksi hasil pembacaan OCR di bawah sebelum menekan **Konfirmasi Simpan**. "
        "Data belum disimpan ke database."
    )

    result: models.DraftResult = draft["result"]
    missing_fields: list[str] = []
    if not result.item_name.strip():
        missing_fields.append("Nama transaksi")
    if result.amount is None:
        missing_fields.append("Nominal")

    if draft["ocr_failed"]:
        st.warning(
            "Pembacaan OCR gagal pada gambar ini. Silakan isi data transaksi secara manual di bawah."
        )
    elif missing_fields:
        st.warning(
            f"Beberapa kolom wajib belum terdeteksi otomatis: **{', '.join(missing_fields)}**. "
            "Mohon lengkapi terlebih dahulu."
        )

    saved_errors: models.ValidationError | None = st.session_state.pop(
        "inp_draft_errors", None
    )
    if saved_errors is not None:
        show_validation_errors(saved_errors)

    col_img, col_form = st.columns([1, 2])
    with col_img:
        kb = len(draft["jpeg"]) / 1024
        st.image(
            draft["jpeg"],
            caption=f"Pratinjau terkompresi ({kb:.1f} KB)",
            width="stretch",
        )
        with st.expander("Teks OCR mentah"):
            if draft["lines"]:
                st.code("\n".join(draft["lines"]), language=None)
            else:
                st.info("Tidak ada teks yang terbaca dari gambar.")

    today = date.today()
    draft_id = draft["id"]
    default_date = _parse_draft_date(result.expense_date, today)
    default_cat_idx = (
        models.CATEGORIES.index(result.category)
        if result.category in models.CATEGORIES
        else models.CATEGORIES.index(models.DEFAULT_CATEGORY)
    )

    with col_form:
        with st.form(f"inp_draft_form_{draft_id}"):
            d_date = st.date_input(
                "Tanggal",
                value=default_date,
                min_value=MIN_DATE,
                max_value=today,
                format="DD/MM/YYYY",
                key=f"inp_draft_date_{draft_id}",
            )
            d_name = st.text_input(
                "Nama transaksi / merchant",
                value=result.item_name,
                max_chars=models.ITEM_NAME_MAX,
                key=f"inp_draft_name_{draft_id}",
            )
            d_cat = st.selectbox(
                "Kategori",
                options=models.CATEGORIES,
                index=default_cat_idx,
                key=f"inp_draft_cat_{draft_id}",
            )
            d_amount = st.number_input(
                "Nominal (Rp)",
                min_value=models.AMOUNT_MIN,
                max_value=models.AMOUNT_MAX,
                value=result.amount if result.amount is not None else None,
                step=1000,
                key=f"inp_draft_amount_{draft_id}",
            )
            d_notes = st.text_area(
                "Catatan (opsional)",
                max_chars=models.NOTES_MAX,
                key=f"inp_draft_notes_{draft_id}",
            )
            st.form_submit_button(
                "Konfirmasi Simpan",
                type="primary",
                disabled=st.session_state.get("inp_draft_saving", False),
                on_click=_mark_draft_saving,
            )

        if st.button("Batal", key=f"inp_draft_cancel_{draft_id}"):
            _clear_draft()
            st.session_state["inp_nonce"] = st.session_state.get("inp_nonce", 0) + 1
            st.rerun()

    # on_click men-set inp_draft_saving=True sebelum render sehingga form_submit_button
    # tampil disabled (anti-double-submit) dan return False; proses simpan dipicu dari flag ini.
    if st.session_state.get("inp_draft_saving", False):
        date_str = d_date.isoformat() if isinstance(d_date, date) else ""
        amt_val: int | None = int(d_amount) if d_amount is not None else None
        try:
            storage.save_new_expense(
                conn,
                data_dir,
                expense_date=date_str,
                item_name=d_name or "",
                category=d_cat,
                amount=amt_val,  # type: ignore[arg-type]
                input_source=draft["source"],
                notes=d_notes,
                receipt_jpeg=draft["jpeg"],
                today=today,
            )
        except models.ValidationError as exc:
            st.session_state["inp_draft_errors"] = exc
        else:
            saved_name = (d_name or "").strip()
            clear_data_cache()
            _clear_draft()
            st.session_state["inp_nonce"] = st.session_state.get("inp_nonce", 0) + 1
            set_flash(
                "success",
                f"Transaksi **{saved_name}** ({format_rupiah(amt_val or 0)}) berhasil disimpan beserta foto nota.",
            )
        finally:
            st.session_state["inp_draft_saving"] = False
        st.rerun()


def render(conn: sqlite3.Connection, data_dir: Path) -> None:
    """Merender tab Input pengeluaran (manual, kamera, upload + review draft)."""
    nonce = st.session_state.setdefault("inp_nonce", 0)
    method = st.radio(
        "Metode input",
        options=[_METHOD_MANUAL, _METHOD_CAMERA, _METHOD_UPLOAD],
        horizontal=True,
        key="inp_method",
    )

    if method == _METHOD_MANUAL:
        _render_manual_form(conn, data_dir)
    elif method == _METHOD_CAMERA:
        cam_file = st.camera_input(
            "Potret struk / nota",
            key=f"inp_cam_{nonce}",
        )
        st.caption(
            "Kamera browser hanya tersedia pada `localhost` / `127.0.0.1` atau `HTTPS`. "
            "Jika izin kamera ditolak atau kamera tidak tersedia, gunakan **Upload Gambar** atau **Teks Manual**."
        )
        _handle_incoming_file(cam_file, "camera")
    else:
        up_file = st.file_uploader(
            "Unggah gambar nota atau screenshot bukti bayar (maks 15 MB)",
            type=["jpg", "jpeg", "png", "webp"],
            max_upload_size=storage.MAX_UPLOAD_MB,
            key=f"inp_up_{nonce}",
        )
        _handle_incoming_file(up_file, "screenshot")

    _render_draft_review(conn, data_dir)
