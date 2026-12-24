# SQ-01 专项测量离线拟合

`scripts/fit_sq01_traces.py` 是可单独运行的 Python 3.11 脚本，仅需 NumPy 和 SciPy。它从一份 CSV 产生可复算 JSON，不调用服务，不写入测次、参数、审批或标定库。

试验资料目录 `output/SQ01-field-review/traces` 有 9 种输入模板和 9 份反例。Ramsey 和 T2* 共用一个振荡衰减模型。所有模板都明确标记为合成数据。不要直接修改标签冒充测量。

## 操作

在 `platform` 目录运行。新报告和示例目录默认不覆盖同名文件。

```powershell
$demo = "../output/SQ01-field-review/traces"
python -X utf8 scripts/fit_sq01_traces.py "$demo/s21.csv" --check "$demo/s21.json"
python -X utf8 scripts/fit_sq01_traces.py "$demo/ramsey.csv" --out tmp/ramsey-replay.json
python -X utf8 scripts/fit_sq01_traces.py "$demo/rejected/standard_rb.csv"
python -X utf8 scripts/fit_sq01_traces.py --examples tmp/new-trace-fixtures
python -X utf8 -m pytest tests/test_trace_fits.py -q
```

反例命令预期非零退出。重放检查原件摘要、报告摘要、方法、输入条件、参数、区间、残差与异常标记。重放用于验证计算可以复现，不代表实验来源经过认证。JSON 的 `status=exploratory` 表示拟合仅供探索，`status=review` 表示存在需要人工复核的质量提示。无法辨识或格式错误会拒绝拟合。

## 数据约定

用 UTF-8 CSV，表头和单位须按模板。第一行至表头前为唯一的 `# key=value` 元数据。所有类型都要给出 `sample_serial`、`object_id`、`kind`、`synthetic`、带时区的 `measured_at`、`temperature_k` 和 `reference_plane`。I–V 类另给 `device_scope=single` 或 `parallel`，其余类型需 `power_dbm`，多磁通拟合之外的非 I–V 类需给出 `flux_phi0`。额外的脉冲、判态、参考面校正、文件批次及去嵌信息可随元数据保留。未标合成的文件只会记为 `declared_unverified`。

| kind | CSV 列 | 方法、适用范围和限制 |
|---|---|---|
| room_iv | current_na,voltage_uv | 室温双向过零扫描，线性拟合电阻 kΩ 和偏置 µV。单支路与并联等效电阻分开解释，不换算低温临界电流。 |
| switch_iv | sweep_id,current_na,voltage_uv | 低温正向单调电流斜坡，另给 switch_voltage_uv。每个扫次取首次越阈且后续保持的电流区间，以中点估计开关电流。需要 12–500 次独立扫描。回跳、缺失越阈和右删失样例会拒绝。只报分布中位数与步进分辨率，不推断 Ic。 |
| s21 | frequency_ghz,s21_i,s21_q | 已校正电缆延迟的单个对称凹口，最小化 I/Q 两通道残差。已知线性幅值制，禁止直接代入 dB。求复常增益、中心、全线宽、Qₗ、Qc、Qᵢ。多个峰、非对称背景及强驱动需其他模型。 |
| flux_spectrum | flux_phi0,f01_ghz | 已提取的多磁通 f₀₁ 表，另给固定 capacitance_ff。用双结电荷哈密顿量拟合较大、较小的结电流。需校准的磁通轴并覆盖整数及半整数点。偏置电荷取零，电荷截断 64、96 复核。交换两结保持能谱，不能直接指派物理结编号。未从原始二维谱自动追峰。 |
| t1、t2echo | delay_us,p1 | 总自由演化时长 µs 和已判态概率，拟合 B + A exp(−t/T)。回波以总自由演化时间为横轴。 |
| ramsey、t2star | delay_us,p1 | 至少 40 个等间距延时，拟合指数衰减正弦和余弦分量。以 FFT 提供初值，返回 T₂* 和条纹频率绝对值。未辨识失谐正负、多频拍频、高斯衰减或欠采样混叠。 |
| standard_rb | cliffords,sequence_id,p_survival | 单比特标准 Clifford 随机基准。要求至少八种长度，每长度相同数量且至少四条独立序列。用 B + A pᵐ 拟合各序列生存率，EPC=(1−p)/2。未覆盖交织 RB、泄漏 RB 和逐门错误分配。 |

样例报告中，室温电阻约 9.000 kΩ，低温开关中位数 39.75 nA，复数 S21 的中心约 6.500 GHz，线宽 1.400 MHz，加载 Q 约 4642。固定电容多磁通样例拟合得到 42.50 和 13.00 nA。T1、Ramsey T₂* 和回波时间约 32.13、23.28 和 26.06 µs。标准 RB 每个 Clifford 错误率约 0.500%。这些是分别构造的软件试件，不可拼为同一器件的实测指标。

## 区间和异常

除开关分布外，置信区间按独立同方差残差、局部线性雅可比、Student t 临界值与一阶误差传播计算。开关分布使用固定种子 271，按独立斜坡重采样 3000 次，报告百分位区间。所有区间均未包含仪器系统误差、漂移、输入电容不确定度、概率判态偏置或样品间离散。相同样本重放不可作为独立验证。高噪声、边界解、参数相关、短时间窗、线宽采样或周期覆盖不足时查看 `flags`。汇总索引 `index.csv` 保留输入和报告摘要及每类反例的拒绝原因。

对称凹口可与 [Probst 等的复数谐振测量分析](https://arxiv.org/abs/1410.3365) 对照，当前实现采用受限的常增益模型。随机基准定义参考 [Magesan 等](https://arxiv.org/abs/1009.3639)及 [Qiskit Experiments 的标准 RB 指南](https://qiskit-community.github.io/qiskit-experiments/manuals/verification/randomized_benchmarking.html)。Ramsey 的参数含义见 [T₂* Ramsey 指南](https://qiskit-community.github.io/qiskit-experiments/manuals/characterization/t2ramsey.html)。双结模型可对照 [scqubits TunableTransmon](https://scqubits.readthedocs.io/en/v4.3/guide/qubits/tunable_transmon.html)。
