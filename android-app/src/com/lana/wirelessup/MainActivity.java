package com.lana.wirelessup;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.BroadcastReceiver;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.provider.Settings;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;
import org.json.JSONArray;
import org.json.JSONObject;
import java.net.URLEncoder;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public final class MainActivity extends Activity {
    private static final int REQ_PICK_FILES = 101;
    private static final int REQ_PICK_FOLDER = 102;
    private static final int REQ_NOTIF = 103;
    private static final int REQ_MEDIA = 104;

    private static final int C_BG = Color.parseColor("#0E0E10");
    private static final int C_CARD = Color.parseColor("#16161A");
    private static final int C_BTN = Color.parseColor("#1C1C21");
    private static final int C_BORDER = Color.parseColor("#27272D");
    private static final int C_TEXT = Color.parseColor("#ECECEF");
    private static final int C_MUTED = Color.parseColor("#8B8B96");
    private static final int C_PRIMARY = Color.parseColor("#F4F4F6");
    private static final int C_OK = Color.parseColor("#34D399");

    private static final String[] LANGS = {"en", "zh", "ko", "id"};
    private static final String[] LANG_LABELS = {"EN", "中文", "한국어", "ID"};

    private static volatile boolean foreground = false;

    public static boolean isForeground() {
        return foreground;
    }

    private final ExecutorService io = Executors.newCachedThreadPool();
    private SharedPreferences sp;
    private TextView statusTxt, uploadStatTxt, folderPathTxt, openAppTxt, updStatusTxt;
    private Button overlayPermBtn, updBadgeBtn, helpBtn;
    private ScrollView mainScroll;
    private LinearLayout peersBox, inboxBox, clipBox, filesBox, updBox;
    private LinearLayout discCard, sendCard, inboxCard, clipCard, remCard, updCard;
    private EditText manualIpInput, clipInput;
    private CheckBox autoDlChk, autoOpenChk, autoClipSendChk, autoClipRecvChk;
    private SpotlightTourOverlay activeTour;
    private boolean tourChecked = false;
    private String baseUrl = "";
    private String laptopName = "";
    private String lang = "en";
    private boolean pairingDialogOpen = false;
    private ClipboardManager clipMgr;

    private final BroadcastReceiver stateRx = new StateReceiver(this);
    private final ClipboardManager.OnPrimaryClipChangedListener clipListener = new ClipChangedBridge(this);

    static final class StateReceiver extends BroadcastReceiver {
        private final MainActivity host;
        StateReceiver(MainActivity host) { this.host = host; }

        @Override
        public void onReceive(Context context, Intent intent) {
            host.onSyncState(intent.getBooleanExtra("connected", false));
        }
    }

    static final class ClipChangedBridge implements ClipboardManager.OnPrimaryClipChangedListener {
        private final MainActivity host;
        ClipChangedBridge(MainActivity host) { this.host = host; }

        @Override
        public void onPrimaryClipChanged() {
            host.maybeAutoPushPhoneClipboard();
        }
    }

    private String t(String key) {
        Map<String, String[]> m = new HashMap<>();
        // order: en, zh, ko, id
        m.put("not_conn", new String[]{"Not connected", "未连接", "연결 안 됨", "Belum terhubung"});
        m.put("connected", new String[]{"Connected", "已连接", "연결됨", "Terhubung"});
        m.put("reconn", new String[]{"Reconnecting", "重连中", "재연결 중", "Menyambung ulang"});
        m.put("connecting", new String[]{"Connecting", "连接中", "연결 중", "Menghubungkan"});
        m.put("card_net", new String[]{"PC on Network", "局域网电脑", "네트워크의 PC", "Laptop di Jaringan"});
        m.put("scan", new String[]{"Scan PC", "搜索电脑", "PC 검색", "Cari Laptop"});
        m.put("disc", new String[]{"Disconnect", "断开连接", "연결 해제", "Putuskan"});
        m.put("manual_hint", new String[]{"Manual IP (e.g. 192.168.1.5:8080)", "手动输入 IP (例 192.168.1.5:8080)", "수동 IP (예: 192.168.1.5:8080)", "IP manual (mis. 10.14.208.62:8080)"});
        m.put("connect", new String[]{"Connect", "连接", "연결", "Sambung"});
        m.put("card_send", new String[]{"Send to PC", "发送到电脑", "PC로 보내기", "Kirim ke Laptop"});
        m.put("pick_files", new String[]{"Choose files from Phone (multi-file / GB)", "选择手机文件 (多选 / 大文件)", "휴대폰 파일 선택 (다중 / 대용량)", "Pilih file dari HP (multi-file / GB)"});
        m.put("card_from", new String[]{"From PC", "来自电脑", "PC에서 받음", "Dari Laptop"});
        m.put("auto_dl", new String[]{"Auto-download files pushed from PC", "自动下载电脑发来的文件", "PC 전송 파일 자동 다운로드", "Otomatis unduh saat laptop mengirim file"});
        m.put("auto_open", new String[]{"Auto-open received files", "收到文件后自动打开", "수신 파일 자동 열기", "Otomatis buka file masuk"});
        m.put("open_with", new String[]{"Open with: ", "打开方式: ", "열기 앱: ", "Buka dengan: "});
        m.put("choose_app", new String[]{"Choose app", "选择应用", "앱 선택", "Pilih app"});
        m.put("pick_app_title", new String[]{"Open received files with", "选择打开文件的应用", "수신 파일을 열 앱 선택", "Buka file masuk dengan"});
        m.put("allow_bg_open", new String[]{"Allow instant background auto-open", "允许后台收到文件后立即自动打开", "백그라운드 즉시 자동 열기 허용", "Izinkan buka otomatis dari latar belakang"});
        m.put("save_def", new String[]{"Save to: Download/WirelessUP", "保存到: Download/WirelessUP", "저장 위치: Download/WirelessUP", "Simpan ke: Download/WirelessUP"});
        m.put("save_custom", new String[]{"Save to: Custom folder", "保存到: 自定义目录", "저장 위치: 사용자 폴더", "Simpan ke: Folder pilihan"});
        m.put("chg_folder", new String[]{"Change folder", "更改目录", "폴더 변경", "Ubah folder"});
        m.put("card_clip", new String[]{"Clipboard & Notes (Text / Image)", "剪贴板与笔记 (文字 / 图片)", "클립보드 및 메모 (텍스트 / 이미지)", "Clipboard & Catatan (Teks / Gambar)"});
        m.put("auto_clip_send", new String[]{"Auto-sync Phone → PC (Text & Image)", "自动同步 手机 → 电脑 (文字与图片)", "자동 동기화 휴대폰 → PC (텍스트/이미지)", "Auto-sync HP → Laptop (Teks & Gambar)"});
        m.put("auto_clip_recv", new String[]{"Auto-receive PC → Phone (Text & Image)", "自动接收 电脑 → 手机 (文字与图片)", "자동 수신 PC → 휴대폰 (텍스트/이미지)", "Auto-terima Laptop → HP (Teks & Gambar)"});
        m.put("clip_bg_tip", new String[]{
            "Android 10+ tip: use 'Send Clipboard' on the notification, 'Send to PC' on selected text, or the Quick Settings tile without opening this app.",
            "Android 10+ 提示：无需打开本应用，可直接使用通知栏“Send Clipboard”、选中文本菜单“Send to PC”或快捷开关发送剪贴板。",
            "Android 10+ 팁: 앱을 열지 않고 알림의 'Send Clipboard', 텍스트 선택 메뉴 'Send to PC', 빠른 설정 타일로 바로 보낼 수 있습니다.",
            "Info Android 10+: kirim tanpa buka app lewat tombol 'Send Clipboard' di notif, menu 'Send to PC' saat blok teks, atau Quick Settings tile."
        });
        m.put("push_clip_btn", new String[]{"Send Phone Clipboard (Text / Image)", "手动发送手机剪贴板 (文字 / 图片)", "휴대폰 클립보드 보내기 (텍스트 / 이미지)", "Kirim Clipboard HP (Teks / Gambar)"});
        m.put("clip_hint", new String[]{"Text, link, or OTP...", "文字、链接或验证码...", "텍스트, 링크 또는 OTP...", "Teks, link, atau OTP..."});
        m.put("send", new String[]{"Send", "发送", "보내기", "Kirim"});
        m.put("copy", new String[]{"Copy", "复制", "복사", "Salin"});
        m.put("copied", new String[]{"Copied", "已复制", "복사됨", "Disalin"});
        m.put("download", new String[]{"Download", "下载", "다운로드", "Unduh"});
        m.put("card_share", new String[]{"PC Shared Folder", "电脑共享目录", "PC 공유 폴더", "Folder Dibagikan Laptop"});
        m.put("scanning", new String[]{"Scanning network for PC...", "正在搜索局域网电脑...", "네트워크에서 PC 검색 중...", "Mencari laptop di jaringan..."});
        m.put("none_pc", new String[]{"No PC found. Ensure WirelessUP is running on the same WiFi/Hotspot.", "未找到电脑，请确认电脑已运行 WirelessUP 且在同一网络。", "PC를 찾지 못했습니다. 같은 WiFi/핫스팟에서 WirelessUP 실행을 확인하세요.", "Laptop belum terdeteksi. Pastikan WirelessUP aktif di laptop & satu WiFi/Hotspot."});
        m.put("no_inbox", new String[]{"No files pushed from PC yet", "暂无电脑推送的文件", "PC에서 보낸 파일 없음", "Belum ada file dikirim dari laptop"});
        m.put("empty_dir", new String[]{"Folder is empty", "文件夹为空", "폴더가 비어 있음", "Folder kosong"});
        m.put("pick_first", new String[]{"Connect to a PC first", "请先连接电脑", "먼저 PC에 연결하세요", "Pilih laptop terlebih dahulu"});
        m.put("saved_ok", new String[]{"Saved: ", "已保存: ", "저장됨: ", "Tersimpan: "});
        m.put("done_lbl", new String[]{"Done", "完成", "완료", "Selesai"});
        m.put("fail_lbl", new String[]{"Failed", "失败", "실패", "Gagal"});
        m.put("card_upd", new String[]{"Versions & Updates", "版本与更新", "버전 및 업데이트", "Versi & Pembaruan"});
        m.put("upd_check", new String[]{"Check Updates", "检查更新", "업데이트 확인", "Cek Update"});
        m.put("upd_update", new String[]{"Update", "更新", "업데이트", "Update"});
        m.put("upd_rollback", new String[]{"Rollback", "回退", "롤백", "Rollback"});
        m.put("upd_stay", new String[]{"Stay", "保持当前", "유지", "Tetap"});
        m.put("upd_cur", new String[]{"Installed", "当前版本", "설치됨", "Terpasang"});
        m.put("upd_none", new String[]{"Tap Check Updates to view stable releases", "点击检查更新查看正式版本", "업데이트 확인을 눌러 릴리스 보기", "Ketuk Cek Update untuk melihat daftar rilis"});
        m.put("upd_dl", new String[]{"Downloading APK...", "正在下载 APK...", "APK 다운로드 중...", "Mengunduh APK..."});
        m.put("card_remote", new String[]{"PC Remote & Smart Sync", "电脑遥控与智能同步", "PC 리모컨 및 스마트 동기화", "Remote PC & Sinkronisasi Pintar"});
        m.put("beam_shot", new String[]{"Auto-beam Phone screenshots → PC", "截屏后自动发送到电脑剪贴板", "휴대폰 스크린샷 → PC 자동 전송", "Auto-kirim screenshot HP → PC"});
        m.put("auto_url", new String[]{"Auto-open URLs received from PC", "自动打开电脑发来的链接", "PC에서 받은 URL 자동 열기", "Otomatis buka link dari PC"});
        m.put("mirror_otp", new String[]{"Mirror notifications & OTP → PC", "同步手机通知与验证码到电脑", "알림 및 OTP → PC 미러링", "Mirror notifikasi & kode OTP → PC"});
        m.put("notif_access", new String[]{"Notification Access Settings", "打开通知读取权限设置", "알림 접근 권한 설정", "Buka Izin Akses Notifikasi"});
        m.put("help_title", new String[]{"Help Center", "帮助中心", "도움말 센터", "Pusat Bantuan"});
        m.put("tour_full", new String[]{"Full Tour", "完整引导", "전체 투어", "Tur Lengkap"});
        m.put("tour_new", new String[]{"What's New", "新功能导览", "새 기능", "Fitur Baru"});
        m.put("close", new String[]{"Close", "关闭", "닫기", "Tutup"});
        m.put("tour_step", new String[]{"Step", "步骤", "단계", "Langkah"});
        m.put("tour_skip", new String[]{"Skip tour", "跳过引导", "투어 건너뛰기", "Lewati tur"});
        m.put("tour_back", new String[]{"Back", "上一步", "이전", "Kembali"});
        m.put("tour_next", new String[]{"Next", "下一步", "다음", "Lanjut"});
        m.put("tour_done", new String[]{"Done", "完成", "완료", "Selesai"});
        m.put("help_body", new String[]{
            "1. Connect PC:\nTap Scan PC on the same Wi-Fi/Hotspot, or plug in USB with ADB enabled (127.0.0.1:8080).\n\n"
            + "2. Zero-Open Clipboard:\nSend clipboard without opening the app via Notification 'Send Clipboard', Quick Settings tile, or selecting text -> 'Send to PC'.\n\n"
            + "3. Auto-Open & Batch:\nMulti-file transfers from PC save into Batch_HHMM folders and open automatically in ZArchiver or your chosen file manager.\n\n"
            + "4. Versions & Rollback:\nSmall Updates stay silent; Major Updates highlight new features. Tap Update, Stay, or Rollback anytime.\n\n"
            + "Troubleshooting:\n- Cannot find PC? Check same Wi-Fi and Windows Firewall port 8080.\n- Pairing prompt? Approve 1-click on PC Dashboard or enter the 4-digit PIN.",

            "1. 连接电脑：\n在同一 Wi-Fi/热点点击搜索电脑，或插上 USB 数据线启用 ADB 自动隧道。\n\n"
            + "2. 免打开应用发送剪贴板：\n可通过常驻通知栏“Send Clipboard”、快捷开关磁贴或选中文本菜单“Send to PC”直接发送。\n\n"
            + "3. 自动打开与批量目录：\n电脑批量发来的文件自动归入 Batch_HHMM 文件夹，并用 ZArchiver 或你选择的文件管理器自动打开。\n\n"
            + "4. 版本与回退：\n小版本更新静默不打扰，大版本自动引导新功能。支持一键更新、保持或回退。\n\n"
            + "常见问题：\n- 找不到电脑？请确认同一网络并放行 Windows 防火墙 8080 端口。\n- 提示配对？在电脑端点击允许或输入 4 位 PIN。",

            "1. PC 연결:\n같은 Wi-Fi/핫스팟에서 PC 검색을 누르거나 USB ADB 케이블을 연결하세요.\n\n"
            + "2. 앱 열기 없이 클립보드 전송:\n알림창 'Send Clipboard', 빠른 설정 타일, 또는 텍스트 선택 메뉴 'Send to PC'로 즉시 전송합니다.\n\n"
            + "3. 자동 열기 및 배치 폴더:\nPC에서 여러 파일을 보내면 Batch_HHMM 폴더에 저장되고 ZArchiver 등 선택한 앱으로 열립니다.\n\n"
            + "4. 버전 및 롤백:\n소규모 업데이트는 조용히 적용되며 메이저 업데이트만 새 기능 투어를 실행합니다.\n\n"
            + "문제 해결:\n- PC가 보이지 않으면 같은 Wi-Fi와 Windows 방화벽 8080 포트를 확인하세요.",

            "1. Sambung ke PC:\nKetuk Cari Laptop di Wi-Fi/Hotspot yang sama, atau colok kabel USB dengan ADB aktif.\n\n"
            + "2. Clipboard Tanpa Buka App:\nKirim clipboard langsung lewat tombol 'Send Clipboard' di notifikasi permanen, Quick Tile, atau menu blok teks 'Send to PC'.\n\n"
            + "3. Buka Otomatis & Folder Batch:\nPengiriman banyak file dari PC otomatis rapi di folder Batch_HHMM dan langsung dibuka dengan ZArchiver atau file manager pilihanmu.\n\n"
            + "4. Update, Tetap & Rollback:\nUpdate kecil tidak memunculkan tur agar tidak mengganggu; hanya instalasi pertama & Major Update yang otomatis.\n\n"
            + "Solusi Kendala:\n- PC tidak terdeteksi? Pastikan satu Wi-Fi & port 8080 dibuka di Windows Firewall.\n- Diminta PIN? Klik Izinkan di PC atau masukkan PIN 4 digit."
        });
        m.put("ts_net_t", new String[]{"Connect to PC", "连接局域网电脑", "PC에 연결", "Sambung ke Laptop"});
        m.put("ts_net_d", new String[]{"Tap Scan PC for 1-tap LAN or USB ADB auto-discovery, or enter your PC IP manually.", "点击搜索电脑实现局域网或 USB ADB 一键连接，也可手动输入 IP。", "PC 검색을 눌러 Wi-Fi 또는 USB ADB로 원탭 연결하거나 IP를 직접 입력하세요.", "Ketuk Cari Laptop untuk koneksi 1-tap lewat Wi-Fi atau kabel USB ADB, atau ketik IP manual."});
        m.put("ts_send_t", new String[]{"Send Multi-File / GB", "高速发送多文件 / 大文件", "다중/대용량 파일 전송", "Kirim Multi-File / GB"});
        m.put("ts_send_d", new String[]{"Pick one or multiple files to stream to your PC using parallel chunked uploads with resume.", "支持选择多个文件或大文件，多线程分片高速上传并支持断点续传。", "여러 파일이나 대용량 파일을 병렬 청크 업로드와 이어 올리기로 빠르게 전송합니다.", "Pilih satu atau banyak file sekaligus untuk upload paralel super cepat ke PC."});
        m.put("ts_from_t", new String[]{"Auto-Download & App Picker", "自动接收与打开应用", "자동 다운로드 및 열기 앱", "Auto-Unduh & Pilih App"});
        m.put("ts_from_d", new String[]{"Files from PC save cleanly (multi-file batches into Batch_HHMM) and auto-open in ZArchiver or your chosen file manager.", "电脑发来的文件会自动下载（多文件归入 Batch_HHMM）并用 ZArchiver 或所选文件管理器打开。", "PC에서 받은 파일이 자동 저장되며 ZArchiver 등 선택한 앱으로 바로 열립니다.", "File dari PC otomatis diunduh (multi-file masuk ke folder Batch_HHMM) dan terbuka di ZArchiver atau file manager pilihanmu."});
        m.put("ts_clip_t", new String[]{"2-Way Clipboard Without Opening App", "免打开应用双向剪贴板", "앱 없이 양방향 클립보드", "Clipboard 2 Arah Instan"});
        m.put("ts_clip_d", new String[]{"Sync text & images automatically. Use the persistent notification button or Quick Settings tile anytime.", "文字和图片自动双向同步，无需打开本应用即可通过通知栏按钮或磁贴发送。", "텍스트와 이미지를 자동 동기화하며 알림 버튼이나 빠른 타일로 바로 보낼 수 있습니다.", "Teks dan gambar tersinkron otomatis. Gunakan tombol notifikasi permanen atau Quick Tile kapan saja."});
        m.put("ts_rem_t", new String[]{"PC Remote, Screenshots & OTP", "电脑遥控、截图与验证码", "PC 리모컨, 스크린샷 및 OTP", "Remote PC, Screenshot & OTP"});
        m.put("ts_rem_d", new String[]{"Control PC media/volume/lock, auto-beam phone screenshots to PC, and mirror OTP codes straight to PC clipboard.", "控制电脑媒体/音量/锁屏、截屏自动传电脑，并将验证码同步至电脑剪贴板。", "PC 미디어/볼륨/잠금을 제어하고 스크린샷 및 OTP를 PC로 자동 전송합니다.", "Kontrol media/volume/kunci PC, kirim screenshot otomatis, dan mirror kode OTP langsung ke PC."});
        m.put("ts_upd_t", new String[]{"In-App Updates & Rollback", "应用内更新与回退", "앱 내 업데이트 및 롤백", "Update & Rollback di App"});
        m.put("ts_upd_d", new String[]{"Every release is tagged MAJOR or SMALL. Update via PC LAN cache or GitHub, Stay, or Rollback with settings backup.", "版本标注 MAJOR / SMALL。支持经电脑局域网或 GitHub 更新、保持或带配置备份回退。", "MAJOR/SMALL 배지와 함께 업데이트, 유지, 설정 백업 기반 롤백을 지원합니다.", "Tiap rilis bertanda MAJOR atau SMALL. Bisa Update lewat LAN PC/GitHub, Tetap, atau Rollback dengan backup otomatis."});
        m.put("ts_help_t", new String[]{"Help Center & Replay Tour", "帮助中心与重播引导", "도움말 및 투어 다시 보기", "Pusat Bantuan & Ulangi Tur"});
        m.put("ts_help_d", new String[]{"Tap ? anytime to open usage guides, troubleshooting tips, or replay this spotlight walkthrough.", "随时点击 ? 查看使用指南、排查问题或重新播放引导教程。", "언제든 ? 버튼을 눌러 가이드, 문제 해결 및 투어 다시 보기를 실행하세요.", "Ketuk tombol ? kapan saja untuk melihat panduan pakai, solusi kendala, atau memutar ulang tur ini."});

        int idx = 0;
        if ("zh".equals(lang)) idx = 1;
        else if ("ko".equals(lang)) idx = 2;
        else if ("id".equals(lang)) idx = 3;
        String[] arr = m.get(key);
        return arr != null ? arr[idx] : key;
    }

    void onSyncState(boolean ok) {
        if (baseUrl.isEmpty()) {
            statusTxt.setText(t("not_conn"));
            statusTxt.setTextColor(C_MUTED);
            return;
        }
        statusTxt.setText(ok ? (t("connected") + " · " + laptopName) : t("reconn"));
        statusTxt.setTextColor(ok ? C_OK : C_MUTED);
        if (ok) refreshAll();
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        UpdateManager.restoreBackupIfNeeded(this);
        sp = getSharedPreferences("wirelessup", MODE_PRIVATE);
        ParallelUploader.loadTokenFromPrefs(this);
        baseUrl = sp.getString("base_url", "");
        laptopName = sp.getString("laptop_name", "");
        lang = sp.getString("lang", "en");
        clipMgr = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);

        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, REQ_NOTIF);
        }

        buildUi();
        scanLaptops();
        checkUpdatesAsync(true);
        if (!baseUrl.isEmpty()) {
            startSyncService();
            refreshAll();
        }
        if (mainScroll != null) {
            mainScroll.postDelayed(this::maybeAutoStartTour, 320);
        }
    }

    @Override
    public void onBackPressed() {
        if (activeTour != null && activeTour.isShowing()) {
            activeTour.finish(true);
            activeTour = null;
            return;
        }
        super.onBackPressed();
    }

    @Override
    protected void onResume() {
        super.onResume();
        foreground = true;
        updateOverlayButton();
        IntentFilter f = new IntentFilter(SyncService.ACTION_STATE);
        if (Build.VERSION.SDK_INT >= 33) registerReceiver(stateRx, f, RECEIVER_NOT_EXPORTED);
        else registerReceiver(stateRx, f);
        if (clipMgr != null) clipMgr.addPrimaryClipChangedListener(clipListener);
        if (!baseUrl.isEmpty()) refreshAll();
    }

    @Override
    protected void onPause() {
        foreground = false;
        super.onPause();
        try { unregisterReceiver(stateRx); } catch (Exception ignored) {}
        if (clipMgr != null) try { clipMgr.removePrimaryClipChangedListener(clipListener); } catch (Exception ignored) {}
    }

    @Override
    public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        if (hasFocus) maybeAutoPushPhoneClipboard();
    }

    @Override
    protected void onDestroy() {
        io.shutdownNow();
        super.onDestroy();
    }

    private int dp(int v) { return Math.round(v * getResources().getDisplayMetrics().density); }

    private GradientDrawable boxBg(int fill, int stroke, int radDp) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(fill);
        d.setStroke(dp(1), stroke);
        d.setCornerRadius(dp(radDp));
        return d;
    }

    private LinearLayout makeCard(LinearLayout parent, String label) {
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setBackground(boxBg(C_CARD, C_BORDER, 10));
        card.setPadding(dp(14), dp(12), dp(14), dp(14));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.bottomMargin = dp(12);
        card.setLayoutParams(lp);

        TextView lbl = new TextView(this);
        lbl.setText(label.toUpperCase(Locale.US));
        lbl.setTextColor(C_MUTED);
        lbl.setTextSize(11);
        lbl.setTypeface(null, Typeface.BOLD);
        lbl.setPadding(0, 0, 0, dp(8));
        card.addView(lbl);
        parent.addView(card);
        return card;
    }

    private Button makeBtn(String text, boolean primary, View.OnClickListener onClick) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextSize(13);
        b.setTextColor(primary ? C_BG : C_TEXT);
        b.setTypeface(null, primary ? Typeface.BOLD : Typeface.NORMAL);
        b.setBackground(boxBg(primary ? C_PRIMARY : C_BTN, primary ? C_PRIMARY : C_BORDER, 7));
        b.setPadding(dp(11), dp(7), dp(11), dp(7));
        b.setMinHeight(dp(36));
        b.setMinimumHeight(dp(36));
        b.setOnClickListener(onClick);
        return b;
    }

    private void cycleLanguage() {
        int cur = 0;
        for (int i = 0; i < LANGS.length; i++) if (LANGS[i].equals(lang)) cur = i;
        lang = LANGS[(cur + 1) % LANGS.length];
        sp.edit().putString("lang", lang).apply();
        buildUi();
        scanLaptops();
        if (!baseUrl.isEmpty()) refreshAll();
    }

    private String currentLangLabel() {
        for (int i = 0; i < LANGS.length; i++) if (LANGS[i].equals(lang)) return LANG_LABELS[i];
        return "EN";
    }

    private void buildUi() {
        ScrollView scroll = new ScrollView(this);
        mainScroll = scroll;
        scroll.setBackgroundColor(C_BG);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(16), dp(16), dp(16), dp(28));
        scroll.addView(root);

        // Top bar with language switcher
        LinearLayout top = new LinearLayout(this);
        top.setGravity(Gravity.CENTER_VERTICAL);
        top.setPadding(0, 0, 0, dp(14));
        TextView brand = new TextView(this);
        brand.setText("WirelessUP");
        brand.setTextColor(C_TEXT);
        brand.setTextSize(18);
        brand.setTypeface(null, Typeface.BOLD);
        brand.setLayoutParams(new LinearLayout.LayoutParams(0, -2, 1f));
        statusTxt = new TextView(this);
        statusTxt.setText(baseUrl.isEmpty() ? t("not_conn") : (t("connected") + " · " + laptopName));
        statusTxt.setTextColor(baseUrl.isEmpty() ? C_MUTED : C_OK);
        statusTxt.setTextSize(12);
        statusTxt.setPadding(0, 0, dp(8), 0);
        updBadgeBtn = makeBtn(t("upd_update"), false, v -> checkUpdatesAsync(false));
        updBadgeBtn.setTextColor(C_OK);
        updBadgeBtn.setVisibility(View.GONE);
        LinearLayout.LayoutParams ublp = new LinearLayout.LayoutParams(-2, -2);
        ublp.rightMargin = dp(6);
        updBadgeBtn.setLayoutParams(ublp);
        Button langBtn = makeBtn(currentLangLabel(), false, v -> cycleLanguage());
        LinearLayout.LayoutParams lblp = new LinearLayout.LayoutParams(-2, -2);
        lblp.rightMargin = dp(6);
        langBtn.setLayoutParams(lblp);
        helpBtn = makeBtn("?", false, v -> showHelpDialog());
        helpBtn.setTextColor(C_OK);
        helpBtn.setMinWidth(dp(36));
        helpBtn.setMinimumWidth(dp(36));
        top.addView(brand);
        top.addView(statusTxt);
        top.addView(updBadgeBtn);
        top.addView(langBtn);
        top.addView(helpBtn);
        root.addView(top);

        // 1. Auto-Discovery Card
        discCard = makeCard(root, t("card_net"));
        peersBox = new LinearLayout(this);
        peersBox.setOrientation(LinearLayout.VERTICAL);
        discCard.addView(peersBox);

        LinearLayout discActs = new LinearLayout(this);
        discActs.setPadding(0, dp(8), 0, 0);
        Button scanBtn = makeBtn(t("scan"), false, v -> scanLaptops());
        LinearLayout.LayoutParams slp = new LinearLayout.LayoutParams(-2, -2);
        slp.rightMargin = dp(8);
        scanBtn.setLayoutParams(slp);
        discActs.addView(scanBtn);
        discActs.addView(makeBtn(t("disc"), false, v -> disconnectLaptop()));
        discCard.addView(discActs);

        LinearLayout manualRow = new LinearLayout(this);
        manualRow.setPadding(0, dp(10), 0, 0);
        manualIpInput = new EditText(this);
        manualIpInput.setHint(t("manual_hint"));
        manualIpInput.setHintTextColor(C_MUTED);
        manualIpInput.setTextColor(C_TEXT);
        manualIpInput.setTextSize(13);
        manualIpInput.setBackground(boxBg(C_BG, C_BORDER, 7));
        manualIpInput.setPadding(dp(10), dp(8), dp(10), dp(8));
        manualIpInput.setSingleLine(true);
        LinearLayout.LayoutParams mlp = new LinearLayout.LayoutParams(0, -2, 1f);
        mlp.rightMargin = dp(6);
        manualIpInput.setLayoutParams(mlp);
        if (!baseUrl.isEmpty()) manualIpInput.setText(baseUrl.replace("http://", ""));
        manualRow.addView(manualIpInput);
        manualRow.addView(makeBtn(t("connect"), true, v -> connectManual()));
        discCard.addView(manualRow);

        // 2. Send to PC
        sendCard = makeCard(root, t("card_send"));
        sendCard.addView(makeBtn(t("pick_files"), true, v -> {
            if (baseUrl.isEmpty()) { toast(t("pick_first")); return; }
            Intent pick = new Intent(Intent.ACTION_OPEN_DOCUMENT);
            pick.addCategory(Intent.CATEGORY_OPENABLE);
            pick.setType("*/*");
            pick.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
            startActivityForResult(pick, REQ_PICK_FILES);
        }));
        uploadStatTxt = new TextView(this);
        uploadStatTxt.setTextColor(C_MUTED);
        uploadStatTxt.setTextSize(12);
        uploadStatTxt.setPadding(0, dp(8), 0, 0);
        sendCard.addView(uploadStatTxt);

        // 3. From PC (Auto-Download + Auto-Open App Picker)
        inboxCard = makeCard(root, t("card_from"));
        autoDlChk = new CheckBox(this);
        autoDlChk.setText(t("auto_dl"));
        autoDlChk.setTextColor(C_TEXT);
        autoDlChk.setTextSize(13);
        autoDlChk.setChecked(sp.getBoolean("auto_download", true));
        autoDlChk.setOnCheckedChangeListener((b, chk) -> sp.edit().putBoolean("auto_download", chk).apply());
        inboxCard.addView(autoDlChk);

        autoOpenChk = new CheckBox(this);
        autoOpenChk.setText(t("auto_open"));
        autoOpenChk.setTextColor(C_TEXT);
        autoOpenChk.setTextSize(13);
        autoOpenChk.setChecked(sp.getBoolean("auto_open_received", true));
        autoOpenChk.setOnCheckedChangeListener((b, chk) -> sp.edit().putBoolean("auto_open_received", chk).apply());
        inboxCard.addView(autoOpenChk);

        LinearLayout openAppRow = new LinearLayout(this);
        openAppRow.setGravity(Gravity.CENTER_VERTICAL);
        openAppRow.setPadding(0, dp(6), 0, dp(4));
        openAppTxt = new TextView(this);
        openAppTxt.setTextColor(C_MUTED);
        openAppTxt.setTextSize(12);
        openAppTxt.setLayoutParams(new LinearLayout.LayoutParams(0, -2, 1f));
        updateOpenAppLabel();
        openAppRow.addView(openAppTxt);
        openAppRow.addView(makeBtn(t("choose_app"), false, v -> showOpenAppPicker()));
        inboxCard.addView(openAppRow);

        overlayPermBtn = makeBtn(t("allow_bg_open"), false, v -> {
            Intent perm = new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:" + getPackageName()));
            try { startActivity(perm); } catch (Exception ignored) {}
        });
        LinearLayout.LayoutParams olp = new LinearLayout.LayoutParams(-1, -2);
        olp.topMargin = dp(4);
        olp.bottomMargin = dp(4);
        overlayPermBtn.setLayoutParams(olp);
        inboxCard.addView(overlayPermBtn);
        updateOverlayButton();

        LinearLayout folderRow = new LinearLayout(this);
        folderRow.setGravity(Gravity.CENTER_VERTICAL);
        folderRow.setPadding(0, dp(6), 0, dp(10));
        folderPathTxt = new TextView(this);
        folderPathTxt.setTextColor(C_MUTED);
        folderPathTxt.setTextSize(12);
        folderPathTxt.setLayoutParams(new LinearLayout.LayoutParams(0, -2, 1f));
        updateFolderLabel();
        folderRow.addView(folderPathTxt);
        folderRow.addView(makeBtn(t("chg_folder"), false, v -> {
            Intent tree = new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE);
            tree.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_WRITE_URI_PERMISSION | Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION);
            startActivityForResult(tree, REQ_PICK_FOLDER);
        }));
        inboxCard.addView(folderRow);

        inboxBox = new LinearLayout(this);
        inboxBox.setOrientation(LinearLayout.VERTICAL);
        inboxCard.addView(inboxBox);

        // 4. Two-Way Clipboard (Text & Image + Auto/Manual Toggles)
        clipCard = makeCard(root, t("card_clip"));

        autoClipSendChk = new CheckBox(this);
        autoClipSendChk.setText(t("auto_clip_send"));
        autoClipSendChk.setTextColor(C_TEXT);
        autoClipSendChk.setTextSize(13);
        autoClipSendChk.setChecked(sp.getBoolean("auto_push_clip", true));
        autoClipSendChk.setOnCheckedChangeListener((b, chk) -> {
            sp.edit().putBoolean("auto_push_clip", chk).apply();
            if (chk) maybeAutoPushPhoneClipboard();
        });
        clipCard.addView(autoClipSendChk);

        autoClipRecvChk = new CheckBox(this);
        autoClipRecvChk.setText(t("auto_clip_recv"));
        autoClipRecvChk.setTextColor(C_TEXT);
        autoClipRecvChk.setTextSize(13);
        autoClipRecvChk.setChecked(sp.getBoolean("auto_receive_clip", true));
        autoClipRecvChk.setOnCheckedChangeListener((b, chk) -> sp.edit().putBoolean("auto_receive_clip", chk).apply());
        clipCard.addView(autoClipRecvChk);

        TextView tipTv = new TextView(this);
        tipTv.setText(t("clip_bg_tip"));
        tipTv.setTextColor(C_MUTED);
        tipTv.setTextSize(11);
        tipTv.setPadding(0, dp(4), 0, dp(4));
        clipCard.addView(tipTv);

        Button pushClipBtn = makeBtn(t("push_clip_btn"), false, v -> pushPhoneClipboardNow(false));
        LinearLayout.LayoutParams plp = new LinearLayout.LayoutParams(-1, -2);
        plp.topMargin = dp(4);
        plp.bottomMargin = dp(8);
        pushClipBtn.setLayoutParams(plp);
        clipCard.addView(pushClipBtn);

        LinearLayout clipRow = new LinearLayout(this);
        clipInput = new EditText(this);
        clipInput.setHint(t("clip_hint"));
        clipInput.setHintTextColor(C_MUTED);
        clipInput.setTextColor(C_TEXT);
        clipInput.setTextSize(13);
        clipInput.setBackground(boxBg(C_BG, C_BORDER, 7));
        clipInput.setPadding(dp(10), dp(8), dp(10), dp(8));
        clipInput.setSingleLine(true);
        LinearLayout.LayoutParams clp = new LinearLayout.LayoutParams(0, -2, 1f);
        clp.rightMargin = dp(6);
        clipInput.setLayoutParams(clp);
        clipRow.addView(clipInput);
        clipRow.addView(makeBtn(t("send"), true, v -> sendClip()));
        clipCard.addView(clipRow);

        clipBox = new LinearLayout(this);
        clipBox.setOrientation(LinearLayout.VERTICAL);
        clipBox.setPadding(0, dp(8), 0, 0);
        clipCard.addView(clipBox);

        // 5. PC Shared Folder
        LinearLayout filesCard = makeCard(root, t("card_share"));
        filesBox = new LinearLayout(this);
        filesBox.setOrientation(LinearLayout.VERTICAL);
        filesCard.addView(filesBox);

        // 6. PC Remote & Smart Sync (Media, Volume, Lock, Screen Off, Auto-Beam, URL Handoff, OTP Mirror)
        remCard = makeCard(root, t("card_remote"));
        LinearLayout remRow1 = new LinearLayout(this);
        remRow1.setPadding(0, 0, 0, dp(6));
        addRemoteBtn(remRow1, "Prev", "prev");
        addRemoteBtn(remRow1, "Play/Pause", "play_pause");
        addRemoteBtn(remRow1, "Next", "next");
        remCard.addView(remRow1);

        LinearLayout remRow2 = new LinearLayout(this);
        remRow2.setPadding(0, 0, 0, dp(6));
        addRemoteBtn(remRow2, "Vol -", "vol_down");
        addRemoteBtn(remRow2, "Mute", "vol_mute");
        addRemoteBtn(remRow2, "Vol +", "vol_up");
        remCard.addView(remRow2);

        LinearLayout remRow3 = new LinearLayout(this);
        remRow3.setPadding(0, 0, 0, dp(8));
        addRemoteBtn(remRow3, "Lock PC", "lock");
        addRemoteBtn(remRow3, "Screen Off", "screen_off");
        remCard.addView(remRow3);

        CheckBox beamChk = new CheckBox(this);
        beamChk.setText(t("beam_shot"));
        beamChk.setTextColor(C_TEXT);
        beamChk.setTextSize(13);
        beamChk.setChecked(sp.getBoolean("auto_beam_screenshot", false));
        beamChk.setOnCheckedChangeListener((b, chk) -> {
            sp.edit().putBoolean("auto_beam_screenshot", chk).apply();
            if (chk) ensureMediaPermission();
        });
        remCard.addView(beamChk);

        CheckBox urlChk = new CheckBox(this);
        urlChk.setText(t("auto_url"));
        urlChk.setTextColor(C_TEXT);
        urlChk.setTextSize(13);
        urlChk.setChecked(sp.getBoolean("auto_open_url", false));
        urlChk.setOnCheckedChangeListener((b, chk) -> sp.edit().putBoolean("auto_open_url", chk).apply());
        remCard.addView(urlChk);

        CheckBox mirChk = new CheckBox(this);
        mirChk.setText(t("mirror_otp"));
        mirChk.setTextColor(C_TEXT);
        mirChk.setTextSize(13);
        mirChk.setChecked(sp.getBoolean("mirror_notifs", false));
        mirChk.setOnCheckedChangeListener((b, chk) -> sp.edit().putBoolean("mirror_notifs", chk).apply());
        remCard.addView(mirChk);

        Button notifPermBtn = makeBtn(t("notif_access"), false, v -> {
            try { startActivity(new Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS)); } catch (Exception ignored) {}
        });
        LinearLayout.LayoutParams nlp = new LinearLayout.LayoutParams(-1, -2);
        nlp.topMargin = dp(4);
        notifPermBtn.setLayoutParams(nlp);
        remCard.addView(notifPermBtn);

        // 7. Versions & Updates (Dual-source GitHub / Laptop LAN, Stay, Rollback)
        updCard = makeCard(root, t("card_upd"));
        LinearLayout updRow = new LinearLayout(this);
        updRow.setGravity(Gravity.CENTER_VERTICAL);
        updRow.setPadding(0, 0, 0, dp(8));
        updStatusTxt = new TextView(this);
        updStatusTxt.setText("v" + UpdateManager.currentVersion(this));
        updStatusTxt.setTextColor(C_MUTED);
        updStatusTxt.setTextSize(12);
        updStatusTxt.setLayoutParams(new LinearLayout.LayoutParams(0, -2, 1f));
        updRow.addView(updStatusTxt);
        updRow.addView(makeBtn(t("upd_check"), false, v -> checkUpdatesAsync(false)));
        updCard.addView(updRow);

        updBox = new LinearLayout(this);
        updBox.setOrientation(LinearLayout.VERTICAL);
        TextView initUpd = new TextView(this);
        initUpd.setText(t("upd_none"));
        initUpd.setTextColor(C_MUTED);
        initUpd.setTextSize(12);
        updBox.addView(initUpd);
        updCard.addView(updBox);

        // Watermark footer
        TextView foot = new TextView(this);
        foot.setText("WirelessUP  ·  -Lana Auburnwood");
        foot.setTextColor(Color.parseColor("#63636E"));
        foot.setTextSize(12);
        foot.setGravity(Gravity.CENTER);
        foot.setPadding(0, dp(8), 0, 0);
        root.addView(foot);

        setContentView(scroll);
    }

    private void showHelpDialog() {
        if (activeTour != null && activeTour.isShowing()) {
            activeTour.finish(false);
            activeTour = null;
        }
        String ver = UpdateManager.currentVersion(this);
        new AlertDialog.Builder(this)
            .setTitle(t("help_title") + "  ·  v" + ver)
            .setMessage(t("help_body"))
            .setPositiveButton(t("tour_full"), (d, w) -> startSpotlightTour("onboarding", true))
            .setNeutralButton(t("tour_new"), (d, w) -> startSpotlightTour("major_update", true))
            .setNegativeButton(t("close"), null)
            .show();
    }

    private void maybeAutoStartTour() {
        if (tourChecked || isFinishing()) return;
        tourChecked = true;
        String trigger = UpdateManager.determineTourTrigger(
            this,
            UpdateManager.currentVersion(this),
            UpdateManager.RELEASE_TYPE
        );
        if ("onboarding".equals(trigger) || "major_update".equals(trigger)) {
            startSpotlightTour(trigger, false);
        }
    }

    private void startSpotlightTour(String tourType, boolean manual) {
        if (activeTour != null && activeTour.isShowing()) {
            activeTour.finish(false);
            activeTour = null;
        }
        List<SpotlightTourOverlay.TourStep> steps = new ArrayList<>();
        // Onboarding steps
        steps.add(new SpotlightTourOverlay.TourStep(discCard, t("ts_net_t"), t("ts_net_d"), "onboarding"));
        steps.add(new SpotlightTourOverlay.TourStep(sendCard, t("ts_send_t"), t("ts_send_d"), "onboarding"));
        steps.add(new SpotlightTourOverlay.TourStep(inboxCard, t("ts_from_t"), t("ts_from_d"), "onboarding"));
        steps.add(new SpotlightTourOverlay.TourStep(clipCard, t("ts_clip_t"), t("ts_clip_d"), "onboarding"));
        steps.add(new SpotlightTourOverlay.TourStep(remCard, t("ts_rem_t"), t("ts_rem_d"), "onboarding"));
        steps.add(new SpotlightTourOverlay.TourStep(updCard, t("ts_upd_t"), t("ts_upd_d"), "onboarding"));
        steps.add(new SpotlightTourOverlay.TourStep(helpBtn, t("ts_help_t"), t("ts_help_d"), "onboarding"));
        // Major Update (What's New) steps
        steps.add(new SpotlightTourOverlay.TourStep(inboxCard, t("ts_from_t"), t("ts_from_d"), "major_update"));
        steps.add(new SpotlightTourOverlay.TourStep(remCard, t("ts_rem_t"), t("ts_rem_d"), "major_update"));
        steps.add(new SpotlightTourOverlay.TourStep(updCard, t("ts_upd_t"), t("ts_upd_d"), "major_update"));
        steps.add(new SpotlightTourOverlay.TourStep(helpBtn, t("ts_help_t"), t("ts_help_d"), "major_update"));

        SpotlightTourOverlay.TourLabels lbls = new SpotlightTourOverlay.TourLabels(
            t("tour_step"), t("tour_skip"), t("tour_back"), t("tour_next"), t("tour_done")
        );
        String ver = UpdateManager.currentVersion(this);
        activeTour = SpotlightTourOverlay.start(
            this,
            mainScroll,
            steps,
            tourType,
            lbls,
            () -> {
                activeTour = null;
                UpdateManager.markTourCompleted(this, ver);
            }
        );
    }

    private void updateOpenAppLabel() {
        if (openAppTxt == null) return;
        String pkg = sp.getString("open_app_pkg", FileOpener.MODE_CHOOSER);
        openAppTxt.setText(t("open_with") + FileOpener.resolveLabel(this, pkg));
    }

    private void updateOverlayButton() {
        if (overlayPermBtn == null) return;
        overlayPermBtn.setVisibility(Settings.canDrawOverlays(this) ? View.GONE : View.VISIBLE);
    }

    private void checkUpdatesAsync(boolean silent) {
        if (!silent && updStatusTxt != null) updStatusTxt.setText("...");
        String target = baseUrl;
        io.execute(() -> {
            List<UpdateManager.ReleaseInfo> rels = UpdateManager.fetchReleases(this, target);
            runOnUiThread(() -> renderUpdateReleases(rels));
        });
    }

    private void renderUpdateReleases(List<UpdateManager.ReleaseInfo> rels) {
        if (updBox == null) return;
        String curVer = UpdateManager.currentVersion(this);
        String skipped = sp.getString("skipped_version", "");
        if (updStatusTxt != null) updStatusTxt.setText("v" + curVer);

        if (!rels.isEmpty()) {
            UpdateManager.ReleaseInfo latest = rels.get(0);
            boolean hasNew = UpdateManager.compareVersions(latest.version, curVer) > 0 && !latest.tag.equals(skipped);
            if (updBadgeBtn != null) {
                updBadgeBtn.setText(latest.tag);
                updBadgeBtn.setVisibility(hasNew ? View.VISIBLE : View.GONE);
            }
        } else if (updBadgeBtn != null) {
            updBadgeBtn.setVisibility(View.GONE);
        }

        updBox.removeAllViews();
        if (rels.isEmpty()) {
            TextView tv = new TextView(this);
            tv.setText(t("upd_none"));
            tv.setTextColor(C_MUTED);
            tv.setTextSize(12);
            updBox.addView(tv);
            return;
        }
        for (UpdateManager.ReleaseInfo r : rels) {
            int cmp = UpdateManager.compareVersions(r.version, curVer);
            LinearLayout row = new LinearLayout(this);
            row.setGravity(Gravity.CENTER_VERTICAL);
            row.setBackground(boxBg(C_BG, C_BORDER, 8));
            row.setPadding(dp(10), dp(8), dp(10), dp(8));
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
            lp.bottomMargin = dp(6);
            row.setLayoutParams(lp);

            TextView tv = new TextView(this);
            String typeTag = "major".equalsIgnoreCase(r.releaseType) ? " [MAJOR]" : " [SMALL]";
            String sub = (r.publishedAt.length() >= 10 ? r.publishedAt.substring(0, 10) : "")
                + (r.apkSize > 0 ? (" · " + fmtSize(r.apkSize)) : "");
            tv.setText(r.tag + typeTag + (sub.isEmpty() ? "" : ("\n" + sub)));
            tv.setTextColor(C_TEXT);
            tv.setTextSize(13);
            tv.setLayoutParams(new LinearLayout.LayoutParams(0, -2, 1f));
            row.addView(tv);

            if (cmp == 0) {
                TextView curLbl = new TextView(this);
                curLbl.setText(t("upd_cur"));
                curLbl.setTextColor(C_OK);
                curLbl.setTextSize(12);
                row.addView(curLbl);
            } else {
                boolean isRollback = cmp < 0;
                Button actBtn = makeBtn(t(isRollback ? "upd_rollback" : "upd_update"), !isRollback, v -> startApkRelease(r, isRollback));
                row.addView(actBtn);
                if (!isRollback) {
                    Button stayBtn = makeBtn(t("upd_stay"), false, v -> {
                        sp.edit().putString("skipped_version", r.tag).apply();
                        if (updBadgeBtn != null) updBadgeBtn.setVisibility(View.GONE);
                        toast(t("upd_stay") + " · v" + curVer);
                    });
                    LinearLayout.LayoutParams slp = new LinearLayout.LayoutParams(-2, -2);
                    slp.leftMargin = dp(6);
                    stayBtn.setLayoutParams(slp);
                    row.addView(stayBtn);
                }
            }
            updBox.addView(row);
        }
    }

    private void startApkRelease(UpdateManager.ReleaseInfo rel, boolean isRollback) {
        toast(t("upd_dl"));
        io.execute(() -> {
            try {
                java.io.File apk = UpdateManager.downloadApkToCache(this, rel);
                runOnUiThread(() -> UpdateManager.triggerInstallOrRollback(this, rel, apk, isRollback));
            } catch (Exception e) {
                runOnUiThread(() -> toast(t("fail_lbl") + ": " + e.getMessage()));
            }
        });
    }

    private void addRemoteBtn(LinearLayout row, String label, String action) {
        Button b = makeBtn(label, false, v -> sendRemoteAction(action));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, -2, 1f);
        lp.rightMargin = dp(6);
        b.setLayoutParams(lp);
        row.addView(b);
    }

    private void sendRemoteAction(String action) {
        if (baseUrl.isEmpty()) { toast(t("pick_first")); return; }
        String target = baseUrl;
        io.execute(() -> {
            try {
                JSONObject j = new JSONObject();
                j.put("action", action);
                ParallelUploader.postJson(target + "/api/remote", j);
            } catch (ParallelUploader.PairingRequiredException pe) {
                runOnUiThread(() -> startPhonePairingFlow(target));
            } catch (Exception e) {
                runOnUiThread(() -> toast(t("fail_lbl")));
            }
        });
    }

    private void ensureMediaPermission() {
        String perm = Build.VERSION.SDK_INT >= 33
            ? Manifest.permission.READ_MEDIA_IMAGES
            : Manifest.permission.READ_EXTERNAL_STORAGE;
        if (checkSelfPermission(perm) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{perm}, REQ_MEDIA);
        }
    }

    private void showOpenAppPicker() {
        List<FileOpener.AppOption> opts = FileOpener.listCandidateApps(this);
        String[] labels = new String[opts.size()];
        for (int i = 0; i < opts.size(); i++) labels[i] = opts.get(i).label;
        new AlertDialog.Builder(this)
            .setTitle(t("pick_app_title"))
            .setItems(labels, (dlg, which) -> {
                if (which >= 0 && which < opts.size()) {
                    sp.edit().putString("open_app_pkg", opts.get(which).pkg).apply();
                    updateOpenAppLabel();
                }
            })
            .show();
    }

    void maybeAutoPushPhoneClipboard() {
        if (!sp.getBoolean("auto_push_clip", true) || baseUrl.isEmpty()) return;
        pushPhoneClipboardNow(true);
    }

    private void pushPhoneClipboardNow(boolean silent) {
        ClipboardBridge.pushCurrentClipboard(this, silent, this::refreshAll);
    }

    private void updateFolderLabel() {
        String uri = sp.getString("save_tree_uri", "");
        folderPathTxt.setText(uri.isEmpty() ? t("save_def") : t("save_custom"));
    }

    private void scanLaptops() {
        peersBox.removeAllViews();
        TextView scanning = new TextView(this);
        scanning.setText(t("scanning"));
        scanning.setTextColor(C_MUTED);
        scanning.setTextSize(13);
        peersBox.addView(scanning);

        io.execute(() -> {
            List<DiscoveryClient.Peer> peers = DiscoveryClient.scan(this, 1800);
            runOnUiThread(() -> {
                peersBox.removeAllViews();
                if (peers.isEmpty()) {
                    TextView none = new TextView(this);
                    none.setText(t("none_pc"));
                    none.setTextColor(C_MUTED);
                    none.setTextSize(12);
                    peersBox.addView(none);
                    return;
                }
                for (DiscoveryClient.Peer p : peers) {
                    Button pb = makeBtn(p.name + "  (" + p.ip + ":" + p.port + ")", true, v -> connectTo(p.baseUrl(), p.name));
                    LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
                    lp.bottomMargin = dp(6);
                    pb.setLayoutParams(lp);
                    peersBox.addView(pb);
                }
            });
        });
    }

    private void connectManual() {
        String raw = manualIpInput.getText().toString().trim();
        if (raw.isEmpty()) return;
        if (!raw.startsWith("http://") && !raw.startsWith("https://")) raw = "http://" + raw;
        if (!raw.substring(raw.indexOf("://") + 3).contains(":")) raw = raw + ":8080";
        connectTo(raw, raw.replace("http://", "").replace("https://", ""));
    }

    private void connectTo(String url, String name) {
        baseUrl = url;
        laptopName = name;
        sp.edit().putString("base_url", baseUrl).putString("laptop_name", laptopName).apply();
        manualIpInput.setText(baseUrl.replace("http://", ""));
        statusTxt.setText(t("connecting") + " · " + name);
        statusTxt.setTextColor(C_MUTED);
        startSyncService();
        refreshAll();
    }

    private void disconnectLaptop() {
        baseUrl = "";
        laptopName = "";
        sp.edit().remove("base_url").remove("laptop_name").apply();
        Intent svc = new Intent(this, SyncService.class);
        svc.setAction(SyncService.ACTION_STOP);
        startService(svc);
        statusTxt.setText(t("not_conn"));
        statusTxt.setTextColor(C_MUTED);
        inboxBox.removeAllViews();
        clipBox.removeAllViews();
        filesBox.removeAllViews();
    }

    private void startSyncService() {
        Intent svc = new Intent(this, SyncService.class);
        svc.setAction(SyncService.ACTION_START);
        if (Build.VERSION.SDK_INT >= 26) startForegroundService(svc);
        else startService(svc);
    }

    private void refreshAll() {
        if (baseUrl.isEmpty()) return;
        String target = baseUrl;
        io.execute(() -> {
            try {
                JSONObject inbox = ParallelUploader.getJson(target + "/api/inbox");
                JSONObject clips = ParallelUploader.getJson(target + "/api/clipboard");
                JSONObject list = ParallelUploader.getJson(target + "/api/list?scope=share&path=");
                runOnUiThread(() -> {
                    if (!target.equals(baseUrl)) return;
                    statusTxt.setText(t("connected") + " · " + laptopName);
                    statusTxt.setTextColor(C_OK);
                    renderInbox(inbox.optJSONArray("items"));
                    renderClips(clips.optJSONArray("items"));
                    renderFiles(list.optJSONArray("files"));
                });
            } catch (ParallelUploader.PairingRequiredException pe) {
                runOnUiThread(() -> startPhonePairingFlow(target));
            } catch (Exception ignored) {}
        });
    }

    private void startPhonePairingFlow(String targetUrl) {
        if (pairingDialogOpen || targetUrl.isEmpty()) return;
        pairingDialogOpen = true;
        io.execute(() -> {
            try {
                JSONObject req = new JSONObject();
                req.put("device_name", Build.MANUFACTURER + " " + Build.MODEL);
                JSONObject res = ParallelUploader.postJson(targetUrl + "/api/pair/request", req);
                String reqId = res.optString("request_id", "");
                if (reqId.isEmpty()) { pairingDialogOpen = false; return; }

                runOnUiThread(() -> {
                    EditText pinInput = new EditText(this);
                    pinInput.setHint("4-digit PIN");
                    pinInput.setSingleLine(true);
                    AlertDialog dlg = new AlertDialog.Builder(this)
                        .setTitle("Pair with PC")
                        .setMessage("Click 'Approve' on PC Dashboard or enter the 4-digit PIN shown on PC:")
                        .setView(pinInput)
                        .setPositiveButton("Verify PIN", (d, w) -> {
                            String pin = pinInput.getText().toString().trim();
                            io.execute(() -> {
                                try {
                                    JSONObject vb = new JSONObject();
                                    vb.put("request_id", reqId);
                                    vb.put("pin", pin);
                                    JSONObject vr = ParallelUploader.postJson(targetUrl + "/api/pair/verify", vb);
                                    String tok = vr.optString("token", "");
                                    if (!tok.isEmpty()) onPairedToken(tok);
                                } catch (Exception e) {
                                    runOnUiThread(() -> { pairingDialogOpen = false; toast("Invalid PIN"); });
                                }
                            });
                        })
                        .setNegativeButton("Cancel", (d, w) -> pairingDialogOpen = false)
                        .setOnCancelListener(d -> pairingDialogOpen = false)
                        .create();
                    dlg.show();

                    // Poll PC 1-click approval in background
                    io.execute(() -> {
                        for (int i = 0; i < 60 && pairingDialogOpen; i++) {
                            try { Thread.sleep(1500); } catch (InterruptedException e) { break; }
                            try {
                                JSONObject st = ParallelUploader.getJson(targetUrl + "/api/pair/status?id=" + URLEncoder.encode(reqId, "UTF-8"));
                                if (st.optBoolean("paired") && !st.optString("token", "").isEmpty()) {
                                    String tok = st.getString("token");
                                    runOnUiThread(() -> {
                                        if (dlg.isShowing()) dlg.dismiss();
                                        onPairedToken(tok);
                                    });
                                    return;
                                }
                            } catch (Exception ignored) {}
                        }
                    });
                });
            } catch (Exception e) {
                pairingDialogOpen = false;
            }
        });
    }

    private void onPairedToken(String tok) {
        sp.edit().putString("device_token", tok).apply();
        ParallelUploader.setDeviceToken(tok);
        pairingDialogOpen = false;
        runOnUiThread(() -> {
            toast("Paired!");
            startSyncService();
            refreshAll();
        });
    }

    private void renderInbox(JSONArray items) {
        inboxBox.removeAllViews();
        if (items == null || items.length() == 0) {
            TextView tv = new TextView(this);
            tv.setText(t("no_inbox"));
            tv.setTextColor(C_MUTED);
            tv.setTextSize(12);
            inboxBox.addView(tv);
            return;
        }
        for (int i = 0; i < items.length(); i++) {
            JSONObject it = items.optJSONObject(i);
            if (it == null) continue;
            addFileRow(inboxBox, it.optString("name"), it.optLong("size", 0), baseUrl + it.optString("url"));
        }
    }

    private void renderFiles(JSONArray files) {
        filesBox.removeAllViews();
        if (files == null || files.length() == 0) {
            TextView tv = new TextView(this);
            tv.setText(t("empty_dir"));
            tv.setTextColor(C_MUTED);
            tv.setTextSize(12);
            filesBox.addView(tv);
            return;
        }
        for (int i = 0; i < files.length(); i++) {
            JSONObject f = files.optJSONObject(i);
            if (f == null || f.optBoolean("is_dir")) continue;
            String name = f.optString("name");
            try {
                String encoded = URLEncoder.encode(name, "UTF-8").replace("+", "%20");
                addFileRow(filesBox, name, f.optLong("size", 0), baseUrl + "/api/download?scope=share&path=" + encoded);
            } catch (Exception ignored) {}
        }
    }

    private void addFileRow(LinearLayout parent, String name, long size, String dlUrl) {
        LinearLayout row = new LinearLayout(this);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setBackground(boxBg(C_BG, C_BORDER, 8));
        row.setPadding(dp(10), dp(8), dp(10), dp(8));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.bottomMargin = dp(6);
        row.setLayoutParams(lp);

        TextView tv = new TextView(this);
        tv.setText(name + "\n" + fmtSize(size));
        tv.setTextColor(C_TEXT);
        tv.setTextSize(13);
        tv.setLayoutParams(new LinearLayout.LayoutParams(0, -2, 1f));
        row.addView(tv);

        row.addView(makeBtn(t("download"), true, v -> downloadNow(dlUrl, name)));
        parent.addView(row);
    }

    private void downloadNow(String dlUrl, String name) {
        String tree = sp.getString("save_tree_uri", "");
        io.execute(() -> {
            try {
                Uri saved = FileDownloader.download(this, dlUrl, name, tree, null);
                runOnUiThread(() -> {
                    toast(t("saved_ok") + name);
                    FileOpener.openAfterDownload(this, saved, FileDownloader.guessMime(name));
                });
            } catch (Exception e) {
                runOnUiThread(() -> toast(t("fail_lbl") + ": " + e.getMessage()));
            }
        });
    }

    private void renderClips(JSONArray items) {
        clipBox.removeAllViews();
        if (items == null || items.length() == 0) return;

        // Auto-apply newest unseen PC text clip immediately if auto_receive_clip is ON
        if (sp.getBoolean("auto_receive_clip", true)) {
            JSONObject top = items.optJSONObject(0);
            if (top != null && "laptop".equals(top.optString("source")) && "text".equals(top.optString("kind", "text"))) {
                String cid = top.optString("id", "");
                if (!cid.isEmpty() && !cid.equals(sp.getString("last_applied_clip_id", ""))) {
                    String txt = top.optString("text", "");
                    if (!txt.isEmpty()) ClipboardBridge.applyLaptopText(this, cid, txt);
                }
            }
        }

        for (int i = 0; i < Math.min(items.length(), 8); i++) {
            JSONObject it = items.optJSONObject(i);
            if (it == null) continue;
            String kind = it.optString("kind", "text");
            if ("image".equals(kind) && !it.optString("url", "").isEmpty()) {
                String imgName = it.optString("name", "image.png");
                String dlUrl = baseUrl + it.optString("url");
                addFileRow(clipBox, "[IMG] " + imgName, it.optLong("size", 0), dlUrl);
                continue;
            }
            String txt = it.optString("text");
            LinearLayout row = new LinearLayout(this);
            row.setGravity(Gravity.CENTER_VERTICAL);
            row.setBackground(boxBg(C_BG, C_BORDER, 8));
            row.setPadding(dp(10), dp(8), dp(10), dp(8));
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
            lp.bottomMargin = dp(6);
            row.setLayoutParams(lp);

            TextView tv = new TextView(this);
            tv.setText(txt);
            tv.setTextColor(C_TEXT);
            tv.setTextSize(13);
            tv.setMaxLines(3);
            tv.setLayoutParams(new LinearLayout.LayoutParams(0, -2, 1f));
            row.addView(tv);

            row.addView(makeBtn(t("copy"), false, v -> {
                if (clipMgr != null) clipMgr.setPrimaryClip(ClipData.newPlainText("WirelessUP", txt));
                toast(t("copied"));
            }));
            clipBox.addView(row);
        }
    }

    private void sendClip() {
        String txt = clipInput.getText().toString().trim();
        if (txt.isEmpty() || baseUrl.isEmpty()) return;
        String target = baseUrl;
        io.execute(() -> {
            try {
                JSONObject b = new JSONObject();
                b.put("text", txt);
                ParallelUploader.postJson(target + "/api/clipboard", b);
                runOnUiThread(() -> { clipInput.setText(""); refreshAll(); });
            } catch (Exception e) {
                runOnUiThread(() -> toast(t("fail_lbl")));
            }
        });
    }

    @Override
    protected void onActivityResult(int req, int res, Intent data) {
        super.onActivityResult(req, res, data);
        if (res != RESULT_OK || data == null) return;
        if (req == REQ_PICK_FOLDER && data.getData() != null) {
            Uri tree = data.getData();
            getContentResolver().takePersistableUriPermission(
                tree, Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_WRITE_URI_PERMISSION
            );
            sp.edit().putString("save_tree_uri", tree.toString()).apply();
            updateFolderLabel();
        } else if (req == REQ_PICK_FILES) {
            List<Uri> uris = new ArrayList<>();
            if (data.getClipData() != null) {
                for (int i = 0; i < data.getClipData().getItemCount(); i++) {
                    uris.add(data.getClipData().getItemAt(i).getUri());
                }
            } else if (data.getData() != null) {
                uris.add(data.getData());
            }
            String target = baseUrl;
            io.execute(() -> {
                for (Uri u : uris) {
                    try {
                        String saved = ParallelUploader.uploadUri(this, target, u, (name, done, total, mbps) -> {
                            int pct = total > 0 ? (int) ((done * 100) / total) : 100;
                            runOnUiThread(() -> uploadStatTxt.setText(String.format(Locale.US, "%s · %d%% · %.1f MB/s", name, pct, mbps)));
                        });
                        runOnUiThread(() -> uploadStatTxt.setText(t("done_lbl") + " · " + saved));
                    } catch (Exception e) {
                        runOnUiThread(() -> uploadStatTxt.setText(t("fail_lbl") + " · " + e.getMessage()));
                    }
                }
            });
        }
    }

    private static String fmtSize(long bytes) {
        if (bytes < 1024) return bytes + " B";
        String[] u = {"KB", "MB", "GB"};
        double v = bytes / 1024.0;
        int i = 0;
        while (v >= 1024 && i < u.length - 1) { v /= 1024.0; i++; }
        return String.format(Locale.US, "%.1f %s", v, u[i]);
    }

    private void toast(String msg) { Toast.makeText(this, msg, Toast.LENGTH_SHORT).show(); }
}
