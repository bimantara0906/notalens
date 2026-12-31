# NotaLens

Aplikasi pencatat pengeluaran harian yang *local-first* dan *offline-capable*, dilengkapi pemindaian struk/nota otomatis langsung di perangkat.

## Fitur Utama

- **Catat Pengeluaran:** Tambah transaksi secara manual, melalui foto kamera, atau unggah gambar/screenshot nota.
- **Pemindaian Nota Otomatis:** Mengekstrak informasi transaksi dari struk/nota secara lokal untuk ditinjau dan dikonfirmasi sebelum disimpan.
- **Riwayat Transaksi:** Cari dan filter transaksi berdasarkan periode, kategori, atau sumber, kelola foto nota, ubah/hapus catatan, serta ekspor ke CSV.
- **Laporan & Backup:** Pantau ringkasan pengeluaran harian, mingguan, bulanan, dan per kategori, lengkap dengan ekspor laporan serta backup/pemulihan data (`.zip`).

## Privasi & Penyimpanan Lokal

- Seluruh data transaksi, arsip foto nota, dan pemindaian nota diproses **100% lokal di perangkat** tanpa mengirim data ke server eksternal.
- Foto nota yang berusia lebih dari 3 bulan dibersihkan secara otomatis untuk menghemat ruang, sementara catatan transaksinya tetap tersimpan.
- Pada versi mobile, menghapus aplikasi akan menghapus data lokal di perangkat; ekspor backup `.zip` secara berkala sebelum menghapus atau memperbarui aplikasi.

## Tahap Pengembangan

1. **Fase 1 (Selesai):** Versi web lokal untuk penggunaan harian dan validasi fitur inti.
2. **Fase 2 (Dalam Pengembangan):** Aplikasi mobile Android dengan format data dan backup yang kompatibel.

## Cara Menjalankan

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
streamlit run app.py
```

## Lisensi

Proyek ini dirilis di bawah lisensi [MIT](LICENSE).
