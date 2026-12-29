import 'dart:io';

import 'package:path/path.dart' as p;
import 'package:path_provider/path_provider.dart';
import 'package:sqflite/sqflite.dart';

import '../models/expense.dart';

class ExpenseNotFoundException implements Exception {
  ExpenseNotFoundException(this.expenseId);

  final int expenseId;

  @override
  String toString() => 'Transaksi dengan id=$expenseId tidak ditemukan.';
}

/// Helper koneksi & CRUD SQLite lokal (user_version = 1, identik dengan Fase 1).
class DatabaseHelper {
  DatabaseHelper({
    required this.dataDir,
    DatabaseFactory? factory,
  }) : _factory = factory ?? databaseFactory;

  static const int schemaVersion = 1;
  static const String dbFileName = 'expenses.db';

  // DDL identik dengan core/database.py dan PRD §4.2.
  static const List<String> schemaStatements = <String>[
    '''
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
)
''',
    'CREATE INDEX IF NOT EXISTS idx_expenses_date ON expenses(expense_date)',
    'CREATE INDEX IF NOT EXISTS idx_expenses_category ON expenses(category)',
  ];

  final String dataDir;
  final DatabaseFactory _factory;
  Database? _db;

  static Future<DatabaseHelper> forApp() async {
    final dir = await getApplicationDocumentsDirectory();
    return DatabaseHelper(dataDir: dir.path);
  }

  String get dbPath => p.join(dataDir, dbFileName);
  bool get isOpen => _db != null && _db!.isOpen;
  DatabaseFactory get factory => _factory;

  Database get db {
    final current = _db;
    if (current == null || !current.isOpen) {
      throw StateError('Koneksi database belum dibuka.');
    }
    return current;
  }

  /// Membuka database dan menginisialisasi skema user_version = 1 bila kosong.
  Future<void> open() async {
    await Directory(dataDir).create(recursive: true);
    final opened = await _factory.openDatabase(
      dbPath,
      options: OpenDatabaseOptions(singleInstance: false),
    );
    try {
      final rows = await opened.rawQuery('PRAGMA user_version');
      final version =
          rows.isEmpty ? 0 : (rows.first.values.first! as num).toInt();
      if (version == 0) {
        await opened.transaction((txn) async {
          for (final stmt in schemaStatements) {
            await txn.execute(stmt);
          }
          await txn.execute('PRAGMA user_version = $schemaVersion');
        });
      } else if (version != schemaVersion) {
        throw StateError(
          'Versi skema database tidak didukung: $version (diharapkan $schemaVersion).',
        );
      }
      _db = opened;
    } catch (_) {
      await opened.close();
      rethrow;
    }
  }

  Future<void> close() async {
    final current = _db;
    _db = null;
    if (current != null && current.isOpen) {
      await current.close();
    }
  }

  Future<int> insertExpense({
    required Object? expenseDate,
    required Object? itemName,
    required Object? category,
    required Object? amount,
    required Object? inputSource,
    Object? notes,
    String? receiptPath,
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
    final now = nowUtcIso();
    return db.rawInsert(
      '''
INSERT INTO expenses (
    expense_date, item_name, category, amount, input_source,
    receipt_path, notes, created_at, updated_at
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
''',
      <Object?>[
        cleaned.expenseDate,
        cleaned.itemName,
        cleaned.category,
        cleaned.amount,
        source,
        receiptPath,
        cleaned.notes,
        now,
        now,
      ],
    );
  }

  Future<Expense?> getExpense(int expenseId) async {
    final rows = await db.rawQuery(
      'SELECT * FROM expenses WHERE id = ?',
      <Object?>[expenseId],
    );
    if (rows.isEmpty) {
      return null;
    }
    return Expense.fromMap(rows.first);
  }

  /// Memperbarui transaksi (input_source tetap immutable) dan mengembalikan receipt_path lama.
  Future<String?> updateExpense(
    int expenseId, {
    required Object? expenseDate,
    required Object? itemName,
    required Object? category,
    required Object? amount,
    required Object? notes,
    required String? receiptPath,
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
    final now = nowUtcIso();
    return db.transaction<String?>((txn) async {
      final rows = await txn.rawQuery(
        'SELECT receipt_path FROM expenses WHERE id = ?',
        <Object?>[expenseId],
      );
      if (rows.isEmpty) {
        throw ExpenseNotFoundException(expenseId);
      }
      final oldReceiptPath = rows.first['receipt_path'] as String?;
      await txn.rawUpdate(
        '''
UPDATE expenses
   SET expense_date = ?,
       item_name = ?,
       category = ?,
       amount = ?,
       receipt_path = ?,
       notes = ?,
       updated_at = ?
 WHERE id = ?
''',
        <Object?>[
          cleaned.expenseDate,
          cleaned.itemName,
          cleaned.category,
          cleaned.amount,
          receiptPath,
          cleaned.notes,
          now,
          expenseId,
        ],
      );
      return oldReceiptPath;
    });
  }

  /// Menghapus transaksi berdasarkan id dan mengembalikan receipt_path lama.
  Future<String?> deleteExpense(int expenseId) async {
    return db.transaction<String?>((txn) async {
      final rows = await txn.rawQuery(
        'SELECT receipt_path FROM expenses WHERE id = ?',
        <Object?>[expenseId],
      );
      if (rows.isEmpty) {
        throw ExpenseNotFoundException(expenseId);
      }
      final oldReceiptPath = rows.first['receipt_path'] as String?;
      await txn.rawDelete(
        'DELETE FROM expenses WHERE id = ?',
        <Object?>[expenseId],
      );
      return oldReceiptPath;
    });
  }

  Future<bool> receiptPathInUse(String receiptPath) async {
    final rows = await db.rawQuery(
      'SELECT 1 FROM expenses WHERE receipt_path = ? LIMIT 1',
      <Object?>[receiptPath],
    );
    return rows.isNotEmpty;
  }
}
