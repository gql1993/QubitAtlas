# Sah 等人 Q3 实验的独立复算

数据来自 Aashish Sah、Suman Kundu、Heikki Suominen、Qiming Chen 和 Mikko Möttönen（2024）的[公开数据与制图代码 v1](https://doi.org/10.5281/zenodo.11234843)，与论文 [Decay-protected superconducting qubit with fast control enabled by integrated on-chip filters，图 4e](https://www.nature.com/articles/s42005-024-01733-3#Fig4) 配套。数据按 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) 提供。随附 JSON 为作者原件，独立编写的复算脚本和计算结果由 QubitAtlas 提供，无原作者背书。

- 归档 Zenodo_submission.zip 的 SHA-256 为 `55650783ea532e874598ece1abf8a0cde269d87f7a467947312107d6cbc57453`
- 归档成员 `Zenodo_submission/data/Half_wavelength_resonant_subharmonic_spectroscopy_data.json` 的 SHA-256 为 `2aecfd0d05ef03e9c71413a9a61ed2c9afdab2a94c469d1ed64e3ad4db726293`

## 复算步骤

1. 从 `Resonant.rabi_oscillation` 提取读出、时长与驱动频率，保留 10 至 520 ns 的非均匀采样时间。11 个频率各有 201 个读出点。
2. 逐条将信号减均值、除标准差。用 0.5 至 100 MHz 的 Lomb–Scargle 周期图找初值，再等权拟合 y(t) = b + exp(−γt) [a cos(2πft) + c sin(2πft)]。时间以 μs 计，f 以 MHz 计，γ 取 0 至 5 /μs，f 搜索范围限定为初值附近 ±1 MHz 且大于等于 0.01 MHz。输出恢复原量纲，残差为读出减拟合。
3. 将 11 个频率估计等权拟合为 sqrt(fR² + (fdrive − fcenter)²)。频率标准误来自这一步的局部协方差，限于残差独立同方差的假定。系统误差、逐曲线误差差异与模型偏差另查。
4. 联合估计 17.60048 MHz，中心 5604.10329 MHz。5605 MHz 切片单独拟合为 17.55847 MHz。论文的 17.57 MHz 仅作事后对照。各切片配置和拟合方法详见 `refit.py`。

## 复核边界

实测为模拟读出，归档中这组数据缺少逐发分类计数。可以重算频率，无法据此验证 SQ-01 的 I、X、XX 序列，28.41 ns 也只表示外部实验在理想共振方波条件下的半周期。模型给出的 P₁ 与实测模拟量单位不同。
