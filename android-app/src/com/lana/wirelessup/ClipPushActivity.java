package com.lana.wirelessup;

import android.app.Activity;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;

public final class ClipPushActivity extends Activity {
    private boolean dispatched = false;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        // Safety fallback so this invisible trampoline never lingers even if focus is delayed
        new Handler(Looper.getMainLooper()).postDelayed(() -> {
            if (!dispatched) {
                dispatched = true;
                ClipboardBridge.pushCurrentClipboard(this, false, null);
                finish();
            }
        }, 350);
    }

    @Override
    public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        if (hasFocus && !dispatched) {
            dispatched = true;
            new Handler(Looper.getMainLooper()).postDelayed(() -> {
                ClipboardBridge.pushCurrentClipboard(this, false, null);
                finish();
            }, 60);
        }
    }
}
