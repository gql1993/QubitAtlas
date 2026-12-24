"""Convert one trusted local SQ-01 acquisition to counts. See rabi-inputs.md."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import sys
from itertools import groupby
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.v2 import rabi_analysis as analysis  # noqa: E402


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _iq_parameters(args, audit):
    if args.format == "counts-h5":
        if args.classifier or args.frozen_scan:
            raise ValueError("计数输入无需分类参数")
        return None
    if args.stage == "scan":
        if not args.classifier:
            raise ValueError("A 的单发 IQ 须指定 --classifier")
        raw = args.classifier.read_bytes()
        audit["classifier_sha256"] = _sha(raw)
        params = json.loads(raw)
    else:
        if not args.frozen_scan:
            raise ValueError("B 的单发 IQ 只能用 --frozen-scan 重用 A 的分类参数")
        raw = args.frozen_scan.read_bytes()
        frozen = json.loads(raw)
        if (not isinstance(frozen, dict) or frozen.get("stage") != "scan"
                or frozen.get("format") not in ("iq-csv", "iq-h5")):
            raise ValueError("请提供 A 的 IQ 转换记录 scan.csv.json")
        scan = args.frozen_scan.with_suffix("").read_bytes()
        if _sha(scan) != frozen.get("output_sha256"):
            raise ValueError("A 的计数文件与转换记录不一致")
        a = analysis._rows(scan, analysis.SCAN_HEADER)[0]
        audit.update(frozen_scan_sha256=_sha(scan), frozen_sidecar_sha256=_sha(raw),
                     frozen_run_id=a["run_id"], classifier_sha256=frozen.get("classifier_sha256"))
        params = frozen.get("classifier")
        if not isinstance(params, dict) or params.get("sample_serial") != a["sample_serial"]:
            raise ValueError("A 的分类记录与样品不符")
    keys = {"w_i", "w_q", "threshold", "calibration_run_id", "sample_serial"}
    if not isinstance(params, dict) or set(params) != keys:
        raise ValueError(f"分类文件须包含 {sorted(keys)}")
    for field in ("w_i", "w_q", "threshold"):
        if type(params[field]) not in (float, int) or not math.isfinite(params[field]):
            raise ValueError(f"{field} 须为有限数值")
    if params["w_i"] == params["w_q"] == 0:
        raise ValueError("分类权重不能同时为零")
    run = params["calibration_run_id"]
    if not isinstance(run, str) or not run.strip() or run == audit.get("frozen_run_id"):
        raise ValueError("需提供独立的读出标定 calibration_run_id")
    fingerprint = _sha(json.dumps(params, sort_keys=True, separators=(",", ":")).encode())
    if args.frozen_scan and frozen.get("parameters_sha256") != fingerprint:
        raise ValueError("A 的分类参数摘要不符，请重新核对转换记录")
    audit.update(classifier=params, parameters_sha256=fingerprint,
                 rule="w_i*I + w_q*Q >= threshold => 1, else 0",
                 n_other="unobserved, recorded as zero by binary classification")
    return params


def _records(stream, header, audit):
    if audit["format"] == "iq-csv":
        reader = csv.reader(io.TextIOWrapper(stream, encoding="utf-8-sig", newline=""), strict=True)
        if next(reader, None) != header:
            raise ValueError(f"单发 IQ 表头应为 {','.join(header)}")
        for row in reader:
            if len(row) != len(header):
                raise ValueError(f"第 {reader.line_num} 行列数错误")
            yield row
        return

    try:
        import h5py
    except ImportError as exc:
        raise ValueError("HDF5 输入需安装 h5py，详见 rabi-inputs.md") from exc
    audit.update(h5py=h5py.__version__, hdf5=h5py.version.hdf5_version, dataset="/records")
    with h5py.File(stream, "r") as file:
        if not isinstance(file.get("records", getlink=True), h5py.HardLink):
            raise ValueError("HDF5 须含本地 /records 数据集")
        data = file["records"]
        if (not isinstance(data, h5py.Dataset) or data.ndim != 1 or data.is_virtual
                or data.external or data.dtype.names != tuple(header)
                or data.dtype.itemsize > 2048):
            raise ValueError(f"/records 须为本地一维复合表，字段为 {','.join(header)}")
        for name in header:
            kind = data.dtype[name].kind
            if name in ("sample_serial", "run_id", "block_id", "sequence"):
                allowed = "S"
            elif name in (*analysis.COUNTS, "shot_index"):
                allowed = "iu"
            else:
                allowed = "iuf"
            if kind not in allowed:
                raise ValueError(f"/records 的 {name} 类型不符")
        for offset in range(0, len(data), 4096):
            for row in data[offset:offset + 4096]:
                yield [x.decode("utf-8") if isinstance(x, bytes) else str(x) for x in row.tolist()]


def _classify(records, params):
    for key, group in groupby(records, key=lambda row: row[:5]):
        total = None
        n1 = 0
        for index, row in enumerate(group):
            shot, shots, i, q = row[5:]
            if total is None:
                total = int(shots)
            if not 2 <= total <= 10**9 or shots != str(total) or shot != str(index) or index >= total:
                raise ValueError("每组须有至少两次单发，shots 一致，shot_index 从 0 递增")
            score = params["w_i"] * float(i) + params["w_q"] * float(q)
            if not math.isfinite(score):
                raise ValueError("IQ 或投影数值非有限")
            n1 += int(score >= params["threshold"])
        if index + 1 != total:
            raise ValueError("单发明细数量与 shots 不符，禁止用均值代替逐次结果")
        yield [*key, total - n1, n1, 0, total]


def convert(args):
    output = args.output
    sidecar = output.with_suffix(output.suffix + ".json")
    if output.suffix.lower() != ".csv":
        raise ValueError("输出文件须使用 .csv 后缀")
    if output.exists() or sidecar.exists():
        raise FileExistsError("计数文件或转换记录已存在，请更换输出名")
    header = analysis.SCAN_HEADER if args.stage == "scan" else analysis.CHECK_HEADER
    columns = header.split(",")
    audit = {
        "stage": args.stage, "format": args.format, "source": args.source.name,
        "output": output.name, "python": sys.version.split()[0],
        "script_sha256": _sha(Path(__file__).read_bytes()),
        "analysis_sha256": _sha(Path(analysis.__file__).read_bytes()),
    }
    params = _iq_parameters(args, audit)
    if params:
        columns = columns[:5] + ["shot_index", "shots", "I", "Q"]
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(header.split(","))
    with args.source.open("rb") as stream:
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
        audit["source_sha256"] = digest.hexdigest()
        stream.seek(0)
        rows = _records(stream, columns, audit)
        if params:
            rows = _classify(rows, params)
        for number, row in enumerate(rows, 1):
            if number > analysis.MAX_ROWS or buffer.tell() > analysis.MAX_BYTES:
                raise ValueError("计数结果过大，请检查分组")
            writer.writerow(row)
    result = buffer.getvalue().encode("utf-8")
    counts = analysis._rows(result, header)
    sample, run = counts[0]["sample_serial"], counts[0]["run_id"]
    if params and (sample != params["sample_serial"]
                   or run in (params["calibration_run_id"], audit.get("frozen_run_id"))):
        raise ValueError("样品须匹配，读出标定、A、B 的 run_id 须相互独立")
    audit.update(output_sha256=_sha(result), sample_serial=sample, run_id=run,
                 rows=len(counts), shots=sum(r["shots"] for r in counts))
    metadata = json.dumps(audit, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    with output.open("xb") as csv_out, sidecar.open("xb") as json_out:
        csv_out.write(result)
        json_out.write(metadata.encode("utf-8"))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("scan", "check"))
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--format", required=True, choices=("iq-csv", "iq-h5", "counts-h5"))
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--classifier", type=Path, help="independent classifier JSON for A")
    options.add_argument("--frozen-scan", type=Path, help="A conversion sidecar for B")
    args = parser.parse_args(argv)
    try:
        convert(args)
    except (OSError, ValueError, OverflowError, csv.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
