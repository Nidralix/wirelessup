@echo off
setlocal
chcp 65001 >nul
set "BASE=%~dp0"

set "PYCMD="
py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3,10) else 1)" >nul 2>&1 && set "PYCMD=py -3"
if not defined PYCMD python -c "import sys; raise SystemExit(0 if sys.version_info >= (3,10) else 1)" >nul 2>&1 && set "PYCMD=python"

if not defined PYCMD (
  echo Python 3.10+ diperlukan untuk membangun EXE.
  pause
  exit /b 1
)

%PYCMD% -m PyInstaller --version >nul 2>&1
if errorlevel 1 (
  echo PyInstaller belum terpasang. Jalankan perintah berikut terlebih dahulu:
  echo   %PYCMD% -m pip install pyinstaller
  pause
  exit /b 1
)

pushd "%BASE%"
%PYCMD% -m PyInstaller --onefile --clean --name WirelessUP --add-data "ui.html;." --hidden-import tkinter --hidden-import tkinter.filedialog WirelessUP.py
popd
echo.
echo Hasil portable: "%BASE%dist\WirelessUP.exe"
pause
