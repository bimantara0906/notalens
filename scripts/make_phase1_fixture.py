"""Membuat fixture backup .zip Fase 1 (dummy, bebas PII) untuk uji paritas M-04 di Flutter."""

from __future__ import annotations

from datetime import date
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import database, storage  # noqa: E402

FIXTURE_DIR = ROOT / "mobile_android" / "test" / "fixtures"
ZIP_PATH = FIXTURE_DIR / "phase1_backup.zip"
MANIFEST_PATH = FIXTURE_DIR / "phase1_backup_manifest.json"
REF_TODAY = date(2026, 12, 28)


def _make_dummy_png(label: str) -> bytes:
    img = Image.new("RGB", (400, 600), "white")
    draw = ImageDraw.Draw(img)
    draw.rectangle((20, 20, 380, 580), outline="black", width=3)
    draw.text((40, 60), label, fill="black")
    draw.text((40, 100), "DATA DUMMY PENGUJIAN", fill="black")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _snapshot(conn, data_dir: Path) -> dict:
    rows = conn.execute("SELECT * FROM expenses ORDER BY id").fetchall()
    row_dicts = [dict(r) for r in rows]
    receipts: dict[str, str] = {}
    receipts_dir = data_dir / "receipts"
    if receipts_dir.is_dir():
        for path in sorted(receipts_dir.rglob("*")):
            if path.is_file():
                rel = path.relative_to(data_dir).as_posix()
                receipts[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return {"rows": row_dicts, "receipts": receipts}


def main() -> None:
    FIXTURE_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp_src, tempfile.TemporaryDirectory() as tmp_dst:
        src_dir = Path(tmp_src)
        conn = database.connect(src_dir / "expenses.db")
        try:
            records = [
                ("2026-10-05", "Indomaret Contoh", "Belanja Harian", 45500, "camera", None, True),
                ("2026-11-12", "Kopi Kenangan Contoh", "Makanan & Minuman", 28000, "screenshot", "QRIS dummy", True),
                ("2026-12-01", "Pertamina SPBU Contoh", "Transportasi", 150000, "manual", "=SUM(A1) uji formula", False),
                ("2026-12-20", "Apotek Sehat Contoh", "Kesehatan", 87250, "camera", "Catatan unicode: \u00e9 \u00fc \u65e5\u672c \u2713", True),
                ("2026-12-24", "Token PLN Contoh", "Tagihan & Utilitas", 1000000000, "manual", None, False),
            ]
            for idx, (exp_date, name, cat, amt, src, notes, with_img) in enumerate(records, start=1):
                jpeg = (
                    storage.compress_receipt_image(_make_dummy_png(f"STRUK DUMMY {idx}"))
                    if with_img
                    else None
                )
                storage.save_new_expense(
                    conn,
                    src_dir,
                    expense_date=exp_date,
                    item_name=name,
                    category=cat,
                    amount=amt,
                    input_source=src,
                    notes=notes,
                    receipt_jpeg=jpeg,
                    today=REF_TODAY,
                )

            # Tambah baris ke-6 lalu hapus untuk memastikan gap id ikut teruji.
            deleted_jpeg = storage.compress_receipt_image(_make_dummy_png("STRUK DUMMY 6"))
            deleted_id = storage.save_new_expense(
                conn,
                src_dir,
                expense_date="2026-12-25",
                item_name="Transaksi Dihapus",
                category="Lainnya",
                amount=12000,
                input_source="camera",
                receipt_jpeg=deleted_jpeg,
                today=REF_TODAY,
            )
            storage.delete_expense_with_receipt(conn, src_dir, deleted_id)

            manifest = _snapshot(conn, src_dir)
            storage.export_backup_zip(conn, src_dir, ZIP_PATH)
        finally:
            conn.close()

        MANIFEST_PATH.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )

        # Self-check: impor balik di direktori kosong dan verifikasi baris + SHA-256.
        dst_dir = Path(tmp_dst)
        storage.import_backup_zip(ZIP_PATH, dst_dir)
        dst_conn = database.connect(dst_dir / "expenses.db")
        try:
            restored = _snapshot(dst_conn, dst_dir)
        finally:
            dst_conn.close()

        assert restored == manifest, "Self-check impor balik fixture Fase 1 gagal!"
        print("OK")


if __name__ == "__main__":
    main()
