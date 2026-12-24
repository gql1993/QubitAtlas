# QubitAtlas｜超导量子工程设计与仿真平台详细设计包

**英文名：** QubitAtlas  
**版本：** V0.1 评审稿  
**日期：** 2026-12-10  
**上游依据：** 《超导量子工程设计与仿真平台-系统架构设计-V0.2》  
**状态：** 提交评审

本目录把 V0.2 架构展开为可实现的详细设计。目标是让后端、前端、CAD 集成、求解器和测试人员可以按同一套表结构、接口和验收数据并行工作。

## 一、文件索引

本机 SQ-01 的最新核对见[实施记录与剩余工作](07-sq01-execution.md)，附可复算案例和 34 项实施进展。原始范围与验收条件见[工程待办与验收核对](06-sq01-engineering-gaps.md)。

| 文件 | 内容 | 主要读者 |
|---|---|---|
| [01-data-model.md](01-data-model.md) | 实体目录、核心表字段、状态机、不变量、索引与查询模式 | 后端、数据库、系统架构 |
| [schema.sql](schema.sql) |  PostgreSQL 目标 DDL，可直接建库评审 | 后端、DBA |
| [02-api.md](02-api.md) | `/v1` 接口约定、端点目录、请求/响应示例、权限与错误码 | 前端、后端、工具集成 |
| [openapi.yaml](openapi.yaml) | 核心资源的 OpenAPI 3.1 机器可读规范 | 前端、工具集成、契约测试 |
| [03-migrations.md](03-migrations.md) | Alembic 迁移策略、阶段脚本、旧数据映射、回滚与测试 | 后端、运维 |
| [04-golden-cases.md](04-golden-cases.md) | 四个黄金变更案例的输入、期望影响清单和验收断言 | 测试、系统工程、评审 |
| [05-implementation-status.md](05-implementation-status.md) | 验收项到接口/页面/测试/脚本的实施状态映射与已知边界 | 评审、项目管理、测试 |
| [architecture-overview.html](architecture-overview.html) | 单页软件架构总览：上下文、模块、数据、运行流、部署与边界 | 评审、研发、运维 |
| [cad-station-runbook.md](cad-station-runbook.md) | Windows CAD 工位接入、包装脚本、验收步骤与常见失败 | CAD 管理员、运维 |
| [fixtures/sq01-golden-cases.json](fixtures/sq01-golden-cases.json) | 黄金案例的样例数据与期望结果 | 测试、演示 |

## 二、阅读顺序

1. **架构评审：** 先读 V0.2 第 3、5、6、8 章，再读本目录 `01-data-model.md` 和 `02-api.md`。
2. **数据库评审：** 直接看 `schema.sql`，对照 `01-data-model.md` 的实体目录和不变量。
3. **接口评审：** 看 `02-api.md` 的端点目录和示例，再用 `openapi.yaml` 做契约校验。
4. **实施评审：** 看 `03-migrations.md` 的阶段划分和旧数据映射。
5. **验收评审：** 看 `04-golden-cases.md`，确认四个案例的期望清单是否完整。
6. **实施评审：** 看 `05-implementation-status.md`，逐条核对验收项对应的接口、页面与测试证据。

## 三、设计约定

### 3.1 标识

- 所有业务 ID 由应用生成，使用“前缀 + 时间/随机串”，例如 `OBJ-...`、`REV-...`、`DWG-...`、`JOB-...`。
- ID 全局唯一、永不复用；数据库使用 `varchar(80)`。
- 修订号 `revision_no` 在每个聚合内单调递增，不跨聚合复用。

### 3.2 时间与数值

- 所有时间使用 UTC `timestamptz`；界面按用户时区显示。
- 物理量使用 `double precision`；单位单独存储，不把单位拼进数值。
- 金额、计数等需要精确值的字段使用 `numeric`；首版暂无金额字段。

### 3.3 状态

- 数据库状态值使用 ASCII 小写，例如 `candidate`、`verified`、`published`。
- 中文名称只在前端和文档中映射，不进入数据库约束。
- 状态迁移由服务层统一实现；数据库用 `CHECK` 约束兜底。

### 3.4 JSON 使用

- `jsonb` 只用于结构不固定或需要整体保存的内容：模型参数、条件、检查项、因果路径、影响明细。
- 需要过滤、排序、唯一约束的字段必须提升为独立列，不埋在 JSON 中。
- JSON 写入前由 Pydantic schema 校验；数据库不承担业务 schema 校验。

### 3.5 不可变与软状态

- 修订表（`*_revisions`）只插入，不更新内容；状态变化通过新记录或状态列完成。
- 已发布记录、审计事件、原始文件不做物理删除。
- 草稿和临时文件可按保留策略清理，但必须先确认未被引用。

### 3.6 数据库目标

- 生产目标：PostgreSQL 15+。
- 开发/演示：SQLite 3.35+，通过 SQLAlchemy 类型映射兼容；不使用 PostgreSQL 专有类型（如 `ENUM`、`ARRAY`、`tsvector`）。
- DDL 以 PostgreSQL 为准；SQLite 差异见 `03-migrations.md`。

## 四、与 V0.2 的对应关系

| V0.2 章节 | 详细设计位置 |
|---|---|
| 3 设计原则与关键决策 | `01-data-model.md` 第 2、7 节；`02-api.md` 第 2 节 |
| 4 总体架构 | `README.md` 第 3 节；`03-migrations.md` 第 2 节 |
| 5 工程数据模型 | `01-data-model.md` 全文；`schema.sql` |
| 6 模块划分 | `01-data-model.md` 第 3 节；`02-api.md` 第 4 节 |
| 7 关键流程 | `02-api.md` 第 5 节；`03-migrations.md` 第 4 节 |
| 8 变更影响 | `04-golden-cases.md`；`schema.sql` 的依赖/影响表 |
| 9 数据架构 | `01-data-model.md` 第 8 节；`schema.sql` |
| 10 部署架构 | `03-migrations.md` 第 2 节 |
| 11 接口设计 | `02-api.md`；`openapi.yaml` |
| 12 非功能设计 | `02-api.md` 第 3 节；`03-migrations.md` 第 6 节 |
| 13 验收映射 | `04-golden-cases.md` 第 5 节 |

## 五、本版范围与边界

**已覆盖：**

- 首版 P0 所需的对象、端口、模型合同、设计交付、图纸、基线、发布、作业、仿真、测次、依赖与影响、审计。
- 四个黄金变更案例的数据设计和期望清单。
- 从当前 `platform/` SQLite 结构到目标结构的迁移路径。

**未覆盖（留给后续详细设计）：**

- 多比特、复杂封装全波、门级 Qiskit/Aer 任务的完整 schema。
- 设施、电气、暖通图纸的专用校验规则。
- 权限系统的具体实现（LDAP/SSO 对接细节）。
- 对象存储的生命周期策略和跨机房复制。
- 报表和可视化查询的物化视图设计。

## 六、评审检查清单

- [ ] 表名、ID 前缀和状态值是否与团队现有约定一致。
- [ ] `objects` / `object_revisions` 的“头指针 + 不可变修订”是否满足追溯要求。
- [ ] `design_deliveries` 的字段是否覆盖 GDS/层表/TOPCELL/单位/端口核验。
- [ ] `input_baselines` / `release_manifests` 是否避免了“发布依赖自身”。
- [ ] `dependency_edges` 的 `field_scope` 是否足够表达四类变更。
- [ ] `jobs` 的状态机和幂等键是否满足长任务恢复要求。
- [ ] `provenance_edges` 是否足以支撑来源链 100% 检查。
- [ ] `/v1` 端点是否覆盖首版演示路径。
- [ ] 迁移阶段是否能在不丢现有数据的前提下升级。
- [ ] 四个黄金案例的期望清单是否与系统工程确认。

## 七、变更控制

- 本详细设计随 V0.2 架构评审同步冻结。
- 表结构或接口的破坏性变更必须新增 ADR（架构决策记录），并更新本目录。
- `schema.sql` 是目标结构的唯一 DDL 源；`01-data-model.md` 是语义说明；两者不一致时以 `schema.sql` 为准并回写文档。
- Alembic 迁移脚本以 `03-migrations.md` 的阶段为准，不允许跳过阶段直接改生产库。

---

**文档结束**
