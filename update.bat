@echo off
rem quick_analy updater for Windows. Double-click, or run from a terminal:
rem   update.bat              update to the latest version (main)
rem   update.bat --dry-run    show what would change, without changing anything
rem   update.bat --ref v0.3   update to a named version (branch or tag)
rem   update.bat --rollback   undo the last update
rem Your data (runs\) is never touched. Replaced files are kept in _backup\.
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8

where uv >nul 2>nul
if errorlevel 1 (
  echo [update] uv was not found. Install uv first: https://docs.astral.sh/uv/
  goto :fail
)

rem Always use the newest updater. If the download fails, use the copy already here.
if not exist tools mkdir tools
curl -fsSL -o "tools\update.py.tmp" "https://raw.githubusercontent.com/usatoshi1230/quick_analy/main/tools/update.py" 2>nul
if not errorlevel 1 move /y "tools\update.py.tmp" "tools\update.py" >nul
if exist "tools\update.py.tmp" del "tools\update.py.tmp"
if not exist "tools\update.py" (
  echo [update] Could not get tools\update.py. Check the network, then run this file again.
  goto :fail
)

uv run --no-project python "tools\update.py" %*
if errorlevel 1 goto :fail

echo.
echo [update] Installing the libraries (uv sync) ...
uv sync
if errorlevel 1 (
  echo [update] uv sync could not reach the network. Trying offline ...
  uv sync --offline
)
echo.
uv run qa profiles
echo.
echo [update] Done.
if "%~1"=="" pause
exit /b 0

:fail
echo.
echo [update] Stopped. Nothing else was changed.
if "%~1"=="" pause
exit /b 1
