package com.lana.wirelessup;

import android.app.Notification;
import android.content.Context;
import android.content.SharedPreferences;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.os.Bundle;
import android.service.notification.NotificationListenerService;
import android.service.notification.StatusBarNotification;
import org.json.JSONObject;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public final class NotifMirrorService extends NotificationListenerService {
    private final ExecutorService exec = Executors.newSingleThreadExecutor();

    @Override
    public void onNotificationPosted(StatusBarNotification sbn) {
        if (sbn == null || sbn.isOngoing()) return;
        String pkg = sbn.getPackageName();
        if (pkg == null || pkg.equals(getPackageName())) return;
        Notification notif = sbn.getNotification();
        if (notif == null || (notif.flags & Notification.FLAG_GROUP_SUMMARY) != 0) return;

        SharedPreferences sp = getSharedPreferences("wirelessup", Context.MODE_PRIVATE);
        if (!sp.getBoolean("mirror_notifs", false)) return;
        String baseUrl = sp.getString("base_url", "");
        if (baseUrl.isEmpty()) return;

        Bundle ex = notif.extras;
        if (ex == null) return;
        CharSequence titleCs = ex.getCharSequence(Notification.EXTRA_TITLE);
        CharSequence textCs = ex.getCharSequence(Notification.EXTRA_BIG_TEXT);
        if (textCs == null || textCs.length() == 0) textCs = ex.getCharSequence(Notification.EXTRA_TEXT);
        String title = titleCs != null ? titleCs.toString().trim() : "";
        String body = textCs != null ? textCs.toString().trim() : "";
        if (title.isEmpty() && body.isEmpty()) return;

        String appLabel = resolveAppLabel(pkg);
        exec.execute(() -> {
            try {
                ParallelUploader.loadTokenFromPrefs(this);
                JSONObject j = new JSONObject();
                j.put("app", appLabel);
                j.put("title", title);
                j.put("body", body);
                ParallelUploader.postJson(baseUrl + "/api/phone-notif", j);
            } catch (Exception ignored) {}
        });
    }

    private String resolveAppLabel(String pkg) {
        try {
            PackageManager pm = getPackageManager();
            ApplicationInfo ai = pm.getApplicationInfo(pkg, 0);
            CharSequence lbl = pm.getApplicationLabel(ai);
            return lbl != null ? lbl.toString() : pkg;
        } catch (Exception e) {
            return pkg;
        }
    }

    @Override
    public void onDestroy() {
        exec.shutdownNow();
        super.onDestroy();
    }
}
