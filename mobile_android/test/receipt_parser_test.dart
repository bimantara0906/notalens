/// Uji paritas 100% receipt_parser.dart terhadap receipt_corpus.json (M-03)
/// serta uji pengelompokan baris dan fallback graceful MlKitOcrService.
library;

import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:notalens/core/models/expense.dart';
import 'package:notalens/core/ocr/mlkit_ocr_service.dart';
import 'package:notalens/core/ocr/receipt_parser.dart';
import 'package:path/path.dart' as p;

void main() {
  late Map<String, Object?> keywords;
  late Map<String, Object?> corpus;

  setUpAll(() {
    final kwRaw =
        File(p.join('assets', 'rules', 'category_keywords.json')).readAsStringSync();
    keywords = parseCategoryKeywordsJson(kwRaw);

    final corpusRaw =
        File(p.join('test', 'fixtures', 'receipt_corpus.json')).readAsStringSync();
    corpus = jsonDecode(corpusRaw) as Map<String, Object?>;
  });

  test('paritas 100% pada seluruh sampel receipt_corpus.json', () {
    final samples = (corpus['samples']! as List<Object?>)
        .cast<Map<String, Object?>>();
    expect(samples.length, greaterThanOrEqualTo(24));

    final ids = samples.map((s) => s['id']! as String).toList();
    expect(ids.toSet().length, equals(ids.length));

    final todayStr = corpus['today']! as String;
    final today = DateTime(
      int.parse(todayStr.substring(0, 4)),
      int.parse(todayStr.substring(5, 7)),
      int.parse(todayStr.substring(8, 10)),
    );

    final mismatches = <String>[];
    for (final sample in samples) {
      final id = sample['id']! as String;
      final lines = (sample['lines']! as List<Object?>).cast<String>();
      final expected = sample['expected']! as Map<String, Object?>;

      final result = parseReceipt(lines, keywords: keywords, today: today);
      expect(categories, contains(result.category));
      if (result.amount != null) {
        expect(result.amount, inInclusiveRange(amountMin, amountMax));
      }

      if (result.expenseDate != expected['expense_date'] ||
          result.itemName != expected['item_name'] ||
          result.amount != expected['amount'] ||
          result.category != expected['category']) {
        mismatches.add('$id (got=$result, expected=$expected)');
      }
    }

    expect(mismatches, isEmpty, reason: 'Mismatch korpus: $mismatches');
  });

  test('input rusak/ekstrem tidak melempar exception', () {
    final edgeCases = <List<String>>[
      <String>[],
      <String>[''],
      <String>['   '],
      <String>['@@@###'],
      <String>['Rp'],
      <String>['Rp 99.999.999.999'],
      <String>['x' * 5000],
      <String>['☕🧾✨ こんにちは', 'Rp 15.000'],
    ];

    final today = DateTime(2026, 12, 28);
    for (final lines in edgeCases) {
      final result = parseReceipt(lines, keywords: keywords, today: today);
      expect(categories, contains(result.category));
      if (result.amount != null) {
        expect(result.amount, inInclusiveRange(amountMin, amountMax));
      }
    }
  });

  test('aturan normalizeAmount termasuk pembulatan half-up', () {
    expect(normalizeAmount('Rp 25.000'), 25000);
    expect(normalizeAmount('25.000,00'), 25000);
    expect(normalizeAmount('Rp12.345,50'), 12346);
    expect(normalizeAmount('12.345,49'), 12345);
    expect(normalizeAmount('1,250,000.00'), 1250000);
    expect(normalizeAmount('25.000,-'), 25000);
    expect(normalizeAmount('IDR 7.500'), 7500);
    expect(normalizeAmount('9999999999999999999999999'), isNull);
  });

  test('extractAmount mengabaikan baris eksklusi dan batas maksimum', () {
    final lines = <String>[
      'TOKO CONTOH',
      'SUBTOTAL 100.000',
      'TOTAL TUNAI 100.000',
      'TOTAL KEMBALI 20.000',
      'TOTAL 1234567890',
      'TOTAL 2.000.000.000',
    ];
    expect(extractAmount(lines), isNull);
  });

  test('extractDate mendukung berbagai format dan fallback tanggal ilegal', () {
    final today = DateTime(2026, 12, 28);
    const validFormats = <String>[
      '24 Des 2026',
      '24 Desember 2026',
      '24 Dec 2026',
      '24/12/26',
      '2026-12-24',
      '24.12.2026',
    ];
    for (final line in validFormats) {
      expect(extractDate(<String>[line], today: today), '2026-12-24');
    }
    expect(extractDate(<String>['05/01/2027'], today: today), '2026-12-28');
    expect(extractDate(<String>['31/02/2026'], today: today), '2026-12-28');
  });

  test('guessCategory memakai batas kata dan dua tahap', () {
    expect(
      guessCategory('', <String>['TOTAL 10.000'], keywords: keywords),
      defaultCategory,
    );
    expect(
      guessCategory(
        'SPBU PERTAMINA',
        <String>['SPBU PERTAMINA'],
        keywords: keywords,
      ),
      'Transportasi',
    );
    expect(
      guessCategory('Toko K-24', <String>['Rp 10.000'], keywords: keywords),
      'Kesehatan',
    );
    expect(
      guessCategory('Paket by.u', <String>['Rp 50.000'], keywords: keywords),
      'Tagihan & Utilitas',
    );
    expect(
      guessCategory(
        'Merchant Umum',
        <String>['Pembelian kopi latte'],
        keywords: keywords,
      ),
      'Makanan & Minuman',
    );
  });

  test('extractItemName melewati header/alamat dan membaca label merchant', () {
    expect(
      extractItemName(<String>[
        'STRUK PEMBELIAN',
        'JL. CONTOH NO. 1',
        'TOKO CONTOH',
      ]),
      'TOKO CONTOH',
    );
    expect(
      extractItemName(<String>[
        'SUCCESS',
        'TOKO LAUNDRY CONTOH',
        '25/12/2026',
      ]),
      'TOKO LAUNDRY CONTOH',
    );
    expect(
      extractItemName(<String>[
        'Pembayaran Berhasil',
        'Merchant ID: ID123456',
        'Merchant: Kopi Dummy',
      ]),
      'Kopi Dummy',
    );
  });

  test('groupBoxesIntoLines mengurutkan kotak kiri-ke-kanan per baris', () {
    expect(groupBoxesIntoLines(const <OcrTextBox>[]), isEmpty);

    const boxes = <OcrTextBox>[
      OcrTextBox(left: 200, top: 10, right: 320, bottom: 30, text: '25.000'),
      OcrTextBox(left: 10, top: 14, right: 100, bottom: 34, text: 'TOTAL'),
      OcrTextBox(left: 10, top: 50, right: 150, bottom: 70, text: '24/12/2026'),
    ];
    expect(
      groupBoxesIntoLines(boxes),
      equals(<String>['TOTAL 25.000', '24/12/2026']),
    );
  });

  test('MlKitOcrService menangani file hilang dan recognizer injeksi', () async {
    final serviceMissing = MlKitOcrService();
    expect(
      await serviceMissing.extractLinesFromFile('tidak_ada_sama_sekali.jpg'),
      isEmpty,
    );

    final tempDir = await Directory.systemTemp.createTemp('notalens_ocr_');
    try {
      final file = File(p.join(tempDir.path, 'dummy.jpg'));
      await file.writeAsBytes(<int>[0xFF, 0xD8, 0xFF, 0xD9], flush: true);

      final injected = MlKitOcrService(
        recognizer: (_) async => const <OcrTextBox>[
          OcrTextBox(left: 10, top: 10, right: 100, bottom: 30, text: 'TOTAL'),
          OcrTextBox(left: 110, top: 12, right: 200, bottom: 32, text: '15.000'),
        ],
      );
      expect(
        await injected.extractLinesFromFile(file.path),
        equals(<String>['TOTAL 15.000']),
      );

      final failing = MlKitOcrService(
        recognizer: (_) async => throw Exception('simulasi gagal OCR'),
      );
      expect(await failing.extractLinesFromFile(file.path), isEmpty);
    } finally {
      if (await tempDir.exists()) {
        await tempDir.delete(recursive: true);
      }
    }
  });
}
