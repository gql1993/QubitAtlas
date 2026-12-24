# 用四孔平板测试 STEP 交换

这里的两个虚构零件由同一套本地 Open CASCADE 生成并回读。results.json 记录该轮实测，厂商 CAD 的导入、改模与导出仍需单独试验。

1. 在待测 CAD 中打开 plate-5mm.step，原点位于板底面左下角，尺寸为 40 × 30 × 5 mm。
2. 固定底面 Z = 0，沿 +Z 将板顶面移至 6 mm。保留四个沿 Z 的 Ø4 mm 贯穿孔，孔心坐标为 (5, 5)、(35, 5)、(35, 25)、(5, 25) mm。保持坐标系和单位，导出带解析圆柱面的实体为 returned.step。plate-6mm.step 仅供核对。
3. 从项目根目录运行以下 PowerShell 命令。如已安装专用虚拟环境，可跳过前两行。

```powershell
python -m venv platform/tmp/step-venv
& platform/tmp/step-venv/Scripts/python.exe -m pip install -r platform/requirements-step.txt
& platform/tmp/step-venv/Scripts/python.exe platform/scripts/cad_step_probe.py --check returned.step --thickness 6
```

只读检查输出 JSON。通过时退出码为 0，检查失败为 1。若只做原样往返，传入 `--thickness 5`。保留返回文件、JSON、CAD 版本和操作记录即可复核。使用 `--output output/STEP-replay` 替换整个 `--check returned.step --thickness 6` 可在独立目录重建两个本地参考件。

校验覆盖有效单实体、六个边界、孔心、直径、体积及与参考件的几何对称差体积。理论体积为 (1200 − 16π) × 厚度 mm³。线性容差 0.0001 mm，体积容差 0.001 mm³，仅用于数字交换。圆柱改写为自由曲面时可能无法通过孔识别。STEP 文件头含生成时间，重建后 SHA-256 可能变化。校验范围不含参数历史和真实器件性能。
