# SQ01-CASE-001 原始记录转换

在装好平台依赖的环境中进入 `platform/`。仅处理来源可信、已停止写入的本地文件。工具只读取命令指定的采集文件和标定记录，不搜索目录，不连接仪器，不写数据库。HDF5 需要另装可选依赖 `python -m pip install h5py==3.13.0`。

## 已有计数

已有符合下列表头的 UTF-8 CSV 可直接交给工作台。若仪器输出为 HDF5 计数表，按下方约定提供 `/records`，再运行转换。

| 批次 | 字段顺序 |
| --- | --- |
| A 标定 | `sample_serial,run_id,block_id,drive_hz,duration_ns,n0,n1,n_other,shots` |
| B 验证 | `sample_serial,run_id,block_id,sequence,pulse_ns_per_X,n0,n1,n_other,shots` |

```sh
python scripts/convert_rabi_counts.py scan A.h5 scan.csv --format counts-h5
python scripts/convert_rabi_counts.py check B.h5 check.csv --format counts-h5
```

每份文件只含一个样品和一次采集，`n0 + n1 + n_other = shots`。同一 A 区组内时长唯一，所有区组共用一个驱动载频，单位为 Hz。B 使用相同样品和不同的采集编号，每个区组各含一行 I、X、XX。I 时长为 0，X 与 XX 都填冻结的**每个 X 脉冲时长**，单位为 ns。工作台还会检查扫描点数、拟合质量、B 的完整性和脉宽匹配。

## 单发 IQ

先在独立的读出标定批次确定线性判别参数，保留该批次原始数据。以下参数只演示文件写法，请替换为对应样品、读出链和增益下的标定值。保存为 `classifier.json`。

```json
{
  "sample_serial": "DEMO-1",
  "calibration_run_id": "DEMO-READOUT",
  "w_i": -1.0,
  "w_q": 2.0,
  "threshold": 0.5
}
```

每一行必须来自一次独立读出。UTF-8 CSV 或 HDF5 表的字段顺序如下。

```csv
sample_serial,run_id,block_id,drive_hz,duration_ns,shot_index,shots,I,Q
```

```csv
sample_serial,run_id,block_id,sequence,pulse_ns_per_X,shot_index,shots,I,Q
```

前五列相同的行须连续排列，组内重复填写总次数 `shots`，至少为 2。组内 `shot_index` 从 0 依次递增至 `shots - 1`。I、Q 必须是同一坐标系下的有限数值。工具逐次判定 `w_i × I + w_q × Q ≥ threshold` 为 1，其余为 0。二分类固定写入 `n_other = 0`，无法据此排除泄漏。若有独立识别的第三类，请用计数输入。

```sh
python scripts/convert_rabi_counts.py scan A.csv scan.csv --format iq-csv --classifier classifier.json
python scripts/convert_rabi_counts.py check B.h5 check.csv --format iq-h5 --frozen-scan scan.csv.json
```

两批均可选 `iq-csv` 或 `iq-h5`。先在工作台分析 A，按硬件时钟选择并冻结候选脉宽，再采集 B。B 转换时请把 A 的输出 CSV 和配套 JSON 保留在同一目录，工具会核对摘要并沿用 A 的分类参数。B 不接受新的分类参数。读出标定、A、B 必须使用三个不同的采集编号。若只有 A 的计数，无法通过此工具恢复当时的 IQ 分类器。

**禁止把平均 I/Q、平均幅度、已拟合轨迹或公开 Q3 模拟读出当作逐次结果。** 索引校验可以发现缺行和重复行，无法判断被人为复制的均值。请保留仪器导出设置和单发记录。

## HDF5 表约定

文件根目录的 `/records` 必须是本地一维复合数据集，每个元素对应上述表的一行。字段名称、大小写及顺序均与相应 CSV 表头一致。缺省不猜测厂商目录结构。拒绝外部链接、虚拟表及外部存储。

| 字段 | NumPy 类型示例 |
| --- | --- |
| `sample_serial`、`run_id`、`block_id`、`sequence` | 定长 UTF-8 字节串，例如 `S96` 和 `S2`。写入前确认字节长度，防止截断 |
| `shot_index`、`n0`、`n1`、`n_other`、`shots` | 整数，例如 `i8` |
| 其余数值 | 整数或浮点数，建议 `f8`，避免单精度脉宽出现舍入差异 |

单条复合记录最多 2048 字节。转换后的 CSV 受工作台的 5000 行和 2 MiB 限制。

## 第三方复核

每次转换生成指定的 CSV 和同名追加 `.json` 的转换记录，已有文件不会覆盖。记录包括输入、输出、脚本、分析模块的 SHA-256，转换格式、版本信息、行数与总次数。IQ 还记录判别规则和参数，B 可追溯到 A 的文件和记录摘要。

普通分析读取转换后的计数 CSV。使用[测次归档与独立复算](rabi-archive.md)时，A、B 两批请采用相同原始格式，例如均选 `iq-csv`，并分别附上原始文件与转换记录。请将对应版本的转换脚本、分析模块和含原件复算包一并交给审查者。第三方可在新目录按相同参数重跑并核对 CSV 摘要。摘要用于比对文件内容，不能证明采集时间或实验来源。
