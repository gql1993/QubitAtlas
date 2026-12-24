"""Build self-contained, stateless review archives without touching the project DB."""

from __future__ import annotations

import io
import sys
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from . import rabi_replay as replay
from .rabi_reference.refit import SHA, SOURCE

BASE = Path(__file__).resolve().parent
RESOURCES = BASE / "rabi_reference"


def _summary(result, prediction, device):
    if "summary" in result:
        s = result["summary"]
        sections = [
            "# Q3 公开实验复算报告",
            "数据来自 Sah 等人的[公开归档](https://doi.org/10.5281/zenodo.11234843)。"
            "对象为外部装置 Q3，信号为模拟读出量。详见[方法与来源](rabi_reference/README.md)。",
            f"共 {s['points']} 点。按驱动频率分别拟合 11 条时间曲线，再拟合频率随失谐的变化。",
            f"- 共振 Rabi 频率 {s['global_rate_MHz']:.6f} MHz，条件标准误 {s['rate_se_MHz']:.6f} MHz\n"
            f"- 驱动中心 {s['drive_center_MHz']:.6f} MHz\n"
            f"- 理想共振方波半周期 {s['ideal_half_period_ns']:.5f} ns\n"
            f"- [论文图 4e](https://www.nature.com/articles/s42005-024-01733-3#Fig4) "
            f"报告 {s['quoted_rate_MHz']} MHz，本次相对偏差 {s['relative_difference_pct']:+.4f}%\n"
            f"- 各切片 R² {s['slice_r2_min']:.5f} 至 {s['slice_r2_max']:.5f}，"
            f"频率残差均方根 {s['frequency_residual_rms_MHz']:.5f} MHz",
            "此结果只用于检验复算流程。读出未经概率标定，不能直接减去模型 P₁，也不能从中得到 SQ-01 的脉宽。",
        ]
    else:
        f = result["fit"]
        sections = [
            "# SQ01-CASE-001 · Q1 计数复算报告",
            "原始来源和独立性待复核。按上传计数分析，读出未校正。",
            f"样品 `{result['sample_serial']}`，A 测次 `{result['run_id']}`，载频 {result['drive_hz']} Hz。",
            f"- 拟合频率 {f['frequency_mhz']:.6f} MHz，R² {f['r2']:.6f}\n"
            f"- 理想半周期 {f['pi_ns']:.5f} ns，条件标准误 {f['pi_se_ns']} ns\n"
            f"- A 的 SHA-256 为 `{result['scan_sha256']}`",
        ]
        if result["pulse_ns"] is not None:
            sections.append(f"记录的每次 X 脉宽为 {result['pulse_ns']} ns。请查验冻结前后的时间戳和波形。")
        val = result["validation"]
        if val:
            sections.append(
                f"## B 测次 `{val['run_id']}`\n\nSHA-256 为 `{result['check_sha256']}`。"
                f"共 {len(val['blocks'])} 个区组，逐组结果见 `expected/results.json`。"
            )
            rows = ["| 量 | 点估计 | 95% 区间 |", "|---|---:|---:|"]
            for key, stats in val["sequences"].items():
                rows.append(f"| P₁({key}) | {stats['p1']:.5f} | [{stats['low']:.5f}, {stats['high']:.5f}] |")
            for key, label in (("contrast", "X − I"), ("return_error", "XX − I")):
                stats = val[key]
                rows.append(f"| {label} | {stats['value']:.5f} | [{stats['low']:.5f}, {stats['high']:.5f}] |")
            sections.append("\n".join(rows))
            sections.append("比例采用 Wilson 区间，差值采用 Newcombe 区间。区间假定试次独立，需另查区组漂移。")
        else:
            sections.append("仅完成 A 的标定分析，未提供独立的 I、X、XX 验证。")
        if result["warnings"]:
            sections.append("## 需复核\n\n" + "\n".join("- " + note for note in result["warnings"]))
        sections.append(
            "请按[案例卡](protocol.md)复核样品、判别规则、波形、实发时长、分组和预设判据。"
            "不同测次编号不能证明独立采集。仅凭 Z 基计数无法判定翻转轴或门保真度，本报告不作验收结论。"
        )
    if prediction:
        sections.append(
            "## 条件预测\n\n"
            f"Ω/2π = {prediction['drive_mhz']} MHz，失谐 = {prediction['detuning_mhz']} MHz。"
            "模型使用两能级近似、基态初态和矩形脉冲，在采样时刻输出理想激发概率。"
            "驱动强度需独立标定。拟合曲线和人为调整的参数均不能充当独立预测证据。"
        )
    if device:
        sections.append(
            f"器件模型在所列假设下给出 f₀₁ = {device['f01_ghz']:.6f} GHz。"
            "输入见 `parameters.json`。该结果不自动替换动力学模型的失谐设置。"
        )
    return ("\n\n".join(sections) + "\n").encode()


def build_review(result, *, scan=None, check=None, model=None, device=None, evidence=None):
    public = "summary" in result
    config = {"case": replay.REFERENCE if public else replay.LOCAL, "model": model, "device": device}
    deps = ["numpy", "scipy"]
    files = {"rabi_replay.py": (BASE / "rabi_replay.py").read_bytes()}
    if public:
        for name in ("__init__.py", SOURCE, "refit.py", "README.md"):
            files[f"rabi_reference/{name}"] = (RESOURCES / name).read_bytes()
        if replay.digest(files[f"rabi_reference/{SOURCE}"]) != SHA:
            raise ValueError("公开实验原件的 SHA-256 已变化，停止导出")
    else:
        config.update({k: result[k] for k in ("pulse_ns", "scan_sha256", "check_sha256")})
        files["raw/scan.csv"] = scan
        if check is not None:
            files["raw/check.csv"] = check
        files["rabi_analysis.py"] = (BASE / "rabi_analysis.py").read_bytes()
        files["protocol.md"] = (RESOURCES / "protocol.md").read_bytes()
        for kind in ("scan", "check"):
            key = f"templates/{kind}.csv"
            files[key] = (RESOURCES / key).read_bytes()
    if model or device:
        files["rabi_model.py"] = (BASE / "rabi_model.py").read_bytes()
        deps.append("qutip")
    if device:
        deps.append("scqubits")
    prediction = replay.predict(model, result) if model else None
    spectrum = replay.spectrum(device) if device else None
    for name, data in replay.outputs(result, prediction, spectrum).items():
        files[f"expected/{name}"] = data
    files["REPORT.md"] = _summary(result, prediction, spectrum)
    files["README.md"] = (RESOURCES / "review.md").read_bytes()
    files["parameters.json"] = replay.encode(config)
    files["requirements.txt"] = "".join(f"{pkg}=={version(pkg)}\n" for pkg in deps).encode()
    files["manifest.json"] = replay.encode({
        "case": config["case"], "generated_utc": datetime.now(timezone.utc).isoformat(),
        "python": sys.version.split()[0], "format_version": 1,
        "provenance": "https://doi.org/10.5281/zenodo.11234843" if public else "user-supplied, unverified",
    })
    if evidence:
        # Only names from the archive service are permitted. Uploaded filenames
        # are kept as metadata, never as paths or executable files.
        for key, data in evidence.items():
            if public or not key.replace("_", "").isalnum():
                raise ValueError("归档附件名称无效")
            suffix = ".json" if key.endswith(("_json", "_card")) else ".bin"
            files["evidence/" + key + suffix] = data
    files["SHA256SUMS.txt"] = "".join(
        f"{replay.digest(data)}  {name}\n" for name, data in sorted(files.items())
    ).encode()
    buf = io.BytesIO()
    with ZipFile(buf, "w", ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buf.getvalue()
