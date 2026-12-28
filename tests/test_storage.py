"""Uji kompresi <= 300KB, RGBA, long screenshot, CSV, & rollback .zip."""

from __future__ import annotations

import csv
from datetime import date, datetime
import hashlib
import io
import os
from pathlib import Path
import re
import sqlite3
import zipfile

from PIL import Image
import pytest

from core import database, storage

TODAY = date(2026, 12, 27)


def _make_jpeg_bytes(size: tuple[int, int], *, noise: bool = False, quality: int = 90) -> bytes:
    if noise:
        raw = os.urandom(size[0] * size[1] * 3)
        img = Image.frombytes("RGB", size, raw)
    else:
        img = Image.new("RGB", size, (120, 160, 200))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _seed_data_dir(data_dir: Path) -> list[dict]:
    conn = database.connect(data_dir / "expenses.db")
    try:
        jpeg = _make_jpeg_bytes((200, 150))
        storage.save_new_expense(
            conn,
            data_dir,
            expense_date="2026-12-20",
            item_name="Kopi Kenangan",
            category="Makanan & Minuman",
            amount=35000,
            input_source="camera",
            notes="es kopi",
            receipt_jpeg=jpeg,
            today=TODAY,
        )
        storage.save_new_expense(
            conn,
            data_dir,
            expense_date="2026-12-21",
            item_name="Pertamina",
            category="Transportasi",
            amount=50000,
            input_source="manual",
            notes=None,
            receipt_jpeg=None,
            today=TODAY,
        )
        return [
            dict(r)
            for r in conn.execute("SELECT * FROM expenses ORDER BY id").fetchall()
        ]
    finally:
        conn.close()


def _receipt_hashes(data_dir: Path) -> dict[str, str]:
    receipts_dir = data_dir / "receipts"
    if not receipts_dir.is_dir():
        return {}
    return {
        p.relative_to(data_dir).as_posix(): _sha256(p)
        for p in sorted(receipts_dir.rglob("*"))
        if p.is_file()
    }


def _make_zip_bytes(entries: list[tuple[str, bytes]]) -> io.BytesIO:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in entries:
            zf.writestr(name, content)
    buf.seek(0)
    return buf


def _minimal_db_bytes(tmp_path: Path, name: str = "valid.db") -> bytes:
    p = tmp_path / name
    c = database.connect(p)
    c.close()
    return p.read_bytes()


# --- Kompresi & validasi gambar ---


def test_compress_noise_image_under_300kb_and_resized() -> None:
    src = _make_jpeg_bytes((2000, 1500), noise=True, quality=95)
    out = storage.compress_receipt_image(src, filename="nota.jpg")
    assert len(out) <= storage.MAX_RECEIPT_BYTES
    with Image.open(io.BytesIO(out)) as img:
        assert img.format == "JPEG"
        assert max(img.size) <= 1280


def test_compress_rgba_and_palette_transparency_to_white() -> None:
    rgba = Image.new("RGBA", (100, 100), (0, 0, 0, 0))
    buf_rgba = io.BytesIO()
    rgba.save(buf_rgba, format="PNG")
    out_rgba = storage.compress_receipt_image(buf_rgba.getvalue(), "a.png")
    with Image.open(io.BytesIO(out_rgba)) as res:
        assert res.mode == "RGB"
        assert all(c >= 245 for c in res.getpixel((0, 0)))

    pal = Image.new("P", (100, 100), 0)
    pal.putpalette([0, 0, 0] + [255, 0, 0] * 255)
    pal.info["transparency"] = 0
    buf_pal = io.BytesIO()
    pal.save(buf_pal, format="PNG", transparency=0)
    out_pal = storage.compress_receipt_image(buf_pal.getvalue(), "p.png")
    with Image.open(io.BytesIO(out_pal)) as res_p:
        assert res_p.mode == "RGB"
        assert all(c >= 245 for c in res_p.getpixel((0, 0)))


def test_compress_long_screenshot_exif_and_small_image() -> None:
    long_img = Image.new("RGB", (1080, 5000), (240, 240, 240))
    buf_long = io.BytesIO()
    long_img.save(buf_long, format="PNG")
    out_long = storage.compress_receipt_image(buf_long.getvalue(), "long.png")
    with Image.open(io.BytesIO(out_long)) as res:
        w, h = res.size
        assert w <= 800
        assert h <= 3200

    exif_img = Image.new("RGB", (200, 100), (10, 20, 30))
    exif = Image.Exif()
    exif[0x0112] = 6  # Rotate 90 CW
    buf_exif = io.BytesIO()
    exif_img.save(buf_exif, format="JPEG", exif=exif)
    out_exif = storage.compress_receipt_image(buf_exif.getvalue(), "rot.jpg")
    with Image.open(io.BytesIO(out_exif)) as res_exif:
        assert res_exif.size == (100, 200)

    small_bytes = _make_jpeg_bytes((320, 240))
    out_small = storage.compress_receipt_image(small_bytes, "small.jpg")
    with Image.open(io.BytesIO(out_small)) as res_small:
        assert res_small.size == (320, 240)


@pytest.mark.parametrize(
    "data,filename",
    [
        (b"\xff\xd8\xff" + b"\x00" * (storage.MAX_UPLOAD_BYTES + 1), "big.jpg"),
        (b"hello", "bad.jpg"),
        (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRbroken", "trunc.png"),
        (_make_jpeg_bytes((50, 50)), "anim.gif"),
        (b"", "empty.jpg"),
    ],
)
def test_validate_image_rejections(data: bytes, filename: str) -> None:
    with pytest.raises(storage.ImageValidationError):
        storage.compress_receipt_image(data, filename=filename)


def test_write_receipt_file_format_and_oversize(tmp_path: Path) -> None:
    rel = storage.write_receipt_file(tmp_path, _make_jpeg_bytes((60, 60)), "2026-12-27")
    assert re.match(r"^receipts/\d{4}-\d{2}/[0-9a-f-]{36}\.jpg$", rel)
    assert (tmp_path / rel).is_file()

    with pytest.raises(ValueError):
        storage.write_receipt_file(
            tmp_path, b"x" * (storage.MAX_RECEIPT_BYTES + 1), "2026-12-27"
        )


# --- CSV ---


def test_expenses_csv_bom_formula_sanitization_and_quoting(tmp_path: Path) -> None:
    conn = database.connect(tmp_path / "expenses.db")
    try:
        prefixes = ["=", "+", "-", "@", "\t", "\r"]
        for i, pfx in enumerate(prefixes):
            database.insert_expense(
                conn,
                expense_date="2026-12-01",
                item_name=f"{pfx}SUM(A1)",
                category="Lainnya",
                amount=1000 + i,
                input_source="manual",
                notes=f'{pfx}note, "quoted"\nline2',
                receipt_path="receipts/2026-12/x.jpg" if i == 0 else None,
                today=TODAY,
            )
        raw_bytes = storage.expenses_csv_bytes(database.iter_all_expenses(conn))
        assert raw_bytes.startswith(b"\xef\xbb\xbf")

        rows = list(csv.reader(io.StringIO(raw_bytes.decode("utf-8-sig"))))
        assert rows[0] == [
            "id",
            "expense_date",
            "item_name",
            "category",
            "amount",
            "input_source",
            "has_receipt",
            "receipt_path",
            "notes",
            "created_at",
            "updated_at",
        ]
        # \t dan \r bisa terpotong oleh validate_expense_fields.strip(), jadi cek nilai DB langsung.
        db_items = {e.id: e.item_name for e in database.iter_all_expenses(conn)}
        for row in rows[1:]:
            eid = int(row[0])
            db_name = db_items[eid]
            assert not db_name.startswith("'")
            if db_name[0] in ("=", "+", "-", "@", "\t", "\r"):
                assert row[2] == "'" + db_name
            assert row[6] in ("0", "1")
            if row[7]:
                assert row[6] == "1"
            else:
                assert row[6] == "0"
    finally:
        conn.close()


def test_category_summary_csv_and_filenames() -> None:
    raw = storage.category_summary_csv_bytes(
        "2026-12",
        [
            {
                "category": "Makanan & Minuman",
                "transaction_count": 2,
                "total_amount": 45200,
                "pct_tenths": 452,
            }
        ],
    )
    assert raw.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"))))
    assert rows == [
        ["period_label", "category", "transaction_count", "total_amount", "percentage"],
        ["2026-12", "Makanan & Minuman", "2", "45200", "45.2"],
    ]
    assert storage.expenses_csv_filename(date(2026, 12, 27)) == "expenses_20261227.csv"
    assert (
        storage.category_csv_filename(date(2026, 12, 27))
        == "category_summary_20261227.csv"
    )
    assert (
        storage.backup_zip_filename(datetime(2026, 12, 27, 9, 5, 3))
        == "expense_backup_20261227_090503.zip"
    )


# --- Backup .zip export / import / rollback ---


def test_export_and_import_zip_roundtrip_and_missing_receipt(tmp_path: Path) -> None:
    src_dir = tmp_path / "src_data"
    orig_rows = _seed_data_dir(src_dir)
    orig_hashes = _receipt_hashes(src_dir)

    # Tambahkan baris dengan receipt_path fisik hilang (FR-06).
    conn = database.connect(src_dir / "expenses.db")
    try:
        database.insert_expense(
            conn,
            expense_date="2026-12-22",
            item_name="Missing Receipt",
            category="Lainnya",
            amount=12000,
            input_source="manual",
            receipt_path="receipts/2026-12/missing.jpg",
            today=TODAY,
        )
        orig_rows = [
            dict(r)
            for r in conn.execute("SELECT * FROM expenses ORDER BY id").fetchall()
        ]
        zip_path = tmp_path / "backup.zip"
        storage.export_backup_zip(conn, src_dir, zip_path)
    finally:
        conn.close()

    with zipfile.ZipFile(zip_path, "r") as zf:
        names = set(zf.namelist())
    assert names == {"expenses.db"} | set(orig_hashes.keys())
    assert all("\\" not in n for n in names)

    dst_dir = tmp_path / "dst_data"
    storage.import_backup_zip(zip_path, dst_dir)
    dst_conn = database.connect(dst_dir / "expenses.db")
    try:
        restored_rows = [
            dict(r)
            for r in dst_conn.execute("SELECT * FROM expenses ORDER BY id").fetchall()
        ]
    finally:
        dst_conn.close()

    assert restored_rows == orig_rows
    assert _receipt_hashes(dst_dir) == orig_hashes
    assert not (dst_dir / storage.STAGING_DIRNAME).exists()
    assert not (dst_dir / storage.BACKUP_OLD_DIRNAME).exists()


def _assert_untouched(data_dir: Path, orig_rows: list[dict], orig_hashes: dict[str, str]) -> None:
    conn = database.connect(data_dir / "expenses.db")
    try:
        cur_rows = [
            dict(r)
            for r in conn.execute("SELECT * FROM expenses ORDER BY id").fetchall()
        ]
    finally:
        conn.close()
    assert cur_rows == orig_rows
    assert _receipt_hashes(data_dir) == orig_hashes
    assert not (data_dir / storage.STAGING_DIRNAME).exists()
    assert not (data_dir / storage.BACKUP_OLD_DIRNAME).exists()


def test_import_rejects_invalid_archives_and_preserves_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "live"
    orig_rows = _seed_data_dir(data_dir)
    orig_hashes = _receipt_hashes(data_dir)
    valid_db = _minimal_db_bytes(tmp_path)

    # Python zipfile di Windows menormalisasi '\\' menjadi '/' saat membaca header,
    # jadi tolak-backslash diverifikasi langsung lewat _validate_zip_entry_name.
    with pytest.raises(storage.BackupImportError):
        storage._validate_zip_entry_name("receipts\\x.jpg", False)

    bad_cases = [
        io.BytesIO(b"not a zip at all"),
        _make_zip_bytes([("expenses.db", valid_db), ("../evil.txt", b"x")]),
        _make_zip_bytes([("expenses.db", valid_db), ("/abs.txt", b"x")]),
        _make_zip_bytes([("expenses.db", valid_db), ("C:/x.txt", b"x")]),
        _make_zip_bytes([("expenses.db", valid_db), ("other.txt", b"x")]),
        _make_zip_bytes([("receipts/2026-12/a.jpg", b"x")]),
        _make_zip_bytes([("expenses.db", b"corrupt sqlite bytes")]),
    ]

    # user_version = 2
    v2_path = tmp_path / "v2.db"
    c = database.connect(v2_path)
    c.execute("PRAGMA user_version = 2")
    c.commit()
    c.close()
    bad_cases.append(_make_zip_bytes([("expenses.db", v2_path.read_bytes())]))

    # kolom kurang
    missing_col_path = tmp_path / "missing_col.db"
    mc = sqlite3.connect(str(missing_col_path))
    mc.execute("CREATE TABLE expenses (id INTEGER PRIMARY KEY)")
    mc.execute("PRAGMA user_version = 1")
    mc.commit()
    mc.close()
    bad_cases.append(_make_zip_bytes([("expenses.db", missing_col_path.read_bytes())]))

    # receipt_path traversal
    bad_rp_path = tmp_path / "bad_rp.db"
    bc = database.connect(bad_rp_path)
    database.insert_expense(
        bc,
        expense_date="2026-12-01",
        item_name="Evil",
        category="Lainnya",
        amount=1000,
        input_source="manual",
        receipt_path="receipts/../secret.jpg",
        today=TODAY,
    )
    bc.close()
    bad_cases.append(_make_zip_bytes([("expenses.db", bad_rp_path.read_bytes())]))

    for bad_zip in bad_cases:
        with pytest.raises(storage.BackupImportError):
            storage.import_backup_zip(bad_zip, data_dir)
        _assert_untouched(data_dir, orig_rows, orig_hashes)

    assert not (tmp_path / "evil.txt").exists()

    # Melebihi batas jumlah entry
    monkeypatch.setattr(storage, "MAX_ZIP_ENTRIES", 2)
    too_many = _make_zip_bytes(
        [
            ("expenses.db", valid_db),
            ("receipts/2026-12/1.jpg", b"1"),
            ("receipts/2026-12/2.jpg", b"2"),
        ]
    )
    with pytest.raises(storage.BackupImportError):
        storage.import_backup_zip(too_many, data_dir)
    _assert_untouched(data_dir, orig_rows, orig_hashes)

    # Melebihi batas total byte
    monkeypatch.setattr(storage, "MAX_ZIP_ENTRIES", 100)
    monkeypatch.setattr(storage, "MAX_ZIP_TOTAL_BYTES", 100)
    with pytest.raises(storage.BackupImportError):
        storage.import_backup_zip(
            _make_zip_bytes([("expenses.db", valid_db)]), data_dir
        )
    _assert_untouched(data_dir, orig_rows, orig_hashes)


def test_import_rollback_on_verify_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "live"
    orig_rows = _seed_data_dir(data_dir)
    orig_hashes = _receipt_hashes(data_dir)

    new_zip = _make_zip_bytes(
        [
            ("expenses.db", _minimal_db_bytes(tmp_path, "new.db")),
            ("receipts/2026-12/new.jpg", b"new-img"),
        ]
    )

    def _fail_verify(_path: Path) -> None:
        raise storage.BackupImportError("simulasi gagal verifikasi")

    monkeypatch.setattr(storage, "_verify_db", _fail_verify)

    with pytest.raises(storage.BackupImportError):
        storage.import_backup_zip(new_zip, data_dir)

    _assert_untouched(data_dir, orig_rows, orig_hashes)


# --- Retensi foto nota 3 bulan ---


def test_subtract_months_calendar_clamping() -> None:
    assert database.subtract_months(date(2026, 12, 27), 3) == date(2026, 9, 27)
    assert database.subtract_months(date(2026, 5, 31), 3) == date(2026, 2, 28)
    assert database.subtract_months(date(2028, 5, 31), 3) == date(2028, 2, 29)
    assert database.subtract_months(date(2027, 1, 15), 3) == date(2026, 10, 15)


def test_prune_old_receipts_keeps_db_row_and_deletes_expired_files(
    tmp_path: Path,
) -> None:
    conn = database.connect(tmp_path / "expenses.db")
    try:
        jpeg = _make_jpeg_bytes((80, 80))
        # Lebih dari 3 bulan lalu (cutoff 2026-09-27 -> 2026-09-26 harus dihapus).
        old_id = storage.save_new_expense(
            conn,
            tmp_path,
            expense_date="2026-09-26",
            item_name="Nota Lama",
            category="Belanja Harian",
            amount=42000,
            input_source="camera",
            notes="arsip lama",
            receipt_jpeg=jpeg,
            today=TODAY,
        )
        old_before = database.get_expense(conn, old_id)
        assert old_before is not None and old_before.receipt_path is not None
        old_file = tmp_path / old_before.receipt_path
        assert old_file.is_file()

        # Tepat di batas 3 bulan (2026-09-27) -> foto tetap dipertahankan.
        edge_id = storage.save_new_expense(
            conn,
            tmp_path,
            expense_date="2026-09-27",
            item_name="Nota Batas",
            category="Belanja Harian",
            amount=15000,
            input_source="screenshot",
            receipt_jpeg=jpeg,
            today=TODAY,
        )
        edge_before = database.get_expense(conn, edge_id)
        assert edge_before is not None and edge_before.receipt_path is not None
        edge_file = tmp_path / edge_before.receipt_path

        # Transaksi lama yang file fisiknya sudah tidak ada -> tidak error.
        missing_old_id = database.insert_expense(
            conn,
            expense_date="2026-08-01",
            item_name="File Hilang",
            category="Lainnya",
            amount=5000,
            input_source="camera",
            receipt_path="receipts/2026-08/gone.jpg",
            today=TODAY,
        )

        # Path dipakai bersama baris lama dan baru -> file fisik tidak boleh terhapus.
        shared_old_id = database.insert_expense(
            conn,
            expense_date="2026-07-01",
            item_name="Shared Old",
            category="Lainnya",
            amount=7000,
            input_source="camera",
            receipt_path=edge_before.receipt_path,
            today=TODAY,
        )

        pruned_count = storage.prune_old_receipts(conn, tmp_path, today=TODAY)
        assert pruned_count == 3

        old_after = database.get_expense(conn, old_id)
        assert old_after is not None
        assert old_after.receipt_path is None
        assert old_after.amount == 42000
        assert old_after.item_name == "Nota Lama"
        assert old_after.input_source == "camera"
        assert old_after.updated_at == old_before.updated_at
        assert not old_file.exists()

        missing_after = database.get_expense(conn, missing_old_id)
        assert missing_after is not None and missing_after.receipt_path is None

        shared_old_after = database.get_expense(conn, shared_old_id)
        assert shared_old_after is not None and shared_old_after.receipt_path is None

        edge_after = database.get_expense(conn, edge_id)
        assert edge_after is not None and edge_after.receipt_path == edge_before.receipt_path
        assert edge_file.is_file()

        # Pemanggilan ulang bersifat idempoten.
        assert storage.prune_old_receipts(conn, tmp_path, today=TODAY) == 0
    finally:
        conn.close()
