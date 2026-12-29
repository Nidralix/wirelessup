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
    private static final int STREAM_BUF = 256 * 1024;      // 256 KB reusable per-worker streaming buffer
    private static final long HIGH_WORKER_BYTES = 64L * 1024L * 1024L;
    private static final int MAX_RETRIES = 3;
    private static volatile String deviceToken = "";

    private static int chooseChunkSize(long fileSize) {
        if (fileSize < 32L * 1024L * 1024L) return 2 * 1024 * 1024;
        if (fileSize < 128L * 1024L * 1024L) return 4 * 1024 * 1024;
        return 8 * 1024 * 1024;
    }

    private static int chooseWorkers(long fileSize, int pendingCount) {
        int desired = fileSize >= HIGH_WORKER_BYTES ? 6 : 4;
        return Math.max(1, Math.min(desired, pendingCount));
    }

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

        try (TransferLocks ignored = TransferLocks.acquire(ctx, "Upload")) {
            JSONObject req = new JSONObject();
            req.put("path", "");
            req.put("filename", filename);
            req.put("size", size);
            req.put("last_modified", 0);
            req.put("chunk_size", chooseChunkSize(size));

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
            AtomicLong lastEmitMs = new AtomicLong(0);
            AtomicInteger cursor = new AtomicInteger(0);
            if (!pending.isEmpty()) {
                int workers = chooseWorkers(size, pending.size());
                ExecutorService pool = Executors.newFixedThreadPool(workers);
                List<Future<?>> futures = new ArrayList<>();
                ContentResolver cr = ctx.getContentResolver();

                try {
                    for (int w = 0; w < workers; w++) {
                        futures.add(pool.submit(() -> {
                            // Single 256 KB reusable buffer per worker: zero 8 MB heap churn & pipelined disk->socket I/O
                            byte[] ioBuf = new byte[STREAM_BUF];
                            byte[] drainBuf = new byte[4096];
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
                                        sendChunk(
                                            baseUrl, uploadId, idx, offset, len, ch, ioBuf, drainBuf,
                                            filename, size, uploadedBytes, newlySent, lastEmitMs, startedNs, cb
                                        );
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
    }

    private static void sendChunk(
        String baseUrl, String uploadId, int idx, long offset, int len,
        FileChannel ch, byte[] ioBuf, byte[] drainBuf, String filename, long totalSize,
        AtomicLong uploadedBytes, AtomicLong newlySent, AtomicLong lastEmitMs,
        long startedNs, ProgressCb cb
    ) throws Exception {
        String urlStr = baseUrl + "/api/upload/chunk?id=" + URLEncoder.encode(uploadId, "UTF-8")
            + "&index=" + idx + "&offset=" + offset;
        Exception lastErr = null;
        for (int attempt = 1; attempt <= MAX_RETRIES; attempt++) {
            HttpURLConnection conn = null;
            long attemptSent = 0;
            boolean keepAliveOk = false;
            try {
                conn = (HttpURLConnection) new URL(urlStr).openConnection();
                conn.setRequestMethod("PUT");
                conn.setDoOutput(true);
                conn.setFixedLengthStreamingMode(len);
                conn.setConnectTimeout(8000);
                conn.setReadTimeout(30000);
                conn.setRequestProperty("Connection", "keep-alive");
                conn.setRequestProperty("Content-Type", "application/octet-stream");
                applyAuth(conn);

                long readPos = offset;
                int remaining = len;
                try (OutputStream out = conn.getOutputStream()) {
                    while (remaining > 0) {
                        int want = Math.min(ioBuf.length, remaining);
                        ByteBuffer bb = ByteBuffer.wrap(ioBuf, 0, want);
                        int r = ch.read(bb, readPos);
                        if (r <= 0) throw new IllegalStateException("EOF saat membaca chunk " + idx);
                        out.write(ioBuf, 0, r);
                        readPos += r;
                        remaining -= r;
                        attemptSent += r;
                        long curDone = uploadedBytes.addAndGet(r);
                        long curNew = newlySent.addAndGet(r);
                        if (cb != null) {
                            long now = System.currentTimeMillis();
                            long prev = lastEmitMs.get();
                            if (now - prev >= 200L && lastEmitMs.compareAndSet(prev, now)) {
                                double sec = Math.max(0.05, (System.nanoTime() - startedNs) / 1e9);
                                cb.onProgress(filename, Math.min(totalSize, curDone), totalSize, (curNew / (1024.0 * 1024.0)) / sec);
                            }
                        }
                    }
                    out.flush();
                }

                int code = conn.getResponseCode();
                // Drain response body completely & DO NOT call conn.disconnect() on 200 OK
                // so Android's HttpURLConnection keeps the TCP socket warm in the HTTP/1.1 Keep-Alive pool!
                InputStream respIn = code >= 400 ? conn.getErrorStream() : conn.getInputStream();
                drainQuietly(respIn, drainBuf);
                if (code == 200) {
                    keepAliveOk = true;
                    return;
                }
                lastErr = new IllegalStateException("Chunk HTTP " + code);
            } catch (Exception e) {
                lastErr = e;
            } finally {
                if (!keepAliveOk) {
                    if (attemptSent > 0) {
                        uploadedBytes.addAndGet(-attemptSent);
                        newlySent.addAndGet(-attemptSent);
                    }
                    if (conn != null) conn.disconnect();
                }
            }
            Thread.sleep(attempt * 800L);
        }
        throw lastErr != null ? lastErr : new IllegalStateException("Upload chunk gagal");
    }

    private static void drainQuietly(InputStream in, byte[] buf) {
        if (in == null) return;
        try {
            while (in.read(buf) > 0) {
                // drain to EOF for HTTP/1.1 keep-alive connection reuse
            }
        } catch (Exception ignored) {
        } finally {
            try { in.close(); } catch (Exception ignored) {}
        }
    }

    public static JSONObject postJson(String urlStr, JSONObject body) throws Exception {
        HttpURLConnection conn = (HttpURLConnection) new URL(urlStr).openConnection();
        conn.setRequestMethod("POST");
        conn.setDoOutput(true);
        conn.setConnectTimeout(8000);
        conn.setReadTimeout(15000);
        conn.setRequestProperty("Connection", "keep-alive");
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
        conn.setRequestProperty("Connection", "keep-alive");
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
        if (code == 401) throw new PairingRequiredException();
        if (code != 200) throw new IllegalStateException("HTTP " + code + ": " + resp);
        return new JSONObject(resp);
    }

    public static JSONObject getJson(String urlStr) throws Exception {
        HttpURLConnection conn = (HttpURLConnection) new URL(urlStr).openConnection();
        conn.setConnectTimeout(6000);
        conn.setReadTimeout(12000);
        conn.setRequestProperty("Connection", "keep-alive");
        applyAuth(conn);
        int code = conn.getResponseCode();
        String resp = readAll(code >= 400 ? conn.getErrorStream() : conn.getInputStream());
        if (code == 401) throw new PairingRequiredException();
        if (code != 200) throw new IllegalStateException("HTTP " + code);
        return new JSONObject(resp);
    }

    private static String readAll(InputStream in) throws Exception {
        if (in == null) return "{}";
        try (InputStream src = in) {
            ByteArrayOutputStream bos = new ByteArrayOutputStream();
            byte[] b = new byte[8192];
            int n;
            while ((n = src.read(b)) > 0) bos.write(b, 0, n);
            return bos.toString("UTF-8");
        }
    }
}
