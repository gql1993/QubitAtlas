# 详细设计 04｜四个黄金变更案例

**上游依据：** 《系统架构设计 V0.2》第 8 章、验收要求第 4 条  
**配套文件：** [fixtures/sq01-golden-cases.json](fixtures/sq01-golden-cases.json)、[schema.sql](schema.sql)

## 1. 目的

四个案例用于验证变更影响分析是否满足：

- 按实际依赖边传播，不因对象在同一分支就全部重算；
- 输出“需重算、需复核、仍有效”三类结论；
- 每条结论带因果路径；
- 直接依赖项不漏报；
- 结果可回归、可评审。

四个案例分别对应：

| 编号 | 变更 | 验收要求 |
|---|---|---|
| G1 | JJ-A 实测 Ic 更新 | 结参数变化 |
| G2 | JJ-A 外部几何修订 | 外部芯片设计交付变化 |
| G3 | 验收目标区间调整 | 验收目标变化 |
| G4 | 测试时序图修订 | 测试时序变化 |

## 2. 公共基线数据

### 2.1 对象树

```text
OBJ-QC (L0 整机 QC-01)
├── OBJ-QPU (L1 量子处理分系统)
│   ├── OBJ-CHIP (L2 SQ-01 芯片)
│   │   ├── OBJ-Q1 (L3 Q1 可调量子比特)
│   │   │   └── OBJ-SQUID (L4 双结 SQUID)
│   │   │       ├── OBJ-JJA (L5 JJ-A)
│   │   │       └── OBJ-JJB (L5 JJ-B)
│   │   └── OBJ-R1 (L3 R1 读出谐振腔)
│   └── OBJ-PACKAGE (L2 封装与芯片互联)
├── OBJ-CRYO (L1 低温与磁屏蔽)
│   ├── OBJ-CRYO-IN (L2 低温输入链)
│   └── OBJ-CRYO-OUT (L2 低温读出输出链)
└── OBJ-CONTROL (L1 微波测控与读出)
    ├── OBJ-WAVE (L2 波形与频率控制)
    └── OBJ-ACQ (L2 采集与解调)
```

### 2.2 模型交付链

```text
MC-JJA-IC（JJ-A Ic/Rn/Cj）
  → MC-SQUID-EJ（SQUID EJ_eff）
  → MC-Q1-F01（Q1 f01/非谐性）
  → MC-CHIP-IND（芯片指标）
  → MC-QPU-CAP（QPU 能力）
  → MC-QC-BUDGET（整机预算）
```

交付边：

| ID | 源合同修订 | 目标合同修订 | 字段范围 |
|---|---|---|---|
| `DE-JJA-SQUID` | `MCREV-JJA-IC-0001` | `MCREV-SQUID-EJ-0001` | Ic、Rn |
| `DE-SQUID-Q1` | `MCREV-SQUID-EJ-0001` | `MCREV-Q1-F01-0001` | EJ_eff |
| `DE-Q1-CHIP` | `MCREV-Q1-F01-0001` | `MCREV-CHIP-IND-0001` | f01、anharmonicity |
| `DE-CHIP-QPU` | `MCREV-CHIP-IND-0001` | `MCREV-QPU-CAP-0001` | indicators |
| `DE-QPU-QC` | `MCREV-QPU-CAP-0001` | `MCREV-QC-BUDGET-0001` | capability |

### 2.3 影响依赖边

| ID | 源 | 目标 | 类型 | 字段范围 |
|---|---|---|---|---|
| `DEP-IC-01` | `OBJ-JJA` | `MC-JJA-IC` | model_delivery | Ic |
| `DEP-IC-02` | `MC-JJA-IC` | `MC-SQUID-EJ` | model_delivery | Ic、Rn |
| `DEP-IC-03` | `MC-SQUID-EJ` | `MC-Q1-F01` | model_delivery | EJ_eff |
| `DEP-IC-04` | `MC-Q1-F01` | `MC-CHIP-IND` | model_delivery | f01、anharmonicity |
| `DEP-IC-05` | `MC-CHIP-IND` | `MC-QPU-CAP` | model_delivery | indicators |
| `DEP-IC-06` | `MC-CHIP-IND` | `REQ-SQ01-F01` | requirement_allocation | indicator_conclusion |
| `DEP-IC-07` | `MC-Q1-F01` | `MEA-SQ01-001` | simulation_dependency | comparison |
| `DEP-IC-08` | `MC-SQUID-EJ` | `SIM-SQUID-001` | simulation_dependency | EJ_eff |
| `DEP-IC-09` | `MC-Q1-F01` | `SIM-Q1-001` | simulation_dependency | f01 |
| `DEP-IC-10` | `MC-JJA-IC` | `SIM-JJA-001` | simulation_dependency | geometry |
| `DEP-IC-11` | `MC-JJA-IC` | `MEA-JJA-001` | simulation_dependency | comparison |
| `DEP-GEO-01` | `DLV-SQ01-002` | `MC-JJA-IC` | model_delivery | geometry |
| `DEP-GEO-02` | `DLV-SQ01-002` | `DWG-SQ01-D-002` | drawing_basis | geometry |
| `DEP-GEO-03` | `DLV-SQ01-002` | `SIM-JJA-001` | simulation_dependency | geometry |
| `DEP-REQ-01` | `REQ-SQ01-F01` | `MC-CHIP-IND` | requirement_allocation | target_f01 |
| `DEP-REQ-02` | `REQ-SQ01-F01` | `DWG-TEST-D-002` | drawing_basis | target_annotation |
| `DEP-TIME-01` | `DWG-TEST-D-001` | `RCP-RABI-001` | drawing_basis | timing |
| `DEP-TIME-02` | `RCP-RABI-001` | `SIM-RABI-001` | simulation_dependency | pulse_sequence |
| `DEP-TIME-04` | `DWG-TEST-D-001` | `RCP-T1-001` | drawing_basis | timing |
| `DEP-TIME-05` | `RCP-T1-001` | `SIM-T1-001` | simulation_dependency | sequence |

### 2.4 端口与连接

| 连接 | 从 | 到 | 说明 |
|---|---|---|---|
| `CONN-XY-01` | `PORT-WAVE-XY-OUT` | `PORT-CIN-XY-ROOM-IN` | 室温 XY 源 → 低温输入 |
| `CONN-XY-02` | `PORT-CIN-XY-COLD-OUT` | `PORT-PKG-XY-EXT` | 低温链 → 封装 |
| `CONN-XY-03` | `PORT-PKG-XY-CHIP` | `PORT-CHIP-XY-IN` | 封装 → 芯片 |
| `CONN-READ-01` | `PORT-CHIP-READ-OUT` | `PORT-PKG-READ-CHIP` | 芯片 → 封装 |
| `CONN-READ-02` | `PORT-PKG-READ-EXT` | `PORT-COUT-READ-IN` | 封装 → 低温读出 |
| `CONN-READ-03` | `PORT-COUT-READ-ROOM-OUT` | `PORT-ACQ-READ-IN` | 低温读出 → 采集 |

内部传递：`XFER-CIN-01`，`PORT-CIN-XY-ROOM-IN` → `PORT-CIN-XY-COLD-OUT`，衰减 60 dB ± 1.5 dB。

### 2.5 图纸、交付与运行

| 实体 | ID | 说明 |
|---|---|---|
| 图纸 | `DWG-SQ01-D-001` | 芯片版图；当前 `REV-SQ01-D-001-A` |
| 图纸 | `DWG-SQ01-D-002` | JJ 工艺剖面；当前 `REV-SQ01-D-002-A` |
| 图纸 | `DWG-TEST-D-001` | Rabi 测试时序；当前 `REV-TEST-D-001-A` |
| 图纸 | `DWG-TEST-D-002` | 测量原理图；当前 `REV-TEST-D-002-A` |
| 设计交付 | `DLV-SQ01-001` | 芯片版图/GDS；当前 `DREV-SQ01-001-A` |
| 设计交付 | `DLV-SQ01-002` | JJ 工艺剖面；当前 `DREV-SQ01-002-A` |
| 配方 | `RCP-RABI-001` | Rabi 时序配方；当前 `RCPREV-RABI-0001` |
| 配方 | `RCP-T1-001` | T1 时序配方；当前 `RCPREV-T1-0001` |
| 仿真 | `SIM-JJA-001` | JJ 参数提取 |
| 仿真 | `SIM-SQUID-001` | SQUID EJ_eff |
| 仿真 | `SIM-Q1-001` | Q1 能谱 |
| 仿真 | `SIM-RABI-001` | Rabi 动力学 |
| 仿真 | `SIM-T1-001` | T1 动力学 |
| 测次 | `MEA-JJA-001` | JJ-A Ic 实测 |
| 测次 | `MEA-SQ01-001` | Q1 能谱实测 |
| 测次 | `MEA-RABI-001` | Rabi 实测 |
| 需求 | `REQ-SQ01-F01` | 单比特频率 4–6 GHz；当前 `RREV-SQ01-F01-0001` |
| 基线 | `BL-SQ01-DESIGN-001` | 设计态输入基线，已冻结 |

## 3. 案例 G1：JJ-A 实测 Ic 更新

### 3.1 变更输入

```json
{
  "change_id": "CHG-IC-001",
  "change_type": "parameter",
  "entity_type": "object",
  "entity_id": "OBJ-JJA",
  "base_revision_id": "OREV-JJA-0001",
  "scope": "Ic",
  "reason": "JJ-A 实测临界电流更新，用于校准 SQUID 模型",
  "field_diff": {
    "Ic": {"old": 12.5e-6, "new": 11.8e-6, "unit": "A"}
  }
}
```

### 3.2 期望影响清单

| 目标 | 分类 | 因果路径 | 原因 |
|---|---|---|---|
| `MC-JJA-IC` | review | `OBJ-JJA.Ic → MC-JJA-IC` | 结参数合同需更新 |
| `MC-SQUID-EJ` | recompute | `OBJ-JJA.Ic → MC-JJA-IC → MC-SQUID-EJ` | EJ_eff 随 Ic 变化 |
| `MC-Q1-F01` | recompute | `... → MC-Q1-F01` | f01 随 EJ_eff 变化 |
| `SIM-SQUID-001` | recompute | `... → MC-SQUID-EJ → SIM-SQUID-001` | EJ_eff 运行需重算 |
| `SIM-Q1-001` | recompute | `... → MC-Q1-F01 → SIM-Q1-001` | f01 运行需重算 |
| `MC-CHIP-IND` | review | `... → MC-CHIP-IND` | 芯片指标结论需复核 |
| `REQ-SQ01-F01` | review | `... → MC-CHIP-IND → REQ-SQ01-F01` | 频率目标结论需复核，但目标区间未变 |
| `MEA-SQ01-001` | review | `... → MC-Q1-F01 → MEA-SQ01-001` | 预测变化，历史对照需复核 |
| `MEA-JJA-001` | review | `OBJ-JJA.Ic → MC-JJA-IC → MEA-JJA-001` | Ic 实测对照需复核 |
| `DWG-SQ01-D-001` | valid | — | 外部 GDS 和 PDF 几何未改变 |
| `DWG-SQ01-D-002` | valid | — | 工艺剖面几何未改变 |
| `DWG-TEST-D-002` | valid | — | 目标标注未改变 |

### 3.3 断言

1. 必须包含 `SIM-SQUID-001`、`SIM-Q1-001` 两条 `recompute`。
2. 必须包含 `MC-JJA-IC`、`MC-CHIP-IND`、`REQ-SQ01-F01`、`MEA-SQ01-001` 四条 `review`。
3. 不得把 `DWG-SQ01-D-001`、`DWG-SQ01-D-002` 标为 `recompute` 或 `review`。
4. `DEP-IC-01` 到 `DEP-IC-09` 以及 `DEP-IC-11` 必须全部出现在因果路径或直接依赖中，不得漏报。
5. `SIM-JJA-001` 作为参数提取运行，若其输入未变，可标 `valid`；若参数值写入运行快照，则标 `review`，由测试数据固定。

## 4. 案例 G2：JJ-A 外部几何修订

### 4.1 变更输入

```json
{
  "change_id": "CHG-GEO-001",
  "change_type": "design_delivery",
  "entity_type": "design_delivery",
  "entity_id": "DLV-SQ01-002",
  "base_revision_id": "DREV-SQ01-002-A",
  "scope": "geometry",
  "reason": "JJ 结面积与引线几何修订，外部工具回传 Rev B",
  "field_diff": {
    "geometry": {"old": "rev A", "new": "rev B"}
  }
}
```

### 4.2 期望影响清单

| 目标 | 分类 | 因果路径 | 原因 |
|---|---|---|---|
| `DLV-SQ01-002` | review | `DLV-SQ01-002.geometry` | 新交付需按单位/层/端口核验 |
| `MC-JJA-IC` | recompute | `DLV-SQ01-002 → MC-JJA-IC` | 几何变化改变结参数 |
| `MC-SQUID-EJ` | recompute | `... → MC-SQUID-EJ` | EJ_eff 随结参数变化 |
| `MC-Q1-F01` | recompute | `... → MC-Q1-F01` | f01 随 EJ_eff 变化 |
| `SIM-JJA-001` | recompute | `DLV-SQ01-002 → SIM-JJA-001` | 几何交付直接使结参数提取失效 |
| `SIM-SQUID-001` | recompute | `... → MC-SQUID-EJ → SIM-SQUID-001` | EJ_eff 变化 |
| `SIM-Q1-001` | recompute | `... → MC-Q1-F01 → SIM-Q1-001` | f01 变化 |
| `DWG-SQ01-D-002` | review | `DLV-SQ01-002 → DWG-SQ01-D-002` | 工艺剖面 PDF 需重出 |
| `MEA-JJA-001` | review | `DLV-SQ01-002 → MC-JJA-IC → MEA-JJA-001` | 实测对照基线需复核 |
| `REQ-SQ01-F01` | review | `... → MC-CHIP-IND → REQ-SQ01-F01` | 指标结论需复核 |
| `DWG-SQ01-D-001` | valid | — | 芯片版图交付未变 |
| 低温结构图 | valid | — | 无依赖 |

### 4.3 断言

1. 新交付修订必须进入 `review`，不得直接 `verified`。
2. `SIM-JJA-001`、`SIM-SQUID-001`、`SIM-Q1-001` 必须 `recompute`。
3. `DWG-SQ01-D-002` 必须 `review`；`DWG-SQ01-D-001` 必须 `valid`。
4. `DEP-GEO-01`、`DEP-GEO-02`、`DEP-GEO-03` 必须出现。
5. 不得传播到低温/测控结构图。

## 5. 案例 G3：验收目标区间调整

### 5.1 变更输入

```json
{
  "change_id": "CHG-REQ-001",
  "change_type": "requirement",
  "entity_type": "requirement",
  "entity_id": "REQ-SQ01-F01",
  "base_revision_id": "RREV-SQ01-F01-0001",
  "scope": "target_range",
  "reason": "单比特频率验收目标调整为 4.5–6.5 GHz",
  "field_diff": {
    "target_min": {"old": 4.0, "new": 4.5, "unit": "GHz"},
    "target_max": {"old": 6.0, "new": 6.5, "unit": "GHz"}
  }
}
```

### 5.2 期望影响清单

| 目标 | 分类 | 因果路径 | 原因 |
|---|---|---|---|
| `REQ-SQ01-F01` | review | `REQ-SQ01-F01.target_range` | 需求新修订需核验 |
| `MC-CHIP-IND` | review | `REQ-SQ01-F01 → MC-CHIP-IND` | 指标判定目标变化 |
| `DWG-TEST-D-002` | review | `REQ-SQ01-F01 → DWG-TEST-D-002` | 图纸中的目标标注需更新 |
| `SIM-SQUID-001` | valid | — | 物理输入未变 |
| `SIM-Q1-001` | valid | — | 物理输入未变 |
| `DWG-SQ01-D-001` | valid | — | 物理几何未变 |
| `DWG-TEST-D-001` | valid | — | 时序未变 |

### 5.3 断言

1. 不得因目标变化触发全量仿真重算。
2. `SIM-SQUID-001`、`SIM-Q1-001` 必须 `valid`。
3. `MC-CHIP-IND` 必须 `review`。
4. `DWG-TEST-D-002` 必须 `review`；若图纸中没有目标标注，则改为 `valid`，由测试数据固定。
5. `DEP-REQ-01`、`DEP-REQ-02` 必须出现。

## 6. 案例 G4：测试时序图修订

### 6.1 变更输入

```json
{
  "change_id": "CHG-TIMING-001",
  "change_type": "test_timing",
  "entity_type": "drawing",
  "entity_id": "DWG-TEST-D-001",
  "base_revision_id": "REV-TEST-D-001-A",
  "scope": "timing",
  "reason": "读出窗口从 200 ns 调整为 300 ns",
  "field_diff": {
    "timing": {"old": "readout_window=200ns", "new": "readout_window=300ns"}
  }
}
```

### 6.2 期望影响清单

| 目标 | 分类 | 因果路径 | 原因 |
|---|---|---|---|
| `DWG-TEST-D-001` | review | `DWG-TEST-D-001.timing` | 新图纸修订需核验 |
| `RCP-RABI-001` | review | `DWG-TEST-D-001 → RCP-RABI-001` | Rabi 配方需更新 |
| `RCP-T1-001` | review | `DWG-TEST-D-001 → RCP-T1-001` | T1 配方需复核 |
| `SIM-RABI-001` | recompute | `... → RCP-RABI-001 → SIM-RABI-001` | 脉冲时序变化 |
| `SIM-T1-001` | review | `... → RCP-T1-001 → SIM-T1-001` | 时序可能影响 T1 拟合 |
| `DWG-SQ01-D-001` | valid | — | 芯片版图未变 |
| `MC-JJA-IC` | valid | — | JJ 几何/参数未变 |
| `DLV-SQ01-002` | valid | — | 外部设计交付未变 |

### 6.3 断言

1. `DWG-TEST-D-001` 必须 `review`，新修订未核验前不得发布。
2. `SIM-RABI-001` 必须 `recompute`。
3. `SIM-T1-001` 必须 `review`。
4. `DWG-SQ01-D-001`、`MC-JJA-IC`、`DLV-SQ01-002` 必须 `valid`。
5. `DEP-TIME-01`、`DEP-TIME-02`、`DEP-TIME-04`、`DEP-TIME-05` 必须出现。

## 7. 测试实现建议

### 7.1 夹具

- 用 `tests/fixtures/golden.py` 通过 API 创建公共基线：对象、端口、合同、交付边、依赖边、图纸、运行、测次。
- 每个案例使用独立数据库（`tmp_path`），避免状态串扰。
- 固定 `input_sha256`、运行 ID、图纸修订 ID，便于断言。

### 7.2 pytest 结构

```python
@pytest.mark.parametrize("case", load_cases())
def test_golden_impact(client, seeded_sq01, case):
    change = client.post("/v1/change-requests", json=case["change"]).json()
    assessment = client.post(
        f"/v1/change-requests/{change['id']}/impact"
    ).json()
    actual = {(i["target_type"], i["target_id"]): i for i in assessment["items"]}
    for expected in case["expected"]:
        item = actual[(expected["target_type"], expected["target_id"])]
        assert item["classification"] == expected["classification"]
        assert expected["path_prefix"] == item["causal_path"][:len(expected["path_prefix"])]
    for forbidden in case["forbidden"]:
        assert (forbidden["target_type"], forbidden["target_id"]) not in actual or \
               actual[(forbidden["target_type"], forbidden["target_id"])]["classification"] == "valid"
```

### 7.3 直接依赖覆盖

```python
def test_direct_dependencies_not_missed(seeded_sq01):
    direct = get_direct_dependencies("OBJ-JJA", "Ic")
    assessment = calculate_impact("CHG-IC-001")
    reported = {item["target_id"] for item in assessment["items"]}
    assert set(direct) <= reported
```

### 7.4 回归与演示

- 四个案例作为 CI 必须通过的回归集。
- 演示时可用 `fixtures/sq01-golden-cases.json` 初始化，避免手工造数。
- 每个影响项展示因果路径和工程师确认按钮。

## 8. 验收标准

| 编号 | 标准 | 证据 |
|---|---|---|
| G-01 | 四个案例的期望清单全部通过 | CI 测试报告 |
| G-02 | 直接依赖项零漏报 | 依赖覆盖测试 |
| G-03 | 每条影响项有因果路径 | API 响应 |
| G-04 | `valid` 项不被误判为重算 | 断言 |
| G-05 | 影响确认写入审计 | 审计事件 |
| G-06 | 发布前来源链完整 | 覆盖率报告 |

## 9. 开放问题

1. `SIM-JJA-001` 在 G1 中是 `review` 还是 `valid`，取决于参数提取运行是否把 Ic 作为输入快照；需在测试数据中固定。
2. `DWG-TEST-D-002` 是否真的包含目标标注；若没有，G3 应改为 `valid`。
3. 外部几何修订是否同时影响芯片版图 PDF（`DWG-SQ01-D-001`）；取决于交付包边界，需芯片设计方确认。
4. 测次 `MEA-SQ01-001` 的复核是否应区分“预测变化”和“验收结论变化”；首版统一标 `review`。
5. 影响项是否需要区分“直接”和“间接”，首版用因果路径长度表达。

---

**文档结束**
