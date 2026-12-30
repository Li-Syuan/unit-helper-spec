@echo off
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
 echo Run install-offline.bat first.
 pause
 exit /b 1
)
start "" /d "%~dp0" ".venv\Scripts\pythonw.exe" -E -X utf8 -m desktop_app --agent-demo
