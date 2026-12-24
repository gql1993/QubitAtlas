"""Offline audit of an archived QubitAtlas circuit. No database or network required.

From platform/: python -m app.v2.circuit_replay circuit.json [--vector page.pdf]
"""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import math
from pathlib import Path
import re

from . import circuit_model, draft_topology
from .device_solver import digest

_MIB = 1024**2


def _read(path, limit):
    path = Path(path)
    if not path.is_file() or not 0 < path.stat().st_size <= limit:
        raise ValueError(f"请选择非空文件，大小不能超过 {limit // _MIB} MiB。")
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if not raw or len(raw) > limit:
        raise ValueError("文件为空或超出大小限制。")
    return raw


def _unique(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError("档案存在重复的 JSON 键。")
    return obj


def _check_sources(report):
    source, graph = report["source"], report["result"]
    mode, vector, candidate = report["mode"], report["vector_sha256"], report["candidate_sha256"]
    files = report.get("files")
    if (report.get("schema") not in (None, "QA-CIRCUIT-ARCHIVE/1")
            or mode not in ("source", "preview", "station")
            or graph["kind"] not in ("pdf", "dxf") or graph["sha256"] != vector
            or source["page"] != graph["page"] or not re.fullmatch("[a-f0-9]{64}", source["sha256"])):
        raise ValueError("档案版本、图纸来源、页码或矢量摘要不一致。")
    if mode == "source":
        dwg = source["filename"].lower().endswith(".dwg")
        if (candidate is not None or (not dwg and source["sha256"] != vector)
                or (dwg and (graph["kind"] != "dxf" or (files is not None and files.get("source.dxf") != vector)))):
            raise ValueError("源图或转换文件的摘要关系不符。")
    else:
        if (not candidate or not re.fullmatch("[a-f0-9]{64}", candidate) or graph["kind"] != "dxf"
                or (files is not None and (files.get("candidate.dxf") != vector
                                           or files.get("candidate.dwg", vector) != candidate))):
            raise ValueError("候选图或模型空间投影的摘要关系不符。")
        if mode == "station":
            review = report["station_report"]
            if (review["simulation_ready"] is not True or review["candidate_sha256"] != candidate
                    or review["after_dxf_sha256"] != vector):
                raise ValueError("工作站回读记录与候选图不符或不允许仿真。")


def _extract(report, vector):
    path = Path(vector)
    kind = path.suffix.lower().lstrip(".")
    if kind not in ("pdf", "dxf", "dwg"):
        raise ValueError("仅支持 PDF、DXF 或可核对转换结果的 DWG。")
    raw = _read(path, (64 if kind == "dwg" else 32) * _MIB)
    if kind == "dwg":
        from .drawing_entities import to_dxf

        expected = report["candidate_sha256"] or report["source"]["sha256"]
        if not raw.startswith(b"AC10") or sha256(raw).hexdigest() != expected:
            raise ValueError("DWG 与本次分析的原图或候选图摘要不一致。")
        try:
            raw = to_dxf(raw)
        except (RuntimeError, ValueError) as exc:
            raise ValueError("本机未能完整转换 DWG。请使用归档的 DXF 投影复核。") from exc
        kind = "dxf"
    archived = report["result"]
    if kind != archived["kind"] or sha256(raw).hexdigest() != report["vector_sha256"]:
        if report["mode"] == "station":
            raise ValueError("文件与工作站投影摘要不同，请改用归档的 candidate.dxf。")
        raise ValueError("矢量文件类型或摘要不一致，请核对原件、转换器版本及候选图。")
    fresh = draft_topology.analyze(raw, kind, archived["page"])
    if digest(fresh) != digest(archived):
        raise ValueError("从矢量文件重新识别的图元、连接或图形证据与档案不同。")
    return fresh


def _agree(actual, archived):
    if isinstance(actual, dict):
        return (isinstance(archived, dict) and actual.keys() == archived.keys()
                and all(_agree(v, archived[k]) for k, v in actual.items()))
    if isinstance(actual, list):
        return (isinstance(archived, list) and len(actual) == len(archived)
                and all(_agree(x, y) for x, y in zip(actual, archived)))
    if isinstance(actual, float):
        return type(archived) in (int, float) and math.isclose(actual, archived, rel_tol=1e-8, abs_tol=1e-8)
    return type(actual) is type(archived) and actual == archived


def replay(report: dict, vector=None) -> dict:
    """Recompute from a saved graph or from the exact external vector supplied."""
    try:
        archived = report["model"]
        material = {k: report[k] for k in ("source", "object_revision_id", "mode", "candidate_sha256", "model")}
        if digest(material) != report["model_sha256"] or digest(report["selection"]) != digest(archived["selection"]):
            raise ValueError("模型、参数、原图或对象摘要关联不一致。")
        _check_sources(report)
        graph = _extract(report, vector) if vector is not None else report["result"]
        calculated = circuit_model.simulate(graph, report["selection"])
        if not _agree(calculated, archived):
            raise ValueError("模型、端口、参数、指标或扫描曲线复算不一致。")
        return calculated
    except (AttributeError, KeyError, TypeError, OverflowError, RecursionError) as exc:
        raise ValueError("档案字段缺失或结构无效。") from exc


def verify(path, vector=None, *, expected_sha256=None) -> dict:
    raw = _read(path, 96 * _MIB)
    if expected_sha256 is not None and sha256(raw).hexdigest() != expected_sha256.lower():
        raise ValueError("档案文件 SHA-256 与提供的摘要不符。")
    try:
        report = json.loads(raw, object_pairs_hook=_unique)
    except (RecursionError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("无法解析档案 JSON。") from exc
    return replay(report, vector)


def main(argv=None):
    parser = argparse.ArgumentParser(description="根据归档拓扑复算局部电路。原件及发布方身份需另行核验。")
    parser.add_argument("report", type=Path, help="电路模型档案 circuit.json")
    parser.add_argument("--vector", type=Path, help="从 PDF、DXF 或可验证的 DWG 重新识别拓扑")
    parser.add_argument("--sha256", help="来自可信来源的档案文件 SHA-256")
    args = parser.parse_args(argv)
    try:
        result = verify(args.report, args.vector, expected_sha256=args.sha256)
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"复算失败，{exc}\n")
    if args.vector:
        print("矢量文件摘要及重新识别的拓扑与档案一致。")
    else:
        print("本次仅采用归档拓扑，未重新读取原图。")
    print("已核对模型摘要，复算指标及扫描曲线一致。")
    for item in result["metrics"]:
        print(item["label"], item["value"], item["unit"])


if __name__ == "__main__":
    main()
