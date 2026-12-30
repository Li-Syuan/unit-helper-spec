@echo off
setlocal EnableExtensions DisableDelayedExpansion
rem Keep system or Conda startup paths out of the bundled interpreter and installer children.
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONNOUSERSITE=1"
set "QA_CHECK="
if /i "%~1"=="--check" set "QA_CHECK=--check"
cd /d "%~dp0"
if errorlevel 1 goto incomplete
if not exist ".\start-app.bat" goto incomplete
if exist ".venv" goto launch
if not exist "scripts\install-offline.py" goto incomplete

rem Only use an explicit or locally supplied interpreter. Do not search PATH or the Store.
set "QA_BASE_PYTHON=%~1"
if defined QA_CHECK set "QA_BASE_PYTHON="
if not defined QA_BASE_PYTHON if defined UNITHELPER_PYTHON_EXE set "QA_BASE_PYTHON=%UNITHELPER_PYTHON_EXE:"=%"
if not defined QA_BASE_PYTHON if exist "runtime\python3104\python.exe" set "QA_BASE_PYTHON=%CD%\runtime\python3104\python.exe"
if defined QA_BASE_PYTHON goto install
echo First use needs an approved local Python 3.10.4 x64 installation.
echo Paste the full path to python.exe or drag it into this window, then press Enter.
set /p "QA_BASE_PYTHON=Python path: "
if not defined QA_BASE_PYTHON goto missing
set "QA_BASE_PYTHON=%QA_BASE_PYTHON:"=%"

:install
if not "%QA_BASE_PYTHON:~1,2%"==":\" goto missing
if /i not "%QA_BASE_PYTHON:~-11%"=="\python.exe" goto missing
if not exist "%QA_BASE_PYTHON%" goto missing
echo Preparing QA agent from the verified offline packages. Please keep this window open.
"%QA_BASE_PYTHON%" "scripts\install-offline.py" --offline-bundle "wheelhouse"
if not "%ERRORLEVEL%"=="0" goto failed
if not exist ".venv\Scripts\python.exe" goto failed

:launch
call ".\start-app.bat" %QA_CHECK%
exit /b %ERRORLEVEL%

:incomplete
echo Extract the complete ZIP to a new writable local folder before starting QA agent.
goto stop
:missing
echo The selected Python was not found. Use the full local path to an approved python.exe.
goto stop
:failed
echo Offline setup stopped. Keep any partial .venv for inspection and use a fresh extracted folder.
:stop
if defined QA_CHECK exit /b 1
pause
exit /b 1
