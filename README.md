# NotaLens

Aplikasi pencatat pengeluaran harian *local-first* dan *offline-capable* dengan ekstraksi struk/nota menggunakan OCR *on-device*.

## Rencana Pengembangan (2 Fase)

1. **Fase 1 — Demo Web Lokal (Streamlit + Python):** Validasi alur UX, OCR offline (`rapidocr-onnxruntime`), parser nota Indonesia, SQLite lokal (`user_version = 1`), laporan mingguan/bulanan, serta ekspor/impor backup `.zip`.
2. **Fase 2 — Aplikasi Android (Flutter):** Produk akhir berbasis Flutter dengan skema SQLite dan format backup `.zip` yang kompatibel penuh. Direktori `mobile_android/` akan di-generate terpisah pada tahap migrasi Flutter.

## Privasi & Penyimpanan Lokal

Seluruh database transaksi, arsip foto nota, serta pemrosesan gambar OCR berjalan **100% lokal di perangkat** tanpa mengirim gambar nota ke server eksternal. Pada versi Android nantinya, `android:allowBackup="false"` diterapkan agar data lokal tidak dicadangkan ke Google Drive.

Catatan: binary Google ML Kit pada versi Android dapat mengirimkan metrik diagnostik atau performa standar SDK ke Google saat perangkat terhubung ke internet sesuai *ML Kit Terms of Service*.

## Menjalankan Proyek (Fase 1)

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
streamlit run app.py
```

Menjalankan pengujian:

```bash
pytest
```

## Lisensi

Proyek ini dirilis di bawah lisensi [MIT](LICENSE).
