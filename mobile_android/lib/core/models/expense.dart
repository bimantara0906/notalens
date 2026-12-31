/// Konstanta kategori, validasi, dan model [Expense] (port dari core/models.py).
library;

const List<String> categories = <String>[
  'Makanan & Minuman',
  'Belanja Harian',
  'Transportasi',
  'Tagihan & Utilitas',
  'Kesehatan',
  'Pendidikan',
  'Hiburan',
  'Lainnya',
];

const String defaultCategory = 'Belanja Harian';

const List<String> inputSources = <String>[
  'manual',
  'camera',
  'screenshot',
];

const int amountMin = 1;
const int amountMax = 1000000000;
const int itemNameMax = 120;
const int notesMax = 500;

const List<String> expectedColumns = <String>[
  'id',
  'expense_date',
  'item_name',
  'category',
  'amount',
  'input_source',
  'receipt_path',
  'notes',
  'created_at',
  'updated_at',
];

final RegExp _dateRe = RegExp(r'^\d{4}-\d{2}-\d{2}$');

class ValidationException implements Exception {
  ValidationException(Map<String, String> errors)
      : errors = Map<String, String>.unmodifiable(errors);

  final Map<String, String> errors;

  @override
  String toString() {
    if (errors.isEmpty) {
      return 'Data pengeluaran tidak valid.';
    }
    return errors.entries.map((e) => '${e.key}: ${e.value}').join('; ');
  }
}

String _twoDigits(int n) => n.toString().padLeft(2, '0');
String _fourDigits(int n) => n.toString().padLeft(4, '0');

/// Mengembalikan timestamp UTC saat ini dalam format YYYY-MM-DDTHH:MM:SSZ.
String nowUtcIso() {
  final now = DateTime.now().toUtc();
  return '${_fourDigits(now.year)}-${_twoDigits(now.month)}-${_twoDigits(now.day)}'
      'T${_twoDigits(now.hour)}:${_twoDigits(now.minute)}:${_twoDigits(now.second)}Z';
}

/// Memformat tanggal menjadi YYYY-MM-DD tanpa komponen waktu.
String formatIsoDate(DateTime d) {
  return '${_fourDigits(d.year)}-${_twoDigits(d.month)}-${_twoDigits(d.day)}';
}

/// Mengembalikan tanggal kalender lokal hari ini (date-only).
DateTime localToday() {
  final now = DateTime.now();
  return DateTime(now.year, now.month, now.day);
}

String validateInputSource(Object? value) {
  if (value is! String || !inputSources.contains(value)) {
    throw ValidationException(<String, String>{
      'input_source':
          'Sumber input harus salah satu dari: ${inputSources.join(', ')}.',
    });
  }
  return value;
}

({
  String expenseDate,
  String itemName,
  String category,
  int amount,
  String? notes,
}) validateExpenseFields({
  required Object? expenseDate,
  required Object? itemName,
  required Object? category,
  required Object? amount,
  required Object? notes,
  DateTime? today,
}) {
  final ref = today ?? localToday();
  final todayDateOnly = DateTime(ref.year, ref.month, ref.day);
  final errors = <String, String>{};

  var cleanedDate = '';
  var cleanedName = '';
  var cleanedCategory = '';
  var cleanedAmount = 0;
  String? cleanedNotes;

  if (expenseDate is! String || !_dateRe.hasMatch(expenseDate)) {
    errors['expense_date'] = 'Format tanggal harus YYYY-MM-DD.';
  } else {
    final year = int.parse(expenseDate.substring(0, 4));
    final month = int.parse(expenseDate.substring(5, 7));
    final day = int.parse(expenseDate.substring(8, 10));
    final parsed = DateTime(year, month, day);
    // Dart DateTime menormalisasi tanggal meluap (mis. 2026-02-30 -> 2026-03-02).
    if (parsed.year != year || parsed.month != month || parsed.day != day) {
      errors['expense_date'] = 'Tanggal tidak valid pada kalender.';
    } else if (parsed.isAfter(todayDateOnly)) {
      errors['expense_date'] =
          'Tanggal transaksi tidak boleh melebihi hari ini.';
    } else {
      cleanedDate = expenseDate;
    }
  }

  if (itemName is! String) {
    errors['item_name'] = 'Nama transaksi harus berupa teks.';
  } else {
    final stripped = itemName.trim();
    if (stripped.isEmpty) {
      errors['item_name'] = 'Nama transaksi wajib diisi.';
    } else if (stripped.runes.length > itemNameMax) {
      errors['item_name'] =
          'Nama transaksi maksimal $itemNameMax karakter.';
    } else {
      cleanedName = stripped;
    }
  }

  if (category is! String || !categories.contains(category)) {
    errors['category'] = 'Kategori harus salah satu dari 8 kategori baku.';
  } else {
    cleanedCategory = category;
  }

  if (amount is! int) {
    errors['amount'] = 'Nominal harus berupa bilangan bulat Rupiah.';
  } else if (amount < amountMin || amount > amountMax) {
    errors['amount'] =
        'Nominal harus berada di antara 1 dan 1,000,000,000 Rupiah.';
  } else {
    cleanedAmount = amount;
  }

  if (notes == null) {
    cleanedNotes = null;
  } else if (notes is! String) {
    errors['notes'] = 'Catatan harus berupa teks.';
  } else {
    final strippedNotes = notes.trim();
    if (strippedNotes.runes.length > notesMax) {
      errors['notes'] = 'Catatan maksimal $notesMax karakter.';
    } else {
      cleanedNotes = strippedNotes.isEmpty ? null : strippedNotes;
    }
  }

  if (errors.isNotEmpty) {
    throw ValidationException(errors);
  }

  return (
    expenseDate: cleanedDate,
    itemName: cleanedName,
    category: cleanedCategory,
    amount: cleanedAmount,
    notes: cleanedNotes,
  );
}

class Expense {
  const Expense({
    required this.id,
    required this.expenseDate,
    required this.itemName,
    required this.category,
    required this.amount,
    required this.inputSource,
    required this.receiptPath,
    required this.notes,
    required this.createdAt,
    required this.updatedAt,
  });

  factory Expense.fromMap(Map<String, Object?> map) {
    return Expense(
      id: (map['id']! as num).toInt(),
      expenseDate: map['expense_date']! as String,
      itemName: map['item_name']! as String,
      category: map['category']! as String,
      amount: (map['amount']! as num).toInt(),
      inputSource: map['input_source']! as String,
      receiptPath: map['receipt_path'] as String?,
      notes: map['notes'] as String?,
      createdAt: map['created_at']! as String,
      updatedAt: map['updated_at']! as String,
    );
  }

  final int id;
  final String expenseDate;
  final String itemName;
  final String category;
  final int amount;
  final String inputSource;
  final String? receiptPath;
  final String? notes;
  final String createdAt;
  final String updatedAt;

  Map<String, Object?> toMap() {
    return <String, Object?>{
      'id': id,
      'expense_date': expenseDate,
      'item_name': itemName,
      'category': category,
      'amount': amount,
      'input_source': inputSource,
      'receipt_path': receiptPath,
      'notes': notes,
      'created_at': createdAt,
      'updated_at': updatedAt,
    };
  }
}

/// Hasil ekstraksi 1 struk = 1 baris draft (wajib direview pengguna).
class DraftResult {
  const DraftResult({
    required this.expenseDate,
    required this.itemName,
    required this.category,
    required this.amount,
  });

  final String expenseDate;
  final String itemName;
  final String category;
  final int? amount;

  @override
  bool operator ==(Object other) {
    return identical(this, other) ||
        (other is DraftResult &&
            other.expenseDate == expenseDate &&
            other.itemName == itemName &&
            other.category == category &&
            other.amount == amount);
  }

  @override
  int get hashCode => Object.hash(expenseDate, itemName, category, amount);

  @override
  String toString() =>
      'DraftResult(expenseDate: $expenseDate, itemName: $itemName, '
      'category: $category, amount: $amount)';
}
