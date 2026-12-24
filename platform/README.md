# QubitAtlas：超导量子工程设计与仿真平台

**QubitAtlas** 是本平台的英文名；中文名保持“超导量子工程设计与仿真平台”。

QubitAtlas 是面向超导量子计算机的统一工程设计与仿真管理平台。平台以工程对象及修订为索引，串联原理图、芯片版图、器件参数、仿真输入与输出、样品及测次。首个贯通样板为 SQ-01 单比特系统。

从 [Q1 工程追溯](http://127.0.0.1:8766/ui/#device/OBJ-Q1/trace) 开始，点击五项关联中的任一项可查看依据和缺口。[仿真与实测对照](http://127.0.0.1:8766/ui/#device/OBJ-Q1/compare) 可进入频谱导入、拟合复核与偏差分析。另有整机六级分解、端口与连接、图纸修订及 PDF 草案管理。芯片版图的正式修订来自外部专用工具交付。

软件架构总览（单页 HTML）：[design/architecture-overview.html](../design/architecture-overview.html)。

## SQ-01 器件关联工作台

从[资料核查](http://127.0.0.1:8766/ui/#device/OBJ-Q1/readiness)查阅图纸、配方和实测缺项。进入[版图场求解](http://127.0.0.1:8766/ui/#device/OBJ-Q1/field)计算后，可在[研究归档](http://127.0.0.1:8766/ui/#device/OBJ-Q1/studies)比较修订、沿用矩阵试算、采纳或撤销 CΣ，并单独签发场报告。[场精度与读出](http://127.0.0.1:8766/ui/#device/OBJ-Q1/field-review)提供独立的边界和网格复核。

[34 项实施记录](../design/07-sq01-execution.md) · [质量与队列](quality-evidence.md) · [场精度、网络及双岛](field-review.md) · [离线测量分析](trace-fits.md) · [Rabi 归档](scripts/rabi-archive.md) · [源码包](source-package.md)

[版图电场与能谱](http://127.0.0.1:8766/ui/#device/OBJ-Q1/field) 从 A01 补绘或项目交付 GDS 读回共面导体，按介质和端接假设求解准静电场，提取 Q1、R1、XY 的 Maxwell 电容矩阵，预测能谱。可比较间隙与岛宽变化、导出场分布与复算报告，或固定提取的总电容继续反向设计。详见[场求解模型、GDS 交付要求和独立复核](field-study.md)。

打开 [Q1 参数化设计](http://127.0.0.1:8766/ui/#device/OBJ-Q1/design)，可分别扫描两结临界电流、外磁通、总岛电容，查看非谐性、工作频率及局部敏感性，按项目频率指标或自定义目标反向搜索。支持选点重算、候选带回、下载扫描 CSV 与复算 JSON。详见[操作、模型与复算](qubit-design.md)。

[CAD 联调面板](http://127.0.0.1:8766/ui/#device/OBJ-Q1/layout-check) 支持 A01 基线自检、另存 DXF 核对和 R1–Q1 间隙试改。外部智能体可通过本机 MCP 使用同一组能力。参见[国产 CAD 选型、接入与复测](cad-integration.md)。

要生成新一轮内部联调包，在本机 A01 与 V0.2 服务已就绪、按选型说明安装两套可选环境后，从 `platform` 目录运行以下命令。每轮使用独立输出目录，保留往期结果。只有 `STEP-probe.zip` 使用完全虚构的三维几何，`SQ01-CAD-interoperability.zip` 含项目补绘资料。

```powershell
$run = "../output/CAD-interoperability/" + (Get-Date -Format yyyyMMdd-HHmmss)
.\tmp\cad-agent-venv\Scripts\python.exe -X utf8 scripts/check_cad_mcp.py --report "$run/MCP-check.json" --example "$run/SQ01-A01-TRIAL-GAP-160um.zip"
.\tmp\step-venv\Scripts\python.exe scripts/cad_step_probe.py --output "$run/STEP"
python -X utf8 -m scripts.pack_cad_bench --folder "$run"
```

已有原理图、缺少原始版图时，可先浏览 [A01 芯片总图](http://127.0.0.1:8766/ui/#device/OBJ-Q1/layout) 和 [双结局部](http://127.0.0.1:8766/ui/#device/OBJ-SQUID/layout-detail)。补绘稿使用独立逻辑层，提供 1:1 DXF、可选 DWG、分层 GDS、两页 A3 评审图和参数化重建包。点击器件可对照原始图页与设计假设。[补绘说明](scripts/SQ01-CAD.md) 列出了尺寸依据与局限。

使用下方的 V0.2 启动命令后打开 [Q1 器件关联](http://127.0.0.1:8766/ui/#device/OBJ-Q1)。在左侧结构图选择芯片、可调比特、双结 SQUID、两个约瑟夫森结或读出谐振腔，右侧列出对应的原理图页、配套 CAD 和试验配方。下方可核对模型契约、设计要求及测次。点击“示例试算”只在当前页面展示示例结果。

正式录入时，先在“设计交付”上传 GDS，再回到器件页核对单元和图层。按实际依据登记参数、选择记录并保存仿真。没有版图时也可做有明确假设的条件预测。历史记录的“查看依据”保留原始单位、来源、图纸与版图修订、设计条件和模型版本。下载 JSON 后可用 `python -m app.v2.device_solver 记录.json` 复算。

详见[器件关联、原件换版与离线复核](device-workbench.md)。资料中还没有可绑定的 SQ-01 GDS 原件及可标定本模型的同样品测次。工程图的轴标、资料中的目标区间和外部 Q3 测量值均不会自动写成器件参数。

## SQ01-CASE-001 单比特 Rabi 工作台

使用 Python 3.11，在 `platform/` 目录安装 `requirements.txt` 后，运行下列命令。随后打开 [单比特 Rabi 工作台](http://127.0.0.1:8766/ui/#rabi)。查看公开实验无需导入演示测次。

```powershell
python -m uvicorn app.v2.main:app --host 127.0.0.1 --port 8766
```

**公开实测 · Q3**。工作台校验[公开原件和许可](app/v2/rabi_reference/README.md)，在非均匀时间轴上独立拟合 11 条曲线的 2,211 个读出点。可切换载频查看实测、拟合、残差和逐点表。联合估计约 17.60048 MHz，与[论文图 4e](https://www.nature.com/articles/s42005-024-01733-3#Fig4)的 17.57 MHz 相差约 0.17%。外部 Q3 的信号为模拟量，未标定为概率。模型默认使用联合估计的近似值作示范。

**SQ-01 · 导入测次**。先填写[现场案例卡](app/v2/rabi_reference/protocol.md)，保留仪器原件、时钟、波形、判别规则、图纸修订及预设判据。页面分析按次处理，刷新后须重新导入，数据库不会自动新增已核验测次。

1. 上传 [A 扫描计数](app/v2/rabi_reference/templates/scan.csv)。每份文件限 2 MiB、5,000 行，A 需 12 至 2,048 个不同时长。建议覆盖三个以上完整周期、每周期至少十个点。需要转换单发 IQ 或 HDF5 时按[输入说明](scripts/rabi-inputs.md)在本地处理。
2. 核对拟合、区组漂移和残差。只有在近共振矩形脉冲等假设下，半周期才可作为候选 π 脉宽。对齐硬件时钟后冻结单脉冲时长，导出仅含 A 的复算包，并将包摘要独立登记到带时间戳的实验记录中。
3. 对相同样品另采 [B 验证计数](app/v2/rabi_reference/templates/check.csv)。每个区组含 I、X、XX 各一行，I 的时长取 0，X 与 XX 填相同的单脉冲时长。查看原始判 1 比例、X − I 和 XX − I 的区间及分组差异。区组漂移、泄漏与未分类事件须单独审查。Z 基布居无法区分旋转轴，不能给出门保真度。
4. 按需输入 QuTiP 的驱动强度 Ω/2π 和失谐，或输入两结临界电流、总电容及磁通计算能谱。频谱和布居均为条件预测，独立预测需另行标定参数。最后导出 A+B 包交由第三方复算。

**离线复核**。每个压缩包仅包含所选来源的数据及对应脚本。在解压目录安装包内依赖后运行 `python rabi_replay.py`。脚本核对 SHA-256、从原件重算并逐字段比对 JSON。可用作者归档交叉核对 Q3，或提供事先留存的 A 包和摘要审查 B。命令见[复算说明](app/v2/rabi_reference/review.md)。通过转换工具得到计数时，另附仪器文件、分类器和转换记录。

## 启动

在仓库根目录打开 Windows PowerShell，依次运行以下命令。

```powershell
Set-Location -LiteralPath .\platform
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

1. 在“工程对象”中搜索并展开整机、分系统、模块、器件、组件和元件。可登记下级对象、提出候选修订、核验修订并查看影响。材料及预审记录按对象修订留存，正式发布仍走独立的批准流程。
2. 在“接口合同”中登记端口方向、介质、物理量、单位、参考面和适用温度，人工核验候选修订后建立跨对象连接或模块内部传递。关系固定引用端口修订；端口更新后旧关系显示版本过期。旧结构页中的参考连接尚未迁入新版合同。
3. 在“图纸 → 新增”选择 AI 辅助绘图或登记与上传。候选修订经人工核验后成为当前版。修改当前版须先创建变更单，再登记专业工具回传的新修订。退回候选版时保留旧版和历史文件。文件以 SHA-256 校验，正式签发另行办理。
4. 对已导入的 DXF 下载带未核验标识的草案 PDF；任意图纸可下载版本摘要 PDF。DWG/GDS 几何正式出图尚需连接授权专业工具并审核。
5. 在“仿真工作台”输入显式等效参数，通过 scqubits 计算固定 EJ Transmon 能谱，或通过 QuTiP 计算两能级 Rabi 动力学。结果、输入摘要和求解器版本保存在数据库；默认值是计算链演示值，不代表 SQ-01 实测或校准结果。
6. 在“样品与测次”登记真实样品和原始测量文件，记录测量时间、温度、功率及参考面，并可关联已核验图纸修订和相同对象的仿真运行。系统保留原件，不自动推断标定参数或验收结论。

## 图纸新增与 AI 辅助绘图

Windows 本机试用可双击 [启动辅助绘图.cmd](启动辅助绘图.cmd)，也可在 `platform` 目录运行 `python -X utf8 scripts/preview_drawing_studio.py`。保留启动窗口，按 Ctrl+C 退出。预览服务绑定本机回环地址，优先用 8788 端口，端口占用时以窗口显示的链接为准。所有新增记录均写入独立的 `data/drawing-preview.sqlite3`，不会自动同步。没有该文件时初始化示例项目。正式部署仍沿用既有服务和身份配置。

1. 打开“图纸 → 新增”或从工程对象的“图纸与模型”进入。窗口会试绘一张示例，预览阶段不写台账。可通过 `#drawings/new` 直达窗口。请核对所属对象与图号。
2. 输入需求后点击“更新草图”，也可以按 Ctrl+Enter。用“画”或“绘制”开头可从头起稿。继续编辑可填写修改指令或直接改数值、图名和节点。撤销可恢复最近六次预览。更换样例会替换当前内容。
3. 查看右侧图纸与回读结果。输入变化后要重新绘制才能下载或保存。前三类图纸调用 ezdxf 生成可编辑的 R2013 DXF，套用已校验的 V0.1 项目 A3 图框。未部署规范库时使用简化图框并提示。尺寸和拓扑仍需工程师复核。
4. “保存为候选修订”登记本次预览的 DXF、对象修订、结构化参数、工具版本和文件摘要，版图另附 GDS 包。图纸详情可沿用初稿参数另绘。原始对话不写入台账。候选修订不改变当前版、仿真参数和实测数据。

| 图种 | 起稿指令 | 继续修改 | 适用范围 |
|---|---|---|---|
| 测量链路 | 画测量链路，微波源 → 衰减器 → Q1 → 放大器 → 采集卡 | 在 Q1 后添加隔离器 | 单向链路，2 到 8 个可编辑节点 |
| Rabi 时序 | 画 Rabi 时序图，脉宽 40 ns，延迟 100 ns，读出 0.5 µs | 脉宽改成 64 ns | 单矩形脉冲与读出窗口，时长以标注为准 |
| 封装底板 | 画 40×30 mm 四孔封装底板，孔径 4 mm，孔中心距边 5 mm | 孔径改成 3.2 mm | 平面图，QA_PLATE 块按毫米 1:1 建立。厚度和公差待确认 |
| A01 版图 | 把 A01 的 R1 与 Q1 间隙改成 160 微米 | 间距改成 175 µm | 限 SQ-01 的 Q1、R1 和芯片。整数 50 至 250 µm，排除 130 µm 基线 |

A01 补绘包须部署在 `data/reference/SQ01-CAD-A01`。生成器调用 ezdxf、gdstk 和 KLayout 库校验 DXF 与 GDS。检测到受控安装目录中的 KLayout 应用时，点击“调用 KLayout 转绘”可在后台打开当前生成的 GDS，生成 OASIS，逐层核对填充轮廓并预览。橙色为 R1，青色为 Q1。此操作不接收上传文件、路径或用户宏。OASIS 需单独下载。仅核对二维图形，未进行工艺签核，严禁直接制版。

默认采用本机字符特征分类和规则提取。若已部署兼容 Chat Completions 的本机模型，可在启动服务的同一 PowerShell 会话中设置下列变量。名称替换为服务实际加载的模型，密钥如需设置只在服务端配置 `QUBITATLAS_DRAFT_MODEL_KEY`。

```powershell
$env:QUBITATLAS_DRAFT_MODEL_URL = 'http://127.0.0.1:1234/v1/chat/completions'
$env:QUBITATLAS_DRAFT_MODEL = 'local-model'
python -X utf8 scripts/preview_drawing_studio.py
```

“本机大模型”可选仅表示已配置。选中后仅在提交文字时向本机回环地址发送指令和当前图名、图种、节点、参数，未包含原图文件、项目档案或登录令牌。请确认所用模型服务自身的数据处理方式。模型返回受限 JSON，平台不执行模型输出的命令。失败时界面保留原草图并明确提示。样例和手工调参无需模型。

外部智能体可用 [MCP 绘图工具](cad-integration.md) 提交结构化参数并取回预览链接。浏览器须使用相同身份、项目和服务实例。预览在单进程内存中最多保留 32 份，单份最长 30 分钟。重启、过期、对象修订变动或缓存淘汰后需重新起稿。无鉴权服务仅适合可信本机环境。

## 从工程原图识别、圈注与改绘

本机双击 [启动识图改图.cmd](启动识图改图.cmd)，或在 `platform` 运行 `python -X utf8 scripts/preview_drawing_studio.py --edit`。使用与辅助绘图相同的独立预览库。现有应用中可走“图纸 → 识图改图与仿真”“新增 → 从原图改绘”，也可在图纸详情中选择当前或候选修订。新安装的空库需先登记图纸，示例项目不会自动附带内部资料。

1. 选择修订和页码。查看“图纸识别依据”，区分原图文字、登记信息和待核推断。点“定位原图”放大并高亮对应文字。跨行汇总、模糊匹配与人工索引不提供定位。PDF 先读取文字层，DWG 先查与原件摘要匹配的提取记录。按需点击“扫描件 OCR”“电路拓扑”“图元编辑”或“模型审图”，可用功能随原件类型变化。
2. 需要同事核实时，点“圈注原图”并框选区域，或定位文字后点“圈注此处”。输入意见并点“登记批注”。批注按原件、修订、页码追加，DWG 还绑定预览摘要。只有存在有效预览时才可圈注。可导出已登记批注的 PNG 和 JSON，批注不改变图纸审批状态。SQ-01 第 6 页的流程和时序分别写 π 和 π/2，须依据真实配方核实。
3. 对可编辑图纸，输入带单位的要求，先读解析方案，确认修改项、保持项与实际目标文件，再执行改图。修改指令会使旧方案失效。原图修订、摘要或对象条件变化时重新识别。保存时另建派生候选，记录来源、参数、复核报告和附件，保留原件。目标反推的目标语句会随复核报告保存。

| 原图入口 | 可试指令 | 实际改动与验证 |
|---|---|---|
| `#drawings/edit/rabi`，图册第 4 页或独立 Rabi DXF | 把 XY 脉宽缩短 8 ns | 核对关联摘要后改独立 DXF 副本。以断轴前刻度读取高斯波形，保持读出起点、峰值与无关图元，回读并用 QuTiP 试算。T1 与 T2* 只做识别和圈注 |
| `#drawings/edit/readout`，图册第 11 页或 A01 底稿 | 把 R1 与 Q1 的间隙改成 160 µm | 仅修改 A01 概念版图，几何取自已校验的补绘包。对比 DXF、GDS 和 KLayout OASIS，给出两档网格的电容矩阵与能谱。用 KLayout 打开 `comparison.oas`，加载 `comparison.lyp` 查看增减区域 |
| `#drawings/edit/goal` 或 `#drawings/edit/design` | 末态激发概率 95% ± 0.1% 或互电容 46 fF ± 2 fF | 设置上下限，在约束内试算。查看模型假设和容差，必要时保留底稿。网格敏感时不认定达标 |
| 有可验证参数记录的平台链路图、矩形时序图、四孔底板 | 在 Q1 后添加隔离器，或孔径改成 3.2 mm | 逐项核对差别后从模板重绘 DXF。图框或布局可能变化，不计算器件性能 |

图册和 DWG 均保留原件。示例的 30 MHz 峰值、零失谐、结参数和介质均为模型假设。试算不能替代实机标定、网格收敛分析和制造签核。默认离线处理；启用本机模型时仍核对单位、范围和结构化结果。

### 扫描件与电路拓扑

扫描件 OCR 支持当前 PDF 页、单帧 PNG/JPG 及经摘要核验的 DWG 预览。识别进程在本机用 RapidOCR 和 ONNX Runtime。选择“工程信息”可从参数定位到原图，点“圈注所选位置”进入批注。分数低于 85% 的行只保留文字和位置。高分也要核对单位、负号、上下标和小数点。识别数据不会写入仿真参数。初次部署在 `platform` 下运行以下命令。离线环境可将第一条改成 `python -X utf8 scripts/prepare_ocr.py --wheelhouse 本机安装包目录`。

```powershell
python -X utf8 scripts/prepare_ocr.py
python -X utf8 scripts/prepare_ocr.py --check
```

电路拓扑从 PDF 矢量页、DXF 或可验证转换的 DWG 建立候选连接。点器件、网络或并联组查看对应端子与连线。“核对”列出无接点交叉、开路等疑点。可以导出带原件摘要、页码、坐标、图形依据和限制的 JSON。图册第 11 页的同名元件分属不同回路，按端口连接区分。框图流程、示意图和电气原理图的语义不同，不应直接把识别结果接入求解器。扫描页需取得矢量图才可分析线路。

### DWG、DXF 实体编辑

按句柄、图层、标注搜索或点选模型空间图元，选择平移、改写纯文本或调整半径。先试改、回读，点“查看交付文件”后决定是否另存。位移按图纸坐标输入，不能从图形单位推断时间。匹配专用规则的时序图和已验证参数模板沿用专用流程。T1、T2* 可识别和圈注。

本机 DWG 工作进程使用 ezdwg 0.24.0，可用 `python -m pip install --only-binary :all: --no-deps --target .venv/dwg ezdwg==0.24.0` 或在对应 Python 环境安装 `requirements-cad.txt`。仅可回读的二维模型空间允许修改。成功后以原生 DWG 为候选主文件，另附 DXF 交换件与 JSON 报告。DXF 的句柄可能不同。字体、扩展数据及元数据可能变化或缺失，须查看报告并在原 CAD 复核。含嵌入对象、复杂图形、旧版图块或其他不可核验结构的文件保留只读。

复杂 DWG 可选用独立的 Windows 工作站流程。需要运行中的完整版 AutoCAD、pywin32、可信本地 DWG 和支持硬链接的 NTFS 输出目录。先运行第一条，点“载入 AutoCAD 工作站清单”选择 objects.json。清单在浏览器内与原件摘要比对，选中图元后导出任务，复核其原件摘要、句柄、图层、类型及参数，将任务保存为 job.json，再运行第二条。原件及已有输出均不覆盖。

```powershell
python -X utf8 scripts/dwg_station.py inspect --source trusted.dwg --output objects.json
python -X utf8 scripts/dwg_station.py apply --source trusted.dwg --task job.json --output candidate.dwg
```

工作站从独立副本调用 ObjectDBX，另存后重新打开核对，并生成 `candidate.dwg.review.json`。本轮仅完成工作站协议和模拟 COM 验证。真实 AutoCAD 版本兼容性、OLE 内容、代理对象、块内部及布局需在目标站验收。

### Crq、读出谐振腔与双结 SQUID 联合仿真

在“图纸 → 识图改图与仿真”选择“原理图6.pdf”第 11 页，打开“电路拓扑 → 复核与建模”，选择“联合仿真”。原图、试改回读和完整的工作站投影共用建模流程。先看原图上高亮的两个回路与耦合电容，再选择接地方式、核对参数和模型边界，点“生成矩阵并求联合能谱”。输入框的示例值仅用于演练。

程序从电容两端的网络编号寻找连接 SQUID 和 LC 的唯一桥接支路，检查两端器件、接地、开路、无接点交叉、外部端接与连线依据。同名位号分属不同网络时分别处理。若出现第二条耦合路径、额外负载、歧义端口或未覆盖的投影，只保留可独立核对的部分。仅在确认模型假设后求解。图中未标定的元件参数需要工程输入。

#### 第 11 页怎样变成电容矩阵

量子比特岛 q 对应 N2，参考端为 N3。读出支路的 a、b 分别对应 N1、N4，端口 p 对应 N5。图中的 Crq 连接 N1 和 N2，Ct 连接 N4 和 N5。谐振腔的有源坐标为 r = a − b。N4 不能自动作为地处理。对每个电容支路按节点关联向量 v 累加 Cᵢ vvᵀ，去除参考端，按 q、a、b、p 排列得到

```text
       q          a          b        p
q    Cq+Crq     −Crq         0        0
a     −Crq      Cr+Crq      −Cr       0
b       0        −Cr       Cr+Ct     −Ct
p       0         0         −Ct       Ct
```

Cq 表示量子比特对地等效电容，包含结电容和并联寄生，排除 Crq。输入已含 Crq 的总电容会重复计入耦合。该矩阵由集总元件参数和连接关系组装。图上几何无法提供经过电磁场求解或量测校准的实际电容值。

端口假设确定后，在 q、r 和自由坐标下令自由电荷为零，逐个消元。降阶矩阵的两个对角元为 Cq + Cₘ、Cr + Cₘ，互项为 −Cₘ。求解器同时用解析关系校核消元结果。

| 可选边界 | 有效互电容 Cₘ | 适用限制 |
| --- | --- | --- |
| p 理想交流接地 | Crq × Ct / (Crq + Ct) | b 仍浮置，通过 Ct 提供回路 |
| p 开路或无 Ct 且 b 浮置 | 0 | 无其他对地寄生的理想极限，实际封装通常还有其他回路 |
| b 直接交流接地 | Crq | 仅作为明确选择的约束或沿用已识别的共地，Ct 不参与两个有源模式 |

#### 联合能谱与复核

取 A 为降阶电容矩阵的逆，采用 SI 单位。电容定域项给出 EC = e²Aqq / 2 与 fᵣ = √(Arr / Lr) / (2π)，交叉项正比于 Aqr。以电荷正交分量为 a + a†，模型为

```text
H/h = 4(EC/h)n² − (EJ,eff/h)cos φ + fᵣ a†a + gₙ n(a + a†)
EJ,eff = ℏ |Ic₁ + Ic₂ exp(2πi Φ / Φ₀)| / (2e)
gₙ = 2e Aqr Qzpf / h
g₀₁ = |gₙ ⟨0|n|1⟩|
```

采用静态磁通、零偏置电荷和无损单读出模式，忽略 SQUID 环路电感，保留反旋转项。未模拟 50 Ω 传输线、有限端口阻抗、线宽、退相干或测量保真度。模型的坐标与电荷约束可参考 [Chitta 等的超导电路量子化方法](https://arxiv.org/abs/2206.08320)。

- **联合能谱**　从 −0.5 至 +0.5 Φ₀ 等距取 201 点，另含非网格工作点。双支按单激发裸态子空间投影选取，再按频率排序。最低八级视图按能量排序。工作点频差、离散扫描最小频差和 2g₀₁ 含义不同，混合强时查看裸态权重。
- **电容矩阵**　检查节点、支路贡献、参考地、降阶矩阵和逆矩阵。存档包含支路关联向量、变换矩阵和消元残差。
- **哈密顿量**　工作点默认电荷截止 ±64，量子比特保留 10 态，谐振腔保留 8 态。每个磁通点用 ±80、12×10 的基底复算，最低八级相对能量和两条投影支的最大偏差超过 0.05 MHz 时拒绝输出。示例的 80 维矩阵按总宇称分块，CSV 仅存从 0 编号的上三角非零元，单位为 GHz。镜像填充下三角后对角化并减去最低本征值，得到联合跃迁频率。
- **归档与交换**　下载矩阵、能谱和哈密顿量 CSV，或保存完整仿真记录。归档将参数、边界、对象、原图、端口与本征值绑定。更换边界须重新试算。联合 DXF 保留支路和端口，并把模型边界另作说明。回读要求节点角色、支路器件、端口和接地相符。可按下文的复算命令从原始底图重新识别、组装矩阵并重算。

### 从改图回读到电路仿真

在“图纸 → 识图改图与仿真”中选定原图修订。三个入口共用同一套端口核对、局部模型求解与归档操作。

1. **原图**　选用“原理图6.pdf”的第 11 页，点“电路拓扑 → 复核与建模”。对照 N2、N3 和 CJ、J1、J2。左右两组同名 Cr、Lr 分别连接不同节点，不能按名称合并。网络号随底图和解析版本而变。
2. **本机试改**　在“图元编辑”内先生成修改预览，再点“复核与建模”。服务端重新打开候选主文件，显示改前和改后的连接差异。位号改动也会计入差异。没有发现差异不能证明电气等价。移动引线后若出现断端，需要先恢复连接。
3. **AutoCAD 工作站回传**　Windows 工作站可双击 [AutoCAD-Station.cmd](AutoCAD-Station.cmd)，也可以用上面的两条命令。工作站需安装 Python 3.11 或更高版本、tkinter 和 pywin32，并已启动完整版 AutoCAD。依次导出清单、在平台生成改图任务、在工作站执行任务并另存。回到原图的“图元编辑 → AutoCAD 回传”，选择同一次的任务 JSON、候选 DWG、回读 JSON。仅接受含两次模型空间清单的 QA-DWG-REVIEW/1 回读记录，旧版需重新生成。单个任务、候选和回读记录上限分别为 16 KiB、64 MiB、16 MiB。平台在线识别原图上限为 32 MiB。

平台检查原图与候选摘要、原任务、图层与句柄，重放单图元操作后比对改前、改后清单，再将可投影部分转为 DXF。若独立 DWG 解码与清单有可比冲突，回传被拒绝。有遗漏或修改目标未投影时只能复核。仅依据工作站清单的完整投影允许带警告的探索性试算。回读记录未做数字签名，摘要不能证明工作站身份。工作站文件可能含完整工程文字和图层数据，请仅在可信环境交换。实际 AutoCAD 版本、具体文件和打印结果仍需原生验收。

#### 支路、参数与结果

在“子电路建模”点选支路，核对橙色高亮的器件和两条网络。检查交叉、断端、接地和外部端接。示例数值需要主动填入，手工输入后需要重新确认。当前支持以下两种孤立模型。

- **双结 SQUID**　按图上位号显示两个临界电流的对应关系，填写 nA、总岛电容 fF 和以 Φ₀ 为单位的外磁通。图中 CJ 标识支路，无法据此得到总岛电容。求解单模电荷基哈密顿量并用 scqubits 复核工作点，输出跃迁频率、非谐性和磁通扫描。固定偏置电荷为零，忽略环路电感。网表使用平台的 SQUID 格式。
- **并联 LC**　填写 fF 和 nH，输出 SPICE 子电路、理想谐振频率、特征阻抗和电纳曲线。两种模型均省略边界以外的耦合及负载。流程框图、位图和不具备完整双端关系的支路不生成模型。

“等效图 DXF”只重绘所选支路，回读后的器件、网络及位号必须相符。等效图附带模型摘要，可作为单独的 CAD 工作副本导入，不包含原图的版式和外围网络。实际用于复算的是档案提供的“复算底图”。

“归档模型”会重新求解并比对模型摘要，允许显式选择同一项目、配置下的仿真归属对象。例如测量图仍属于采集与解调，SQUID 模型可归至 Q1。归档生成未校准的仿真运行、输入快照、报告、依赖和来源记录，不会发布图纸或调整工程参数。图元试改和工作站复核会把相应工作副本一并作为仿真输入保存。复核会话限当前身份和当前服务进程，有效期最长 30 分钟。

在“模型档案”下载原始 JSON 和复算底图。PDF 下载包含整册，DWG 的底图是本次建模所用的 DXF。以下命令在安装平台依赖的 `platform` 目录运行，文件名替换为实际下载名。

```powershell
python -X utf8 -m app.v2.circuit_replay circuit.json --vector source.pdf
python -X utf8 -m app.v2.circuit_replay circuit.json --vector candidate.dxf
```

按需加 `--sha256` 和可信档案摘要。不提供 `--vector` 时只依据档案内图谱复算。工作站投影和本机解码使用的转换规则可能不同，优先使用归档的精确底图。复算会核对器件端口、模型、参数、数值和扫描曲线，无须云端模型或数据库。

### 模型审图

原有离线和本机模型入口保留。“模型审图”使用独立的 [DeepSeek 对话接口](https://api-docs.deepseek.com/zh-cn/)。服务端读取环境变量 `DEEPSEEK_API_KEY`，模型名 `deepseek-flash`。仅本机预览服务在有密钥时默认显示可发送状态。其他部署须同时开启身份认证和 `QUBITATLAS_ENABLE_DEEPSEEK=1`。设置为 `0` 可禁用。只有点击“发送给 DeepSeek”才发送输入框内的用户文字，可能产生费用。请只填写脱敏文字。平台不自动提交图纸、文件名、OCR、拓扑或参数记录。

返回的建议只供审阅。原始文字和建议指令均须在本机解析，目标一致才可填入改图指令。填入后仍需单独解析、检查修改范围并执行预览。模型不能调用 CAD 或代替审批。

### 独立复算

下载复核报告、改前和改后文件。在同版本 `platform` 环境中，使用独立保存的报告 SHA-256 校验报告，再从两份几何文件复算。以下两条分别用于 Rabi 和 A01。未提供外部摘要时只能检查内部一致性。模板重绘和批注不适用此脚本。

```powershell
python -X utf8 scripts/replay_drawing_edit.py --report edit.json --before before.dxf --after after.dxf --report-sha256 $digest
python -X utf8 scripts/replay_drawing_edit.py --report edit.json --before before.gds --after after.gds --before-dxf before.dxf --after-dxf after.dxf --report-sha256 $digest
```

## 对象档案和制图规范

打开 [Q1 档案](http://127.0.0.1:8766/ui/#objects/OBJ-Q1/overview)，或在“工程对象”中按名称、编号或层级查找。分区地址采用 `#objects/{对象ID}/{分区}`，刷新后保留位置。对象 ID 仍归属于当前项目。更换项目或登录身份后会清理当前档案。

| 分区 | 可执行的操作 |
|---|---|
| 对象概览 | 查上级和子对象、配置、资料来源，导出本次读取的 JSON 档案。导出包含证据索引和预审记录，不含原始文件、用户凭据或其他对象的材料目录。 |
| 材料与工艺 | 在选定修订上登记规格、部位、层序、工艺、实际批号、样品、见证片和依据。规格号与工艺号在项目内复用。更正或撤回需给出原因，历史记录原样保留。 |
| 图纸与模型 | 区分直接归属图纸、映射的原理图页和交付包。新增图纸或设计交付时带入当前对象。 |
| 版图几何 | 查看 GDS 文件或单元定位。A01 经来源校对后可查看补绘层、包围盒及间隙。DWG 和 DXF 文件保留在图纸与交付清单中。 |
| 参数与指标、仿真 | 追查参数字典、对象修订、设计指标、模型合同和运行快照。Q1 可转入电场求解、能谱扫描及反向设计。 |
| 接口 | 查看直接端口、连接、对端和依赖。无直接端口时可查上级接口。 |
| 实测与验收 | 按样品查看测次与需求证据，Q1 可导入原始频谱或 Rabi 数据。按表单 08 的用途记录逐项预审。 |
| 修订与影响 | 核验候选、查看历次属性和对应变更单，打开影响评估。 |

预审仅允许对当前修订逐项追加。提交时必须附依据或原因，另一个用户先提交时需刷新后再核对。预审结果独立存为 `object_drawing_precheck`，不批准图纸或产品。读结果应使用 `drawing-checks` 接口，底层兼容旧的三值检查字段，缺件按保守的 fail 保存，同时在明细中区分 missing。旧修订可回查。预审通过不能代替签发或验收。

本机规范包独立存放在 `platform/data/reference/drawing-guide/`，按 `catalog.json` 和文件 SHA-256 校验。资料库包含项目评审稿、CAD 图框和样图、10 份表单及 35 张 B.2 送审索引，原图册未入库。复制部署时应随项目资料另行移交该目录，保持原始字节。当前源码分发清单不包含此目录。未安装时，既有预审仍可查阅，新增预审停用。

本地开发用 SQLite 由应用启动时补建新表。既有 Alembic 部署按项目迁移流程升级至 `0009_material_records`。运行旧进程时前端可能已更新而接口尚未加载，此时显示兼容视图。先备份数据并核对运行中的作业，再按既有部署方式重启服务。

## SQ-01 原图与工程对象

打开 [Rabi 图页](http://127.0.0.1:8766/ui/#sheets/4) 可查看 PDF 第 4 页，跳到 Q1、读出谐振腔、采集与解调等对象，也能查看对应 DXF、DWG 和试验配方。从工程对象的“参考图页”可跳回。图纸页顶部支持按图号、标题、信号或对象查找。

索引按原始文件 SHA-256 和页码定位。系统优先检查当前修订，无当前版时检查候选版。文件缺失、摘要改变或修订失效时，旧图页关联停用。改版后应重新核对原件，再更新 [图页索引](app/v2/drawing_sheets.py)。图中信号与对象的对应关系供复核，不会改写接口合同、标定值或核验状态。

| PDF 页 | 工程主题 | 复核要点 |
|---|---|---|
| 1、2 | JJ 低温 I–V、室温四探针 | 注意两页顺序与 001T 图包编号顺序相反。室温图的 J1/J2 并联，需核对被测支路 |
| 3 | 谐振腔共振频率与 Q | 核对 S₂₁ 测量条件和带宽定义 |
| 4 | Rabi | 同名 DWG 提取到 GJ2.455.004FL。DXF 的 50 ns 是轴标，实发脉宽另行标定 |
| 5 | Ramsey | 已有 PDF 图页，未找到单独的时序 DXF |
| 6、7 | T1、T2* | 第 6 页流程写 π，时序图写 π/2。确认制备脉冲后再执行 |
| 8、9 | T2echo、标准随机基准 | 两份对应 DWG 的标题栏均为室温电学测量框图，需核对原始图签 |
| 10、11 | 非谐性、色散耦合与读取 | 两页都标 AB1.000.000.0001，须用页码区分 |

### 核对和准备原件

在 `platform/` 运行。将路径替换为同时包含根目录图纸和 001T 压缩包或同名解压目录的位置。只读核对不会打开工程数据库。

```powershell
python scripts/import_sq01_drawings.py --source-dir 'D:\工程图纸' --check-only
```

新建本地样例库时可使用下列命令，也可给导入脚本指定 `--source-dir`。默认读取项目根目录。脚本只处理 SQ-01 导入清单，TGQ-20 图册及其散件另行管理。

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

真实图纸以**候选修订**导入。图纸页显示 DXF 矢量预览，PDF 可逐页翻阅与放大。原有的 4 张黄金案例占位图不计入有源文件的图纸。Visio 源件可下载后复核。

可选的 DWG 离线工具只读取已编目的 9 份测量图。先安装依赖，另行生成仅供审阅的预览与文字索引。

```powershell
python -m pip install -r requirements-cad.txt
python scripts/prepare_dwg_previews.py
```

在图纸详情点击“解析文件”可查看每条文字及其 CAD 实体句柄。3 份 001T 框图可在有相应字体的 Windows 环境生成 PNG。因部分字体替换，文字位置和字形需对照 CAD 原件。另 5 份 DWG 含嵌入对象，1 份旧版 DWG 转换时图块错位，仅提供文字。几何尺寸、公式和签发均需核对原件。预览文件位于数据目录下的 `previews/`，可重新生成。

## 研发边界与后续工作

V0.2 的当前工作区核对见 [SQ-01 工程待办与验收核对](../design/06-sq01-engineering-gaps.md)。其中列有真实资料缺口、场提取结果与参数库的关联、正式发布及部署验证。下段的身份认证说明适用于早期 MVP，V0.2 已有可配置的登录与角色鉴权。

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

运行 `python -m pytest -q` 检查完整测试集，运行 `python scripts/e2e_ui_smoke.py` 检查浏览器交互。Rabi 专项测试覆盖公开数据复算、合成计数、独立验证、模型、输入转换及压缩包解压复算。

现有 `data/platform.sqlite3` 的迁移副本已验证：22 个对象、22 个对象修订、12 个端口、6 条连接、6 个模型合同、5 条交付边、4 张图纸、2 个候选修订、2 个文件均进入目标表；16 张旧表仍以 `legacy_*` 保留。`0003` 校验通过后，删除 `legacy_*` 仍需单独审批，不在自动迁移中执行。

`/v1` API 当前端点：

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/v1/health` | 健康检查 |
| `GET` | `/v1/rabi/reference`、`/v1/rabi/reference.zip` | Q3 公开实验复算和离线包 |
| `GET` | `/v1/rabi/model`、`/v1/rabi/transmon` | 理想两能级 Rabi 概率和可调 Transmon 能谱 |
| `GET` | `/v1/rabi/protocol.md`、`/v1/rabi/templates/{name}` | 采集表和空白计数模板 |
| `POST` | `/v1/rabi/analyze`、`/v1/rabi/review.zip` | multipart 上传 scan、可选 check，冻结时附 pulse_ns 与 scan_sha256 |
| `GET` | `/v1/ready` | 就绪检查（数据库连通 + 文件库可写） |
| `POST` | `/v1/auth/login` | 本地用户/LDAP 登录并签发短期 token |
| `GET` | `/v1/auth/me` | 当前 principal 与角色 |
| `GET` | `/v1/projects` | 项目列表（含对象/图纸/需求/配置数量） |
| `GET` | `/v1/drawing-sheets?project_id=PRJ-SQ01` | 只读图页、候选关联、修订摘要和待复核项 |
| `GET` | `/v1/device?project_id=PRJ-SQ01` | 器件、契约、要求、原理图、参数记录、GDS 交付与仿真历史 |
| `GET` | `/v1/device/concept/{key}?project_id=PRJ-SQ01` | 下载本地补绘包中已校验的 pdf、dxf、dwg、gds、zip 或 manifest |
| `GET` | `/v1/device/layout-preview` | 按 project_id、file_id、cell、layer、datatype 读取矢量轮廓及包围盒 |
| `POST` | `/v1/device/bindings` | 绑定或更新器件的版图位置 |
| `DELETE` | `/v1/device/bindings/{object_id}?project_id=PRJ-SQ01` | 解除关联，保留先前快照 |
| `POST` | `/v1/device/parameters`、`/v1/device/parameters/{value_id}/review` | 新增候选参数值或记录复核结论 |
| `POST` | `/v1/device/simulate` | demo 示例，preview 按记录试算，save 保存仿真和输入快照 |
| `GET` | `/v1/device/runs/{run_id}?project_id=PRJ-SQ01` | 历史输入、结果、来源和当前过期原因，原始响应可离线复算 |
| `GET` | `/v1/drawings/{id}/revisions/{revision_id}/preview?page=4` | PDF 页码从 1 开始，省略时默认首页 |
| `GET` | `/v1/projects/{id}` | 项目详情 |
| `GET` | `/v1/objects` | 按项目/父对象/层级查询工程对象 |
| `GET` | `/v1/objects/{id}/dossier` | 汇总对象资料，演示与候选状态单独标记，不执行求解或判定达标 |
| `GET / POST` | `/v1/objects/{id}/materials` | 按修订查看用料及历史，登记、更正或撤回 |
| `GET / POST` | `/v1/objects/{id}/drawing-checks` | 按项目和修订查询预审，提交包含 previous_id 的检查结果 |
| `GET` | `/v1/drawing-guide` | 本地制图资料目录、分层交付项、预审定义和 B.2 索引 |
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

脚本执行 Alembic 0001→0009，检查表数量、参考数据、审计 append-only 触发器，并输出 JSON 报告。

本机未安装 PostgreSQL 时，可用 Windows 便携实例（下载 EDB PostgreSQL 16 到 `%TEMP%\quantum-pg16`，不改系统环境）：

```powershell
python scripts/postgres_local.py setup
python scripts/postgres_local.py rehearsal
```

`rehearsal` 默认使用 55432 端口，依次运行迁移演练与 `scripts/postgres_smoke.py`，结束后停止实例。2026-12-13 在独立临时 PostgreSQL 实例验证迁移至 `0009_material_records`，含版本表共 61 张表，审计触发器生效。验证范围包括 15 个对象、12 个端口、6 条连接、1 条交付链、4 个影响条目和 Q1 仿真快照。只有占位图纸时，正式发布覆盖率为空。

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

