"""Import the existing SQ-01 single-qubit drawings into the V0.2 database.

The workspace contains real timing DXFs, measurement schematics, block diagrams
and a Visio/PDF export. This script registers them as drawing candidates (real
artifacts, no fabricated review), links test recipes, and creates the structural
project data (requirements, parameters, BOM, object definitions) that the
workbench needs to be useful.

Run from ``platform/`` after seeding the golden cases:

    python scripts/import_sq01_drawings.py

The script is idempotent by drawing number and artifact SHA. It never marks a
drawing verified; candidates must be reviewed by an engineer in the workbench.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import zipfile
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, select  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.v2.api import create_v2_app  # noqa: E402
from app.v2.drawing_sheets import DIGESTS  # noqa: E402
from app.v2.models import (  # noqa: E402
    DesignDelivery,
    Drawing,
    DrawingRevision,
    Object,
)

PLATFORM_DIR = Path(__file__).resolve().parents[1]
WORKSPACE = PLATFORM_DIR.parent
DEFAULT_URL = "sqlite:///data/platform_v2.sqlite3"
PACKAGE_NAME = "001T-1-2-4测量框图与测量原理图"


def _fix_zip_name(name: str) -> str:
    try:
        return name.encode("cp437").decode("gbk")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return name


def _measurement_members(root: Path) -> dict[str, bytes]:
    """Accept the named package in ZIP and/or expanded form, including nested folders."""
    members: dict[str, bytes] = {}

    def remember(name: str, data: bytes):
        if members.setdefault(name, data) != data:
            raise ValueError(f"图包内有同名不同内容的文件，请核对版本后再导入 {name}")

    path = root / (PACKAGE_NAME + ".zip")
    if path.is_file():
        with zipfile.ZipFile(path) as archive:
            for info in archive.infolist():
                name = Path(_fix_zip_name(info.filename)).name
                if not info.is_dir() and name.lower().endswith(".dwg"):
                    remember(name, archive.read(info))
    for item in (root / PACKAGE_NAME).rglob("*.dwg"):
        if item.is_file():
            remember(item.name, item.read_bytes())
    return members


def _media_type(filename: str) -> str:
    suffix = Path(filename).suffix.lower()
    return {
        ".dxf": "application/dxf",
        ".dwg": "application/acad",
        ".pdf": "application/pdf",
        ".vsdx": "application/vnd.ms-visio.drawing",
    }.get(suffix, "application/octet-stream")


def _drawing_specs(zip_members: dict[str, bytes], root: Path = WORKSPACE) -> list[dict[str, Any]]:
    def zipped(name: str) -> bytes | None:
        return zip_members.get(name)

    specs: list[dict[str, Any]] = [
        {
            "number": "SQ01-RABI-TIMING",
            "title": "Rabi 时序图",
            "kind": "test_timing",
            "object_id": "OBJ-WAVE",
            "source": root / "rabi_timing.dxf",
            "source_revision": "WS-RABI-A",
            "notes": "工作区现有 Rabi DXF；文本标注 CLK/XY/Z/READ IN/READ OUT、0–2050 ns。DXF 单位标记为 m，需工程确认。",
        },
        {
            "number": "SQ01-T1-TIMING",
            "title": "T1 时序图",
            "kind": "test_timing",
            "object_id": "OBJ-WAVE",
            "source": root / "t1_timing.dxf",
            "source_revision": "WS-T1-A",
            "notes": "工作区现有 T1 DXF；时间轴 0–2150 ns。DXF 单位标记为 m，需工程确认。",
        },
        {
            "number": "SQ01-T2STAR-TIMING",
            "title": "T2* 时序图",
            "kind": "test_timing",
            "object_id": "OBJ-WAVE",
            "source": root / "t2star_timing.dxf",
            "source_revision": "WS-T2STAR-A",
            "notes": "工作区现有 T2* DXF；时间轴 0–2150 ns。DXF 单位标记为 m，需工程确认。",
        },
        {
            "number": "SQ01-MEAS-SCHEMATIC",
            "title": "测量原理图",
            "kind": "measurement_diagram",
            "object_id": "OBJ-ACQ",
            "source": root / "原理图6.dwg",
            "source_revision": "WS-SCHEMATIC-A",
            "notes": "现有 DWG 图号 GJ2.455.004FL 对应 Rabi 主题，仅与 PDF 第 4 页对照。几何及版本待核。",
        },
        {
            "number": "SQ01-MEAS-VSDX",
            "title": "测量原理图（Visio 源）",
            "kind": "measurement_diagram",
            "object_id": "OBJ-ACQ",
            "source": root / "原理图6.vsdx",
            "source_revision": "WS-SCHEMATIC-VSDX",
            "notes": "可编辑 Visio 图册。按页核对 PDF，原始修订关系待确认。",
        },
        {
            "number": "SQ01-MEAS-PDF",
            "title": "测量原理图（PDF 出图）",
            "kind": "measurement_diagram",
            "object_id": "OBJ-ACQ",
            "source": root / "原理图6.pdf",
            "source_revision": "WS-SCHEMATIC-PDF",
            "notes": "外部出图 PDF，仅作参考；几何权威仍为 DWG/Visio 源，待工程确认。",
        },
        {
            "number": "SQ01-RB-BLOCK",
            "title": "标准随机基准测量框图",
            "kind": "measurement_diagram",
            "object_id": "OBJ-WAVE",
            "source": root / "标准随机基准测量框图.dwg",
            "source_revision": "WS-RB-A",
            "notes": "正文为随机基准测量，标题栏为约瑟夫森结室温电学测量框图，需复核。",
        },
        {
            "number": "SQ01-T2ECHO-BLOCK",
            "title": "T2echo 测量框图",
            "kind": "measurement_diagram",
            "object_id": "OBJ-WAVE",
            "source": root / "退相干时间T2echo测量框图.dwg",
            "source_revision": "WS-T2ECHO-A",
            "notes": "正文为 T2echo，标题栏为约瑟夫森结室温电学测量框图，需复核。",
        },
        {
            "number": "SQ01-JJ-ROOM-SCH",
            "title": "约瑟夫森结室温电学测量原理图",
            "kind": "measurement_diagram",
            "object_id": "OBJ-JJA",
            "archive_member": "01约瑟夫森结室温电学测量原理图GJ2.908.001T-1YL.dwg",
            "source_revision": "WS-JJ-ROOM-SCH-A",
            "notes": "001T 测量图包中的室温电学测量原理图；原始素材导入，待工程确认。",
        },
        {
            "number": "SQ01-JJ-ROOM-BLOCK",
            "title": "约瑟夫森结室温电学测量框图",
            "kind": "measurement_diagram",
            "object_id": "OBJ-JJA",
            "archive_member": "01约瑟夫森结室温电学测量框图GJ2.908.001T-1.dwg",
            "source_revision": "WS-JJ-ROOM-BLK-A",
            "notes": "001T 测量图包中的室温电学测量框图；原始素材导入，待工程确认。",
        },
        {
            "number": "SQ01-JJ-CRYO-SCH",
            "title": "约瑟夫森结低温电学测量原理图",
            "kind": "measurement_diagram",
            "object_id": "OBJ-JJA",
            "archive_member": "02约瑟夫森结低温电学测量原理图GJ2.908.001T-2YL.dwg",
            "source_revision": "WS-JJ-CRYO-SCH-A",
            "notes": "001T 测量图包中的低温电学测量原理图；原始素材导入，待工程确认。",
        },
        {
            "number": "SQ01-JJ-CRYO-BLOCK",
            "title": "约瑟夫森结低温电学测量框图",
            "kind": "measurement_diagram",
            "object_id": "OBJ-JJA",
            "archive_member": "02约瑟夫森结低温电学测量框图GJ2.908.001T-2.dwg",
            "source_revision": "WS-JJ-CRYO-BLK-A",
            "notes": "001T 测量图包中的低温电学测量框图；原始素材导入，待工程确认。",
        },
        {
            "number": "SQ01-RES-FQ-SCH",
            "title": "谐振腔共振频率和品质因子测量原理图",
            "kind": "measurement_diagram",
            "object_id": "OBJ-R1",
            "archive_member": "04谐振腔共振频率和品质因子测量原理图GJ2.908.001T-4YL.dwg",
            "source_revision": "WS-RES-FQ-SCH-A",
            "notes": "001T 测量图包中的 f_r/Q 测量原理图；原始素材导入，待工程确认。",
        },
        {
            "number": "SQ01-RES-FQ-BLOCK",
            "title": "谐振腔共振频率和品质因子测量框图",
            "kind": "measurement_diagram",
            "object_id": "OBJ-R1",
            "archive_member": "04谐振腔共振频率和品质因子测量框图GJ2.908.001T-4.dwg",
            "source_revision": "WS-RES-FQ-BLK-A",
            "notes": "001T 测量图包中的 f_r/Q 测量框图；原始素材导入，待工程确认。",
        },
    ]
    for spec in specs:
        member = spec.get("archive_member")
        if member is not None:
            data = zipped(member)
            if data is None:
                spec["missing"] = member
            else:
                spec["data"] = data
                spec["filename"] = member
        else:
            source = Path(spec["source"])
            if source.is_file():
                spec["data"] = source.read_bytes()
                spec["filename"] = source.name
            else:
                spec["missing"] = str(source)
    for spec in specs:
        if "data" in spec and hashlib.sha256(spec["data"]).hexdigest() != DIGESTS[spec["number"]]:
            spec["notes"] = "原件摘要与已编目版本不同，需重新核对图号、对象和页码。"
    return specs


REQUIREMENTS = [
    {
        "id": "REQ-SQ01-FR",
        "title": "读出谐振腔频率",
        "owner_object_id": "OBJ-R1",
        "target_min": 6.0,
        "target_max": 7.0,
        "unit": "GHz",
        "source": "指标要求 §6（资料值，需工程确认）",
        "acceptance": "在确认参考面、材料与温度条件后由器件工程师复核",
    },
    {
        "id": "REQ-SQ01-G",
        "title": "Q1–R1 耦合强度",
        "owner_object_id": "OBJ-Q1",
        "target_min": 75.0,
        "target_max": 85.0,
        "unit": "MHz",
        "source": "指标要求 §6（资料值，需工程确认）",
        "acceptance": "确认 g 与 g/2π 定义、耦合对象及提取方法",
    },
    {
        "id": "REQ-SQ01-RN",
        "title": "室温约瑟夫森结电阻",
        "owner_object_id": "OBJ-JJA",
        "target_min": 8.0,
        "target_max": 10.0,
        "unit": "kΩ",
        "source": "指标要求 §6（资料值，需工程确认）",
        "acceptance": "确认单结/双结、量测偏置与温度",
    },
    {
        "id": "REQ-SQ01-CHIP-W",
        "title": "芯片宽度",
        "owner_object_id": "OBJ-CHIP",
        "target_min": 12.4,
        "target_max": 12.6,
        "unit": "mm",
        "source": "指标要求 §6（资料值，需工程确认）",
        "acceptance": "确认图号、量测对象与制造公差来源",
    },
    {
        "id": "REQ-SQ01-CHIP-T",
        "title": "芯片厚度",
        "owner_object_id": "OBJ-CHIP",
        "target_min": 405.0,
        "target_max": 455.0,
        "unit": "µm",
        "source": "指标要求 §6（资料值，需工程确认）",
        "acceptance": "确认图号、量测对象与制造公差来源",
    },
]

PARAMETERS = [
    ("PAR-SQ01-F01", "f01", "单比特频率", "frequency", "GHz"),
    ("PAR-SQ01-FR", "f_r", "读出谐振腔频率", "frequency", "GHz"),
    ("PAR-SQ01-G", "g", "Q1–R1 耦合强度", "frequency", "MHz"),
    ("PAR-SQ01-RN", "R_n", "室温约瑟夫森结电阻", "resistance", "kΩ"),
    ("PAR-SQ01-CHIP-W", "W_chip", "芯片宽度", "length", "mm"),
    ("PAR-SQ01-CHIP-T", "t_chip", "芯片厚度", "length", "µm"),
]

DEFINITIONS = [
    ("DEF-SQ01-TRANSMON", "Transmon 单比特模板", "器件", {"parameters": ["EJ_GHz", "EC_GHz", "f01_GHz"], "note": "模板不含具体数值"}),
    ("DEF-SQ01-RESONATOR", "读出谐振腔模板", "器件", {"parameters": ["f_r_GHz", "Q_i", "Q_c"], "note": "模板不含具体数值"}),
    ("DEF-SQ01-SQUID", "双结 SQUID 模板", "组件", {"parameters": ["EJ_eff_GHz", "flux_phi0"], "note": "模板不含具体数值"}),
    ("DEF-SQ01-JJ", "约瑟夫森结模板", "元件", {"parameters": ["Ic_uA", "Rn_ohm", "Cj_fF"], "note": "模板不含具体数值"}),
]

DEFINITION_OBJECTS = {
    "OBJ-Q1": "DEF-SQ01-TRANSMON",
    "OBJ-R1": "DEF-SQ01-RESONATOR",
    "OBJ-SQUID": "DEF-SQ01-SQUID",
    "OBJ-JJA": "DEF-SQ01-JJ",
    "OBJ-JJB": "DEF-SQ01-JJ",
}

SAMPLE_DRAWINGS = {
    "DWG-SQ01-D-001": "单比特结构总图",
    "DWG-SQ01-D-002": "JJ 工艺剖面",
    "DWG-TEST-D-001": "Rabi 测试时序",
    "DWG-TEST-D-002": "测量原理图",
}

SAMPLE_DELIVERIES = {
    "DLV-SQ01-001": "SQ-01 芯片版图交付",
    "DLV-SQ01-002": "JJ-A 工艺剖面交付",
}

BOM_ITEMS = [
    ("OBJ-QC", "OBJ-QPU"),
    ("OBJ-QC", "OBJ-CRYO"),
    ("OBJ-QC", "OBJ-CONTROL"),
    ("OBJ-QPU", "OBJ-CHIP"),
    ("OBJ-QPU", "OBJ-PACKAGE"),
    ("OBJ-CHIP", "OBJ-Q1"),
    ("OBJ-CHIP", "OBJ-R1"),
    ("OBJ-Q1", "OBJ-SQUID"),
    ("OBJ-SQUID", "OBJ-JJA"),
    ("OBJ-SQUID", "OBJ-JJB"),
    ("OBJ-CRYO", "OBJ-CRYO-IN"),
    ("OBJ-CRYO", "OBJ-CRYO-OUT"),
    ("OBJ-CONTROL", "OBJ-WAVE"),
    ("OBJ-CONTROL", "OBJ-ACQ"),
]

RECIPES = [
    ("RCP-SQ01-RABI", "SQ01-RABI-TIMING", "Rabi 时序配方", "rabi", {"signals": ["CLK", "XY", "Z", "READ IN", "READ OUT"], "time_axis_ns": [0, 50, 2050], "note": "标注来自 DXF 文本，工程参数待确认"}),
    ("RCP-SQ01-T1", "SQ01-T1-TIMING", "T1 时序配方", "t1", {"signals": ["CLK", "XY", "Z", "READ IN", "READ OUT"], "time_axis_ns": [0, 50, 100, 150, 2150], "note": "标注来自 DXF 文本，工程参数待确认"}),
    ("RCP-SQ01-T2STAR", "SQ01-T2STAR-TIMING", "T2* 时序配方", "t2star", {"signals": ["CLK", "XY", "Z", "READ IN", "READ OUT"], "time_axis_ns": [0, 50, 100, 150, 2150], "note": "标注来自 DXF 文本，工程参数待确认"}),
    ("RCP-SQ01-RB", "SQ01-RB-BLOCK", "随机基准测量配方", "randomized_benchmarking", {"note": "序列与 Clifford 参数以图纸和测试规范为准"}),
    ("RCP-SQ01-T2ECHO", "SQ01-T2ECHO-BLOCK", "T2echo 测量配方", "t2echo", {"note": "序列与延迟参数以图纸和测试规范为准"}),
    ("RCP-SQ01-JJ-ROOM", "SQ01-JJ-ROOM-SCH", "JJ 室温电学测量配方", "jj_room_iv", {"note": "偏置与量测流程以原理图为准"}),
    ("RCP-SQ01-JJ-CRYO", "SQ01-JJ-CRYO-SCH", "JJ 低温电学测量配方", "jj_cryo_iv", {"note": "偏置与量测流程以原理图为准"}),
    ("RCP-SQ01-RES-FQ", "SQ01-RES-FQ-SCH", "谐振腔 f_r/Q 测量配方", "resonator_fq", {"note": "频率扫描与拟合方法以原理图为准"}),
]


def _main() -> int:
    import os

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", type=Path, default=WORKSPACE)
    parser.add_argument("--check-only", action="store_true", help="Compare input bytes without opening a database")
    args = parser.parse_args()
    if not args.source_dir.is_dir():
        parser.error("源目录不存在")
    zip_members = _measurement_members(args.source_dir)
    specs = _drawing_specs(zip_members, args.source_dir)
    if args.check_only:
        mismatches = []
        for spec in specs:
            number = spec["number"]
            digest = hashlib.sha256(spec["data"]).hexdigest() if "data" in spec else None
            if digest != DIGESTS[number]:
                mismatches.append(number)
            print(number, digest or "missing", "match" if digest == DIGESTS[number] else "check")
        return int(bool(mismatches))

    url = os.getenv("PLATFORM_V2_DATABASE_URL", DEFAULT_URL)
    data_dir = Path(os.getenv("PLATFORM_V2_DATA_DIR", "data"))
    app = create_v2_app(database_url=url, auto_create=False, data_dir=data_dir)
    client = TestClient(app)

    report: dict[str, Any] = {
        "drawings": {},
        "recipes": 0,
        "requirements": 0,
        "parameters": 0,
        "definitions": 0,
        "bom": 0,
        "missing": [spec.get("missing") for spec in specs if spec.get("missing")],
    }

    existing = client.get(
        "/v1/drawings", params={"project_id": "PRJ-SQ01"}
    ).json()["items"]
    by_number = {item["number"]: item for item in existing}
    uploaded: dict[str, str] = {}

    for spec in specs:
        if "data" not in spec:
            continue
        number = spec["number"]
        drawing = by_number.get(number)
        if drawing is None:
            created = client.post(
                "/v1/drawings",
                json={
                    "project_id": "PRJ-SQ01",
                    "number": number,
                    "title": spec["title"],
                    "kind": spec["kind"],
                    "object_id": spec["object_id"],
                },
            )
            if created.status_code != 201:
                report["drawings"][number] = f"create failed: {created.text[:200]}"
                continue
            drawing = created.json()
            by_number[number] = drawing
        detail = client.get(f"/v1/drawings/{drawing['id']}").json()
        revisions = detail.get("revisions") or []
        sha = hashlib.sha256(spec["data"]).hexdigest()
        match = next(
            (item for item in revisions if item.get("artifact_sha") == sha),
            None,
        )
        if match is not None:
            uploaded[number] = match["id"]
            report["drawings"][number] = "already imported"
            continue
        if drawing.get("current_revision_id") or drawing.get("candidate_revision_id"):
            report["drawings"][number] = "existing revision blocks import"
            continue
        response = client.post(
            f"/v1/drawings/{drawing['id']}/revisions",
            data={
                "source_revision": spec["source_revision"],
                "notes": spec["notes"],
            },
            files={
                "file": (
                    spec["filename"],
                    spec["data"],
                    _media_type(spec["filename"]),
                )
            },
        )
        if response.status_code != 201:
            report["drawings"][number] = f"upload failed: {response.text[:200]}"
            continue
        revision = response.json()
        uploaded[number] = revision["id"]
        report["drawings"][number] = {
            "drawing_id": drawing["id"],
            "revision_id": revision["id"],
            "sha256": revision["artifact_sha"],
            "filename": revision["filename"],
        }

    # Requirements from the metric requirements document (data values pending).
    existing_requirements = {
        item["id"]
        for item in client.get(
            "/v1/requirements", params={"project_id": "PRJ-SQ01"}
        ).json()["items"]
    }
    for spec in REQUIREMENTS:
        if spec["id"] in existing_requirements:
            continue
        created = client.post(
            "/v1/requirements",
            json={
                "id": spec["id"],
                "project_id": "PRJ-SQ01",
                "owner_object_id": spec["owner_object_id"],
                "title": spec["title"],
                "source_ref": spec["source"],
            },
        )
        if created.status_code != 201:
            continue
        revision = client.post(
            f"/v1/requirements/{spec['id']}/revisions",
            json={
                "target_min": spec["target_min"],
                "target_max": spec["target_max"],
                "unit": spec["unit"],
                "condition": {
                    "source": "指标要求 §6",
                    "status": "资料值，需工程确认",
                },
                "acceptance_rule": spec["acceptance"],
                "source_page": "指标要求 §6",
            },
        )
        if revision.status_code == 201:
            report["requirements"] += 1

    # Allocate the existing f01 requirement to Q1 if not already allocated.
    f01 = client.get("/v1/requirements/REQ-SQ01-F01")
    if f01.status_code == 200:
        body = f01.json()
        current = body["requirement"].get("current_revision_id")
        allocated = {item["object_id"] for item in body.get("allocations", [])}
        if current and "OBJ-Q1" not in allocated:
            client.post(
                f"/v1/requirement-revisions/{current}/allocations",
                json={"object_id": "OBJ-Q1", "allocation_type": "target"},
            )

    # Parameter dictionary.
    existing_parameters = {
        item["symbol"]
        for item in client.get(
            "/v1/parameters", params={"project_id": "PRJ-SQ01"}
        ).json()["items"]
    }
    for parameter_id, symbol, name, dimension, unit in PARAMETERS:
        if symbol in existing_parameters:
            continue
        response = client.post(
            "/v1/parameters",
            json={
                "id": parameter_id,
                "project_id": "PRJ-SQ01",
                "symbol": symbol,
                "canonical_name": name,
                "dimension": dimension,
                "canonical_unit": unit,
                "source_ref": "指标要求 §6（资料值，需工程确认）",
                "applicable_condition": {"status": "待工程确认"},
            },
        )
        if response.status_code == 201:
            report["parameters"] += 1

    # Object definition templates and instance links.
    existing_definitions = {
        item["id"]
        for item in client.get(
            "/v1/object-definitions", params={"project_id": "PRJ-SQ01"}
        ).json()["items"]
    }
    for definition_id, name, kind, attributes in DEFINITIONS:
        if definition_id in existing_definitions:
            continue
        response = client.post(
            "/v1/object-definitions",
            json={
                "id": definition_id,
                "project_id": "PRJ-SQ01",
                "name": name,
                "kind": kind,
                "attributes": attributes,
            },
        )
        if response.status_code == 201:
            report["definitions"] += 1

    engine = create_engine(url)
    sessions = sessionmaker(engine, expire_on_commit=False)
    try:
        with sessions() as session:
            for object_id, definition_id in DEFINITION_OBJECTS.items():
                obj = session.get(Object, object_id)
                if obj is not None and obj.definition_id is None:
                    obj.definition_id = definition_id
            for drawing_id, title in SAMPLE_DRAWINGS.items():
                drawing = session.get(Drawing, drawing_id)
                if drawing is None:
                    continue
                if "黄金案例占位" not in drawing.title:
                    drawing.title = f"{title}（黄金案例占位）"
                if drawing.current_revision_id:
                    revision = session.get(
                        DrawingRevision, drawing.current_revision_id
                    )
                    if revision is not None and "占位" not in (revision.notes or ""):
                        revision.notes = (
                            (revision.notes + "；") if revision.notes else ""
                        ) + "黄金案例占位文件；无实际源文件"
            for delivery_id, name in SAMPLE_DELIVERIES.items():
                delivery = session.get(DesignDelivery, delivery_id)
                if delivery is not None and "黄金案例占位" not in delivery.name:
                    delivery.name = f"{name}（黄金案例占位）"
            session.commit()
    finally:
        engine.dispose()

    # BOM from the object tree.
    existing_bom = {
        (item["parent_object_id"], item["child_object_id"])
        for item in client.get(
            "/v1/bom-items", params={"configuration_id": "CFG-SQ01-DESIGN"}
        ).json()["items"]
    }
    for parent_id, child_id in BOM_ITEMS:
        if (parent_id, child_id) in existing_bom:
            continue
        response = client.post(
            "/v1/bom-items",
            json={
                "configuration_id": "CFG-SQ01-DESIGN",
                "parent_object_id": parent_id,
                "child_object_id": child_id,
                "quantity": 1,
                "unit": "ea",
            },
        )
        if response.status_code == 201:
            report["bom"] += 1

    # Register the 001T measurement package as a multi-file design delivery.
    delivery_id = "DLV-SQ01-001T-MEAS"
    deliveries = client.get(
        "/v1/design-deliveries", params={"project_id": "PRJ-SQ01"}
    ).json()["items"]
    if not zip_members:
        report["delivery"] = "no measurement package"
    elif not any(item["id"] == delivery_id for item in deliveries):
        created_delivery = client.post(
            "/v1/design-deliveries",
            json={
                "id": delivery_id,
                "project_id": "PRJ-SQ01",
                "object_id": "OBJ-JJA",
                "name": "001T 约瑟夫森结/谐振腔测量图包",
            },
        )
        if created_delivery.status_code == 201:
            package_names = [
                name
                for name in zip_members
                if name.endswith(".dwg")
                and (
                    name.startswith("01")
                    or name.startswith("02")
                    or name.startswith("04")
                )
            ]
            files = [
                (
                    "files",
                    (name, zip_members[name], "application/acad"),
                )
                for name in sorted(package_names)
            ]
            uploaded_delivery = client.post(
                f"/v1/design-deliveries/{delivery_id}/revisions",
                data={
                    "external_revision": "001T-A",
                    "units": "mm",
                    "topcell": "",
                    "layer_table": "{}",
                    "port_list": "{}",
                    "diff_note": "工作区 001T 测量图包导入；DWG 解析需授权 CAD。",
                },
                files=files,
            )
            report["delivery"] = (
                "created"
                if uploaded_delivery.status_code == 201
                else f"upload failed: {uploaded_delivery.text[:200]}"
            )
        else:
            report["delivery"] = f"create failed: {created_delivery.text[:200]}"
    else:
        report["delivery"] = "already imported"

    # Test recipes linked to the real drawing revisions.
    existing_recipes = {
        item["name"]
        for item in client.get(
            "/v1/test-recipes", params={"project_id": "PRJ-SQ01"}
        ).json()["items"]
    }
    for recipe_id, drawing_number, name, kind, content in RECIPES:
        if name in existing_recipes:
            continue
        revision_id = uploaded.get(drawing_number)
        if not revision_id:
            # Fall back to the current/candidate revision if already imported.
            drawing = client.get(
                "/v1/drawings", params={"project_id": "PRJ-SQ01"}
            ).json()["items"]
            found = next(
                (item for item in drawing if item["number"] == drawing_number),
                None,
            )
            if found is None:
                continue
            detail = client.get(
                f"/v1/drawings/{found['id']}"
            ).json()
            revisions = detail.get("revisions") or []
            if not revisions:
                continue
            revision_id = revisions[-1]["id"]
        if "RES-FQ" in drawing_number:
            recipe_object = "OBJ-R1"
        elif "JJ-" in drawing_number:
            recipe_object = "OBJ-JJA"
        else:
            recipe_object = "OBJ-WAVE"
        response = client.post(
            "/v1/test-recipes",
            json={
                "id": recipe_id,
                "project_id": "PRJ-SQ01",
                "object_id": recipe_object,
                "name": name,
                "kind": kind,
                "content": content,
                "drawing_revision_id": revision_id,
            },
        )
        if response.status_code == 201:
            report["recipes"] += 1

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
