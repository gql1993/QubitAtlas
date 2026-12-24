# QubitAtlas｜实施状态与验收证据

> 本页保留 2026-12-12 的历史快照。新版场求解、试验 GDS、测次及本机发布记录的核对见[2026-12-13 工程待办与验收核对](06-sq01-engineering-gaps.md)。

**对应设计：** 《系统架构设计 V0.2》第 13 章验收要求映射  
**实现位置：** `platform/app/v2/`、`platform/static/v2/`、`platform/migrations/`  
**更新日期：** 2026-12-12

本文把设计验收项逐条对应到已实现的接口、工作台页面、测试与运行脚本，便于评审时快速定位证据，同时明确仍需外部条件的工作。

## 1. 总体状态

- 目标模型 56 张表、Alembic 迁移 0001–0008 已落地；SQLite 开发库与 PostgreSQL 16 生成 DDL 均通过测试。
- `/v1` API 覆盖对象、需求、配置/BOM、端口/连接、模型合同/交付链、图纸全生命周期、设计交付与 DRC、仿真、基准、样品/测次/拟合/标定、影响分析、作业、审计与来源链。
- V0.2 工作台共 14 个页签，浏览器 E2E 覆盖全部主流程。
- 当前完整测试集 **115 项通过**；浏览器 E2E 1 条主流程通过（含真实登录与 reviewer 门禁）。
- 本地样例库已导入 14 张真实单比特图纸候选（DXF/DWG/VSDX/PDF）、8 个试验配方、5 条指标需求、6 个参数、4 个对象定义、14 条 BOM 和 1 个 001T 多文件设计交付。
- 图纸页顶部为缩略图画廊，选中即显示大图预览：DXF 服务端渲染 SVG、PDF 首页渲染 PNG；对象列表按六级层级缩进。
- 已在本机 Windows 上用 EDB PostgreSQL 16.16 便携实例完成 0001→0008 实际迁移、审计触发器和功能冒烟（2026-12-12）。
- 已实现本地用户名/密码登录、短期签名 token、LDAP/AD 组映射与 principal 自动登记；真实目录联调需单位提供地址与测试账号。
- 仍依赖外部条件的验收项：真实 SQ-01 测次数据、授权 CAD 工位、真实 AD/LDAP 目录、生产 PostgreSQL 容量/高可用验证与 30 天可用性统计。

## 2. 工作台页签

| 页签 | 主要能力 |
|---|---|
| 总览 | 单比特芯片拓扑、工程规模、可预览图纸缩略图、工程闭环；点击对象进入追溯 |
| 工程对象 | 对象新增、修订历史、候选核验、追溯（端口/合同/图纸/仿真/测次/依赖/来源链） |
| 接口 | 创建端口、核验修订、跨对象连接、内部传递、过期标记 |
| 模型交付 | 合同创建/核验、交付边建立/核验、交付链展示 |
| 图纸 | 新图、初始源文件、变更单、变更回传、四项核验、基线冻结、PDF 上传、发布、撤回 |
| 试验配方 | 配方创建、内容 JSON、图纸依据、候选修订与核验 |
| 设计交付 | 交付台账、多文件修订、DXF/GDS 解析、自动核验、层表/端口比对、GDS DRC、六项核验与核验记录 |
| 仿真 | scqubits Transmon / QuTiP Rabi，同步或排队异步执行 |
| 基准 | 算例创建、批准、复算与 1% 相对偏差 |
| 测次 | 样品/测次、附加条件、预测—实测对照与条件映射、拟合登记与核验 |
| 参数 | 参数字典、量纲/单位、来源、裁决、标定记录与批准 |
| 需求与 BOM | 需求修订/核验/分配、配置、BOM、对象定义模板与实例 |
| 变更影响 | 变更单、影响计算、三分类与因果路径、确认、人工改判、审计 |
| 作业 | 队列、状态/错误、参数、事件时间线、取消、重试、超时恢复 |
| 审计 | 审计事件过滤查询、已发布结果来源链覆盖率 |

## 3. 验收项对应

| 验收要求 | 状态 | 实现与证据 |
|---|---|---|
| 六级对象新增、修订、查询、追溯 | 已实现 | `/v1/objects`、`/v1/objects/{id}/revisions`、`/children`、`/trace`；`test_v2_backbone.py`、`test_v2_master_data.py` |
| 约瑟夫森结→SQUID→单比特→芯片→QPU→整机的模型交付链 | 已实现 | `/v1/model-contracts`、`/delivery-edges`、`/delivery-chains`；`test_v2_backbone.py`、`test_golden_cases.py` |
| XY 输入链与读出输出链的跨分系统端口链 | 已实现 | `/v1/ports`、`/connections`、`/internal-transfers`、`/interfaces`、`/interfaces/stale`；fixtures 与 `test_v2_backbone.py` |
| 不少于 3 类图纸/外部交付登记与版本管理 | 已实现 | 8 类图纸类型、`/design-deliveries` 与多文件修订；工作台图纸/设计交付页 |
| 新图建立 + 现有图变更的端到端演示 | 已实现 | 图纸页完整流程；`scripts/e2e_ui_smoke.py` |
| SHA-256 保存、候选未核验不得发布 | 已实现 | 内容寻址存储、发布前来源链校验；`test_v2_storage.py`、`test_v2_api.py` |
| 专业工具生成几何 PDF 后签认 | 部分实现 | CAD 适配器骨架、参数向量执行、`cad_station_check.py`、工位接入手册、手工 PDF 上传、发布/撤回与审计；真实 AutoCAD 授权工位属外部条件 |
| 不少于 2 类量子模型求解 | 已实现 | scqubits Transmon、QuTiP Rabi；`test_v2_simulation.py`、工作台仿真页 |
| 3 个基准算例、相对偏差 ≤ 1% | 已实现 | 夹具载入 3 个已批准算例；`test_v2_benchmark.py` |
| 运行保存输入、单位、来源、求解器版本、结果 | 已实现 | `SimulationRun` + 输入快照；仿真页详情 |
| 无实测标定明确标记模型预测 | 已实现 | `calibration_status` 徽标与测次/仿真页面 |
| 至少 1 组真实 SQ-01 测次 | 部分实现 | 平台支持测次/原始文件/条件/拟合/对照；新增 CSV 导入工具（`import_measurement_v2.py`）与明确标注的合成演示数据；真实数据仍需现场导出 |
| 4 类变更输出因果影响清单 | 已实现 | `/change-requests/{id}/impact`；4 个黄金案例测试；影响页 |
| 已发布结果来源链覆盖率 100% | 已实现 | `/provenance/coverage`、发布前完整性检查；审计页与 `test_v2_api.py` |
| 500 对象/2,000 关系/10 并发 P95 ≤ 2 s | 开发机验证 | `scripts/load_test_v2.py`；SQLite 参考 P95 见 README。PostgreSQL 16 已完成迁移与功能冒烟（`postgres_local.py`、`postgres_smoke.py`），生产容量压测仍属外部条件 |
| 单文件 ≥ 100 MiB 上传与摘要校验 | 已实现 | 流式上传；`scripts/upload_100mb_check.py`、`test_v2_storage.py` |
| 长任务唯一作业号、状态与错误记录 | 已实现 | 作业状态机、幂等键、事件时间线、取消/重试/恢复；`test_v2_jobs.py`、`test_v2_job_driven.py` |
| 30 天可用性 ≥ 99.5% | 部分实现 | `GET /v1/ready`、`scripts/availability_probe.py` 采样与报告、备份/恢复与 CI 已就绪；真实 30 天统计需按目标窗口运行 |
| 发布、撤销、权限与审计 | 已实现 | 静态 token + 本地登录/LDAP 组映射、RBAC、发布/撤回、append-only 审计；`test_v2_auth.py`、`test_v2_auth_login.py`、迁移 0007/0008 |

## 4. 质量证据

```powershell
cd platform
python -m pytest -q          # 103 passed
python scripts/e2e_ui_smoke.py
python scripts/backup_v2.py backup --out backups/2026-12-12 --include-data
python scripts/postgres_rehearsal.py   # 需要 PostgreSQL 与 PLATFORM_POSTGRES_URL
```

- 迁移：空库升级、旧库 `legacy_*` 保留与回填、0008 升降级、PostgreSQL DDL 编译。
- 审计：`audit_events` 由数据库触发器保护为 append-only。
- 备份：SQLite 在线备份、摘要校验、可选文件库复制；PostgreSQL 走 `pg_dump/pg_restore`。
- PostgreSQL：`scripts/postgres_local.py` 可下载/初始化/启停便携实例并执行 `postgres_rehearsal.py` + `postgres_smoke.py`；2026-12-12 实测 0008、57 张表、审计触发器与种子数据功能冒烟均通过。
- 本地 CI：`scripts/ci_local.py` 跨平台运行 pytest、JS 语法、CI YAML、E2E 与可选 PostgreSQL 演练。
- CI：`.github/workflows/ci.yml` 在 Ubuntu 上运行 pytest、Playwright E2E 与 PostgreSQL 16 演练。

## 5. 已知边界

- V0.2 API 与 MVP `app.main` 分开运行（默认 8766）；两者共享内容寻址文件库格式。
- 认证支持静态服务 token、本地用户登录与 LDAP/AD 目录组映射；OIDC/SSO 可沿用登录接口和角色门禁替换后端，真实目录联调仍属外部条件。
- 几何权威仍是专业 CAD 工具；平台不参数化生成 GDS，也不伪造正式出图。
- DRC 优先 KLayout，缺少 KLayout 时仅 `min_area` 可用并明确标记不支持项。
- 改判、撤回、确认等治理动作在启用认证时需要 reviewer/admin token。
