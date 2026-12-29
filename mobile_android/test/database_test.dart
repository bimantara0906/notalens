import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:archive/archive.dart';
import 'package:crypto/crypto.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:notalens/core/database/database_helper.dart';
import 'package:notalens/core/models/expense.dart';
import 'package:notalens/core/storage/file_backup_service.dart';
import 'package:path/path.dart' as p;
import 'package:sqflite_common_ffi/sqflite_ffi.dart';

Future<Map<String, String>> sha256Tree(String receiptsDirPath) async {
  final dir = Directory(receiptsDirPath);
  if (!await dir.exists()) {
    return <String, String>{};
  }
  final parent = p.dirname(receiptsDirPath);
  final result = <String, String>{};
  await for (final entity in dir.list(recursive: true)) {
    if (entity is File) {
      final rel = p.split(p.relative(entity.path, from: parent)).join('/');
      final bytes = await entity.readAsBytes();
      result[rel] = sha256.convert(bytes).toString();
    }
  }
  final sortedKeys = result.keys.toList()..sort();
  return <String, String>{for (final k in sortedKeys) k: result[k]!};
}

Future<List<Map<String, Object?>>> allRows(DatabaseHelper helper) async {
  final rows = await helper.db.rawQuery('SELECT * FROM expenses ORDER BY id');
  return rows.map((r) => Map<String, Object?>.from(r)).toList();
}

Future<File> writeZipFromEntries(
  String path,
  List<ArchiveFile> entries,
) async {
  final archive = Archive();
  for (final entry in entries) {
    archive.addFile(entry);
  }
  final encoded = ZipEncoder().encode(archive);
  final file = File(path);
  await file.writeAsBytes(encoded, flush: true);
  return file;
}

Future<Uint8List> createCustomSchemaDbBytes({
  required String tempDir,
  required int userVersion,
  String? badReceiptPath,
}) async {
  final dbFilePath = p.join(tempDir, 'custom_$userVersion.db');
  final conn = await databaseFactoryFfi.openDatabase(
    dbFilePath,
    options: OpenDatabaseOptions(singleInstance: false),
  );
  try {
    for (final stmt in DatabaseHelper.schemaStatements) {
      await conn.execute(stmt);
    }
    await conn.execute('PRAGMA user_version = $userVersion');
    if (badReceiptPath != null) {
      await conn.rawInsert(
        '''
INSERT INTO expenses (
    expense_date, item_name, category, amount, input_source,
    receipt_path, notes, created_at, updated_at
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
''',
        <Object?>[
          '2026-12-20',
          'Uji Bad Path',
          'Lainnya',
          1000,
          'camera',
          badReceiptPath,
          null,
          '2026-12-20T00:00:00Z',
          '2026-12-20T00:00:00Z',
        ],
      );
    }
  } finally {
    await conn.close();
  }
  return File(dbFilePath).readAsBytes();
}

void main() {
  sqfliteFfiInit();
  final DateTime refToday = DateTime(2026, 12, 28);
  final Uint8List dummyJpeg = Uint8List.fromList(<int>[0xFF, 0xD8, 0xFF, 0xD9]);

  late Directory tempDir;
  late DatabaseHelper dbHelper;
  late FileBackupService service;

  setUp(() async {
    tempDir = await Directory.systemTemp.createTemp('notalens_test_');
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

  test('skema baru: user_version 1, kolom baku, dan kedua indeks tersedia', () async {
    final versionRows = await dbHelper.db.rawQuery('PRAGMA user_version');
    expect((versionRows.first.values.first! as num).toInt(), 1);

    final infoRows = await dbHelper.db.rawQuery('PRAGMA table_info(expenses)');
    final cols = infoRows.map((r) => r['name'].toString()).toList();
    expect(cols, equals(expectedColumns));

    final indexRows = await dbHelper.db.rawQuery(
      "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'expenses'",
    );
    final indexNames = indexRows.map((r) => r['name'].toString()).toSet();
    expect(indexNames, contains('idx_expenses_date'));
    expect(indexNames, contains('idx_expenses_category'));
  });

  test('DDL CHECK menolak nilai ilegal pada raw insert', () async {
    Future<void> rawInsert({
      String expenseDate = '2026-12-20',
      String category = 'Lainnya',
      int amount = 5000,
    }) {
      return dbHelper.db.rawInsert(
        '''
INSERT INTO expenses (
    expense_date, item_name, category, amount, input_source,
    receipt_path, notes, created_at, updated_at
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
''',
        <Object?>[
          expenseDate,
          'Item Uji',
          category,
          amount,
          'manual',
          null,
          null,
          '2026-12-20T00:00:00Z',
          '2026-12-20T00:00:00Z',
        ],
      );
    }

    await expectLater(rawInsert(category: 'Kategori Palsu'), throwsA(isA<DatabaseException>()));
    await expectLater(rawInsert(amount: 0), throwsA(isA<DatabaseException>()));
    await expectLater(rawInsert(amount: 1000000001), throwsA(isA<DatabaseException>()));
    await expectLater(rawInsert(expenseDate: '20-12-2026'), throwsA(isA<DatabaseException>()));
  });

  test('validasi field: tanggal masa depan, kalender invalid, nama, notes, multi-error', () {
    expect(
      () => validateExpenseFields(
        expenseDate: '2026-12-29',
        itemName: 'Belanja',
        category: 'Belanja Harian',
        amount: 1000,
        notes: null,
        today: refToday,
      ),
      throwsA(
        isA<ValidationException>().having(
          (e) => e.errors.keys,
          'error keys',
          contains('expense_date'),
        ),
      ),
    );

    expect(
      () => validateExpenseFields(
        expenseDate: '2026-02-30',
        itemName: '   ',
        category: 'Tidak Ada',
        amount: 0,
        notes: 'a' * 501,
        today: refToday,
      ),
      throwsA(
        isA<ValidationException>().having(
          (e) => e.errors.keys,
          'all error keys',
          containsAll(<String>[
            'expense_date',
            'item_name',
            'category',
            'amount',
            'notes',
          ]),
        ),
      ),
    );

    expect(
      () => validateExpenseFields(
        expenseDate: '2026-12-20',
        itemName: 'a' * 121,
        category: 'Lainnya',
        amount: 1000,
        notes: '',
        today: refToday,
      ),
      throwsA(
        isA<ValidationException>().having(
          (e) => e.errors.keys,
          'item_name key',
          contains('item_name'),
        ),
      ),
    );

    final cleaned = validateExpenseFields(
      expenseDate: '2026-12-20',
      itemName: '  Kopi  ',
      category: 'Makanan & Minuman',
      amount: 15000,
      notes: '   ',
      today: refToday,
    );
    expect(cleaned.itemName, 'Kopi');
    expect(cleaned.notes, isNull);
  });

  test('CRUD lengkap menjaga input_source tetap immutable', () async {
    final id = await dbHelper.insertExpense(
      expenseDate: '2026-12-20',
      itemName: 'Warung Contoh',
      category: 'Makanan & Minuman',
      amount: 25000,
      inputSource: 'camera',
      notes: 'Catatan awal',
      today: refToday,
    );

    final created = await dbHelper.getExpense(id);
    expect(created, isNotNull);
    expect(created!.inputSource, 'camera');
    expect(created.amount, 25000);

    await dbHelper.updateExpense(
      id,
      expenseDate: '2026-12-21',
      itemName: 'Warung Contoh Baru',
      category: 'Belanja Harian',
      amount: 30000,
      notes: 'Catatan diubah',
      receiptPath: null,
      today: refToday,
    );

    final updated = await dbHelper.getExpense(id);
    expect(updated, isNotNull);
    expect(updated!.itemName, 'Warung Contoh Baru');
    expect(updated.category, 'Belanja Harian');
    expect(updated.amount, 30000);
    expect(updated.inputSource, 'camera');
    expect(updated.updatedAt, isNotEmpty);

    await dbHelper.deleteExpense(id);
    expect(await dbHelper.getExpense(id), isNull);

    await expectLater(
      dbHelper.updateExpense(
        9999,
        expenseDate: '2026-12-20',
        itemName: 'X',
        category: 'Lainnya',
        amount: 1000,
        notes: null,
        receiptPath: null,
        today: refToday,
      ),
      throwsA(isA<ExpenseNotFoundException>()),
    );
    await expectLater(
      dbHelper.deleteExpense(9999),
      throwsA(isA<ExpenseNotFoundException>()),
    );
  });

  test('siklus foto nota: ganti, lepas, path bersama, hapus yatim, file hilang', () async {
    final id1 = await service.saveNewExpense(
      expenseDate: '2026-12-20',
      itemName: 'Toko A',
      category: 'Belanja Harian',
      amount: 10000,
      inputSource: 'camera',
      receiptJpeg: dummyJpeg,
      today: refToday,
    );
    final exp1 = (await dbHelper.getExpense(id1))!;
    final firstPath = exp1.receiptPath!;
    final firstAbs = service.safeReceiptAbsPath(firstPath)!;
    expect(await File(firstAbs).exists(), isTrue);

    // Ganti foto menghapus foto lama yang yatim.
    await service.saveExpenseUpdate(
      id1,
      expenseDate: '2026-12-20',
      itemName: 'Toko A',
      category: 'Belanja Harian',
      amount: 12000,
      notes: null,
      newReceiptJpeg: dummyJpeg,
      today: refToday,
    );
    final secondPath = (await dbHelper.getExpense(id1))!.receiptPath!;
    final secondAbs = service.safeReceiptAbsPath(secondPath)!;
    expect(secondPath, isNot(equals(firstPath)));
    expect(await File(firstAbs).exists(), isFalse);
    expect(await File(secondAbs).exists(), isTrue);

    // Path bersama tidak boleh dihapus saat salah satu baris melepas/menghapusnya.
    final id2 = await dbHelper.insertExpense(
      expenseDate: '2026-12-21',
      itemName: 'Toko B',
      category: 'Belanja Harian',
      amount: 5000,
      inputSource: 'camera',
      receiptPath: secondPath,
      today: refToday,
    );
    await service.saveExpenseUpdate(
      id1,
      expenseDate: '2026-12-20',
      itemName: 'Toko A',
      category: 'Belanja Harian',
      amount: 12000,
      notes: null,
      removeReceipt: true,
      today: refToday,
    );
    expect(await File(secondAbs).exists(), isTrue);

    // Menghapus baris terakhir menghapus file fisik.
    await service.deleteExpenseWithReceipt(id2);
    expect(await File(secondAbs).exists(), isFalse);

    // Menghapus baris dengan file fisik sudah hilang tidak melempar error.
    final id3 = await service.saveNewExpense(
      expenseDate: '2026-12-22',
      itemName: 'Toko C',
      category: 'Lainnya',
      amount: 3000,
      inputSource: 'camera',
      receiptJpeg: dummyJpeg,
      today: refToday,
    );
    final thirdPath = (await dbHelper.getExpense(id3))!.receiptPath!;
    await File(service.safeReceiptAbsPath(thirdPath)!).delete();
    await service.deleteExpenseWithReceipt(id3);
    expect(await dbHelper.getExpense(id3), isNull);
  });

  test('export dan import .zip round-trip menjaga baris dan SHA-256 foto', () async {
    await service.saveNewExpense(
      expenseDate: '2026-12-10',
      itemName: 'Kopi Contoh',
      category: 'Makanan & Minuman',
      amount: 22000,
      inputSource: 'camera',
      notes: 'uji round-trip',
      receiptJpeg: dummyJpeg,
      today: refToday,
    );
    final beforeRows = await allRows(dbHelper);
    final beforeHashes = await sha256Tree(p.join(dbHelper.dataDir, 'receipts'));

    final zipPath = p.join(tempDir.path, 'roundtrip.zip');
    await service.exportBackupZip(zipPath);

    final restoreDir = p.join(tempDir.path, 'restored');
    final restoreDb = DatabaseHelper(
      dataDir: restoreDir,
      factory: databaseFactoryFfi,
    );
    await restoreDb.open();
    try {
      final restoreSvc = FileBackupService(restoreDb);
      await restoreSvc.importBackupZip(zipPath);
      expect(await allRows(restoreDb), equals(beforeRows));
      expect(
        await sha256Tree(p.join(restoreDir, 'receipts')),
        equals(beforeHashes),
      );
    } finally {
      await restoreDb.close();
    }
  });

  test('impor fixture backup Fase 1 identik 100% (M-04)', () async {
    // Seed data lokal berbeda untuk memastikan full overwrite membersihkan file lama.
    final oldId = await service.saveNewExpense(
      expenseDate: '2026-12-27',
      itemName: 'Lokal Lama',
      category: 'Lainnya',
      amount: 9999,
      inputSource: 'camera',
      receiptJpeg: dummyJpeg,
      today: refToday,
    );
    final oldRel = (await dbHelper.getExpense(oldId))!.receiptPath!;
    final oldAbs = service.safeReceiptAbsPath(oldRel)!;
    expect(await File(oldAbs).exists(), isTrue);

    final fixtureZip = p.join('test', 'fixtures', 'phase1_backup.zip');
    final manifestFile = File(p.join('test', 'fixtures', 'phase1_backup_manifest.json'));
    final manifest =
        jsonDecode(await manifestFile.readAsString()) as Map<String, Object?>;
    final expectedRows = manifest['rows']! as List<Object?>;
    final expectedReceipts = Map<String, String>.from(
      manifest['receipts']! as Map<String, Object?>,
    );

    await service.importBackupZip(fixtureZip);

    expect(await allRows(dbHelper), equals(expectedRows));
    expect(
      await sha256Tree(p.join(dbHelper.dataDir, 'receipts')),
      equals(expectedReceipts),
    );
    expect(await File(oldAbs).exists(), isFalse);
  });

  test('penolakan arsip tidak valid menjaga data lama tetap utuh', () async {
    await service.saveNewExpense(
      expenseDate: '2026-12-15',
      itemName: 'Data Asli',
      category: 'Belanja Harian',
      amount: 15000,
      inputSource: 'manual',
      today: refToday,
    );
    final originalRows = await allRows(dbHelper);
    final zipDir = p.join(tempDir.path, 'bad_zips');
    await Directory(zipDir).create(recursive: true);

    final randomZip = File(p.join(zipDir, 'random.zip'));
    await randomZip.writeAsBytes(utf8.encode('bukan file zip'));
    await expectLater(
      service.importBackupZip(randomZip.path),
      throwsA(isA<BackupImportException>()),
    );

    final zipSlip = await writeZipFromEntries(
      p.join(zipDir, 'zip_slip.zip'),
      <ArchiveFile>[
        ArchiveFile('../evil.txt', 4, utf8.encode('evil')),
      ],
    );
    await expectLater(
      service.importBackupZip(zipSlip.path),
      throwsA(isA<BackupImportException>()),
    );

    final unexpectedFile = await writeZipFromEntries(
      p.join(zipDir, 'unexpected.zip'),
      <ArchiveFile>[
        ArchiveFile('lainnya.txt', 4, utf8.encode('halo')),
      ],
    );
    await expectLater(
      service.importBackupZip(unexpectedFile.path),
      throwsA(isA<BackupImportException>()),
    );

    final missingDb = await writeZipFromEntries(
      p.join(zipDir, 'missing_db.zip'),
      <ArchiveFile>[
        ArchiveFile('receipts/2026-12/a.jpg', dummyJpeg.length, dummyJpeg),
      ],
    );
    await expectLater(
      service.importBackupZip(missingDb.path),
      throwsA(isA<BackupImportException>()),
    );

    final badVersionBytes = await createCustomSchemaDbBytes(
      tempDir: zipDir,
      userVersion: 2,
    );
    final badVersionZip = await writeZipFromEntries(
      p.join(zipDir, 'bad_version.zip'),
      <ArchiveFile>[
        ArchiveFile('expenses.db', badVersionBytes.length, badVersionBytes),
      ],
    );
    await expectLater(
      service.importBackupZip(badVersionZip.path),
      throwsA(isA<BackupImportException>()),
    );

    final badPathBytes = await createCustomSchemaDbBytes(
      tempDir: zipDir,
      userVersion: 1,
      badReceiptPath: 'receipts/../secret.jpg',
    );
    final badPathZip = await writeZipFromEntries(
      p.join(zipDir, 'bad_path.zip'),
      <ArchiveFile>[
        ArchiveFile('expenses.db', badPathBytes.length, badPathBytes),
      ],
    );
    await expectLater(
      service.importBackupZip(badPathZip.path),
      throwsA(isA<BackupImportException>()),
    );

    final limitedSvc = FileBackupService(
      dbHelper,
      maxZipEntries: 1,
      maxZipTotalBytes: 20,
    );
    final tooManyZip = await writeZipFromEntries(
      p.join(zipDir, 'too_many.zip'),
      <ArchiveFile>[
        ArchiveFile('expenses.db', 1, <int>[0]),
        ArchiveFile('receipts/2026-12/x.jpg', 1, <int>[0]),
      ],
    );
    await expectLater(
      limitedSvc.importBackupZip(tooManyZip.path),
      throwsA(isA<BackupImportException>()),
    );

    final tooBigZip = await writeZipFromEntries(
      p.join(zipDir, 'too_big.zip'),
      <ArchiveFile>[
        ArchiveFile('expenses.db', 64, List<int>.filled(64, 1)),
      ],
    );
    await expectLater(
      limitedSvc.importBackupZip(tooBigZip.path),
      throwsA(isA<BackupImportException>()),
    );

    expect(dbHelper.isOpen, isTrue);
    expect(await allRows(dbHelper), equals(originalRows));
  });

  test('rollback atomik memulihkan database dan foto saat verifikasi gagal', () async {
    await service.saveNewExpense(
      expenseDate: '2026-12-18',
      itemName: 'Data Sebelum Rollback',
      category: 'Pendidikan',
      amount: 75000,
      inputSource: 'camera',
      receiptJpeg: dummyJpeg,
      today: refToday,
    );
    final beforeRows = await allRows(dbHelper);
    final beforeHashes = await sha256Tree(p.join(dbHelper.dataDir, 'receipts'));

    final failingSvc = FileBackupService(
      dbHelper,
      verifyDb: (_) async {
        throw BackupImportException('simulasi gagal verifikasi');
      },
    );

    final fixtureZip = p.join('test', 'fixtures', 'phase1_backup.zip');
    await expectLater(
      failingSvc.importBackupZip(fixtureZip),
      throwsA(isA<BackupImportException>()),
    );

    expect(dbHelper.isOpen, isTrue);
    expect(await allRows(dbHelper), equals(beforeRows));
    expect(
      await sha256Tree(p.join(dbHelper.dataDir, 'receipts')),
      equals(beforeHashes),
    );
    expect(
      await Directory(p.join(dbHelper.dataDir, FileBackupService.backupOldDirName)).exists(),
      isFalse,
    );
    expect(
      await Directory(p.join(dbHelper.dataDir, FileBackupService.stagingDirName)).exists(),
      isFalse,
    );
  });
}
