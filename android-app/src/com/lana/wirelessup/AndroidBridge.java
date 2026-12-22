package com.lana.wirelessup;

import android.webkit.JavascriptInterface;

/**
 * Clean @JavascriptInterface bridge exposing 100% of native Android capabilities
 * to the hot-patchable WebView UI bundle on https://appassets.androidplatform.net/.
 */
public final class AndroidBridge {
    private final MainActivity host;

    AndroidBridge(MainActivity host) {
        this.host = host;
    }

    @JavascriptInterface
    public void onUiReady() {
        host.runOnUiThread(host::handleUiReady);
    }

    @JavascriptInterface
    public String getInitialState() {
        return host.buildStateJson().toString();
    }

    @JavascriptInterface
    public void scanLaptops() {
        host.runOnUiThread(host::scanLaptops);
    }

    @JavascriptInterface
    public void connectTo(String url, String name) {
        host.runOnUiThread(() -> host.connectTo(url, name));
    }

    @JavascriptInterface
    public void connectManual(String rawIp) {
        host.runOnUiThread(() -> host.connectManual(rawIp));
    }

    @JavascriptInterface
    public void disconnectLaptop() {
        host.runOnUiThread(host::disconnectLaptop);
    }

    @JavascriptInterface
    public void refreshAll() {
        host.runOnUiThread(host::refreshAll);
    }

    @JavascriptInterface
    public void pickFiles() {
        host.runOnUiThread(host::launchFilePicker);
    }

    @JavascriptInterface
    public void downloadFile(String url, String name) {
        host.runOnUiThread(() -> host.downloadNow(url, name));
    }

    @JavascriptInterface
    public void pushClipboard() {
        host.runOnUiThread(() -> host.pushPhoneClipboardNow(false));
    }

    @JavascriptInterface
    public void sendClipboardText(String text) {
        host.runOnUiThread(() -> host.sendClip(text));
    }

    @JavascriptInterface
    public void copyText(String text) {
        host.runOnUiThread(() -> host.copyPlainText(text));
    }

    @JavascriptInterface
    public void sendRemote(String action) {
        host.runOnUiThread(() -> host.sendRemoteAction(action));
    }

    @JavascriptInterface
    public void setPrefBool(String key, boolean val) {
        host.runOnUiThread(() -> host.setPrefBool(key, val));
    }

    @JavascriptInterface
    public void setLang(String newLang) {
        host.runOnUiThread(() -> host.setLanguage(newLang));
    }

    @JavascriptInterface
    public void pickFolder() {
        host.runOnUiThread(host::launchFolderPicker);
    }

    @JavascriptInterface
    public void pickOpenApp() {
        host.runOnUiThread(host::showOpenAppPicker);
    }

    @JavascriptInterface
    public void openOverlaySettings() {
        host.runOnUiThread(host::openOverlaySettings);
    }

    @JavascriptInterface
    public void openNotifSettings() {
        host.runOnUiThread(host::openNotifSettings);
    }

    @JavascriptInterface
    public void checkUpdates() {
        host.runOnUiThread(() -> host.checkUpdatesAsync(false, false));
    }

    @JavascriptInterface
    public void applyVersion(String tag, boolean isRollback) {
        host.runOnUiThread(() -> host.applyVersionByTag(tag, isRollback));
    }

    @JavascriptInterface
    public void stayOnVersion(String tag) {
        host.runOnUiThread(() -> host.stayOnVersion(tag));
    }

    @JavascriptInterface
    public void applyStagedPatch() {
        host.runOnUiThread(host::applyStagedPatchNow);
    }

    @JavascriptInterface
    public void markTourComplete() {
        host.runOnUiThread(host::markTourComplete);
    }

    @JavascriptInterface
    public void toast(String msg) {
        host.runOnUiThread(() -> host.toast(msg));
    }
}
