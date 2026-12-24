@echo off
setlocal
chcp 65001 >nul
title QubitAtlas - AutoCAD Station
if not exist "%~dp0scripts\dwg_station_ui.py" goto missing
if not exist "%~dp0scripts\dwg_station.py" goto missing
python -I -B -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1
if not errorlevel 1 goto python
py -3 -I -B -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1
if not errorlevel 1 goto launcher
echo 工作站启动失败。请安装 Python 3.11 或更高版本，保留 Tcl/Tk 组件，并安装 pywin32。
goto failed
:missing
echo 工作站文件不完整。请解压整个目录后运行，保留 scripts 目录中的两个 Python 脚本。
goto failed
:python
python -E -B -X utf8 "%~dp0scripts\dwg_station_ui.py"
if errorlevel 1 goto failed
exit /b 0
:launcher
py -3 -E -B -X utf8 "%~dp0scripts\dwg_station_ui.py"
if errorlevel 1 goto failed
exit /b 0
:failed
pause
exit /b 1
