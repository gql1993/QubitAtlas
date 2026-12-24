# SQ-01 版图、电场、电容与能谱联动

[打开 Q1 场求解工作台](http://127.0.0.1:8766/ui/#device/OBJ-Q1/field) · [CAD 联调](http://127.0.0.1:8766/ui/#device/OBJ-Q1/layout-check) · [参数化设计](http://127.0.0.1:8766/ui/#device/OBJ-Q1/design)

## 先看结论

A01 是依据工程资料制作的概念补绘。这里用它检验电容偏大时，单改读出间隙能否把工作频率拉到目标范围。

| 768 × 768 网格 | Q1–R1 互电容 fF | 总岛电容 fF | f₀₁ GHz | α MHz | 与 384 网格的频差 MHz |
| --- | ---: | ---: | ---: | ---: | ---: |
| A01 原尺寸 | 51.58 | 1821.18 | 1.2252 | −10.85 | 5.83 |
| 只将 R1–Q1 间隙从 130 改为 200 µm | 39.21 | 1815.40 | 1.2272 | −10.89 | 5.66 |
| 保持间隙 130 µm，十字岛两臂宽度缩至 25% | 21.17 | 909.11 | 1.7277 | −21.93 | 32.97 |

三行都取双结临界电流 20、18 nA，外磁通 0.1 Φ₀，附加结电容为零，R1、XY 静电接地。基片相对介电常数取 11.7，厚 430 µm，真空顶盖高 2000 µm。这些值供试算，尚未得到实物标定。间隙增大时互电容下降约 24%，预测频移约 1.93 MHz，小于两档网格之间的差值。优先核对岛尺寸、同层地、背面金属和实际叠层，再决定是否调整读出间隙。

## 操作与输入

1. 打开工作台，选择 A01 或本项目有效的交付 GDS。A01 使用 12,500 µm 见方的周期单元。支持改变两处间隙、R1 线宽和 Q1 十字岛两臂宽度，四个端点固定。CAD 联调页的已核对变体可带入 R1–Q1 间隙，工作台按 A01 重建，其他参数取默认值。
2. 选择材料和边界，设定结电流、磁通、两结附加总电容和端接。结电流不从版图定位符推断。若几何已包含相应电容，避免重复计入。
3. 点击“求解电场与能谱”。选择 Q1、R1 或 XY，矩阵高亮列对应 1 V 激励端，其余端保持 0 V。场强图在真空侧的标注高度取样，使用平方根色阶。电势在界面取样。两图显示 128 × 128 分块均值，白线为读回轮廓。探针的金属标签代表块内覆盖最多的金属，不能当作亚网格探针。
4. 修改一项设置重新求解，查看较上次的变化与粗细网格差异。按钮可导出两档矩阵 CSV、当前激励的场采样 CSV 和完整 JSON。修改设置即清除旧图及旧下载入口，历史对照只保留在本页会话中。
5. 在 1–1000 fF 设计域内且截断复核通过时，可将四个输入带入参数化设计。反向设计默认固定提取的 CΣ，可手动解锁。下载两份 JSON 可复核关联。只要基线四项与带入值一致，设计报告就包含调用方提供的 `field_reference_sha256`。页面不会将场结果登记为确认参数，反向搜索也不会重写版图。

### GDS 导体选择

| 电极 | A01 层 / 数据类型 | 对应几何 |
| --- | --- | --- |
| Q1 | 905 / 0 | 十字岛 |
| R1 | 904 / 0 | 读出谐振器金属 |
| XY | 902 / 0 | 驱动电极 |
| 地 | 909 / 0 | 同层地引出 |

A01 每次核对原 GDS、清单与几何，变体重新写出 GDS 并用 KLayout 读回逐层异或。贯通线、Z 线、SQUID 和结定位符不纳入静电模型。A01 的底图尺寸与工艺信息仍需核实。

项目交付件按文件摘要、修订、顶层单元、图层与数据类型选择。导体在同一顶层下展开并转换为 µm。四层按同一金属高度解释，地层可空。计算框居中，边长为所选金属外包框长边的 1.4 倍。每个信号电极和所选同层地需分别占用不同的层与数据类型组合，每层合并后须单一连通且无孔。多网同层、负片开槽地、跨层互连和过孔需先整理成受支持的独立金属轮廓。断路、接触、相交、网格无法分隔等情况会被拒绝。待核验的交付件保留候选标识。界面上的图层选择不写入工程对象绑定。

## 模型和复核边界

- 在零厚共面金属与分层介质上求静电场。上下接地，侧面周期延拓，金属外界面自由电荷为零。用格心采样离散平面，在 z 方向解析求解拉普拉斯方程。设格距为 Δ，平面差分波数平方为两方向 `[2 sin(πm/N)/Δ]²` 之和。将界面电势变换为单格电荷的乘子为 `ε₀ Δ² k [εᵣ coth(k h基片) + coth(k h顶盖)]`。零模按 `k coth(kh) → 1/h` 处理。服务端用预条件共轭梯度法解导体电荷。
- 按 Q1、R1、XY 顺序依次设定 1 V，并按导体求电荷和。矩阵满足 `Q = C V`，列为激励，行为响应。互电容为对应非对角项的相反数，对地电容为行和。导出同时保留对称化前矩阵、互易差、每列残差、屏蔽板及同层地电荷。定义可核对 [Ansys 的矩阵定义](https://ansyshelp.ansys.com/public/Views/Secured/Electronics/v242/en/Subsystems/Maxwell/Content/CapacitanceinTermsofChargesandVoltages.htm)和[逐列激励说明](https://ansyshelp.ansys.com/public/Views/Secured/Electronics/v251/en/Subsystems/Q3DExtractor/Content/Q3D/CapacitanceandConductionSolution.htm)。计算由 QubitAtlas 本地求解器完成。
- 外部端接地时几何等效电容取 C₁₁。对净电荷为零的浮置端集合 F，取 `C₁₁ − C₁F CFF⁻¹ CF₁`。在该结果上加一次附加结电容得到 CΣ。详见[接地与浮置条件](https://ansyshelp.ansys.com/public/Views/Secured/Electronics/v251/en/Subsystems/Q3DExtractor/Content/Q3D/TNMatrixReductionGroundFloat.htm)。
- 单岛哈密顿量取 `4 E_C n² − E_J,eff cos φ`，偏置电荷为零。充电能为 `e²/(2CΣ)`，有效结能取两结相量和的模乘以约化磁通量子。对角化最低三个能级，输出 f₀₁、f₁₂、E₀₂/h 和 α = f₁₂ − f₀₁。常规截断为 64，用 [scqubits TunableTransmon](https://scqubits.readthedocs.io/en/v4.3/guide/qubits/tunable_transmon.html) 在截断 96 下复核。差异超过 1 kHz 会保留矩阵并停止给出能谱。这个阈值只检查电荷基截断。
- 每次按 N 和 N/2 两个网格求解，电容相对差以细网格为分母。总电容相差超过 3% 或 Q1–R1 互电容相差超过 5% 会提示复核。粗网格断线时差值留空。两档差值无法证明连续极限收敛，网格加密也不会消除错误的材料与边界假设。
- 模型未计算传播、谐振模、端口阻抗、回路电感、金属厚度、损耗和温度效应。互电容不能直接解释成动态耦合率。用于流片或验收前还需要原始工艺版图、实际层叠和封装、结参数以及同样品测次。必要时用独立三维场解和实测校准。

## 反向设计与试验 GDS

25% 臂宽方案的 CΣ 约为 909.11 fF。将它固定，在项目指标修订 RREV-SQ01-F01-0001 指定的 0.5 Φ₀ 下，搜索结电流 12–55 和 8–40 nA。项目频率目标为 4–6 GHz。另设试算约束 α 为 −350 至 −180 MHz、EJ,eff/EC 至少为 20。在这些条件下未找到可行解。前表使用 0.1 Φ₀，两次工作点不同。

允许电容在 50–115 fF 范围搜索后，一组候选为 42.5091 和 13.0078 nA、82.4800 fF、0.5 Φ₀，模型目标为 5 GHz 和 −265 MHz。试验版图以 A01 的 25% 臂宽方案为起点，将四个导体的平面坐标统一乘以 0.146533，基片厚度和顶盖高度不变。搜索仅调一个平面比例，采用交付 GDS 的计算框，重新求场求根。没有对原电容直接乘以缩放系数。

试验版图只含四个导体，顶层为 `SQ01_SCALE_TRIAL`，数据库单位 1 nm。它通过临时 SQLite 工程中的设计交付接口重新读入。KLayout 核对四层异或面积均为零，相对理想缩放顶点最大舍入位移 0.654 nm 以内。原始 A01、正式交付件与实际工程参数保持不变。缩放也改变了线宽、间隙与引出位置，尚未检查连接、阻抗、工艺或可制造性。

| 网格 | CΣ (fF) | f₀₁ (GHz) | α (MHz) |
| --- | ---: | ---: | ---: |
| 384 | 81.800 | 5.01965 | −267.37 |
| 512 | 80.702 | 5.05189 | −271.28 |
| 768，搜索使用 | 82.480 | 5.00001 | −265.00 |
| 1024 | 83.285 | 4.97703 | −262.25 |
| 1280 | 83.701 | 4.96530 | −260.85 |
| 1536 | 83.307 | 4.97641 | −262.18 |

更细的三档没有参与缩放选型，频率分布为 4.965–4.977 GHz。结果随网格非单调变化，不能据此声称频率精确到 MHz。该案例检验计算流程，未使用 SQ-01 真机制版 GDS 或频谱测次。

## 第三方复算

工作台的接口为 `GET /v1/device?project_id=PRJ-SQ01` 和 `POST /v1/device/field`。取前者的 `field_defaults` 补入 `project_id` 即可提交 A01 计算。也可以用导出报告的 `request` 对象在有相同资料的项目上重新计算。交付文件 ID 只在所属项目有效，临时试验 ID 无需迁入正式库。

在离线复算包根目录运行下列命令。推荐 Python 3.11、NumPy 1.26.4、SciPy 1.15.3。GDS 几何复核额外使用 KLayout 0.30.7 的 Python 绑定。

```powershell
python -X utf8 check_qubit_field.py --all
python -X utf8 check_qubit_field.py A01-arm25-768.json --design design/analysis.json
python -X utf8 check_qubit_field.py A01-arm25-768.json --design design/free-capacitance.json
python -X utf8 design/check_qubit_design.py design/analysis.json
python -X utf8 design/check_qubit_design.py design/free-capacitance.json
python -X utf8 check_trial_gds.py trial/scale-trial.gds trial/trial-768.json A01-arm25-768.json 0.146533
python -X utf8 check_qubit_field.py trial/trial-512.json trial/trial-768.json
python -X utf8 check_qubit_field.py trial/trial-768.json --refine
```

`comparison.csv` 比较 A01 的三种几何和两档细网格。`design/analysis.json` 固定提取电容，`design/free-capacitance.json` 允许搜索电容。`trial/refinement.csv` 是试验版图六档重算结果。`verification.txt` 和 `trial/verification.txt` 记录复核输出。JSON 的摘要为去掉顶层 sha256 后、按键排序、无多余空白、UTF-8 编码的 SHA-256。请保留原文件。导出内容包含所选版图轮廓，外发前应核对资料范围。

独立脚本从导出的多边形重建网格、核对网格摘要，在金属外求电势后积分电荷，复核电容矩阵、界面电势、端接和单岛能谱。使用复数跃迁矩阵及稠密本征分解。它与服务端采用不同未知量和求解实现，物理模型与网格约定相同。摘要可查改动，不能替代来源认证。

在安装平台依赖的开发环境中，还可从 `platform` 目录重新生成一份独立试验件。输出目录须为新目录，以保留既有结果。

```powershell
$pkg = "../output/SQ01-field"
python -X utf8 -m scripts.field_scale_trial "$pkg/A01-arm25-768.json" "$pkg/design/free-capacitance.json" "$pkg/replay-trial"
python -X utf8 scripts/e2e_field.py
```

临时库的文件 ID 每次重新分配，比较时以 GDS 摘要、导体轮廓、输入条件、网格和物理量为准。试验件页面截图取自另一次独立浏览器导入，场报告的文件 ID 与本次临时库不同。
