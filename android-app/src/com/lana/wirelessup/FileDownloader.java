package com.lana.wirelessup;

import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.net.Uri;
import android.os.Build;
import android.os.Environment;
import android.provider.DocumentsContract;
import android.provider.MediaStore;
import android.webkit.MimeTypeMap;
import java.io.BufferedInputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.Locale;

public final class FileDownloader {
    public interface ProgressCb {
        void onProgress(long done, long total, double mbps);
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
        HttpURLConnection conn = (HttpURLConnection) new URL(fullUrl).openConnection();
        conn.setConnectTimeout(8000);
        conn.setReadTimeout(30000);
        conn.setRequestProperty("Connection", "keep-alive");
        String devTok = ctx.getSharedPreferences("wirelessup", Context.MODE_PRIVATE).getString("device_token", "");
        if (!devTok.isEmpty()) conn.setRequestProperty("X-Device-Token", devTok);

        int code = conn.getResponseCode();
        if (code != 200) throw new IllegalStateException("HTTP " + code);
        long total = conn.getContentLengthLong();

        Uri destUri = null;
        OutputStream out = null;
        ContentResolver cr = ctx.getContentResolver();
        boolean isPendingMediaStore = false;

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
                if (destUri != null) out = cr.openOutputStream(destUri, "w");
            }
            if (out == null) {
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
                    out = cr.openOutputStream(destUri, "w");
                } else {
                    File base = new File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS), "WirelessUP");
                    File dir = safeBatch.isEmpty() ? base : new File(base, safeBatch);
                    dir.mkdirs();
                    File f = new File(dir, safeName);
                    destUri = Uri.fromFile(f);
                    out = new FileOutputStream(f);
                }
            }

            byte[] buf = new byte[256 * 1024];
            long done = 0;
            long started = System.nanoTime();
            long lastEmit = 0;
            try (InputStream in = new BufferedInputStream(conn.getInputStream(), 256 * 1024)) {
                int n;
                while ((n = in.read(buf)) > 0) {
                    out.write(buf, 0, n);
                    done += n;
                    long now = System.currentTimeMillis();
                    if (cb != null && now - lastEmit >= 200) {
                        lastEmit = now;
                        double sec = Math.max(0.05, (System.nanoTime() - started) / 1e9);
                        cb.onProgress(done, total, (done / (1024.0 * 1024.0)) / sec);
                    }
                }
            }
            out.flush();
            out.close();
            out = null;

            if (isPendingMediaStore && Build.VERSION.SDK_INT >= 29) {
                ContentValues doneCv = new ContentValues();
                doneCv.put(MediaStore.Downloads.IS_PENDING, 0);
                cr.update(destUri, doneCv, null, null);
            }
            if (cb != null) {
                double sec = Math.max(0.05, (System.nanoTime() - started) / 1e9);
                cb.onProgress(done, Math.max(total, done), (done / (1024.0 * 1024.0)) / sec);
            }
            return destUri;
        } catch (Exception e) {
            if (out != null) try { out.close(); } catch (Exception ignored) {}
            if (isPendingMediaStore && destUri != null) try { cr.delete(destUri, null, null); } catch (Exception ignored) {}
            throw e;
        } finally {
            conn.disconnect();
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
