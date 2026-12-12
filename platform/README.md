# QubitAtlas：超导量子工程设计与仿真平台

**QubitAtlas** 是本平台的英文名；中文名保持“超导量子工程设计与仿真平台”。

本项目是正在开发的系统代码。当前可运行范围包括整机六级分解、端口修订与跨对象连接、图纸新建与变更、原生文件回传与核验登记、基础量子模型求解、样品与原始测次登记，以及 PDF 草案链路。芯片版图由外部专用工具维护，平台登记其交付与修订。

软件架构总览（单页 HTML）：[design/architecture-overview.html](../design/architecture-overview.html)。

## 启动

在 Windows PowerShell 中：

```powershell
cd 'C:\Users\Huawei\Documents\ChatGPT\工程图纸\platform'
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8765
```

浏览器打开 `http://127.0.0.1:8765/`。首次启动自动生成示例结构与图纸台账，持久数据在 `platform/data/`。如果当前 Python 环境已安装依赖，可以跳过创建虚拟环境和安装步骤。

把工作区的现有 Rabi DXF 和测量原理图登记为**未核验候选文件**：

```powershell
python scripts/import_workspace_examples.py
```

运行测试：

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

## 当前可操作路径

1. 在“整机结构”中逐层查看整机、分系统、模块、器件、组件、元件，可在现有对象下登记下一级草稿，并查看跨分支端口连接与模型交付。对象修订与审批仍待建设。
2. 在“接口合同”中登记端口方向、介质、物理量、单位、参考面和适用温度，人工核验候选修订后建立跨对象连接或模块内部传递。关系固定引用端口修订；端口更新后旧关系显示版本过期。旧结构页中的参考连接尚未迁入新版合同。
3. 在“图纸中心”新增图纸、导入原生文件；候选源修订经人工核验登记后成为当前版。修改当前版须先创建变更单，再登记专业工具回传的新修订；退回候选版时旧版仍为当前版，历史文件均可下载。文件以 SHA-256 保存，核验登记不等于正式签发。
4. 对已导入的 DXF 下载带未核验标识的草案 PDF；任意图纸可下载版本摘要 PDF。DWG/GDS 几何正式出图尚需连接授权专业工具并审核。
5. 在“仿真工作台”输入显式等效参数，通过 scqubits 计算固定 EJ Transmon 能谱，或通过 QuTiP 计算两能级 Rabi 动力学。结果、输入摘要和求解器版本保存在数据库；默认值是计算链演示值，不代表 SQ-01 实测或校准结果。
6. 在“样品与测次”登记真实样品和原始测量文件，记录测量时间、温度、功率及参考面，并可关联已核验图纸修订和相同对象的仿真运行。系统保留原件，不自动推断标定参数或验收结论。

## 单比特现有图纸样例

工作区中的单比特时序、测量原理图和框图已导入 V0.2 样例库：

```powershell
python scripts/seed_v2_demo.py
python scripts/import_sq01_drawings.py
```

导入内容：

- **14 张真实图纸候选**：Rabi/T1/T2* 时序 DXF；测量原理图 DWG/VSDX/PDF；随机基准与 T2echo 测量框图；JJ 室温/低温电学测量图；谐振腔 f_r/Q 测量图。
- **8 个试验配方**：Rabi、T1、T2*、随机基准、T2echo、JJ 室温/低温、谐振腔 f/Q，关联对应图纸修订。
- **5 条指标需求**（f_r、Q1–R1 耦合、室温 JJ 电阻、芯片宽度/厚度）与 **6 个参数**，均标注“指标要求 §6 资料值，需工程确认”。
- **4 个对象定义模板**、**14 条设计 BOM**，并把 Q1/R1/SQUID/JJ 实例关联到模板。
- **1 个 001T 多文件设计交付**：6 份 DWG 测量图包，可在设计交付页下载与核验。

真实图纸以**候选修订**导入，不在导入时伪造核验；在图纸页逐张核验后才成为当前版。图纸页顶部为缩略图画廊，选中即显示大图：DXF 服务端渲染为 SVG，PDF 首页渲染为 PNG，点击图片可打开原图；同时支持下载原件、解析单位/图层/实体数/包围盒。DWG/VSDX 会明确提示需要授权 CAD/Visio。对象列表按六级层级缩进展示。黄金案例原有的 4 张占位图已标记为“黄金案例占位”。

## 研发边界与后续工作

当前是本地开发环境，人工核验记录人由操作者填写，尚无身份认证或正式签发权限控制。新版接口连接与内部传递只登记合同字段和参数，尚无经校准的链路求解与签发。V0.2 已提供 CAD 适配器骨架和外部 PDF 回传，但真实 AutoCAD 执行仍需授权工位和参数模板；GDS 解析/层规则已接入 KLayout，DRC 规则仍不完整。图纸摘要不是几何图纸；DXF 草案没有经过比例、单位、图层、字体和尺寸工程核验。请勿用于制版或制造。

## V0.2 目标模型、迁移与黄金案例

`app/v2/` 是 V0.2 详细设计的目标实现，与现有 MVP 隔离，暂未接入 `app/main.py` 的 Web API：

- `app/v2/models.py`：56 张目标表的 SQLAlchemy 2.0 模型，兼容 SQLite 开发库和 PostgreSQL。
- `app/v2/impact.py`：基于有类型依赖边和字段范围的变更影响引擎。
- `app/v2/api.py`：最小 `/v1` API，提供变更单创建、影响计算、影响查询和对象追溯。
- `app/v2/seed.py`：把 `design/fixtures/sq01-golden-cases.json` 装入目标库，包含 3 个已批准的 scqubits/QuTiP 基准算例（偏差容差 1%）。
- `migrations/0001_target_schema`：把现有 MVP 表重命名为 `legacy_*`，创建 56 张目标表；`downgrade base` 可恢复旧表。
- `migrations/0002_backfill_legacy`：把对象、端口、连接、模型交付、图纸、候选修订、样品和测次回填到目标表。
- `migrations/0003_verify_backfill`：校验旧数据未丢失、对象有当前修订、文件摘要存在、测次不引用未核验图纸。
- `migrations/0004_structure_model_deliveries`：把旧模型交付文本解析为带名称、单位、物理量、定义、来源和裁决状态的合同条目。

在 `platform/` 下运行迁移与测试：

```powershell
$env:PLATFORM_DATABASE_URL = "sqlite:///tmp/empty_v2.db"
python -m alembic upgrade head
python -m pytest -q tests/test_golden_cases.py tests/test_migrations.py tests/test_v2_api.py
```

启动目标 API（与现有 8765 的 MVP API 分开）：

```powershell
python scripts/seed_v2_demo.py
python -m uvicorn app.v2.main:app --host 127.0.0.1 --port 8766
```

浏览器打开 `http://127.0.0.1:8766/ui/` 使用 V0.2 工作台：

- 单比特工程总览：芯片拓扑、工程规模、可预览图纸与工程闭环；
- 对象新增、修订核验与追溯、对象定义模板、端口与跨对象连接、模型合同与交付链、图纸台账与发布/撤回、试验配方与核验、设计交付台账、仿真运行、基准复算、测次与拟合核验、参数字典/裁决/标定、需求与 BOM 主数据、变更影响、作业队列与控制、审计查询与来源链覆盖率；
- 新增图纸、上传初始源文件、创建变更单、上传变更回传、四项核验；
- 创建并冻结输入基线、创建发布记录、上传外部 CAD PDF、发布；
- 刷新页面后按当前修订恢复发布记录和状态；
- 测次页展示样品、测次和附加条件，可通过 `/v1/measurement-runs/{id}/conditions` 新增、更新和删除 `flux_phi0` 等条件；
- 页面右上角可填项目 ID 和 bearer token；核验和发布在启用认证时需要 reviewer token。

`seed_v2_demo.py` 可重复执行：数据库已有工程对象时会跳过导入。

当前完整测试集为 **115 项通过**：原有 14 项 MVP 测试、5 项黄金案例/影响结构测试、5 项迁移与审计不可变测试、84 项 `/v1` API/UI/解析/差异/DRC/CAD/主数据/登录/导入/可用性测试、3 项内容寻址存储测试、3 项数据库备份/恢复测试、1 项 PostgreSQL DDL 编译测试。现有 `data/platform.sqlite3` 的迁移副本已验证：22 个对象、22 个对象修订、12 个端口、6 条连接、6 个模型合同、5 条交付边、4 张图纸、2 个候选修订、2 个文件均进入目标表；16 张旧表仍以 `legacy_*` 保留。`0003` 校验通过后，删除 `legacy_*` 仍需单独审批，不在自动迁移中执行。

`/v1` API 当前端点：

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/v1/health` | 健康检查 |
| `GET` | `/v1/ready` | 就绪检查（数据库连通 + 文件库可写） |
| `POST` | `/v1/auth/login` | 本地用户/LDAP 登录并签发短期 token |
| `GET` | `/v1/auth/me` | 当前 principal 与角色 |
| `GET` | `/v1/projects` | 项目列表（含对象/图纸/需求/配置数量） |
| `GET` | `/v1/projects/{id}` | 项目详情 |
| `GET` | `/v1/objects` | 按项目/父对象/层级查询工程对象 |
| `POST` | `/v1/objects` | 新增对象与候选修订 |
| `GET` | `/v1/objects/{object_id}` | 对象详情、当前修订与子对象 |
| `GET` | `/v1/objects/{object_id}/children` | 子对象列表 |
| `GET` | `/v1/objects/{object_id}/revisions` | 对象修订历史 |
| `POST` | `/v1/objects/{object_id}/revisions` | 新增对象候选修订 |
| `POST` | `/v1/object-revisions/{revision_id}/review` | 核验对象修订 |
| `POST` | `/v1/requirements` | 新增需求 |
| `GET` | `/v1/requirements` | 需求列表 |
| `GET` | `/v1/requirements/{id}` | 需求详情、修订与分配 |
| `POST` | `/v1/requirements/{id}/revisions` | 新增需求修订 |
| `POST` | `/v1/requirement-revisions/{id}/review` | 核验需求修订 |
| `POST` | `/v1/requirement-revisions/{id}/allocations` | 分配需求并生成依赖边；重复分配返回 409 |
| `POST` | `/v1/configurations` | 新建设计/制造/测试配置 |
| `GET` | `/v1/configurations` | 配置列表 |
| `POST` | `/v1/bom-items` | 新增 BOM 项；校验项目一致性、重复行与循环引用 |
| `GET` | `/v1/bom-items` | 按配置查询 BOM |
| `POST` | `/v1/object-definitions` | 新增对象定义模板 |
| `GET` | `/v1/object-definitions` | 按项目查询对象定义 |
| `GET` | `/v1/object-definitions/{id}` | 对象定义详情与已登记实例 |
| `GET` | `/v1/objects/{object_id}/trace` | 对象追溯：祖先、子对象、端口、合同、图纸、运行、测次、依赖与来源链完整性 |
| `GET` | `/v1/ports` | 端口列表 |
| `POST` | `/v1/ports` | 新增端口与候选合同 |
| `GET` | `/v1/ports/{port_id}` | 端口详情与修订历史 |
| `GET` | `/v1/interfaces` | 端口、跨对象连接与内部传递总览（含对象/端口名称解析） |
| `GET` | `/v1/interfaces/stale` | 版本过期的连接与内部传递 |
| `POST` | `/v1/ports/{port_id}/revisions` | 新增端口候选修订 |
| `POST` | `/v1/port-revisions/{revision_id}/review` | 核验端口修订，旧连接自动标记过期 |
| `POST` | `/v1/connections` | 建立跨对象连接 |
| `POST` | `/v1/connections/{id}/verify` | 核验连接 |
| `POST` | `/v1/internal-transfers` | 建立模块内部传递 |
| `POST` | `/v1/internal-transfers/{id}/verify` | 核验内部传递 |
| `POST` | `/v1/model-contracts` | 新增模型合同与候选修订 |
| `GET` | `/v1/model-contracts` | 按项目查询模型合同（含归属对象名与当前修订） |
| `GET` | `/v1/model-contracts/{id}` | 合同详情与修订历史 |
| `POST` | `/v1/model-contracts/{id}/revisions` | 新增合同候选修订 |
| `POST` | `/v1/model-contract-revisions/{id}/review` | 核验合同修订，旧交付边自动标记过期 |
| `POST` | `/v1/delivery-edges` | 建立模型交付边 |
| `GET` | `/v1/delivery-edges` | 按项目查询交付边（含合同/对象名称解析） |
| `GET` | `/v1/delivery-chains` | 按项目计算完整模型交付链 |
| `POST` | `/v1/delivery-edges/{id}/verify` | 核验交付边 |
| `GET` | `/v1/design-deliveries` | 设计交付台账 |
| `POST` | `/v1/design-deliveries` | 新建设计交付 |
| `GET` | `/v1/design-deliveries/{id}` | 交付详情、修订与文件 |
| `POST` | `/v1/design-deliveries/{id}/revisions` | 上传交付文件包（multipart，多文件） |
| `POST` | `/v1/design-delivery-revisions/{id}/validate` | 来源/单位/层表/TOPCELL/端口/差异六项核验 |
| `GET` | `/v1/design-delivery-revisions/{id}/checks` | 查询交付修订的核验记录与检查项 |
| `GET` | `/v1/design-delivery-revisions/{id}/inspection` | 解析 DXF/GDS：单位、图层、TOPCELL、范围；DWG 明确标记不支持 |
| `POST` | `/v1/design-delivery-revisions/{id}/auto-check` | 基于文件解析生成 source/units/layers/topcell 自动检查建议 |
| `GET` | `/v1/design-delivery-revisions/{id}/layer-check` | 对比声明层表与 GDS 实际层号/数据类型 |
| `GET` | `/v1/design-delivery-revisions/{id}/port-check` | 对比声明端口与 GDS label/图形，含位置、side 和 direction_map |
| `GET` | `/v1/design-delivery-revisions/{id}/port-shapes` | 提取指定 GDS 端口层的 bbox、中心点、面积、side 和法向 |
| `POST` | `/v1/design-delivery-revisions/{id}/drc-check` | KLayout：width/space/area/enclosure/via 数量与阵列/孔宽与孔间距/antenna 代理/窗口 density |
| `GET` | `/v1/design-deliveries/{id}/diff` | 对比两个交付修订的文件和几何元数据差异 |
| `GET` | `/v1/artifacts/{sha256}/download` | 按 SHA-256 下载原始文件 |
| `GET` | `/v1/tools` | 工具能力清单 |
| `POST` | `/v1/tools` | 注册工具 |
| `GET` | `/v1/tools/{id}` | 工具详情 |
| `GET` | `/v1/cad/adapter` | CAD 适配器可用性、可执行文件、参数和格式 |
| `POST` | `/v1/jobs/{id}/execute-cad` | 执行已配置 CAD 适配器；未配置时作业阻塞，不伪造 PDF |
| `POST` | `/v1/jobs` | 创建持久作业（幂等键） |
| `GET` | `/v1/jobs` | 作业列表 |
| `GET` | `/v1/jobs/{id}` | 作业状态与错误 |
| `GET` | `/v1/jobs/{id}/events` | 作业状态事件时间线（来自审计事件） |
| `POST` | `/v1/jobs/{id}/claim` | worker 领取作业 |
| `POST` | `/v1/jobs/{id}/heartbeat` | 运行心跳 |
| `POST` | `/v1/jobs/{id}/complete` | 完成作业 |
| `POST` | `/v1/jobs/{id}/fail` | 作业失败 |
| `POST` | `/v1/jobs/{id}/block` | 工具不可用/输入缺失，标记阻塞 |
| `POST` | `/v1/jobs/{id}/cancel` | 取消作业 |
| `POST` | `/v1/jobs/recover-stale` | 把心跳超时的 running 作业标记为失败 |
| `POST` | `/v1/jobs/{id}/retry` | 重试失败/阻塞作业，生成新作业记录 |
| `POST` | `/v1/jobs/{id}/execute-simulation` | worker 执行仿真作业并登记运行 |
| `POST` | `/v1/simulation-runs` | 运行 scqubits/QuTiP；`mode=job` 时返回 202 作业 |
| `GET` | `/v1/simulation-runs` | 仿真运行列表 |
| `GET` | `/v1/simulation-runs/{id}` | 仿真运行详情 |
| `POST` | `/v1/benchmark-cases` | 创建基准算例 |
| `GET` | `/v1/benchmark-cases` | 基准算例列表 |
| `GET` | `/v1/benchmark-cases/{id}` | 基准算例详情 |
| `POST` | `/v1/benchmark-cases/{id}/approve` | 批准基准算例 |
| `POST` | `/v1/benchmark-cases/{id}/run` | 复算并计算相对偏差 |
| `POST` | `/v1/parameters` | 新增参数字典条目 |
| `GET` | `/v1/parameters` | 参数列表 |
| `GET` | `/v1/parameters/{id}` | 参数详情 |
| `POST` | `/v1/parameters/{id}/adjudicate` | 参数量纲/定义裁决 |
| `POST` | `/v1/samples` | 登记样品 |
| `GET` | `/v1/samples` | 样品列表 |
| `POST` | `/v1/measurement-runs` | 导入测次与原始文件（multipart） |
| `GET` | `/v1/measurement-runs` | 测次列表 |
| `GET` | `/v1/measurement-runs/{id}` | 测次详情 |
| `GET` | `/v1/measurement-runs/{id}/fits` | 查询测次拟合结果 |
| `POST` | `/v1/measurement-runs/{id}/fits` | 新增拟合结果 |
| `POST` | `/v1/fit-results/{id}/review` | 核验拟合结果 |
| `GET` | `/v1/calibration-records` | 按参数/对象/状态查询标定记录 |
| `POST` | `/v1/calibration-records` | 登记标定记录 |
| `POST` | `/v1/calibration-records/{id}/approve` | 批准标定记录 |
| `GET` | `/v1/measurement-runs/{id}/conditions` | 查询测次附加条件 |
| `POST` | `/v1/measurement-runs/{id}/conditions` | 新增或更新测次条件（如 `flux_phi0`） |
| `DELETE` | `/v1/measurement-runs/{id}/conditions/{name}` | 删除测次条件 |
| `GET` | `/v1/measurement-runs/{id}/comparison` | 条件匹配与预测—实测对照 |
| `POST` | `/v1/measurement-runs/{id}/comparison` | 应用温度/功率/磁通偏移和参考面映射后再对照 |
| `GET` | `/v1/drawings` | 图纸台账 |
| `POST` | `/v1/drawings` | 新增图纸 |
| `GET` | `/v1/drawings/{drawing_id}` | 图纸详情、修订与变更；含文件可用性 |
| `POST` | `/v1/drawings/{drawing_id}/revisions` | 上传初始源文件（multipart） |
| `GET` | `/v1/drawings/{id}/revisions/{revision_id}/inspection` | 解析图纸源文件（DXF 单位/层/实体；DWG 明确不支持） |
| `GET` | `/v1/drawings/{id}/revisions/{revision_id}/preview` | 图纸可视化预览（DXF→SVG，PDF 首页→PNG，DWG/VSDX 415） |
| `POST` | `/v1/drawing-changes` | 创建图纸变更单 |
| `POST` | `/v1/drawing-changes/{change_id}/deliveries` | 上传变更回传文件（multipart） |
| `POST` | `/v1/drawing-revisions/{revision_id}/review` | 来源/单位/几何/接口四项核验 |
| `POST` | `/v1/input-baselines` | 创建输入基线草稿 |
| `POST` | `/v1/input-baselines/{id}/freeze` | 冻结输入基线 |
| `GET` | `/v1/input-baselines/{id}` | 查询基线及条目 |
| `POST` | `/v1/drawing-releases` | 创建 PDF 发布记录 |
| `GET` | `/v1/drawing-releases` | 按项目/图纸查询发布记录，页面刷新后可恢复 |
| `POST` | `/v1/drawing-releases/{id}/pdf` | 上传外部 CAD 生成的 PDF（multipart） |
| `POST` | `/v1/drawing-releases/{id}/cad-jobs` | 为发布记录创建 CAD 作业 |
| `POST` | `/v1/jobs/{id}/complete-cad` | CAD worker 回传 PDF 并完成作业 |
| `POST` | `/v1/drawing-releases/{id}/publish` | 签认并发布；发布前强制检查来源链 |
| `POST` | `/v1/drawing-releases/{id}/withdraw` | reviewer 撤回已发布图纸并写审计（须填归因） |
| `GET` | `/v1/test-recipes` | 按项目查询试验配方 |
| `POST` | `/v1/test-recipes` | 新增试验配方与候选修订（可关联图纸修订） |
| `GET` | `/v1/test-recipes/{id}` | 配方详情与修订历史 |
| `POST` | `/v1/test-recipes/{id}/revisions` | 新增配方候选修订 |
| `POST` | `/v1/test-recipe-revisions/{id}/review` | 核验配方修订 |
| `GET` | `/v1/drawing-releases/{id}` | 查询发布记录 |
| `GET` | `/v1/provenance/{entity_type}/{entity_id}` | 查询来源链及完整性 |
| `GET` | `/v1/provenance/coverage` | 已发布结果来源链覆盖率（reviewer/admin） |
| `GET` | `/v1/audit-events` | 审计事件查询（按动作/实体/操作者过滤，reviewer/admin） |
| `POST` | `/v1/change-requests` | 创建通用变更单 |
| `GET` | `/v1/change-requests` | 按项目查询变更单 |
| `GET` | `/v1/change-requests/{id}` | 查询变更单 |
| `POST` | `/v1/change-requests/{id}/impact` | 计算影响 |
| `GET` | `/v1/impact-assessments?change_id=` | 按变更单查询影响评估历史 |
| `GET` | `/v1/impact-assessments/{id}` | 查询影响清单 |
| `POST` | `/v1/impact-assessments/{id}/confirm` | 确认影响清单并写审计事件 |
| `POST` | `/v1/impact-items/{id}/override` | reviewer 人工改判条目，保留原判定与说明 |

文件按 SHA-256 保存到 `data/`（可用 `PLATFORM_V2_DATA_DIR` 覆盖）。发布 PDF 由外部 CAD 工具生成后上传，平台不伪造几何出图。

CAD 执行适配器通过环境变量配置：

```powershell
$env:PLATFORM_CAD_EXECUTABLE = "C:\Program Files\Autodesk\AutoCAD 2026\accoreconsole.exe"
$env:PLATFORM_CAD_ARGS_JSON = '["/i","{source}","/s","C:\cad\plot.scr"]'
$env:PLATFORM_CAD_TIMEOUT_SECONDS = "600"
```

适配器直接构造参数向量执行，不经过 shell；执行成功且生成非空 PDF 才会完成作业，失败则记录 `CAD_EXECUTION_FAILED`。未配置可执行文件或参数时作业标记 `CAD_ADAPTER_UNAVAILABLE`，仍可使用 `complete-cad` 手工上传。

### 认证、RBAC 与审计

支持静态服务 token、本地用户名/密码登录、LDAP/AD 组映射三种身份来源，统一签发短期 bearer token。工作台顶栏“登录”按钮可直接登录；服务账号仍可使用静态 token。

本地用户：

```powershell
$env:PLATFORM_V2_AUTH_REQUIRED = "1"
$env:PLATFORM_V2_TOKEN_SECRET = "replace-with-random-secret"
$env:PLATFORM_V2_TOKEN_TTL_SECONDS = "3600"
python scripts/hash_password.py    # 生成 PBKDF2 哈希
$env:PLATFORM_V2_USERS = '{"alice":{"principal_id":"USR-ALICE","roles":["reviewer"],"password_hash":"pbkdf2_sha256$..."}}'
```

`POST /v1/auth/login` 校验用户名/密码并返回 `access_token`；`GET /v1/auth/me` 返回当前 principal 与角色。首次登录会自动登记 `principals`（`source=local`）。

LDAP/AD（需要 `ldap3`，已列入 requirements）：

```powershell
$env:PLATFORM_V2_LDAP_URL = "ldaps://dc.example.org"
$env:PLATFORM_V2_LDAP_USER_TEMPLATE = "{username}@example.org"
$env:PLATFORM_V2_LDAP_ROLE_ATTR = "memberOf"
$env:PLATFORM_V2_LDAP_ROLE_MAP = '{"CN=Quantum-Reviewers,OU=Groups,DC=example,DC=org":["reviewer"],"CN=Quantum-Architects,OU=Groups,DC=example,DC=org":["architect"]}'
$env:PLATFORM_V2_LDAP_PRINCIPAL_ATTR = "sAMAccountName"
$env:PLATFORM_V2_LDAP_START_TLS = "0"
```

目录组按完整 DN、`CN=...` 或 CN 名称映射到平台角色；登录 principal 自动登记（`source=ldap`）。真实目录联调需要单位提供目录地址、Base DN 与测试账号。

静态服务 token 仍保留：

```powershell
$env:PLATFORM_V2_TOKENS = '{"reviewer-token":{"principal_id":"USR-REVIEWER","roles":["reviewer"]},"admin-token":{"principal_id":"USR-SYSTEM","roles":["admin"]}}'
```

- 未带 token 访问受保护动作返回 `401`；角色不足返回 `403`；
- 核验、影响确认/改判、参数裁决、基准批准、标定批准、发布/撤回必须具有 `reviewer` 角色；
- 工具注册、超时作业恢复必须具有 `admin` 角色；
- 认证动作使用 token 对应的 principal 写入 `created_by` / `reviewer` / `approved_by` / `confirmed_by` 和审计事件。
- `audit_events` 由数据库触发器保护为 append-only，更新和删除会直接失败（迁移 `0007_audit_immutable`）。

本地负载冒烟脚本：

```powershell
python scripts/load_test_v2.py
```

在 SQLite 开发库上构造 500 个对象、2,000 条依赖边、200 张图纸，测量对象/图纸/追溯查询和 10 并发读取的 P50/P95。当前参考结果：单请求 P95 约 15–17 ms，10 并发 P95 约 364 ms。该结果只代表开发机 SQLite，不替代内网 PostgreSQL 验收。

独立 worker 骨架与 100 MiB 上传检查：

```powershell
python scripts/worker_v2.py --once
python scripts/upload_100mb_check.py
python scripts/e2e_ui_smoke.py
```

`e2e_ui_smoke.py` 使用 Playwright 驱动本机 Chrome：打开 `/ui/`、从单比特总览拓扑进入对象追溯、验证对象新增与修订核验、创建并核验跨对象端口与连接、创建模型合同、核验交付边并查看交付链、通过页面新增图纸、创建试验配方并完成两轮核验、上传初始源文件、四项核验、创建变更单、回传变更文件、再次核验、创建并冻结基线、上传 PDF 并发布，刷新页面验证发布记录可恢复，在交付页创建芯片设计交付、上传 DXF 与 GDS、解析文件、运行自动核验与 GDS DRC、完成六项核验并查看核验记录，在仿真页运行 scqubits Transmon 求解并排队异步作业，在作业页查看事件时间线、取消作业并执行超时恢复，创建并批准基准算例后复算偏差，在测次页保存 `flux_phi0` 条件、运行预测—实测对照并登记/核验拟合结果，在参数页创建并裁决参数字典条目、登记并批准标定记录，在主数据页完成需求修订、核验、分配、BOM 录入与对象定义创建，并用模板创建对象实例，最后在变更影响页创建变更单、计算影响清单、确认并人工改判条目，并在审计页按动作查询审计事件、查看已发布结果来源链覆盖率。

CI 配置位于 [.github/workflows/ci.yml](../.github/workflows/ci.yml)：Ubuntu 上运行完整 pytest，在独立 job 中安装 Playwright Chromium 后运行浏览器 E2E，并启动 PostgreSQL 16 服务运行迁移演练。

PostgreSQL 迁移演练（要求空数据库）：

```powershell
$env:PLATFORM_POSTGRES_URL = "postgresql+psycopg://postgres:postgres@localhost:5432/postgres"
python scripts/postgres_rehearsal.py
```

脚本执行 Alembic 0001→0008，检查表数量、参考数据、审计 append-only 触发器，并输出 JSON 报告。

本机未安装 PostgreSQL 时，可用 Windows 便携实例（下载 EDB PostgreSQL 16 到 `%TEMP%\quantum-pg16`，不改系统环境）：

```powershell
python scripts/postgres_local.py setup
python scripts/postgres_local.py rehearsal
```

`rehearsal` 初始化 55432 端口临时实例，依次运行迁移演练与 `scripts/postgres_smoke.py`（种子数据 + 对象/接口/交付链/影响分析/仿真/来源链覆盖率），结束后停止实例。2026-12-12 实测通过：迁移到 `0008_impact_override`、57 张表、审计触发器生效；冒烟返回 15 个对象、12 个端口、6 条连接、1 条交付链、4 个影响条目，仿真 f01 与覆盖率查询正常。

本地演练环境：

```powershell
# 有 Docker 时
docker compose -f docker-compose.dev.yml up -d
Copy-Item .env.example .env
# 无 Docker 时用便携 PostgreSQL
python scripts/postgres_local.py rehearsal

python scripts/ci_local.py --skip-e2e
# 或包含浏览器 E2E 与 PostgreSQL 演练
python scripts/ci_local.py --postgres
```

- `docker-compose.dev.yml` 提供 PostgreSQL 16 和 Redis 7；
- `.env.example` 列出数据库、认证、LDAP、CAD 和字体配置；
- `ci_local.py` 是跨平台本地 CI：pytest、JavaScript 语法、CI YAML、浏览器 E2E（可跳过）和可选 PostgreSQL 演练，不依赖 PowerShell 执行策略；
- CAD 工位接入与验收见 [cad-station-runbook.md](../design/cad-station-runbook.md)。

worker 轮询 queued 作业：仿真作业调用内置执行端点；CAD 作业在未配置许可适配器时明确标记阻塞，不伪造 PDF。100 MiB 脚本以 1 MiB 分块流式写入并按 SHA-256 回读校验。

### 测次导入

真实 SQ-01 测次可导出为带 `# key=value` 元数据头的 CSV，然后导入目标库：

```powershell
python scripts/import_measurement_v2.py --file data/sq01_run.csv
```

元数据至少包含 `object_id`、`sample_serial`、`measured_at`（ISO 8601 带时区）、`temperature_k`、`reference_plane`；`kind`、`power_dbm`、`flux_phi0`、`synthetic`、`notes` 可选。原始文件按 SHA-256 保存并关联测次。样例：

```text
# object_id=OBJ-Q1
# sample_serial=SQ01-A01-001
# kind=spectroscopy
# measured_at=2026-12-12T08:00:00Z
# temperature_k=0.018
# power_dbm=-112.0
# reference_plane=QPU 封装输入
# flux_phi0=0.5
frequency_ghz,amplitude
5.000000,0.997
```

没有现场数据时可用 `--synthetic-demo` 生成**明确标注 synthetic 的演示数据**，仅用于流程演练，不得当作真实测量：

```powershell
python scripts/import_measurement_v2.py --synthetic-demo --file demo.csv
```

### 可用性采样

`GET /v1/ready` 检查数据库连通与文件库可写。30 天可用性用采样脚本积累，逐条写入 JSONL：

```powershell
python scripts/availability_probe.py probe --url http://127.0.0.1:8766/v1/ready `
  --interval 60 --out availability.jsonl
python scripts/availability_probe.py report --file availability.jsonl
```

`report` 输出样本数、失败数、可用率与 P50/P95 延迟。真实 99.5% 结论需要按目标窗口持续采样，脚本本身不预置 30 天数据。

数据库备份与恢复（SQLite 使用在线备份 API，PostgreSQL 需要 `pg_dump`/`pg_restore`）：

```powershell
python scripts/backup_v2.py backup --out backups/2026-12-11 --include-data
python scripts/backup_v2.py restore --manifest backups/2026-12-11/manifest.json `
  --database-url sqlite:///restored/platform_v2.sqlite3
```

备份目录包含 `manifest.json`（URL 脱敏、SHA-256、大小、Alembic 版本）、数据库副本，以及可选的 `data/` 文件库。恢复前校验 SHA-256；目标已存在时需显式 `--force`。PostgreSQL 恢复会清理目标库，脚本强制要求 `--force`。

下一阶段以[指标要求](../超导量子工程设计与仿真平台-指标要求.md)和[系统架构设计](../超导量子工程设计与仿真平台-系统架构设计.md)为验收基础，优先补足真实 SQ-01 交付核验、测次格式解析与模型校准、接口合同、影响分析和正式签认发布。验收项与当前实现证据见[实施状态与验收证据](../design/05-implementation-status.md)。

