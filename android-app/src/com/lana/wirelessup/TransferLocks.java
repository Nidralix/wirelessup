package com.lana.wirelessup;

import android.content.Context;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.PowerManager;

/**
 * Holds high-performance Wi-Fi + partial CPU wake locks during large transfers
 * so Android does not throttle Wi-Fi into Power Save Mode (PSM/DTIM sleep).
 */
final class TransferLocks implements AutoCloseable {
    private static final long MAX_LOCK_MS = 30L * 60L * 1000L; // 30-min safety cap
    private final PowerManager.WakeLock wakeLock;
    private final WifiManager.WifiLock wifiLock;

    private TransferLocks(PowerManager.WakeLock wl, WifiManager.WifiLock wfl) {
        this.wakeLock = wl;
        this.wifiLock = wfl;
    }

    @SuppressWarnings("deprecation")
    static TransferLocks acquire(Context ctx, String tag) {
        PowerManager.WakeLock wl = null;
        WifiManager.WifiLock wfl = null;
        if (ctx != null) {
            Context app = ctx.getApplicationContext();
            try {
                PowerManager pm = (PowerManager) app.getSystemService(Context.POWER_SERVICE);
                if (pm != null) {
                    wl = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "WirelessUP:" + tag);
                    wl.setReferenceCounted(false);
                    wl.acquire(MAX_LOCK_MS);
                }
            } catch (Exception ignored) {
                wl = null;
            }
            try {
                WifiManager wm = (WifiManager) app.getSystemService(Context.WIFI_SERVICE);
                if (wm != null) {
                    int mode = Build.VERSION.SDK_INT >= 29
                        ? WifiManager.WIFI_MODE_FULL_LOW_LATENCY
                        : WifiManager.WIFI_MODE_FULL_HIGH_PERF;
                    wfl = wm.createWifiLock(mode, "WirelessUP:" + tag);
                    wfl.setReferenceCounted(false);
                    wfl.acquire();
                }
            } catch (Exception ignored) {
                wfl = null;
            }
        }
        return new TransferLocks(wl, wfl);
    }

    @Override
    public void close() {
        try {
            if (wifiLock != null && wifiLock.isHeld()) wifiLock.release();
        } catch (Exception ignored) {}
        try {
            if (wakeLock != null && wakeLock.isHeld()) wakeLock.release();
        } catch (Exception ignored) {}
    }
}
