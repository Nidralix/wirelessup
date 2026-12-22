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
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.util.Log;
import android.view.Gravity;
import android.view.View;
import android.webkit.ConsoleMessage;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;
import android.widget.Toast;
import org.json.JSONArray;
import org.json.JSONObject;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.InputStream;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * Native Java Shell hosting the hot-patchable WebView UI on a secure virtual HTTPS origin
 * (https://appassets.androidplatform.net/) via loadDataWithBaseURL, with zero-wait boot,
 * 5s watchdog auto-rollback / software-layer fallback, delayed silent background patch staging,
 * and a native Skip-enabled manual/urgent progress overlay.
 */
public final class MainActivity extends Activity {
    private static final int REQ_PICK_FILES = 101;
    private static final int REQ_PICK_FOLDER = 102;
    private static final int REQ_NOTIF = 103;
    private static final int REQ_MEDIA = 104;

    private static final String TAG = "WirelessUP-Main";
    private static final String VIRTUAL_HOST = "appassets.androidplatform.net";
    private static final String BASE_ORIGIN = "https://" + VIRTUAL_HOST + "/";
    private static final String START_URL = BASE_ORIGIN + "index.html";
    private static final long WATCHDOG_MS = 5000L;
    private static final long BG_STAGE_DELAY_MS = 2500L;

    private static volatile boolean foreground = false;

    public static boolean isForeground() {
        return foreground;
    }

    private final ExecutorService io = Executors.newCachedThreadPool();
    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private SharedPreferences sp;
    private ClipboardManager clipMgr;
    private WebView webView;
    private FrameLayout loadingOverlay;
    private TextView loadTitleTv, loadSubTv;
    private Button loadRetryBtn;
    private FrameLayout progressOverlay;
    private TextView progTitleTv, progSubTv;
    private ProgressBar progBar;

    private String baseUrl = "";
    private String laptopName = "";
    private String lang = "en";
    private boolean connected = false;
    private boolean pairingDialogOpen = false;
    private volatile boolean uiReadyReceived = false;
    private volatile boolean overlaySkipped = false;
    private volatile boolean activeUploads = false;
    private volatile boolean triedSoftwareLayer = false;
    private volatile String lastWebError = "";
    private List<UpdateManager.ReleaseInfo> lastReleases = Collections.emptyList();

    private final BroadcastReceiver stateRx = new StateReceiver(this);
    private final ClipboardManager.OnPrimaryClipChangedListener clipListener = new ClipChangedBridge(this);
    private final Runnable uiWatchdog = this::onWatchdogTimeout;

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

    static final class AppWebChromeClient extends WebChromeClient {
        private final MainActivity host;
        AppWebChromeClient(MainActivity host) { this.host = host; }

        @Override
        public boolean onConsoleMessage(ConsoleMessage cm) {
            if (cm != null && cm.messageLevel() == ConsoleMessage.MessageLevel.ERROR) {
                String msg = cm.message() + " (line " + cm.lineNumber() + ")";
                Log.e(TAG, "JS Error: " + msg);
                host.recordWebError(msg);
            }
            return super.onConsoleMessage(cm);
        }
    }

    static final class LocalOriginWebViewClient extends WebViewClient {
        private final MainActivity host;
        LocalOriginWebViewClient(MainActivity host) { this.host = host; }

        private WebResourceResponse interceptUri(Uri uri) {
            if (uri == null || !VIRTUAL_HOST.equalsIgnoreCase(uri.getHost())) {
                return null;
            }
            String path = uri.getPath();
            if (path == null || path.isEmpty() || "/".equals(path)) path = "index.html";
            while (path.startsWith("/")) path = path.substring(1);
            if (path.contains("..") || path.contains(":")) {
                return null;
            }
            String mime = guessWebMime(path);
            Map<String, String> headers = new HashMap<>();
            headers.put("Cache-Control", "no-store");
            headers.put("Access-Control-Allow-Origin", "*");
            try {
                File patched = AndroidPatchManager.resolveActiveFile(host, path);
                if (patched != null && patched.isFile()) {
                    return new WebResourceResponse(mime, "UTF-8", 200, "OK", headers, new FileInputStream(patched));
                }
                InputStream assetStream = host.getAssets().open("ui/" + path);
                return new WebResourceResponse(mime, "UTF-8", 200, "OK", headers, assetStream);
            } catch (Exception e) {
                Log.w(TAG, "Asset intercept miss for " + path + ": " + e.getMessage());
                return null;
            }
        }

        @Override
        public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
            WebResourceResponse res = interceptUri(request != null ? request.getUrl() : null);
            return res != null ? res : super.shouldInterceptRequest(view, request);
        }

        @SuppressWarnings("deprecation")
        @Override
        public WebResourceResponse shouldInterceptRequest(WebView view, String url) {
            WebResourceResponse res = interceptUri(url != null ? Uri.parse(url) : null);
            return res != null ? res : super.shouldInterceptRequest(view, url);
        }

        @Override
        public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
            if (request != null && request.isForMainFrame() && error != null) {
                String msg = "WebView error " + error.getErrorCode() + ": " + error.getDescription();
                Log.e(TAG, msg);
                host.recordWebError(msg);
            }
            super.onReceivedError(view, request, error);
        }

        @Override
        public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
            Log.e(TAG, "WebView render process gone — recovering");
            host.recordWebError("WebView renderer restarted");
            host.runOnUiThread(host::recoverWebView);
            return true;
        }

        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            Uri uri = request != null ? request.getUrl() : null;
            if (uri != null && VIRTUAL_HOST.equalsIgnoreCase(uri.getHost())) {
                return false;
            }
            if (uri != null) {
                try {
                    Intent ext = new Intent(Intent.ACTION_VIEW, uri);
                    host.startActivity(ext);
                } catch (Exception ignored) {}
            }
            return true;
        }

        private static String guessWebMime(String p) {
            String low = p.toLowerCase(Locale.US);
            if (low.endsWith(".html")) return "text/html";
            if (low.endsWith(".css")) return "text/css";
            if (low.endsWith(".js")) return "application/javascript";
            if (low.endsWith(".json")) return "application/json";
            if (low.endsWith(".svg")) return "image/svg+xml";
            return "application/octet-stream";
        }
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

        // Zero-Wait Boot (<10ms local disk): promote staged patch + crash-loop guard
        String promoted = AndroidPatchManager.promotePending(this);
        if (promoted.isEmpty()) {
            AndroidPatchManager.PatchState st = AndroidPatchManager.getActiveState(this);
            if (!st.activeTag.isEmpty() && st.pendingVerify) {
                AndroidPatchManager.markBrokenAndFallback(this, st.activeTag, "Previous boot did not call onUiReady");
            }
        }

        buildShellViews();
        loadWebUiWithWatchdog();

        if (!baseUrl.isEmpty()) {
            startSyncService();
        }
    }

    private int dp(int v) { return Math.round(v * getResources().getDisplayMetrics().density); }

    private void buildShellViews() {
        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.parseColor("#0D0F13"));

        try {
            webView = new WebView(this);
            webView.setBackgroundColor(Color.parseColor("#0D0F13"));
            WebSettings ws = webView.getSettings();
            ws.setJavaScriptEnabled(true);
            ws.setDomStorageEnabled(true);
            ws.setAllowFileAccess(false);
            ws.setAllowContentAccess(false);
            ws.setBuiltInZoomControls(false);
            ws.setDisplayZoomControls(false);
            webView.addJavascriptInterface(new AndroidBridge(this), "AndroidBridge");
            webView.setWebViewClient(new LocalOriginWebViewClient(this));
            webView.setWebChromeClient(new AppWebChromeClient(this));
            root.addView(webView, new FrameLayout.LayoutParams(-1, -1));
        } catch (Throwable t) {
            Log.e(TAG, "WebView initialization failed", t);
            lastWebError = "Android System WebView unavailable: " + t.getMessage();
            webView = null;
        }

        // Lightweight Startup / Recovery Layer (hidden immediately on onUiReady(); prevents black-screen trap!)
        loadingOverlay = new FrameLayout(this);
        loadingOverlay.setBackgroundColor(Color.parseColor("#0D0F13"));
        LinearLayout loadBox = new LinearLayout(this);
        loadBox.setOrientation(LinearLayout.VERTICAL);
        loadBox.setGravity(Gravity.CENTER_HORIZONTAL);
        loadBox.setPadding(dp(24), dp(24), dp(24), dp(24));

        loadTitleTv = new TextView(this);
        loadTitleTv.setText("WirelessUP");
        loadTitleTv.setTextColor(Color.parseColor("#F3F4F6"));
        loadTitleTv.setTextSize(17);
        loadTitleTv.setTypeface(null, Typeface.BOLD);
        loadBox.addView(loadTitleTv);

        loadSubTv = new TextView(this);
        loadSubTv.setText("Starting...");
        loadSubTv.setTextColor(Color.parseColor("#8B93A7"));
        loadSubTv.setTextSize(12.5f);
        loadSubTv.setGravity(Gravity.CENTER);
        loadSubTv.setPadding(0, dp(8), 0, dp(14));
        loadBox.addView(loadSubTv);

        loadRetryBtn = new Button(this);
        loadRetryBtn.setText("Retry");
        loadRetryBtn.setAllCaps(false);
        loadRetryBtn.setTextColor(Color.parseColor("#0D0F13"));
        GradientDrawable rBg = new GradientDrawable();
        rBg.setColor(Color.parseColor("#F3F4F6"));
        rBg.setCornerRadius(dp(8));
        loadRetryBtn.setBackground(rBg);
        loadRetryBtn.setPadding(dp(18), dp(8), dp(18), dp(8));
        loadRetryBtn.setVisibility(View.GONE);
        loadRetryBtn.setOnClickListener(v -> recoverWebView());
        loadBox.addView(loadRetryBtn);

        loadingOverlay.addView(loadBox, new FrameLayout.LayoutParams(dp(300), -2, Gravity.CENTER));
        root.addView(loadingOverlay, new FrameLayout.LayoutParams(-1, -1));

        // Native Manual / Urgent Progress Overlay (hidden on normal zero-wait launch!)
        progressOverlay = new FrameLayout(this);
        progressOverlay.setBackgroundColor(0xB806080C);
        progressOverlay.setClickable(true);
        progressOverlay.setVisibility(View.GONE);

        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        GradientDrawable cardBg = new GradientDrawable();
        cardBg.setColor(Color.parseColor("#14171F"));
        cardBg.setStroke(dp(1), Color.parseColor("#272D3C"));
        cardBg.setCornerRadius(dp(12));
        card.setBackground(cardBg);
        card.setPadding(dp(18), dp(16), dp(18), dp(16));

        progTitleTv = new TextView(this);
        progTitleTv.setText("Updating WirelessUP...");
        progTitleTv.setTextColor(Color.parseColor("#F3F4F6"));
        progTitleTv.setTextSize(14);
        progTitleTv.setTypeface(null, Typeface.BOLD);
        card.addView(progTitleTv);

        progSubTv = new TextView(this);
        progSubTv.setText("0%");
        progSubTv.setTextColor(Color.parseColor("#8B93A7"));
        progSubTv.setTextSize(12);
        progSubTv.setPadding(0, dp(4), 0, dp(10));
        card.addView(progSubTv);

        progBar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progBar.setMax(100);
        progBar.setProgress(8);
        card.addView(progBar, new LinearLayout.LayoutParams(-1, dp(8)));

        Button skipBtn = new Button(this);
        skipBtn.setText("Open Now / Skip");
        skipBtn.setAllCaps(false);
        skipBtn.setTextSize(12.5f);
        skipBtn.setTextColor(Color.parseColor("#F3F4F6"));
        GradientDrawable btnBg = new GradientDrawable();
        btnBg.setColor(Color.parseColor("#1F2430"));
        btnBg.setCornerRadius(dp(8));
        skipBtn.setBackground(btnBg);
        skipBtn.setPadding(dp(14), dp(8), dp(14), dp(8));
        LinearLayout.LayoutParams slp = new LinearLayout.LayoutParams(-2, -2);
        slp.gravity = Gravity.END;
        slp.topMargin = dp(12);
        skipBtn.setLayoutParams(slp);
        skipBtn.setOnClickListener(v -> {
            overlaySkipped = true;
            progressOverlay.setVisibility(View.GONE);
            toast("Downloading in background");
        });
        card.addView(skipBtn);

        FrameLayout.LayoutParams clp = new FrameLayout.LayoutParams(dp(310), -2, Gravity.CENTER);
        progressOverlay.addView(card, clp);
        root.addView(progressOverlay, new FrameLayout.LayoutParams(-1, -1));

        setContentView(root);
    }

    void recordWebError(String msg) {
        if (msg != null && !msg.isEmpty()) lastWebError = msg;
    }

    private String readActiveIndexHtml() throws Exception {
        InputStream in = null;
        try {
            File patched = AndroidPatchManager.resolveActiveFile(this, "index.html");
            if (patched != null && patched.isFile()) {
                in = new FileInputStream(patched);
            } else {
                in = getAssets().open("ui/index.html");
            }
            ByteArrayOutputStream bos = new ByteArrayOutputStream(65536);
            byte[] buf = new byte[16384];
            int n;
            while ((n = in.read(buf)) > 0) bos.write(buf, 0, n);
            return bos.toString("UTF-8");
        } finally {
            if (in != null) try { in.close(); } catch (Exception ignored) {}
        }
    }

    private void showStartupError(String detail) {
        if (loadingOverlay == null) return;
        loadTitleTv.setText("Unable to load UI");
        loadSubTv.setText(detail != null && !detail.isEmpty() ? detail : "Please update Android System WebView or tap Retry.");
        loadRetryBtn.setVisibility(View.VISIBLE);
        loadingOverlay.setVisibility(View.VISIBLE);
    }

    private void recoverWebView() {
        if (isFinishing()) return;
        if (webView == null) {
            buildShellViews();
        } else {
            triedSoftwareLayer = true;
            webView.setLayerType(View.LAYER_TYPE_SOFTWARE, null);
        }
        loadWebUiWithWatchdog();
    }

    private void loadWebUiWithWatchdog() {
        uiReadyReceived = false;
        mainHandler.removeCallbacks(uiWatchdog);
        if (webView == null) {
            showStartupError(lastWebError);
            return;
        }
        if (loadingOverlay != null) {
            loadTitleTv.setText("WirelessUP");
            loadSubTv.setText("Starting...");
            loadRetryBtn.setVisibility(View.GONE);
            loadingOverlay.setVisibility(View.VISIBLE);
        }
        mainHandler.postDelayed(uiWatchdog, WATCHDOG_MS);
        try {
            String html = readActiveIndexHtml();
            // Load self-contained HTML directly from memory under secure virtual HTTPS origin:
            // zero DNS/mDNS lookup, zero network hang, zero file:// exposure, instant <20ms render!
            webView.loadDataWithBaseURL(BASE_ORIGIN, html, "text/html", "UTF-8", START_URL);
        } catch (Exception e) {
            Log.e(TAG, "Failed to read UI bundle", e);
            recordWebError("Failed to read UI asset: " + e.getMessage());
            AndroidPatchManager.PatchState st = AndroidPatchManager.getActiveState(this);
            if (!st.activeTag.isEmpty()) {
                AndroidPatchManager.markBrokenAndFallback(this, st.activeTag, "Asset read failure: " + e.getMessage());
                loadWebUiWithWatchdog();
            } else {
                showStartupError(lastWebError);
            }
        }
    }

    private void onWatchdogTimeout() {
        if (uiReadyReceived || isFinishing()) return;
        AndroidPatchManager.PatchState st = AndroidPatchManager.getActiveState(this);
        if (!st.activeTag.isEmpty()) {
            AndroidPatchManager.markBrokenAndFallback(this, st.activeTag, "5s onUiReady watchdog timeout");
            toast("Update rollback applied automatically");
            loadWebUiWithWatchdog();
            return;
        }
        if (!triedSoftwareLayer && webView != null) {
            triedSoftwareLayer = true;
            Log.w(TAG, "WebView UI timeout — retrying with software rendering layer");
            webView.setLayerType(View.LAYER_TYPE_SOFTWARE, null);
            loadWebUiWithWatchdog();
            return;
        }
        showStartupError(lastWebError.isEmpty()
            ? "WebView did not respond in 5s. Tap Retry or update Android System WebView."
            : lastWebError);
    }

    void handleUiReady() {
        if (uiReadyReceived) return;
        uiReadyReceived = true;
        mainHandler.removeCallbacks(uiWatchdog);
        if (loadingOverlay != null) loadingOverlay.setVisibility(View.GONE);
        AndroidPatchManager.confirmBootHealthy(this);
        pushStateToWeb();
        scanLaptops();
        if (!baseUrl.isEmpty()) refreshAll();
        // Zero-wait startup: defer background update check & silent patch staging by 2.5s
        mainHandler.postDelayed(() -> checkUpdatesAsync(true, true), BG_STAGE_DELAY_MS);
    }

    @Override
    public void onBackPressed() {
        if (progressOverlay != null && progressOverlay.getVisibility() == View.VISIBLE) {
            overlaySkipped = true;
            progressOverlay.setVisibility(View.GONE);
            return;
        }
        if (webView != null) {
            webView.evaluateJavascript("window.__wupHandleBack ? window.__wupHandleBack() : false", res -> {
                if (!"true".equals(res)) {
                    super.onBackPressed();
                }
            });
            return;
        }
        super.onBackPressed();
    }

    @Override
    protected void onResume() {
        super.onResume();
        foreground = true;
        IntentFilter f = new IntentFilter(SyncService.ACTION_STATE);
        if (Build.VERSION.SDK_INT >= 33) registerReceiver(stateRx, f, RECEIVER_NOT_EXPORTED);
        else registerReceiver(stateRx, f);
        if (clipMgr != null) clipMgr.addPrimaryClipChangedListener(clipListener);
        pushStateToWeb();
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
        mainHandler.removeCallbacksAndMessages(null);
        io.shutdownNow();
        if (webView != null) webView.destroy();
        super.onDestroy();
    }

    private void evalPush(String eventName, String jsonLiteral) {
        if (webView == null || !uiReadyReceived) return;
        String js = "window.__wupPush && window.__wupPush(" + JSONObject.quote(eventName) + "," + jsonLiteral + ");";
        runOnUiThread(() -> {
            if (webView != null) webView.evaluateJavascript(js, null);
        });
    }

    JSONObject buildStateJson() {
        JSONObject j = new JSONObject();
        try {
            String effVer = AndroidPatchManager.effectiveVersion(this);
            String effRt = AndroidPatchManager.effectiveReleaseType(this);
            AndroidPatchManager.PatchState pst = AndroidPatchManager.getActiveState(this);
            String openPkg = sp.getString("open_app_pkg", FileOpener.MODE_CHOOSER);
            String treeUri = sp.getString("save_tree_uri", "");

            j.put("version", effVer);
            j.put("release_type", effRt);
            j.put("auto_tour", UpdateManager.determineTourTrigger(this, effVer, effRt));
            j.put("active_patch_tag", pst.activeTag);
            j.put("staged_patch_tag", AndroidPatchManager.getPendingTag(this));
            j.put("base_url", baseUrl);
            j.put("laptop_name", laptopName);
            j.put("connected", connected);
            j.put("lang", lang);
            j.put("auto_download", sp.getBoolean("auto_download", true));
            j.put("auto_push_clip", sp.getBoolean("auto_push_clip", true));
            j.put("auto_receive_clip", sp.getBoolean("auto_receive_clip", true));
            j.put("auto_beam_screenshot", sp.getBoolean("auto_beam_screenshot", false));
            j.put("auto_open_url", sp.getBoolean("auto_open_url", false));
            j.put("mirror_notifs", sp.getBoolean("mirror_notifs", false));
            j.put("auto_open_received", sp.getBoolean("auto_open_received", true));
            j.put("open_app_label", "Open with: " + FileOpener.resolveLabel(this, openPkg));
            j.put("folder_label", treeUri.isEmpty() ? "Save to: Download/WirelessUP" : "Save to: Custom folder");
            j.put("overlay_allowed", Settings.canDrawOverlays(this));
        } catch (Exception ignored) {}
        return j;
    }

    private void pushStateToWeb() {
        evalPush("state", buildStateJson().toString());
    }

    void onSyncState(boolean ok) {
        connected = !baseUrl.isEmpty() && ok;
        pushStateToWeb();
        if (connected) refreshAll();
    }

    void setLanguage(String newLang) {
        if (newLang == null || newLang.isEmpty()) return;
        lang = newLang;
        sp.edit().putString("lang", lang).apply();
        pushStateToWeb();
    }

    void setPrefBool(String key, boolean val) {
        if (key == null || key.isEmpty()) return;
        sp.edit().putBoolean(key, val).apply();
        if ("auto_push_clip".equals(key) && val) maybeAutoPushPhoneClipboard();
        if ("auto_beam_screenshot".equals(key) && val) ensureMediaPermission();
        pushStateToWeb();
    }

    void markTourComplete() {
        UpdateManager.markTourCompleted(this, AndroidPatchManager.effectiveVersion(this));
    }

    void scanLaptops() {
        io.execute(() -> {
            List<DiscoveryClient.Peer> peers = DiscoveryClient.scan(this, 1800);
            JSONArray arr = new JSONArray();
            for (DiscoveryClient.Peer p : peers) {
                try {
                    JSONObject o = new JSONObject();
                    o.put("name", p.name);
                    o.put("ip", p.ip);
                    o.put("port", p.port);
                    o.put("url", p.baseUrl());
                    arr.put(o);
                } catch (Exception ignored) {}
            }
            evalPush("peers", arr.toString());
        });
    }

    void connectManual(String raw) {
        if (raw == null) return;
        String clean = raw.trim();
        if (clean.isEmpty()) return;
        if (!clean.startsWith("http://") && !clean.startsWith("https://")) clean = "http://" + clean;
        if (!clean.substring(clean.indexOf("://") + 3).contains(":")) clean = clean + ":8080";
        connectTo(clean, clean.replace("http://", "").replace("https://", ""));
    }

    void connectTo(String url, String name) {
        baseUrl = url != null ? url : "";
        laptopName = name != null ? name : "";
        connected = false;
        sp.edit().putString("base_url", baseUrl).putString("laptop_name", laptopName).apply();
        pushStateToWeb();
        startSyncService();
        refreshAll();
    }

    void disconnectLaptop() {
        baseUrl = "";
        laptopName = "";
        connected = false;
        sp.edit().remove("base_url").remove("laptop_name").apply();
        Intent svc = new Intent(this, SyncService.class);
        svc.setAction(SyncService.ACTION_STOP);
        startService(svc);
        pushStateToWeb();
        evalPush("data", "{\"inbox\":[],\"files\":[],\"clips\":[]}");
    }

    private void startSyncService() {
        Intent svc = new Intent(this, SyncService.class);
        svc.setAction(SyncService.ACTION_START);
        if (Build.VERSION.SDK_INT >= 26) startForegroundService(svc);
        else startService(svc);
    }

    void refreshAll() {
        if (baseUrl.isEmpty()) return;
        String target = baseUrl;
        io.execute(() -> {
            try {
                JSONObject inbox = ParallelUploader.getJson(target + "/api/inbox");
                JSONObject clips = ParallelUploader.getJson(target + "/api/clipboard");
                JSONObject list = ParallelUploader.getJson(target + "/api/list?scope=share&path=");
                JSONArray clipArr = clips.optJSONArray("items");
                maybeApplyTopLaptopClip(clipArr);

                JSONObject merged = new JSONObject();
                merged.put("inbox", inbox.optJSONArray("items") != null ? inbox.optJSONArray("items") : new JSONArray());
                merged.put("clips", clipArr != null ? clipArr : new JSONArray());
                merged.put("files", list.optJSONArray("files") != null ? list.optJSONArray("files") : new JSONArray());

                runOnUiThread(() -> {
                    if (!target.equals(baseUrl)) return;
                    connected = true;
                    pushStateToWeb();
                    evalPush("data", merged.toString());
                });
            } catch (ParallelUploader.PairingRequiredException pe) {
                runOnUiThread(() -> startPhonePairingFlow(target));
            } catch (Exception ignored) {}
        });
    }

    private void maybeApplyTopLaptopClip(JSONArray items) {
        if (items == null || items.length() == 0 || !sp.getBoolean("auto_receive_clip", true)) return;
        JSONObject top = items.optJSONObject(0);
        if (top != null && "laptop".equals(top.optString("source")) && "text".equals(top.optString("kind", "text"))) {
            String cid = top.optString("id", "");
            if (!cid.isEmpty() && !cid.equals(sp.getString("last_applied_clip_id", ""))) {
                String txt = top.optString("text", "");
                if (!txt.isEmpty()) ClipboardBridge.applyLaptopText(this, cid, txt);
            }
        }
    }

    void launchFilePicker() {
        if (baseUrl.isEmpty()) { toast("Connect to a PC first"); return; }
        Intent pick = new Intent(Intent.ACTION_OPEN_DOCUMENT);
        pick.addCategory(Intent.CATEGORY_OPENABLE);
        pick.setType("*/*");
        pick.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
        startActivityForResult(pick, REQ_PICK_FILES);
    }

    void launchFolderPicker() {
        Intent tree = new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE);
        tree.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_WRITE_URI_PERMISSION | Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION);
        startActivityForResult(tree, REQ_PICK_FOLDER);
    }

    void openOverlaySettings() {
        try {
            startActivity(new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:" + getPackageName())));
        } catch (Exception ignored) {}
    }

    void openNotifSettings() {
        try { startActivity(new Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS)); } catch (Exception ignored) {}
    }

    void showOpenAppPicker() {
        List<FileOpener.AppOption> opts = FileOpener.listCandidateApps(this);
        String[] labels = new String[opts.size()];
        for (int i = 0; i < opts.size(); i++) labels[i] = opts.get(i).label;
        new AlertDialog.Builder(this)
            .setTitle("Open received files with")
            .setItems(labels, (dlg, which) -> {
                if (which >= 0 && which < opts.size()) {
                    sp.edit().putString("open_app_pkg", opts.get(which).pkg).apply();
                    pushStateToWeb();
                }
            })
            .show();
    }

    void maybeAutoPushPhoneClipboard() {
        if (!sp.getBoolean("auto_push_clip", true) || baseUrl.isEmpty()) return;
        pushPhoneClipboardNow(true);
    }

    void pushPhoneClipboardNow(boolean silent) {
        ClipboardBridge.pushCurrentClipboard(this, silent, this::refreshAll);
    }

    void sendClip(String txt) {
        if (txt == null || txt.trim().isEmpty() || baseUrl.isEmpty()) return;
        String target = baseUrl;
        io.execute(() -> {
            try {
                JSONObject b = new JSONObject();
                b.put("text", txt.trim());
                ParallelUploader.postJson(target + "/api/clipboard", b);
                runOnUiThread(this::refreshAll);
            } catch (Exception e) {
                runOnUiThread(() -> toast("Failed to send clipboard"));
            }
        });
    }

    void copyPlainText(String txt) {
        if (clipMgr != null && txt != null) {
            clipMgr.setPrimaryClip(ClipData.newPlainText("WirelessUP", txt));
            toast("Copied");
        }
    }

    void sendRemoteAction(String action) {
        if (baseUrl.isEmpty()) { toast("Connect to a PC first"); return; }
        String target = baseUrl;
        io.execute(() -> {
            try {
                JSONObject j = new JSONObject();
                j.put("action", action);
                ParallelUploader.postJson(target + "/api/remote", j);
            } catch (ParallelUploader.PairingRequiredException pe) {
                runOnUiThread(() -> startPhonePairingFlow(target));
            } catch (Exception e) {
                runOnUiThread(() -> toast("Remote command failed"));
            }
        });
    }

    void downloadNow(String dlUrl, String name) {
        String tree = sp.getString("save_tree_uri", "");
        io.execute(() -> {
            try {
                Uri saved = FileDownloader.download(this, dlUrl, name, tree, null);
                runOnUiThread(() -> {
                    toast("Saved: " + name);
                    FileOpener.openAfterDownload(this, saved, FileDownloader.guessMime(name));
                });
            } catch (Exception e) {
                runOnUiThread(() -> toast("Download failed: " + e.getMessage()));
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

    void checkUpdatesAsync(boolean silent, boolean autoStageSmall) {
        String target = baseUrl;
        io.execute(() -> {
            UpdateManager.FetchResult res = UpdateManager.fetchReleasesResult(this, target);
            lastReleases = res.releases;
            String curVer = AndroidPatchManager.effectiveVersion(this);
            String skipped = sp.getString("skipped_version", "");

            if (autoStageSmall && !res.releases.isEmpty()) {
                stageLatestSmallIfEligible(res.releases, curVer, skipped);
            }
            pushUpdatesToWeb(res, silent);
        });
    }

    private void stageLatestSmallIfEligible(List<UpdateManager.ReleaseInfo> rels, String curVer, String skipped) {
        for (UpdateManager.ReleaseInfo r : rels) {
            if (UpdateManager.compareVersions(r.version, curVer) <= 0) break;
            if (r.tag.equals(skipped) || AndroidPatchManager.isBroken(this, r.tag)) continue;
            if (!"small".equalsIgnoreCase(r.releaseType)) continue;
            if (UpdateManager.majorNumber(r.version) != AndroidPatchManager.SHELL_MAJOR) continue;
            if (!r.hasPatch()) continue;
            if (r.tag.equals(AndroidPatchManager.getPendingTag(this))) break;

            boolean showUrgentOverlay = r.urgent;
            if (showUrgentOverlay) {
                runOnUiThread(() -> showNativeProgress("Urgent patch " + r.tag + "...", 0, r.patchSize));
            }
            try {
                byte[] zipBytes = UpdateManager.downloadPatchBytes(
                    this,
                    r,
                    (done, total) -> {
                        if (showUrgentOverlay && !overlaySkipped) {
                            runOnUiThread(() -> showNativeProgress("Urgent patch " + r.tag + "...", done, total));
                        }
                    },
                    showUrgentOverlay ? 1500 : 6000
                );
                AndroidPatchManager.stagePatchBytes(this, r.tag, zipBytes, r.patchSha256);
                runOnUiThread(() -> {
                    hideNativeProgress();
                    pushStateToWeb();
                });
            } catch (Exception ignored) {
                runOnUiThread(this::hideNativeProgress);
            }
            break;
        }
    }

    private void pushUpdatesToWeb(UpdateManager.FetchResult res, boolean silent) {
        String curVer = AndroidPatchManager.effectiveVersion(this);
        List<String> cachedPatches = AndroidPatchManager.listInstalledTags(this);
        JSONObject payload = new JSONObject();
        JSONArray arr = new JSONArray();
        try {
            for (UpdateManager.ReleaseInfo r : res.releases) {
                JSONObject o = new JSONObject();
                boolean canHotPatch = "small".equalsIgnoreCase(r.releaseType)
                    && UpdateManager.majorNumber(r.version) == AndroidPatchManager.SHELL_MAJOR
                    && (r.hasPatch() || cachedPatches.contains(r.tag))
                    && !AndroidPatchManager.isBroken(this, r.tag);
                o.put("tag", r.tag);
                o.put("version", r.version);
                o.put("release_type", r.releaseType);
                o.put("published_at", r.publishedAt);
                o.put("cmp", UpdateManager.compareVersions(r.version, curVer));
                o.put("can_hot_patch", canHotPatch);
                arr.put(o);
            }
            payload.put("releases", arr);
            payload.put("error_code", res.errorCode);
            payload.put("silent", silent);
            payload.put("staged_patch_tag", AndroidPatchManager.getPendingTag(this));
        } catch (Exception ignored) {}
        evalPush("updates", payload.toString());
    }

    void stayOnVersion(String tag) {
        sp.edit().putString("skipped_version", UpdateManager.normalizeTag(tag)).apply();
        toast("Staying on v" + AndroidPatchManager.effectiveVersion(this));
        pushStateToWeb();
    }

    void applyStagedPatchNow() {
        if (activeUploads || pairingDialogOpen) {
            toast("Transfer active — update will apply on next launch");
            return;
        }
        String promoted = AndroidPatchManager.promotePending(this);
        if (promoted.isEmpty()) {
            toast("No staged update ready");
            return;
        }
        loadWebUiWithWatchdog();
    }

    void applyVersionByTag(String tag, boolean isRollback) {
        String norm = UpdateManager.normalizeTag(tag);
        UpdateManager.ReleaseInfo found = null;
        for (UpdateManager.ReleaseInfo r : lastReleases) {
            if (r.tag.equals(norm)) { found = r; break; }
        }
        if (found == null) {
            toast("Release not found — tap Check Updates");
            return;
        }
        final UpdateManager.ReleaseInfo rel = found;
        boolean canHotPatch = "small".equalsIgnoreCase(rel.releaseType)
            && UpdateManager.majorNumber(rel.version) == AndroidPatchManager.SHELL_MAJOR
            && (rel.hasPatch() || AndroidPatchManager.listInstalledTags(this).contains(rel.tag))
            && !AndroidPatchManager.isBroken(this, rel.tag);

        overlaySkipped = false;
        showNativeProgress((isRollback ? "Rolling back to " : "Updating to ") + rel.tag + "...", 0, canHotPatch ? rel.patchSize : rel.apkSize);

        io.execute(() -> {
            try {
                if (canHotPatch) {
                    if (!AndroidPatchManager.listInstalledTags(this).contains(rel.tag)) {
                        byte[] raw = UpdateManager.downloadPatchBytes(
                            this, rel,
                            (d, tot) -> { if (!overlaySkipped) runOnUiThread(() -> showNativeProgress("Downloading patch " + rel.tag + "...", d, tot)); },
                            5000
                        );
                        AndroidPatchManager.stagePatchBytes(this, rel.tag, raw, rel.patchSha256);
                    }
                    runOnUiThread(() -> {
                        hideNativeProgress();
                        if (overlaySkipped) {
                            pushStateToWeb();
                        } else if (AndroidPatchManager.switchActivePatch(this, rel.tag)) {
                            loadWebUiWithWatchdog();
                        }
                    });
                } else {
                    File apk = UpdateManager.downloadApkToCache(
                        this, rel,
                        (d, tot) -> { if (!overlaySkipped) runOnUiThread(() -> showNativeProgress("Downloading APK " + rel.tag + "...", d, tot)); }
                    );
                    runOnUiThread(() -> {
                        hideNativeProgress();
                        UpdateManager.triggerInstallOrRollback(this, rel, apk, isRollback);
                    });
                }
            } catch (Exception e) {
                runOnUiThread(() -> {
                    hideNativeProgress();
                    toast("Update failed: " + e.getMessage());
                });
            }
        });
    }

    private void showNativeProgress(String title, long done, long total) {
        if (progressOverlay == null) return;
        progTitleTv.setText(title);
        if (total > 0) {
            int pct = (int) Math.max(0, Math.min(100, (done * 100L) / total));
            progBar.setIndeterminate(false);
            progBar.setProgress(pct);
            progSubTv.setText(String.format(Locale.US, "%d%%  (%d / %d KB)", pct, done / 1024L, total / 1024L));
        } else {
            progBar.setIndeterminate(true);
            progSubTv.setText((done / 1024L) + " KB");
        }
        progressOverlay.setVisibility(View.VISIBLE);
    }

    private void hideNativeProgress() {
        if (progressOverlay != null) progressOverlay.setVisibility(View.GONE);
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
            pushStateToWeb();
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
            activeUploads = true;
            io.execute(() -> {
                try {
                    for (Uri u : uris) {
                        try {
                            String saved = ParallelUploader.uploadUri(this, target, u, (name, done, total, mbps) -> {
                                int pct = total > 0 ? (int) ((done * 100) / total) : 100;
                                evalPush("upload", JSONObject.quote(String.format(Locale.US, "%s · %d%% · %.1f MB/s", name, pct, mbps)));
                            });
                            evalPush("upload", JSONObject.quote("Done · " + saved));
                        } catch (Exception e) {
                            evalPush("upload", JSONObject.quote("Failed · " + e.getMessage()));
                        }
                    }
                } finally {
                    activeUploads = false;
                }
            });
        }
    }

    void toast(String msg) {
        Toast.makeText(this, msg, Toast.LENGTH_SHORT).show();
    }
}
