# WirelessUP

> **Born out of pure laziness,** I built **WirelessUP** so I wouldn't have to hunt for a USB cable or install bloated apps just to move files between my phone and laptop.

Two-way LAN file transfer (Laptop ↔ Phone) over Wi-Fi, Hotspot, or USB Tethering using only Python's standard library. Launch it, scan the QR code from your phone camera, and start sending files.

## Download (No Python Needed)

- **[Download WirelessUP.exe (Windows Portable)](https://github.com/Nidralix/wirelessup/releases/latest/download/WirelessUP.exe)**
- All versions & changelog: [GitHub Releases](https://github.com/Nidralix/wirelessup/releases)

Double-click `WirelessUP.exe` to start. Your browser opens with a QR code to scan from any phone on the same network.

*Note: Because the standalone EXE is built with PyInstaller and not code-signed, Windows SmartScreen may show a warning on first run. If you prefer not to run the prebuilt EXE, inspect the source and run it directly with Python or build it yourself with `Build-Portable-EXE.bat`.*

## What It Does

- **Two-way transfer over local network**: send files from phone to laptop (`Incoming`) or browse/download laptop folders from your phone (`Shared`).
- **Direct single-file send without copying on disk**: pick files from anywhere, drag-and-drop onto `WirelessUP.exe`, or right-click in Windows Explorer -> **Send to -> WirelessUP**. If a session is already open, new files are added straight to it.
- **Zero external Python dependencies**: pure stdlib HTTP server (`ThreadingHTTPServer`) + pure-Python SVG & terminal ASCII QR generator (`qr_svg.py`).
- **Portable folder config**: saved in `config.json` next to the app; automatically falls back to `From HP` if moved to another machine.

## Run From Source (Python 3.10+)

```powershell
git clone https://github.com/Nidralix/wirelessup.git
cd wirelessup

# Launch (opens browser + prints QR in terminal)
python WirelessUP.py
```

Or double-click `Start-WirelessUP.bat`.

### CLI Options

```powershell
python WirelessUP.py --port 8080                  # Custom port (default: 8080)
python WirelessUP.py --dir "D:\Incoming"          # Override Phone -> Laptop folder
python WirelessUP.py --share-dir "D:\Shared"      # Override Laptop -> Phone folder
python WirelessUP.py --send file1.jpg file2.pdf   # Share specific file(s) immediately
python WirelessUP.py --no-browser                 # Do not auto-open browser
python WirelessUP.py --install-sendto             # Add to Windows right-click Send To menu
```

The `--install-sendto` flag also works on the portable EXE (`WirelessUP.exe --install-sendto`).

## Build Your Own Portable EXE

Requires Python 3.10+ and PyInstaller (`python -m pip install pyinstaller`):

```powershell
.\Build-Portable-EXE.bat
```

Output is written to `dist\WirelessUP.exe`.

## Speed & Firewall Notes

- 2.4 GHz Wi-Fi usually caps around 3-5 MB/s. For multi-GB files, use a 5 GHz Hotspot or USB Tethering.
- If your phone cannot reach the page on a new PC, allow Python / `WirelessUP.exe` through Windows Firewall or switch the network profile to **Private**.

## Tests

```powershell
python -m unittest discover -s tests -v
```

## Compatibility & Contributing

This tool has only been tested on my own Windows laptop so far and has not been verified across other devices yet.

If something doesn't work on your setup, contributions (Issues / Pull Requests) are very welcome. You can also reach out directly with your device details and I'll try to make a compatible version for your machine:

- Email: [wanttobegoodboys512@gmail.com](mailto:wanttobegoodboys512@gmail.com)
- Discord: `nidralix`

## License

MIT. See [LICENSE](./LICENSE).
