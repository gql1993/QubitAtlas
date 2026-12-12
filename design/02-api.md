# 详细设计 02｜`/v1` API

**上游依据：** 《系统架构设计 V0.2》第 6、7、11 章  
**配套文件：** [openapi.yaml](openapi.yaml)、[01-data-model.md](01-data-model.md)

## 1. 通用约定

### 1.1 基础

| 项目 | 约定 |
|---|---|
| Base URL | `https://<host>/v1` |
| 传输 | HTTPS；内网可由反向代理终止 TLS |
| 格式 | JSON；文件上传使用 `multipart/form-data` |
| 时间 | ISO 8601 UTC，例如 `2026-12-10T02:30:00Z` |
| 字段命名 | `snake_case` |
| 文档 | OpenAPI 3.1；随代码发布 |
| 客户端 | 前端、外部工具、测试脚本共用同一契约 |

### 1.2 认证与权限

```http
Authorization: Bearer <token>
```

- 生产建议接入单位 AD/LDAP/SSO；首版可用本地账号过渡。
- 每个请求解析出 `principal_id` 和角色集合；服务层按项目范围校验。
- 下载接口单独鉴权，不暴露对象存储路径。
- 提交人与审核人分离：同一主体不得核验自己提交的交付/修订。

角色缩写：

| 缩写 | 角色 |
|---|---|
| `architect` | 系统架构师 |
| `chip_designer` | 芯片设计方 |
| `sim_engineer` | 仿真工程师 |
| `test_engineer` | 测试工程师 |
| `reviewer` | 审核人 |
| `admin` | 管理员 |

### 1.3 请求头

| 头 | 必需 | 说明 |
|---|---|---|
| `Authorization` | 是 | Bearer token |
| `Content-Type` | 写操作 | `application/json` 或 `multipart/form-data` |
| `Idempotency-Key` | 提交类接口建议 | 防重复创建/重复作业 |
| `X-Request-ID` | 可选 | 客户端请求追踪；服务端生成并回传 |
| `If-Match` | 可选 | 更新可变元数据时的乐观锁 |

### 1.4 响应约定

- 单资源：直接返回资源 JSON，不额外包一层 `data`。
- 列表：`{"items": [...], "next_cursor": "...", "total": 123}`。
- 创建：`201 Created` + `Location`。
- 长任务：`202 Accepted` + `{"job_id": "...", "status": "queued"}`。
- 删除：首版不提供物理删除；使用状态接口。
- 错误：

```json
{
  "code": "VALIDATION_FAILED",
  "message": "temperature_min_k exceeds temperature_max_k",
  "details": {"field": "temperature_min_k"},
  "request_id": "REQ-..."
}
```

### 1.5 分页

| 参数 | 默认 | 最大 | 说明 |
|---|---|---|---|
| `limit` | 50 | 200 | 每页条数 |
| `cursor` | — | — | 上一页返回的 `next_cursor` |

- 使用稳定排序（`created_at DESC, id DESC`）。
- 不提供无界全量列表；导出走专门作业。

### 1.6 幂等

| 接口 | 幂等键构成 |
|---|---|
| 创建图纸/交付/修订 | 调用方提供 `Idempotency-Key` |
| 创建作业 | 对象 + 输入摘要 + 工具版本 + 配置 + 容差/种子 |
| 创建仿真运行 | 同上；同键返回已有运行 |
| 发布 | 源修订 + 输入基线 + 发布类型 |

相同键重复提交返回第一次的结果，不重复创建。失败后重试由调用方使用新键，平台保留旧失败记录。

### 1.7 状态码

| 状态码 | 场景 |
|---|---|
| 200 | 查询成功 |
| 201 | 创建/核验记录成功 |
| 202 | 长任务已受理 |
| 204 | 无内容（首版少用） |
| 400 | 请求格式错误 |
| 401 | 未认证 |
| 403 | 无权限 |
| 404 | 资源不存在 |
| 409 | 状态冲突、重复 ID、活动候选已存在 |
| 413 | 文件超过限制 |
| 422 | 字段/单位/状态校验失败 |
| 429 | 限流 |
| 500 | 服务端错误 |
| 503 | 工具/依赖不可用 |

### 1.8 错误码

| 错误码 | 含义 |
|---|---|
| `VALIDATION_FAILED` | 字段、单位、范围或状态不合法 |
| `CONFLICT` | 重复 ID、活动候选/变更冲突 |
| `FORBIDDEN` | 角色或项目范围不允许 |
| `NOT_FOUND` | 资源不存在 |
| `PAYLOAD_TOO_LARGE` | 超过 100 MiB 或单请求限制 |
| `UNSUPPORTED_MEDIA_TYPE` | 文件类型不支持 |
| `TOOL_BLOCKED` | 工具不可用或输入缺失 |
| `PROVENANCE_INCOMPLETE` | 来源链不完整，拒绝发布 |
| `BASELINE_NOT_FROZEN` | 作业/发布引用了未冻结基线 |
| `REVISION_NOT_CURRENT` | 引用了非当前修订 |
| `REVIEW_REQUIRED` | 候选未核验 |
| `SIGN_OFF_REQUIRED` | 缺少签认 |

### 1.9 权限矩阵

| 资源/动作 | architect | chip_designer | sim_engineer | test_engineer | reviewer | admin |
|---|---|---|---|---|---|---|
| 对象/端口/合同 编辑 | ✅ | 只读 | 只读 | 只读 | 只读 | 只读 |
| 设计交付 D 提交 | 只读 | ✅ | 只读 | 只读 | 核验 | 只读 |
| 图纸 S 提交 | 只读 | 只读 | 只读 | 只读 | 核验 | 只读 |
| 仿真运行 M | 只读 | 只读 | ✅ | 只读 | 核验 | 只读 |
| 测次 T | 只读 | 只读 | 只读 | ✅ | 核验 | 只读 |
| 影响评估 | ✅ | 只读 | 只读 | 只读 | 确认 | 只读 |
| 发布 P | 只读 | 只读 | 只读 | 只读 | ✅ | 只读 |
| 工具/权限 | 只读 | 只读 | 只读 | 只读 | 只读 | ✅ |

实现时以角色 + 项目范围为准；“只读”仍受项目隔离限制。

---

## 2. 端点目录

### 2.0 身份与登录

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| `POST` | `/auth/login` | 本地用户/LDAP 登录，签发短期 bearer token | 匿名 |
| `GET` | `/auth/me` | 当前 principal 与角色 | 登录用户 |

### 2.1 项目、对象与追溯

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| `GET` | `/projects` | 项目列表 | 登录用户 |
| `GET` | `/projects/{project_id}` | 项目详情 | 项目成员 |
| `GET` | `/objects` | 按项目/父级/层级查询 | 项目成员 |
| `POST` | `/objects` | 新增对象 | architect |
| `GET` | `/objects/{object_id}` | 对象详情与当前修订 | 项目成员 |
| `POST` | `/objects/{object_id}/revisions` | 新增对象修订 | architect |
| `POST` | `/object-revisions/{revision_id}/review` | 核验对象修订 | reviewer |
| `POST` | `/object-definitions` | 新增对象定义模板 | architect |
| `GET` | `/object-definitions` | 按项目查询对象定义 | 项目成员 |
| `GET` | `/object-definitions/{id}` | 定义模板属性与实例 | 项目成员 |
| `GET` | `/objects/{object_id}/trace` | 对象追溯（结构/端口/模型/图纸/测次） | 项目成员 |
| `GET` | `/objects/{object_id}/children` | 子对象列表 | 项目成员 |

**`POST /objects` 请求：**

```json
{
  "id": "OBJ-JJA",
  "project_id": "PRJ-SQ01",
  "parent_id": "OBJ-SQUID",
  "level": 5,
  "kind": "元件",
  "name": "JJ-A 约瑟夫森结",
  "configuration_id": "CFG-SQ01-DESIGN",
  "definition_id": "DEF-JJ",
  "summary": "双结 SQUID 的 A 结"
}
```

服务端校验：父对象存在、`level = parent.level + 1`、无环、项目一致；定义模板必须存在且属于同一项目。

**`GET /objects/{object_id}/trace` 响应示例：**

```json
{
  "object": {"id": "OBJ-JJA", "name": "JJ-A 约瑟夫森结", "level": 5},
  "ancestors": ["OBJ-QC", "OBJ-QPU", "OBJ-CHIP", "OBJ-Q1", "OBJ-SQUID"],
  "ports": [{"id": "PORT-JJA-IC", "current_revision_id": "PREV-..."}],
  "model_contracts": [{"id": "MC-JJA-IC", "current_revision_id": "MCREV-..."}],
  "drawings": [{"id": "DWG-SQ01-D-002", "current_revision_id": "REV-..."}],
  "measurements": [{"id": "MEA-...", "kind": "spectroscopy"}],
  "provenance": {"complete": true, "missing": []}
}
```

### 2.2 需求与分配

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| `POST` | `/requirements` | 新增需求 | architect |
| `GET` | `/requirements` | 需求列表 | 项目成员 |
| `POST` | `/requirements/{id}/revisions` | 新增需求修订 | architect |
| `POST` | `/requirement-revisions/{id}/review` | 核验需求修订 | reviewer |
| `POST` | `/requirement-revisions/{id}/allocations` | 分配需求并生成依赖边 | architect |
| `GET` | `/requirements/{id}` | 需求、修订与分配 | 项目成员 |
| `POST` | `/configurations` | 新建设计/制造/测试配置 | architect |
| `GET` | `/configurations` | 配置列表 | 项目成员 |
| `POST` | `/bom-items` | 新增 BOM 项；校验项目一致、重复行与循环引用 | architect |
| `GET` | `/bom-items` | 按配置查询 BOM | 项目成员 |

### 2.3 端口、连接与内部传递

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| `POST` | `/ports` | 新增端口 | architect |
| `GET` | `/ports` | 端口列表 | 项目成员 |
| `POST` | `/ports/{port_id}/revisions` | 新增端口修订 | architect |
| `POST` | `/port-revisions/{revision_id}/review` | 核验端口修订 | reviewer |
| `GET` | `/ports/{port_id}` | 端口与修订历史 | 项目成员 |
| `POST` | `/connections` | 建立跨对象连接 | architect |
| `POST` | `/internal-transfers` | 建立模块内部传递 | architect |
| `GET` | `/interfaces` | 合同、连接、传递总览 | 项目成员 |
| `GET` | `/interfaces/stale` | 版本过期的连接/传递 | 项目成员 |

**`POST /ports` 请求：**

```json
{
  "id": "PORT-CHIP-XY-IN",
  "object_id": "OBJ-CHIP",
  "name": "CHIP.XY_IN",
  "direction": "input",
  "medium": "microwave",
  "quantity": "voltage",
  "unit": "V",
  "reference_plane": "芯片焊盘参考面",
  "temperature_min_k": 0.01,
  "temperature_max_k": 0.05,
  "power_min_dbm": -140,
  "power_max_dbm": -80,
  "frequency_min_hz": 4000000000,
  "frequency_max_hz": 8000000000
}
```

**`POST /connections` 请求：**

```json
{
  "id": "CONN-XY-03",
  "from_port_revision_id": "PREV-...",
  "to_port_revision_id": "PREV-...",
  "note": "封装到芯片 XY 输入"
}
```

服务端校验：两端修订为当前已核验；方向可对接；介质/物理量/单位一致；不属于同一对象。

### 2.4 模型合同与交付边

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| `POST` | `/model-contracts` | 新增模型合同 | architect |
| `GET` | `/model-contracts` | 按项目查询合同（含归属对象与当前修订） | 项目成员 |
| `POST` | `/model-contracts/{id}/revisions` | 新增合同修订 | architect |
| `POST` | `/model-contract-revisions/{id}/review` | 核验合同修订 | reviewer |
| `POST` | `/delivery-edges` | 建立模型交付边 | architect |
| `GET` | `/delivery-edges` | 按项目查询交付边（含合同/对象名称解析） | 项目成员 |
| `POST` | `/delivery-edges/{id}/verify` | 核验交付边 | reviewer |
| `GET` | `/model-contracts/{id}` | 合同与交付链 | 项目成员 |
| `GET` | `/delivery-chains` | 查询交付链 | 项目成员 |

### 2.5 设计交付 D

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| `POST` | `/design-deliveries` | 新建设计交付 | chip_designer |
| `POST` | `/design-deliveries/{id}/revisions` | 上传交付修订与文件 | chip_designer |
| `GET` | `/design-deliveries/{id}` | 交付详情与文件 | 项目成员 |
| `POST` | `/design-delivery-revisions/{id}/validate` | 文件/语义核验 | reviewer |
| `GET` | `/design-delivery-revisions/{id}/checks` | 核验项与结果 | 项目成员 |
| `GET` | `/design-delivery-revisions/{id}/inspection` | DXF/GDS 自动解析单位、图层、TOPCELL；DWG 标记不支持 | 项目成员 |
| `POST` | `/design-delivery-revisions/{id}/auto-check` | 生成 source/units/layers/topcell 自动检查建议 | 项目成员 |
| `GET` | `/design-delivery-revisions/{id}/layer-check` | 对比声明层表与 GDS 实际层号/数据类型 | 项目成员 |
| `GET` | `/design-delivery-revisions/{id}/port-check` | 对比声明端口与 GDS label/图形，含位置、side 和 direction_map | 项目成员 |
| `GET` | `/design-delivery-revisions/{id}/port-shapes` | 提取指定 GDS 端口层的 bbox、中心点、面积、side 和法向 | 项目成员 |
| `POST` | `/design-delivery-revisions/{id}/drc-check` | KLayout：width/space/area/enclosure/via 数量与阵列/孔宽与孔间距/antenna 代理/窗口 density | 项目成员 |
| `GET` | `/design-deliveries/{id}/diff` | 对比两个交付修订的文件和几何元数据 | 项目成员 |
| `GET` | `/artifacts/{sha256}/download` | 按摘要下载原始文件 | 项目成员 |

**`POST /design-deliveries/{id}/revisions`（multipart）：**

| 字段 | 类型 | 说明 |
|---|---|---|
| `external_revision` | string | 外部工具修订号 |
| `exported_at` | string | 导出时间 |
| `responsible` | string | 责任人 |
| `units` | string | 几何单位 |
| `topcell` | string | TOPCELL |
| `layer_table` | JSON 字符串 | 层号/用途/极性/工艺版本 |
| `port_list` | JSON 字符串 | 端口坐标/方向/参考面 |
| `diff_note` | string | 与上版差异 |
| `files` | file[] | GDS/DWG/层表/端口清单/PDF |

核验检查项：

```json
{
  "decision": "accept",
  "checks": {
    "source": "pass",
    "units": "pass",
    "layers": "pass",
    "topcell": "pass",
    "ports": "pass",
    "diff": "pass"
  },
  "note": "层表与端口清单一致"
}
```

缺项只阻断依赖该项的下游任务；已核验 DWG 可进入 PDF 草案流程。

### 2.6 图纸、变更与核验

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| `POST` | `/drawings` | 新增图纸 | architect |
| `GET` | `/drawings` | 图纸台账 | 项目成员 |
| `GET` | `/drawings/{id}` | 图纸详情、修订、变更、核验 | 项目成员 |
| `POST` | `/drawings/{id}/revisions` | 导入初始源文件 | architect |
| `GET` | `/drawings/{id}/revisions/{revision_id}/inspection` | 解析图纸源文件（DXF 单位/层/实体/范围；DWG 明确不支持） | 项目成员 |
| `GET` | `/drawings/{id}/revisions/{revision_id}/preview` | 可视化预览（DXF→SVG，PDF 首页→PNG；DWG/VSDX 需专业工具） | 项目成员 |
| `POST` | `/drawing-changes` | 创建变更单 | architect |
| `POST` | `/drawing-changes/{id}/deliveries` | 回传候选修订 | architect/工具 |
| `POST` | `/drawing-revisions/{id}/review` | 四项核验 | reviewer |
| `POST` | `/drawing-releases` | 创建发布记录 | reviewer |
| `POST` | `/drawing-releases/{id}/publish` | 签认并发布 | reviewer |
| `POST` | `/drawing-releases/{id}/withdraw` | 撤回发布 | reviewer |
| `GET` | `/drawings/{id}/summary-pdf` | 版本摘要 PDF | 项目成员 |
| `GET` | `/drawings/{id}/dxf-draft-pdf` | 未核验 DXF 草案 | 项目成员 |

**`POST /drawings` 请求：**

```json
{
  "project_id": "PRJ-SQ01",
  "number": "TEST-D-001",
  "title": "Rabi 测试时序",
  "kind": "test_timing",
  "object_id": "OBJ-WAVE",
  "tool_route": "测控图纸工具"
}
```

**`POST /drawing-changes` 请求：**

```json
{
  "project_id": "PRJ-SQ01",
  "drawing_id": "DWG-TEST-D-001",
  "base_revision_id": "REV-0001",
  "scope": "timing",
  "reason": "调整读出窗口，复核 Rabi 脉冲仿真",
  "affected_refs": [
    {"type": "port", "id": "PORT-ACQ-READ-IN"},
    {"type": "simulation_run", "id": "SIM-RABI-001"}
  ]
}
```

**`POST /drawing-revisions/{id}/review` 请求：**

```json
{
  "decision": "accept",
  "checks": {
    "source": true,
    "units": true,
    "geometry": true,
    "interfaces": true
  },
  "note": "图号、修订、单位、图层已核对"
}
```

**`POST /drawing-releases` 请求：**

```json
{
  "drawing_id": "DWG-TEST-D-001",
  "source_revision_id": "REV-0002",
  "input_baseline_id": "BL-0001",
  "tool_id": "TOOL-CAD-001",
  "tool_version": "2026"
}
```

发布前服务端检查：源修订已核验、基线已冻结、来源链完整、审核人有权限。通过后由 CAD 作业生成 PDF，登记 `pdf_artifact_sha` 和签认人。

### 2.6.1 测试配方

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| `GET` | `/test-recipes` | 配方列表 | 项目成员 |
| `POST` | `/test-recipes` | 新增配方 | architect |
| `GET` | `/test-recipes/{id}` | 配方与修订历史 | 项目成员 |
| `POST` | `/test-recipes/{id}/revisions` | 新增配方修订 | architect |
| `POST` | `/test-recipe-revisions/{id}/review` | 核验配方修订 | reviewer |

**`POST /test-recipes` 请求：**

```json
{
  "id": "RCP-RABI-001",
  "project_id": "PRJ-SQ01",
  "name": "Rabi 时序配方",
  "object_id": "OBJ-WAVE",
  "kind": "rabi"
}
```

**`POST /test-recipes/{id}/revisions` 请求：**

```json
{
  "content": {
    "steps": [
      {"name": "drive", "duration_ns": 200, "amplitude": 0.5},
      {"name": "readout", "duration_ns": 300}
    ]
  },
  "drawing_revision_id": "REV-TEST-D-001-A"
}
```

配方修订引用精确图纸修订；图纸更新后，旧配方需复核或标记取代。

### 2.7 基线与发布清单

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| `POST` | `/input-baselines` | 创建草稿基线 | architect |
| `POST` | `/input-baselines/{id}/items` | 添加基线项 | architect |
| `POST` | `/input-baselines/{id}/freeze` | 冻结基线 | reviewer |
| `GET` | `/input-baselines/{id}` | 基线详情 | 项目成员 |
| `POST` | `/release-manifests` | 创建发布清单 | reviewer |
| `POST` | `/release-manifests/{id}/items` | 纳入新产物 | reviewer |
| `POST` | `/release-manifests/{id}/sign` | 签认 | reviewer |
| `POST` | `/release-manifests/{id}/publish` | 发布 | reviewer |

**冻结基线请求：**

```json
{
  "project_id": "PRJ-SQ01",
  "configuration_id": "CFG-SQ01-DESIGN",
  "state": "design",
  "note": "SQ-01 首版 PDF 发布输入",
  "items": [
    {"entity_type": "requirement", "entity_id": "REQ-SQ01-F01", "revision_id": "RREV-0001"},
    {"entity_type": "object", "entity_id": "OBJ-JJA", "revision_id": "OREV-0001"},
    {"entity_type": "port", "entity_id": "PORT-CHIP-XY-IN", "revision_id": "PREV-0001"},
    {"entity_type": "drawing", "entity_id": "DWG-TEST-D-001", "revision_id": "REV-0002",
     "artifact_sha": "..."}
  ]
}
```

冻结后基线项不可修改；新输入必须创建新基线。

### 2.8 作业、仿真与基准

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| `GET` | `/tools` | 工具能力清单 | 项目成员 |
| `POST` | `/tools` | 注册工具 | admin |
| `GET` | `/cad/adapter` | CAD 适配器可用性、可执行文件、参数和格式 | 项目成员 |
| `POST` | `/jobs/{id}/execute-cad` | 执行已配置 CAD 适配器；未配置时作业阻塞 | admin/reviewer |
| `POST` | `/jobs` | 创建作业 | 按类型 |
| `GET` | `/jobs/{id}` | 作业状态、错误、日志 | 项目成员 |
| `POST` | `/jobs/{id}/cancel` | 取消作业 | 提交人/admin |
| `GET` | `/jobs/{id}/events` | 作业事件 | 项目成员 |
| `POST` | `/simulation-runs` | 创建仿真运行 | sim_engineer |
| `GET` | `/simulation-runs/{id}` | 运行详情 | 项目成员 |
| `GET` | `/simulation-runs` | 运行列表 | 项目成员 |
| `POST` | `/benchmark-cases` | 创建基准算例 | sim_engineer |
| `POST` | `/benchmark-cases/{id}/approve` | 批准基准 | reviewer |
| `POST` | `/benchmark-cases/{id}/run` | 复算基准 | sim_engineer |

**`POST /jobs` 请求：**

```json
{
  "project_id": "PRJ-SQ01",
  "type": "cad_pdf",
  "tool_id": "TOOL-CAD-001",
  "input_baseline_id": "BL-0001",
  "input_sha256": "...",
  "parameters": {
    "drawing_revision_id": "REV-0002",
    "output_format": "pdf"
  },
  "idempotency_key": "cad:REV-0002:BL-0001:TOOL-CAD-001:2026"
}
```

**响应：**

```json
{
  "job_id": "JOB-0001",
  "status": "queued",
  "created_at": "2026-12-10T03:00:00Z"
}
```

**`GET /jobs/{id}`：**

```json
{
  "id": "JOB-0001",
  "type": "cad_pdf",
  "status": "blocked",
  "error_code": "TOOL_BLOCKED",
  "error_message": "CAD 执行节点未授权或许可证不可用",
  "input_baseline_id": "BL-0001",
  "created_at": "2026-12-10T03:00:00Z",
  "started_at": null,
  "finished_at": null
}
```

**`POST /simulation-runs` 请求：**

```json
{
  "project_id": "PRJ-SQ01",
  "object_id": "OBJ-Q1",
  "contract_revision_id": "MCREV-Q1-F01-0001",
  "kind": "transmon",
  "parameters": {
    "EJ_GHz": 15.0,
    "EC_GHz": 0.25,
    "ng": 0.0,
    "ncut": 30,
    "levels": 4
  },
  "units": {
    "EJ_GHz": "EJ/h in GHz",
    "EC_GHz": "EC/h in GHz"
  }
}
```

响应返回 `run_id`、`input_sha256`、`status`；同输入键返回已有运行。

### 2.9 样品与测次

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| `POST` | `/samples` | 登记样品 | test_engineer |
| `GET` | `/samples` | 样品列表 | 项目成员 |
| `POST` | `/measurement-runs` | 导入测次与原始文件 | test_engineer |
| `GET` | `/measurement-runs/{id}` | 测次详情 | 项目成员 |
| `GET` | `/measurement-runs` | 按样品/对象查询 | 项目成员 |
| `POST` | `/measurement-runs/{id}/fits` | 新增拟合 | test_engineer |
| `POST` | `/fit-results/{id}/review` | 核验拟合 | reviewer |
| `POST` | `/calibration-records` | 登记标定 | test_engineer |
| `POST` | `/calibration-records/{id}/approve` | 批准标定 | reviewer |
| `GET` | `/measurement-runs/{id}/comparison` | 条件匹配与预测—实测对照 | 项目成员 |
| `POST` | `/measurement-runs/{id}/comparison` | 应用温度/功率/磁通偏移和参考面映射后再对照 | 项目成员 |

**`POST /measurement-runs`（multipart）：**

| 字段 | 说明 |
|---|---|
| `sample_id` | 样品 |
| `object_id` | 测试对象（必须是样品模块子树） |
| `kind` | spectroscopy/s21/rabi/t1/t2/t2echo/other |
| `measured_at` | 带时区 ISO 8601 |
| `temperature_k` | 必填，> 0 |
| `power_dbm` | 建议必填；首版允许空但界面提示 |
| `flux_phi0` | 可选工作点磁通，写入 `measurement_conditions` |
| `reference_plane` | 参考面 |
| `drawing_revision_id` | 可选，必须是已核验修订 |
| `simulation_run_id` | 可选，必须同对象且已完成 |
| `file` | 原始文件，按 SHA-256 保存 |

**对照响应：**

```json
{
  "measurement_id": "MEA-0001",
  "simulation_run_id": "SIM-0001",
  "condition_match": {
    "temperature_k": true,
    "power_dbm": false,
    "flux_phi0": true,
    "reference_plane": true
  },
  "mapping_required": ["power_dbm"],
  "comparison_allowed": false,
  "note": "条件不一致或缺失，需先完成条件映射"
}
```

### 2.10 变更影响与来源链

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| `POST` | `/change-requests` | 创建通用变更单 | architect |
| `GET` | `/change-requests` | 按项目查询变更单 | 项目成员 |
| `GET` | `/change-requests/{id}` | 变更单详情 | 项目成员 |
| `POST` | `/change-requests/{id}/impact` | 计算影响 | architect |
| `GET` | `/impact-assessments?change_id=` | 按变更单查询影响评估历史 | 项目成员 |
| `GET` | `/impact-assessments/{id}` | 影响清单 | 项目成员 |
| `POST` | `/impact-assessments/{id}/confirm` | 确认影响 | reviewer |
| `POST` | `/impact-items/{id}/override` | 工程师改判 | reviewer |
| `GET` | `/provenance/{type}/{id}` | 来源链 | 项目成员 |
| `GET` | `/provenance/coverage` | 覆盖率报告 | reviewer |
| `GET` | `/audit-events` | 审计查询 | admin/reviewer |

**`POST /change-requests` 请求：**

```json
{
  "project_id": "PRJ-SQ01",
  "change_type": "parameter",
  "entity_type": "object",
  "entity_id": "OBJ-JJA",
  "base_revision_id": "OREV-0001",
  "scope": "Ic",
  "reason": "JJ-A 实测 Ic 更新，校准 SQUID 模型",
  "affected_refs": [
    {"type": "model_contract", "id": "MC-JJA-IC"},
    {"type": "simulation_run", "id": "SIM-SQUID-001"}
  ]
}
```

**影响响应：**

```json
{
  "assessment_id": "IMP-0001",
  "change_id": "CHG-0001",
  "status": "calculated",
  "items": [
    {
      "target_type": "simulation_run",
      "target_id": "SIM-SQUID-001",
      "classification": "recompute",
      "causal_path": ["OBJ-JJA.Ic", "MC-JJA-IC", "DE-JJA-SQUID", "MC-SQUID-EJ"],
      "reason": "结临界电流变化改变 SQUID 有效 EJ"
    },
    {
      "target_type": "drawing",
      "target_id": "DWG-SQ01-D-001",
      "classification": "valid",
      "causal_path": [],
      "reason": "外部 GDS 与 PDF 几何未改变"
    }
  ]
}
```

**来源链响应：**

```json
{
  "output": {"type": "drawing_release", "id": "REL-0001"},
  "chain": [
    {"type": "input_baseline", "id": "BL-0001"},
    {"type": "drawing_revision", "id": "REV-0002", "artifact_sha": "..."},
    {"type": "tool", "id": "TOOL-CAD-001", "version": "2026"},
    {"type": "approval", "id": "USR-0007", "at": "2026-12-10T04:00:00Z"}
  ],
  "complete": true,
  "missing": []
}
```

### 2.11 审计与健康

| 方法 | 路径 | 说明 | 权限 |
|---|---|---|---|
| `GET` | `/health` | 健康检查 | 公开/内网 |
| `GET` | `/version` | 版本与构建信息 | 公开/内网 |
| `GET` | `/audit-events` | 审计查询 | admin/reviewer |
| `GET` | `/audit-events/{id}` | 审计详情 | admin/reviewer |

---

## 3. 关键流程示例

### 3.1 对象 + 端口 + 连接

```text
POST /objects                        → 201 OBJ-CHIP
POST /objects/OBJ-CHIP/revisions     → 201 OREV-0001（candidate）
POST /object-revisions/OREV-0001/review → 201 核验通过（current）

POST /ports                          → 201 PORT-CHIP-XY-IN（candidate）
POST /port-revisions/PREV-.../review → 201 核验通过（current）
POST /ports                          → 201 PORT-PKG-XY-EXT（candidate）
POST /port-revisions/PREV-.../review → 201 核验通过（current）

POST /connections                    → 201 CONN-XY-03
```

### 3.2 设计交付核验

```text
POST /design-deliveries                         → DLV-SQ01-001
POST /design-deliveries/DLV.../revisions        → DREV-0001（candidate）
POST /design-delivery-revisions/DREV.../validate → 核验记录
POST /design-delivery-revisions/DREV.../validate（accept） → verified
```

缺 GDS 时：`validate` 可对单位/端口通过，但 `layers`/`topcell` 为 `fail` 或 `na`；依赖掩膜的任务返回 `TOOL_BLOCKED`。

### 3.3 图纸新增、变更、核验、发布

```text
POST /drawings                                  → DWG-TEST-D-001
POST /drawings/DWG.../revisions                 → REV-0001（candidate）
POST /drawing-revisions/REV-0001/review         → verified
POST /drawing-changes                           → CHG-0001（awaiting_delivery）
POST /drawing-changes/CHG-0001/deliveries       → REV-0002（candidate）
POST /drawing-revisions/REV-0002/review         → verified
POST /input-baselines                           → BL-0001
POST /input-baselines/BL-0001/freeze            → frozen
POST /drawing-releases                          → REL-0001（draft）
POST /drawing-releases/REL-0001/publish         → published（含 PDF 摘要）
```

### 3.4 作业轮询

```text
POST /jobs            → 202 {"job_id":"JOB-0001","status":"queued"}
GET  /jobs/JOB-0001   → 200 status=running
GET  /jobs/JOB-0001   → 200 status=completed，outputs=[...]
```

推荐客户端指数退避轮询；服务端可提供 webhook（后续版本）。

### 3.5 仿真运行

```text
POST /simulation-runs → 202 {"run_id":"SIM-0001","status":"queued"}
GET  /simulation-runs/SIM-0001 → 200 completed，result、solver_version、input_sha256
```

同步快速算例可直接返回 `201` + `completed`；长算例返回 `202` + `run_id`。

### 3.6 测次导入与对照

```text
POST /samples                         → SMP-SQ01-A01
POST /measurement-runs                → MEA-0001（recorded）
POST /measurement-runs/MEA-0001/fits  → FIT-0001（candidate）
POST /fit-results/FIT-0001/review     → verified
GET  /measurement-runs/MEA-0001/comparison → 条件匹配与对照
```

### 3.7 影响评估

```text
POST /change-requests                 → CHG-0001
POST /change-requests/CHG-0001/impact → IMP-0001（calculated）
GET  /impact-assessments/IMP-0001     → items + causal_path
POST /impact-assessments/IMP-0001/confirm → confirmed
```

---

## 4. 工具合同

### 4.1 ToolManifest

工具注册时提交：

```json
{
  "id": "TOOL-CAD-001",
  "name": "AutoCAD Core Console",
  "version": "2026",
  "environment": "Windows Server 2022",
  "license": "floating-seat",
  "capabilities": ["dwg-to-pdf", "dxf-to-pdf"],
  "input_schema": "drawing-revision-v1",
  "output_schema": "pdf-release-artifact-v1",
  "error_codes": ["TOOL_UNAVAILABLE", "INVALID_SOURCE", "RENDER_FAILED"]
}
```

### 4.2 RunRequest

平台向 worker 下发：

```json
{
  "job_id": "JOB-0001",
  "type": "cad_pdf",
  "object_id": "OBJ-CHIP",
  "input_baseline_id": "BL-0001",
  "source_revision_id": "REV-0002",
  "artifact_sha256": "...",
  "units": "mm",
  "parameters": {"output_format": "pdf"},
  "idempotency_key": "cad:REV-0002:BL-0001:TOOL-CAD-001:2026"
}
```

### 4.3 RunResult

```json
{
  "job_id": "JOB-0001",
  "status": "completed",
  "tool_version": "2026",
  "outputs": [
    {"role": "pdf", "sha256": "...", "filename": "TEST-D-001_R2.pdf"}
  ],
  "logs_sha256": "...",
  "checks": {"units": "pass", "layers": "pass"},
  "error": null
}
```

### 4.4 失败与阻塞

```json
{
  "job_id": "JOB-0001",
  "status": "blocked",
  "error": {
    "code": "TOOL_UNAVAILABLE",
    "message": "AutoCAD 许可证不可用",
    "retryable": true
  }
}
```

平台保留输入清单和错误，不生成结果；条件恢复后由同一幂等键重试或新键重提。

---

## 5. 非功能行为

### 5.1 文件上传

- 单文件 ≥ 100 MiB；流式写入临时文件。
- 边写边算 SHA-256；超限返回 `413 PAYLOAD_TOO_LARGE`。
- 同摘要不重复存储；原文件不可覆盖。
- 支持 `multipart/form-data`；大文件可分片（后续版本）。

### 5.2 查询性能

- 列表分页；详情按需加载。
- 对象树/追溯查询使用递归 CTE。
- 结构/图纸元数据查询 P95 ≤ 2 秒（500 对象/2,000 关系/200 图纸/10 并发）。
- 文件传输和求解时间不计入该指标。

### 5.3 长任务

- 返回 `202` + `job_id`；客户端轮询或订阅。
- 作业状态持久化；重启后可解释。
- 失败重试生成新记录，不覆盖旧日志。
- 工具不可用返回 `blocked`，不返回伪造成功。

### 5.4 审计

- 所有写操作记录 `audit_events`。
- 发布/撤回/权限变更必须单独记录。
- 审计查询按人、对象、时间、动作过滤。

---

## 6. OpenAPI 与契约测试

- `openapi.yaml` 是接口的机器可读源；本文是语义说明。
- CI 中执行：
  - OpenAPI schema 校验；
  - 请求/响应示例校验；
  - 后端路由与 OpenAPI 路径一致性检查；
  - 前端类型生成或契约测试。
- 破坏性变更升 `/v2`；新增可选字段不升版本。

---

## 7. 开放问题

1. 作业完成通知：轮询、webhook 还是消息订阅；首版建议轮询 + 可选 webhook。
2. 大文件是否需要断点续传；100 MiB 首版可单请求完成。
3. 发布签认是否需要 PDF 数字签名；首版记录审批人 + 文件摘要。
4. 影响评估是否支持“批量变更”一次评估多个实体；首版按单变更。
5. 审计查询是否需要导出；首版仅分页查询。

---

**文档结束**
