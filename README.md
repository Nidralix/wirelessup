# WirelessUP

Transfer file, clipboard, screenshot, dan streaming media lokal Laptop ↔ HP lewat WiFi, Hotspot, atau USB Tethering tanpa ketergantungan eksternal.

## Cara Pakai Cepat (Seperti Spacedesk)

1. **Di Laptop (Windows):**
   - Jalankan `dist\WirelessUP.exe` (mandiri tanpa perlu install Python).
   - Klik kanan ikon WirelessUP di System Tray → centang **Jalankan saat Windows mulai** agar otomatis aktif setiap laptop dinyalakan.
   - Tidak perlu membuka browser jika sudah memakai aplikasi Android; klik dua kali ikon tray kapan saja jika ingin membuka Dashboard/QR.
2. **Di HP (Android 10 / 11 / 12 / 13 / 14+):**
   - Pindahkan dan install `dist\WirelessUP-Android.apk` di HP (aktifkan *Install unknown apps* sekali saat diminta).
   - Pastikan laptop dan HP berada di WiFi/Hotspot yang sama, buka aplikasi **WirelessUP**, lalu ketuk nama laptop yang muncul otomatis (UDP auto-discovery port `48585`).
   - Setelah terhubung, aplikasi menjaga koneksi di latar belakang: file yang dikirim dari laptop otomatis masuk ke `Download/WirelessUP/` (atau folder pilihan Anda) dengan notifikasi progres.

## Fitur Utama

- **Ctrl + Drag (Drop Ring 60 FPS):** tahan **Ctrl** lalu seret file/folder di File Explorer atau Desktop. Lingkaran radial muncul tepat di posisi kursor tanpa memblokir/menyeleksi file lain:
  - **Atas (`Kirim HP`)**: kirim langsung (folder otomatis di-zip).
  - **Kanan (`Zip + Kirim`)**: gabung banyak file/folder menjadi satu `.zip` lalu kirim.
  - **Bawah (`Rak`)**: kumpulkan file lintas folder dulu sebelum dikirim bersama.
  - **Kiri (`Buka QR`)**: buka Dashboard web & QR.
- **Share Sheet Android (`Bagikan → WirelessUP`):** kirim foto, video bergiga-giga (4-stream parallel 8 MB chunked + resume), atau tautan langsung dari Galeri/Browser HP ke laptop.
- **Clipboard 2 Arah (Teks & Gambar) — Mode Auto / Manual:**
  - **PC → HP (otomatis default ON):** setiap `Ctrl+C` atau `Win+Shift+S` langsung masuk ke clipboard HP (termasuk retry Win32 `OpenClipboard` + format PNG + sync saat reconnect).
  - **HP → PC tanpa buka aplikasi:** Android 8–9 otomatis di latar belakang; Android 10–14 cukup 1 ketuk tombol **Send Clipboard** di notifikasi terhubung, menu **Send to PC** saat memblok teks (`ACTION_PROCESS_TEXT`), atau **Quick Settings Tile (`Send Clipboard`)** — langsung terkirim tanpa keluar dari app yang sedang dipakai.
- **Auto-Open File Masuk (Pilih Aplikasi Sendiri):**
  - **Windows:** otomatis menyorot file masuk di **File Explorer** (mengaktifkan jendela yang sudah jalan atau membuka jendela baru), atau pilih **System Default App**, **WinRAR / 7-Zip / Total Commander / Files**, maupun **Choose `.exe`** bebas dari Dashboard.
  - **Android:** otomatis membuka file masuk memakai **Chooser**, **Default App**, **ZArchiver**, **RAR**, **File Manager**, atau app terpasang lain (aktifkan 1-ketuk izin *Display over other apps* untuk auto-open langsung dari latar belakang).
- **Multi-Bahasa:** default **English (`EN`)**, dengan pemilih **中文 (`CN`)**, **한국어 (`KR`)**, dan **Bahasa Indonesia (`ID`)** di Web UI laptop maupun aplikasi Android.
- **Lokasi Folder Bebas:** atur folder simpan di laptop (via Dashboard) maupun di HP (via tombol **Ubah folder**).

## Build Ulang dari Source (Opsional)

- Build EXE portable: jalankan `Build-Portable-EXE.bat`.
- Build APK Android: jalankan `powershell -ExecutionPolicy Bypass -File android-app\build-apk.ps1`.
- Jalankan dari Python langsung: `Start-WirelessUP-Tray.vbs` (senyap di tray) atau `Start-WirelessUP.bat` (dengan log terminal).
- Pasang menu klik kanan Explorer: `py WirelessUP.py --install-sendto`.

---
-Lana Auburnwood
