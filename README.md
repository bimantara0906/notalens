# NotaLens

Aplikasi pencatat pengeluaran harian *local-first* dan *offline-capable* dengan ekstraksi struk/nota menggunakan OCR *on-device*.

## Rencana Pengembangan (2 Fase)

1. **Fase 1 — Demo Web Lokal (Streamlit + Python):** Validasi alur UX, OCR offline (`rapidocr-onnxruntime`), parser nota Indonesia, SQLite lokal (`user_version = 1`), laporan mingguan/bulanan, serta ekspor/impor backup `.zip`.
2. **Fase 2 — Aplikasi Android (Flutter):** Produk akhir berbasis Flutter dengan skema SQLite dan format backup `.zip` yang kompatibel penuh. Direktori terpisah pada tahap migrasi Flutter.

## Fitur Fase 1 (Streamlit)

- **3 Jalur Input (`Input`):** Teks manual, foto kamera (`st.camera_input`), dan unggahan gambar/screenshot (`.jpg`, `.jpeg`, `.png`, `.webp`, maks 15 MB).
- **Review Draft OCR & Anti-Double-Submit:** Gambar dikompresi adaptif ke JPEG (<= 300 KB), diekstrak menjadi 1 baris draft total transaksi di memori (`st.session_state`), dan wajib dikonfirmasi pengguna sebelum disimpan ke SQLite.
- **Riwayat & CRUD (`Riwayat`):** Filter kombinasi (periode, kategori, sumber, pencarian teks), ringkasan jumlah/total, paginasi 50 baris, pratinjau/ganti/lepas foto nota, edit transaksi (sumber input tetap), hapus dengan konfirmasi, serta ekspor CSV transaksi (`expenses_YYYYMMDD.csv`).
- **Laporan & Backup (`Laporan`):** Kartu KPI (Hari Ini, Minggu Ini, Bulan Ini, rata-rata harian, delta vs periode lalu), grafik harian & 8 minggu ISO terakhir, grafik 6/12 bulan & ringkasan minggu terpotong per bulan, rekap kategori & 5 pengeluaran terbesar, ekspor CSV rekap kategori (`category_summary_YYYYMMDD.csv`), serta ekspor/impor backup `.zip` (timpa total dengan *atomic rollback*).

## Privasi, Penyimpanan Lokal, & Retensi

Seluruh database transaksi, arsip foto nota, serta pemrosesan gambar OCR berjalan **100% lokal di perangkat** tanpa mengirim gambar nota ke server eksternal. Pada versi Android nantinya diterapkan agar data lokal tidak dicadangkan ke Google Drive.

- **Lokasi data Fase 1:** `./app_data/expenses.db` dan `./app_data/receipts/YYYY-MM/<uuid4>.jpg` (masuk `.gitignore`).
- **Retensi foto 3 bulan:** Saat sesi dibuka, file foto fisik transaksi berusia lebih dari 3 bulan kalender dihapus otomatis dari disk; baris transaksi di SQLite tetap dipertahankan (`receipt_path = NULL`).
- **Telemetri Streamlit dimatikan:** `.streamlit/config.toml` menetapkan `gatherUsageStats = false`.
- **Akses kamera:** Fitur kamera browser (`st.camera_input`) hanya tersedia pada origin `localhost` / `127.0.0.1` atau `HTTPS`. Jika izin ditolak atau kamera tidak tersedia, gunakan **Upload Gambar** atau **Teks Manual**.

Catatan: binary Google ML Kit pada versi Android dapat mengirimkan metrik diagnostik atau performa standar SDK ke Google saat perangkat terhubung ke internet sesuai *ML Kit Terms of Service*.

## Menjalankan Proyek (Fase 1)

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
streamlit run app.py
```

Menjalankan pengujian:

```powershell
pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest
```

## Lisensi

Proyek ini dirilis di bawah lisensi [MIT](LICENSE).
