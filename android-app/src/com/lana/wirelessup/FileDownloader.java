package com.lana.wirelessup;

import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.net.Uri;
import android.os.Build;
import android.os.Environment;
import android.os.ParcelFileDescriptor;
import android.provider.DocumentsContract;
import android.provider.MediaStore;
import android.webkit.MimeTypeMap;
import java.io.BufferedInputStream;
import java.io.BufferedOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.ByteBuffer;
import java.nio.channels.FileChannel;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;

public final class FileDownloader {
    private static final long PARALLEL_THRESHOLD = 16L * 1024L * 1024L; // >= 16 MB uses parallel HTTP Range
    private static final long HIGH_WORKER_BYTES = 64L * 1024L * 1024L;  // >= 64 MB scales to 6 streams
    private static final long TAIL_SEGMENT = 1024L * 1024L;             // 1 MB tail segments (last 10%)
    private static final int WRITE_BUF_SIZE = 1024 * 1024;              // 1 MB buffer slashes Android FUSE syscalls
    private static final int READ_BUF_SIZE = 256 * 1024;
    private static final int MAX_RETRIES = 3;

    private static List<long[]> buildAdaptiveSegments(long total) {
        long baseSeg;
        if (total < 32L * 1024L * 1024L) {
            baseSeg = 2L * 1024L * 1024L;
        } else if (total < 256L * 1024L * 1024L) {
            baseSeg = 4L * 1024L * 1024L;
        } else {
            baseSeg = 8L * 1024L * 1024L;
        }
        long tailThreshold = total - (total / 10L);
        List<long[]> segs = new ArrayList<>();
        long pos = 0L;
        while (pos < total) {
            long sz = pos >= tailThreshold ? TAIL_SEGMENT : baseSeg;
            long end = Math.min(total - 1L, pos + sz - 1L);
            segs.add(new long[]{pos, end});
            pos = end + 1L;
        }
        return segs;
    }

    public interface ProgressCb {
        void onProgress(long done, long total, double mbps);
    }

    static final class ProbeInfo {
        final long length;
        final boolean acceptRanges;

        ProbeInfo(long length, boolean acceptRanges) {
            this.length = length;
            this.acceptRanges = acceptRanges;
        }
    }

    public static Uri download(
        Context ctx,
        String fullUrl,
        String filename,
        String customTreeUri,
        ProgressCb cb
    ) throws Exception {
        return download(ctx, fullUrl, filename, customTreeUri, "", cb);
    }

    public static Uri download(
        Context ctx,
        String fullUrl,
        String filename,
        String customTreeUri,
        String batchSubfolder,
        ProgressCb cb
    ) throws Exception {
        String safeName = sanitize(filename);
        String safeBatch = sanitizeBatch(batchSubfolder);
        String mime = guessMime(safeName);
        String devTok = ctx.getSharedPreferences("wirelessup", Context.MODE_PRIVATE).getString("device_token", "");

        try (TransferLocks ignored = TransferLocks.acquire(ctx, "Download")) {
            ProbeInfo probe = probeHead(fullUrl, devTok);
            ContentResolver cr = ctx.getContentResolver();
            Uri destUri = null;
            boolean isPendingMediaStore = false;
            File legacyFile = null;

            try {
                if (customTreeUri != null && !customTreeUri.isEmpty()) {
                    Uri tree = Uri.parse(customTreeUri);
                    String docId = DocumentsContract.getTreeDocumentId(tree);
                    Uri parent = DocumentsContract.buildDocumentUriUsingTree(tree, docId);
                    if (!safeBatch.isEmpty()) {
                        Uri sub = findOrCreateSubdir(cr, tree, docId, parent, safeBatch);
                        if (sub != null) parent = sub;
                    }
                    destUri = DocumentsContract.createDocument(cr, parent, mime, safeName);
                }
                if (destUri == null) {
                    if (Build.VERSION.SDK_INT >= 29) {
                        String relDir = Environment.DIRECTORY_DOWNLOADS + "/WirelessUP/" + (safeBatch.isEmpty() ? "" : (safeBatch + "/"));
                        ContentValues cv = new ContentValues();
                        cv.put(MediaStore.Downloads.DISPLAY_NAME, safeName);
                        cv.put(MediaStore.Downloads.MIME_TYPE, mime);
                        cv.put(MediaStore.Downloads.RELATIVE_PATH, relDir);
                        cv.put(MediaStore.Downloads.IS_PENDING, 1);
                        destUri = cr.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, cv);
                        if (destUri == null) throw new IllegalStateException("MediaStore insert failed");
                        isPendingMediaStore = true;
                    } else {
                        File base = new File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS), "WirelessUP");
                        File dir = safeBatch.isEmpty() ? base : new File(base, safeBatch);
                        dir.mkdirs();
                        legacyFile = new File(dir, safeName);
                        destUri = Uri.fromFile(legacyFile);
                    }
                }

                boolean parallelDone = false;
                if (probe != null && probe.acceptRanges && probe.length >= PARALLEL_THRESHOLD) {
                    try {
                        parallelDone = tryParallelRangeDownload(cr, destUri, legacyFile, fullUrl, devTok, probe.length, cb);
                    } catch (Exception parallelErr) {
                        // Safe OEM FUSE fallback: retry sequentially with 1 MB BufferedOutputStream
                        parallelDone = false;
                    }
                }
                if (!parallelDone) {
                    downloadSingleBuffered(cr, destUri, legacyFile, fullUrl, devTok, cb);
                }

                if (isPendingMediaStore && Build.VERSION.SDK_INT >= 29) {
                    ContentValues doneCv = new ContentValues();
                    doneCv.put(MediaStore.Downloads.IS_PENDING, 0);
                    cr.update(destUri, doneCv, null, null);
                }
                return destUri;
            } catch (Exception e) {
                if (isPendingMediaStore && destUri != null) {
                    try { cr.delete(destUri, null, null); } catch (Exception ignored2) {}
                } else if (legacyFile != null && legacyFile.exists()) {
                    legacyFile.delete();
                }
                throw e;
            }
        }
    }

    private static ProbeInfo probeHead(String fullUrl, String devTok) {
        HttpURLConnection conn = null;
        try {
            conn = (HttpURLConnection) new URL(fullUrl).openConnection();
            conn.setRequestMethod("HEAD");
            conn.setConnectTimeout(5000);
            conn.setReadTimeout(5000);
            conn.setRequestProperty("Connection", "keep-alive");
            if (devTok != null && !devTok.isEmpty()) conn.setRequestProperty("X-Device-Token", devTok);
            int code = conn.getResponseCode();
            if (code == 200) {
                long len = conn.getContentLengthLong();
                String ar = conn.getHeaderField("Accept-Ranges");
                try (InputStream ignored = conn.getInputStream()) {
                    // release socket cleanly back to keep-alive pool
                } catch (Exception ignored) {}
                return new ProbeInfo(len, ar != null && ar.toLowerCase(Locale.US).contains("bytes"));
            }
        } catch (Exception ignored) {
            if (conn != null) conn.disconnect();
        }
        return null;
    }

    private static boolean tryParallelRangeDownload(
        ContentResolver cr,
        Uri destUri,
        File legacyFile,
        String fullUrl,
        String devTok,
        long total,
        ProgressCb cb
    ) throws Exception {
        ParcelFileDescriptor pfd = null;
        FileOutputStream fos = null;
        try {
            FileChannel ch;
            try {
                if (legacyFile != null) {
                    fos = new FileOutputStream(legacyFile);
                } else {
                    pfd = cr.openFileDescriptor(destUri, "rw");
                    if (pfd == null) return false;
                    fos = new FileOutputStream(pfd.getFileDescriptor());
                }
                ch = fos.getChannel();
                // Quick probe: verify FileChannel supports positional writes on this storage provider
                ch.position(0);
            } catch (Exception nonSeekable) {
                return false;
            }

            List<long[]> segments = buildAdaptiveSegments(total);
            int desiredWorkers = total >= HIGH_WORKER_BYTES ? 6 : 4;
            int workers = Math.min(desiredWorkers, Math.max(1, segments.size()));
            ExecutorService pool = Executors.newFixedThreadPool(workers);
            AtomicInteger cursor = new AtomicInteger(0);
            AtomicLong doneBytes = new AtomicLong(0);
            AtomicLong lastEmitMs = new AtomicLong(0);
            long startedNs = System.nanoTime();
            List<Future<?>> futures = new ArrayList<>();

            try {
                for (int w = 0; w < workers; w++) {
                    futures.add(pool.submit(() -> {
                        byte[] writeBuf = new byte[WRITE_BUF_SIZE];
                        byte[] netBuf = new byte[READ_BUF_SIZE];
                        while (true) {
                            int segIdx = cursor.getAndIncrement();
                            if (segIdx >= segments.size()) break;
                            long[] range = segments.get(segIdx);
                            fetchRangeSegment(
                                fullUrl, devTok, range[0], range[1], ch, writeBuf, netBuf,
                                total, doneBytes, lastEmitMs, startedNs, cb
                            );
                        }
                        return null;
                    }));
                }
                for (Future<?> f : futures) f.get();
            } finally {
                pool.shutdownNow();
            }

            ch.force(false);
            if (cb != null) {
                double sec = Math.max(0.05, (System.nanoTime() - startedNs) / 1e9);
                cb.onProgress(total, total, (total / (1024.0 * 1024.0)) / sec);
            }
            return true;
        } finally {
            if (fos != null) try { fos.close(); } catch (Exception ignored) {}
            if (pfd != null) try { pfd.close(); } catch (Exception ignored) {}
        }
    }

    private static void fetchRangeSegment(
        String fullUrl,
        String devTok,
        long start,
        long end,
        FileChannel ch,
        byte[] writeBuf,
        byte[] netBuf,
        long total,
        AtomicLong doneBytes,
        AtomicLong lastEmitMs,
        long startedNs,
        ProgressCb cb
    ) throws Exception {
        long expected = end - start + 1L;
        Exception lastErr = null;
        for (int attempt = 1; attempt <= MAX_RETRIES; attempt++) {
            HttpURLConnection conn = null;
            long attemptGot = 0;
            boolean keepAliveOk = false;
            try {
                conn = (HttpURLConnection) new URL(fullUrl).openConnection();
                conn.setConnectTimeout(8000);
                conn.setReadTimeout(30000);
                conn.setRequestProperty("Connection", "keep-alive");
                conn.setRequestProperty("Range", "bytes=" + start + "-" + end);
                if (devTok != null && !devTok.isEmpty()) conn.setRequestProperty("X-Device-Token", devTok);

                int code = conn.getResponseCode();
                if (code != 206 && !(code == 200 && start == 0 && expected == total)) {
                    throw new IllegalStateException("Range HTTP " + code);
                }
                long writePos = start;
                int buffered = 0;
                try (InputStream in = conn.getInputStream()) {
                    int n;
                    while ((n = in.read(netBuf)) > 0) {
                        int srcOff = 0;
                        int left = n;
                        while (left > 0) {
                            int space = writeBuf.length - buffered;
                            int take = Math.min(space, left);
                            System.arraycopy(netBuf, srcOff, writeBuf, buffered, take);
                            buffered += take;
                            srcOff += take;
                            left -= take;
                            if (buffered == writeBuf.length) {
                                writePos = writeFully(ch, writeBuf, buffered, writePos);
                                buffered = 0;
                            }
                        }
                        attemptGot += n;
                        long cur = doneBytes.addAndGet(n);
                        if (cb != null) {
                            long now = System.currentTimeMillis();
                            long prev = lastEmitMs.get();
                            if (now - prev >= 200L && lastEmitMs.compareAndSet(prev, now)) {
                                double sec = Math.max(0.05, (System.nanoTime() - startedNs) / 1e9);
                                cb.onProgress(Math.min(total, cur), total, (cur / (1024.0 * 1024.0)) / sec);
                            }
                        }
                    }
                }
                if (buffered > 0) {
                    writeFully(ch, writeBuf, buffered, writePos);
                }
                if (attemptGot != expected) {
                    throw new IllegalStateException("Truncated range segment: got " + attemptGot + " expected " + expected);
                }
                keepAliveOk = true;
                return;
            } catch (Exception e) {
                lastErr = e;
            } finally {
                if (!keepAliveOk) {
                    if (attemptGot > 0) doneBytes.addAndGet(-attemptGot);
                    if (conn != null) conn.disconnect();
                }
            }
            Thread.sleep(attempt * 600L);
        }
        throw lastErr != null ? lastErr : new IllegalStateException("Range download failed");
    }

    private static long writeFully(FileChannel ch, byte[] data, int len, long pos) throws Exception {
        ByteBuffer bb = ByteBuffer.wrap(data, 0, len);
        long p = pos;
        while (bb.hasRemaining()) {
            int w = ch.write(bb, p);
            if (w <= 0) throw new IllegalStateException("Short positional write");
            p += w;
        }
        return p;
    }

    private static void downloadSingleBuffered(
        ContentResolver cr,
        Uri destUri,
        File legacyFile,
        String fullUrl,
        String devTok,
        ProgressCb cb
    ) throws Exception {
        HttpURLConnection conn = (HttpURLConnection) new URL(fullUrl).openConnection();
        conn.setConnectTimeout(8000);
        conn.setReadTimeout(30000);
        conn.setRequestProperty("Connection", "keep-alive");
        if (devTok != null && !devTok.isEmpty()) conn.setRequestProperty("X-Device-Token", devTok);

        boolean ok = false;
        try {
            int code = conn.getResponseCode();
            if (code != 200) throw new IllegalStateException("HTTP " + code);
            long total = conn.getContentLengthLong();
            OutputStream rawOut = legacyFile != null ? new FileOutputStream(legacyFile, false) : cr.openOutputStream(destUri, "wt");
            if (rawOut == null && legacyFile == null) {
                rawOut = cr.openOutputStream(destUri, "w");
            }
            if (rawOut == null) throw new IllegalStateException("Unable to open destination stream");

            byte[] buf = new byte[READ_BUF_SIZE];
            long done = 0;
            long started = System.nanoTime();
            long lastEmit = 0;
            // 1 MB BufferedOutputStream collapses thousands of tiny Android 11+ FUSE write syscalls
            try (BufferedOutputStream out = new BufferedOutputStream(rawOut, WRITE_BUF_SIZE);
                 InputStream in = new BufferedInputStream(conn.getInputStream(), READ_BUF_SIZE)) {
                int n;
                while ((n = in.read(buf)) > 0) {
                    out.write(buf, 0, n);
                    done += n;
                    long now = System.currentTimeMillis();
                    if (cb != null && now - lastEmit >= 200L) {
                        lastEmit = now;
                        double sec = Math.max(0.05, (System.nanoTime() - started) / 1e9);
                        cb.onProgress(done, total, (done / (1024.0 * 1024.0)) / sec);
                    }
                }
                out.flush();
            }
            if (cb != null) {
                double sec = Math.max(0.05, (System.nanoTime() - started) / 1e9);
                cb.onProgress(done, Math.max(total, done), (done / (1024.0 * 1024.0)) / sec);
            }
            ok = true;
        } finally {
            if (!ok) conn.disconnect();
        }
    }

    private static Uri findOrCreateSubdir(ContentResolver cr, Uri tree, String parentDocId, Uri parentUri, String name) {
        try {
            Uri children = DocumentsContract.buildChildDocumentsUriUsingTree(tree, parentDocId);
            String[] cols = {
                DocumentsContract.Document.COLUMN_DOCUMENT_ID,
                DocumentsContract.Document.COLUMN_DISPLAY_NAME,
                DocumentsContract.Document.COLUMN_MIME_TYPE
            };
            try (Cursor c = cr.query(children, cols, null, null, null)) {
                if (c != null) {
                    while (c.moveToNext()) {
                        if (name.equals(c.getString(1)) && DocumentsContract.Document.MIME_TYPE_DIR.equals(c.getString(2))) {
                            return DocumentsContract.buildDocumentUriUsingTree(tree, c.getString(0));
                        }
                    }
                }
            }
            return DocumentsContract.createDocument(cr, parentUri, DocumentsContract.Document.MIME_TYPE_DIR, name);
        } catch (Exception e) {
            return null;
        }
    }

    private static String sanitize(String name) {
        if (name == null || name.trim().isEmpty()) return "file.bin";
        return name.replaceAll("[\\\\/:*?\"<>|]", "_");
    }

    private static String sanitizeBatch(String batch) {
        if (batch == null) return "";
        return batch.replaceAll("[^A-Za-z0-9_-]", "");
    }

    public static String guessMime(String name) {
        int dot = name.lastIndexOf('.');
        if (dot > 0) {
            String ext = name.substring(dot + 1).toLowerCase(Locale.US);
            String m = MimeTypeMap.getSingleton().getMimeTypeFromExtension(ext);
            if (m != null) return m;
        }
        return "application/octet-stream";
    }
}
