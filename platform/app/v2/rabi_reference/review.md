# QubitAtlas 单比特 Rabi 复算包

先读 `REPORT.md`，再核对 `manifest.json` 的来源、生成时间和 Python 版本，检查 `parameters.json` 的模型输入及测次信息。建议在独立环境审阅后运行随包脚本。依赖安装完成后可离线运行，无需 QubitAtlas 服务或实验室账号。

```shell
python -m pip install -r requirements.txt
python rabi_replay.py
```

脚本先核对 `SHA256SUMS.txt`，再从原件重算，结果写入 `recalculated/`。保留 `expected/` 作为导出时的记录。逐字段比较 JSON，浮点数按相对容差 1e-5 或绝对容差 1e-8 比较。这些数值容差仅用于程序回归检查。CSV 便于另行作图，残差为观察值减拟合值。哈希可发现文件变化，来源、采集先后和归属需通过归档或实验日志核实。请单独留存并传递压缩包摘要。

- **外部 Q3** 的原始 JSON、数据许可及方法在 `rabi_reference/`。也可以从 [Zenodo](https://doi.org/10.5281/zenodo.11234843) 下载原始压缩包，再运行 `python rabi_replay.py --archive Zenodo_submission.zip`。程序只读其中指定的 JSON。
- **SQ01-CASE-001** 的计数原件在 `raw/`。A 扫描拟合以 shots 为权重，频率标准误基于局部拟合，重复区组单独给出结果。B 的 X 和 XX 使用相同单脉冲时长，I 取 0。B 缺失时只复算标定。核验范围从已上传的计数开始，单发判别需另行取得仪器原件和判别规则。
- 若选用了模型，`prediction.json` 给出各采样时长的理想 P₁，同一时长共用一个预测值。`spectrum.json` 为可选的器件参数计算结果。两者的假设随结果保存。

## 核对标定冻结记录

在采集 B 之前，冻结单脉冲时长并导出仅含 A 的包，另存为 `frozen-A.zip`。在独立的带时间戳的实验记录中登记该包的 SHA-256 和实际波形摘要。Windows 可运行 `Get-FileHash .\frozen-A.zip -Algorithm SHA256`。请保留原包，重新打包会改变摘要。

在解压的 A+B 包内，可用 `python rabi_replay.py --frozen ../frozen-A.zip --frozen-sha256 登记的64位摘要`。脚本核对原始包摘要、A 的字节内容和选定脉宽。若未提供这两个参数，默认只检查当前包，无法核实是否在 B 之前完成冻结。现场时序、读出配置与波形一致性仍需复核实验记录。
