package com.lana.wirelessup;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageInfo;
import android.net.Uri;
import android.os.Build;
import android.os.Environment;
import android.provider.MediaStore;
import android.provider.Settings;
import android.util.Log;
import org.json.JSONArray;
import org.json.JSONObject;
import java.io.BufferedInputStream;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.ConnectException;
import java.net.HttpURLConnection;
import java.net.SocketException;
import java.net.SocketTimeoutException;
import java.net.URL;
import java.net.URLEncoder;
import java.net.UnknownHostException;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import javax.net.ssl.SSLException;

public final class UpdateManager {
    public static final String REPO = "Nidralix/wirelessup";
    public static final String RELEASE_TYPE = "major";
    private static final String TAG = "WirelessUP-Updater";
    private static final String BACKUP_NAME = "wirelessup_settings_backup.json";
    private static final Pattern RELEASE_TYPE_PAT = Pattern.compile("release_type\\s*[:=]\\s*(major|small)\\b", Pattern.CASE_INSENSITIVE);
    private static final Pattern URGENT_PAT = Pattern.compile("urgent\\s*[:=]\\s*(true|1|yes)\\b", Pattern.CASE_INSENSITIVE);
    private static final Pattern SHA256_PAT = Pattern.compile("\\b([a-fA-F0-9]{64})\\b");

    private static volatile String cachedEtag = "";
    private static volatile List<ReleaseInfo> cachedReleases = new ArrayList<>();

    interface ProgressCallback {
        void onProgress(long done, long total);
    }

    static final class ReleaseInfo {
        final String tag;
        final String version;
        final String releaseType;
        final boolean urgent;
        final String publishedAt;
        final String apkUrl;
        final String lanApkUrl;
        final long apkSize;
        final String patchUrl;
        final String lanPatchUrl;
        final String patchSha256;
        final long patchSize;

        ReleaseInfo(
            String tag, String version, String releaseType, boolean urgent,
            String publishedAt, String apkUrl, String lanApkUrl, long apkSize,
            String patchUrl, String lanPatchUrl, String patchSha256, long patchSize
        ) {
            this.tag = tag;
            this.version = version;
            this.releaseType = (releaseType != null && !releaseType.isEmpty()) ? releaseType.toLowerCase(Locale.US) : "small";
            this.urgent = urgent;
            this.publishedAt = publishedAt != null ? publishedAt : "";
            this.apkUrl = apkUrl != null ? apkUrl : "";
            this.lanApkUrl = lanApkUrl != null ? lanApkUrl : "";
            this.apkSize = apkSize;
            this.patchUrl = patchUrl != null ? patchUrl : "";
            this.lanPatchUrl = lanPatchUrl != null ? lanPatchUrl : "";
            this.patchSha256 = patchSha256 != null ? patchSha256 : "";
            this.patchSize = patchSize;
        }

        boolean hasPatch() {
            return !patchUrl.isEmpty() || !lanPatchUrl.isEmpty();
        }
    }

    static final class FetchResult {
        final List<ReleaseInfo> releases;
        final String errorCode;

        FetchResult(List<ReleaseInfo> releases, String errorCode) {
            this.releases = releases != null ? releases : new ArrayList<>();
            this.errorCode = errorCode != null ? errorCode : "";
        }
    }

    public static String currentVersion(Context ctx) {
        try {
            PackageInfo pi = ctx.getPackageManager().getPackageInfo(ctx.getPackageName(), 0);
            return pi.versionName != null ? pi.versionName : "7.0.0";
        } catch (Exception e) {
            return "7.0.0";
        }
    }

    public static String extractReleaseType(String body) {
        if (body == null || body.isEmpty()) return "";
        Matcher m = RELEASE_TYPE_PAT.matcher(body);
        return m.find() ? m.group(1).toLowerCase(Locale.US) : "";
    }

    public static boolean extractUrgent(String body) {
        if (body == null || body.isEmpty()) return false;
        return URGENT_PAT.matcher(body).find();
    }

    public static String extractExpectedSha256(String body, String assetName) {
        if (body == null || body.isEmpty() || assetName == null || assetName.isEmpty()) return "";
        String target = assetName.toLowerCase(Locale.US);
        String[] lines = body.split("\\r?\\n");
        for (String line : lines) {
            if (line.toLowerCase(Locale.US).contains(target)) {
                Matcher m = SHA256_PAT.matcher(line);
                if (m.find()) return m.group(1).toLowerCase(Locale.US);
            }
        }
        return "";
    }

    public static int majorNumber(String ver) {
        int[] p = parseNums(ver);
        return p.length > 0 ? p[0] : 0;
    }

    public static String classifyUpdateType(String currentVer, String targetVer, String body) {
        String explicit = extractReleaseType(body);
        if ("major".equals(explicit) || "small".equals(explicit)) return explicit;
        return majorNumber(targetVer) > majorNumber(currentVer) ? "major" : "small";
    }

    public static String normalizeTag(String ver) {
        if (ver == null) return "";
        String clean = ver.trim().replaceAll("[^A-Za-z0-9._-]", "");
        if (clean.isEmpty()) return "";
        return (clean.startsWith("v") || clean.startsWith("V")) ? clean : ("v" + clean);
    }

    public static String determineTourTrigger(Context ctx, String currentVer, String releaseType) {
        SharedPreferences sp = ctx.getSharedPreferences("wirelessup", Context.MODE_PRIVATE);
        int seenMajor = sp.getInt("last_tour_major_version", 0);
        String seenTag = normalizeTag(sp.getString("last_tour_tag", ""));
        if (seenMajor <= 0) return "onboarding";
        int curMajor = majorNumber(currentVer);
        String curTag = normalizeTag(currentVer);
        if (curMajor > seenMajor) return "major_update";
        if ("major".equalsIgnoreCase(releaseType) && !curTag.isEmpty() && !curTag.equals(seenTag)) {
            return "major_update";
        }
        return "none";
    }

    public static void markTourCompleted(Context ctx, String currentVer) {
        SharedPreferences sp = ctx.getSharedPreferences("wirelessup", Context.MODE_PRIVATE);
        sp.edit()
            .putString("last_seen_version", currentVer)
            .putInt("last_tour_major_version", majorNumber(currentVer))
            .putString("last_tour_tag", normalizeTag(currentVer))
            .apply();
    }

    public static int compareVersions(String a, String b) {
        int[] pa = parseNums(a);
        int[] pb = parseNums(b);
        int n = Math.max(pa.length, pb.length);
        for (int i = 0; i < n; i++) {
            int va = i < pa.length ? pa[i] : 0;
            int vb = i < pb.length ? pb[i] : 0;
            if (va != vb) return Integer.compare(va, vb);
        }
        return 0;
    }

    private static int[] parseNums(String s) {
        if (s == null) return new int[]{0};
        String[] parts = s.replaceAll("[^0-9.]", "").split("\\.");
        int[] out = new int[parts.length];
        for (int i = 0; i < parts.length; i++) {
            try { out[i] = Integer.parseInt(parts[i]); } catch (Exception e) { out[i] = 0; }
        }
        return out;
    }

    public static String classifyException(Throwable e) {
        if (e == null) return "network_error";
        if (e instanceof SSLException) return "ssl_captive";
        if (e instanceof UnknownHostException) return "offline_dns";
        if (e instanceof SocketTimeoutException || e instanceof ConnectException || e instanceof SocketException) {
            return "timeout_reset";
        }
        String msg = String.valueOf(e.getMessage()).toLowerCase(Locale.US);
        if (msg.contains("ssl") || msg.contains("cert") || msg.contains("handshake")) return "ssl_captive";
        if (msg.contains("unable to resolve") || msg.contains("unknownhost") || msg.contains("gai")) return "offline_dns";
        if (msg.contains("timeout") || msg.contains("reset") || msg.contains("refused")) return "timeout_reset";
        return "network_error";
    }

    public static List<ReleaseInfo> fetchReleases(Context ctx, String laptopBaseUrl) {
        return fetchReleasesResult(ctx, laptopBaseUrl).releases;
    }

    public static FetchResult fetchReleasesResult(Context ctx, String laptopBaseUrl) {
        List<ReleaseInfo> list = new ArrayList<>();
        String lanErrCode = "";

        // 1. Try Laptop LAN cache / relay first if connected (works even when Phone has no internet)
        if (laptopBaseUrl != null && !laptopBaseUrl.isEmpty()) {
            try {
                JSONObject st = ParallelUploader.getJson(laptopBaseUrl + "/api/updates");
                JSONArray rels = st.optJSONArray("releases");
                if (rels == null || rels.length() == 0) {
                    st = ParallelUploader.postJson(laptopBaseUrl + "/api/updates/check", new JSONObject());
                    rels = st.optJSONArray("releases");
                }
                lanErrCode = st.optString("last_error_code", "");
                if (rels != null) {
                    for (int i = 0; i < rels.length(); i++) {
                        JSONObject r = rels.optJSONObject(i);
                        if (r == null) continue;
                        JSONObject apk = r.optJSONObject("apk");
                        JSONObject ap = r.optJSONObject("android_patch");
                        if (apk == null && ap == null) continue;
                        String tag = r.optString("tag", "");
                        if (tag.isEmpty()) continue;
                        String encTag = URLEncoder.encode(tag, "UTF-8");
                        String lanApk = apk != null ? (laptopBaseUrl + "/api/updates/apk/" + encTag) : "";
                        String lanPatch = ap != null ? (laptopBaseUrl + "/api/updates/patch/android/" + encTag) : "";
                        String ver = r.optString("version", tag.replaceFirst("^[vV]", ""));
                        String notes = r.optString("notes", "");
                        String relType = r.optString("release_type", "");
                        if (relType.isEmpty()) relType = classifyUpdateType(currentVersion(ctx), ver, notes);
                        boolean urgent = r.optBoolean("urgent", false) || extractUrgent(notes);
                        list.add(new ReleaseInfo(
                            tag, ver, relType, urgent,
                            r.optString("published_at", ""),
                            apk != null ? apk.optString("url", "") : "",
                            lanApk,
                            apk != null ? apk.optLong("size", 0) : 0,
                            ap != null ? ap.optString("url", "") : "",
                            lanPatch,
                            ap != null ? ap.optString("sha256", "") : "",
                            ap != null ? ap.optLong("size", 0) : 0
                        ));
                    }
                }
            } catch (Exception e) {
                Log.w(TAG, "LAN update check failed: " + e.getMessage());
            }
        }

        if (!list.isEmpty()) {
            Collections.sort(list, (a, b) -> compareVersions(b.version, a.version));
            cachedReleases = new ArrayList<>(list);
            return new FetchResult(list, "");
        }

        // 2. Direct GitHub Stable Releases with If-None-Match (ETag -> 304) + 1x retry
        String errCode = "";
        for (int attempt = 0; attempt < 2; attempt++) {
            HttpURLConnection conn = null;
            try {
                conn = (HttpURLConnection) new URL(
                    "https://api.github.com/repos/" + REPO + "/releases?per_page=15"
                ).openConnection();
                conn.setConnectTimeout(7000);
                conn.setReadTimeout(12000);
                conn.setRequestProperty("Accept", "application/vnd.github+json");
                conn.setRequestProperty("User-Agent", "WirelessUP-Android/7.0");
                if (cachedEtag != null && !cachedEtag.isEmpty()) {
                    conn.setRequestProperty("If-None-Match", cachedEtag);
                }
                int code = conn.getResponseCode();
                if (code == 304) {
                    return new FetchResult(new ArrayList<>(cachedReleases), "");
                }
                if (code == 403 || code == 429) {
                    errCode = "rate_limit";
                    break;
                }
                if (code >= 500) {
                    errCode = "timeout_reset";
                    if (attempt == 0) {
                        try { Thread.sleep(1000); } catch (InterruptedException ignored) {}
                        continue;
                    }
                    break;
                }
                if (code == 200) {
                    String newEtag = conn.getHeaderField("ETag");
                    if (newEtag != null && !newEtag.isEmpty()) cachedEtag = newEtag;
                    String raw = readStream(conn.getInputStream());
                    JSONArray arr = new JSONArray(raw);
                    for (int i = 0; i < arr.length(); i++) {
                        JSONObject r = arr.optJSONObject(i);
                        if (r == null || r.optBoolean("draft") || r.optBoolean("prerelease")) continue;
                        String tag = r.optString("tag_name", "");
                        if (tag.isEmpty()) continue;
                        JSONArray assets = r.optJSONArray("assets");
                        if (assets == null) continue;
                        String body = r.optString("body", "");
                        String apkUrl = "";
                        long apkSize = 0;
                        String patchUrl = "";
                        String patchSha = "";
                        long patchSize = 0;
                        for (int j = 0; j < assets.length(); j++) {
                            JSONObject a = assets.optJSONObject(j);
                            if (a == null) continue;
                            String rawName = a.optString("name", "");
                            String name = rawName.toLowerCase(Locale.US);
                            if (name.endsWith(".apk") && apkUrl.isEmpty()) {
                                apkUrl = a.optString("browser_download_url", "");
                                apkSize = a.optLong("size", 0);
                            } else if (name.endsWith(".zip") && name.contains("android-patch") && patchUrl.isEmpty()) {
                                patchUrl = a.optString("browser_download_url", "");
                                patchSize = a.optLong("size", 0);
                                patchSha = extractExpectedSha256(body, rawName);
                            }
                        }
                        if (apkUrl.isEmpty() && patchUrl.isEmpty()) continue;
                        String encTag = URLEncoder.encode(tag, "UTF-8");
                        boolean hasLan = laptopBaseUrl != null && !laptopBaseUrl.isEmpty();
                        String lanApk = (hasLan && !apkUrl.isEmpty()) ? (laptopBaseUrl + "/api/updates/apk/" + encTag) : "";
                        String lanPatch = (hasLan && !patchUrl.isEmpty()) ? (laptopBaseUrl + "/api/updates/patch/android/" + encTag) : "";
                        String ver = tag.replaceFirst("^[vV]", "");
                        String relType = classifyUpdateType(currentVersion(ctx), ver, body);
                        list.add(new ReleaseInfo(
                            tag, ver, relType, extractUrgent(body),
                            r.optString("published_at", ""),
                            apkUrl, lanApk, apkSize,
                            patchUrl, lanPatch, patchSha, patchSize
                        ));
                    }
                    Collections.sort(list, (a, b) -> compareVersions(b.version, a.version));
                    cachedReleases = new ArrayList<>(list);
                    return new FetchResult(list, "");
                }
                errCode = "network_error";
                break;
            } catch (Exception e) {
                Log.w(TAG, "GitHub update check failed: " + e.getMessage());
                errCode = classifyException(e);
                if (attempt == 0 && ("offline_dns".equals(errCode) || "timeout_reset".equals(errCode))) {
                    try { Thread.sleep(1000); } catch (InterruptedException ignored) {}
                    continue;
                }
                break;
            } finally {
                if (conn != null) conn.disconnect();
            }
        }

        if (errCode.isEmpty() && !lanErrCode.isEmpty()) errCode = lanErrCode;
        return new FetchResult(new ArrayList<>(cachedReleases), errCode);
    }

    public static byte[] downloadPatchBytes(Context ctx, ReleaseInfo rel, ProgressCallback cb, int connectTimeoutMs) throws Exception {
        Exception lastErr = null;
        String[] urls = {rel.lanPatchUrl, rel.patchUrl};
        int cto = connectTimeoutMs > 0 ? connectTimeoutMs : 6000;
        for (String url : urls) {
            if (url == null || url.isEmpty()) continue;
            HttpURLConnection conn = null;
            try {
                conn = (HttpURLConnection) new URL(url).openConnection();
                conn.setConnectTimeout(cto);
                conn.setReadTimeout(20000);
                conn.setInstanceFollowRedirects(true);
                conn.setRequestProperty("User-Agent", "WirelessUP-Android/7.0");
                if (conn.getResponseCode() != 200) throw new IllegalStateException("HTTP " + conn.getResponseCode());
                long total = conn.getContentLengthLong();
                if (total <= 0) total = rel.patchSize;
                ByteArrayOutputStream bos = new ByteArrayOutputStream();
                try (InputStream in = new BufferedInputStream(conn.getInputStream(), 32768)) {
                    byte[] buf = new byte[32768];
                    long done = 0;
                    int n;
                    boolean checked = false;
                    while ((n = in.read(buf)) > 0) {
                        if (!checked) {
                            if (n < 4 || buf[0] != 'P' || buf[1] != 'K') {
                                throw new IllegalStateException("Invalid Patch ZIP magic");
                            }
                            checked = true;
                        }
                        bos.write(buf, 0, n);
                        done += n;
                        if (cb != null) cb.onProgress(done, total);
                    }
                }
                return bos.toByteArray();
            } catch (Exception e) {
                lastErr = e;
            } finally {
                if (conn != null) conn.disconnect();
            }
        }
        throw lastErr != null ? lastErr : new IllegalStateException("No Android patch URL available");
    }

    public static File downloadApkToCache(Context ctx, ReleaseInfo rel) throws Exception {
        return downloadApkToCache(ctx, rel, null);
    }

    public static File downloadApkToCache(Context ctx, ReleaseInfo rel, ProgressCallback cb) throws Exception {
        File dir = new File(ctx.getCacheDir(), "updates");
        dir.mkdirs();
        String safeTag = rel.tag.replaceAll("[^A-Za-z0-9._-]", "");
        File out = new File(dir, "WirelessUP-" + safeTag + ".apk");
        File tmp = new File(dir, "WirelessUP-" + safeTag + ".apk.tmp");

        Exception lastErr = null;
        String[] urls = {rel.lanApkUrl, rel.apkUrl};
        for (String url : urls) {
            if (url == null || url.isEmpty()) continue;
            HttpURLConnection conn = null;
            try {
                conn = (HttpURLConnection) new URL(url).openConnection();
                conn.setConnectTimeout(8000);
                conn.setReadTimeout(30000);
                conn.setInstanceFollowRedirects(true);
                conn.setRequestProperty("User-Agent", "WirelessUP-Android/7.0");
                if (conn.getResponseCode() != 200) throw new IllegalStateException("HTTP " + conn.getResponseCode());
                long total = conn.getContentLengthLong();
                if (total <= 0) total = rel.apkSize;
                try (InputStream in = new BufferedInputStream(conn.getInputStream(), 65536);
                     FileOutputStream fos = new FileOutputStream(tmp)) {
                    byte[] buf = new byte[65536];
                    long done = 0;
                    int n;
                    boolean checked = false;
                    while ((n = in.read(buf)) > 0) {
                        if (!checked) {
                            if (n < 4 || buf[0] != 'P' || buf[1] != 'K') {
                                throw new IllegalStateException("Invalid APK magic");
                            }
                            checked = true;
                        }
                        fos.write(buf, 0, n);
                        done += n;
                        if (cb != null) cb.onProgress(done, total);
                    }
                    fos.flush();
                }
                if (out.exists()) out.delete();
                if (!tmp.renameTo(out)) throw new IllegalStateException("Rename failed");
                return out;
            } catch (Exception e) {
                lastErr = e;
                tmp.delete();
            } finally {
                if (conn != null) conn.disconnect();
            }
        }
        throw lastErr != null ? lastErr : new IllegalStateException("No APK URL available");
    }

    public static void triggerInstallOrRollback(Activity act, ReleaseInfo rel, File apkFile, boolean isRollback) {
        if (!isRollback) {
            if (Build.VERSION.SDK_INT >= 26 && !act.getPackageManager().canRequestPackageInstalls()) {
                Intent perm = new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:" + act.getPackageName()));
                act.startActivity(perm);
                ClipboardBridge.toastMain(act, "Enable 'Allow from this source', then tap Update again");
                return;
            }
            Uri contentUri = ApkFileProvider.uriForFile(apkFile.getName());
            Intent install = new Intent(Intent.ACTION_VIEW);
            install.setDataAndType(contentUri, "application/vnd.android.package-archive");
            install.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);
            act.startActivity(install);
            return;
        }

        backupSettingsToDownloads(act);
        copyApkToDownloads(act, apkFile, "WirelessUP-" + rel.tag + ".apk");
        new AlertDialog.Builder(act)
            .setTitle("Rollback to " + rel.tag)
            .setMessage("Settings backed up and WirelessUP-" + rel.tag + ".apk saved to Download/WirelessUP/.\n\nAndroid requires uninstalling the newer version first, then tapping the saved APK in Download/WirelessUP/. Your settings will restore automatically.")
            .setPositiveButton("Uninstall current", (d, w) -> {
                Intent del = new Intent(Intent.ACTION_DELETE, Uri.parse("package:" + act.getPackageName()));
                act.startActivity(del);
            })
            .setNegativeButton("Cancel", null)
            .show();
    }

    public static void backupSettingsToDownloads(Context ctx) {
        try {
            SharedPreferences sp = ctx.getSharedPreferences("wirelessup", Context.MODE_PRIVATE);
            JSONObject obj = new JSONObject();
            obj.put("base_url", sp.getString("base_url", ""));
            obj.put("laptop_name", sp.getString("laptop_name", ""));
            obj.put("lang", sp.getString("lang", "en"));
            obj.put("open_app_pkg", sp.getString("open_app_pkg", FileOpener.MODE_CHOOSER));
            obj.put("auto_download", sp.getBoolean("auto_download", true));
            obj.put("auto_open_received", sp.getBoolean("auto_open_received", true));
            obj.put("auto_push_clip", sp.getBoolean("auto_push_clip", true));
            obj.put("auto_receive_clip", sp.getBoolean("auto_receive_clip", true));
            obj.put("device_token", sp.getString("device_token", ""));
            obj.put("last_tour_major_version", sp.getInt("last_tour_major_version", 0));
            obj.put("last_tour_tag", sp.getString("last_tour_tag", ""));
            byte[] raw = obj.toString(2).getBytes(StandardCharsets.UTF_8);

            if (Build.VERSION.SDK_INT >= 29) {
                ContentResolver cr = ctx.getContentResolver();
                ContentValues cv = new ContentValues();
                cv.put(MediaStore.Downloads.DISPLAY_NAME, BACKUP_NAME);
                cv.put(MediaStore.Downloads.MIME_TYPE, "application/json");
                cv.put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS + "/WirelessUP/");
                Uri uri = cr.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, cv);
                if (uri != null) {
                    try (OutputStream os = cr.openOutputStream(uri, "w")) {
                        if (os != null) os.write(raw);
                    }
                }
            } else {
                File dir = new File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS), "WirelessUP");
                dir.mkdirs();
                try (FileOutputStream fos = new FileOutputStream(new File(dir, BACKUP_NAME))) {
                    fos.write(raw);
                }
            }
        } catch (Exception ignored) {}
    }

    public static void restoreBackupIfNeeded(Context ctx) {
        SharedPreferences sp = ctx.getSharedPreferences("wirelessup", Context.MODE_PRIVATE);
        if (!sp.getString("base_url", "").isEmpty()) return;
        try {
            File f = new File(new File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS), "WirelessUP"), BACKUP_NAME);
            if (!f.isFile()) return;
            String raw = readStream(new FileInputStream(f));
            JSONObject obj = new JSONObject(raw);
            sp.edit()
                .putString("base_url", obj.optString("base_url", ""))
                .putString("laptop_name", obj.optString("laptop_name", ""))
                .putString("lang", obj.optString("lang", "en"))
                .putString("open_app_pkg", obj.optString("open_app_pkg", FileOpener.MODE_CHOOSER))
                .putBoolean("auto_download", obj.optBoolean("auto_download", true))
                .putBoolean("auto_open_received", obj.optBoolean("auto_open_received", true))
                .putBoolean("auto_push_clip", obj.optBoolean("auto_push_clip", true))
                .putBoolean("auto_receive_clip", obj.optBoolean("auto_receive_clip", true))
                .putString("device_token", obj.optString("device_token", ""))
                .putInt("last_tour_major_version", obj.optInt("last_tour_major_version", 0))
                .putString("last_tour_tag", obj.optString("last_tour_tag", ""))
                .apply();
        } catch (Exception ignored) {}
    }

    private static void copyApkToDownloads(Context ctx, File src, String outName) {
        try {
            if (Build.VERSION.SDK_INT >= 29) {
                ContentResolver cr = ctx.getContentResolver();
                ContentValues cv = new ContentValues();
                cv.put(MediaStore.Downloads.DISPLAY_NAME, outName);
                cv.put(MediaStore.Downloads.MIME_TYPE, "application/vnd.android.package-archive");
                cv.put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS + "/WirelessUP/");
                Uri uri = cr.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, cv);
                if (uri != null) {
                    try (InputStream in = new FileInputStream(src); OutputStream out = cr.openOutputStream(uri, "w")) {
                        if (out != null) {
                            byte[] b = new byte[65536];
                            int n;
                            while ((n = in.read(b)) > 0) out.write(b, 0, n);
                        }
                    }
                }
            } else {
                File dir = new File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS), "WirelessUP");
                dir.mkdirs();
                try (InputStream in = new FileInputStream(src); OutputStream out = new FileOutputStream(new File(dir, outName))) {
                    byte[] b = new byte[65536];
                    int n;
                    while ((n = in.read(b)) > 0) out.write(b, 0, n);
                }
            }
        } catch (Exception ignored) {}
    }

    private static String readStream(InputStream in) throws Exception {
        try (InputStream s = in) {
            ByteArrayOutputStream bos = new ByteArrayOutputStream();
            byte[] b = new byte[8192];
            int n;
            while ((n = s.read(b)) > 0) bos.write(b, 0, n);
            return bos.toString("UTF-8");
        }
    }
}
