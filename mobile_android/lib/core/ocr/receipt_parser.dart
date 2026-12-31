/// Regex & heuristik 1 struk = 1 baris total transaksi
/// (port identik dari core/receipt_parser.py untuk paritas M-03).
library;

import 'dart:convert';

import 'package:flutter/services.dart' show rootBundle;

import '../models/expense.dart';

const String defaultCategoryKeywordsAsset = 'assets/rules/category_keywords.json';

const Map<String, int> _monthMap = <String, int>{
  'JAN': 1,
  'JANUARI': 1,
  'JANUARY': 1,
  'FEB': 2,
  'FEBRUARI': 2,
  'FEBRUARY': 2,
  'MAR': 3,
  'MARET': 3,
  'MARCH': 3,
  'APR': 4,
  'APRIL': 4,
  'MEI': 5,
  'MAY': 5,
  'JUN': 6,
  'JUNI': 6,
  'JUNE': 6,
  'JUL': 7,
  'JULI': 7,
  'JULY': 7,
  'AGU': 8,
  'AGT': 8,
  'AGS': 8,
  'AGUSTUS': 8,
  'AUG': 8,
  'AUGUST': 8,
  'SEP': 9,
  'SEPT': 9,
  'SEPTEMBER': 9,
  'OKT': 10,
  'OKTOBER': 10,
  'OCT': 10,
  'OCTOBER': 10,
  'NOV': 11,
  'NOVEMBER': 11,
  'NOPEMBER': 11,
  'DES': 12,
  'DESEMBER': 12,
  'DEC': 12,
  'DECEMBER': 12,
};

final RegExp _dateIsoRe = RegExp(r'(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)');
final RegExp _dateNumRe =
    RegExp(r'(?<!\d)(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4}|\d{2})(?!\d)');
final RegExp _dateTextRe =
    RegExp(r'(?<!\d)(\d{1,2})[\s\-]+([A-Z]+)\.?[\s\-]+(\d{4})(?!\d)');
final RegExp _timeRe = RegExp(r'(?<!\d)\d{1,2}:\d{2}(?::\d{2})?(?!\d)');

final RegExp _amountTokenRe = RegExp(
  r'(?<![\w.,])((?:RP|IDR)\.?\s*)?(\d{1,3}(?:[.,]\d{3})+|\d+)([.,]\d{2})?(,-)?(?!\w)',
);
final RegExp _amountFullRe = RegExp(
  r'^((?:RP|IDR)\.?\s*)?(\d{1,3}(?:[.,]\d{3})+|\d+)([.,]\d{2})?(,-)?$',
);
final RegExp _rpTokenRe = RegExp(r'(?<![A-Z0-9])(?:RP|IDR)\.?(?:\s|\d|$)');

const List<String> _exclusionKeywords = <String>[
  'TUNAI',
  'CASH',
  'KEMBALI',
  'CHANGE',
  'HEMAT',
  'DISKON',
  'DISC',
  'POTONGAN',
  'PPN',
  'TAX',
  'SUBTOTAL',
  'SUB TOTAL',
  'NPWP',
];

final RegExp _phoneRe =
    RegExp(r'(?<![\d.,])0\d{1,3}[\s\-)]*\d{3,4}[\s\-]?\d{3,5}(?![\d.,])');

const List<String> _totalKeywords = <String>[
  'GRAND TOTAL',
  'TOTAL BAYAR',
  'TOTAL BELANJA',
  'TOTAL PEMBAYARAN',
  'JUMLAH BAYAR',
  'HARGA JUAL',
  'TOTAL',
];
final RegExp _totalBoundaryRe = RegExp(r'(?<![A-Z])TOTAL(?![A-Z])');

const List<String> _statusKeywords = <String>[
  'BERHASIL',
  'SUKSES',
  'SUCCESS',
  'TOTAL TRANSAKSI',
  'TOTAL PEMBAYARAN',
  'NOMINAL',
];

final RegExp _itemLabelRe = RegExp(
  r'^(?:NAMA\s+)?(MERCHANT|TUJUAN|PENERIMA)(?!\s*(?:ID|PAN)\b)\s*[:\-]?\s*(.*)$',
  caseSensitive: false,
);

const List<String> _itemSkipContains = <String>[
  'STRUK',
  'RECEIPT',
  'BERHASIL',
  'SUKSES',
  'SUCCESS',
  'TELP',
  'NPWP',
];

const List<String> _itemSkipPrefixes = <String>['JL.', 'JL ', 'JALAN'];
final RegExp _letterRe = RegExp(r'[A-Z]');

/// Mem-parsing string JSON kamus kata kunci kategori bersama.
Map<String, Object?> parseCategoryKeywordsJson(String rawJson) {
  final decoded = jsonDecode(rawJson);
  if (decoded is Map) {
    return decoded.map(
      (Object? key, Object? value) => MapEntry(key.toString(), value),
    );
  }
  return <String, Object?>{};
}

/// Memuat kamus kata kunci kategori dari aset bundle Flutter.
Future<Map<String, Object?>> loadCategoryKeywordsFromAsset({
  String assetPath = defaultCategoryKeywordsAsset,
}) async {
  final raw = await rootBundle.loadString(assetPath);
  return parseCategoryKeywordsJson(raw);
}

List<String> _cleanLines(List<String> lines) {
  final cleaned = <String>[];
  for (final raw in lines) {
    final stripped = raw.trim();
    if (stripped.isNotEmpty) {
      cleaned.add(stripped);
    }
  }
  return cleaned;
}

String _truncateRunes(String text, int maxLen) {
  if (text.runes.length <= maxLen) {
    return text;
  }
  return String.fromCharCodes(text.runes.take(maxLen));
}

String? _safeDate(int year, int month, int day, DateTime todayDateOnly) {
  if (month < 1 || month > 12 || day < 1 || day > 31) {
    return null;
  }
  final candidate = DateTime(year, month, day);
  // Cegah rollover kalender Dart (mis. 31/02/2026 -> 03/03/2026).
  if (candidate.year != year ||
      candidate.month != month ||
      candidate.day != day) {
    return null;
  }
  if (candidate.isAfter(todayDateOnly)) {
    return null;
  }
  return formatIsoDate(candidate);
}

bool _hasDateMatch(String upperLine) {
  if (_dateIsoRe.hasMatch(upperLine) || _dateNumRe.hasMatch(upperLine)) {
    return true;
  }
  for (final match in _dateTextRe.allMatches(upperLine)) {
    final monthToken = match.group(2);
    if (monthToken != null && _monthMap.containsKey(monthToken)) {
      return true;
    }
  }
  return false;
}

/// Mengekstrak tanggal transaksi pertama yang valid dan <= today.
String extractDate(List<String> lines, {DateTime? today}) {
  final ref = today ?? localToday();
  final todayDateOnly = DateTime(ref.year, ref.month, ref.day);

  for (final line in _cleanLines(lines)) {
    final upper = line.toUpperCase();

    for (final match in _dateIsoRe.allMatches(upper)) {
      final year = int.parse(match.group(1)!);
      final month = int.parse(match.group(2)!);
      final day = int.parse(match.group(3)!);
      final found = _safeDate(year, month, day, todayDateOnly);
      if (found != null) {
        return found;
      }
    }

    for (final match in _dateNumRe.allMatches(upper)) {
      final day = int.parse(match.group(1)!);
      final month = int.parse(match.group(2)!);
      var year = int.parse(match.group(3)!);
      if (year < 100) {
        year += 2000;
      }
      final found = _safeDate(year, month, day, todayDateOnly);
      if (found != null) {
        return found;
      }
    }

    for (final match in _dateTextRe.allMatches(upper)) {
      final monthToken = match.group(2)!;
      final month = _monthMap[monthToken];
      if (month == null) {
        continue;
      }
      final day = int.parse(match.group(1)!);
      final year = int.parse(match.group(3)!);
      final found = _safeDate(year, month, day, todayDateOnly);
      if (found != null) {
        return found;
      }
    }
  }

  return formatIsoDate(todayDateOnly);
}

int? _parseAmountMatch(RegExpMatch match) {
  final prefix = match.group(1);
  final intPart = match.group(2)!;
  final centsPart = match.group(3);

  final hasPrefix = prefix != null;
  final hasSep = intPart.contains('.') || intPart.contains(',');

  final digits = intPart.replaceAll('.', '').replaceAll(',', '');
  if (digits.isEmpty) {
    return null;
  }
  if (!hasPrefix && !hasSep && digits.length >= 7) {
    return null;
  }

  var value = int.tryParse(digits);
  if (value == null) {
    return null;
  }
  if (centsPart != null) {
    final cents = int.tryParse(centsPart.substring(1));
    if (cents == null) {
      return null;
    }
    if (cents >= 50) {
      value += 1;
    }
  }

  if (value < amountMin || value > amountMax) {
    return null;
  }
  return value;
}

/// Menormalisasi satu token nominal Rupiah menjadi bilangan bulat.
int? normalizeAmount(String token) {
  final stripped = token.trim().toUpperCase();
  if (stripped.isEmpty) {
    return null;
  }
  final match = _amountFullRe.firstMatch(stripped);
  if (match == null) {
    return null;
  }
  return _parseAmountMatch(match);
}

bool _isExcludedAmountLine(String upper) {
  for (final kw in _exclusionKeywords) {
    if (upper.contains(kw)) {
      return true;
    }
  }
  if (upper.contains('+62') || _phoneRe.hasMatch(upper)) {
    return true;
  }
  if (_hasDateMatch(upper) || _timeRe.hasMatch(upper)) {
    return true;
  }
  return false;
}

List<({int value, bool isPrefixed})> _lineAmountCandidates(String upper) {
  final candidates = <({int value, bool isPrefixed})>[];
  for (final match in _amountTokenRe.allMatches(upper)) {
    final value = _parseAmountMatch(match);
    if (value != null) {
      candidates.add((value: value, isPrefixed: match.group(1) != null));
    }
  }
  return candidates;
}

bool _matchesTotalKeyword(String upper, String keyword) {
  if (keyword == 'TOTAL') {
    return _totalBoundaryRe.hasMatch(upper);
  }
  return upper.contains(keyword);
}

/// Mengekstrak satu nominal total transaksi Rupiah (1..1_000_000_000).
int? extractAmount(List<String> lines) {
  final cleaned = _cleanLines(lines);
  if (cleaned.isEmpty) {
    return null;
  }

  final uppers = cleaned.map((line) => line.toUpperCase()).toList();
  final excluded = uppers.map(_isExcludedAmountLine).toList();
  final candidatesPerLine = <List<({int value, bool isPrefixed})>>[
    for (var i = 0; i < uppers.length; i++)
      excluded[i]
          ? const <({int value, bool isPrefixed})>[]
          : _lineAmountCandidates(uppers[i]),
  ];

  // 1. Prioritas kata kunci struk cetak (ambil kandidat paling kanan per baris).
  for (final keyword in _totalKeywords) {
    final values = <int>[];
    for (var idx = 0; idx < uppers.length; idx++) {
      if (excluded[idx] || candidatesPerLine[idx].isEmpty) {
        continue;
      }
      if (_matchesTotalKeyword(uppers[idx], keyword)) {
        values.add(candidatesPerLine[idx].last.value);
      }
    }
    if (values.isNotEmpty) {
      return values.reduce((a, b) => a > b ? a : b);
    }
  }

  // 2. Prioritas screenshot pembayaran: nominal berprefiks Rp/IDR <= 3 baris dari status.
  final statusIndices = <int>[];
  for (var idx = 0; idx < uppers.length; idx++) {
    if (_statusKeywords.any((kw) => uppers[idx].contains(kw))) {
      statusIndices.add(idx);
    }
  }
  if (statusIndices.isNotEmpty) {
    final nearbyPrefixed = <int>[];
    for (var idx = 0; idx < candidatesPerLine.length; idx++) {
      final cands = candidatesPerLine[idx];
      if (cands.isEmpty) {
        continue;
      }
      if (statusIndices.any((sIdx) => (idx - sIdx).abs() <= 3)) {
        for (final cand in cands) {
          if (cand.isPrefixed) {
            nearbyPrefixed.add(cand.value);
          }
        }
      }
    }
    if (nearbyPrefixed.isNotEmpty) {
      return nearbyPrefixed.reduce((a, b) => a > b ? a : b);
    }
  }

  // 3. Fallback: nominal berprefiks Rp/IDR terbesar yang lolos filter eksklusi.
  final allPrefixed = <int>[];
  for (final cands in candidatesPerLine) {
    for (final cand in cands) {
      if (cand.isPrefixed) {
        allPrefixed.add(cand.value);
      }
    }
  }
  if (allPrefixed.isNotEmpty) {
    return allPrefixed.reduce((a, b) => a > b ? a : b);
  }

  return null;
}

/// Mengekstrak nama merchant/transaksi (maks 120 karakter, fallback '').
String extractItemName(List<String> lines) {
  final cleaned = _cleanLines(lines);
  if (cleaned.isEmpty) {
    return '';
  }

  // 1. Cari label Merchant / Tujuan / Penerima pada seluruh baris.
  for (var idx = 0; idx < cleaned.length; idx++) {
    final line = cleaned[idx];
    final match = _itemLabelRe.firstMatch(line);
    if (match == null) {
      continue;
    }
    final remainder = (match.group(2) ?? '').trim();
    if (remainder.isNotEmpty) {
      return _truncateRunes(remainder, itemNameMax);
    }
    if (idx + 1 < cleaned.length) {
      final nextLine = cleaned[idx + 1];
      if (nextLine.isNotEmpty && _itemLabelRe.firstMatch(nextLine) == null) {
        return _truncateRunes(nextLine, itemNameMax);
      }
    }
  }

  // 2. Fallback: baris non-generik pertama dari 5 baris teratas.
  final topCount = cleaned.length < 5 ? cleaned.length : 5;
  for (var idx = 0; idx < topCount; idx++) {
    final line = cleaned[idx];
    final upper = line.toUpperCase();
    if (_letterRe.allMatches(upper).length < 3) {
      continue;
    }
    if (_itemSkipContains.any((token) => upper.contains(token))) {
      continue;
    }
    if (_itemSkipPrefixes.any((prefix) => upper.startsWith(prefix))) {
      continue;
    }
    if (_hasDateMatch(upper) ||
        _timeRe.hasMatch(upper) ||
        _rpTokenRe.hasMatch(upper)) {
      continue;
    }
    return _truncateRunes(line, itemNameMax);
  }

  return '';
}

String? _matchCategoryText(
  String upperText,
  List<MapEntry<String, List<String>>> categoryEntries,
) {
  if (upperText.isEmpty) {
    return null;
  }
  for (final entry in categoryEntries) {
    for (final rawKw in entry.value) {
      final kw = rawKw.trim().toUpperCase();
      if (kw.isEmpty) {
        continue;
      }
      final pattern = RegExp('(?<![A-Z0-9])${RegExp.escape(kw)}(?![A-Z0-9])');
      if (pattern.hasMatch(upperText)) {
        return entry.key;
      }
    }
  }
  return null;
}

/// Menebak kategori transaksi memakai kamus kata kunci dengan batas kata.
String guessCategory(
  String itemName,
  List<String> lines, {
  required Map<String, Object?> keywords,
}) {
  final rawFallback = keywords['fallback'];
  final fallback =
      rawFallback is String && rawFallback.isNotEmpty ? rawFallback : defaultCategory;

  final categoryEntries = <MapEntry<String, List<String>>>[];
  for (final entry in keywords.entries) {
    if (entry.key == 'fallback') {
      continue;
    }
    final value = entry.value;
    if (value is List) {
      categoryEntries.add(
        MapEntry(
          entry.key,
          value.whereType<String>().toList(),
        ),
      );
    }
  }

  final matchedItem = _matchCategoryText(itemName.toUpperCase(), categoryEntries);
  if (matchedItem != null) {
    return matchedItem;
  }

  final fullTextUpper = _cleanLines(lines).join('\n').toUpperCase();
  final matchedFull = _matchCategoryText(fullTextUpper, categoryEntries);
  if (matchedFull != null) {
    return matchedFull;
  }

  return fallback;
}

/// Mengubah daftar baris teks OCR menjadi satu DraftResult siap review.
DraftResult parseReceipt(
  List<String> lines, {
  required Map<String, Object?> keywords,
  DateTime? today,
}) {
  final cleaned = _cleanLines(lines);
  final expenseDate = extractDate(cleaned, today: today);
  final itemName = extractItemName(cleaned);
  final amount = extractAmount(cleaned);
  final category = guessCategory(itemName, cleaned, keywords: keywords);

  return DraftResult(
    expenseDate: expenseDate,
    itemName: itemName,
    category: category,
    amount: amount,
  );
}
