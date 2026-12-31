/// Uji validasi gambar, kompresi adaptif JPEG (<= 300 KB),
/// retensi foto 3 bulan, dan pembersihan cache draft sementara.
library;

import 'dart:io';
import 'dart:math';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:image/image.dart' as img;
import 'package:notalens/core/database/database_helper.dart';
import 'package:notalens/core/storage/file_backup_service.dart';
import 'package:notalens/core/storage/receipt_image_service.dart';
import 'package:path/path.dart' as p;
import 'package:sqflite_common_ffi/sqflite_ffi.dart';

Uint8List _makeNoisyJpeg(int width, int height) {
  final image = img.Image(width: width, height: height, numChannels: 3);
  final rng = Random(42);
  for (var y = 0; y < height; y++) {
    for (var x = 0; x < width; x++) {
      image.setPixelRgb(
        x,
        y,
        rng.nextInt(256),
        rng.nextInt(256),
        rng.nextInt(256),
      );
    }
  }
  return Uint8List.fromList(img.encodeJpg(image, quality: 95));
}

void main() {
  sqfliteFfiInit();
  final Uint8List dummyJpeg = Uint8List.fromList(<int>[0xFF, 0xD8, 0xFF, 0xD9]);

  group('ReceiptImageService', () {
    test('menolak file kosong, ekstensi ilegal, magic salah, dan > 15 MB', () {
      expect(
        () => ReceiptImageService.validateImageBytes(Uint8List(0)),
        throwsA(isA<ImageValidationException>()),
      );
      expect(
        () => ReceiptImageService.validateImageBytes(
          dummyJpeg,
          filename: 'nota.pdf',
        ),
        throwsA(isA<ImageValidationException>()),
      );
      expect(
        () => ReceiptImageService.validateImageBytes(
          Uint8List.fromList(<int>[1, 2, 3, 4, 5]),
          filename: 'nota.jpg',
        ),
        throwsA(isA<ImageValidationException>()),
      );
      final oversized = Uint8List(ReceiptImageService.maxUploadBytes + 1);
      oversized[0] = 0xFF;
      oversized[1] = 0xD8;
      oversized[2] = 0xFF;
      expect(
        () => ReceiptImageService.validateImageBytes(oversized),
        throwsA(isA<ImageValidationException>()),
      );
    });

    test('mengompresi gambar RGB besar ber-noise ke JPEG <= 300 KB dan <= 1280px',
        () {
      final raw = _makeNoisyJpeg(1600, 1200);
      final compressed = ReceiptImageService.compressReceiptImage(
        raw,
        filename: 'struk.jpg',
      );
      expect(compressed.length, lessThanOrEqualTo(ReceiptImageService.maxReceiptBytes));
      expect(compressed[0], 0xFF);
      expect(compressed[1], 0xD8);
      expect(compressed[2], 0xFF);

      final decoded = img.decodeImage(compressed);
      expect(decoded, isNotNull);
      expect(max(decoded!.width, decoded.height), lessThanOrEqualTo(1280));
    });

    test('meratakan PNG transparan RGBA ke latar putih #FFFFFF', () {
      final rgba = img.Image(width: 200, height: 200, numChannels: 4);
      img.fill(rgba, color: img.ColorRgba8(0, 0, 0, 0));
      img.fillRect(
        rgba,
        x1: 60,
        y1: 60,
        x2: 140,
        y2: 140,
        color: img.ColorRgba8(0, 0, 0, 255),
      );
      final pngBytes = Uint8List.fromList(img.encodePng(rgba));

      final compressed = ReceiptImageService.compressReceiptImage(
        pngBytes,
        filename: 'transparan.png',
      );
      expect(compressed.length, lessThanOrEqualTo(ReceiptImageService.maxReceiptBytes));

      final decoded = img.decodeImage(compressed);
      expect(decoded, isNotNull);
      final corner = decoded!.getPixel(5, 5);
      expect(corner.r, greaterThanOrEqualTo(245));
      expect(corner.g, greaterThanOrEqualTo(245));
      expect(corner.b, greaterThanOrEqualTo(245));
    });

    test('long screenshot (rasio > 2.5) dibatasi lebar <= 800 dan tinggi <= 3200',
        () {
      final tall = img.Image(width: 1000, height: 4000, numChannels: 3);
      img.fill(tall, color: img.ColorRgb8(240, 240, 240));
      final raw = Uint8List.fromList(img.encodeJpg(tall, quality: 90));

      final compressed = ReceiptImageService.compressReceiptImage(
        raw,
        filename: 'long.jpg',
      );
      expect(compressed.length, lessThanOrEqualTo(ReceiptImageService.maxReceiptBytes));

      final decoded = img.decodeImage(compressed);
      expect(decoded, isNotNull);
      expect(decoded!.width, lessThanOrEqualTo(800));
      expect(decoded.height, lessThanOrEqualTo(3200));
    });
  });

  group('Retensi foto 3 bulan & cleanup cache draft', () {
    late Directory tempDir;
    late Directory cacheDir;
    late DatabaseHelper dbHelper;
    late FileBackupService service;

    setUp(() async {
      tempDir = await Directory.systemTemp.createTemp('notalens_ret_');
      cacheDir = Directory(p.join(tempDir.path, 'cache'));
      dbHelper = DatabaseHelper(
        dataDir: p.join(tempDir.path, 'app_data'),
        factory: databaseFactoryFfi,
      );
      await dbHelper.open();
      service = FileBackupService(dbHelper);
    });

    tearDown(() async {
      await dbHelper.close();
      if (await tempDir.exists()) {
        await tempDir.delete(recursive: true);
      }
    });

    test('subtractMonths menjepit akhir bulan dan rollover tahun', () {
      expect(
        DatabaseHelper.subtractMonths(DateTime(2026, 12, 28), 3),
        DateTime(2026, 9, 28),
      );
      expect(
        DatabaseHelper.subtractMonths(DateTime(2026, 2, 10), 3),
        DateTime(2025, 11, 10),
      );
      expect(
        DatabaseHelper.subtractMonths(DateTime(2026, 5, 31), 3),
        DateTime(2026, 2, 28),
      );
      expect(
        DatabaseHelper.subtractMonths(DateTime(2024, 5, 31), 3),
        DateTime(2024, 2, 29),
      );
    });

    test('pruneOldReceipts dan cleanupStaleDrafts bekerja sesuai PRD', () async {
      final refToday = DateTime(2026, 12, 28);
      final oldId = await service.saveNewExpense(
        expenseDate: '2026-09-20',
        itemName: 'Nota Lama',
        category: 'Belanja Harian',
        amount: 25000,
        inputSource: 'camera',
        receiptJpeg: dummyJpeg,
        today: refToday,
      );
      final recentId = await service.saveNewExpense(
        expenseDate: '2026-10-01',
        itemName: 'Nota Baru',
        category: 'Makanan & Minuman',
        amount: 35000,
        inputSource: 'screenshot',
        receiptJpeg: dummyJpeg,
        today: refToday,
      );

      final oldBefore = await dbHelper.getExpense(oldId);
      final recentBefore = await dbHelper.getExpense(recentId);
      expect(oldBefore!.receiptPath, isNotNull);
      expect(recentBefore!.receiptPath, isNotNull);

      final oldFile = File(service.safeReceiptAbsPath(oldBefore.receiptPath!)!);
      final recentFile =
          File(service.safeReceiptAbsPath(recentBefore.receiptPath!)!);
      expect(await oldFile.exists(), isTrue);
      expect(await recentFile.exists(), isTrue);

      final now = DateTime(2026, 12, 28, 12, 0);
      final staleDraft = await ReceiptImageService.saveDraftImage(
        dummyJpeg,
        cacheDir.path,
      );
      await staleDraft.setLastModified(now.subtract(const Duration(hours: 2)));
      final freshDraft = await ReceiptImageService.saveDraftImage(
        dummyJpeg,
        cacheDir.path,
      );
      await freshDraft.setLastModified(now.subtract(const Duration(minutes: 10)));

      final summary = await service.runStartupMaintenance(
        cacheRoot: cacheDir.path,
        today: refToday,
        now: now,
      );
      expect(summary.prunedReceipts, 1);
      expect(summary.deletedDrafts, 1);

      final oldAfter = await dbHelper.getExpense(oldId);
      final recentAfter = await dbHelper.getExpense(recentId);
      expect(oldAfter, isNotNull);
      expect(oldAfter!.receiptPath, isNull);
      expect(oldAfter.inputSource, oldBefore.inputSource);
      expect(oldAfter.updatedAt, oldBefore.updatedAt);
      expect(await oldFile.exists(), isFalse);
      expect(await Directory(p.dirname(oldFile.path)).exists(), isFalse);

      expect(recentAfter!.receiptPath, recentBefore.receiptPath);
      expect(await recentFile.exists(), isTrue);

      expect(await staleDraft.exists(), isFalse);
      expect(await freshDraft.exists(), isTrue);
    });
  });
}
