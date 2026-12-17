@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0"
set "PYTHONUTF8=1"
set "PY=%CD%\.venv\Scripts\python.exe"
if exist "%PY%" goto iniciar
set "PF=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\selected-framework"
if not exist "%PF%" goto sistema
set /p "PREFIJO="<"%PF%"
set "PY=%PREFIJO%\dependencies\python\python.exe"
if exist "%PY%" goto iniciar
:sistema
set "PY=python"
:iniciar
"%PY%" -B -X utf8 cotizaciones.py --interactivo %*
if errorlevel 1 echo Consulte la seccion de instalacion y errores en README.md.
popd
pause

