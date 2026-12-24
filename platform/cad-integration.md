# QubitAtlas 国产 CAD 选型与联调

2026 年 12 月 13 日 · SQ-01 · A01 补绘稿 · 工程评估

**建议保留本机版图核对，在二维工位先试中望 CAD，拿浩辰 CAD 做同题对照。三维封装单独试 CrownCAD ReGen。** 采购前以工程师能否在同一份图上稳定往返、可控地批量操作和复核结果为准。现阶段可以直接用[本机联调面板](http://127.0.0.1:8766/ui/#device/OBJ-Q1/layout-check)。

## 选型依据

本机实测覆盖 ezdxf、KLayout、gdstk、MCP Python 客户端及服务端，以及独立的 Open CASCADE STEP 回读。下表的商业软件仅核查公开资料，本机没有这些产品的授权实测环境。试用顺序反映与项目的匹配程度，无法据此判断各家绘图速度、稳定性或价格。

| 路线与候选 | 公开资料支持的能力 | 对本项目的价值与验收重点 |
| --- | --- | --- |
| 传统 CAD 与智能体平台 · 中望 CAD / 如意 | [中望如意](https://www.zwsoft.cn/product/ruyi)列出 WorkBuddy 的中望 CAD 与中望 3D MCP 连接器。[开发文档](https://www.zwsoft.cn/support/zwcad-devdoc)列出 COM、.NET、LISP、ZRX 等途径 | **二维首试**。在同一台 Windows 工位分别试人工另存、自动另存。先问清第三方客户端能否使用连接器。若限定 WorkBuddy，按授权选用本机 COM 或 .NET。官网的 Python 说明针对 Linux。 |
| 传统 CAD 加助手 · 浩辰 CAD | [AI 助手](https://www.gstarcad.com/ai/assistant/)支持自然语言辅助绘图和编辑。[二次开发](https://www.gstarcad.com/developer/)列出 Python、COM、GRX、.NET 等技术途径 | **二维对照**。若已有浩辰授权或需要优先验证本机 Python，可先试浩辰。用[目标版本 SDK](https://www.gstarcad.com/sdk_doc/)核对版本、批处理许可和错误返回。助手对话与外部程序调用需分别验收。 |
| 原生建模智能体 · CrownCAD ReGen | [华天说明](https://www.hoteamsoft.com/news-2127)介绍从文字、工程图、STEP 等输入创建和修改可编辑模型，使用 crowncad_mcp。[发布清单](https://dev.crowncad.com/crowncadagent/releases.json)与[Codex 插件安装手册](https://dev.crowncad.com/crowncadagent/manuals/crowncad-codex-install-guide-v0.2.pdf)提供接入依据 | **三维首试**。核查了 1.1.2 插件的远程 HTTP 配置。账户与浏览器 OAuth 授权属于试用前提。先测无项目数据的平板，再评估盒体、盖板和装配。确认第三方客户端、无人值守、私有部署及数据保留条款。 |
| 原生 CAD · 本源 CAD | [官网](https://www.benyuancad.com/)介绍建模内核和智能能力。[下载页](https://www.benyuancad.com/download)标明仍处于开发阶段 | 等可用安装包与可重复的接口示例。用相同 STEP 和 DXF 测试，不把通用内核的能力记为产品实测。 |
| 其他助手 · 天工小智、红苹果 | [天工小智帮助](https://helptgy.tiangong.cloud/helptgy_CN/zh_CN/user_interface/tgai_helper.html)说明联网条件。红苹果尚缺可唯一确认的产品和接口资料 | 可作为工位辅助候选。接入前确认发布者、支持版本、数据去向和外部调用方式。 |
| 外部 Agent 连接本机平台 | [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk)与[KLayout Python](https://www.klayout.de/doc/programming/python.html) | **已实测**。智能体通过五个受限工具访问 QubitAtlas。可移交参数化草图，厂商连接器需要单独联调。 |

## 设计资料怎样流转

- 原件仍由图纸模块管理。A01 引用《原理图6.pdf》第 1、2、3、4、10、11 页的器件与测量关系，几何间距采用绘图假设。详见[补绘说明](scripts/SQ01-CAD.md)和[器件工作台](device-workbench.md)。
- 二维工位从 QubitAtlas 取得 1:1 的 PLAN DXF，处理图块、端口和尺寸后另存。平台依据 SHA-256 确定基线，按层比较轮廓，单独核对可编辑结构。试改关联 `OBJ-R1` 与 `OBJ-Q1`。副本和试改不写入正式设计、器件参数、仿真或测次表。
- 芯片逻辑层和 GDS 由本机工具核对。几何间隙不能直接替代耦合电容或耦合强度。若要更新模型，应保留材料、叠层、边界、端口、求解设置及来源修订，并用场求解或同样品测量支撑新参数。公开 Q3 数据仅供软件验证。
- 三维工位先用虚构件验证 CAD 操作。后续若批准处理真实装配，需明确对象编号、坐标原点、装配变换、版本和 STEP 摘要。STEP 可以核对形状，原生特征树能否再次改厚要在 CAD 内单独验证。
- 接入两个 MCP 服务时，客户端分别调用平台和厂商。平台只向本机 HTTP 服务提交图形，工具结果仍会返回调用方。远程客户端或厂商服务可能获得参数、文件路径和摘要。先明确允许发送的数据，本次未向厂商上传工程资料或安装商业插件。

## 二维验收步骤

1. 在[联调面板](http://127.0.0.1:8766/ui/#device/OBJ-Q1/layout-check)点“基线自检”，再点“下载 A01 DXF”。以 `SQ01-A01-PLAN.dxf` 为输入。评审图带比例放大，另附的平铺 DWG 也缺少原始块层级，均不适合作为本测试的输入。
2. 在候选 CAD 中打开，保持模型空间 1:1 和 mm，保留嵌套块、标注与图层。先只做另存，选 R2013 文本 DXF，回到面板选择文件并点“核对 DXF”。第二轮可增加 DWG 中转并重开，两轮分开记录。
3. 点“生成变体”，设 160 µm。解压变体 ZIP 后，把新 DXF 回传给面板。面板始终相对 A01 显示差异。再在候选 CAD 内打开并另存该变体，用下方离线命令以 160 µm 版本作对照，能判断另存是否带来额外变化。
4. 负例可在副本中删除 `XY_IN` 文字，预期端口检查失败，即使面积完全相同。另试错误单位和未支持实体。对候选软件分别记录版本、人工干预次数、处理时间、授权要求、出网情况、输入输出摘要和复测结果。人工、助手与外部接口三种方式分别记录。

| 检查项 | 本机结果及判读 |
| --- | --- |
| 原样往返 | ezdxf 内存另存后，10 层轮廓异或面积均为 0。24 个闭合轮廓、块结构、两条尺寸及四个端口保留。GDS 共 11 个单元。 |
| 有意改图 | R1–Q1 间距由 130 变为 160 µm。相对基线仅 `D904_R1` 几何变化，异或面积 81,480 µm²。草案警示文字同步更新，因此说明文字变化属于预期。 |
| 跨格式复核 | 两版各自的 DXF、GDS 和参数化模型均为 10 层一致。以 1 nm 网格量取 GDS 轮廓距离，分别得到 130,000 和 160,000 nm。网格精度仅供计算。 |
| 归档与限制 | 原 A01 摘要保持不变。试改值为 50 至 250 的整数微米且排除 130。越界请求 999 被拒绝。尺寸区间只为联调设置。 |

`match` 表示在本核对器覆盖的范围内一致。`changed` 表示有可定位差异。`incompatible` 表示未能可靠比较，此时空面积值不能作为零差异。图形异或面积为两份填充区域中只属于其中一份的面积。

当前只支持不超过 2 MiB 的 A01 平面文本 DXF，UTF-8、R2007 及以上、单位 mm、直边闭合轻量多段线及此图使用的块和标注。圆弧、阵列、外部参照、循环块及超限数据等需要单独复核。比较范围限于模型空间，无法据此验收任意 DWG、打印样式、工艺规则或真实掩膜。

## 三维验收步骤

使用联调包中的 `STEP/plate-5mm.step`。这是一块虚构的 40 × 30 mm 平板，底面原点为 (0,0,0)，四个 Ø4 mm 贯穿孔位于 (5,5)、(35,5)、(35,25)、(5,25) mm。可给 CAD 助手下达以下任务。

> 保持底面和坐标系不动，将顶面从 Z = 5 mm 移到 6 mm，维持四个圆孔贯穿。另存可继续编辑的原生文件并导出毫米制实体 returned.step。报告改动前后体积与孔位。

本地 Open CASCADE 两版回读通过。理论体积为 (1200 − 16π) × 厚度 mm³，5 mm 件为 5748.672588 mm³，6 mm 件为 6898.407105 mm³。按 5 mm 目标核对 6 mm 件会失败。检查还包括有效单实体、外包范围、圆柱面孔位和对称差体积。线性与体积容差分别为 0.0001 mm、0.001 mm³。自由曲面改写可能使圆孔识别失败，需要人工复核。三维检查为独立命令行工具。

以下命令均在 `platform` 目录执行，采用 Python 3.11 和 PowerShell。已有对应虚拟环境时可跳过安装步骤。

```powershell
python -m venv tmp/step-venv
.\tmp\step-venv\Scripts\python.exe -m pip install -r requirements-step.txt
.\tmp\step-venv\Scripts\python.exe scripts/cad_step_probe.py --check ../returned.step --thickness 6
```

## 在 QubitAtlas 上运行智能体联调

安装主项目的 `requirements.txt`，并按[项目说明](README.md)准备本机服务。`data/reference/SQ01-CAD-A01/` 应已有完整 A01 文件及 `checksums.json`。缺失时先按[补绘说明](scripts/SQ01-CAD.md)在具备原件的环境中构建。脱离原件时可按后文离线复算。服务使用正常的 Python 模式，单进程运行。

```powershell
python -X utf8 -m uvicorn app.v2.main:app --host 127.0.0.1 --port 8766
```

在另一个终端运行真实的 stdio 客户端，使用独立环境安装[可选 SDK](https://pypi.org/project/mcp/)。测试在临时交换目录内执行，报告和样例是显式指定的输出。

```powershell
python -m venv tmp/cad-agent-venv
.\tmp\cad-agent-venv\Scripts\python.exe -m pip install -r requirements-mcp.txt
.\tmp\cad-agent-venv\Scripts\python.exe -X utf8 scripts/check_cad_mcp.py --report tmp/MCP-check.json --example tmp/SQ01-A01-TRIAL-GAP-160um.zip
```

客户端的 stdio 启动命令填写该虚拟环境的 Python 绝对路径，参数依次为 `-X`、`utf8` 和 `scripts/qubitatlas_cad_mcp.py` 的绝对路径。无需修改服务器端数据库。桥接脚本仅连接 `127.0.0.1`，端口由 `QUBITATLAS_CAD_PORT` 指定，默认 8766。若启用平台鉴权，通过客户端的受保护环境变量 `QUBITATLAS_CAD_TOKEN` 传递凭据。不要把令牌放进图纸、报告或共享配置。

新增的 `sq01_cad_draft` 调用 `POST /v1/drawing-drafts/preview`。它把智能体整理的结构化参数交给服务端验证和绘图，返回短时预览链接、DXF 摘要和回读结果。使用同一账号打开链接，在“图纸 → 新增”里修改或保存为候选。智能体无法通过此工具保存或签发。浏览器须连接同一服务进程并选中 PRJ-SQ01。使用独立预览工位时请将 `QUBITATLAS_CAD_PORT` 改为启动窗口显示的端口。不要向其他人转发预览链接。

四孔底板的示例请求如下。所有非链路图种的 `nodes` 均为空列表。链路图的 `parameters` 为空对象，节点按信号方向排列。

```json
{
  "kind": "plate", "object_id": "OBJ-PACKAGE", "title": "封装底板试绘",
  "nodes": [],
  "parameters": {"width_mm": 40, "height_mm": 30, "hole_mm": 3.2, "edge_mm": 5}
}
```

现有四个 A01 核对工具仍按下表使用。

| MCP 工具 | 本机 HTTP 路径，相对 `/v1/device/cad` | 用法 |
| --- | --- | --- |
| `sq01_cad_info` | GET `/info` | 读取基线、图层、端口、图页及工具版本 |
| `sq01_cad_check` | GET `/check` | 在内存中另存并比较，再核对存档 DXF、GDS 和模型 |
| `sq01_cad_trial` | POST `/trial`，随后 GET `/trial/{trial_id}` | 传入 `{"gap_um":160}`，下载并核验 ZIP，含 DXF、GDS、图层样式和报告 |
| `sq01_cad_compare_return` | POST `/compare`，表单字段 `file` | 从交换目录固定读取 `return.dxf`，相对原 A01 比较 |

HTTP 客户端须携带 `project_id=PRJ-SQ01`，试改 POST 放在 JSON 请求体，其他请求放在查询串。开启身份校验后，试改角色为 `architect`、`admin`、`chip_designer` 或 `sim_engineer`。下载按相同主体核验。服务进程最多缓存最近 32 包，重启或淘汰后需要重新生成。未开启身份校验的本机开发服务只适用于可信工位。多进程部署时需要共享缓存才能跨进程取包。

交换目录默认为 `platform/tmp/cad-agent-exchange`，可用 `QUBITATLAS_CAD_EXCHANGE` 设置绝对路径。工具不接受任意路径或脚本。试改包名带 SHA-256 前缀，若同名文件内容不同则拒绝覆盖。工具只核对交换图，未提供直接控制商业 CAD 的命令。

## 离线复算与采购判据

将联调 ZIP 解压到单独目录，进入其中的 `platform` 子目录执行以下命令。仅需安装列出的图形库，无需平台服务、商业 CAD、原理图 PDF 或登录账号。第二条命令重新测量两版间隙、逐层核对 DXF 和 GDS 并验证所附试改包与报告摘要。后两条命令用于外部 CAD 另存件，按实际文件选择执行。

```powershell
python -m pip install ezdxf==1.4.5 gdstk==0.9.62 klayout==0.30.7
python -X utf8 -m scripts.cad_replay ..
python -X utf8 -m scripts.cad_replay .. --return-dxf ../return.dxf --target 130
python -X utf8 -m scripts.cad_replay .. --return-dxf ../return160.dxf --target 160
```

脚本正常通过返回 0，回传差异或不兼容返回 1，资料复算失败返回非零。文件时间戳和唯一标识可能随导出变化，判断另存是否等价应看几何和编辑结构。包内摘要用于检测拷贝差错，外部审查时请另行保存 ZIP 摘要。

**采购建议**。同一工位连续跑三轮原样另存、受控改图和异常输入。优先淘汰无提示改变单位、丢失端口或覆盖源文件的方案。再核实本地部署、自动化许可、可追溯撤回、接口版本维护和离线授权。通过后才比较人工步骤、批处理时长和总费用。若中望连接器限指定客户端且本机接口成本偏高，可将通过同题测试的浩辰设为首选。三维候选独立评定，先确认 STEP 及可编辑原生件均满足要求。
