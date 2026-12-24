"""Numerical path shared by the workbench and the standalone review ZIP."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
from pathlib import Path
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
REFERENCE = "Sah-Q3-Fig4e"
LOCAL = "SQ01-CASE-001"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def encode(value) -> bytes:
    return (json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode()


def reference(archive=None):
    if __package__:
        from .rabi_reference.refit import reproduce
    else:
        from rabi_reference.refit import reproduce

    return reproduce(archive)


def analyze_counts(scan, check, pulse_ns, scan_sha256):
    if __package__:
        from .rabi_analysis import analyze
    else:
        from rabi_analysis import analyze

    actual = digest(scan)
    if check is not None and pulse_ns is None:
        raise ValueError("请先冻结 A 的实发脉宽，再使用独立的 B 记录")
    if pulse_ns is not None and (not math.isfinite(pulse_ns) or pulse_ns <= 0):
        raise ValueError("冻结的脉宽必须为正且有限")
    if (pulse_ns is not None or scan_sha256 is not None) and scan_sha256 != actual:
        raise ValueError("扫描文件与冻结时的 SHA-256 不一致，请重新标定")
    result = analyze(scan, check, pulse_ns)
    return {
        **result,
        "scan_sha256": actual,
        "check_sha256": digest(check) if check is not None else None,
        "pulse_ns": pulse_ns,
    }


def predict(inputs, result):
    """Keep the unconditional analog signal separate from predicted populations."""
    if __package__:
        from .rabi_model import simulate
    else:
        from rabi_model import simulate

    points = result["traces"][0]["points"] if "traces" in result else result["points"]
    times = sorted({p["duration_ns"] for p in points})
    return simulate(**inputs, max_ns=times[-1], times_ns=times)


def spectrum(inputs):
    if __package__:
        from .rabi_model import transmon
    else:
        from rabi_model import transmon

    return transmon(**inputs)


def csv_bytes(fields, rows):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(fields)
    writer.writerows(rows)
    return stream.getvalue().encode()


def outputs(result, model, device):
    """Machine-readable results plus convenient plots' source tables."""
    files = {"results.json": encode(result)}
    if "traces" in result:
        curves = result["traces"]
        names = [key for key in curves[0] if key != "points"]
        files["fits.csv"] = csv_bytes(names, ([c[k] for k in names] for c in curves))
        files["points.csv"] = csv_bytes(
            ["drive_mhz", "duration_ns", "readout_au", "fit_au", "residual_au"],
            ([c["drive_mhz"], p["duration_ns"], p["observed"], p["fitted"], p["residual"]]
             for c in curves for p in c["points"]),
        )
    else:
        files["points.csv"] = csv_bytes(
            ["block_id", "duration_ns", "n1_over_shots", "fit", "residual"],
            ([p["block_id"], p["duration_ns"], p["observed"], p["fitted"], p["residual"]]
             for p in result["points"]),
        )
    if model is not None:
        files["prediction.json"] = encode(model)
        files["prediction.csv"] = csv_bytes(
            ["duration_ns", "model_p1"],
            ([p["duration_ns"], p["p1"]] for p in model["points"]),
        )
    if device is not None:
        files["spectrum.json"] = encode(device)
    return files


def compare(expected, actual, path="output"):
    """Stop at the first differing field, including missing rows and changed labels."""
    if isinstance(expected, dict) and isinstance(actual, dict) and expected.keys() == actual.keys():
        for key in expected:
            compare(expected[key], actual[key], f"{path}.{key}")
    elif isinstance(expected, list) and isinstance(actual, list) and len(expected) == len(actual):
        for i, (left, right) in enumerate(zip(expected, actual)):
            compare(left, right, f"{path}[{i}]")
    elif isinstance(expected, float) and isinstance(actual, (int, float)):
        if not math.isclose(expected, actual, rel_tol=1e-5, abs_tol=1e-8):
            raise ValueError(f"{path}: expected {expected}, got {actual}")
    elif expected != actual:
        raise ValueError(f"Different values or structure at {path}")


def verify_frozen(config, path, recorded_sha256):
    """Compare the validation package against an independently retained calibration."""
    if config["case"] != LOCAL or not config.get("check_sha256"):
        raise ValueError("Use --frozen with the A+B package only")
    if digest(path.read_bytes()) != recorded_sha256.lower():
        raise ValueError("Frozen ZIP differs from the recorded SHA-256")
    with ZipFile(path) as saved:
        original = json.loads(saved.read("parameters.json"))
        original_hash = digest(saved.read("raw/scan.csv"))
        if original.get("check_sha256") is not None or "raw/check.csv" in saved.namelist():
            raise ValueError("Expected a calibration-only package")
        card_name = "evidence/case_card.json"
        if card_name in saved.namelist() or (HERE / card_name).is_file():
            if card_name not in saved.namelist() or not (HERE / card_name).is_file():
                raise ValueError("Use the two archived evidence packages together")
            a = json.loads(saved.read(card_name))
            b = json.loads((HERE / card_name).read_bytes())
            if (a["stage"] != "A" or b["stage"] != "B" or b["parent_id"] != a["id"]
                    or b["conditions"]["frozen_zip_sha256"] != recorded_sha256.lower()
                    or a["counts_sha256"] != original_hash or b["counts_sha256"] != config["check_sha256"]
                    or a["freeze"]["pulse_ns"] != config["pulse_ns"]
                    or a["freeze"]["scan_sha256"] != original_hash):
                raise ValueError("The two archived records do not refer to the same freeze")
            for key in ("schema", "project_id", "sample_id", "sample_serial", "freeze", "calibration_run_id"):
                if a[key] != b[key]:
                    raise ValueError(f"Frozen evidence mismatch: {key}")
            for key in ("revision_id", "drawing_revision_id", "drawing_sha256", "content_sha256"):
                if a["recipe"][key] != b["recipe"][key]:
                    raise ValueError(f"Frozen recipe mismatch: {key}")
            attachments = {"waveform": ".bin", "classifier_json": ".json", "calibration": ".bin"}
            if "scan_source" in a["files"]:
                attachments.update(scan_source=".bin", scan_conversion_json=".json")
            for key, suffix in attachments.items():
                name = f"evidence/{key}{suffix}"
                expected = a["files"][key]["sha256"]
                if (a["files"][key] != b["files"][key] or digest(saved.read(name)) != expected
                        or digest((HERE / name).read_bytes()) != expected):
                    raise ValueError(f"Frozen evidence mismatch: {key}")
    for field in ("case", "scan_sha256", "pulse_ns"):
        if config[field] != original[field]:
            raise ValueError(f"Frozen calibration mismatch: {field}")
    if original_hash != config["scan_sha256"] or original["pulse_ns"] is None:
        raise ValueError("Missing frozen pulse or inconsistent scan")


def main():
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", help="Cross-check with the original Zenodo_submission.zip")
    parser.add_argument("--frozen", type=Path, help="A-only ZIP retained before collecting B")
    parser.add_argument("--frozen-sha256", help="Independent record of the A-only ZIP digest")
    args = parser.parse_args()
    if bool(args.frozen) != bool(args.frozen_sha256):
        parser.error("Supply --frozen and --frozen-sha256 together")
    sums = (HERE / "SHA256SUMS.txt").read_text(encoding="utf-8")
    for line in sums.splitlines():
        expected, name = line.split("  ", 1)
        path = (HERE / name).resolve()
        if not path.is_relative_to(HERE) or digest(path.read_bytes()) != expected:
            raise ValueError(f"SHA-256 mismatch: {name}")
    config = json.loads((HERE / "parameters.json").read_bytes())
    if args.frozen:
        verify_frozen(config, args.frozen, args.frozen_sha256)
        print("OK: frozen scan, recorded archive hash and pulse duration match.")
    if config["case"] == REFERENCE:
        result = reference(args.archive)
    elif config["case"] == LOCAL and args.archive is None:
        raw = HERE / "raw"
        check = (raw / "check.csv").read_bytes() if config["check_sha256"] else None
        if check is not None and digest(check) != config["check_sha256"]:
            raise ValueError("B hash mismatch")
        result = analyze_counts(
            (raw / "scan.csv").read_bytes(), check, config["pulse_ns"], config["scan_sha256"]
        )
    else:
        raise ValueError("Invalid case or --archive supplied for a local measurement")
    model = predict(config["model"], result) if config["model"] else None
    device = spectrum(config["device"]) if config["device"] else None
    recalculated = HERE / "recalculated"
    recalculated.mkdir(exist_ok=True)
    for name, data in outputs(result, model, device).items():
        (recalculated / name).write_bytes(data)
        if name.endswith(".json"):
            compare(json.loads((HERE / "expected" / name).read_bytes()), json.loads(data), name)
    print(json.dumps(result.get("summary", result.get("fit")), indent=2, ensure_ascii=False))
    print("OK: SHA-256 and numerical results match.")


if __name__ == "__main__":
    main()
