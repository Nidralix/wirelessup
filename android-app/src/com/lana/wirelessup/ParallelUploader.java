package com.lana.wirelessup;

import android.content.ContentResolver;
import android.content.Context;
import android.database.Cursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.provider.OpenableColumns;
import org.json.JSONArray;
import org.json.JSONObject;
import java.io.ByteArrayOutputStream;
import java.io.FileInputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.ByteBuffer;
import java.nio.channels.FileChannel;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;

public final class ParallelUploader {
    private static final int CHUNK_SIZE = 8 * 1024 * 1024; // 8 MB
    private static final int CONCURRENCY = 4;
    private static final int MAX_RETRIES = 3;
    private static volatile String deviceToken = "";

    public static void setDeviceToken(String tok) {
        deviceToken = tok != null ? tok.trim() : "";
    }

    public static String getDeviceToken() {
        return deviceToken;
    }

    public static void loadTokenFromPrefs(Context ctx) {
        if (ctx == null) return;
        String t = ctx.getApplicationContext().getSharedPreferences("wirelessup", Context.MODE_PRIVATE).getString("device_token", "");
        setDeviceToken(t);
    }

    private static void applyAuth(HttpURLConnection conn) {
        String tok = deviceToken;
        if (tok != null && !tok.isEmpty()) {
            conn.setRequestProperty("X-Device-Token", tok);
        }
    }

    static final class PairingRequiredException extends IllegalStateException {
        PairingRequiredException() { super("Pairing required"); }
    }

    public interface ProgressCb {
        void onProgress(String filename, long done, long total, double mbps);
    }

    public static String queryFilename(Context ctx, Uri uri) {
        try (Cursor c = ctx.getContentResolver().query(uri, new String[]{OpenableColumns.DISPLAY_NAME}, null, null, null)) {
            if (c != null && c.moveToFirst()) {
                String n = c.getString(0);
                if (n != null && !n.isEmpty()) return n;
            }
        } catch (Exception ignored) {}
        String seg = uri.getLastPathSegment();
        return (seg != null && !seg.isEmpty()) ? seg : "upload.bin";
    }

    public static long querySize(Context ctx, Uri uri) {
        try (Cursor c = ctx.getContentResolver().query(uri, new String[]{OpenableColumns.SIZE}, null, null, null)) {
            if (c != null && c.moveToFirst() && !c.isNull(0)) return c.getLong(0);
        } catch (Exception ignored) {}
        try (ParcelFileDescriptor pfd = ctx.getContentResolver().openFileDescriptor(uri, "r")) {
            if (pfd != null) return pfd.getStatSize();
        } catch (Exception ignored) {}
        return -1;
    }

    public static String uploadUri(Context ctx, String baseUrl, Uri uri, ProgressCb cb) throws Exception {
        loadTokenFromPrefs(ctx);
        String filename = queryFilename(ctx, uri);
        long size = querySize(ctx, uri);
        if (size < 0) throw new IllegalStateException("Tidak dapat membaca ukuran file: " + filename);

        JSONObject req = new JSONObject();
        req.put("path", "");
        req.put("filename", filename);
        req.put("size", size);
        req.put("last_modified", 0);
        req.put("chunk_size", CHUNK_SIZE);

        JSONObject init = postJson(baseUrl + "/api/upload/init", req);
        String uploadId = init.getString("upload_id");
        int chunkSize = init.getInt("chunk_size");
        int totalChunks = init.getInt("total_chunks");
        Set<Integer> received = new HashSet<>();
        JSONArray recArr = init.optJSONArray("received");
        if (recArr != null) {
            for (int i = 0; i < recArr.length(); i++) received.add(recArr.getInt(i));
        }

        List<Integer> pending = new ArrayList<>();
        AtomicLong uploadedBytes = new AtomicLong(0);
        for (int i = 0; i < totalChunks; i++) {
            long start = (long) i * chunkSize;
            long len = Math.min(chunkSize, size - start);
            if (received.contains(i)) {
                uploadedBytes.addAndGet(len);
            } else {
                pending.add(i);
            }
        }

        long startedNs = System.nanoTime();
        AtomicLong newlySent = new AtomicLong(0);
        AtomicInteger cursor = new AtomicInteger(0);
        if (!pending.isEmpty()) {
            int workers = Math.min(CONCURRENCY, pending.size());
            ExecutorService pool = Executors.newFixedThreadPool(workers);
            List<Future<?>> futures = new ArrayList<>();
            ContentResolver cr = ctx.getContentResolver();

            try {
                for (int w = 0; w < workers; w++) {
                    futures.add(pool.submit(() -> {
                        try (ParcelFileDescriptor pfd = cr.openFileDescriptor(uri, "r")) {
                            if (pfd == null) throw new IllegalStateException("Gagal membuka file: " + filename);
                            try (FileInputStream fis = new FileInputStream(pfd.getFileDescriptor())) {
                                FileChannel ch = fis.getChannel();
                                while (true) {
                                    int pos = cursor.getAndIncrement();
                                    if (pos >= pending.size()) break;
                                    int idx = pending.get(pos);
                                    long offset = (long) idx * chunkSize;
                                    int len = (int) Math.min(chunkSize, size - offset);
                                    sendChunk(baseUrl, uploadId, idx, offset, len, ch, filename, size, uploadedBytes, newlySent, startedNs, cb);
                                }
                            }
                        }
                        return null;
                    }));
                }
                for (Future<?> f : futures) f.get();
            } finally {
                pool.shutdownNow();
            }
        }

        JSONObject compReq = new JSONObject();
        compReq.put("upload_id", uploadId);
        JSONObject done = postJson(baseUrl + "/api/upload/complete", compReq);
        if (cb != null) {
            double sec = Math.max(0.05, (System.nanoTime() - startedNs) / 1e9);
            cb.onProgress(filename, size, size, (size / (1024.0 * 1024.0)) / sec);
        }
        return done.optString("saved", filename);
    }

    private static void sendChunk(
        String baseUrl, String uploadId, int idx, long offset, int len,
        FileChannel ch, String filename, long totalSize,
        AtomicLong uploadedBytes, AtomicLong newlySent, long startedNs, ProgressCb cb
    ) throws Exception {
        byte[] data = new byte[len];
        ByteBuffer bb = ByteBuffer.wrap(data);
        long readPos = offset;
        while (bb.hasRemaining()) {
            int r = ch.read(bb, readPos);
            if (r < 0) throw new IllegalStateException("EOF saat membaca chunk " + idx);
            readPos += r;
        }

        String urlStr = baseUrl + "/api/upload/chunk?id=" + URLEncoder.encode(uploadId, "UTF-8")
            + "&index=" + idx + "&offset=" + offset;
        Exception lastErr = null;
        for (int attempt = 1; attempt <= MAX_RETRIES; attempt++) {
            HttpURLConnection conn = null;
            try {
                conn = (HttpURLConnection) new URL(urlStr).openConnection();
                conn.setRequestMethod("PUT");
                conn.setDoOutput(true);
                conn.setFixedLengthStreamingMode(len);
                conn.setConnectTimeout(8000);
                conn.setReadTimeout(30000);
                conn.setRequestProperty("Content-Type", "application/octet-stream");
                applyAuth(conn);
                try (OutputStream out = conn.getOutputStream()) {
                    int off = 0;
                    int step = 256 * 1024;
                    while (off < len) {
                        int n = Math.min(step, len - off);
                        out.write(data, off, n);
                        off += n;
                    }
                    out.flush();
                }
                int code = conn.getResponseCode();
                if (code == 200) {
                    long d = uploadedBytes.addAndGet(len);
                    long ns = newlySent.addAndGet(len);
                    if (cb != null) {
                        double sec = Math.max(0.05, (System.nanoTime() - startedNs) / 1e9);
                        cb.onProgress(filename, d, totalSize, (ns / (1024.0 * 1024.0)) / sec);
                    }
                    return;
                }
                lastErr = new IllegalStateException("Chunk HTTP " + code);
            } catch (Exception e) {
                lastErr = e;
            } finally {
                if (conn != null) conn.disconnect();
            }
            Thread.sleep(attempt * 800L);
        }
        throw lastErr != null ? lastErr : new IllegalStateException("Upload chunk gagal");
    }

    public static JSONObject postJson(String urlStr, JSONObject body) throws Exception {
        HttpURLConnection conn = (HttpURLConnection) new URL(urlStr).openConnection();
        conn.setRequestMethod("POST");
        conn.setDoOutput(true);
        conn.setConnectTimeout(8000);
        conn.setReadTimeout(15000);
        byte[] raw = body.toString().getBytes(StandardCharsets.UTF_8);
        conn.setFixedLengthStreamingMode(raw.length);
        conn.setRequestProperty("Content-Type", "application/json; charset=utf-8");
        applyAuth(conn);
        try (OutputStream out = conn.getOutputStream()) {
            out.write(raw);
        }
        int code = conn.getResponseCode();
        InputStream in = code >= 400 ? conn.getErrorStream() : conn.getInputStream();
        String resp = readAll(in);
        conn.disconnect();
        if (code == 401) throw new PairingRequiredException();
        if (code != 200) throw new IllegalStateException("HTTP " + code + ": " + resp);
        return new JSONObject(resp);
    }

    public static JSONObject postRawImage(String urlStr, byte[] data, String filename, String mime) throws Exception {
        HttpURLConnection conn = (HttpURLConnection) new URL(urlStr).openConnection();
        conn.setRequestMethod("POST");
        conn.setDoOutput(true);
        conn.setConnectTimeout(8000);
        conn.setReadTimeout(20000);
        conn.setFixedLengthStreamingMode(data.length);
        conn.setRequestProperty("Content-Type", mime != null && !mime.isEmpty() ? mime : "image/png");
        conn.setRequestProperty("X-File-Name", URLEncoder.encode(filename != null ? filename : "clip.png", "UTF-8"));
        applyAuth(conn);
        try (OutputStream out = conn.getOutputStream()) {
            out.write(data);
        }
        int code = conn.getResponseCode();
        InputStream in = code >= 400 ? conn.getErrorStream() : conn.getInputStream();
        String resp = readAll(in);
        conn.disconnect();
        if (code == 401) throw new PairingRequiredException();
        if (code != 200) throw new IllegalStateException("HTTP " + code + ": " + resp);
        return new JSONObject(resp);
    }

    public static JSONObject getJson(String urlStr) throws Exception {
        HttpURLConnection conn = (HttpURLConnection) new URL(urlStr).openConnection();
        conn.setConnectTimeout(6000);
        conn.setReadTimeout(12000);
        applyAuth(conn);
        int code = conn.getResponseCode();
        String resp = readAll(code >= 400 ? conn.getErrorStream() : conn.getInputStream());
        conn.disconnect();
        if (code == 401) throw new PairingRequiredException();
        if (code != 200) throw new IllegalStateException("HTTP " + code);
        return new JSONObject(resp);
    }

    private static String readAll(InputStream in) throws Exception {
        if (in == null) return "{}";
        ByteArrayOutputStream bos = new ByteArrayOutputStream();
        byte[] b = new byte[8192];
        int n;
        while ((n = in.read(b)) > 0) bos.write(b, 0, n);
        return bos.toString("UTF-8");
    }
}
