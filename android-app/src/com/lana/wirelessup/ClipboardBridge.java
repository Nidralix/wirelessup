package com.lana.wirelessup;

import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.SharedPreferences;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.widget.Toast;
import org.json.JSONObject;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public final class ClipboardBridge {
    private static final ExecutorService EXEC = Executors.newSingleThreadExecutor();

    public static void pushCurrentClipboard(Context ctx, boolean silent, Runnable onSuccessUi) {
        Context appCtx = ctx.getApplicationContext();
        ParallelUploader.loadTokenFromPrefs(appCtx);
        SharedPreferences sp = appCtx.getSharedPreferences("wirelessup", Context.MODE_PRIVATE);
        String baseUrl = sp.getString("base_url", "");
        if (baseUrl.isEmpty()) {
            if (!silent) toastMain(appCtx, "Connect to a PC first");
            return;
        }
        ClipboardManager cm = (ClipboardManager) appCtx.getSystemService(Context.CLIPBOARD_SERVICE);
        if (cm == null || !cm.hasPrimaryClip()) {
            if (!silent) toastMain(appCtx, "Phone clipboard is empty");
            return;
        }
        ClipData clip;
        try {
            clip = cm.getPrimaryClip();
        } catch (Exception e) {
            if (!silent) toastMain(appCtx, "Clipboard unavailable");
            return;
        }
        if (clip == null || clip.getItemCount() == 0) {
            if (!silent) toastMain(appCtx, "Phone clipboard is empty");
            return;
        }

        CharSequence label = clip.getDescription() != null ? clip.getDescription().getLabel() : null;
        if (silent && label != null && "WirelessUP".equals(label.toString())) return;

        String lastSig = sp.getString("last_pushed_clip_sig", "");
        ClipData.Item item = clip.getItemAt(0);
        Uri imgUri = item.getUri();
        if (imgUri != null) {
            String mime = appCtx.getContentResolver().getType(imgUri);
            if (mime != null && mime.startsWith("image/")) {
                String sig = "img:" + imgUri.toString();
                if (silent && sig.equals(lastSig)) return;
                sp.edit().putString("last_pushed_clip_sig", sig).apply();
                String fname = ParallelUploader.queryFilename(appCtx, imgUri);
                EXEC.execute(() -> {
                    try (InputStream in = appCtx.getContentResolver().openInputStream(imgUri)) {
                        if (in == null) return;
                        ByteArrayOutputStream bos = new ByteArrayOutputStream();
                        byte[] buf = new byte[32768];
                        int n;
                        while ((n = in.read(buf)) > 0) {
                            bos.write(buf, 0, n);
                            if (bos.size() > 24 * 1024 * 1024) throw new IllegalStateException("Image > 24MB");
                        }
                        ParallelUploader.postRawImage(baseUrl + "/api/clipboard/image", bos.toByteArray(), fname, mime);
                        toastMain(appCtx, "Clipboard image sent to PC");
                        if (onSuccessUi != null) new Handler(Looper.getMainLooper()).post(onSuccessUi);
                    } catch (Exception e) {
                        if (!silent) toastMain(appCtx, "Failed: " + e.getMessage());
                    }
                });
                return;
            }
        }

        CharSequence cs = item.coerceToText(appCtx);
        String txt = cs != null ? cs.toString().trim() : "";
        if (txt.isEmpty()) {
            if (!silent) toastMain(appCtx, "Phone clipboard is empty");
            return;
        }
        String sig = "txt:" + txt;
        if (silent && sig.equals(lastSig)) return;
        sp.edit().putString("last_pushed_clip_sig", sig).apply();
        EXEC.execute(() -> {
            try {
                JSONObject b = new JSONObject();
                b.put("text", txt);
                ParallelUploader.postJson(baseUrl + "/api/clipboard", b);
                toastMain(appCtx, "Clipboard sent to PC");
                if (onSuccessUi != null) new Handler(Looper.getMainLooper()).post(onSuccessUi);
            } catch (Exception e) {
                if (!silent) toastMain(appCtx, "Failed to send clipboard");
            }
        });
    }

    public static void applyLaptopText(Context ctx, String clipId, String text) {
        Context appCtx = ctx.getApplicationContext();
        ParallelUploader.loadTokenFromPrefs(appCtx);
        SharedPreferences sp = appCtx.getSharedPreferences("wirelessup", Context.MODE_PRIVATE);
        SharedPreferences.Editor ed = sp.edit();
        if (clipId != null && !clipId.isEmpty()) {
            ed.putString("last_applied_clip_id", clipId);
        }
        ed.putString("last_pushed_clip_sig", "txt:" + text.trim()).apply();
        new Handler(Looper.getMainLooper()).post(() -> {
            try {
                ClipboardManager cm = (ClipboardManager) appCtx.getSystemService(Context.CLIPBOARD_SERVICE);
                if (cm != null) cm.setPrimaryClip(ClipData.newPlainText("WirelessUP", text));
            } catch (Exception ignored) {}
        });
    }

    public static void applyLaptopImage(Context ctx, String clipId, Uri savedUri) {
        Context appCtx = ctx.getApplicationContext();
        ParallelUploader.loadTokenFromPrefs(appCtx);
        SharedPreferences sp = appCtx.getSharedPreferences("wirelessup", Context.MODE_PRIVATE);
        SharedPreferences.Editor ed = sp.edit();
        if (clipId != null && !clipId.isEmpty()) {
            ed.putString("last_applied_clip_id", clipId);
        }
        ed.putString("last_pushed_clip_sig", "img:" + savedUri.toString()).apply();
        new Handler(Looper.getMainLooper()).post(() -> {
            try {
                ClipboardManager cm = (ClipboardManager) appCtx.getSystemService(Context.CLIPBOARD_SERVICE);
                if (cm != null) cm.setPrimaryClip(ClipData.newUri(appCtx.getContentResolver(), "WirelessUP", savedUri));
            } catch (Exception ignored) {}
        });
    }

    public static void toastMain(Context ctx, String msg) {
        new Handler(Looper.getMainLooper()).post(() -> Toast.makeText(ctx, msg, Toast.LENGTH_SHORT).show());
    }
}
