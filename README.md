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

## Fase 2 — Aplikasi Android (`mobile_android/`)

**Status:** Milestone 2.1 (fondasi Flutter, skema SQLite `user_version = 1`, siklus hidup foto nota, serta Export/Import backup `.zip` atomik) sudah ditulis pada branch `phase-2`. **Kode Dart/Flutter belum diuji** karena Flutter SDK, JDK 17, dan Android SDK belum terpasang di mesin ini.

- **Application ID:** `id.notalens.app` (`minSdk = 26`, `targetSdk >= 34`, `android:allowBackup="false"`, tanpa izin `INTERNET` pada build rilis).
- **Struktur utama:**
  - `mobile_android/lib/core/models/expense.dart` — konstanta kategori, validasi input, dan model `Expense`.
  - `mobile_android/lib/core/database/database_helper.dart` — koneksi SQLite v1 & CRUD terparameterisasi.
  - `mobile_android/lib/core/storage/file_backup_service.dart` — siklus foto nota, anti-*Zip Slip*/*Zip Bomb*, dan *atomic rollback* impor `.zip`.
  - `mobile_android/android/app/proguard-rules.pro` — aturan `-keep` untuk Google ML Kit.
  - `mobile_android/test/database_test.dart` — pengujian DDL, validasi, CRUD, siklus foto, impor fixture Fase 1 (M-04), dan rollback.
- **Belum dikerjakan (menyusul):**
  - Milestone 2.2: kompresi adaptif gambar (`<= 300 KB`), retensi foto 3 bulan, `mlkit_ocr_service.dart`, dan `receipt_parser.dart` (paritas 100% korpus uji).
  - Milestone 2.3: layar Input/Riwayat/Laporan (`fl_chart`), ekspor CSV, *banner* pengingat backup `> 7 hari` (`last_backup_at`), keystore rilis, dan `app-release.apk`.

### Prasyarat & Perintah (Setelah Toolchain Terpasang)

Prasyarat: Flutter SDK `3.19+` (Dart `3.3+`), JDK `17`, Android SDK API `34+`, dan perangkat/emulator Android `8.0+`.

```powershell
cd mobile_android
flutter pub get
flutter analyze
flutter test
flutter run
```

> Catatan: file `android/gradlew`, `android/gradlew.bat`, `android/gradle/wrapper/gradle-wrapper.jar`, dan `android/local.properties` tidak disimpan di repo dan akan dibuat otomatis oleh Flutter saat perintah `flutter` dijalankan.

Membuat ulang fixture backup Fase 1 (`mobile_android/test/fixtures/phase1_backup.zip`):

```powershell
.venv\Scripts\python.exe scripts\make_phase1_fixture.py
```

### Peringatan Data Lokal Android (RK-01)

Data transaksi dan foto nota disimpan di *App-Specific Storage* dengan `android:allowBackup="false"`. Meng-*uninstall* aplikasi atau mengganti *signing key* (misalnya dari APK *debug* ke *release*) akan **menghapus seluruh data lokal**. Selalu ekspor backup `.zip` terlebih dahulu sebelum *uninstall* atau pembaruan APK manual.

## Lisensi

Proyek ini dirilis di bawah lisensi [MIT](LICENSE).
