@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0" || exit /b 1
python -X utf8 scripts\preview_drawing_studio.py --edit
if errorlevel 1 pause
popd
endlocal
