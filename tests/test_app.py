"""Pengujian antarmuka Streamlit (AppTest) dan pipeline build_draft."""

from __future__ import annotations

from datetime import date
import io
import json
from pathlib import Path
import sys

from PIL import Image
import pytest
from streamlit.testing.v1 import AppTest

from core import database, ocr_engine, storage
from ui import tab_input

_APP_PATH = Path(__file__).resolve().parent.parent / "app.py"
_CORPUS_PATH = Path(__file__).resolve().parent / "fixtures" / "receipt_corpus.json"
_UI_MODULES = ("ui.common", "ui.tab_input", "ui.tab_history", "ui.tab_reports")


def _reset_ui_modules() -> None:
    for mod in _UI_MODULES:
        sys.modules.pop(mod, None)


@pytest.fixture()
def app_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Mengisolasi NOTALENS_DATA_DIR ke tmp_path dan memuat ulang modul ui."""
    monkeypatch.setenv("NOTALENS_DATA_DIR", str(tmp_path))
    _reset_ui_modules()
    yield tmp_path
    _reset_ui_modules()


def _make_app() -> AppTest:
    return AppTest.from_file(str(_APP_PATH), default_timeout=30)


def _rgba_png_bytes(size: tuple[int, int] = (400, 600)) -> bytes:
    img = Image.new("RGBA", size, (255, 255, 255, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_empty_database_shows_empty_states(app_env: Path) -> None:
    at = _make_app()
    at.run()
    assert not at.exception

    info_texts = " ".join(el.value for el in at.info)
    assert "Belum ada transaksi" in info_texts
    # Bagian backup tetap dirender agar restore selalu tersedia.
    assert any(btn.label == "Siapkan backup .zip" for btn in at.button)


def test_manual_input_persists_to_db(app_env: Path) -> None:
    at = _make_app()
    at.run()
    assert not at.exception

    at.text_input(key="inp_manual_name").set_value("Kopi Susu Gula Aren")
    at.selectbox(key="inp_manual_category").set_value("Makanan & Minuman")
    at.number_input(key="inp_manual_amount").set_value(25000)
    at.text_area(key="inp_manual_notes").set_value("Catatan uji")

    submit_btn = next(b for b in at.button if b.label == "Simpan transaksi")
    submit_btn.click().run()
    assert not at.exception

    db_path = app_env / storage.DB_FILENAME
    assert db_path.is_file()
    conn = database.connect(db_path)
    try:
        rows = database.list_expenses(conn)
        assert len(rows) == 1
        exp = rows[0]
        assert exp.item_name == "Kopi Susu Gula Aren"
        assert exp.category == "Makanan & Minuman"
        assert exp.amount == 25000
        assert exp.input_source == "manual"
        assert exp.notes == "Catatan uji"
    finally:
        conn.close()


def test_seeded_rows_with_missing_receipt_render_cleanly(app_env: Path) -> None:
    db_path = app_env / storage.DB_FILENAME
    today = date.today()
    conn = database.connect(db_path)
    try:
        missing_id = database.insert_expense(
            conn,
            expense_date=today.isoformat(),
            item_name="Belanja Mingguan",
            category="Belanja Harian",
            amount=150000,
            input_source="screenshot",
            receipt_path="receipts/2026-12/missing.jpg",
            notes="Foto hilang",
            today=today,
        )
        storage.save_new_expense(
            conn,
            app_env,
            expense_date=today.isoformat(),
            item_name="Bensin Pertamax",
            category="Transportasi",
            amount=50000,
            input_source="manual",
            today=today,
        )
    finally:
        conn.close()

    at = _make_app()
    at.run()
    assert not at.exception

    # Pilih baris yang memiliki receipt_path hilang (di urutan kedua karena id lebih kecil).
    at.selectbox(key="hist_select_id").set_value(missing_id).run()
    assert not at.exception

    info_texts = " ".join(el.value for el in at.info)
    assert "File gambar nota tidak ditemukan" in info_texts
    assert len(at.metric) >= 5


def test_edit_and_delete_expense_via_ui(app_env: Path) -> None:
    db_path = app_env / storage.DB_FILENAME
    today = date.today()
    conn = database.connect(db_path)
    try:
        eid = storage.save_new_expense(
            conn,
            app_env,
            expense_date=today.isoformat(),
            item_name="Item Awal",
            category="Belanja Harian",
            amount=20000,
            input_source="manual",
            today=today,
        )
    finally:
        conn.close()

    at = _make_app()
    at.run()
    assert not at.exception

    # Edit transaksi
    at.text_input(key=f"hist_edit_name_{eid}").set_value("Item Revisi")
    at.number_input(key=f"hist_edit_amount_{eid}").set_value(35000)
    save_btn = next(b for b in at.button if b.label == "Simpan perubahan")
    save_btn.click().run()
    assert not at.exception

    conn = database.connect(db_path)
    try:
        updated = database.get_expense(conn, eid)
        assert updated is not None
        assert updated.item_name == "Item Revisi"
        assert updated.amount == 35000
    finally:
        conn.close()

    # Hapus transaksi (dengan konfirmasi)
    at.button(key=f"hist_del_ask_{eid}").click().run()
    assert not at.exception
    at.button(key=f"hist_del_yes_{eid}").click().run()
    assert not at.exception

    conn = database.connect(db_path)
    try:
        assert database.get_expense(conn, eid) is None
    finally:
        conn.close()


def test_build_draft_success_and_error_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    corpus = json.loads(_CORPUS_PATH.read_text(encoding="utf-8"))
    sample = next(
        item
        for item in corpus["samples"]
        if item["expected"].get("amount") and item["expected"].get("item_name")
    )
    png_bytes = _rgba_png_bytes()

    monkeypatch.setattr(ocr_engine, "extract_lines", lambda _img: list(sample["lines"]))
    draft = tab_input.build_draft(png_bytes, "nota.png", "screenshot")
    assert draft["source"] == "screenshot"
    assert draft["ocr_failed"] is False
    assert len(draft["jpeg"]) <= storage.MAX_RECEIPT_BYTES
    assert draft["result"].amount == sample["expected"]["amount"]
    assert draft["result"].item_name == sample["expected"]["item_name"]

    def _boom(_img: bytes) -> list[str]:
        raise RuntimeError("OCR crash simulated")

    monkeypatch.setattr(ocr_engine, "extract_lines", _boom)
    failed_draft = tab_input.build_draft(png_bytes, "nota.png", "camera")
    assert failed_draft["ocr_failed"] is True
    assert failed_draft["lines"] == []
    assert failed_draft["result"].amount is None

    with pytest.raises(storage.ImageValidationError):
        tab_input.build_draft(b"bukan gambar valid", "fake.jpg", "screenshot")


def test_draft_review_confirm_save_persists_to_db(app_env: Path) -> None:
    today = date.today()
    jpeg = storage.compress_receipt_image(_rgba_png_bytes(), filename="nota.png")
    draft_id = "testdraft123"
    draft = {
        "id": draft_id,
        "source": "screenshot",
        "jpeg": jpeg,
        "result": tab_input.models.DraftResult(
            expense_date=today.isoformat(),
            item_name="",
            category="Belanja Harian",
            amount=None,
        ),
        "lines": ["TOTAL 45.500"],
        "ocr_failed": False,
    }

    at = _make_app()
    at.session_state["inp_draft"] = draft
    at.run()
    assert not at.exception

    at.text_input(key=f"inp_draft_name_{draft_id}").set_value("Indomaret Uji")
    at.number_input(key=f"inp_draft_amount_{draft_id}").set_value(45500)
    confirm_btn = next(b for b in at.button if b.label == "Konfirmasi Simpan")
    confirm_btn.click().run()
    assert not at.exception

    assert "inp_draft" not in at.session_state
    db_path = app_env / storage.DB_FILENAME
    conn = database.connect(db_path)
    try:
        rows = database.list_expenses(conn)
        assert len(rows) == 1
        exp = rows[0]
        assert exp.item_name == "Indomaret Uji"
        assert exp.amount == 45500
        assert exp.input_source == "screenshot"
        assert exp.receipt_path is not None
        assert (app_env / exp.receipt_path).is_file()
    finally:
        conn.close()


def test_image_uploaders_enforce_15mb_limit(app_env: Path) -> None:
    db_path = app_env / storage.DB_FILENAME
    today = date.today()
    conn = database.connect(db_path)
    try:
        eid = storage.save_new_expense(
            conn,
            app_env,
            expense_date=today.isoformat(),
            item_name="Item Uji Upload",
            category="Belanja Harian",
            amount=10000,
            input_source="manual",
            today=today,
        )
    finally:
        conn.close()

    at = _make_app()
    at.run()
    assert not at.exception

    at.radio(key="inp_method").set_value("Upload Gambar").run()
    assert not at.exception

    uploaders = {
        el.proto.id.split("-")[-1]: el.proto.max_upload_size_mb
        for el in at.get("file_uploader")
    }
    assert uploaders["inp_up_0"] == storage.MAX_UPLOAD_MB
    assert uploaders[f"hist_edit_photo_{eid}"] == storage.MAX_UPLOAD_MB
    assert uploaders["rep_zip_0"] == 512


def test_csv_cache_reuses_result_and_invalidates_on_clear(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ui import common

    common.clear_data_cache()
    db_path = tmp_path / storage.DB_FILENAME
    today = date.today()
    conn = database.connect(db_path)
    try:
        storage.save_new_expense(
            conn,
            tmp_path,
            expense_date=today.isoformat(),
            item_name="Nasi Goreng",
            category="Makanan & Minuman",
            amount=18000,
            input_source="manual",
            today=today,
        )
    finally:
        conn.close()

    calls = 0
    orig_iter = database.iter_all_expenses

    def _counting_iter(*args, **kwargs):
        nonlocal calls
        calls += 1
        return orig_iter(*args, **kwargs)

    monkeypatch.setattr(database, "iter_all_expenses", _counting_iter)
    sig = (None, None, None, None, "")

    first = common.cached_expenses_csv(str(db_path), sig)
    second = common.cached_expenses_csv(str(db_path), sig)
    assert first == second
    assert b"Nasi Goreng" in first
    assert calls == 1

    common.clear_data_cache()
    third = common.cached_expenses_csv(str(db_path), sig)
    assert third == first
    assert calls == 2
