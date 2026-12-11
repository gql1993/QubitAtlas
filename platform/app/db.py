"""Database lifetime and seed engineering data."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from .models import Base, Drawing, ModelDelivery, ObjectNode, PortConnection


OBJECTS = [
    ("qc", None, 0, "整机", "超导量子计算机 QC-01", "架构示意", "整机配置与验证证据根对象"),
    ("qpu", "qc", 1, "分系统", "量子处理分系统 QPU", "参考支路", "芯片、封装与片上端口"),
    ("cryo", "qc", 1, "分系统", "低温与磁屏蔽", "架构占位", "温区、低温信号链与磁环境"),
    ("control", "qc", 1, "分系统", "微波测控与读出", "测试链参考", "驱动、偏置、读出与采集"),
    ("software", "qc", 1, "分系统", "经典计算与软件", "架构占位", "实验编排与校准分析"),
    ("rack", "qc", 1, "分系统", "机柜、供电与互联", "架构占位", "供电、网络和室温布线"),
    ("chip", "qpu", 2, "模块", "SQ-01 单比特芯片", "资料待核验", "芯片设计由外部专用工具交付"),
    ("package", "qpu", 2, "模块", "封装与芯片互联", "架构占位", "片上焊盘与封装引出"),
    ("cryo_in", "cryo", 2, "模块", "低温输入链", "测试链参考", "衰减、滤波、传输"),
    ("cryo_out", "cryo", 2, "模块", "低温读出输出链", "测试链参考", "隔离与放大"),
    ("wave", "control", 2, "模块", "波形与频率控制", "测试链参考", "XY、Z 与本振信号"),
    ("acq", "control", 2, "模块", "采集与解调", "测试链参考", "读出数字化"),
    ("q1", "chip", 3, "器件", "Q1 可调量子比特", "参考器件", "SQUID 与电容形成可调单比特"),
    ("r1", "chip", 3, "器件", "R1 读出谐振腔", "参考器件", "与 Q1 耦合"),
    ("atten", "cryo_in", 3, "器件", "低温衰减器", "测试链参考", "损耗与热噪声输入"),
    ("hemt", "cryo_out", 3, "器件", "低温放大器", "测试链参考", "读出前级增益和噪声"),
    ("squid", "q1", 4, "组件", "双结 SQUID", "待标定", "磁通可调有效 Josephson 能量"),
    ("cq", "q1", 4, "组件", "并联电容岛", "资料待映射", "主要电容结构"),
    ("cpw", "r1", 4, "组件", "CPW 谐振段", "资料待映射", "谐振与传输结构"),
    ("jja", "squid", 5, "元件", "JJ-A 约瑟夫森结", "待标定", "几何与 Ic/Rn/Cj 需关联样品"),
    ("jjb", "squid", 5, "元件", "JJ-B 约瑟夫森结", "待标定", "与 JJ-A 形成双结环路"),
    ("loop", "squid", 5, "元件", "SQUID 环路金属线", "资料待映射", "环路寄生电感"),
]

CONNECTIONS = [
    ("XY-01", "wave", "cryo_in", "WAVE.XY_OUT", "CIN.XY_ROOM_IN", "微波", "待工程核验"),
    ("XY-02", "cryo_in", "package", "CIN.XY_COLD_OUT", "PKG.XY_EXT", "微波", "待工程核验"),
    ("XY-03", "package", "chip", "PKG.XY_CHIP", "CHIP.XY_IN", "微波", "待工程核验"),
    ("READ-01", "chip", "package", "CHIP.READ_OUT", "PKG.READ_CHIP", "微波", "待工程核验"),
    ("READ-02", "package", "cryo_out", "PKG.READ_EXT", "COUT.READ_IN", "微波", "待工程核验"),
    ("READ-03", "cryo_out", "acq", "COUT.READ_ROOM_OUT", "ACQ.READ_IN", "微波", "待工程核验"),
]

DELIVERIES = [
    ("DEL-01", "jja", "squid", "Ic [A]、Rn [Ω]", "SQUID 结参数", "样品、测次、温度、误差", "待标定"),
    ("DEL-02", "squid", "q1", "EJ_eff(Φ)", "Q1 哈密顿量", "磁通点、单位与模型版本", "模型待建"),
    ("DEL-03", "q1", "chip", "f01 [GHz]、非谐性", "芯片单比特指标", "外部设计、需求、测次版本", "结果待求解"),
    ("DEL-04", "chip", "qpu", "芯片等效模型和端口合同", "QPU 集成", "封装/热/微波接口", "集成待建"),
    ("DEL-05", "qpu", "qc", "QPU 能力与证据", "整机验收追踪", "整机配置和验收范围", "验收待建"),
]

SEED_DRAWINGS = [
    ("SQ01-D-001", "SQ01-D-001", "单比特结构总图", "chip_layout", "chip", "Part04 芯片版图 DWG（原始素材 ZIP 内）"),
    ("SQ01-D-002", "SQ01-D-002", "JJ 工艺剖面", "junction_process", "jja", "Part04 结剖面 DWG（原始素材 ZIP 内）"),
    ("TEST-D-001", "TEST-D-001", "Rabi 测试时序", "test_timing", "wave", "rabi_timing.dxf；单位待确认"),
    ("TEST-D-002", "TEST-D-002", "测量原理图", "measurement_diagram", "control", "原理图6.dwg"),
]

TOOL_ROUTES = {
    "chip_layout": "外部专用芯片设计工具",
    "junction_process": "外部工艺 CAD 工具",
    "test_timing": "测控图纸工具",
    "measurement_diagram": "测控图纸工具",
    "package": "专业 CAD 工具",
    "control": "测控图纸工具",
    "facility": "设施专业 CAD/BIM 工具",
    "other": "外部专业绘图工具",
}


def route_for_kind(kind: str) -> str:
    return TOOL_ROUTES[kind]


def make_session_factory(data_dir: Path) -> sessionmaker[Session]:
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "platform.sqlite3"
    engine = create_engine(
        "sqlite:///" + db_path.as_posix(),
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    with sessions.begin() as session:
        if session.scalar(select(ObjectNode.id).limit(1)) is None:
            for node in OBJECTS:
                session.add(
                    ObjectNode(
                        id=node[0], parent_id=node[1], level=node[2],
                        kind=node[3], name=node[4], status=node[5], summary=node[6],
                    )
                )
            session.flush()
            for row in CONNECTIONS:
                session.add(
                    PortConnection(
                        id=row[0], from_object_id=row[1], to_object_id=row[2],
                        from_port=row[3], to_port=row[4], medium=row[5], status=row[6],
                    )
                )
            for row in DELIVERIES:
                session.add(
                    ModelDelivery(
                        id=row[0], from_object_id=row[1], to_object_id=row[2],
                        output=row[3], input=row[4], condition=row[5], status=row[6],
                    )
                )
            for row in SEED_DRAWINGS:
                session.add(
                    Drawing(
                        id=row[0], number=row[1], title=row[2], kind=row[3],
                        object_id=row[4], source_hint=row[5],
                        status="source_unverified", tool_route=route_for_kind(row[3]),
                    )
                )
    return sessions
