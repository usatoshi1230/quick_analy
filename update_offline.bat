@echo off
rem quick_analy offline updater for Windows (no network needed).
rem 1. In a browser, download the ZIP from GitHub (Code > Download ZIP) and extract it.
rem 2. In the extracted folder, double-click this file.
rem 3. Drag the folder you are using onto the window and press Enter.
rem    (Or drag that folder onto this file's icon.)
rem Your data (runs\) is never touched. Replaced files are kept in _backup\ of your folder.
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
set "SRC=%~dp0."

set "PY="
where uv >nul 2>nul && set "PY=uv run --no-project --offline python"
if not defined PY ( where py >nul 2>nul && set "PY=py -3" )
if not defined PY ( where python >nul 2>nul && set "PY=python" )
if not defined PY (
  echo [update] Python was not found. Install uv first: https://docs.astral.sh/uv/
  goto :fail
)

if "%~1"=="" (
  %PY% "tools\update.py" --source "%SRC%" --ask-target --sync
) else (
  %PY% "tools\update.py" --source "%SRC%" --target "%~1" --sync
)
if errorlevel 1 goto :fail
echo.
echo [update] Done.
pause
exit /b 0

:fail
echo.
echo [update] Stopped.
pause
exit /b 1
