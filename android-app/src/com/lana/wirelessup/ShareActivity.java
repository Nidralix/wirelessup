package com.lana.wirelessup;

import android.app.Activity;
import android.content.ClipData;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.widget.Toast;
import org.json.JSONObject;
import java.util.ArrayList;
import java.util.List;

public final class ShareActivity extends Activity {
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        SharedPreferences sp = getSharedPreferences("wirelessup", MODE_PRIVATE);
        ParallelUploader.loadTokenFromPrefs(this);
        String baseUrl = sp.getString("base_url", "");
        if (baseUrl.isEmpty()) {
            Toast.makeText(this, "Sambungkan ke laptop dulu di aplikasi WirelessUP", Toast.LENGTH_LONG).show();
            startActivity(new Intent(this, MainActivity.class));
            finish();
            return;
        }

        Intent intent = getIntent();
        String action = intent != null ? intent.getAction() : "";
        String type = intent != null ? intent.getType() : "";

        // Highlighted text -> "Send to PC" directly from Android text selection toolbar
        if (Intent.ACTION_PROCESS_TEXT.equals(action)) {
            CharSequence selected = intent.getCharSequenceExtra(Intent.EXTRA_PROCESS_TEXT);
            if (selected != null && selected.toString().trim().length() > 0) {
                String text = selected.toString().trim();
                Context appCtx = getApplicationContext();
                Handler main = new Handler(Looper.getMainLooper());
                new Thread(() -> {
                    try {
                        JSONObject body = new JSONObject();
                        body.put("text", text);
                        ParallelUploader.postJson(baseUrl + "/api/clipboard", body);
                        main.post(() -> Toast.makeText(appCtx, "Sent to PC clipboard", Toast.LENGTH_SHORT).show());
                    } catch (Exception e) {
                        main.post(() -> Toast.makeText(appCtx, "Failed: " + e.getMessage(), Toast.LENGTH_LONG).show());
                    }
                }).start();
            }
            finish();
            return;
        }

        // Shared plain text / URL -> push directly to Laptop clipboard
        if (Intent.ACTION_SEND.equals(action) && "text/plain".equals(type) && intent.getStringExtra(Intent.EXTRA_TEXT) != null) {
            String text = intent.getStringExtra(Intent.EXTRA_TEXT);
            Context appCtx = getApplicationContext();
            Handler main = new Handler(Looper.getMainLooper());
            Toast.makeText(appCtx, "Mengirim teks ke laptop...", Toast.LENGTH_SHORT).show();
            new Thread(() -> {
                try {
                    JSONObject body = new JSONObject();
                    body.put("text", text);
                    ParallelUploader.postJson(baseUrl + "/api/clipboard", body);
                    main.post(() -> Toast.makeText(appCtx, "Teks terkirim ke laptop", Toast.LENGTH_SHORT).show());
                } catch (Exception e) {
                    main.post(() -> Toast.makeText(appCtx, "Gagal: " + e.getMessage(), Toast.LENGTH_LONG).show());
                }
            }).start();
            finish();
            return;
        }

        List<Uri> uris = extractUris(intent, action);
        if (uris.isEmpty()) {
            finish();
            return;
        }

        // Hand off via Foreground SyncService with ClipData + READ_URI_PERMISSION so
        // Android 10-14 never revokes temporary grants or kills multi-GB uploads after finish().
        ClipData clip = ClipData.newRawUri("WirelessUP", uris.get(0));
        for (int i = 1; i < uris.size(); i++) {
            clip.addItem(new ClipData.Item(uris.get(i)));
        }
        Intent svc = new Intent(this, SyncService.class);
        svc.setAction(SyncService.ACTION_UPLOAD);
        svc.setClipData(clip);
        svc.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        if (Build.VERSION.SDK_INT >= 26) startForegroundService(svc);
        else startService(svc);

        Toast.makeText(getApplicationContext(), "Mengirim " + uris.size() + " file ke laptop...", Toast.LENGTH_SHORT).show();
        finish();
    }

    @SuppressWarnings("deprecation")
    private static List<Uri> extractUris(Intent intent, String action) {
        List<Uri> uris = new ArrayList<>();
        if (intent == null) return uris;
        if (Intent.ACTION_SEND.equals(action)) {
            Uri u = intent.getParcelableExtra(Intent.EXTRA_STREAM);
            if (u != null) uris.add(u);
        } else if (Intent.ACTION_SEND_MULTIPLE.equals(action)) {
            ArrayList<Uri> list = intent.getParcelableArrayListExtra(Intent.EXTRA_STREAM);
            if (list != null) uris.addAll(list);
        }
        if (uris.isEmpty() && intent.getClipData() != null) {
            ClipData cd = intent.getClipData();
            for (int i = 0; i < cd.getItemCount(); i++) {
                Uri u = cd.getItemAt(i).getUri();
                if (u != null) uris.add(u);
            }
        }
        return uris;
    }
}
