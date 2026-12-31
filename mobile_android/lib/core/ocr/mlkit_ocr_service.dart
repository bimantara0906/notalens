/// Ekstraksi baris teks on-device menggunakan Google ML Kit Text Recognition
/// (model Latin bundled, offline penuh / Airplane Mode).
library;

import 'dart:io';

import 'package:google_mlkit_text_recognition/google_mlkit_text_recognition.dart';

/// Representasi kotak teks hasil OCR untuk pengelompokan baris kiri-ke-kanan.
class OcrTextBox {
  const OcrTextBox({
    required this.left,
    required this.top,
    required this.right,
    required this.bottom,
    required this.text,
  });

  final double left;
  final double top;
  final double right;
  final double bottom;
  final String text;

  double get yCenter => (top + bottom) / 2.0;
  double get height => (bottom - top).abs();
}

/// Mengelompokkan bounding box OCR menjadi baris teks kiri-ke-kanan
/// (port dari core/ocr_engine.py: group_boxes_into_lines).
List<String> groupBoxesIntoLines(Iterable<OcrTextBox> boxes) {
  final items = <OcrTextBox>[];
  for (final box in boxes) {
    final stripped = box.text.trim();
    if (stripped.isEmpty) {
      continue;
    }
    items.add(
      OcrTextBox(
        left: box.left,
        top: box.top,
        right: box.right,
        bottom: box.bottom,
        text: stripped,
      ),
    );
  }

  if (items.isEmpty) {
    return const <String>[];
  }

  items.sort((a, b) {
    final byY = a.yCenter.compareTo(b.yCenter);
    if (byY != 0) {
      return byY;
    }
    return a.left.compareTo(b.left);
  });

  final grouped = <List<OcrTextBox>>[];
  var anchorY = items.first.yCenter;
  var anchorH = items.first.height;
  var currentLine = <OcrTextBox>[items.first];

  for (var i = 1; i < items.length; i++) {
    final item = items[i];
    if ((item.yCenter - anchorY).abs() <= 0.5 * anchorH) {
      currentLine.add(item);
    } else {
      grouped.add(currentLine);
      currentLine = <OcrTextBox>[item];
      anchorY = item.yCenter;
      anchorH = item.height;
    }
  }
  grouped.add(currentLine);

  final lines = <String>[];
  for (final lineItems in grouped) {
    lineItems.sort((a, b) => a.left.compareTo(b.left));
    lines.add(lineItems.map((item) => item.text).join(' '));
  }
  return lines;
}

typedef OcrRecognizerCallback = Future<List<OcrTextBox>> Function(
  String imagePath,
);

/// Wrapper singleton lazy Google ML Kit TextRecognizer (script Latin bundled).
class MlKitOcrService {
  MlKitOcrService({OcrRecognizerCallback? recognizer})
      : _customRecognizer = recognizer;

  final OcrRecognizerCallback? _customRecognizer;
  TextRecognizer? _textRecognizer;

  TextRecognizer _ensureRecognizer() {
    return _textRecognizer ??=
        TextRecognizer(script: TextRecognitionScript.latin);
  }

  /// Menjalankan OCR pada file gambar lokal dan mengembalikan baris teks terurut.
  /// Mengembalikan list kosong tanpa exception bila file tidak valid atau OCR gagal.
  Future<List<String>> extractLinesFromFile(String imagePath) async {
    if (imagePath.isEmpty) {
      return const <String>[];
    }
    final file = File(imagePath);
    if (!await file.exists()) {
      return const <String>[];
    }
    final length = await file.length();
    if (length == 0) {
      return const <String>[];
    }

    try {
      final List<OcrTextBox> boxes;
      final custom = _customRecognizer;
      if (custom != null) {
        boxes = await custom(imagePath);
      } else {
        final inputImage = InputImage.fromFilePath(imagePath);
        final recognized = await _ensureRecognizer().processImage(inputImage);
        boxes = <OcrTextBox>[];
        for (final block in recognized.blocks) {
          for (final line in block.lines) {
            final rect = line.boundingBox;
            boxes.add(
              OcrTextBox(
                left: rect.left,
                top: rect.top,
                right: rect.right,
                bottom: rect.bottom,
                text: line.text,
              ),
            );
          }
        }
      }
      return groupBoxesIntoLines(boxes);
    } catch (_) {
      return const <String>[];
    }
  }

  Future<void> dispose() async {
    final current = _textRecognizer;
    _textRecognizer = null;
    if (current != null) {
      await current.close();
    }
  }
}
