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
  echo PyInstaller belum terpasang. Jalankan: %PYCMD% -m pip install pyinstaller
  pause
  exit /b 1
)

pushd "%BASE%"
%PYCMD% -m PyInstaller --onefile --noconsole --clean --name WirelessUP --add-data "ui.html;." --hidden-import WirelessUP --hidden-import patcher --hidden-import splash_win --hidden-import transfer --hidden-import updater --hidden-import win_native --hidden-import drop_ring --hidden-import drop_ring_gfx --hidden-import tray_win --hidden-import qr_svg --hidden-import usb_bridge --hidden-import discovery --hidden-import tkinter --hidden-import tkinter.filedialog launcher.py
popd
echo.
echo Hasil standalone portable: "%BASE%dist\WirelessUP.exe"
pause
