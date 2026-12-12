# CAD 工位接入与验收手册

**适用：** Windows 工位 + 已授权的 AutoCAD Core Console（或等效专业 CAD CLI）  
**目标：** 让平台的 CAD 作业真实产出 PDF，而不是伪造出图。

## 1. 边界

- 平台不生成几何、不伪造 PDF；`accoreconsole`/插件必须真实执行并写出非空 PDF。
- 适配器只接受**参数向量**，不经过 shell；配置错误时作业失败或阻塞，不会静默成功。
- 未接入工位时，继续使用 `POST /v1/jobs/{id}/complete-cad` 手工上传 PDF。

## 2. 两种接入方式

### 2.1 直接调用 Core Console

```powershell
$env:PLATFORM_CAD_EXECUTABLE = "C:\Program Files\Autodesk\AutoCAD 2026\accoreconsole.exe"
$env:PLATFORM_CAD_ARGS_JSON = '["/i","{source}","/s","C:\cad\plot.scr"]'
$env:PLATFORM_CAD_TIMEOUT_SECONDS = "600"
```

`plot.scr` 必须把 PDF 写到平台期望的路径。由于 Core Console 不会把 `{output}` 替换进脚本，建议使用下面的包装脚本。

### 2.2 推荐：PowerShell 包装脚本

平台把源文件与目标 PDF 作为参数传给包装脚本：

```powershell
$env:PLATFORM_CAD_EXECUTABLE = "C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
$env:PLATFORM_CAD_ARGS_JSON = '["-NoProfile","-ExecutionPolicy","Bypass","-File","C:\\cad\\render.ps1","-Source","{source}","-Output","{output}"]'
$env:PLATFORM_CAD_TIMEOUT_SECONDS = "600"
```

`C:\cad\render.ps1` 示例骨架（**需按本单位 AutoCAD 版本、plotter、图框和图层校准**）：

```powershell
param([Parameter(Mandatory=$true)][string]$Source,
      [Parameter(Mandatory=$true)][string]$Output)
$ErrorActionPreference = "Stop"
$core = "C:\Program Files\Autodesk\AutoCAD 2026\accoreconsole.exe"
$script = Join-Path $env:TEMP ("plot_{0}.scr" -f $PID)
@"
_.-PLOT
_Detailed plot configuration
_Layout1
_DWG To PDF.pc3
_ISO A3 (420.00 x 297.00 MM)
_Millimeters
_Landscape
_No
_Extents
_Fit
_Center
_Yes
_Monochrome.ctb
_Yes
_No
_No
_No
_Yes
$Output
_No
_Yes
"@ | Set-Content -Path $script -Encoding ASCII
& $core /i $Source /s $script
if (-not (Test-Path $Output) -or (Get-Item $Output).Length -eq 0) {
    throw "CAD did not produce a non-empty PDF"
}
```

> `-PLOT` 的提示顺序随 AutoCAD 版本/语言变化。请由 CAD 管理员实际验证并固定 plotter、纸张、比例和图层；包装脚本失败时必须返回非零，平台会记录 `CAD_EXECUTION_FAILED`。

## 3. 工位验收步骤

1. 配置上述环境变量并重启 API/worker。
2. 检查适配器：

   ```powershell
   python scripts/cad_station_check.py status
   ```

   期望 `available=true`，`provider=autocad-core-console`。

3. 用一张已核验 DXF 实际出图：

   ```powershell
   python scripts/cad_station_check.py render --source C:\cad\sample.dxf --output C:\cad\sample.pdf
   ```

   期望返回 `output_bytes > 0`，PDF 可打开且图号/修订/比例/尺寸/图层正确。

4. 平台内验收：创建图纸发布记录 → 调用 `/v1/drawing-releases/{id}/cad-jobs` → worker 执行 → 确认发布记录关联 PDF 摘要；发布前平台仍会检查来源链。

## 4. 常见失败

| 现象 | 处理 |
|---|---|
| `CAD_ADAPTER_UNAVAILABLE` | 检查可执行文件和 `PLATFORM_CAD_ARGS_JSON` 是否配置 |
| 作业返回 `CAD_EXECUTION_FAILED` | 查看作业错误与工位 stdout/stderr；确认包装脚本返回非零 |
| 返回码 0 但没有 PDF | 适配器会失败；检查 plot 输出路径与磁盘权限 |
| PDF 为空/损坏 | 检查 plotter、图框、字体和许可；必要时改用手工上传 |
| 超时 | 增大 `PLATFORM_CAD_TIMEOUT_SECONDS`，并确认工位没有弹窗阻塞 |

## 5. 安全与许可

- 仅允许受控参数；包装脚本不要接受任意命令或任意输出目录。
- Core Console 使用工位本地许可；平台不绕过许可。
- PDF 与源文件都进入内容寻址文件库，发布动作保留 SHA-256 与审计。
