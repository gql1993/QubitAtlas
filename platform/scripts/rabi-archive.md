# SQ-01 Rabi 测次归档与独立复算

此流程用于一个在用芯片样品的三次独立采集，分别为读出标定、A 扫脉宽、B 验证 I、X、XX。公开 Q3 数据只用于软件复算，初始化样品与演示文件不能作为本机实测依据。归档生成待复核记录，工程师仍须审查并签认。

## 采集与归档

1. 在 SQ-01 项目登记芯片样品，核对序列号。在设备页进入「核对资料」，确认 Rabi 配方修订关联了可读取的时序图原件。候选修订允许留档，须另行核准。
2. 独立读出标定后保存原件、标定编号与分类器 JSON。已有计数须在 JSON 中提供 `sample_serial`、`calibration_run_id` 和 `rule`，其中 `rule` 写明实际读出规则。可加 `calibration_sha256` 绑定标定原件。线性 IQ 转换须使用转换时的分类器原文件，详见[记录转换与表头](rabi-inputs.md)。
3. 在 Rabi 工作台「SQ-01 导入测次」导入 A 的计数 CSV，分析后按实际时钟冻结脉宽。展开「归档原件与恢复测次」，选择样品和配方，填写标定、采集和冻结时间，温度、功率、参考面及外磁通。附上独立标定、分类器、实发波形原件，预先记录对比度下限、回返偏差上限、未分类占比上限及处理不确定度的判定规则。
4. 点击「归档 A 及冻结证据」，在历史记录中下载 A 的「含原件 ZIP」。在采集 B 前，将 A 包 SHA-256、冻结时间和判据通过独立于归档库的实验记录留存。仅保存 A 包内部的校验文件无法证明冻结时间。
5. 用同一样品与冻结波形采集独立 B。若页面已关闭，从 A 的历史记录选择「复算并恢复」。导入 B 的计数，填写 B 实际工况并点击「归档 B 与 A+B 复算包」。下载 B 的「含原件 ZIP」。登记时间晚于 B 采集或 A、B 工况不一致时，另核对外部冻结凭证或工况映射。

所有时间须带时区，例如 `2026-12-13T10:15:00+08:00`。读出标定早于 A，A 采集不晚于冻结，冻结早于 B。计数 CSV 上限 2 MiB，JSON 附件每份上限 1 MiB，其他附件每份上限 32 MiB。若计数来自转换，A 和 B 都应随附原始采集文件及对应转换 JSON，并使用相同原始格式。平台核对摘要和关联关系，原始 HDF5 与 IQ 需由复核方独立重跑转换。波形、仪器文件与样品标识均随包导出，按项目权限保管。

## 第三方离线复算

取得两个原始归档 ZIP 和独立留存的 A 摘要，分别核对 ZIP 的 SHA-256。确认来源和随包脚本后，在独立环境中把两包命名为 `A.zip` 和 `B.zip`。在两包所在目录运行 PowerShell，按提示输入**采集 B 之前独立留存**的 A 摘要。

```powershell
Get-FileHash A.zip,B.zip -Algorithm SHA256
$recorded = Read-Host "请输入独立留存的 A 包 SHA-256"
Expand-Archive -LiteralPath B.zip -DestinationPath AB-review
Set-Location AB-review
python -m pip install -r requirements.txt
python -X utf8 rabi_replay.py --frozen ../A.zip --frozen-sha256 $recorded
```

脚本核对 B 包内文件、A 全包摘要、原 A 计数、脉宽、样品与配方修订、冻结判据、波形、标定与分类器。重新分析的结果在 `recalculated/`，与 `expected/` 的 JSON 逐字段比较。复核者还需查看 `evidence/case_card.json` 中的工况、原件文件名和警告，抽核 `raw/` 计数、独立采集凭证和波形实际下发记录，并按事先约定的规则作出判断。复算一致不能单独证明仪器来源、时间先后或门保真度。

## 接口对接

以下路径均以 `/v1/rabi/archives` 为前缀。启用权限控制时，写入需测试工程师或管理员权限。普通分析与普通导出均不写入测次。

| 调用 | 用途 |
| --- | --- |
| `GET` | 返回可选 `samples`、`recipes` 和历史 `items` |
| `POST` | 归档 A，上传 `scan`、`waveform`、`calibration`、`classifier` |
| `POST /{A测次ID}/check` | 归档 B，上传 `check`，沿用 A 的冻结资料 |
| `GET /{测次ID}/package` | 下载归档时生成的原件包 |
| `GET /{测次ID}/replay` | 复算并返回卡片、结果和对应计数 |

两个 POST 均使用 `multipart/form-data`，转换计数加传 `source` 和 `conversion`。以 `metadata` 字段传入 JSON 字符串，摘要均用小写 SHA-256。字段实例如 [test_rabi_archive.py](../tests/test_rabi_archive.py) 中的 `post_a` 和 `post_b`，这些值仅供隔离测试。

| 适用阶段 | metadata 字段 |
| --- | --- |
| 共同 | `measured_at`、`temperature_k`、`power_dbm`、`reference_plane`、`flux_phi0` |
| A | `sample_id`、`recipe_revision_id`、`calibration_at`、`frozen_at`、`scan_sha256`、`pulse_ns`、`clock_ns`、`min_contrast`、`max_return_error`、`max_other_fraction`、`decision_rule` |
| B | `check_sha256`、`frozen_zip_sha256`，后者为 A 归档响应中的 `zip_sha256` |
