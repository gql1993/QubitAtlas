# 详细设计 01｜数据模型

**上游依据：** 《系统架构设计 V0.2》第 5、8、9 章  
**配套文件：** [schema.sql](schema.sql)（DDL 唯一源）、[03-migrations.md](03-migrations.md)

## 1. 范围与约定

### 1.1 范围

本设计覆盖首版 P0 所需的：

- 六级工程对象、对象修订、配置与 BOM；
- 需求、分配与验收目标；
- 端口、端口修订、跨对象连接、模块内部传递；
- 模型合同与模型交付链；
- 参数字典与量纲裁决；
- 外部设计交付 D；
- 图纸 S、变更单、核验记录；
- 输入基线、发布清单、PDF 发布 P；
- 工具、作业、仿真运行 M、基准算例；
- 样品、测次 T、拟合与标定；
- 文件、来源链、依赖边与影响评估；
- 审计与事务外盒事件。

### 1.2 命名与类型约定

| 约定 | 规则 |
|---|---|
| 表名 | 小写复数，`snake_case`，例如 `object_revisions` |
| 主键 | 统一列名 `id`，`varchar(80)` |
| 外键 | `<被引用实体>_id`，例如 `object_id`、`revision_id` |
| 时间 | `timestamptz`，UTC，默认 `now()` |
| 物理量 | `double precision`，单位单独列 |
| 结构化扩展 | `jsonb`，写入前由 Pydantic 校验 |
| 状态 | 小写 ASCII，`CHECK` 约束兜底 |
| 布尔 | `boolean`，默认 `false` |
| 摘要 | `char(64)`，小写十六进制 SHA-256 |

### 1.3 ID 前缀

| 实体 | 前缀 | 示例 |
|---|---|---|
| 项目 | `PRJ-` | `PRJ-SQ01` |
| 配置 | `CFG-` | `CFG-SQ01-DESIGN` |
| 用户 | `USR-` | `USR-0001` |
| 对象 | `OBJ-` | `OBJ-JJA` |
| 对象修订 | `OREV-` | `OREV-0001` |
| 需求 | `REQ-` | `REQ-SQ01-F01` |
| 需求修订 | `RREV-` | `RREV-0001` |
| 端口 | `PORT-` | `PORT-WAVE-XY-OUT` |
| 端口修订 | `PREV-` | `PREV-0001` |
| 连接 | `CONN-` | `CONN-XY-01` |
| 内部传递 | `XFER-` | `XFER-CIN-01` |
| 模型合同 | `MC-` | `MC-JJA-IC` |
| 合同修订 | `MCREV-` | `MCREV-0001` |
| 交付边 | `DE-` | `DE-JJA-SQUID` |
| 设计交付 | `DLV-` | `DLV-SQ01-001` |
| 交付修订 | `DREV-` | `DREV-0001` |
| 图纸 | `DWG-` | `DWG-SQ01-D-001` |
| 图纸修订 | `REV-` | `REV-0001` |
| 变更单 | `CHG-` | `CHG-IC-001` |
| 核验记录 | `RVW-` | `RVW-0001` |
| 基线 | `BL-` | `BL-0001` |
| 发布 | `REL-` | `REL-0001` |
| 发布清单 | `MAN-` | `MAN-0001` |
| 工具 | `TOOL-` | `TOOL-CAD-001` |
| 作业 | `JOB-` | `JOB-0001` |
| 仿真运行 | `SIM-` | `SIM-0001` |
| 基准案例 | `BMK-` | `BMK-001` |
| 样品 | `SMP-` | `SMP-SQ01-A01` |
| 测次 | `MEA-` | `MEA-0001` |
| 拟合 | `FIT-` | `FIT-0001` |
| 标定 | `CAL-` | `CAL-0001` |
| 依赖边 | `DEP-` | `DEP-0001` |
| 影响评估 | `IMP-` | `IMP-0001` |
| 影响项 | `IMPI-` | `IMPI-0001` |
| 审计事件 | `EVT-` | `EVT-0001` |

## 2. 实体总览

### 2.1 领域分组

| 领域 | 表 |
|---|---|
| 身份与治理 | `principals`、`roles`、`role_assignments`、`audit_events`、`outbox_events` |
| 项目与配置 | `projects`、`configurations` |
| 工程结构 | `object_definitions`、`objects`、`object_revisions`、`bom_items` |
| 需求 | `requirements`、`requirement_revisions`、`requirement_allocations` |
| 接口 | `ports`、`port_revisions`、`connections`、`internal_transfers` |
| 模型合同 | `model_contracts`、`model_contract_revisions`、`delivery_edges` |
| 参数 | `parameter_dictionary`、`parameter_values` |
| 设计交付 | `design_deliveries`、`design_delivery_revisions`、`delivery_files` |
| 图纸与变更 | `drawings`、`drawing_revisions`、`change_requests` |
| 测试配方 | `test_recipes`、`test_recipe_revisions` |
| 核验 | `review_records`、`check_items` |
| 基线与发布 | `input_baselines`、`baseline_items`、`drawing_releases`、`release_manifests`、`release_items` |
| 工具与作业 | `tool_manifests`、`jobs` |
| 仿真与基准 | `simulation_runs`、`run_input_snapshots`、`run_outputs`、`benchmark_cases`、`benchmark_results` |
| 样品与测次 | `samples`、`measurement_runs`、`measurement_conditions`、`fit_results`、`calibration_records` |
| 文件与来源链 | `artifacts`、`artifact_links`、`provenance_edges` |
| 依赖与影响 | `dependency_edges`、`impact_assessments`、`impact_items` |

### 2.2 关系概览

```mermaid
flowchart LR
  PRJ["项目"] --> CFG["配置"]
  PRJ --> OBJ["工程对象"]
  OBJ --> OREV["对象修订"]
  OBJ --> PORT["端口"]
  PORT --> PREV["端口修订"]
  PREV --> CONN["连接"]
  PREV --> XFER["内部传递"]
  OBJ --> MC["模型合同"]
  MC --> MCREV["合同修订"]
  MCREV --> DE["交付边"]
  OBJ --> DLV["设计交付"]
  DLV --> DREV["交付修订"]
  OBJ --> DWG["图纸"]
  DWG --> DREV2["图纸修订"]
  DREV2 --> CHG["变更单"]
  DWG --> REL["PDF 发布"]
  BL["输入基线"] --> REL
  BL --> MAN["发布清单"]
  JOB["作业"] --> SIM["仿真运行"]
  SIM --> MEA["测次"]
  MEA --> CAL["标定"]
  CHG --> IMP["影响评估"]
  DEP["依赖边"] --> IMP
  ART["文件"] --> PROV["来源链"]
```

## 3. 核心聚合详解

### 3.1 对象与结构

#### objects

| 列 | 类型 | 空 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | varchar(80) | 否 | — | 对象稳定 ID |
| `project_id` | varchar(80) | 否 | — | 所属项目 |
| `parent_id` | varchar(80) | 是 | null | 父对象；整机为空 |
| `level` | smallint | 否 | — | 0–5 |
| `kind` | varchar(80) | 否 | — | 整机/分系统/模块/器件/组件/元件 |
| `name` | varchar(200) | 否 | — | 当前显示名（冗余，变更见修订） |
| `definition_id` | varchar(80) | 是 | null | 可复用定义/模板 |
| `configuration_id` | varchar(80) | 否 | — | 所属配置 |
| `lifecycle_status` | varchar(40) | 否 | `draft` | draft/active/frozen/deprecated |
| `current_revision_id` | varchar(80) | 是 | null | 当前修订头指针 |
| `created_at` | timestamptz | 否 | now() | — |
| `updated_at` | timestamptz | 否 | now() | — |

约束与索引：

- `CHECK (level BETWEEN 0 AND 5)`。
- `CHECK (parent_id IS NULL OR parent_id <> id)`。
- `INDEX (parent_id)`、`INDEX (project_id, level)`、`INDEX (configuration_id)`。
- 环检测在服务层完成；数据库可选递归触发器兜底。

#### object_revisions

| 列 | 类型 | 空 | 默认 | 说明 |
|---|---|---|---|---|
| `id` | varchar(80) | 否 | — | 修订 ID |
| `object_id` | varchar(80) | 否 | — | 所属对象 |
| `parent_revision_id` | varchar(80) | 是 | null | 父修订 |
| `revision_no` | integer | 否 | — | 聚合内递增 |
| `name` | varchar(200) | 否 | — | 修订时名称 |
| `summary` | text | 是 | null | 说明 |
| `attributes` | jsonb | 否 | `{}` | 专业属性 |
| `status` | varchar(40) | 否 | `candidate` | candidate/current/superseded/rejected |
| `effective_condition` | jsonb | 是 | null | 适用条件 |
| `created_by` | varchar(80) | 否 | — | 创建人 |
| `created_at` | timestamptz | 否 | now() | — |
| `reviewed_by` | varchar(80) | 是 | null | 核验人 |
| `reviewed_at` | timestamptz | 是 | null | 核验时间 |

约束与索引：

- `UNIQUE (object_id, revision_no)`。
- `INDEX (object_id, created_at DESC)`。
- 只插入，不更新内容；状态变化允许。

#### object_definitions

用于多处复用的部件定义/模板。首版可选；`objects.definition_id` 为空时表示独立实例。

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 定义 ID |
| `project_id` | varchar(80) | 否 | 所属项目 |
| `name` | varchar(200) | 否 | 定义名 |
| `kind` | varchar(80) | 否 | 专业分类 |
| `attributes` | jsonb | 否 | 默认属性 |
| `status` | varchar(40) | 否 | active/deprecated |
| `created_at` | timestamptz | 否 | — |

#### bom_items

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | BOM 项 ID |
| `configuration_id` | varchar(80) | 否 | 所属配置 |
| `parent_object_id` | varchar(80) | 否 | 父装配 |
| `child_object_id` | varchar(80) | 否 | 子物料/对象 |
| `quantity` | numeric(18,6) | 否 | 数量 |
| `unit` | varchar(40) | 否 | 单位 |
| `serial_number` | varchar(120) | 是 | 序列号 |
| `status` | varchar(40) | 否 | active/replaced |
| `created_at` | timestamptz | 否 | — |

BOM 只表达物料与数量，不替代对象树。

### 3.2 需求

#### requirements

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 需求 ID |
| `project_id` | varchar(80) | 否 | 项目 |
| `owner_object_id` | varchar(80) | 是 | 归属对象 |
| `title` | varchar(200) | 否 | 标题 |
| `source_ref` | text | 是 | 来源页码/图号/文件摘要 |
| `status` | varchar(40) | 否 | draft/active/retired |
| `current_revision_id` | varchar(80) | 是 | 当前修订 |
| `created_at` | timestamptz | 否 | — |
| `updated_at` | timestamptz | 否 | — |

#### requirement_revisions

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 修订 ID |
| `requirement_id` | varchar(80) | 否 | 所属需求 |
| `parent_revision_id` | varchar(80) | 是 | 父修订 |
| `revision_no` | integer | 否 | 递增 |
| `target_value` | double precision | 是 | 目标值 |
| `target_min` | double precision | 是 | 下限 |
| `target_max` | double precision | 是 | 上限 |
| `unit` | varchar(40) | 否 | 单位 |
| `condition` | jsonb | 是 | 温度、功率、磁通等 |
| `acceptance_rule` | text | 是 | 验收规则 |
| `source_page` | varchar(120) | 是 | 来源页码 |
| `status` | varchar(40) | 否 | candidate/current/superseded/rejected |
| `created_by` | varchar(80) | 否 | — |
| `created_at` | timestamptz | 否 | — |
| `reviewed_by` | varchar(80) | 是 | — |
| `reviewed_at` | timestamptz | 是 | — |

约束：

- `CHECK (target_min IS NULL OR target_max IS NULL OR target_min <= target_max)`。
- 目标值、区间和单位不能同时为空；验收规则未确认时不得自动判定。

#### requirement_allocations

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 分配 ID |
| `requirement_revision_id` | varchar(80) | 否 | 需求修订 |
| `object_id` | varchar(80) | 否 | 分配对象 |
| `allocation_type` | varchar(40) | 否 | target/derived/verification |
| `condition` | jsonb | 是 | 适用条件 |
| `status` | varchar(40) | 否 | active/retired |
| `created_at` | timestamptz | 否 | — |

### 3.3 端口与接口

#### ports

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 稳定端口 ID |
| `object_id` | varchar(80) | 否 | 所属对象 |
| `name` | varchar(120) | 否 | 端口名 |
| `current_revision_id` | varchar(80) | 是 | 当前合同修订 |
| `candidate_revision_id` | varchar(80) | 是 | 活动候选 |
| `status` | varchar(40) | 否 | active/retired |
| `created_at` | timestamptz | 否 | — |
| `updated_at` | timestamptz | 否 | — |

约束：`UNIQUE (object_id, name)`；同一端口最多一个活动候选。

#### port_revisions

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 修订 ID |
| `port_id` | varchar(80) | 否 | 端口 |
| `parent_revision_id` | varchar(80) | 是 | 父修订 |
| `revision_no` | integer | 否 | 递增 |
| `direction` | varchar(20) | 否 | input/output/bidirectional |
| `medium` | varchar(80) | 否 | 微波/直流/热/机械/数据 |
| `quantity` | varchar(80) | 否 | 电压/功率/频率/相位 |
| `unit` | varchar(40) | 否 | 合同单位 |
| `reference_plane` | varchar(200) | 否 | 参考面 |
| `temperature_min_k` | double precision | 是 | 最低温度 |
| `temperature_max_k` | double precision | 是 | 最高温度 |
| `power_min_dbm` | double precision | 是 | 最低功率 |
| `power_max_dbm` | double precision | 是 | 最高功率 |
| `impedance_ohm` | double precision | 是 | 阻抗 |
| `frequency_min_hz` | double precision | 是 | 最低频率 |
| `frequency_max_hz` | double precision | 是 | 最高频率 |
| `notes` | text | 是 | 说明 |
| `status` | varchar(40) | 否 | candidate/current/superseded/rejected |
| `created_by` | varchar(80) | 否 | — |
| `created_at` | timestamptz | 否 | — |
| `reviewed_by` | varchar(80) | 是 | — |
| `reviewed_at` | timestamptz | 是 | — |

约束：

- `direction IN ('input','output','bidirectional')`。
- 温度、功率、频率上下限非负且 `min <= max`。
- 连接必须方向可对接、介质/物理量/单位一致。

#### connections

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 连接 ID |
| `from_port_revision_id` | varchar(80) | 否 | 输出端精确修订 |
| `to_port_revision_id` | varchar(80) | 否 | 输入端精确修订 |
| `status` | varchar(40) | 否 | recorded/verified/stale/rejected |
| `note` | text | 是 | — |
| `created_by` | varchar(80) | 否 | — |
| `created_at` | timestamptz | 否 | — |
| `verified_by` | varchar(80) | 是 | — |
| `verified_at` | timestamptz | 是 | — |

约束：

- 两端必须属于不同对象；同一对象内部使用 `internal_transfers`。
- 两端必须是当前已核验修订。
- `CHECK (from_port_revision_id <> to_port_revision_id)`。

#### internal_transfers

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 传递 ID |
| `from_port_revision_id` | varchar(80) | 否 | 输入端口修订 |
| `to_port_revision_id` | varchar(80) | 否 | 输出端口修订 |
| `model_kind` | varchar(40) | 否 | attenuation_db/gain_db/delay_ns/mapping |
| `value` | double precision | 是 | 数值 |
| `uncertainty` | double precision | 是 | 不确定度 |
| `model_version` | varchar(80) | 是 | 模型版本 |
| `status` | varchar(40) | 否 | recorded/verified/stale/rejected |
| `note` | text | 是 | — |
| `created_by` | varchar(80) | 否 | — |
| `created_at` | timestamptz | 否 | — |
| `verified_by` | varchar(80) | 是 | — |
| `verified_at` | timestamptz | 是 | — |

约束：

- 两端属于同一对象，且输入→输出方向匹配。
- 非 `mapping` 类型必须有有限数值。
- `uncertainty >= 0`。

### 3.4 模型合同与交付

#### model_contracts

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 合同 ID |
| `owner_object_id` | varchar(80) | 否 | 所属对象 |
| `name` | varchar(200) | 否 | 合同名 |
| `current_revision_id` | varchar(80) | 是 | 当前修订 |
| `candidate_revision_id` | varchar(80) | 是 | 活动候选 |
| `status` | varchar(40) | 否 | active/retired |
| `created_at` | timestamptz | 否 | — |
| `updated_at` | timestamptz | 否 | — |

#### model_contract_revisions

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 修订 ID |
| `contract_id` | varchar(80) | 否 | 合同 |
| `parent_revision_id` | varchar(80) | 是 | 父修订 |
| `revision_no` | integer | 否 | 递增 |
| `inputs` | jsonb | 否 | 输入量数组：名称、单位、范围、条件 |
| `outputs` | jsonb | 否 | 输出量数组 |
| `conditions` | jsonb | 是 | 温度、磁通、功率、频段 |
| `uncertainty` | jsonb | 是 | 误差/置信区间 |
| `solver_method` | varchar(120) | 是 | 解析/数值/等效电路 |
| `calibration_status` | varchar(40) | 否 | uncalibrated/partial/calibrated |
| `status` | varchar(40) | 否 | candidate/current/superseded/rejected |
| `created_by` | varchar(80) | 否 | — |
| `created_at` | timestamptz | 否 | — |
| `reviewed_by` | varchar(80) | 是 | — |
| `reviewed_at` | timestamptz | 是 | — |

`inputs` / `outputs` 的元素建议：

```json
{
  "name": "EJ_eff",
  "quantity": "energy",
  "unit": "GHz",
  "definition": "EJ_eff/h",
  "range": {"min": 0.1, "max": 50},
  "condition": {"flux_phi0": 0.5, "temperature_k": 0.02}
}
```

#### delivery_edges

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 交付边 ID |
| `from_contract_revision_id` | varchar(80) | 否 | 下层输出合同修订 |
| `to_contract_revision_id` | varchar(80) | 否 | 上层输入合同修订 |
| `condition` | jsonb | 是 | 适用条件 |
| `status` | varchar(40) | 否 | recorded/verified/stale/rejected |
| `created_by` | varchar(80) | 否 | — |
| `created_at` | timestamptz | 否 | — |
| `verified_by` | varchar(80) | 是 | — |
| `verified_at` | timestamptz | 是 | — |

### 3.5 参数字典

#### parameter_dictionary

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 参数 ID |
| `project_id` | varchar(80) | 否 | 项目 |
| `symbol` | varchar(80) | 否 | 原符号，如 ωq、fq、g |
| `canonical_name` | varchar(120) | 否 | 规范名 |
| `dimension` | varchar(40) | 否 | frequency/resistance/energy/... |
| `canonical_unit` | varchar(40) | 否 | 规范单位 |
| `definition` | text | 是 | 定义与换算 |
| `source_ref` | text | 是 | 来源页码/图号 |
| `applicable_condition` | jsonb | 是 | 适用条件 |
| `adjudication_status` | varchar(40) | 否 | pending/confirmed/conflict/retired |
| `adjudicated_by` | varchar(80) | 是 | 裁决人 |
| `adjudicated_at` | timestamptz | 是 | 裁决时间 |
| `supersedes_id` | varchar(80) | 是 | 被替代参数 |
| `created_at` | timestamptz | 否 | — |
| `updated_at` | timestamptz | 否 | — |

规则：`adjudication_status <> 'confirmed'` 的参数不得进入模型运行、自动验收和正式报告。

#### parameter_values

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 值 ID |
| `parameter_id` | varchar(80) | 否 | 参数字典 |
| `entity_type` | varchar(60) | 否 | 对象/测次/合同 |
| `entity_id` | varchar(80) | 否 | 实体 |
| `revision_id` | varchar(80) | 是 | 精确修订 |
| `original_value` | text | 是 | 原值/表达式 |
| `original_unit` | varchar(40) | 是 | 原单位 |
| `canonical_value` | double precision | 是 | 规范值 |
| `canonical_unit` | varchar(40) | 是 | 规范单位 |
| `condition` | jsonb | 是 | 适用条件 |
| `source_ref` | text | 是 | 来源 |
| `status` | varchar(40) | 否 | candidate/confirmed/rejected |
| `created_at` | timestamptz | 否 | — |

### 3.6 设计交付

#### design_deliveries

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 交付 ID |
| `project_id` | varchar(80) | 否 | 项目 |
| `object_id` | varchar(80) | 否 | 交付对象 |
| `tool_id` | varchar(80) | 是 | 外部工具 |
| `name` | varchar(200) | 否 | 交付名 |
| `current_revision_id` | varchar(80) | 是 | 当前已核验修订 |
| `candidate_revision_id` | varchar(80) | 是 | 活动候选 |
| `status` | varchar(40) | 否 | draft/in_review/verified/rejected/superseded |
| `created_at` | timestamptz | 否 | — |
| `updated_at` | timestamptz | 否 | — |

#### design_delivery_revisions

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 修订 ID |
| `delivery_id` | varchar(80) | 否 | 交付 |
| `parent_revision_id` | varchar(80) | 是 | 父修订 |
| `revision_no` | integer | 否 | 递增 |
| `external_revision` | varchar(120) | 否 | 外部工具修订号 |
| `exported_at` | timestamptz | 是 | 导出时间 |
| `responsible` | varchar(120) | 是 | 责任人 |
| `units` | varchar(40) | 是 | 几何单位 |
| `topcell` | varchar(200) | 是 | TOPCELL |
| `layer_table` | jsonb | 是 | 层号/用途/极性/工艺版本 |
| `port_list` | jsonb | 是 | 端口坐标/方向/参考面 |
| `diff_note` | text | 是 | 与上版差异 |
| `status` | varchar(40) | 否 | candidate/verified/rejected/superseded |
| `created_by` | varchar(80) | 否 | — |
| `created_at` | timestamptz | 否 | — |
| `reviewed_by` | varchar(80) | 是 | — |
| `reviewed_at` | timestamptz | 是 | — |

#### delivery_files

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 文件引用 ID |
| `delivery_revision_id` | varchar(80) | 否 | 交付修订 |
| `artifact_sha` | char(64) | 否 | 文件摘要 |
| `role` | varchar(60) | 否 | gds/dwg/layer-table/port-list/pdf/other |
| `filename` | varchar(255) | 否 | 原文件名 |
| `media_type` | varchar(120) | 否 | MIME |
| `byte_size` | bigint | 否 | 字节数 |
| `created_at` | timestamptz | 否 | — |

### 3.7 图纸与变更

#### drawings

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 图纸 ID |
| `project_id` | varchar(80) | 否 | 项目 |
| `number` | varchar(80) | 否 | 图号 |
| `title` | varchar(200) | 否 | 图名 |
| `kind` | varchar(80) | 否 | 图纸类型 |
| `object_id` | varchar(80) | 否 | 所属对象 |
| `tool_route` | varchar(120) | 否 | 编辑工具路由 |
| `status` | varchar(40) | 否 | 见状态机 |
| `current_revision_id` | varchar(80) | 是 | 当前已核验修订 |
| `candidate_revision_id` | varchar(80) | 是 | 活动候选 |
| `created_at` | timestamptz | 否 | — |
| `updated_at` | timestamptz | 否 | — |

约束：`UNIQUE (project_id, number)`。

#### drawing_revisions

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 修订 ID |
| `drawing_id` | varchar(80) | 否 | 图纸 |
| `parent_revision_id` | varchar(80) | 是 | 父修订 |
| `change_id` | varchar(80) | 是 | 变更单；初始导入为空 |
| `revision_no` | integer | 否 | 递增 |
| `source_revision` | varchar(120) | 否 | 来源修订号 |
| `artifact_sha` | char(64) | 否 | 源文件摘要 |
| `filename` | varchar(255) | 否 | 源文件名 |
| `tool_id` | varchar(80) | 是 | 来源工具 |
| `notes` | text | 是 | 说明 |
| `status` | varchar(40) | 否 | candidate/verified/rejected/superseded |
| `created_by` | varchar(80) | 否 | — |
| `created_at` | timestamptz | 否 | — |
| `reviewed_by` | varchar(80) | 是 | — |
| `reviewed_at` | timestamptz | 是 | — |

#### change_requests

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 变更单 ID |
| `project_id` | varchar(80) | 否 | 项目 |
| `change_type` | varchar(40) | 否 | drawing/parameter/design_delivery/requirement/test_timing/other |
| `entity_type` | varchar(60) | 否 | 变更实体类型 |
| `entity_id` | varchar(80) | 否 | 变更实体 |
| `base_revision_id` | varchar(80) | 是 | 基准修订 |
| `scope` | varchar(120) | 否 | 变更范围 |
| `reason` | text | 否 | 原因与预期影响 |
| `affected_refs` | jsonb | 是 | 受影响需求/端口/模型引用 |
| `route` | varchar(120) | 是 | 编辑工具路由 |
| `status` | varchar(40) | 否 | draft/awaiting_delivery/candidate_review/verified/rejected/closed |
| `created_by` | varchar(80) | 否 | — |
| `created_at` | timestamptz | 否 | — |
| `closed_at` | timestamptz | 是 | — |

### 3.8 核验记录

#### review_records

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 核验记录 ID |
| `entity_type` | varchar(60) | 否 | port_revision/drawing_revision/delivery_revision/release |
| `entity_id` | varchar(80) | 否 | 被核验实体 |
| `decision` | varchar(20) | 否 | accept/reject/approve/return |
| `reviewer` | varchar(80) | 否 | 核验人 |
| `checks` | jsonb | 否 | 检查项快照 |
| `note` | text | 是 | 说明 |
| `created_at` | timestamptz | 否 | — |

#### check_items

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 检查项 ID |
| `review_id` | varchar(80) | 否 | 核验记录 |
| `check_code` | varchar(60) | 否 | source/units/geometry/interfaces/layers/topcell/diff |
| `result` | varchar(20) | 否 | pass/fail/na |
| `details` | jsonb | 是 | 证据、差异、备注 |
| `created_at` | timestamptz | 否 | — |

### 3.9 基线与发布

#### input_baselines

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 基线 ID |
| `project_id` | varchar(80) | 否 | 项目 |
| `configuration_id` | varchar(80) | 否 | 配置 |
| `state` | varchar(20) | 否 | design/manufacturing/test |
| `note` | text | 是 | 适用范围与假设 |
| `status` | varchar(40) | 否 | draft/frozen/superseded |
| `frozen_by` | varchar(80) | 是 | 冻结人 |
| `frozen_at` | timestamptz | 是 | 冻结时间 |
| `created_at` | timestamptz | 否 | — |

#### baseline_items

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 项 ID |
| `baseline_id` | varchar(80) | 否 | 基线 |
| `entity_type` | varchar(60) | 否 | requirement/object/port/contract/delivery/drawing/run/measurement |
| `entity_id` | varchar(80) | 否 | 实体 |
| `revision_id` | varchar(80) | 否 | 精确修订 |
| `artifact_sha` | char(64) | 是 | 文件摘要 |
| `role` | varchar(60) | 是 | 用途 |
| `created_at` | timestamptz | 否 | — |

约束：`UNIQUE (baseline_id, entity_type, entity_id, revision_id)`。

#### drawing_releases

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 发布 ID |
| `drawing_id` | varchar(80) | 否 | 图纸 |
| `source_revision_id` | varchar(80) | 否 | 精确源修订 |
| `input_baseline_id` | varchar(80) | 否 | 输入基线 |
| `pdf_artifact_sha` | char(64) | 是 | PDF 摘要 |
| `pdf_filename` | varchar(255) | 是 | PDF 文件名 |
| `job_id` | varchar(80) | 是 | 产出该 PDF 的 CAD 作业 |
| `tool_id` | varchar(80) | 是 | 出图工具 |
| `tool_version` | varchar(80) | 是 | 工具版本 |
| `approved_by` | varchar(80) | 是 | 签认人 |
| `approved_at` | timestamptz | 是 | 签认时间 |
| `status` | varchar(40) | 否 | draft/signed/published/withdrawn/superseded |
| `created_at` | timestamptz | 否 | — |

#### release_manifests / release_items

| 表 | 关键列 | 说明 |
|---|---|---|
| `release_manifests` | `id`、`baseline_id`、`status`、`approved_by`、`approved_at`、`note`、`created_at` | 发布清单，引用基线 |
| `release_items` | `id`、`manifest_id`、`item_type`、`item_ref_id`、`revision_id`、`artifact_sha`、`role`、`created_at` | 清单中的新产物 |

### 3.10 工具与作业

#### tool_manifests

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 工具 ID |
| `name` | varchar(120) | 否 | 工具名 |
| `version` | varchar(80) | 否 | 版本 |
| `environment` | text | 是 | OS/依赖/镜像 |
| `license` | text | 是 | 许可信息 |
| `capabilities` | jsonb | 否 | 能力列表 |
| `input_schema` | varchar(120) | 否 | 输入 schema 版本 |
| `output_schema` | varchar(120) | 否 | 输出 schema 版本 |
| `error_codes` | jsonb | 是 | 标准错误码 |
| `owner` | varchar(120) | 是 | 责任团队 |
| `status` | varchar(40) | 否 | active/disabled |
| `created_at` | timestamptz | 否 | — |

约束：`UNIQUE (name, version)`。

#### jobs

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 作业 ID |
| `project_id` | varchar(80) | 否 | 项目 |
| `type` | varchar(60) | 否 | cad_pdf/simulation/parse/report |
| `tool_id` | varchar(80) | 是 | 执行工具 |
| `input_baseline_id` | varchar(80) | 是 | 输入基线 |
| `input_sha256` | char(64) | 是 | 输入快照摘要 |
| `idempotency_key` | varchar(128) | 否 | 幂等键，唯一 |
| `status` | varchar(40) | 否 | 见状态机 |
| `error_code` | varchar(80) | 是 | — |
| `error_message` | text | 是 | — |
| `log_artifact_sha` | char(64) | 是 | 日志摘要 |
| `requested_by` | varchar(80) | 否 | — |
| `created_at` | timestamptz | 否 | — |
| `started_at` | timestamptz | 是 | — |
| `finished_at` | timestamptz | 是 | — |
| `heartbeat_at` | timestamptz | 是 | 运行心跳 |

约束：`UNIQUE (idempotency_key)`；`INDEX (status, created_at)`。

### 3.11 仿真与基准

#### simulation_runs

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 运行 ID |
| `job_id` | varchar(80) | 是 | 关联作业 |
| `project_id` | varchar(80) | 否 | 项目 |
| `object_id` | varchar(80) | 否 | 对象 |
| `contract_revision_id` | varchar(80) | 是 | 消费的模型合同修订 |
| `kind` | varchar(40) | 否 | transmon/rabi/spectroscopy/... |
| `parameters` | jsonb | 否 | 输入参数 |
| `units` | jsonb | 否 | 参数单位 |
| `solver` | varchar(80) | 否 | scqubits/QuTiP/... |
| `solver_version` | varchar(80) | 否 | 版本 |
| `input_sha256` | char(64) | 否 | 输入摘要 |
| `status` | varchar(40) | 否 | queued/running/completed/failed/blocked |
| `result` | jsonb | 是 | 结果 |
| `calibration_status` | varchar(40) | 否 | uncalibrated/partial/calibrated |
| `error` | text | 是 | 错误 |
| `created_at` | timestamptz | 否 | — |
| `completed_at` | timestamptz | 是 | — |

#### run_input_snapshots

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 快照 ID |
| `run_id` | varchar(80) | 否 | 运行 |
| `baseline_id` | varchar(80) | 是 | 输入基线 |
| `items` | jsonb | 否 | 精确输入列表 |
| `sha256` | char(64) | 否 | 快照摘要 |
| `created_at` | timestamptz | 否 | — |

#### run_outputs

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 输出 ID |
| `run_id` | varchar(80) | 否 | 运行 |
| `output_type` | varchar(60) | 否 | scalar/series/artifact |
| `name` | varchar(120) | 否 | 名称 |
| `value` | double precision | 是 | 标量值 |
| `unit` | varchar(40) | 是 | 单位 |
| `uncertainty` | double precision | 是 | 不确定度 |
| `artifact_sha` | char(64) | 是 | 序列/文件摘要 |
| `created_at` | timestamptz | 否 | — |

#### benchmark_cases / benchmark_results

| 表 | 关键列 | 说明 |
|---|---|---|
| `benchmark_cases` | `id`、`project_id`、`name`、`object_id`、`model_kind`、`inputs`、`reference_outputs`、`tolerance`、`tool_id`、`tool_version`、`status`、`approved_by`、`approved_at`、`created_at` | 基准算例 |
| `benchmark_results` | `id`、`case_id`、`run_id`、`deviations`、`passed`、`created_at` | 复算结果与偏差 |

### 3.12 测试配方

测试配方把测试时序图纸与测控执行/仿真任务连接起来。图纸修订更新后，平台通过配方映射判断哪些 Rabi/T1/T2 任务需要复核或重算。

#### test_recipes

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 配方 ID |
| `project_id` | varchar(80) | 否 | 项目 |
| `name` | varchar(200) | 否 | 配方名 |
| `object_id` | varchar(80) | 否 | 适用对象/测控模块 |
| `kind` | varchar(60) | 否 | rabi/t1/t2/s21/spectroscopy |
| `status` | varchar(40) | 否 | active/retired |
| `current_revision_id` | varchar(80) | 是 | 当前修订 |
| `created_at` | timestamptz | 否 | — |
| `updated_at` | timestamptz | 否 | — |

#### test_recipe_revisions

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 修订 ID |
| `recipe_id` | varchar(80) | 否 | 配方 |
| `parent_revision_id` | varchar(80) | 是 | 父修订 |
| `revision_no` | integer | 否 | 递增 |
| `content` | jsonb | 否 | 时序步骤、脉冲参数、采集设置 |
| `drawing_revision_id` | varchar(80) | 是 | 依据的精确图纸修订 |
| `status` | varchar(40) | 否 | candidate/current/superseded/rejected |
| `created_by` | varchar(80) | 否 | — |
| `created_at` | timestamptz | 否 | — |
| `reviewed_by` | varchar(80) | 是 | — |
| `reviewed_at` | timestamptz | 是 | — |

规则：

- 配方修订引用精确图纸修订；图纸更新后，旧配方标记 `superseded` 或待复核。
- 配方变更通过 `dependency_edges` 影响相关仿真运行和测次。

### 3.13 样品与测次

#### samples

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 样品 ID |
| `project_id` | varchar(80) | 否 | 项目 |
| `object_id` | varchar(80) | 否 | 所属模块（level=2） |
| `serial_number` | varchar(120) | 否 | 序列号 |
| `notes` | text | 是 | — |
| `status` | varchar(40) | 否 | active/retired |
| `created_at` | timestamptz | 否 | — |

约束：`UNIQUE (project_id, serial_number)`。

#### measurement_runs

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 测次 ID |
| `job_id` | varchar(80) | 是 | 解析作业 |
| `sample_id` | varchar(80) | 否 | 样品 |
| `object_id` | varchar(80) | 否 | 测试对象 |
| `kind` | varchar(60) | 否 | spectroscopy/s21/rabi/t1/t2/t2echo/other |
| `measured_at` | timestamptz | 否 | 测量时间 |
| `temperature_k` | double precision | 否 | 温度 |
| `power_dbm` | double precision | 是 | 功率 |
| `reference_plane` | varchar(200) | 否 | 参考面 |
| `raw_artifact_sha` | char(64) | 否 | 原始文件摘要 |
| `filename` | varchar(255) | 否 | 原始文件名 |
| `drawing_revision_id` | varchar(80) | 是 | 关联已核验图纸修订 |
| `simulation_run_id` | varchar(80) | 是 | 关联已完成仿真 |
| `notes` | text | 是 | — |
| `status` | varchar(40) | 否 | recorded/parsed/fitted/verified/rejected |
| `created_by` | varchar(80) | 否 | — |
| `created_at` | timestamptz | 否 | — |

约束：`CHECK (temperature_k > 0)`；`power_dbm` 允许空，但前端应提示“功率未登记”。

#### measurement_conditions

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 条件 ID |
| `measurement_id` | varchar(80) | 否 | 测次 |
| `name` | varchar(120) | 否 | 条件名 |
| `value` | double precision | 是 | 数值 |
| `unit` | varchar(40) | 是 | 单位 |
| `source` | varchar(120) | 是 | 来源/仪器 |
| `note` | text | 是 | — |
| `created_at` | timestamptz | 否 | — |

#### fit_results / calibration_records

| 表 | 关键列 | 说明 |
|---|---|---|
| `fit_results` | `id`、`measurement_id`、`parent_fit_id`、`model_kind`、`parameters`、`units`、`uncertainty`、`artifact_sha`、`status`、`created_by`、`created_at` | 拟合结果，版本化 |
| `calibration_records` | `id`、`target_object_id`、`parameter_id`、`fit_id`、`previous_value`、`new_value`、`unit`、`condition`、`status`、`approved_by`、`approved_at`、`created_at` | 标定记录 |

### 3.14 文件与来源链

#### artifacts

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `sha256` | char(64) | 否 | 主键，内容摘要 |
| `byte_size` | bigint | 否 | 字节数 |
| `media_type` | varchar(120) | 否 | MIME |
| `created_at` | timestamptz | 否 | — |

#### artifact_links

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 引用 ID |
| `artifact_sha` | char(64) | 否 | 文件摘要 |
| `owner_type` | varchar(60) | 否 | 图纸修订/交付修订/测次/运行/发布 |
| `owner_id` | varchar(80) | 否 | 所属实体 |
| `role` | varchar(60) | 否 | source/pdf/log/raw/export |
| `filename` | varchar(255) | 否 | 该引用的文件名 |
| `created_by` | varchar(80) | 是 | — |
| `created_at` | timestamptz | 否 | — |

同一份字节可以以不同文件名和角色挂到不同实体；下载名由 `artifact_links.filename` 决定。

#### provenance_edges

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 来源链 ID |
| `output_type` | varchar(60) | 否 | run/release/manifest/fit/report |
| `output_id` | varchar(80) | 否 | 输出实体 |
| `output_revision` | varchar(80) | 是 | 输出修订 |
| `input_type` | varchar(60) | 否 | baseline/revision/artifact/measurement |
| `input_id` | varchar(80) | 否 | 输入实体 |
| `input_revision` | varchar(80) | 是 | 输入修订 |
| `artifact_sha` | char(64) | 是 | 输入文件摘要 |
| `relation` | varchar(40) | 否 | produced_from/derived_from/evidence_for/released_as |
| `tool_version` | varchar(80) | 是 | 工具版本 |
| `created_at` | timestamptz | 否 | — |

### 3.15 依赖与影响

#### dependency_edges

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 依赖边 ID |
| `project_id` | varchar(80) | 否 | 项目 |
| `source_type` | varchar(60) | 否 | 变更源类型 |
| `source_id` | varchar(80) | 否 | 变更源 |
| `source_revision` | varchar(80) | 是 | 精确修订 |
| `target_type` | varchar(60) | 否 | 受影响类型 |
| `target_id` | varchar(80) | 否 | 受影响实体 |
| `target_revision` | varchar(80) | 是 | 精确修订 |
| `edge_type` | varchar(60) | 否 | requirement_allocation/drawing_basis/interface_consumption/model_delivery/test_evidence/simulation_dependency |
| `field_scope` | varchar(200) | 否 | 字段范围，如 geometry、Ic、timing、titleblock |
| `condition` | jsonb | 是 | 适用条件 |
| `status` | varchar(40) | 否 | active/retired |
| `created_by` | varchar(80) | 否 | — |
| `created_at` | timestamptz | 否 | — |

#### impact_assessments

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 评估 ID |
| `project_id` | varchar(80) | 否 | 项目 |
| `change_id` | varchar(80) | 否 | 变更单 |
| `baseline_id` | varchar(80) | 是 | 评估基线 |
| `field_diff` | jsonb | 否 | 字段差异 |
| `status` | varchar(40) | 否 | draft/calculated/confirmed/rejected |
| `created_by` | varchar(80) | 否 | — |
| `created_at` | timestamptz | 否 | — |
| `confirmed_by` | varchar(80) | 是 | — |
| `confirmed_at` | timestamptz | 是 | — |

#### impact_items

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 影响项 ID |
| `assessment_id` | varchar(80) | 否 | 评估 |
| `target_type` | varchar(60) | 否 | 目标类型 |
| `target_id` | varchar(80) | 否 | 目标实体 |
| `target_revision` | varchar(80) | 是 | 目标修订 |
| `classification` | varchar(20) | 否 | recompute/review/valid |
| `causal_path` | jsonb | 否 | 因果路径数组 |
| `reason` | text | 否 | 原因 |
| `confirmed` | boolean | 否 | 工程师是否确认 |
| `confirmation_note` | text | 是 | 确认说明 |
| `created_at` | timestamptz | 否 | — |

### 3.16 审计与事件

#### audit_events

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 事件 ID |
| `occurred_at` | timestamptz | 否 | 发生时间 |
| `actor_id` | varchar(80) | 是 | 操作者 |
| `actor_role` | varchar(80) | 是 | 角色 |
| `action` | varchar(80) | 否 | create/update/verify/approve/publish/withdraw/grant/revoke |
| `entity_type` | varchar(60) | 是 | 实体类型 |
| `entity_id` | varchar(80) | 是 | 实体 |
| `before_revision` | varchar(80) | 是 | 变更前 |
| `after_revision` | varchar(80) | 是 | 变更后 |
| `result` | varchar(20) | 否 | success/failure |
| `reason` | text | 是 | 失败原因/审批意见 |
| `request_id` | varchar(80) | 是 | 请求 ID |
| `ip` | varchar(80) | 是 | 来源 IP/节点 |
| `metadata` | jsonb | 是 | 扩展信息 |

#### outbox_events

| 列 | 类型 | 空 | 说明 |
|---|---|---|---|
| `id` | varchar(80) | 否 | 事件 ID |
| `occurred_at` | timestamptz | 否 | 发生时间 |
| `event_type` | varchar(80) | 否 | DrawingRevisionVerified 等 |
| `aggregate_type` | varchar(60) | 否 | 聚合类型 |
| `aggregate_id` | varchar(80) | 否 | 聚合 ID |
| `payload` | jsonb | 否 | 事件内容 |
| `published_at` | timestamptz | 是 | 分发时间 |
| `attempts` | integer | 否 | 尝试次数 |
| `last_error` | text | 是 | 最后错误 |

## 4. 状态机汇总

### 4.1 对象与接口

| 实体 | 状态 | 允许迁移 |
|---|---|---|
| 对象生命周期 | draft → active → frozen → deprecated | 草稿可废止；冻结后需新配置 |
| 对象修订 | candidate → current → superseded；candidate → rejected | 当前修订被新修订替代 |
| 端口修订 | candidate → current → superseded；candidate → rejected | 同一端口最多一个候选 |
| 连接 | recorded → verified → stale；recorded → rejected | 端点修订更新后变 stale |
| 传递 | recorded → verified → stale；recorded → rejected | 同上 |
| 合同修订 | candidate → current → superseded；candidate → rejected | — |
| 交付边 | recorded → verified → stale；recorded → rejected | 合同修订更新后变 stale |

### 4.2 交付、图纸与发布

| 实体 | 状态 | 允许迁移 |
|---|---|---|
| 设计交付 | draft → in_review → verified → superseded；in_review → rejected | 补件后重新提交 |
| 交付修订 | candidate → verified → superseded；candidate → rejected | — |
| 图纸 | draft → editing → submitted → verified → signed → published → superseded；submitted → rejected；published → withdrawn | 退回保留历史 |
| 图纸修订 | candidate → verified → superseded；candidate → rejected | 已发布不可原地改 |
| 变更单 | draft → awaiting_delivery → candidate_review → verified；→ rejected；verified → closed | 同一实体最多一个活动变更 |
| 输入基线 | draft → frozen → superseded | 冻结后不可改 |
| PDF 发布 | draft → signed → published → superseded；published → withdrawn | 撤回不删除 |
| 发布清单 | draft → pending_sign → signed → published → withdrawn | 引用基线，不引用自身 |

### 4.3 作业、仿真与测次

| 实体 | 状态 | 允许迁移 |
|---|---|---|
| 作业 | queued → running → completed/failed → reviewed → published；queued → blocked；queued/running → cancelled | 失败重试新记录 |
| 仿真运行 | queued → running → completed/failed；queued → blocked | 同输入可复用 |
| 测次 | recorded → parsed → fitted → verified；→ rejected | 原件不覆盖 |
| 拟合 | candidate → verified；candidate → rejected | 版本化 |
| 标定 | draft → approved；draft → rejected | 审批后进入模型版本 |

### 4.4 影响评估

| 实体 | 状态 | 允许迁移 |
|---|---|---|
| 影响评估 | draft → calculated → confirmed；calculated → rejected | 确认后才驱动重算 |
| 影响项分类 | recompute / review / valid | 工程师可确认或改判 |

## 5. 不变量与数据库约束

| 编号 | 不变量 | 实现位置 |
|---|---|---|
| I1 | 修订内容不可变 | 服务层只插入；数据库触发器可选 |
| I2 | 连接/传递/交付边只引用精确修订 | 外键 + 服务层校验 |
| I3 | 每个对象最多一个父 | 单列 `parent_id` |
| I4 | 包含关系无环 | 服务层递归校验 + 可选触发器 |
| I5 | 候选未核验不得成为当前版 | 状态机 + 服务层 |
| I6 | 发布必须绑定冻结基线 | `drawing_releases.input_baseline_id NOT NULL` + 服务层 |
| I7 | 发布清单不引用自身输出 | 服务层校验 |
| I8 | 原始文件不可覆盖 | 内容寻址存储 + `artifacts` 只插入 |
| I9 | 未裁决参数不得进入模型 | 服务层量纲校验 |
| I10 | 工具不可用不生成假结果 | 作业状态机 + worker 合同 |
| I11 | 图号在项目内唯一 | `UNIQUE (project_id, number)` |
| I12 | 同一实体最多一个活动变更 | 部分唯一索引/服务层 |
| I13 | 同一端口最多一个活动候选 | 部分唯一索引/服务层 |
| I14 | 来源链覆盖率 100% 才能发布 | 发布前完整性检查 |

建议的部分唯一索引（PostgreSQL）：

```sql
CREATE UNIQUE INDEX uq_one_candidate_port
  ON ports (id)
  WHERE candidate_revision_id IS NOT NULL;

CREATE UNIQUE INDEX uq_one_active_change
  ON change_requests (entity_type, entity_id)
  WHERE status IN ('draft', 'awaiting_delivery', 'candidate_review');
```

（第一条实际应按候选修订唯一性设计；若端口已有候选，服务层拒绝新候选。DDL 中以服务层为主。）

## 6. 索引与查询模式

### 6.1 对象树

```sql
WITH RECURSIVE tree AS (
  SELECT id, parent_id, level, name, 0 AS depth
  FROM objects WHERE id = :root_id
  UNION ALL
  SELECT o.id, o.parent_id, o.level, o.name, t.depth + 1
  FROM objects o JOIN tree t ON o.parent_id = t.id
)
SELECT * FROM tree ORDER BY depth, name;
```

索引：`objects(parent_id)`、`objects(project_id, level)`。

### 6.2 端口链路

从端口追溯上下游：

```sql
SELECT c.*, fr.port_id AS from_port, tr.port_id AS to_port
FROM connections c
JOIN port_revisions fr ON fr.id = c.from_port_revision_id
JOIN port_revisions tr ON tr.id = c.to_port_revision_id
WHERE fr.port_id = :port_id OR tr.port_id = :port_id;
```

索引：`connections(from_port_revision_id)`、`connections(to_port_revision_id)`。

### 6.3 版本过期检测

```sql
SELECT c.id
FROM connections c
JOIN port_revisions fr ON fr.id = c.from_port_revision_id
JOIN port_revisions tr ON tr.id = c.to_port_revision_id
JOIN ports fp ON fp.id = fr.port_id
JOIN ports tp ON tp.id = tr.port_id
WHERE fp.current_revision_id <> c.from_port_revision_id
   OR tp.current_revision_id <> c.to_port_revision_id;
```

### 6.4 影响遍历

```sql
WITH RECURSIVE impact AS (
  SELECT e.*, 1 AS depth, ARRAY[e.id] AS path
  FROM dependency_edges e
  WHERE e.source_type = :type AND e.source_id = :id
    AND e.status = 'active'
  UNION ALL
  SELECT e.*, i.depth + 1, i.path || e.id
  FROM dependency_edges e
  JOIN impact i ON e.source_type = i.target_type
               AND e.source_id = i.target_id
  WHERE e.status = 'active' AND i.depth < 10
    AND NOT e.id = ANY(i.path)
)
SELECT * FROM impact ORDER BY depth;
```

索引：`dependency_edges(source_type, source_id)`、`dependency_edges(target_type, target_id)`。

### 6.5 列表查询

- 全部列表接口分页：`limit` 默认 50，最大 200。
- 图纸按 `(project_id, kind, status)` 索引。
- 作业按 `(status, created_at)` 索引。
- 审计按 `(occurred_at DESC)`、`(actor_id)`、`(entity_type, entity_id)`。

## 7. 保留与归档

| 数据 | 保留策略 |
|---|---|
| 修订、已发布 PDF、基线、发布清单 | 永久保留，不物理删除 |
| 审计事件 | 追加写，保留期由组织确认，建议 ≥ 3 年 |
| 原始测次文件 | 永久保留，至少与样品同寿命 |
| 作业日志 | 至少保留到对应结果审查/发布后 1 年 |
| 草稿和临时文件 | 可按策略清理，清理前检查引用 |
| 失败作业 | 保留记录和日志，允许重试生成新记录 |

归档建议：

- 审计事件按月分区或归档表。
- 源文件按 SHA-256 前缀分目录；对象存储按项目/年份分层。
- 已取代基线可标记 `superseded`，但不删除其引用。

## 8. 开放问题

1. 是否需要把 `objects` 拆成 `object_definitions` 与 `object_occurrences` 的完整实例化模型；首版先用 `definition_id` 可选关联。
2. `review_records` 是否统一所有核验，还是保留专用表（如 `delivery_checks`）以便更强约束。
3. `change_requests` 是否覆盖图纸之外的所有变更，还是为图纸保留专用扩展表。
4. BOM 是否需要独立于对象树的物料主数据表。
5. 测次功率是否改为必填；指标 F-10 要求记录功率，建议前端和接口层强制。
6. 审计事件是否需要哈希链或外部时间戳，以满足更高合规要求。

---

**文档结束**
