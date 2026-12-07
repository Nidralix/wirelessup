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

- **Multi-File Explorer Overhaul (Drop Ring 60 FPS):**
  - **Zero-Drag (blok banyak file → kirim tanpa seret):** tahan klik kiri untuk memblok banyak file/folder di File Explorer / Desktop → **Double-tap `Ctrl`** → Drop Ring langsung muncul di kursor dengan seluruh file yang ter-blok (klik potongan ring untuk kirim / zip / rak).
  - **Drag 1-Tangan tanpa keyboard:** seret kumpulan file ter-blok lalu **goyang mouse cepat** atau **tap klik kanan** saat menahan drag kiri (atau tahan `Ctrl+Drag` seperti biasa).
  - **Subfolder Batch Otomatis:** kirim ≥ 2 file sekaligus ke HP otomatis masuk ke `Download/WirelessUP/Batch_HHMM/`.
- **In-App Version Manager (Update / Stay / Rollback):** cek senyap rilis Stable dari `Nidralix/wirelessup` saat startup + badge kecil; Windows menyimpan cache 3 versi lokal di `%LOCALAPPDATA%\WirelessUP\versions\` untuk rollback offline 1 detik; Android mendukung dual-source (GitHub / LAN relay dari Laptop + tombol *Push APK*), *Update*, *Stay*, dan *Rollback* dengan auto-backup/restore pengaturan.
- **Keamanan WiFi Publik (Trusted Device Pairing):** PIN 4 digit / Approval 1-klik untuk perangkat baru, daftar perangkat terpercaya dengan tombol **Lupakan** dan **Lupakan Semua**.
- **Auto USB Tunnel (`adb reverse`) & Riwayat 20 Transfer:** transfer kabel otomatis 100+ MB/s saat HP dicolok USB Debugging, plus riwayat transfer (*Buka / Kirim ulang / Hapus*).
- **Inovasi Harian:** Auto-Beam Screenshot HP → PC Clipboard, URL Handoff Auto-Open (`http/https`), Mini PC Remote (Media, Volume, Lock, Screen Off), dan Mirroring Notifikasi & 1-klik salin kode OTP HP → PC.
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
