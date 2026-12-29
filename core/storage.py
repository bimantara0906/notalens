"""Kompresi adaptif JPEG, hapus yatim, export/import .zip & .csv."""

from __future__ import annotations

import csv
from datetime import date, datetime
import io
import os
from pathlib import Path, PurePosixPath
import shutil
import sqlite3
import tempfile
from typing import Any, BinaryIO, Iterable
import uuid
import zipfile

from PIL import Image, ImageOps

from core import database, models
from core.models import Expense

MAX_UPLOAD_MB = 15
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024  # 15 MB
MAX_RECEIPT_BYTES = 307_200  # 300 KB
MAX_ZIP_ENTRIES = 25_000
MAX_ZIP_TOTAL_BYTES = 500 * 1024 * 1024  # 500 MB
RECEIPT_RETENTION_MONTHS = 3
ALLOWED_EXT = frozenset({".jpg", ".jpeg", ".png", ".webp"})
DEFAULT_DATA_DIR = Path("app_data")

DB_FILENAME = "expenses.db"
RECEIPTS_DIRNAME = "receipts"
STAGING_DIRNAME = "_import_staging"
BACKUP_OLD_DIRNAME = "_backup_old"

_JPEG_MAGIC = b"\xff\xd8\xff"
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_COPY_CHUNK = 64 * 1024
_MIN_IMAGE_SIDE = 64


class ImageValidationError(ValueError):
    """Kesalahan validasi atau dekode file gambar nota."""


class BackupImportError(Exception):
    """Kesalahan validasi, keamanan, atau pemulihan arsip backup .zip."""


# --- Validasi & kompresi gambar ---


def _has_valid_magic(data: bytes) -> bool:
    if data.startswith(_JPEG_MAGIC):
        return True
    if data.startswith(_PNG_MAGIC):
        return True
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return True
    return False


def validate_image_bytes(data: bytes, filename: str | None = None) -> None:
    """Memvalidasi ekstensi opsional, ukuran <= 15 MB, magic bytes, dan keterbacaan gambar."""
    if filename is not None:
        ext = Path(filename).suffix.lower()
        if ext not in ALLOWED_EXT:
            raise ImageValidationError(
                "Format file tidak didukung. Gunakan .jpg, .jpeg, .png, atau .webp."
            )
    if not data:
        raise ImageValidationError("File gambar kosong.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ImageValidationError(
            "Ukuran file gambar melebihi batas maksimum 15 MB."
        )
    if not _has_valid_magic(data):
        raise ImageValidationError("File gambar rusak atau bukan gambar valid.")
    try:
        with Image.open(io.BytesIO(data)) as img:
            img.load()
    except Exception as exc:
        raise ImageValidationError(
            "File gambar rusak atau bukan gambar valid."
        ) from exc


def _flatten_to_rgb(img: Image.Image) -> Image.Image:
    if img.mode in ("RGBA", "LA") or (
        img.mode == "P" and "transparency" in img.info
    ):
        rgba = img.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        return Image.alpha_composite(bg, rgba).convert("RGB")
    if img.mode != "RGB":
        return img.convert("RGB")
    return img


def _encode_jpeg(img: Image.Image, quality: int) -> bytes:
    buf = io.BytesIO()
    # Tanpa parameter exif agar metadata GPS/kamera tidak ikut tersimpan.
    img.save(buf, format="JPEG", quality=quality, optimize=True)
    return buf.getvalue()


def compress_receipt_image(data: bytes, filename: str | None = None) -> bytes:
    """EXIF transpose, latar putih RGBA, resize adaptif, dan kompresi JPEG <= 300 KB."""
    validate_image_bytes(data, filename=filename)
    try:
        with Image.open(io.BytesIO(data)) as raw_img:
            raw_img.load()
            try:
                oriented = ImageOps.exif_transpose(raw_img)
            except Exception:
                oriented = raw_img
            img = _flatten_to_rgb(oriented)
    except ImageValidationError:
        raise
    except Exception as exc:
        raise ImageValidationError(
            "File gambar rusak atau bukan gambar valid."
        ) from exc

    w, h = img.size
    if w <= 0 or h <= 0:
        raise ImageValidationError("Dimensi gambar tidak valid.")

    if h / w <= 2.5:
        scale = min(1.0, 1280.0 / max(w, h))
    else:
        scale = min(1.0, 800.0 / w, 3200.0 / h)

    if scale < 1.0:
        new_size = (max(1, int(round(w * scale))), max(1, int(round(h * scale))))
        img = img.resize(new_size, Image.Resampling.LANCZOS)

    for quality in (80, 70, 60, 50):
        encoded = _encode_jpeg(img, quality)
        if len(encoded) <= MAX_RECEIPT_BYTES:
            return encoded

    # 3 langkah downscale 85% di kualitas 60% sesuai PRD FR-02.1.
    cur_img = img
    for _ in range(3):
        cw, ch = cur_img.size
        nw = max(1, int(round(cw * 0.85)))
        nh = max(1, int(round(ch * 0.85)))
        cur_img = cur_img.resize((nw, nh), Image.Resampling.LANCZOS)
        encoded = _encode_jpeg(cur_img, 60)
        if len(encoded) <= MAX_RECEIPT_BYTES:
            return encoded

    # PRD says max 3 steps but also guarantees <=300KB (M-05); guarantee wins
    while max(cur_img.size) > _MIN_IMAGE_SIDE:
        cw, ch = cur_img.size
        nw = max(1, int(round(cw * 0.85)))
        nh = max(1, int(round(ch * 0.85)))
        if (nw, nh) == (cw, ch):
            break
        cur_img = cur_img.resize((nw, nh), Image.Resampling.LANCZOS)
        encoded = _encode_jpeg(cur_img, 60)
        if len(encoded) <= MAX_RECEIPT_BYTES:
            return encoded

    raise ImageValidationError(
        "Gambar tidak dapat dikompresi hingga di bawah 300 KB."
    )


def write_receipt_file(
    data_dir: Path,
    jpeg_bytes: bytes,
    expense_date: str,
) -> str:
    """Menulis JPEG terkompresi ke receipts/YYYY-MM/<uuid4>.jpg dan mengembalikan path POSIX."""
    if len(jpeg_bytes) > MAX_RECEIPT_BYTES:
        raise ValueError(
            f"Ukuran foto nota melebihi batas {MAX_RECEIPT_BYTES} byte."
        )
    ym = expense_date[:7]
    rel = f"{RECEIPTS_DIRNAME}/{ym}/{uuid.uuid4()}.jpg"
    dest = Path(data_dir) / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(jpeg_bytes)
    return rel


def _safe_receipt_abspath(data_dir: Path, rel_path: str) -> Path | None:
    if not rel_path or "\\" in rel_path or rel_path.startswith("/"):
        return None
    parts = PurePosixPath(rel_path).parts
    if not parts or parts[0] != RECEIPTS_DIRNAME or ".." in parts:
        return None
    base_dir = (Path(data_dir) / RECEIPTS_DIRNAME).resolve()
    target = (Path(data_dir) / rel_path).resolve()
    if not target.is_relative_to(base_dir):
        return None
    return target


def delete_receipt_if_orphan(
    conn: sqlite3.Connection,
    data_dir: Path,
    rel_path: str | None,
) -> None:
    """Menghapus file foto nota jika tidak lagi direferensikan baris lain dan berada di receipts/."""
    if not rel_path:
        return
    if database.receipt_path_in_use(conn, rel_path):
        return
    abspath = _safe_receipt_abspath(data_dir, rel_path)
    if abspath is None:
        return
    abspath.unlink(missing_ok=True)


def prune_old_receipts(
    conn: sqlite3.Connection,
    data_dir: Path,
    *,
    today: date | None = None,
    retention_months: int = RECEIPT_RETENTION_MONTHS,
) -> int:
    """Menghapus file foto transaksi > retention_months bulan lalu; data SQLite tetap utuh."""
    ref_today = today if today is not None else date.today()
    cutoff = database.subtract_months(ref_today, retention_months)
    expired = database.find_expired_receipt_rows(conn, cutoff)
    if not expired:
        return 0

    database.clear_receipt_paths(conn, [eid for eid, _ in expired])
    receipts_root = (Path(data_dir) / RECEIPTS_DIRNAME).resolve()
    for rel_path in dict.fromkeys(rp for _, rp in expired):
        abspath = _safe_receipt_abspath(data_dir, rel_path)
        delete_receipt_if_orphan(conn, data_dir, rel_path)
        if abspath is not None and abspath.parent != receipts_root:
            try:
                abspath.parent.rmdir()
            except OSError:
                pass
    return len(expired)


# --- Orkestrasi penyimpanan transaksi + file foto ---


def save_new_expense(
    conn: sqlite3.Connection,
    data_dir: Path,
    *,
    expense_date: str,
    item_name: str,
    category: str,
    amount: int,
    input_source: str,
    notes: str | None = None,
    receipt_jpeg: bytes | None = None,
    today: date | None = None,
) -> int:
    """Validasi, tulis file foto (bila ada), lalu INSERT; rollback file jika INSERT gagal."""
    cleaned = models.validate_expense_fields(
        expense_date, item_name, category, amount, notes, today=today
    )
    source = models.validate_input_source(input_source)

    receipt_path: str | None = None
    if receipt_jpeg is not None:
        receipt_path = write_receipt_file(
            data_dir, receipt_jpeg, cleaned["expense_date"]
        )
    try:
        return database.insert_expense(
            conn,
            expense_date=cleaned["expense_date"],
            item_name=cleaned["item_name"],
            category=cleaned["category"],
            amount=cleaned["amount"],
            input_source=source,
            notes=cleaned["notes"],
            receipt_path=receipt_path,
            today=today,
        )
    except Exception:
        if receipt_path is not None:
            abspath = _safe_receipt_abspath(data_dir, receipt_path)
            if abspath is not None:
                abspath.unlink(missing_ok=True)
        raise


def save_expense_update(
    conn: sqlite3.Connection,
    data_dir: Path,
    expense_id: int,
    *,
    expense_date: str,
    item_name: str,
    category: str,
    amount: int,
    notes: str | None,
    new_receipt_jpeg: bytes | None = None,
    remove_receipt: bool = False,
    today: date | None = None,
) -> None:
    """Memperbarui transaksi beserta siklus hidup file foto (ganti/lepas/hapus yatim)."""
    current = database.get_expense(conn, expense_id)
    if current is None:
        raise LookupError(f"Transaksi dengan id={expense_id} tidak ditemukan.")

    cleaned = models.validate_expense_fields(
        expense_date, item_name, category, amount, notes, today=today
    )

    new_rel: str | None = None
    if new_receipt_jpeg is not None:
        new_rel = write_receipt_file(
            data_dir, new_receipt_jpeg, cleaned["expense_date"]
        )
        target_receipt_path: str | None = new_rel
    elif remove_receipt:
        target_receipt_path = None
    else:
        target_receipt_path = current.receipt_path

    try:
        old_receipt_path = database.update_expense(
            conn,
            expense_id,
            expense_date=cleaned["expense_date"],
            item_name=cleaned["item_name"],
            category=cleaned["category"],
            amount=cleaned["amount"],
            notes=cleaned["notes"],
            receipt_path=target_receipt_path,
            today=today,
        )
    except Exception:
        if new_rel is not None:
            abspath = _safe_receipt_abspath(data_dir, new_rel)
            if abspath is not None:
                abspath.unlink(missing_ok=True)
        raise

    if old_receipt_path and old_receipt_path != target_receipt_path:
        delete_receipt_if_orphan(conn, data_dir, old_receipt_path)


def delete_expense_with_receipt(
    conn: sqlite3.Connection,
    data_dir: Path,
    expense_id: int,
) -> None:
    """Menghapus transaksi lalu membersihkan file foto nota yatim bila ada."""
    old_receipt_path = database.delete_expense(conn, expense_id)
    delete_receipt_if_orphan(conn, data_dir, old_receipt_path)


# --- Ekspor CSV ---


def _sanitize_csv_text(value: str | None) -> str:
    if not value:
        return ""
    if value.startswith(_FORMULA_PREFIXES):
        return "'" + value
    return value


def expenses_csv_bytes(expenses: Iterable[Expense]) -> bytes:
    """Menghasilkan bytes CSV UTF-8 BOM untuk daftar transaksi dengan sanitasi formula."""
    buf = io.StringIO()
    writer = csv.writer(buf, quoting=csv.QUOTE_MINIMAL, lineterminator="\r\n")
    writer.writerow(
        [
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
    )
    for exp in expenses:
        writer.writerow(
            [
                exp.id,
                exp.expense_date,
                _sanitize_csv_text(exp.item_name),
                exp.category,
                exp.amount,
                exp.input_source,
                1 if exp.receipt_path else 0,
                exp.receipt_path or "",
                _sanitize_csv_text(exp.notes),
                exp.created_at,
                exp.updated_at,
            ]
        )
    return buf.getvalue().encode("utf-8-sig")


def category_summary_csv_bytes(
    period_label: str,
    rows: Iterable[dict[str, Any]],
) -> bytes:
    """Menghasilkan bytes CSV UTF-8 BOM untuk rekapitulasi kategori."""
    buf = io.StringIO()
    writer = csv.writer(buf, quoting=csv.QUOTE_MINIMAL, lineterminator="\r\n")
    writer.writerow(
        [
            "period_label",
            "category",
            "transaction_count",
            "total_amount",
            "percentage",
        ]
    )
    for row in rows:
        pct_tenths = int(row["pct_tenths"])
        whole, frac = divmod(abs(pct_tenths), 10)
        pct_str = f"-{whole}.{frac}" if pct_tenths < 0 else f"{whole}.{frac}"
        writer.writerow(
            [
                period_label,
                row["category"],
                row["transaction_count"],
                row["total_amount"],
                pct_str,
            ]
        )
    return buf.getvalue().encode("utf-8-sig")


def expenses_csv_filename(d: date) -> str:
    return f"expenses_{d.strftime('%Y%m%d')}.csv"


def category_csv_filename(d: date) -> str:
    return f"category_summary_{d.strftime('%Y%m%d')}.csv"


def backup_zip_filename(dt: datetime) -> str:
    return f"expense_backup_{dt.strftime('%Y%m%d_%H%M%S')}.zip"


# --- Export & Import Backup .zip ---


def export_backup_zip(
    conn: sqlite3.Connection,
    data_dir: Path,
    dest_path: Path,
) -> Path:
    """Membuat backup konsisten expenses.db + receipts/ ke file .zip."""
    data_root = Path(data_dir)
    data_root.mkdir(parents=True, exist_ok=True)
    dest = Path(dest_path)
    dest.parent.mkdir(parents=True, exist_ok=True)

    fd, tmp_name = tempfile.mkstemp(prefix="_export_", suffix=".db", dir=str(data_root))
    os.close(fd)
    tmp_db_path = Path(tmp_name)
    try:
        tmp_conn = sqlite3.connect(str(tmp_db_path))
        try:
            conn.backup(tmp_conn)
        finally:
            tmp_conn.close()

        with zipfile.ZipFile(dest, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.write(tmp_db_path, arcname=DB_FILENAME)
            receipts_dir = data_root / RECEIPTS_DIRNAME
            if receipts_dir.is_dir():
                for path in sorted(receipts_dir.rglob("*")):
                    if path.is_file():
                        arcname = path.relative_to(data_root).as_posix()
                        zf.write(path, arcname=arcname)
    finally:
        tmp_db_path.unlink(missing_ok=True)
    return dest


def _validate_zip_entry_name(name: str, is_dir: bool) -> None:
    if "\\" in name:
        raise BackupImportError(
            f"Arsip mengandung path tidak aman (backslash): {name}"
        )
    if name.startswith("/"):
        raise BackupImportError(
            f"Arsip mengandung path absolut yang tidak diizinkan: {name}"
        )
    parts = PurePosixPath(name).parts
    if not parts:
        raise BackupImportError("Arsip mengandung entry path kosong.")
    if ":" in parts[0]:
        raise BackupImportError(
            f"Arsip mengandung path drive yang tidak diizinkan: {name}"
        )
    if ".." in parts:
        raise BackupImportError(
            f"Arsip mengandung path traversal ('..') yang tidak diizinkan: {name}"
        )
    if name == DB_FILENAME and not is_dir:
        return
    if name == RECEIPTS_DIRNAME and is_dir:
        return
    if parts[0] == RECEIPTS_DIRNAME:
        return
    raise BackupImportError(
        f"Arsip mengandung file di luar kontrak backup: {name}"
    )


def _validate_staging_db(staging_db: Path) -> None:
    if not staging_db.is_file():
        raise BackupImportError("Arsip backup tidak memuat file expenses.db.")
    uri = f"file:{staging_db.as_posix()}?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True)
    except sqlite3.DatabaseError as exc:
        raise BackupImportError("File expenses.db dalam arsip rusak.") from exc
    try:
        integrity_row = conn.execute("PRAGMA integrity_check").fetchone()
        if integrity_row is None or integrity_row[0] != "ok":
            raise BackupImportError(
                "Pemeriksaan integritas database backup gagal."
            )
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if version != database.SCHEMA_VERSION:
            raise BackupImportError(
                f"Versi skema backup ({version}) tidak cocok dengan versi aplikasi ({database.SCHEMA_VERSION})."
            )
        cols = {
            str(r[1]) for r in conn.execute("PRAGMA table_info(expenses)").fetchall()
        }
        missing = [c for c in models.EXPECTED_COLUMNS if c not in cols]
        if missing:
            raise BackupImportError(
                f"Skema tabel expenses tidak lengkap, kolom hilang: {', '.join(missing)}."
            )
        bad_paths = conn.execute(
            "SELECT receipt_path FROM expenses WHERE receipt_path IS NOT NULL"
        ).fetchall()
        for (rp,) in bad_paths:
            rp_str = str(rp)
            if (
                "\\" in rp_str
                or ".." in PurePosixPath(rp_str).parts
                or rp_str.startswith("/")
                or not rp_str.startswith(f"{RECEIPTS_DIRNAME}/")
            ):
                raise BackupImportError(
                    f"Database backup mengandung receipt_path tidak aman: {rp_str}"
                )
    except BackupImportError:
        raise
    except sqlite3.DatabaseError as exc:
        raise BackupImportError("File expenses.db dalam arsip rusak.") from exc
    finally:
        conn.close()


def _verify_db(db_path: Path) -> None:
    """Memverifikasi database hasil swap; dipisah agar mudah diuji dengan monkeypatch."""
    conn = database.connect(db_path)
    try:
        integrity_row = conn.execute("PRAGMA integrity_check").fetchone()
        if integrity_row is None or integrity_row[0] != "ok":
            raise BackupImportError(
                "Verifikasi integritas database setelah pemulihan gagal."
            )
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if version != database.SCHEMA_VERSION:
            raise BackupImportError(
                "Verifikasi versi skema database setelah pemulihan gagal."
            )
    finally:
        conn.close()


def _remove_path(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path, ignore_errors=True)
    elif path.exists() or path.is_symlink():
        path.unlink(missing_ok=True)


def import_backup_zip(
    source: Path | str | BinaryIO,
    data_dir: Path,
) -> None:
    """Memulihkan backup .zip (full overwrite dengan atomic rollback).

    PENTING: Pemanggil WAJIB menutup koneksi SQLite aktif sebelum memanggil fungsi ini
    dan membukanya kembali setelah selesai.
    """
    data_root = Path(data_dir)
    data_root.mkdir(parents=True, exist_ok=True)
    staging_dir = data_root / STAGING_DIRNAME
    backup_old_dir = data_root / BACKUP_OLD_DIRNAME

    if staging_dir.exists():
        shutil.rmtree(staging_dir)
    staging_dir.mkdir(parents=True, exist_ok=True)

    try:
        try:
            zf_ctx = zipfile.ZipFile(source, mode="r")
        except (zipfile.BadZipFile, OSError, ValueError) as exc:
            raise BackupImportError("File yang diunggah bukan arsip .zip valid.") from exc

        with zf_ctx as zf:
            infos = zf.infolist()
            if len(infos) > MAX_ZIP_ENTRIES:
                raise BackupImportError(
                    f"Jumlah entry arsip melebihi batas maksimum ({MAX_ZIP_ENTRIES})."
                )
            declared_total = sum(info.file_size for info in infos)
            if declared_total > MAX_ZIP_TOTAL_BYTES:
                raise BackupImportError(
                    "Total ukuran hasil ekstraksi melebihi batas maksimum 500 MB."
                )

            has_db = False
            for info in infos:
                is_dir = info.is_dir()
                _validate_zip_entry_name(info.filename, is_dir)
                if info.filename == DB_FILENAME and not is_dir:
                    has_db = True

            if not has_db:
                raise BackupImportError(
                    "Arsip backup tidak memuat file expenses.db di root."
                )

            staging_resolved = staging_dir.resolve()
            extracted_bytes = 0
            for info in infos:
                target = (staging_dir / info.filename).resolve()
                if not target.is_relative_to(staging_resolved):
                    raise BackupImportError(
                        f"Arsip mengandung path di luar folder staging: {info.filename}"
                    )
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, mode="r") as src, open(target, "wb") as dst:
                    while True:
                        chunk = src.read(_COPY_CHUNK)
                        if not chunk:
                            break
                        extracted_bytes += len(chunk)
                        if extracted_bytes > MAX_ZIP_TOTAL_BYTES:
                            raise BackupImportError(
                                "Total ukuran hasil ekstraksi melebihi batas maksimum 500 MB."
                            )
                        dst.write(chunk)

        staging_db = staging_dir / DB_FILENAME
        _validate_staging_db(staging_db)

        staging_receipts = staging_dir / RECEIPTS_DIRNAME
        if not staging_receipts.exists():
            staging_receipts.mkdir(parents=True, exist_ok=True)

        # shortcut: a stale dir only exists after a hard crash mid-swap
        if backup_old_dir.exists():
            shutil.rmtree(backup_old_dir)
        backup_old_dir.mkdir(parents=True, exist_ok=True)

        swap_items = (
            DB_FILENAME,
            f"{DB_FILENAME}-wal",
            f"{DB_FILENAME}-shm",
            RECEIPTS_DIRNAME,
        )
        moved_to_old: list[str] = []
        moved_to_live: list[str] = []
        try:
            for item in swap_items:
                live_path = data_root / item
                if live_path.exists():
                    os.replace(live_path, backup_old_dir / item)
                    moved_to_old.append(item)

            os.replace(staging_db, data_root / DB_FILENAME)
            moved_to_live.append(DB_FILENAME)
            os.replace(staging_receipts, data_root / RECEIPTS_DIRNAME)
            moved_to_live.append(RECEIPTS_DIRNAME)

            _verify_db(data_root / DB_FILENAME)
        except Exception as exc:
            for item in swap_items:
                if item in moved_to_live or item in moved_to_old:
                    _remove_path(data_root / item)
            for item in moved_to_old:
                old_path = backup_old_dir / item
                if old_path.exists():
                    os.replace(old_path, data_root / item)
            if backup_old_dir.exists():
                shutil.rmtree(backup_old_dir, ignore_errors=True)
            if isinstance(exc, BackupImportError):
                raise
            raise BackupImportError(
                f"Gagal menerapkan backup baru; data lama dipulihkan: {exc}"
            ) from exc

        if backup_old_dir.exists():
            shutil.rmtree(backup_old_dir, ignore_errors=True)
    finally:
        if staging_dir.exists():
            shutil.rmtree(staging_dir, ignore_errors=True)
