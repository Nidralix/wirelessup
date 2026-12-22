package com.lana.wirelessup;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.ServiceInfo;
import android.graphics.drawable.Icon;
import android.net.Uri;
import android.os.Build;
import android.os.IBinder;
import org.json.JSONArray;
import org.json.JSONObject;
import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public final class SyncService extends Service {
    public static final String CH_STATUS = "wirelessup_status";
    public static final String CH_FILES = "wirelessup_files";
    public static final String CH_FILES_V2 = "wirelessup_files_v2";
    public static final String ACTION_START = "com.lana.wirelessup.START";
    public static final String ACTION_STOP = "com.lana.wirelessup.STOP";
    public static final String ACTION_UPLOAD = "com.lana.wirelessup.UPLOAD";
    public static final String ACTION_COPY_CLIP = "com.lana.wirelessup.COPY_CLIP";
    public static final String ACTION_STATE = "com.lana.wirelessup.STATE";
    public static final String EXTRA_CLIP_TEXT = "clip_text";

    private volatile boolean running = false;
    private volatile String baseUrl = "";
    private volatile String laptopName = "";
    private volatile HttpURLConnection activeSseConn = null;
    private Thread sseThread;
    private ClipboardManager clipMgr;
    private ScreenshotWatcher shotWatcher;
    private final ClipboardManager.OnPrimaryClipChangedListener bgClipListener = new ServiceClipListener(this);
    private final ExecutorService dlExec = Executors.newSingleThreadExecutor();
    private final ExecutorService ulExec = Executors.newSingleThreadExecutor();
    private final Set<String> seenInboxIds = Collections.synchronizedSet(new HashSet<>());
    private final Set<String> seenClipIds = Collections.synchronizedSet(new HashSet<>());
    private int notifSeq = 100;

    static final class ServiceClipListener implements ClipboardManager.OnPrimaryClipChangedListener {
        private final SyncService host;
        ServiceClipListener(SyncService host) { this.host = host; }

        @Override
        public void onPrimaryClipChanged() {
            host.onBackgroundClipChanged();
        }
    }

    void onBackgroundClipChanged() {
        SharedPreferences sp = getSharedPreferences("wirelessup", MODE_PRIVATE);
        if (!sp.getBoolean("auto_push_clip", true)) return;
        ClipboardBridge.pushCurrentClipboard(this, true, null);
    }

    @Override
    public void onCreate() {
        super.onCreate();
        clipMgr = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
        if (clipMgr != null) {
            try { clipMgr.addPrimaryClipChangedListener(bgClipListener); } catch (Exception ignored) {}
        }
        shotWatcher = new ScreenshotWatcher(this);
        shotWatcher.register();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        ensureChannels(this);
        String act = intent != null ? intent.getAction() : ACTION_START;

        if (ACTION_COPY_CLIP.equals(act) && intent != null) {
            String clipText = intent.getStringExtra(EXTRA_CLIP_TEXT);
            if (clipText != null && !clipText.isEmpty()) {
                ClipboardBridge.applyLaptopText(this, "", clipText);
                ClipboardBridge.toastMain(this, "Copied to clipboard");
            }
            return running ? START_STICKY : START_NOT_STICKY;
        }

        if (ACTION_STOP.equals(act)) {
            running = false;
            disconnectSse();
            broadcastState(false);
            stopForeground(true);
            stopSelf();
            return START_NOT_STICKY;
        }

        SharedPreferences sp = getSharedPreferences("wirelessup", MODE_PRIVATE);
        String newUrl = sp.getString("base_url", "");
        String newName = sp.getString("laptop_name", "Laptop");
        if (newUrl.isEmpty()) {
            stopSelf();
            return START_NOT_STICKY;
        }

        boolean urlChanged = !newUrl.equals(baseUrl);
        baseUrl = newUrl;
        laptopName = newName;
        enterForeground("Connecting to " + laptopName);

        if (!running) {
            running = true;
            sseThread = new Thread(this::sseLoop, "WirelessUP-SSE");
            sseThread.start();
        } else if (urlChanged) {
            seenInboxIds.clear();
            seenClipIds.clear();
            disconnectSse();
        }

        if (ACTION_UPLOAD.equals(act) && intent != null && intent.getClipData() != null) {
            ClipData clip = intent.getClipData();
            List<Uri> uris = new ArrayList<>();
            for (int i = 0; i < clip.getItemCount(); i++) {
                Uri u = clip.getItemAt(i).getUri();
                if (u != null) uris.add(u);
            }
            if (!uris.isEmpty()) {
                String targetUrl = baseUrl;
                ulExec.submit(() -> uploadBatch(targetUrl, uris));
            }
        }
        return START_STICKY;
    }

    @Override
    public void onDestroy() {
        running = false;
        disconnectSse();
        if (clipMgr != null) {
            try { clipMgr.removePrimaryClipChangedListener(bgClipListener); } catch (Exception ignored) {}
        }
        if (shotWatcher != null) {
            shotWatcher.unregister();
            shotWatcher = null;
        }
        if (sseThread != null) sseThread.interrupt();
        dlExec.shutdownNow();
        ulExec.shutdownNow();
        super.onDestroy();
    }

    private void enterForeground(String text) {
        Notification n = buildStatusNotif(text);
        if (Build.VERSION.SDK_INT >= 29) {
            startForeground(1, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC);
        } else {
            startForeground(1, n);
        }
    }

    private void disconnectSse() {
        HttpURLConnection c = activeSseConn;
        if (c != null) {
            try { c.disconnect(); } catch (Exception ignored) {}
        }
    }

    private void uploadBatch(String targetUrl, List<Uri> uris) {
        NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        int nid = ++notifSeq;
        int ok = 0;
        String lastErr = "";
        for (Uri u : uris) {
            try {
                final long[] lastNotif = {0L};
                ParallelUploader.uploadUri(getApplicationContext(), targetUrl, u, (name, done, total, mbps) -> {
                    long now = System.currentTimeMillis();
                    if (done < total && now - lastNotif[0] < 250L) return;
                    lastNotif[0] = now;
                    int pct = total > 0 ? (int) ((done * 100) / total) : 0;
                    Notification n = new Notification.Builder(getApplicationContext(), CH_FILES)
                        .setSmallIcon(android.R.drawable.stat_sys_upload)
                        .setContentTitle("Sending " + name)
                        .setContentText(String.format(Locale.US, "%d%% · %.1f MB/s", pct, mbps))
                        .setProgress(100, pct, total <= 0)
                        .setOngoing(true)
                        .build();
                    if (nm != null) nm.notify(nid, n);
                });
                ok++;
            } catch (Exception e) {
                lastErr = e.getMessage() != null ? e.getMessage() : "Failed";
            }
        }
        if (nm != null) {
            String msg = ok == uris.size()
                ? (ok + " file(s) sent to PC")
                : (ok + "/" + uris.size() + " sent (" + lastErr + ")");
            Notification doneN = new Notification.Builder(getApplicationContext(), CH_FILES)
                .setSmallIcon(android.R.drawable.stat_sys_upload_done)
                .setContentTitle("WirelessUP")
                .setContentText(msg)
                .setAutoCancel(true)
                .build();
            nm.notify(nid, doneN);
        }
    }

    private void sseLoop() {
        while (running) {
            HttpURLConnection conn = null;
            String curUrl = baseUrl;
            try {
                ParallelUploader.loadTokenFromPrefs(this);
                conn = (HttpURLConnection) new URL(curUrl + "/api/events").openConnection();
                activeSseConn = conn;
                conn.setConnectTimeout(6000);
                conn.setReadTimeout(35000);
                String tok = ParallelUploader.getDeviceToken();
                if (!tok.isEmpty()) conn.setRequestProperty("X-Device-Token", tok);
                int code = conn.getResponseCode();
                if (code == 401) {
                    updateStatus("Pairing required · Open WirelessUP");
                    broadcastState(false);
                    try { Thread.sleep(4000); } catch (InterruptedException e) { break; }
                    continue;
                }
                if (code != 200) throw new IllegalStateException("SSE HTTP error");

                updateStatus("Connected · " + laptopName);
                broadcastState(true);
                syncLatestClipboard(curUrl);

                try (BufferedReader br = new BufferedReader(new InputStreamReader(conn.getInputStream(), StandardCharsets.UTF_8))) {
                    String line;
                    String eventName = "";
                    while (running && curUrl.equals(baseUrl) && (line = br.readLine()) != null) {
                        if (line.startsWith("event:")) {
                            eventName = line.substring(6).trim();
                        } else if (line.startsWith("data:")) {
                            String data = line.substring(5).trim();
                            handleEvent(curUrl, eventName, data);
                        }
                    }
                }
            } catch (Exception ignored) {
                if (running) {
                    broadcastState(false);
                    updateStatus("Waiting for " + laptopName + "...");
                }
            } finally {
                activeSseConn = null;
                if (conn != null) conn.disconnect();
            }
            if (!running) break;
            try { Thread.sleep(2500); } catch (InterruptedException e) { break; }
        }
    }

    private void syncLatestClipboard(String curUrl) {
        dlExec.submit(() -> {
            try {
                JSONObject obj = ParallelUploader.getJson(curUrl + "/api/clipboard");
                JSONArray items = obj.optJSONArray("items");
                if (items != null && items.length() > 0) {
                    handleLaptopClip(curUrl, items.getJSONObject(0));
                }
            } catch (Exception ignored) {}
        });
    }

    private void handleEvent(String curUrl, String ev, String data) {
        try {
            if ("inbox".equals(ev)) {
                JSONArray items = new JSONObject(data).optJSONArray("items");
                if (items == null) return;
                SharedPreferences sp = getSharedPreferences("wirelessup", MODE_PRIVATE);
                boolean autoDl = sp.getBoolean("auto_download", true);
                String treeUri = sp.getString("save_tree_uri", "");
                for (int i = 0; i < items.length(); i++) {
                    JSONObject it = items.getJSONObject(i);
                    String id = it.getString("id");
                    if (!seenInboxIds.add(id)) continue;
                    String name = it.getString("name");
                    String url = curUrl + it.getString("url");
                    String batch = it.optString("batch", "");
                    if (autoDl) {
                        dlExec.submit(() -> autoDownloadOne(url, name, treeUri, batch));
                    } else {
                        notifyGeneric("File from PC", name, null, null, null);
                    }
                }
                broadcastState(true);
            } else if ("clipboard".equals(ev)) {
                JSONArray items = new JSONObject(data).optJSONArray("items");
                if (items == null || items.length() == 0) return;
                handleLaptopClip(curUrl, items.getJSONObject(0));
                broadcastState(true);
            } else if ("app_update".equals(ev)) {
                JSONObject obj = new JSONObject(data);
                String tag = obj.optString("tag", "");
                if (!tag.isEmpty()) {
                    notifyGeneric("WirelessUP Update Ready", "Version " + tag + " pushed from PC — tap to open", null, null, null);
                }
            }
        } catch (Exception ignored) {}
    }

    private void handleLaptopClip(String curUrl, JSONObject top) {
        try {
            if (!"laptop".equals(top.optString("source"))) return;
            String id = top.optString("id", "");
            if (id.isEmpty()) return;
            SharedPreferences sp = getSharedPreferences("wirelessup", MODE_PRIVATE);
            String lastApplied = sp.getString("last_applied_clip_id", "");
            if (id.equals(lastApplied) || !seenClipIds.add(id)) return;

            boolean autoRecv = sp.getBoolean("auto_receive_clip", true);
            String kind = top.optString("kind", "text");
            if ("image".equals(kind)) {
                String imgName = top.optString("name", "screenshot.png");
                String rawUrl = top.optString("url", "");
                String imgUrl = curUrl + rawUrl;
                String treeUri = sp.getString("save_tree_uri", "");
                if (autoRecv && !rawUrl.isEmpty()) {
                    dlExec.submit(() -> {
                        try {
                            Uri saved = FileDownloader.download(this, imgUrl, imgName, treeUri, null);
                            if (saved != null) {
                                ClipboardBridge.applyLaptopImage(this, id, saved);
                                notifyGeneric("Clipboard Image from PC", imgName, saved, FileDownloader.guessMime(imgName), null);
                            }
                        } catch (Exception ignored) {}
                    });
                } else {
                    notifyGeneric("Clipboard Image from PC", imgName, null, null, null);
                }
            } else {
                String text = top.optString("text", "");
                if (text.isEmpty()) return;
                if (autoRecv) {
                    ClipboardBridge.applyLaptopText(this, id, text);
                }
                String trimmed = text.trim();
                boolean isSafeHttp = (trimmed.startsWith("http://") || trimmed.startsWith("https://")) && !trimmed.contains(" ");
                if (isSafeHttp && sp.getBoolean("auto_open_url", false)) {
                    if (MainActivity.isForeground() || android.provider.Settings.canDrawOverlays(this)) {
                        try {
                            Intent viewUrl = new Intent(Intent.ACTION_VIEW, Uri.parse(trimmed));
                            viewUrl.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                            startActivity(viewUrl);
                        } catch (Exception ignored) {}
                    }
                }
                String preview = text.length() > 90 ? text.substring(0, 90) + "..." : text;
                notifyGeneric("Clipboard from PC", preview, null, null, text);
            }
        } catch (Exception ignored) {}
    }

    private void autoDownloadOne(String fullUrl, String filename, String treeUri, String batch) {
        int nid = ++notifSeq;
        NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        try {
            Uri saved = FileDownloader.download(this, fullUrl, filename, treeUri, batch, (done, total, mbps) -> {
                int pct = total > 0 ? (int) ((done * 100) / total) : 0;
                Notification n = new Notification.Builder(this, CH_FILES)
                    .setSmallIcon(android.R.drawable.stat_sys_download)
                    .setContentTitle("Downloading " + filename)
                    .setContentText(String.format(Locale.US, "%d%% · %.1f MB/s", pct, mbps))
                    .setProgress(100, pct, total <= 0)
                    .setOngoing(true)
                    .build();
                if (nm != null) nm.notify(nid, n);
            });
            if (nm != null) nm.cancel(nid);
            String mime = FileDownloader.guessMime(filename);
            FileOpener.openAfterDownload(this, saved, mime);
            notifyDownloadedFile(filename, saved, mime, treeUri);
        } catch (Exception e) {
            if (nm != null) nm.cancel(nid);
            notifyGeneric("Download failed", filename + ": " + e.getMessage(), null, null, null);
        }
    }

    private void notifyDownloadedFile(String filename, Uri openUri, String mime, String treeUri) {
        SharedPreferences sp = getSharedPreferences("wirelessup", MODE_PRIVATE);
        String chosenPkg = sp.getString("open_app_pkg", FileOpener.MODE_CHOOSER);
        Intent click = openUri != null
            ? FileOpener.buildFileIntent(this, openUri, mime, chosenPkg)
            : new Intent(this, MainActivity.class);
        PendingIntent pi = PendingIntent.getActivity(
            this, ++notifSeq, click, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT
        );

        Intent folderIntent = FileOpener.buildFolderIntent(this, treeUri, chosenPkg);
        PendingIntent folderPi = PendingIntent.getActivity(
            this, ++notifSeq, folderIntent, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT
        );
        Notification.Action folderAct = new Notification.Action.Builder(
            Icon.createWithResource(this, android.R.drawable.ic_menu_more),
            "Open Folder",
            folderPi
        ).build();

        Notification n = new Notification.Builder(this, CH_FILES_V2)
            .setSmallIcon(android.R.drawable.stat_sys_download_done)
            .setContentTitle("Saved on Phone")
            .setContentText(filename)
            .setContentIntent(pi)
            .addAction(folderAct)
            .setAutoCancel(true)
            .build();
        NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        if (nm != null) nm.notify(++notifSeq, n);
    }

    private void notifyGeneric(String title, String body, Uri openUri, String mime, String copyText) {
        SharedPreferences sp = getSharedPreferences("wirelessup", MODE_PRIVATE);
        String chosenPkg = sp.getString("open_app_pkg", FileOpener.MODE_CHOOSER);
        Intent click = (openUri != null && mime != null)
            ? FileOpener.buildFileIntent(this, openUri, mime, chosenPkg)
            : new Intent(this, MainActivity.class);
        PendingIntent pi = PendingIntent.getActivity(
            this, ++notifSeq, click, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT
        );
        Notification.Builder b = new Notification.Builder(this, CH_FILES)
            .setSmallIcon(android.R.drawable.stat_sys_download_done)
            .setContentTitle(title)
            .setContentText(body)
            .setContentIntent(pi)
            .setAutoCancel(true);

        if (copyText != null && !copyText.isEmpty()) {
            Intent copyIntent = new Intent(this, SyncService.class);
            copyIntent.setAction(ACTION_COPY_CLIP);
            copyIntent.putExtra(EXTRA_CLIP_TEXT, copyText);
            PendingIntent copyPi = PendingIntent.getService(
                this, ++notifSeq, copyIntent, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT
            );
            Notification.Action copyAct = new Notification.Action.Builder(
                Icon.createWithResource(this, android.R.drawable.ic_menu_edit),
                "Copy",
                copyPi
            ).build();
            b.addAction(copyAct);
        }

        NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        if (nm != null) nm.notify(++notifSeq, b.build());
    }

    private Notification buildStatusNotif(String text) {
        Intent open = new Intent(this, MainActivity.class);
        PendingIntent pi = PendingIntent.getActivity(this, 0, open, PendingIntent.FLAG_IMMUTABLE);

        Intent pushClip = new Intent(this, ClipPushActivity.class);
        pushClip.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_NO_ANIMATION);
        PendingIntent pushPi = PendingIntent.getActivity(
            this, 2, pushClip, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT
        );
        Notification.Action pushAct = new Notification.Action.Builder(
            Icon.createWithResource(this, android.R.drawable.ic_menu_send),
            "Send Clipboard",
            pushPi
        ).build();

        return new Notification.Builder(this, CH_STATUS)
            .setSmallIcon(android.R.drawable.stat_sys_upload_done)
            .setContentTitle("WirelessUP")
            .setContentText(text)
            .setContentIntent(pi)
            .addAction(pushAct)
            .setOngoing(true)
            .build();
    }

    private void updateStatus(String text) {
        NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        if (nm != null) nm.notify(1, buildStatusNotif(text));
    }

    private void broadcastState(boolean connected) {
        Intent i = new Intent(ACTION_STATE);
        i.setPackage(getPackageName());
        i.putExtra("connected", connected);
        sendBroadcast(i);
    }

    public static void ensureChannels(Context ctx) {
        if (Build.VERSION.SDK_INT >= 26) {
            NotificationManager nm = (NotificationManager) ctx.getSystemService(NOTIFICATION_SERVICE);
            if (nm == null) return;
            nm.createNotificationChannel(new NotificationChannel(CH_STATUS, "WirelessUP Connection", NotificationManager.IMPORTANCE_LOW));
            nm.createNotificationChannel(new NotificationChannel(CH_FILES, "Clipboard & Progress", NotificationManager.IMPORTANCE_DEFAULT));
            nm.createNotificationChannel(new NotificationChannel(CH_FILES_V2, "Received Files", NotificationManager.IMPORTANCE_HIGH));
        }
    }
}
