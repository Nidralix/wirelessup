@echo off
setlocal
chcp 65001 >nul
title WirelessUP
set "BASE=%~dp0"

set "PYCMD="
py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3,10) else 1)" >nul 2>&1 && set "PYCMD=py -3"
if not defined PYCMD python -c "import sys; raise SystemExit(0 if sys.version_info >= (3,10) else 1)" >nul 2>&1 && set "PYCMD=python"
if not defined PYCMD python3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3,10) else 1)" >nul 2>&1 && set "PYCMD=python3"

if not defined PYCMD (
  echo Python 3.10+ tidak ditemukan. Pasang dari https://www.python.org/downloads/
  pause
  exit /b 1
)

if "%~1"=="" (
  %PYCMD% "%BASE%WirelessUP.py"
) else (
  %PYCMD% "%BASE%WirelessUP.py" --send %*
)
if errorlevel 1 pause
