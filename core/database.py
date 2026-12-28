"""Koneksi SQLite (user_version=1), CRUD, query KPI & laporan."""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
import sqlite3
from typing import Any, Iterator

from core import models
from core.models import Expense

SCHEMA_VERSION = 1

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS expenses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    expense_date TEXT NOT NULL
        CHECK (length(expense_date) = 10 AND expense_date GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]-[0-3][0-9]'),
    item_name TEXT NOT NULL
        CHECK (length(trim(item_name)) > 0 AND length(item_name) <= 120),
    category TEXT NOT NULL
        CHECK (category IN (
            'Makanan & Minuman',
            'Belanja Harian',
            'Transportasi',
            'Tagihan & Utilitas',
            'Kesehatan',
            'Pendidikan',
            'Hiburan',
            'Lainnya'
        )),
    amount INTEGER NOT NULL
        CHECK (amount > 0 AND amount <= 1000000000),
    input_source TEXT NOT NULL
        CHECK (input_source IN ('manual', 'camera', 'screenshot')),
    receipt_path TEXT,
    notes TEXT
        CHECK (notes IS NULL OR length(notes) <= 500),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_expenses_date ON expenses(expense_date);
CREATE INDEX IF NOT EXISTS idx_expenses_category ON expenses(category);
"""


def connect(db_path: Path) -> sqlite3.Connection:
    """Membuka koneksi SQLite dan menginisialisasi skema user_version = 1 bila kosong."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    try:
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if version == 0:
            conn.executescript(SCHEMA_SQL)
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            conn.commit()
        elif version != SCHEMA_VERSION:
            conn.close()
            raise RuntimeError(
                f"Versi skema database tidak didukung: {version} (diharapkan {SCHEMA_VERSION})."
            )
    except Exception:
        try:
            conn.close()
        except Exception:
            pass
        raise
    return conn


def insert_expense(
    conn: sqlite3.Connection,
    *,
    expense_date: str,
    item_name: str,
    category: str,
    amount: int,
    input_source: str,
    notes: str | None = None,
    receipt_path: str | None = None,
    today: date | None = None,
) -> int:
    """Memvalidasi dan menyisipkan satu baris transaksi baru ke tabel expenses."""
    cleaned = models.validate_expense_fields(
        expense_date, item_name, category, amount, notes, today=today
    )
    source = models.validate_input_source(input_source)
    now = models.now_utc_iso()
    with conn:
        cur = conn.execute(
            """
            INSERT INTO expenses (
                expense_date, item_name, category, amount, input_source,
                receipt_path, notes, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cleaned["expense_date"],
                cleaned["item_name"],
                cleaned["category"],
                cleaned["amount"],
                source,
                receipt_path,
                cleaned["notes"],
                now,
                now,
            ),
        )
    return int(cur.lastrowid)


def get_expense(conn: sqlite3.Connection, expense_id: int) -> Expense | None:
    """Mengambil satu transaksi berdasarkan id, atau None jika tidak ditemukan."""
    row = conn.execute(
        "SELECT * FROM expenses WHERE id = ?", (expense_id,)
    ).fetchone()
    return Expense.from_row(row) if row is not None else None


def update_expense(
    conn: sqlite3.Connection,
    expense_id: int,
    *,
    expense_date: str,
    item_name: str,
    category: str,
    amount: int,
    notes: str | None,
    receipt_path: str | None,
    today: date | None = None,
) -> str | None:
    """Memperbarui transaksi (input_source tetap immutable) dan mengembalikan receipt_path lama."""
    cleaned = models.validate_expense_fields(
        expense_date, item_name, category, amount, notes, today=today
    )
    now = models.now_utc_iso()
    with conn:
        row = conn.execute(
            "SELECT receipt_path FROM expenses WHERE id = ?", (expense_id,)
        ).fetchone()
        if row is None:
            raise LookupError(f"Transaksi dengan id={expense_id} tidak ditemukan.")
        old_receipt_path: str | None = row["receipt_path"]
        conn.execute(
            """
            UPDATE expenses
               SET expense_date = ?,
                   item_name = ?,
                   category = ?,
                   amount = ?,
                   receipt_path = ?,
                   notes = ?,
                   updated_at = ?
             WHERE id = ?
            """,
            (
                cleaned["expense_date"],
                cleaned["item_name"],
                cleaned["category"],
                cleaned["amount"],
                receipt_path,
                cleaned["notes"],
                now,
                expense_id,
            ),
        )
    return old_receipt_path


def delete_expense(conn: sqlite3.Connection, expense_id: int) -> str | None:
    """Menghapus transaksi berdasarkan id dan mengembalikan receipt_path lama."""
    with conn:
        row = conn.execute(
            "SELECT receipt_path FROM expenses WHERE id = ?", (expense_id,)
        ).fetchone()
        if row is None:
            raise LookupError(f"Transaksi dengan id={expense_id} tidak ditemukan.")
        old_receipt_path: str | None = row["receipt_path"]
        conn.execute("DELETE FROM expenses WHERE id = ?", (expense_id,))
    return old_receipt_path


def receipt_path_in_use(conn: sqlite3.Connection, receipt_path: str) -> bool:
    """Mengecek apakah masih ada baris yang merujuk ke receipt_path tertentu."""
    row = conn.execute(
        "SELECT 1 FROM expenses WHERE receipt_path = ? LIMIT 1", (receipt_path,)
    ).fetchone()
    return row is not None


def find_expired_receipt_rows(
    conn: sqlite3.Connection,
    cutoff_date: date,
) -> list[tuple[int, str]]:
    """Mengambil (id, receipt_path) untuk transaksi lebih lama dari cutoff_date yang masih punya foto."""
    rows = conn.execute(
        "SELECT id, receipt_path FROM expenses "
        "WHERE expense_date < ? AND receipt_path IS NOT NULL",
        (cutoff_date.isoformat(),),
    ).fetchall()
    return [(int(r["id"]), str(r["receipt_path"])) for r in rows]


def clear_receipt_paths(
    conn: sqlite3.Connection,
    expense_ids: list[int],
) -> None:
    """Mengosongkan receipt_path menjadi NULL tanpa mengubah updated_at maupun input_source."""
    if not expense_ids:
        return
    with conn:
        conn.executemany(
            "UPDATE expenses SET receipt_path = NULL WHERE id = ?",
            [(eid,) for eid in expense_ids],
        )


@dataclass(frozen=True)
class ExpenseFilter:
    """Filter kombinasi untuk daftar riwayat dan ekspor CSV transaksi."""

    start_date: str | None = None
    end_date: str | None = None
    category: str | None = None
    input_source: str | None = None
    search: str | None = None


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _where(flt: ExpenseFilter | None) -> tuple[str, list[Any]]:
    if flt is None:
        return "", []
    clauses: list[str] = []
    params: list[Any] = []
    if flt.start_date:
        clauses.append("expense_date >= ?")
        params.append(flt.start_date)
    if flt.end_date:
        clauses.append("expense_date <= ?")
        params.append(flt.end_date)
    if flt.category:
        clauses.append("category = ?")
        params.append(flt.category)
    if flt.input_source:
        clauses.append("input_source = ?")
        params.append(flt.input_source)
    if flt.search is not None:
        term = flt.search.strip()
        if term:
            pattern = f"%{_escape_like(term)}%"
            # shortcut: LIKE is case-insensitive for ASCII only, upgrade with lower()/ICU if non-ASCII search is needed
            clauses.append(
                "(item_name LIKE ? ESCAPE '\\' OR IFNULL(notes, '') LIKE ? ESCAPE '\\')"
            )
            params.extend([pattern, pattern])
    if not clauses:
        return "", []
    return " WHERE " + " AND ".join(clauses), params


def list_expenses(
    conn: sqlite3.Connection,
    flt: ExpenseFilter | None = None,
    page: int = 1,
    page_size: int = 50,
) -> list[Expense]:
    """Mengambil satu halaman transaksi terurut expense_date DESC, id DESC."""
    if page < 1:
        page = 1
    where_sql, params = _where(flt)
    offset = (page - 1) * page_size
    rows = conn.execute(
        f"SELECT * FROM expenses{where_sql} "
        "ORDER BY expense_date DESC, id DESC LIMIT ? OFFSET ?",
        [*params, page_size, offset],
    ).fetchall()
    return [Expense.from_row(r) for r in rows]


def iter_all_expenses(
    conn: sqlite3.Connection,
    flt: ExpenseFilter | None = None,
) -> Iterator[Expense]:
    """Mengiterasi seluruh transaksi yang cocok dengan filter tanpa paginasi."""
    where_sql, params = _where(flt)
    cur = conn.execute(
        f"SELECT * FROM expenses{where_sql} ORDER BY expense_date DESC, id DESC",
        params,
    )
    for row in cur:
        yield Expense.from_row(row)


def summarize(
    conn: sqlite3.Connection,
    flt: ExpenseFilter | None = None,
) -> tuple[int, int]:
    """Mengembalikan (jumlah_transaksi, total_nominal) untuk filter aktif."""
    where_sql, params = _where(flt)
    row = conn.execute(
        f"SELECT COUNT(*), COALESCE(SUM(amount), 0) FROM expenses{where_sql}",
        params,
    ).fetchone()
    return int(row[0]), int(row[1])


# --- Period helpers (pure) ---


def week_bounds(d: date) -> tuple[date, date]:
    """Mengembalikan (Senin, Minggu) dari minggu ISO-8601 yang memuat tanggal d."""
    monday = d - timedelta(days=d.weekday())
    return monday, monday + timedelta(days=6)


def month_bounds(d: date) -> tuple[date, date]:
    """Mengembalikan (tanggal 1, tanggal terakhir) pada bulan dari tanggal d."""
    last_day = calendar.monthrange(d.year, d.month)[1]
    return date(d.year, d.month, 1), date(d.year, d.month, last_day)


def previous_week(d: date) -> tuple[date, date]:
    """Mengembalikan (Senin, Minggu) dari minggu ISO tepat sebelum d."""
    monday, _ = week_bounds(d)
    prev_sunday = monday - timedelta(days=1)
    return week_bounds(prev_sunday)


def previous_month(d: date) -> tuple[date, date]:
    """Mengembalikan (awal, akhir) dari bulan kalender tepat sebelum d."""
    first, _ = month_bounds(d)
    prev_last = first - timedelta(days=1)
    return month_bounds(prev_last)


def iso_week_label(d: date) -> str:
    """Mengembalikan label minggu ISO dalam format 'YYYY-Www'."""
    iso_year, iso_week, _ = d.isocalendar()
    return f"{iso_year:04d}-W{iso_week:02d}"


def subtract_months(d: date, months: int) -> date:
    """Mengurangi jumlah bulan kalender dari d dengan penjepitan hari akhir bulan."""
    total_months = (d.year * 12 + (d.month - 1)) - months
    year, month_zero = divmod(total_months, 12)
    month = month_zero + 1
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(d.day, last_day))


# --- Integer math helpers ---


def average_daily(total: int, start: date, end: date, today: date) -> int:
    """Rata-rata pengeluaran harian bulat (half-up) memakai hari berjalan/penuh."""
    if start <= today <= end:
        days = (min(end, today) - start).days + 1
    elif end < today:
        days = (end - start).days + 1
    else:
        days = 1
    if days < 1:
        days = 1
    return (2 * total + days) // (2 * days)


def pct_change_tenths(curr: int, prev: int) -> int | None:
    """Persentase perubahan dalam persepuluh persen (mis. 125 = 12.5%), atau None jika prev == 0."""
    if prev == 0:
        return None
    diff = curr - prev
    sign = 1 if diff >= 0 else -1
    magnitude = (abs(diff) * 2000 + prev) // (2 * prev)
    return sign * magnitude


def format_pct(tenths: int | None, signed: bool = True) -> str:
    """Memformat persepuluh persen ke string 1 desimal (atau '—' bila None)."""
    if tenths is None:
        return "—"
    abs_t = abs(tenths)
    whole, frac = divmod(abs_t, 10)
    if tenths < 0:
        prefix = "-"
    elif signed and tenths > 0:
        prefix = "+"
    else:
        prefix = ""
    return f"{prefix}{whole}.{frac}%"


# --- Reports ---


def sum_between(conn: sqlite3.Connection, start: date, end: date) -> int:
    """Total nominal pada rentang [start, end] inklusif."""
    row = conn.execute(
        "SELECT COALESCE(SUM(amount), 0) FROM expenses "
        "WHERE expense_date >= ? AND expense_date <= ?",
        (start.isoformat(), end.isoformat()),
    ).fetchone()
    return int(row[0])


def daily_totals(
    conn: sqlite3.Connection,
    start: date,
    end: date,
) -> list[tuple[date, int]]:
    """Daftar (tanggal, total) dari start s.d. end inklusif dengan zero-fill."""
    rows = conn.execute(
        "SELECT expense_date, COALESCE(SUM(amount), 0) "
        "FROM expenses "
        "WHERE expense_date >= ? AND expense_date <= ? "
        "GROUP BY expense_date",
        (start.isoformat(), end.isoformat()),
    ).fetchall()
    by_date = {str(r[0]): int(r[1]) for r in rows}
    result: list[tuple[date, int]] = []
    cur = start
    while cur <= end:
        result.append((cur, by_date.get(cur.isoformat(), 0)))
        cur += timedelta(days=1)
    return result


def last_n_weeks(
    conn: sqlite3.Connection,
    ref: date,
    n: int = 8,
) -> list[tuple[str, date, date, int]]:
    """Total pengeluaran n minggu ISO terakhir (terlama → terbaru) berakhir di minggu ref."""
    cur_mon, cur_sun = week_bounds(ref)
    first_mon = cur_mon - timedelta(weeks=n - 1)
    daily_map = dict(daily_totals(conn, first_mon, cur_sun))
    result: list[tuple[str, date, date, int]] = []
    for i in range(n):
        mon = first_mon + timedelta(weeks=i)
        sun = mon + timedelta(days=6)
        total = sum(daily_map.get(mon + timedelta(days=d), 0) for d in range(7))
        result.append((iso_week_label(mon), mon, sun, total))
    return result


def last_n_months(
    conn: sqlite3.Connection,
    ref: date,
    n: int = 6,
) -> list[tuple[str, date, date, int]]:
    """Total pengeluaran n bulan terakhir (terlama → terbaru) berakhir di bulan ref."""
    months: list[tuple[int, int]] = []
    year, month = ref.year, ref.month
    for _ in range(n):
        months.append((year, month))
        month -= 1
        if month == 0:
            month = 12
            year -= 1
    months.reverse()

    first_start, _ = month_bounds(date(months[0][0], months[0][1], 1))
    _, last_end = month_bounds(date(months[-1][0], months[-1][1], 1))
    rows = conn.execute(
        "SELECT substr(expense_date, 1, 7) AS ym, COALESCE(SUM(amount), 0) "
        "FROM expenses "
        "WHERE expense_date >= ? AND expense_date <= ? "
        "GROUP BY ym",
        (first_start.isoformat(), last_end.isoformat()),
    ).fetchall()
    by_ym = {str(r[0]): int(r[1]) for r in rows}

    result: list[tuple[str, date, date, int]] = []
    for y, m in months:
        m_start, m_end = month_bounds(date(y, m, 1))
        label = f"{y:04d}-{m:02d}"
        result.append((label, m_start, m_end, by_ym.get(label, 0)))
    return result


def weeks_in_month(
    conn: sqlite3.Connection,
    year: int,
    month: int,
) -> list[tuple[str, date, date, int]]:
    """Potongan minggu ISO di dalam bulan terpilih (dipotong ketat ke tanggal 1..akhir bulan)."""
    m_start, m_end = month_bounds(date(year, month, 1))
    daily_map = dict(daily_totals(conn, m_start, m_end))
    result: list[tuple[str, date, date, int]] = []
    cur = m_start
    while cur <= m_end:
        _, wk_sun = week_bounds(cur)
        clip_end = min(wk_sun, m_end)
        total = 0
        d = cur
        while d <= clip_end:
            total += daily_map.get(d, 0)
            d += timedelta(days=1)
        result.append((iso_week_label(cur), cur, clip_end, total))
        cur = clip_end + timedelta(days=1)
    return result


def kpi_summary(conn: sqlite3.Connection, today: date) -> dict[str, Any]:
    """Ringkasan KPI utama: hari ini, minggu ini, bulan ini, rata-rata harian, dan delta."""
    wk_start, wk_end = week_bounds(today)
    mo_start, mo_end = month_bounds(today)
    prev_wk_start, prev_wk_end = previous_week(today)
    prev_mo_start, prev_mo_end = previous_month(today)

    today_total = sum_between(conn, today, today)
    week_total = sum_between(conn, wk_start, wk_end)
    month_total = sum_between(conn, mo_start, mo_end)
    last_week_total = sum_between(conn, prev_wk_start, prev_wk_end)
    last_month_total = sum_between(conn, prev_mo_start, prev_mo_end)

    return {
        "today_total": today_total,
        "week_total": week_total,
        "month_total": month_total,
        "week_avg_daily": average_daily(week_total, wk_start, wk_end, today),
        "month_avg_daily": average_daily(month_total, mo_start, mo_end, today),
        "last_week_total": last_week_total,
        "last_month_total": last_month_total,
        "week_diff": week_total - last_week_total,
        "week_pct_tenths": pct_change_tenths(week_total, last_week_total),
        "month_diff": month_total - last_month_total,
        "month_pct_tenths": pct_change_tenths(month_total, last_month_total),
    }


def category_summary(
    conn: sqlite3.Connection,
    start: date,
    end: date,
) -> list[dict[str, Any]]:
    """Rekapitulasi kategori pada rentang [start, end] untuk kategori bernilai > 0."""
    rows = conn.execute(
        "SELECT category, COUNT(*) AS cnt, COALESCE(SUM(amount), 0) AS total "
        "FROM expenses "
        "WHERE expense_date >= ? AND expense_date <= ? "
        "GROUP BY category "
        "HAVING total > 0 "
        "ORDER BY total DESC, category ASC",
        (start.isoformat(), end.isoformat()),
    ).fetchall()
    grand = sum(int(r["total"]) for r in rows)
    result: list[dict[str, Any]] = []
    for r in rows:
        total = int(r["total"])
        pct_tenths = (total * 2000 + grand) // (2 * grand) if grand > 0 else 0
        result.append(
            {
                "category": str(r["category"]),
                "transaction_count": int(r["cnt"]),
                "total_amount": total,
                "pct_tenths": pct_tenths,
            }
        )
    return result


def top_expenses(
    conn: sqlite3.Connection,
    start: date,
    end: date,
    limit: int = 5,
) -> list[Expense]:
    """Daftar transaksi terbesar dengan pengurutan deterministik."""
    rows = conn.execute(
        "SELECT * FROM expenses "
        "WHERE expense_date >= ? AND expense_date <= ? "
        "ORDER BY amount DESC, expense_date DESC, id DESC LIMIT ?",
        (start.isoformat(), end.isoformat(), limit),
    ).fetchall()
    return [Expense.from_row(r) for r in rows]
