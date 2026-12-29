"""KPI, grafik mingguan/bulanan, rekap kategori, CSV rekap, & backup .zip."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
import sqlite3
import tempfile

import altair as alt
import streamlit as st

from core import database, storage
from ui.common import (
    MIN_DATE,
    cached_category_csv,
    clear_data_cache,
    format_rupiah,
    set_flash,
)

_DAY_NAMES = ("Sen", "Sel", "Rab", "Kam", "Jum", "Sab", "Min")
_RECAP_WEEK = "Minggu Ini"
_RECAP_MONTH = "Bulan Ini"
_RECAP_CUSTOM = "Rentang Kustom"


def _format_delta(diff: int, pct_tenths: int | None) -> str:
    return f"{format_rupiah(diff)} ({database.format_pct(pct_tenths)})"


def _render_kpis(conn: sqlite3.Connection, today: date) -> None:
    st.subheader("Ringkasan Utama (KPI)")
    k = database.kpi_summary(conn, today)

    c1, c2, c3 = st.columns(3)
    with c1:
        st.metric("Hari Ini", format_rupiah(k["today_total"]))
    with c2:
        st.metric(
            "Minggu Ini (Sen–Min)",
            format_rupiah(k["week_total"]),
            delta=_format_delta(k["week_diff"], k["week_pct_tenths"]),
            delta_color="inverse",
        )
    with c3:
        st.metric(
            "Bulan Ini",
            format_rupiah(k["month_total"]),
            delta=_format_delta(k["month_diff"], k["month_pct_tenths"]),
            delta_color="inverse",
        )

    a1, a2 = st.columns(2)
    with a1:
        st.metric("Rata-rata Harian Minggu Ini", format_rupiah(k["week_avg_daily"]))
    with a2:
        st.metric("Rata-rata Harian Bulan Ini", format_rupiah(k["month_avg_daily"]))


def _render_weekly(conn: sqlite3.Connection, today: date) -> None:
    st.divider()
    st.subheader("Laporan Mingguan")

    ref_date = st.date_input(
        "Pilih tanggal dalam minggu",
        value=today,
        min_value=MIN_DATE,
        max_value=today,
        format="DD/MM/YYYY",
        key="rep_week_date",
    )
    if not isinstance(ref_date, date):
        ref_date = today

    wk_start, wk_end = database.week_bounds(ref_date)
    st.caption(
        f"Minggu ISO **{database.iso_week_label(wk_start)}**: "
        f"{wk_start.isoformat()} s.d. {wk_end.isoformat()}"
    )

    daily = database.daily_totals(conn, wk_start, wk_end)
    day_labels: list[str] = []
    daily_data = []
    for d, total in daily:
        label = f"{_DAY_NAMES[d.weekday()]} {d.day:02d}/{d.month:02d}"
        day_labels.append(label)
        daily_data.append({"Hari": label, "Total": total})

    chart_daily = (
        alt.Chart(alt.Data(values=daily_data))
        .mark_bar()
        .encode(
            x=alt.X("Hari:N", sort=day_labels, title=None),
            y=alt.Y("Total:Q", title="Total (Rp)"),
            tooltip=["Hari:N", alt.Tooltip("Total:Q", format=",d", title="Total (Rp)")],
        )
        .properties(height=280)
    )
    st.altair_chart(chart_daily, width="stretch")

    st.markdown("**8 Minggu ISO Terakhir**")
    weeks = database.last_n_weeks(conn, today, n=8)
    week_labels = [lbl for lbl, _, _, _ in weeks]
    week_chart_data = [
        {"Minggu": lbl, "Total": total} for lbl, _, _, total in weeks
    ]
    chart_weeks = (
        alt.Chart(alt.Data(values=week_chart_data))
        .mark_bar()
        .encode(
            x=alt.X("Minggu:N", sort=week_labels, title=None),
            y=alt.Y("Total:Q", title="Total (Rp)"),
            tooltip=["Minggu:N", alt.Tooltip("Total:Q", format=",d", title="Total (Rp)")],
        )
        .properties(height=260)
    )
    st.altair_chart(chart_weeks, width="stretch")

    week_table = [
        {
            "Minggu ISO": lbl,
            "Rentang": f"{s.isoformat()} s.d. {e.isoformat()}",
            "Total": format_rupiah(total),
        }
        for lbl, s, e, total in weeks
    ]
    st.dataframe(week_table, hide_index=True, width="stretch")


def _render_monthly(conn: sqlite3.Connection, today: date) -> None:
    st.divider()
    st.subheader("Laporan Bulanan")

    n_months = st.radio(
        "Rentang perbandingan bulan",
        options=[6, 12],
        format_func=lambda n: f"{n} bulan terakhir",
        horizontal=True,
        key="rep_n_months",
    )
    months = database.last_n_months(conn, today, n=int(n_months))
    month_labels = [lbl for lbl, _, _, _ in months]
    month_chart_data = [
        {"Bulan": lbl, "Total": total} for lbl, _, _, total in months
    ]
    base = alt.Chart(alt.Data(values=month_chart_data)).encode(
        x=alt.X("Bulan:N", sort=month_labels, title=None),
        y=alt.Y("Total:Q", title="Total (Rp)"),
        tooltip=["Bulan:N", alt.Tooltip("Total:Q", format=",d", title="Total (Rp)")],
    )
    st.altair_chart(
        (base.mark_bar() + base.mark_line(point=True, color="#e05a2b")).properties(
            height=280
        ),
        width="stretch",
    )

    month_table = [
        {
            "Bulan": lbl,
            "Rentang": f"{s.isoformat()} s.d. {e.isoformat()}",
            "Total": format_rupiah(total),
        }
        for lbl, s, e, total in months
    ]
    st.dataframe(month_table, hide_index=True, width="stretch")

    st.markdown("**Ringkasan per Minggu dalam Bulan Terpilih**")
    recent_12 = database.last_n_months(conn, today, n=12)
    options_ym = [lbl for lbl, _, _, _ in reversed(recent_12)]
    selected_ym = st.selectbox(
        "Pilih bulan",
        options=options_ym,
        index=0,
        key="rep_selected_ym",
    )
    year, month = int(selected_ym[:4]), int(selected_ym[5:7])
    wk_in_month = database.weeks_in_month(conn, year, month)
    wk_rows = [
        {
            "Minggu ISO": lbl,
            "Rentang (terpotong)": f"{s.isoformat()} s.d. {e.isoformat()}",
            "Total": format_rupiah(total),
        }
        for lbl, s, e, total in wk_in_month
    ]
    st.dataframe(wk_rows, hide_index=True, width="stretch")
    st.caption(
        f"Total seluruh minggu bulan **{selected_ym}**: "
        f"**{format_rupiah(sum(t for _, _, _, t in wk_in_month))}**"
    )


def _render_category_recap(
    conn: sqlite3.Connection, data_dir: Path, today: date
) -> None:
    st.divider()
    st.subheader("Rekapitulasi Kategori & 5 Pengeluaran Terbesar")

    period = st.selectbox(
        "Periode rekap",
        options=[_RECAP_WEEK, _RECAP_MONTH, _RECAP_CUSTOM],
        index=1,
        key="rep_recap_period",
    )

    if period == _RECAP_WEEK:
        start, end = database.week_bounds(today)
        period_label = database.iso_week_label(start)
    elif period == _RECAP_MONTH:
        start, end = database.month_bounds(today)
        period_label = f"{today.year:04d}-{today.month:02d}"
    else:
        default_start = today - timedelta(days=29)
        picked = st.date_input(
            "Rentang tanggal rekap (Mulai – Akhir)",
            value=(default_start, today),
            min_value=MIN_DATE,
            max_value=today,
            format="DD/MM/YYYY",
            key="rep_recap_custom",
        )
        if isinstance(picked, (tuple, list)) and len(picked) == 2:
            d1, d2 = picked
            if isinstance(d1, date) and isinstance(d2, date):
                start, end = min(d1, d2), max(d1, d2)
            else:
                st.info("Pilih tanggal mulai dan akhir untuk menampilkan rekap.")
                return
        else:
            st.info("Pilih tanggal mulai dan akhir untuk menampilkan rekap.")
            return
        period_label = f"{start.isoformat()}_{end.isoformat()}"

    st.caption(f"Periode: **{period_label}** ({start.isoformat()} s.d. {end.isoformat()})")
    cat_rows = database.category_summary(conn, start, end)

    csv_bytes = (
        cached_category_csv(
            str(data_dir / storage.DB_FILENAME),
            period_label,
            start.isoformat(),
            end.isoformat(),
        )
        if cat_rows
        else b""
    )
    st.download_button(
        "Unduh CSV rekap kategori",
        data=csv_bytes,
        file_name=storage.category_csv_filename(today),
        mime="text/csv",
        on_click="ignore",
        disabled=not cat_rows,
        key="rep_cat_csv_btn",
    )

    if not cat_rows:
        st.info("Belum ada transaksi pada periode rekap ini.")
        return

    col_tbl, col_chart = st.columns([1.2, 1])
    with col_tbl:
        cat_table = [
            {
                "Kategori": r["category"],
                "Jumlah Transaksi": r["transaction_count"],
                "Total Nominal": format_rupiah(r["total_amount"]),
                "Persentase": database.format_pct(r["pct_tenths"], signed=False),
            }
            for r in cat_rows
        ]
        st.dataframe(cat_table, hide_index=True, width="stretch")

    with col_chart:
        chart_data = [
            {"Kategori": r["category"], "Total": r["total_amount"]} for r in cat_rows
        ]
        cat_order = [r["category"] for r in cat_rows]
        cat_chart = (
            alt.Chart(alt.Data(values=chart_data))
            .mark_bar()
            .encode(
                x=alt.X("Total:Q", title="Total (Rp)"),
                y=alt.Y("Kategori:N", sort=cat_order, title=None),
                tooltip=[
                    "Kategori:N",
                    alt.Tooltip("Total:Q", format=",d", title="Total (Rp)"),
                ],
            )
            .properties(height=280)
        )
        st.altair_chart(cat_chart, width="stretch")

    st.markdown("**5 Pengeluaran Terbesar**")
    top5 = database.top_expenses(conn, start, end, limit=5)
    top_rows = [
        {
            "Tanggal": e.expense_date,
            "Nama": e.item_name,
            "Kategori": e.category,
            "Nominal": format_rupiah(e.amount),
            "Catatan": e.notes or "",
        }
        for e in top5
    ]
    st.dataframe(top_rows, hide_index=True, width="stretch")


def _render_backup(conn: sqlite3.Connection, data_dir: Path) -> None:
    st.divider()
    st.subheader("Backup & Pemulihan (.zip)")
    st.caption(
        "Paket backup berisi `expenses.db` dan folder `receipts/`. "
        "Pemulihan menggunakan mode **timpa total** tervalidasi dengan *atomic rollback*."
    )

    col_exp, col_imp = st.columns(2)
    with col_exp:
        st.markdown("**Ekspor Backup**")
        if st.button("Siapkan backup .zip", key="rep_export_prep_btn"):
            with st.spinner("Membuat arsip backup..."):
                # shortcut: seluruh zip dimuat ke memori (maks ~500 MB); upgrade ke streaming bila diperlukan
                filename = storage.backup_zip_filename(datetime.now())
                with tempfile.TemporaryDirectory() as tmpdir:
                    dest = Path(tmpdir) / filename
                    storage.export_backup_zip(conn, data_dir, dest)
                    st.session_state["rep_backup_zip"] = (filename, dest.read_bytes())

        cached_zip = st.session_state.get("rep_backup_zip")
        if cached_zip:
            filename, zip_bytes = cached_zip
            st.download_button(
                f"Unduh {filename}",
                data=zip_bytes,
                file_name=filename,
                mime="application/zip",
                on_click="ignore",
                key="rep_export_dl_btn",
            )

    with col_imp:
        st.markdown("**Impor / Pulihkan Backup**")
        nonce = st.session_state.setdefault("rep_zip_nonce", 0)
        uploaded_zip = st.file_uploader(
            "Pilih file backup (.zip)",
            type=["zip"],
            key=f"rep_zip_{nonce}",
        )
        confirm_overwrite = st.checkbox(
            "Saya paham seluruh transaksi & foto nota lokal akan ditimpa",
            key=f"rep_zip_confirm_{nonce}",
        )
        can_restore = uploaded_zip is not None and confirm_overwrite
        if st.button(
            "Pulihkan backup",
            type="primary",
            disabled=not can_restore,
            key="rep_restore_btn",
        ):
            with st.spinner("Memvalidasi dan memulihkan backup..."):
                conn.close()
                try:
                    storage.import_backup_zip(uploaded_zip, data_dir)
                except storage.BackupImportError as exc:
                    set_flash("error", f"Pemulihan backup gagal (data lama aman): {exc}")
                except Exception as exc:
                    set_flash("error", f"Pemulihan backup gagal: {exc}")
                else:
                    clear_data_cache()
                    st.session_state.pop("rep_backup_zip", None)
                    st.session_state["rep_zip_nonce"] = nonce + 1
                    set_flash("success", "Backup berhasil dipulihkan.")
            st.rerun()


def render(conn: sqlite3.Connection, data_dir: Path) -> None:
    """Merender tab Laporan (KPI, mingguan, bulanan, kategori, CSV, backup .zip)."""
    today = date.today()
    total_all, _ = database.summarize(conn)
    if total_all == 0:
        st.info("Belum ada transaksi untuk dilaporkan. Tambahkan lewat tab Input.")
    else:
        _render_kpis(conn, today)
        _render_weekly(conn, today)
        _render_monthly(conn, today)
        _render_category_recap(conn, data_dir, today)

    # Bagian backup tetap dirender meski database kosong agar restore selalu tersedia.
    _render_backup(conn, data_dir)
