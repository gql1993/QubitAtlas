"""Short-lived CPU OCR worker. Accept only normalized PNG on stdin, never a path or URL."""
from __future__ import annotations

from hashlib import file_digest
from importlib.metadata import version
from importlib.util import find_spec
import json
from pathlib import Path
import sys

MODELS = {
    "ch_PP-OCRv4_det_infer.onnx": "d2a7720d45a54257208b1e13e36a8479894cb74155a5efe29462512d42f49da9",
    "ch_PP-OCRv4_rec_infer.onnx": "48fc40f24f6d2a207a2b1091d3437eb3cc3eb6b676dc3ef9c37384005483683b",
    "ch_ppocr_mobile_v2.0_cls_infer.onnx": "e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c",
}
VERSION = "1.4.4"
RUNTIME = "1.23.2"
MAX_ROWS = 384
MAX_SIDE = 1800
MAX_INPUT = 36 * 1024**2


def _load():
    if version("rapidocr-onnxruntime") != VERSION or version("onnxruntime") != RUNTIME:
        raise RuntimeError("OCR runtime version mismatch")
    models = Path(find_spec("rapidocr_onnxruntime").origin).parent / "models"
    for name, expected in MODELS.items():
        with (models / name).open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != expected:
                raise RuntimeError("OCR weights do not match the approved release")
    import cv2
    from rapidocr_onnxruntime import RapidOCR

    cv2.setNumThreads(1)
    return RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1, det_limit_type="max",
                    det_max_candidates=1000, rec_batch_num=2)


def _infer(ocr, data):
    import cv2
    import numpy as np

    if len(data) > MAX_INPUT or not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("Expected a normalized PNG")
    image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    height, width = image.shape[:2]
    if max(height, width) > MAX_SIDE:
        scale = MAX_SIDE / max(height, width)
        width, height = round(width * scale), round(height * scale)
        image = cv2.resize(image, (width, height), interpolation=cv2.INTER_AREA)
    # Bound the recognizer's batch aspect ratio before it allocates the CTC tensor.
    detected, _ = ocr.auto_text_det(image)
    boxes = []
    skipped = False
    for box in detected if detected is not None else ():
        edge = np.linalg.norm(box - np.roll(box, 1, axis=0), axis=1)
        if len(boxes) >= MAX_ROWS or min(edge) < 3 or max(edge) > 80 * min(edge):
            skipped = True
            continue
        boxes.append(box)
    rows = []
    for start in range(0, len(boxes), 12):
        part = boxes[start:start+12]
        crops = ocr.get_crop_img_list(image, part)
        oriented, _, _ = ocr.text_cls(crops)
        texts, _ = ocr.text_rec(oriented)
        for box, (text, score) in zip(part, texts, strict=True):
            if text and score >= .50:
                rows.append([box.tolist(), text, float(score)])
    return {"rows": rows, "width": width, "height": height, "skipped": skipped}


if __name__ == "__main__":
    ocr = _load()
    if sys.argv[1:] == ["--check"]:
        result = {"version": VERSION, "runtime": RUNTIME, "models": MODELS}
    else:
        result = _infer(ocr, sys.stdin.buffer.read(MAX_INPUT + 1))
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
