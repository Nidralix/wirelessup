package com.lana.wirelessup;

import android.content.ContentResolver;
import android.content.ContentUris;
import android.content.Context;
import android.content.SharedPreferences;
import android.database.ContentObserver;
import android.database.Cursor;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.provider.MediaStore;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public final class ScreenshotWatcher extends ContentObserver {
    private final Context appCtx;
    private final ExecutorService exec = Executors.newSingleThreadExecutor();
    private volatile long lastBeamedId = -1L;

    public ScreenshotWatcher(Context ctx) {
        super(new Handler(Looper.getMainLooper()));
        this.appCtx = ctx.getApplicationContext();
    }

    public void register() {
        try {
            appCtx.getContentResolver().registerContentObserver(
                MediaStore.Images.Media.EXTERNAL_CONTENT_URI, true, this
            );
        } catch (Exception ignored) {}
    }

    public void unregister() {
        try {
            appCtx.getContentResolver().unregisterContentObserver(this);
        } catch (Exception ignored) {}
        exec.shutdownNow();
    }

    @Override
    public void onChange(boolean selfChange, Uri uri) {
        super.onChange(selfChange, uri);
        SharedPreferences sp = appCtx.getSharedPreferences("wirelessup", Context.MODE_PRIVATE);
        if (!sp.getBoolean("auto_beam_screenshot", false)) return;
        String baseUrl = sp.getString("base_url", "");
        if (baseUrl.isEmpty()) return;

        exec.execute(() -> {
            try {
                Thread.sleep(400);
                beamLatestScreenshot(baseUrl);
            } catch (Exception ignored) {}
        });
    }

    private void beamLatestScreenshot(String baseUrl) {
        ContentResolver cr = appCtx.getContentResolver();
        String[] cols = Build.VERSION.SDK_INT >= 29
            ? new String[]{
                MediaStore.Images.Media._ID,
                MediaStore.Images.Media.DISPLAY_NAME,
                MediaStore.Images.Media.RELATIVE_PATH,
                MediaStore.Images.Media.MIME_TYPE,
                MediaStore.Images.Media.DATE_ADDED,
                MediaStore.Images.Media.IS_PENDING
            }
            : new String[]{
                MediaStore.Images.Media._ID,
                MediaStore.Images.Media.DISPLAY_NAME,
                MediaStore.Images.Media.DATA,
                MediaStore.Images.Media.MIME_TYPE,
                MediaStore.Images.Media.DATE_ADDED
            };

        try (Cursor c = cr.query(
            MediaStore.Images.Media.EXTERNAL_CONTENT_URI,
            cols,
            null,
            null,
            MediaStore.Images.Media._ID + " DESC"
        )) {
            if (c == null || !c.moveToFirst()) return;
            long id = c.getLong(0);
            if (id <= lastBeamedId) return;
            String name = c.getString(1);
            String path = c.getString(2);
            String mime = c.getString(3);
            long addedSec = c.getLong(4);
            if (Build.VERSION.SDK_INT >= 29 && c.getInt(5) != 0) return;

            long nowSec = System.currentTimeMillis() / 1000L;
            if (addedSec > 0 && (nowSec - addedSec) > 20) return;

            String combined = ((name != null ? name : "") + " " + (path != null ? path : "")).toLowerCase(Locale.US);
            if (!combined.contains("screenshot")) return;

            lastBeamedId = id;
            Uri imgUri = ContentUris.withAppendedId(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, id);
            ParallelUploader.loadTokenFromPrefs(appCtx);
            try (InputStream in = cr.openInputStream(imgUri)) {
                if (in == null) return;
                ByteArrayOutputStream bos = new ByteArrayOutputStream();
                byte[] buf = new byte[32768];
                int n;
                while ((n = in.read(buf)) > 0) {
                    bos.write(buf, 0, n);
                    if (bos.size() > 24 * 1024 * 1024) return;
                }
                if (bos.size() == 0) return;
                ParallelUploader.postRawImage(
                    baseUrl + "/api/clipboard/image",
                    bos.toByteArray(),
                    name != null ? name : "screenshot.png",
                    mime != null ? mime : "image/png"
                );
                ClipboardBridge.toastMain(appCtx, "Screenshot beamed to PC");
            }
        } catch (Exception ignored) {}
    }
}
