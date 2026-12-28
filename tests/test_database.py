"""Uji CRUD, constraint DDL, KPI, minggu lintas bulan, cleanup foto."""

from __future__ import annotations

from datetime import date
from pathlib import Path
import sqlite3

import pytest

from core import database, models, storage

TODAY = date(2026, 12, 27)


@pytest.fixture()
def conn(tmp_path: Path):
    connection = database.connect(tmp_path / "expenses.db")
    try:
        yield connection
    finally:
        connection.close()


def test_schema_user_version_columns_indexes_and_reconnect(tmp_path: Path) -> None:
    db_path = tmp_path / "expenses.db"
    conn = database.connect(db_path)
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        assert version == 1

        cols = [r[1] for r in conn.execute("PRAGMA table_info(expenses)").fetchall()]
        assert cols == list(models.EXPECTED_COLUMNS)

        indexes = {
            r[1] for r in conn.execute("PRAGMA index_list(expenses)").fetchall()
        }
        assert "idx_expenses_date" in indexes
        assert "idx_expenses_category" in indexes

        database.insert_expense(
            conn,
            expense_date="2026-12-20",
            item_name="Kopi Susu",
            category="Makanan & Minuman",
            amount=25000,
            input_source="manual",
            today=TODAY,
        )
    finally:
        conn.close()

    reopened = database.connect(db_path)
    try:
        assert database.summarize(reopened) == (1, 25000)
    finally:
        reopened.close()


def test_unsupported_user_version_raises_runtime_error(tmp_path: Path) -> None:
    db_path = tmp_path / "expenses.db"
    raw = sqlite3.connect(str(db_path))
    raw.execute("PRAGMA user_version = 2")
    raw.commit()
    raw.close()

    with pytest.raises(RuntimeError, match="tidak didukung"):
        database.connect(db_path)


@pytest.mark.parametrize(
    "overrides",
    [
        {"category": "Kategori Palsu"},
        {"amount": 0},
        {"amount": 1_000_000_001},
        {"input_source": "email"},
        {"item_name": "   "},
        {"item_name": "A" * 121},
        {"notes": "N" * 501},
        {"expense_date": "2026/12/01"},
    ],
)
def test_ddl_constraints_reject_invalid_raw_sql(
    conn: sqlite3.Connection, overrides: dict
) -> None:
    row = {
        "expense_date": "2026-12-01",
        "item_name": "Valid Item",
        "category": "Belanja Harian",
        "amount": 10000,
        "input_source": "manual",
        "receipt_path": None,
        "notes": None,
        "created_at": "2026-12-01T00:00:00Z",
        "updated_at": "2026-12-01T00:00:00Z",
    }
    row.update(overrides)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            """
            INSERT INTO expenses (
                expense_date, item_name, category, amount, input_source,
                receipt_path, notes, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                row["expense_date"],
                row["item_name"],
                row["category"],
                row["amount"],
                row["input_source"],
                row["receipt_path"],
                row["notes"],
                row["created_at"],
                row["updated_at"],
            ),
        )


def test_validate_expense_fields_success_and_bounds() -> None:
    cleaned = models.validate_expense_fields(
        "2026-12-27", "  Nasi Goreng  ", "Makanan & Minuman", 1, "   ", today=TODAY
    )
    assert cleaned["item_name"] == "Nasi Goreng"
    assert cleaned["amount"] == 1
    assert cleaned["notes"] is None

    max_ok = models.validate_expense_fields(
        "2026-12-01", "A", "Lainnya", 1_000_000_000, "x" * 500, today=TODAY
    )
    assert max_ok["amount"] == 1_000_000_000


def test_validate_expense_fields_collects_multiple_errors() -> None:
    with pytest.raises(models.ValidationError) as exc_info:
        models.validate_expense_fields(
            "2026-12-28", "  ", "Bukan Kategori", True, "N" * 501, today=TODAY
        )
    errs = exc_info.value.errors
    assert set(errs.keys()) == {
        "expense_date",
        "item_name",
        "category",
        "amount",
        "notes",
    }

    with pytest.raises(models.ValidationError) as bad_cal:
        models.validate_expense_fields(
            "2026-02-30", "Tes", "Lainnya", 10.5, None, today=TODAY
        )
    assert "expense_date" in bad_cal.value.errors
    assert "amount" in bad_cal.value.errors


def test_crud_roundtrip_immutable_source_and_updated_at(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(models, "now_utc_iso", lambda: "2026-12-20T01:00:00Z")
    eid = database.insert_expense(
        conn,
        expense_date="2026-12-20",
        item_name="Indomaret",
        category="Belanja Harian",
        amount=55000,
        input_source="camera",
        notes="snack",
        receipt_path="receipts/2026-12/a.jpg",
        today=TODAY,
    )
    created = database.get_expense(conn, eid)
    assert created is not None
    assert created.input_source == "camera"
    assert created.created_at == "2026-12-20T01:00:00Z"
    assert created.updated_at == "2026-12-20T01:00:00Z"

    monkeypatch.setattr(models, "now_utc_iso", lambda: "2026-12-21T02:30:00Z")
    old_path = database.update_expense(
        conn,
        eid,
        expense_date="2026-12-21",
        item_name="Alfamart",
        category="Belanja Harian",
        amount=60000,
        notes="",
        receipt_path="receipts/2026-12/b.jpg",
        today=TODAY,
    )
    assert old_path == "receipts/2026-12/a.jpg"
    updated = database.get_expense(conn, eid)
    assert updated is not None
    assert updated.input_source == "camera"
    assert updated.item_name == "Alfamart"
    assert updated.amount == 60000
    assert updated.notes is None
    assert updated.created_at == "2026-12-20T01:00:00Z"
    assert updated.updated_at == "2026-12-21T02:30:00Z"

    deleted_path = database.delete_expense(conn, eid)
    assert deleted_path == "receipts/2026-12/b.jpg"
    assert database.get_expense(conn, eid) is None


def test_missing_id_raises_lookup_error(conn: sqlite3.Connection) -> None:
    with pytest.raises(LookupError):
        database.update_expense(
            conn,
            999,
            expense_date="2026-12-01",
            item_name="Ghost",
            category="Lainnya",
            amount=1000,
            notes=None,
            receipt_path=None,
            today=TODAY,
        )
    with pytest.raises(LookupError):
        database.delete_expense(conn, 999)


def test_history_pagination_filters_and_literal_percent(
    conn: sqlite3.Connection,
) -> None:
    for i in range(120):
        day = (i % 20) + 1
        cat = "Makanan & Minuman" if i % 2 == 0 else "Transportasi"
        src = "manual" if i % 3 == 0 else "screenshot"
        name = "Diskon 50% Kopi" if i == 5 else f"Item {i}"
        note = f"Catatan khusus {i}" if i == 10 else None
        database.insert_expense(
            conn,
            expense_date=f"2026-12-{day:02d}",
            item_name=name,
            category=cat,
            amount=1000 + i,
            input_source=src,
            notes=note,
            today=TODAY,
        )

    p1 = database.list_expenses(conn, page=1, page_size=50)
    p2 = database.list_expenses(conn, page=2, page_size=50)
    p3 = database.list_expenses(conn, page=3, page_size=50)
    assert (len(p1), len(p2), len(p3)) == (50, 50, 20)
    all_keys = [(e.expense_date, e.id) for e in p1 + p2 + p3]
    assert all_keys == sorted(all_keys, reverse=True)

    flt_cat_src = database.ExpenseFilter(
        category="Makanan & Minuman",
        input_source="manual",
        start_date="2026-12-01",
        end_date="2026-12-10",
    )
    rows = database.list_expenses(conn, flt_cat_src, page_size=200)
    cnt, total = database.summarize(conn, flt_cat_src)
    assert cnt == len(rows) > 0
    assert total == sum(r.amount for r in rows)

    note_rows = database.list_expenses(
        conn, database.ExpenseFilter(search="khusus 10")
    )
    assert len(note_rows) == 1
    assert note_rows[0].notes == "Catatan khusus 10"

    pct_rows = database.list_expenses(conn, database.ExpenseFilter(search="50%"))
    assert len(pct_rows) == 1
    assert pct_rows[0].item_name == "Diskon 50% Kopi"


def test_orphan_cleanup_lifecycle(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    jpeg_a = b"\xff\xd8\xff\xe0dummyA"
    jpeg_b = b"\xff\xd8\xff\xe0dummyB"

    eid = storage.save_new_expense(
        conn,
        tmp_path,
        expense_date="2026-12-10",
        item_name="Nota A",
        category="Belanja Harian",
        amount=20000,
        input_source="camera",
        receipt_jpeg=jpeg_a,
        today=TODAY,
    )
    exp = database.get_expense(conn, eid)
    assert exp is not None and exp.receipt_path is not None
    path_a = tmp_path / exp.receipt_path
    assert path_a.is_file()

    # Ubah tanggal tanpa ganti foto: file & path tetap.
    storage.save_expense_update(
        conn,
        tmp_path,
        eid,
        expense_date="2026-11-10",
        item_name="Nota A",
        category="Belanja Harian",
        amount=20000,
        notes=None,
        today=TODAY,
    )
    after_date = database.get_expense(conn, eid)
    assert after_date is not None and after_date.receipt_path == exp.receipt_path
    assert path_a.is_file()

    # Ganti foto: file lama terhapus.
    storage.save_expense_update(
        conn,
        tmp_path,
        eid,
        expense_date="2026-12-12",
        item_name="Nota B",
        category="Belanja Harian",
        amount=25000,
        notes=None,
        new_receipt_jpeg=jpeg_b,
        today=TODAY,
    )
    assert not path_a.exists()
    after_replace = database.get_expense(conn, eid)
    assert after_replace is not None and after_replace.receipt_path is not None
    path_b = tmp_path / after_replace.receipt_path
    assert path_b.is_file()

    # Path dipakai bersama 2 baris: jangan hapus saat 1 baris dihapus.
    eid2 = database.insert_expense(
        conn,
        expense_date="2026-12-13",
        item_name="Shared",
        category="Lainnya",
        amount=5000,
        input_source="manual",
        receipt_path=after_replace.receipt_path,
        today=TODAY,
    )
    storage.delete_expense_with_receipt(conn, tmp_path, eid2)
    assert path_b.is_file()

    # Lepas foto dari baris terakhir: file terhapus.
    storage.save_expense_update(
        conn,
        tmp_path,
        eid,
        expense_date="2026-12-12",
        item_name="Nota B",
        category="Belanja Harian",
        amount=25000,
        notes=None,
        remove_receipt=True,
        today=TODAY,
    )
    assert not path_b.exists()

    # Delete dengan file yang sudah hilang tidak melempar error.
    missing_rel = "receipts/2026-12/already-gone.jpg"
    eid3 = database.insert_expense(
        conn,
        expense_date="2026-12-14",
        item_name="Missing Img",
        category="Lainnya",
        amount=3000,
        input_source="manual",
        receipt_path=missing_rel,
        today=TODAY,
    )
    storage.delete_expense_with_receipt(conn, tmp_path, eid3)
    assert database.get_expense(conn, eid3) is None

    # INSERT gagal: file baru ikut di-rollback.
    def _boom(*args, **kwargs):
        raise sqlite3.OperationalError("simulated failure")

    monkeypatch.setattr(database, "insert_expense", _boom)
    with pytest.raises(sqlite3.OperationalError):
        storage.save_new_expense(
            conn,
            tmp_path,
            expense_date="2026-12-15",
            item_name="Fail",
            category="Lainnya",
            amount=1000,
            input_source="camera",
            receipt_jpeg=jpeg_a,
            today=TODAY,
        )
    receipts_files = list((tmp_path / "receipts").rglob("*.jpg"))
    assert receipts_files == []

    # Path tidak aman di luar receipts/ tidak pernah dihapus.
    outside = tmp_path / "keep_me.jpg"
    outside.write_bytes(b"safe")
    storage.delete_receipt_if_orphan(conn, tmp_path, "../keep_me.jpg")
    storage.delete_receipt_if_orphan(conn, tmp_path, str(outside))
    assert outside.is_file()


def test_integer_math_helpers() -> None:
    # Minggu berjalan, hari Rabu (hari ke-3) -> pembagi 3.
    assert database.average_daily(9000, date(2026, 12, 21), date(2026, 12, 27), date(2026, 12, 23)) == 3000
    # Minggu lampau -> pembagi 7.
    assert database.average_daily(7000, date(2026, 12, 14), date(2026, 12, 20), date(2026, 12, 27)) == 1000
    # Feb 2026 = 28 hari, Feb 2028 = 29 hari.
    assert database.average_daily(28000, date(2026, 2, 1), date(2026, 2, 28), date(2026, 3, 1)) == 1000
    assert database.average_daily(29000, date(2028, 2, 1), date(2028, 2, 29), date(2028, 3, 1)) == 1000
    # Round half-up: 10/4 = 2.5 -> 3.
    assert database.average_daily(10, date(2026, 12, 1), date(2026, 12, 4), date(2026, 12, 4)) == 3
    # Start di masa depan -> pembagi minimum 1.
    assert database.average_daily(500, date(2026, 12, 28), date(2026, 12, 31), date(2026, 12, 27)) == 500

    assert database.pct_change_tenths(100, 0) is None
    assert database.format_pct(None) == "—"
    assert database.pct_change_tenths(150, 100) == 500
    assert database.format_pct(500) == "+50.0%"
    assert database.pct_change_tenths(97, 100) == -30
    assert database.format_pct(-30) == "-3.0%"
    # Pembulatan half-up: 1/3 * 100 = 33.33% -> 333; 2/3 * 100 = 66.66% -> 667.
    assert database.pct_change_tenths(4, 3) == 333
    assert database.pct_change_tenths(5, 3) == 667


def test_reports_kpi_daily_year_crossing_and_weeks_in_month(
    conn: sqlite3.Connection,
) -> None:
    # Transaksi sekitar pergantian tahun 2026 -> 2027 (2027-01-01 adalah Jumat di 2026-W53).
    ref_new_year = date(2027, 1, 1)
    database.insert_expense(
        conn,
        expense_date="2026-11-30",
        item_name="Nov End",
        category="Lainnya",
        amount=11000,
        input_source="manual",
        today=ref_new_year,
    )
    database.insert_expense(
        conn,
        expense_date="2026-12-01",
        item_name="Dec Start",
        category="Makanan & Minuman",
        amount=10000,
        input_source="manual",
        today=ref_new_year,
    )
    database.insert_expense(
        conn,
        expense_date="2026-12-29",
        item_name="Year Cross",
        category="Transportasi",
        amount=20000,
        input_source="manual",
        today=ref_new_year,
    )
    database.insert_expense(
        conn,
        expense_date="2027-01-01",
        item_name="New Year",
        category="Hiburan",
        amount=50000,
        input_source="manual",
        today=ref_new_year,
    )

    kpi = database.kpi_summary(conn, ref_new_year)
    assert kpi["today_total"] == 50000
    assert kpi["week_total"] == 70000  # 29 Des + 1 Jan (2026-W53)
    assert kpi["month_total"] == 50000  # hanya Januari 2027
    assert kpi["last_month_total"] == 30000  # Desember 2026 penuh
    assert kpi["week_pct_tenths"] is None
    assert kpi["month_diff"] == 20000

    # Daily totals Mon..Sun zero-filled.
    daily = database.daily_totals(conn, date(2026, 12, 28), date(2027, 1, 3))
    assert len(daily) == 7
    assert dict(daily)[date(2026, 12, 28)] == 0
    assert dict(daily)[date(2026, 12, 29)] == 20000
    assert dict(daily)[date(2027, 1, 1)] == 50000

    # Weeks in month Dec 2026 dipotong ketat 1..31.
    wim = database.weeks_in_month(conn, 2026, 12)
    assert wim[0][1] == date(2026, 12, 1)
    assert wim[0][2] == date(2026, 12, 6)
    assert wim[-1][1] == date(2026, 12, 28)
    assert wim[-1][2] == date(2026, 12, 31)
    assert sum(item[3] for item in wim) == 30000

    w8 = database.last_n_weeks(conn, ref_new_year, n=8)
    assert len(w8) == 8
    assert w8[-1][0] == "2026-W53"
    assert [w[1] for w in w8] == sorted(w[1] for w in w8)

    m6 = database.last_n_months(conn, ref_new_year, n=6)
    m12 = database.last_n_months(conn, ref_new_year, n=12)
    assert len(m6) == 6
    assert len(m12) == 12
    assert m6[-1][0] == "2027-01"
    assert m6[-2][0] == "2026-12"

    cats = database.category_summary(conn, date(2026, 12, 1), date(2026, 12, 31))
    assert [c["category"] for c in cats] == ["Transportasi", "Makanan & Minuman"]
    assert cats[0]["pct_tenths"] == 667
    assert cats[1]["pct_tenths"] == 333

    # Top expenses deterministik saat nominal sama.
    id_tie1 = database.insert_expense(
        conn,
        expense_date="2026-12-29",
        item_name="Tie 1",
        category="Lainnya",
        amount=20000,
        input_source="manual",
        today=ref_new_year,
    )
    top = database.top_expenses(conn, date(2026, 12, 1), date(2027, 1, 1), limit=3)
    assert [e.item_name for e in top] == ["New Year", "Tie 1", "Year Cross"]
    assert top[1].id == id_tie1
