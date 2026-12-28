"""Inisialisasi cached & ekstraksi baris teks via RapidOCR (bebas import streamlit)."""

from __future__ import annotations

from functools import lru_cache
import io
import os
from typing import Any

import numpy as np
from PIL import Image


@lru_cache(maxsize=1)
def get_engine() -> Any:
    """Memuat instance RapidOCR sekali per proses."""
    from rapidocr_onnxruntime import RapidOCR

    # Matikan cls karena gambar sudah EXIF-transposed, batasi det side & thread CPU agar latensi p95 stabil.
    threads = max(1, min(4, (os.cpu_count() or 2) // 2 or 1))
    return RapidOCR(
        use_cls=False,
        det_limit_side_len=736,
        intra_op_num_threads=threads,
    )


def group_boxes_into_lines(results: Any) -> list[str]:
    """Mengelompokkan bounding box OCR menjadi baris teks kiri-ke-kanan."""
    if not results:
        return []

    items: list[tuple[float, float, float, str]] = []
    for entry in results:
        if not isinstance(entry, (list, tuple)) or len(entry) < 2:
            continue
        box, text = entry[0], entry[1]
        if not isinstance(text, str):
            continue
        stripped = text.strip()
        if not stripped:
            continue
        try:
            xs = [float(pt[0]) for pt in box]
            ys = [float(pt[1]) for pt in box]
        except (TypeError, ValueError, IndexError):
            continue
        if not xs or not ys:
            continue
        y_center = sum(ys) / len(ys)
        height = max(ys) - min(ys)
        x_left = min(xs)
        items.append((y_center, height, x_left, stripped))

    if not items:
        return []

    items.sort(key=lambda item: (item[0], item[2]))

    grouped: list[list[tuple[float, float, float, str]]] = []
    anchor_y = items[0][0]
    anchor_h = items[0][1]
    current_line: list[tuple[float, float, float, str]] = [items[0]]

    for item in items[1:]:
        y_center, height = item[0], item[1]
        if abs(y_center - anchor_y) <= 0.5 * anchor_h:
            current_line.append(item)
        else:
            grouped.append(current_line)
            current_line = [item]
            anchor_y = y_center
            anchor_h = height
    grouped.append(current_line)

    lines: list[str] = []
    for line_items in grouped:
        line_items.sort(key=lambda item: item[2])
        lines.append(" ".join(item[3] for item in line_items))
    return lines


def extract_lines(image_bytes: bytes) -> list[str]:
    """Menjalankan OCR pada byte gambar dan mengembalikan baris teks terurut."""
    if not isinstance(image_bytes, (bytes, bytearray)) or not image_bytes:
        return []
    try:
        with Image.open(io.BytesIO(image_bytes)) as img:
            arr = np.array(img.convert("RGB"))
    except (OSError, ValueError):
        return []

    result, _ = get_engine()(arr)
    return group_boxes_into_lines(result)
