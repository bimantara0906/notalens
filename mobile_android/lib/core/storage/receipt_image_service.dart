/// Validasi gambar, kompresi adaptif JPEG (<= 300 KB), cache draft sementara,
/// serta orkestrasi kamera/galeri + ML Kit OCR + receipt parser.
library;

import 'dart:io';
import 'dart:math';
import 'dart:typed_data';

import 'package:flutter/services.dart' show PlatformException;
import 'package:image/image.dart' as img;
import 'package:image_picker/image_picker.dart';
import 'package:path/path.dart' as p;

import '../models/expense.dart';
import '../ocr/mlkit_ocr_service.dart';
import '../ocr/receipt_parser.dart';
import 'file_backup_service.dart';

class ImageValidationException implements Exception {
  ImageValidationException(this.message);

  final String message;

  @override
  String toString() => message;
}

class CameraPermissionDeniedException implements Exception {
  CameraPermissionDeniedException([
    this.message =
        'Izin kamera ditolak. Anda tetap dapat mengunggah foto dari galeri atau input manual.',
  ]);

  final String message;

  @override
  String toString() => message;
}

/// Hasil pemindaian satu nota/screenshot siap tampil di Form Review Draft.
class ScannedReceiptDraft {
  const ScannedReceiptDraft({
    required this.draftFile,
    required this.jpegBytes,
    required this.draft,
    required this.inputSource,
    required this.rawLines,
  });

  final File draftFile;
  final Uint8List jpegBytes;
  final DraftResult draft;
  final String inputSource;
  final List<String> rawLines;
}

/// Helper murni validasi, kompresi adaptif JPEG <= 300 KB, dan file draft cache.
class ReceiptImageService {
  const ReceiptImageService._();

  static const int maxUploadMb = 15;
  static const int maxUploadBytes = maxUploadMb * 1024 * 1024; // 15 MB
  static const int maxReceiptBytes = FileBackupService.maxReceiptBytes; // 300 KB
  static const Set<String> allowedExtensions = <String>{
    '.jpg',
    '.jpeg',
    '.png',
    '.webp',
  };
  static const int _minImageSide = 64;

  static const List<int> _jpegMagic = <int>[0xFF, 0xD8, 0xFF];
  static const List<int> _pngMagic = <int>[
    0x89,
    0x50,
    0x4E,
    0x47,
    0x0D,
    0x0A,
    0x1A,
    0x0A,
  ];

  static bool hasValidImageMagic(Uint8List data) {
    if (data.length >= _jpegMagic.length &&
        data[0] == _jpegMagic[0] &&
        data[1] == _jpegMagic[1] &&
        data[2] == _jpegMagic[2]) {
      return true;
    }
    if (data.length >= _pngMagic.length) {
      var matchesPng = true;
      for (var i = 0; i < _pngMagic.length; i++) {
        if (data[i] != _pngMagic[i]) {
          matchesPng = false;
          break;
        }
      }
      if (matchesPng) {
        return true;
      }
    }
    if (data.length >= 12 &&
        data[0] == 0x52 && // R
        data[1] == 0x49 && // I
        data[2] == 0x46 && // F
        data[3] == 0x46 && // F
        data[8] == 0x57 && // W
        data[9] == 0x45 && // E
        data[10] == 0x42 && // B
        data[11] == 0x50) {
      // P
      return true;
    }
    return false;
  }

  /// Memvalidasi ekstensi opsional, ukuran <= 15 MB, dan magic bytes gambar.
  static void validateImageHeader(Uint8List data, {String? filename}) {
    if (filename != null) {
      final ext = p.extension(filename).toLowerCase();
      if (!allowedExtensions.contains(ext)) {
        throw ImageValidationException(
          'Format file tidak didukung. Gunakan .jpg, .jpeg, .png, atau .webp.',
        );
      }
    }
    if (data.isEmpty) {
      throw ImageValidationException('File gambar kosong.');
    }
    if (data.length > maxUploadBytes) {
      throw ImageValidationException(
        'Ukuran file gambar melebihi batas maksimum 15 MB.',
      );
    }
    if (!hasValidImageMagic(data)) {
      throw ImageValidationException(
        'File gambar rusak atau bukan gambar valid.',
      );
    }
  }

  /// Memvalidasi penuh termasuk dekode byte gambar.
  static void validateImageBytes(Uint8List data, {String? filename}) {
    validateImageHeader(data, filename: filename);
    final decoded = img.decodeImage(data);
    if (decoded == null) {
      throw ImageValidationException(
        'File gambar rusak atau bukan gambar valid.',
      );
    }
  }

  static img.Image _flattenToWhiteRgb(img.Image source) {
    final canvas = img.Image(
      width: source.width,
      height: source.height,
      numChannels: 3,
    );
    img.fill(canvas, color: img.ColorRgb8(255, 255, 255));
    img.compositeImage(canvas, source, blend: img.BlendMode.alpha);
    // Kanvas img.Image baru tidak membawa metadata EXIF (GPS/kamera otomatis hilang).
    return canvas;
  }

  static Uint8List _encodeJpeg(img.Image image, int quality) {
    return Uint8List.fromList(img.encodeJpg(image, quality: quality));
  }

  /// EXIF bakeOrientation, latar putih untuk transparansi, resize adaptif,
  /// dan kompresi JPEG bertahap hingga <= 300 KB (port dari core/storage.py).
  static Uint8List compressReceiptImage(Uint8List data, {String? filename}) {
    validateImageHeader(data, filename: filename);

    final img.Image? decoded;
    try {
      decoded = img.decodeImage(data);
    } catch (_) {
      throw ImageValidationException(
        'File gambar rusak atau bukan gambar valid.',
      );
    }
    if (decoded == null) {
      throw ImageValidationException(
        'File gambar rusak atau bukan gambar valid.',
      );
    }

    final img.Image oriented;
    img.Image temp;
    try {
      temp = img.bakeOrientation(decoded);
    } catch (_) {
      temp = decoded;
    }
    oriented = temp;

    if (oriented.width <= 0 || oriented.height <= 0) {
      throw ImageValidationException('Dimensi gambar tidak valid.');
    }

    var working = _flattenToWhiteRgb(oriented);
    final w = working.width;
    final h = working.height;

    final double scale;
    if (h / w <= 2.5) {
      scale = min(1.0, 1280.0 / max(w, h));
    } else {
      scale = min(1.0, min(800.0 / w, 3200.0 / h));
    }

    if (scale < 1.0) {
      final newW = max(1, (w * scale).round());
      final newH = max(1, (h * scale).round());
      working = img.copyResize(
        working,
        width: newW,
        height: newH,
        interpolation: img.Interpolation.linear,
      );
    }

    for (final quality in const <int>[80, 70, 60, 50]) {
      final encoded = _encodeJpeg(working, quality);
      if (encoded.length <= maxReceiptBytes) {
        return encoded;
      }
    }

    // 3 langkah downscale 85% pada kualitas 60% sesuai PRD FR-02.1.
    var cur = working;
    for (var i = 0; i < 3; i++) {
      final nw = max(1, (cur.width * 0.85).round());
      final nh = max(1, (cur.height * 0.85).round());
      cur = img.copyResize(
        cur,
        width: nw,
        height: nh,
        interpolation: img.Interpolation.linear,
      );
      final encoded = _encodeJpeg(cur, 60);
      if (encoded.length <= maxReceiptBytes) {
        return encoded;
      }
    }

    // Jaminan keras <= 300 KB (M-05) untuk gambar ber-noise tinggi.
    while (max(cur.width, cur.height) > _minImageSide) {
      final nw = max(1, (cur.width * 0.85).round());
      final nh = max(1, (cur.height * 0.85).round());
      if (nw == cur.width && nh == cur.height) {
        break;
      }
      cur = img.copyResize(
        cur,
        width: nw,
        height: nh,
        interpolation: img.Interpolation.linear,
      );
      final encoded = _encodeJpeg(cur, 60);
      if (encoded.length <= maxReceiptBytes) {
        return encoded;
      }
    }

    throw ImageValidationException(
      'Gambar tidak dapat dikompresi hingga di bawah 300 KB.',
    );
  }

  /// Menyimpan JPEG sementara di `<cacheRoot>/drafts/` selama tahap review.
  static Future<File> saveDraftImage(
    Uint8List jpegBytes,
    String cacheRoot,
  ) async {
    final draftsDir = Directory(
      p.join(cacheRoot, FileBackupService.draftCacheDirName),
    );
    await draftsDir.create(recursive: true);
    final rand = Random.secure().nextInt(0x100000).toRadixString(16);
    final fileName =
        'draft_${DateTime.now().microsecondsSinceEpoch}_$rand.jpg';
    final draftFile = File(p.join(draftsDir.path, fileName));
    await draftFile.writeAsBytes(jpegBytes, flush: true);
    return draftFile;
  }

  /// Menghapus file draft sementara jika masih ada.
  static Future<void> discardDraftFile(File? draftFile) async {
    if (draftFile == null) {
      return;
    }
    if (await draftFile.exists()) {
      await draftFile.delete();
    }
  }
}

/// Orkestrasi pemilihan gambar kamera/galeri -> kompresi -> OCR -> parser draft.
class ReceiptCaptureService {
  ReceiptCaptureService({
    ImagePicker? picker,
    MlKitOcrService? ocrService,
  })  : _picker = picker ?? ImagePicker(),
        _ocrService = ocrService ?? MlKitOcrService();

  final ImagePicker _picker;
  final MlKitOcrService _ocrService;

  Future<ScannedReceiptDraft?> captureAndParse({
    required ImageSource source,
    required String cacheRoot,
    required Map<String, Object?> keywords,
    DateTime? today,
  }) async {
    final XFile? picked;
    try {
      picked = await _picker.pickImage(source: source);
    } on PlatformException catch (exc) {
      final code = exc.code.toLowerCase();
      if (code.contains('camera_access_denied') ||
          code.contains('camera_access_restricted')) {
        throw CameraPermissionDeniedException();
      }
      rethrow;
    }

    if (picked == null) {
      return null;
    }

    final rawBytes = await picked.readAsBytes();
    final filename = picked.name.isNotEmpty ? picked.name : picked.path;
    final compressed = ReceiptImageService.compressReceiptImage(
      rawBytes,
      filename: filename,
    );

    final draftFile = await ReceiptImageService.saveDraftImage(
      compressed,
      cacheRoot,
    );
    try {
      final lines = await _ocrService.extractLinesFromFile(draftFile.path);
      final draft = parseReceipt(lines, keywords: keywords, today: today);
      return ScannedReceiptDraft(
        draftFile: draftFile,
        jpegBytes: compressed,
        draft: draft,
        inputSource: source == ImageSource.camera ? 'camera' : 'screenshot',
        rawLines: lines,
      );
    } catch (_) {
      await ReceiptImageService.discardDraftFile(draftFile);
      rethrow;
    }
  }

  Future<void> dispose() => _ocrService.dispose();
}
