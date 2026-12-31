import 'dart:io';
import 'dart:math';
import 'dart:typed_data';

import 'package:archive/archive_io.dart';
import 'package:path/path.dart' as p;
import 'package:sqflite/sqflite.dart';

import '../database/database_helper.dart';
import '../models/expense.dart';

class BackupImportException implements Exception {
  BackupImportException(this.message);

  final String message;

  @override
  String toString() => message;
}

/// Siklus hidup file foto nota serta Export/Import backup .zip atomik
/// (port dari core/storage.py).
class FileBackupService {
  FileBackupService(
    this.dbHelper, {
    this.maxZipEntries = defaultMaxZipEntries,
    this.maxZipTotalBytes = defaultMaxZipTotalBytes,
    this.verifyDb,
  });

  static const int maxReceiptBytes = 307200; // 300 KB
  static const int receiptRetentionMonths = 3;
  static const int defaultMaxZipEntries = 25000;
  static const int defaultMaxZipTotalBytes = 500 * 1024 * 1024; // 500 MB
  static const String receiptsDirName = 'receipts';
  static const String draftCacheDirName = 'drafts';
  static const String stagingDirName = '_import_staging';
  static const String backupOldDirName = '_backup_old';

  final DatabaseHelper dbHelper;
  final int maxZipEntries;
  final int maxZipTotalBytes;

  /// Hook opsional untuk pengujian rollback setelah atomic swap.
  final Future<void> Function(DatabaseHelper dbHelper)? verifyDb;

  String get dataDir => dbHelper.dataDir;

  static String _uuid4() {
    final rng = Random.secure();
    final bytes = List<int>.generate(16, (_) => rng.nextInt(256));
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    final hex = bytes.map((b) => b.toRadixString(16).padLeft(2, '0')).join();
    return '${hex.substring(0, 8)}-'
        '${hex.substring(8, 12)}-'
        '${hex.substring(12, 16)}-'
        '${hex.substring(16, 20)}-'
        '${hex.substring(20, 32)}';
  }

  static String backupZipFileName(DateTime dt) {
    String p2(int n) => n.toString().padLeft(2, '0');
    String p4(int n) => n.toString().padLeft(4, '0');
    return 'expense_backup_${p4(dt.year)}${p2(dt.month)}${p2(dt.day)}'
        '_${p2(dt.hour)}${p2(dt.minute)}${p2(dt.second)}.zip';
  }

  /// Menulis JPEG terkompresi ke `receipts/YYYY-MM/<uuid4>.jpg` dan mengembalikan path POSIX.
  Future<String> writeReceiptFile(Uint8List jpegBytes, String expenseDate) async {
    if (jpegBytes.length > maxReceiptBytes) {
      throw ArgumentError(
        'Ukuran foto nota melebihi batas $maxReceiptBytes byte.',
      );
    }
    final ym = expenseDate.substring(0, 7);
    final rel = '$receiptsDirName/$ym/${_uuid4()}.jpg';
    final dest = File(p.join(dataDir, receiptsDirName, ym, p.posix.basename(rel)));
    await dest.parent.create(recursive: true);
    await dest.writeAsBytes(jpegBytes, flush: true);
    return rel;
  }

  /// Mengembalikan path absolut aman di dalam receipts/, atau null jika tidak valid.
  String? safeReceiptAbsPath(String relPath) {
    if (relPath.isEmpty || relPath.contains(r'\') || relPath.startsWith('/')) {
      return null;
    }
    final segments = relPath.split('/');
    if (segments.isEmpty ||
        segments.first != receiptsDirName ||
        segments.any((s) => s.isEmpty || s == '.' || s == '..')) {
      return null;
    }
    final baseDir = p.normalize(p.join(dataDir, receiptsDirName));
    final target = p.normalize(p.joinAll(<String>[dataDir, ...segments]));
    if (!p.isWithin(baseDir, target)) {
      return null;
    }
    return target;
  }

  /// Menghapus file foto nota jika tidak lagi direferensikan baris lain.
  Future<void> deleteReceiptIfOrphan(String? relPath) async {
    if (relPath == null || relPath.isEmpty) {
      return;
    }
    if (await dbHelper.receiptPathInUse(relPath)) {
      return;
    }
    final absPath = safeReceiptAbsPath(relPath);
    if (absPath == null) {
      return;
    }
    final file = File(absPath);
    if (await file.exists()) {
      await file.delete();
    }
  }

  /// Validasi, tulis file foto (bila ada), lalu INSERT; hapus file jika INSERT gagal.
  Future<int> saveNewExpense({
    required Object? expenseDate,
    required Object? itemName,
    required Object? category,
    required Object? amount,
    required Object? inputSource,
    Object? notes,
    Uint8List? receiptJpeg,
    DateTime? today,
  }) async {
    final cleaned = validateExpenseFields(
      expenseDate: expenseDate,
      itemName: itemName,
      category: category,
      amount: amount,
      notes: notes,
      today: today,
    );
    final source = validateInputSource(inputSource);

    String? receiptPath;
    if (receiptJpeg != null) {
      receiptPath = await writeReceiptFile(receiptJpeg, cleaned.expenseDate);
    }
    try {
      return await dbHelper.insertExpense(
        expenseDate: cleaned.expenseDate,
        itemName: cleaned.itemName,
        category: cleaned.category,
        amount: cleaned.amount,
        inputSource: source,
        notes: cleaned.notes,
        receiptPath: receiptPath,
        today: today,
      );
    } catch (_) {
      if (receiptPath != null) {
        final absPath = safeReceiptAbsPath(receiptPath);
        if (absPath != null) {
          final file = File(absPath);
          if (await file.exists()) {
            await file.delete();
          }
        }
      }
      rethrow;
    }
  }

  /// Memperbarui transaksi beserta siklus hidup foto (ganti/lepas/hapus yatim).
  Future<void> saveExpenseUpdate(
    int expenseId, {
    required Object? expenseDate,
    required Object? itemName,
    required Object? category,
    required Object? amount,
    required Object? notes,
    Uint8List? newReceiptJpeg,
    bool removeReceipt = false,
    DateTime? today,
  }) async {
    final current = await dbHelper.getExpense(expenseId);
    if (current == null) {
      throw ExpenseNotFoundException(expenseId);
    }

    final cleaned = validateExpenseFields(
      expenseDate: expenseDate,
      itemName: itemName,
      category: category,
      amount: amount,
      notes: notes,
      today: today,
    );

    String? newRel;
    final String? targetReceiptPath;
    if (newReceiptJpeg != null) {
      newRel = await writeReceiptFile(newReceiptJpeg, cleaned.expenseDate);
      targetReceiptPath = newRel;
    } else if (removeReceipt) {
      targetReceiptPath = null;
    } else {
      targetReceiptPath = current.receiptPath;
    }

    final String? oldReceiptPath;
    try {
      oldReceiptPath = await dbHelper.updateExpense(
        expenseId,
        expenseDate: cleaned.expenseDate,
        itemName: cleaned.itemName,
        category: cleaned.category,
        amount: cleaned.amount,
        notes: cleaned.notes,
        receiptPath: targetReceiptPath,
        today: today,
      );
    } catch (_) {
      if (newRel != null) {
        final absPath = safeReceiptAbsPath(newRel);
        if (absPath != null) {
          final file = File(absPath);
          if (await file.exists()) {
            await file.delete();
          }
        }
      }
      rethrow;
    }

    if (oldReceiptPath != null &&
        oldReceiptPath.isNotEmpty &&
        oldReceiptPath != targetReceiptPath) {
      await deleteReceiptIfOrphan(oldReceiptPath);
    }
  }

  /// Menghapus transaksi lalu membersihkan file foto nota yatim bila ada.
  Future<void> deleteExpenseWithReceipt(int expenseId) async {
    final oldReceiptPath = await dbHelper.deleteExpense(expenseId);
    await deleteReceiptIfOrphan(oldReceiptPath);
  }

  /// Menghapus file foto transaksi > [retentionMonths] bulan lalu;
  /// baris SQLite tetap dipertahankan dengan receipt_path = NULL.
  Future<int> pruneOldReceipts({
    DateTime? today,
    int retentionMonths = receiptRetentionMonths,
  }) async {
    final refToday = today ?? localToday();
    final cutoff = DatabaseHelper.subtractMonths(refToday, retentionMonths);
    final expired = await dbHelper.findExpiredReceiptRows(cutoff);
    if (expired.isEmpty) {
      return 0;
    }

    await dbHelper.clearReceiptPaths(expired.map((e) => e.id).toList());
    final receiptsRoot = p.normalize(p.join(dataDir, receiptsDirName));
    final uniquePaths = <String>{for (final row in expired) row.receiptPath};
    for (final relPath in uniquePaths) {
      final absPath = safeReceiptAbsPath(relPath);
      await deleteReceiptIfOrphan(relPath);
      if (absPath != null) {
        final parentDir = Directory(p.dirname(absPath));
        if (p.normalize(parentDir.path) != receiptsRoot &&
            await parentDir.exists()) {
          final isEmpty = await parentDir.list().isEmpty;
          if (isEmpty) {
            await parentDir.delete();
          }
        }
      }
    }
    return expired.length;
  }

  /// Menghapus file draft sementara di `<cacheRoot>/drafts/` yang berusia > [maxAge].
  static Future<int> cleanupStaleDrafts(
    String cacheRoot, {
    DateTime? now,
    Duration maxAge = const Duration(hours: 1),
  }) async {
    final draftsDir = Directory(p.join(cacheRoot, draftCacheDirName));
    if (!await draftsDir.exists()) {
      return 0;
    }
    final refNow = now ?? DateTime.now();
    var deleted = 0;
    await for (final entity in draftsDir.list()) {
      if (entity is! File) {
        continue;
      }
      final modified = await entity.lastModified();
      if (refNow.difference(modified) > maxAge) {
        await entity.delete();
        deleted += 1;
      }
    }
    return deleted;
  }

  /// Pemeliharaan saat aplikasi dibuka: retensi foto 3 bulan + cleanup cache draft.
  Future<({int prunedReceipts, int deletedDrafts})> runStartupMaintenance({
    required String cacheRoot,
    DateTime? today,
    DateTime? now,
  }) async {
    final pruned = await pruneOldReceipts(today: today);
    final deleted = await cleanupStaleDrafts(cacheRoot, now: now);
    return (prunedReceipts: pruned, deletedDrafts: deleted);
  }

  /// Membuat backup konsisten expenses.db + receipts/ ke file .zip.
  Future<File> exportBackupZip(String destPath) async {
    await Directory(dataDir).create(recursive: true);
    final destFile = File(destPath);
    await destFile.parent.create(recursive: true);

    await dbHelper.db.rawQuery('PRAGMA wal_checkpoint(FULL)');

    final tmpDb = File(
      p.join(dataDir, '_export_${DateTime.now().microsecondsSinceEpoch}.db'),
    );
    try {
      await File(dbHelper.dbPath).copy(tmpDb.path);

      final encoder = ZipFileEncoder();
      encoder.create(destFile.path);
      try {
        await encoder.addFile(tmpDb, DatabaseHelper.dbFileName);

        final receiptsDir = Directory(p.join(dataDir, receiptsDirName));
        if (await receiptsDir.exists()) {
          final files = <({String relPosix, File file})>[];
          await for (final entity in receiptsDir.list(recursive: true)) {
            if (entity is File) {
              final rel = p.relative(entity.path, from: dataDir);
              final relPosix = p.split(rel).join('/');
              files.add((relPosix: relPosix, file: entity));
            }
          }
          files.sort((a, b) => a.relPosix.compareTo(b.relPosix));
          for (final item in files) {
            await encoder.addFile(item.file, item.relPosix);
          }
        }
      } finally {
        await encoder.close();
      }
    } finally {
      if (await tmpDb.exists()) {
        await tmpDb.delete();
      }
    }
    return destFile;
  }

  List<String> _validateZipEntryName(String name, bool isDir) {
    if (name.contains(r'\')) {
      throw BackupImportException(
        'Arsip mengandung path tidak aman (backslash): $name',
      );
    }
    if (name.startsWith('/')) {
      throw BackupImportException(
        'Arsip mengandung path absolut yang tidak diizinkan: $name',
      );
    }
    final trimmed = name.replaceFirst(RegExp(r'/+$'), '');
    final segments =
        trimmed.split('/').where((s) => s.isNotEmpty && s != '.').toList();
    if (segments.isEmpty) {
      throw BackupImportException('Arsip mengandung entry path kosong.');
    }
    if (segments.first.contains(':')) {
      throw BackupImportException(
        'Arsip mengandung path drive yang tidak diizinkan: $name',
      );
    }
    if (segments.contains('..')) {
      throw BackupImportException(
        "Arsip mengandung path traversal ('..') yang tidak diizinkan: $name",
      );
    }
    final normalized = segments.join('/');
    if (normalized == DatabaseHelper.dbFileName && !isDir) {
      return segments;
    }
    if (normalized == receiptsDirName && isDir) {
      return segments;
    }
    if (segments.first == receiptsDirName) {
      return segments;
    }
    throw BackupImportException(
      'Arsip mengandung file di luar kontrak backup: $name',
    );
  }

  Future<void> _validateStagingDb(String stagingDbPath) async {
    if (!await File(stagingDbPath).exists()) {
      throw BackupImportException(
        'Arsip backup tidak memuat file expenses.db.',
      );
    }
    Database? conn;
    try {
      conn = await dbHelper.factory.openDatabase(
        stagingDbPath,
        options: OpenDatabaseOptions(readOnly: true, singleInstance: false),
      );
      final integrityRows = await conn.rawQuery('PRAGMA integrity_check');
      if (integrityRows.isEmpty ||
          integrityRows.first.values.first?.toString() != 'ok') {
        throw BackupImportException(
          'Pemeriksaan integritas database backup gagal.',
        );
      }
      final versionRows = await conn.rawQuery('PRAGMA user_version');
      final version = versionRows.isEmpty
          ? -1
          : (versionRows.first.values.first! as num).toInt();
      if (version != DatabaseHelper.schemaVersion) {
        throw BackupImportException(
          'Versi skema backup ($version) tidak cocok dengan versi aplikasi '
          '(${DatabaseHelper.schemaVersion}).',
        );
      }
      final infoRows = await conn.rawQuery('PRAGMA table_info(expenses)');
      final cols = infoRows.map((r) => r['name'].toString()).toSet();
      final missing =
          expectedColumns.where((c) => !cols.contains(c)).toList();
      if (missing.isNotEmpty) {
        throw BackupImportException(
          'Skema tabel expenses tidak lengkap, kolom hilang: ${missing.join(', ')}.',
        );
      }
      final pathRows = await conn.rawQuery(
        'SELECT receipt_path FROM expenses WHERE receipt_path IS NOT NULL',
      );
      for (final row in pathRows) {
        final rp = row['receipt_path']!.toString();
        final segs = rp.split('/');
        if (rp.contains(r'\') ||
            rp.startsWith('/') ||
            segs.contains('..') ||
            !rp.startsWith('$receiptsDirName/')) {
          throw BackupImportException(
            'Database backup mengandung receipt_path tidak aman: $rp',
          );
        }
      }
    } on BackupImportException {
      rethrow;
    } catch (_) {
      throw BackupImportException('File expenses.db dalam arsip rusak.');
    } finally {
      if (conn != null && conn.isOpen) {
        await conn.close();
      }
    }
  }

  Future<void> _defaultVerifyDb(DatabaseHelper helper) async {
    await helper.open();
    final rows = await helper.db.rawQuery('PRAGMA integrity_check');
    if (rows.isEmpty || rows.first.values.first?.toString() != 'ok') {
      throw BackupImportException(
        'Verifikasi integritas database setelah pemulihan gagal.',
      );
    }
  }

  void _moveEntity(String fromPath, String toPath) {
    final type = FileSystemEntity.typeSync(fromPath, followLinks: false);
    if (type == FileSystemEntityType.directory) {
      Directory(fromPath).renameSync(toPath);
    } else if (type != FileSystemEntityType.notFound) {
      File(fromPath).renameSync(toPath);
    }
  }

  void _removeEntity(String path) {
    final type = FileSystemEntity.typeSync(path, followLinks: false);
    if (type == FileSystemEntityType.directory) {
      Directory(path).deleteSync(recursive: true);
    } else if (type != FileSystemEntityType.notFound) {
      File(path).deleteSync();
    }
  }

  /// Memulihkan backup .zip (full overwrite dengan atomic rollback).
  /// Invarian: koneksi [dbHelper] selalu kembali terbuka pada setiap jalur keluar.
  Future<void> importBackupZip(String zipPath) async {
    await Directory(dataDir).create(recursive: true);
    final stagingDir = Directory(p.join(dataDir, stagingDirName));
    final backupOldDir = Directory(p.join(dataDir, backupOldDirName));

    if (await stagingDir.exists()) {
      await stagingDir.delete(recursive: true);
    }
    await stagingDir.create(recursive: true);

    try {
      final input = InputFileStream(zipPath);
      try {
        final Archive archive;
        try {
          archive = ZipDecoder().decodeStream(input);
        } catch (_) {
          throw BackupImportException(
            'File yang diunggah bukan arsip .zip valid.',
          );
        }

        if (archive.files.length > maxZipEntries) {
          throw BackupImportException(
            'Jumlah entry arsip melebihi batas maksimum ($maxZipEntries).',
          );
        }

        var declaredTotal = 0;
        for (final file in archive.files) {
          declaredTotal += file.size;
        }
        if (declaredTotal > maxZipTotalBytes) {
          throw BackupImportException(
            'Total ukuran hasil ekstraksi melebihi batas maksimum 500 MB.',
          );
        }

        var hasDb = false;
        final validated =
            <({ArchiveFile file, List<String> segments, bool isDir})>[];
        for (final file in archive.files) {
          final isDir = !file.isFile;
          final segs = _validateZipEntryName(file.name, isDir);
          if (segs.length == 1 &&
              segs.first == DatabaseHelper.dbFileName &&
              !isDir) {
            hasDb = true;
          }
          validated.add((file: file, segments: segs, isDir: isDir));
        }

        if (!hasDb) {
          throw BackupImportException(
            'Arsip backup tidak memuat file expenses.db di root.',
          );
        }

        final stagingNorm = p.normalize(stagingDir.path);
        var extractedBytes = 0;
        for (final entry in validated) {
          final target =
              p.normalize(p.joinAll(<String>[stagingNorm, ...entry.segments]));
          if (!p.isWithin(stagingNorm, target)) {
            throw BackupImportException(
              'Arsip mengandung path di luar folder staging: ${entry.file.name}',
            );
          }
          if (entry.isDir) {
            await Directory(target).create(recursive: true);
            continue;
          }
          final outFile = File(target);
          await outFile.parent.create(recursive: true);
          final data = entry.file.content;
          extractedBytes += data.length;
          if (extractedBytes > maxZipTotalBytes) {
            throw BackupImportException(
              'Total ukuran hasil ekstraksi melebihi batas maksimum 500 MB.',
            );
          }
          await outFile.writeAsBytes(data, flush: true);
        }
      } finally {
        await input.close();
      }

      final stagingDbPath = p.join(stagingDir.path, DatabaseHelper.dbFileName);
      await _validateStagingDb(stagingDbPath);

      final stagingReceiptsDir = Directory(p.join(stagingDir.path, receiptsDirName));
      if (!await stagingReceiptsDir.exists()) {
        await stagingReceiptsDir.create(recursive: true);
      }

      // shortcut: a stale dir only exists after a hard crash mid-swap
      if (await backupOldDir.exists()) {
        await backupOldDir.delete(recursive: true);
      }
      await backupOldDir.create(recursive: true);

      const swapItems = <String>[
        DatabaseHelper.dbFileName,
        '${DatabaseHelper.dbFileName}-wal',
        '${DatabaseHelper.dbFileName}-shm',
        receiptsDirName,
      ];
      final movedToOld = <String>[];
      final movedToLive = <String>[];

      await dbHelper.close();
      try {
        for (final item in swapItems) {
          final livePath = p.join(dataDir, item);
          final type = FileSystemEntity.typeSync(livePath, followLinks: false);
          if (type != FileSystemEntityType.notFound) {
            _moveEntity(livePath, p.join(backupOldDir.path, item));
            movedToOld.add(item);
          }
        }

        _moveEntity(stagingDbPath, p.join(dataDir, DatabaseHelper.dbFileName));
        movedToLive.add(DatabaseHelper.dbFileName);
        _moveEntity(stagingReceiptsDir.path, p.join(dataDir, receiptsDirName));
        movedToLive.add(receiptsDirName);

        final verifier = verifyDb ?? _defaultVerifyDb;
        await verifier(dbHelper);
      } catch (exc) {
        if (dbHelper.isOpen) {
          await dbHelper.close();
        }
        for (final item in swapItems) {
          if (movedToLive.contains(item) || movedToOld.contains(item)) {
            _removeEntity(p.join(dataDir, item));
          }
        }
        for (final item in movedToOld) {
          final oldPath = p.join(backupOldDir.path, item);
          final type = FileSystemEntity.typeSync(oldPath, followLinks: false);
          if (type != FileSystemEntityType.notFound) {
            _moveEntity(oldPath, p.join(dataDir, item));
          }
        }
        if (await backupOldDir.exists()) {
          await backupOldDir.delete(recursive: true);
        }
        await dbHelper.open();
        if (exc is BackupImportException) {
          rethrow;
        }
        throw BackupImportException(
          'Gagal menerapkan backup baru; data lama dipulihkan: $exc',
        );
      }

      if (await backupOldDir.exists()) {
        await backupOldDir.delete(recursive: true);
      }
    } finally {
      if (await stagingDir.exists()) {
        await stagingDir.delete(recursive: true);
      }
    }
  }
}
