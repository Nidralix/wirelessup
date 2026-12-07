# WirelessUP

> **Born out of pure laziness,** I built **WirelessUP** so I wouldn't have to hunt for a USB cable, open GitHub manually for updates, or install bloated apps just to move files, clipboards, and screenshots between my phone and laptop.

Two-way LAN file transfer & daily companion (Laptop ↔ Phone) over Wi-Fi, Hotspot, USB Tethering, or automatic USB Tunnel (`adb reverse`) using only Python's standard library and a lightweight native Android app. Available in **English** (default), **中文**, **한국어**, and **Bahasa Indonesia**.

## Download (No Python Needed)

- **[Download WirelessUP.exe (Windows Portable)](https://github.com/Nidralix/wirelessup/releases/latest/download/WirelessUP.exe)**
- **[Download WirelessUP-Android.apk (Android 8–14+)](https://github.com/Nidralix/wirelessup/releases/latest/download/WirelessUP-Android.apk)**
- All versions & changelog: [GitHub Releases](https://github.com/Nidralix/wirelessup/releases)

Double-click `WirelessUP.exe` to run silently in the Windows System Tray (right-click the tray icon → **Start with Windows** if you want it always ready like Spacedesk). Install `WirelessUP-Android.apk` on your phone, tap your laptop name from 1-tap UDP auto-discovery (or plug in a USB cable for `USB Cable (Fast)`), and approve the pairing prompt once.

*Note: Because the standalone EXE is built with PyInstaller and not code-signed, Windows SmartScreen may show a warning on first run. If you prefer not to run the prebuilt EXE, inspect the source and run it directly with Python or build it yourself with `Build-Portable-EXE.bat`.*

## What It Does

- **Multi-File File Explorer Overhaul (60 FPS GDI+ Drop Ring):**
  - **Zero-Drag (block multiple files → send without dragging):** hold left-click in File Explorer or Desktop to box-select as many files/folders as you want → **double-tap `Ctrl`** → the radial Drop Ring opens right at your cursor with all selected items ready (click **Send**, **Zip+Send**, or **Shelf**).
  - **1-Hand Mouse Drag (no keyboard needed):** drag your blocked files and **shake the mouse** or **tap right-click mid-drag** (classic `Ctrl+Drag` still works too, without interfering with lasso selection).
  - **Clean Multi-File Batches:** sending 2+ files at once automatically groups them into `Download/WirelessUP/Batch_HHMM/` on your phone.
- **Desktop Landscape Workbench & Android 4-Tab UX (v6.0.0):**
  - **Desktop (`>= 1024px`):** 2-column asymmetric workspace with a sticky top command bar (live status + clickable `Pending PIN`, `OTP`, and `Update`/`Offline` chips), a `320px` sticky scrollable Control & Connection sidebar (**Trusted Devices** prioritized first, smart auto-collapsing/re-expanding QR, collapsible Folders & Updates), compact single-line hairline rows, and persistent `>` vertical accordions with count badges.
  - **Android:** thumb-friendly state-preserving 4-tab bottom navigation (`Transfer`, `Clipboard`, `Tools`, `Settings`) with collapsible `>` sections so active transfers and listeners stay uninterrupted across tabs.
- **Lazy In-App Version Manager (Update / Stay / Rollback):**
  - Silent async startup check against stable releases on `Nidralix/wirelessup` using `If-None-Match` (`ETag` / `304`) caching, 1x automatic transient retry, **MAJOR / SMALL** release tags, and plain-language diagnostics for offline/DNS, timeout, rate-limit, and SSL/captive-portal errors.
  - **Windows:** caches the last 3 EXE versions locally in `%LOCALAPPDATA%\WirelessUP\versions\` for instant 1-second offline rollback, plus a **Push APK** button to relay updates to your phone over LAN.
  - **Android:** pulls updates directly from GitHub or via Laptop LAN relay, supports **Update**, **Stay**, and **Rollback** (backs up settings automatically before uninstalling and restores them on launch).
- **`?` Help Center & Interactive Spotlight Walkthrough:**
  - Built-in `?` Help Center in both the PC Web Dashboard and Android app with quick usage guides, troubleshooting, and one-tap **Quick Tour** (5–6 steps), **Full Tour**, and **What's New** replay buttons.
  - Modern dark coachmark tour with double-glow spotlight highlight, dynamic 4-direction 90° orthogonal elbow connector arrows + anchor dot, automatic accordion expansion / Android tab switching with settled layout measurement, `ResizeObserver` viewport clamping, and keyboard navigation (`Esc`, `←`, `→`).
  - Smart **Major vs. Small Update** trigger rules: auto-runs a concise 5–6 step tour on first install or major version bumps (`MAJOR` increase / explicit `release_type: major`), and stays completely silent on small updates (`MINOR` / `PATCH` bugfixes) with anti-loop persistence.
- **Two-Way Clipboard Sync (Text & Images):**
  - **PC → Phone (auto by default):** `Ctrl+C` or `Win+Shift+S` pushes straight to your phone clipboard with Win32 lock retries, raw `PNG` clipboard support, and automatic sync on reconnect.
  - **Phone → PC without opening the app:** automatic in background on Android 8–9; on Android 10–14+, push in 1 tap via the **Send Clipboard** button on the connected notification, **Send to PC** in Android's text-selection toolbar (`ACTION_PROCESS_TEXT`), or the **Quick Settings Tile**.
- **Configurable Auto-Open on Received Files:**
  - **Windows:** reveals and highlights incoming files in **File Explorer** (reusing an open window or launching a new one via `SHOpenFolderAndSelectItems`), or lets you pick **System Default App**, detected **WinRAR / 7-Zip / Total Commander / Files**, or any custom `.exe`.
  - **Android:** choose **Chooser**, **System Default**, **ZArchiver**, **RAR**, **File Manager**, or any installed app (with an optional 1-tap *Display over other apps* toggle for instant background auto-open).
- **Trusted Device Pairing & Transfer History:**
  - First-time 4-digit PIN / 1-click **Approve** on PC for new devices on shared Wi-Fi, with a live Trusted Devices list supporting **Forget** (single device) and **Forget All**.
  - Keeps the last 20 transfers with quick **Open**, **Re-send**, and **Delete** controls.
- **Daily Lazy Superpowers:**
  - **Auto USB Tunnel (`adb reverse`):** plug in USB (with USB Debugging) for 100+ MB/s wired transfers without manual IP setup.
  - **Auto-Beam Phone Screenshots → PC:** opt-in toggle sends new phone screenshots straight into Windows Clipboard (`Ctrl+V` ready).
  - **URL Handoff:** optional auto-open for incoming `http://` and `https://` links.
  - **Mini PC Remote & OTP Mirroring:** control PC media (`Prev / Play-Pause / Next`), volume (`Vol ± / Mute`), `Lock PC`, and `Screen Off` from your phone, plus opt-in notification mirroring with 4–8 digit OTP extraction and 1-click **Copy OTP** on PC.
- **Zero external Python dependencies:** pure stdlib HTTP server (`ThreadingHTTPServer`), 4-stream parallel 8 MB resumable chunked uploads, zero-copy file sharing, and pure-Python SVG/ASCII QR generator (`qr_svg.py`).
- **Portable folder config:** saved in `config.json` next to the app; automatically falls back to `From HP` if moved to another machine.

## Run From Source (Python 3.10+)

```powershell
git clone https://github.com/Nidralix/wirelessup.git
cd wirelessup

# Launch (opens browser + prints QR in terminal)
python WirelessUP.py
```

Or double-click `Start-WirelessUP-Tray.vbs` (silent tray mode) or `Start-WirelessUP.bat` (console log mode).

### CLI Options

```powershell
python WirelessUP.py --port 8080                  # Custom port (default: 8080)
python WirelessUP.py --dir "D:\Incoming"          # Override Phone -> Laptop folder
python WirelessUP.py --share-dir "D:\Shared"      # Override Laptop -> Phone folder
python WirelessUP.py --send file1.jpg file2.pdf   # Share specific file(s) immediately
python WirelessUP.py --tray --silent              # Run silently in Windows System Tray
python WirelessUP.py --no-browser                 # Do not auto-open browser
python WirelessUP.py --install-sendto             # Add to Windows right-click Send To menu
```

The `--install-sendto` flag also works on the portable EXE (`WirelessUP.exe --install-sendto`).

## Build Your Own Portable EXE & Android APK

Windows EXE requires Python 3.10+ and PyInstaller (`python -m pip install pyinstaller`):

```powershell
.\Build-Portable-EXE.bat
```

Android APK requires JDK + Android SDK Build-Tools 34 (zero Gradle/AndroidX needed):

```powershell
powershell -ExecutionPolicy Bypass -File android-app\build-apk.ps1
```

Outputs are written to `dist\WirelessUP.exe` and `dist\WirelessUP-Android.apk`.

## Speed & Firewall Notes

- 2.4 GHz Wi-Fi usually caps around 3–5 MB/s. For multi-GB files, use a 5 GHz Hotspot, USB Tethering, or plug in a USB cable for **Auto USB Tunnel (`adb reverse`)**.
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

---
-Lana Auburnwood
