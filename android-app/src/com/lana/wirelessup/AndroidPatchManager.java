package com.lana.wirelessup;

import android.content.Context;
import android.util.Log;
import org.json.JSONObject;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashSet;
import java.util.Iterator;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;

/**
 * Zero-wait hot-patch manager for Android WebView UI bundles (android-patch-vX.Y.Z.zip).
 * Strictly static web assets only (.html/.css/.js/.json/.svg) — zero dynamic .dex loading.
 */
public final class AndroidPatchManager {
    public static final int SHELL_MAJOR = 7;
    private static final String TAG = "WirelessUP-Patcher";
    private static final String ACTIVE_FILE = "active_patch.json";
    private static final String PENDING_FILE = "pending_patch.json";

    static final class PatchState {
        final String activeTag;
        final String previousTag;
        final boolean pendingVerify;

        PatchState(String activeTag, String previousTag, boolean pendingVerify) {
            this.activeTag = activeTag != null ? activeTag : "";
            this.previousTag = previousTag != null ? previousTag : "";
            this.pendingVerify = pendingVerify;
        }
    }

    public static File patchesDir(Context ctx) {
        return new File(ctx.getFilesDir(), "patches");
    }

    public static PatchState getActiveState(Context ctx) {
        JSONObject j = readJson(new File(patchesDir(ctx), ACTIVE_FILE));
        return new PatchState(
            UpdateManager.normalizeTag(j.optString("active_tag", "")),
            UpdateManager.normalizeTag(j.optString("previous_tag", "")),
            j.optBoolean("pending_verify", false)
        );
    }

    public static String getPendingTag(Context ctx) {
        JSONObject j = readJson(new File(patchesDir(ctx), PENDING_FILE));
        String tag = UpdateManager.normalizeTag(j.optString("pending_tag", ""));
        if (tag.isEmpty() || isBroken(ctx, tag) || !isValidPatchDir(new File(patchesDir(ctx), tag))) {
            return "";
        }
        return tag;
    }

    public static boolean isBroken(Context ctx, String tag) {
        String norm = UpdateManager.normalizeTag(tag);
        if (norm.isEmpty()) return false;
        return new File(new File(patchesDir(ctx), norm), ".broken").isFile();
    }

    public static boolean isValidPatchDir(File dir) {
        return dir != null
            && dir.isDirectory()
            && new File(dir, "manifest.json").isFile()
            && new File(dir, "index.html").isFile()
            && !new File(dir, ".broken").isFile();
    }

    public static File resolveActiveFile(Context ctx, String relPath) {
        if (relPath == null) return null;
        String clean = relPath.replace('\\', '/');
        while (clean.startsWith("/")) clean = clean.substring(1);
        if (clean.isEmpty()) clean = "index.html";
        if (clean.contains("..") || clean.contains(":")) return null;
        if (!isAllowedWebExt(clean)) return null;

        PatchState st = getActiveState(ctx);
        if (st.activeTag.isEmpty() || isBroken(ctx, st.activeTag)) return null;
        File root = new File(patchesDir(ctx), st.activeTag);
        if (!isValidPatchDir(root)) return null;

        try {
            String rootCanon = root.getCanonicalPath();
            File target = new File(root, clean);
            String tgtCanon = target.getCanonicalPath();
            if (!tgtCanon.startsWith(rootCanon + File.separator)) return null;
            return target.isFile() ? target : null;
        } catch (Exception e) {
            return null;
        }
    }

    public static String effectiveVersion(Context ctx) {
        PatchState st = getActiveState(ctx);
        if (!st.activeTag.isEmpty() && !isBroken(ctx, st.activeTag)) {
            JSONObject mf = readJson(new File(new File(patchesDir(ctx), st.activeTag), "manifest.json"));
            String v = mf.optString("version", "").replaceFirst("^[vV]", "").trim();
            if (!v.isEmpty()) return v;
        }
        return UpdateManager.currentVersion(ctx);
    }

    public static String effectiveReleaseType(Context ctx) {
        PatchState st = getActiveState(ctx);
        if (!st.activeTag.isEmpty() && !isBroken(ctx, st.activeTag)) {
            JSONObject mf = readJson(new File(new File(patchesDir(ctx), st.activeTag), "manifest.json"));
            String rt = mf.optString("release_type", "").toLowerCase(Locale.US);
            if ("major".equals(rt) || "small".equals(rt)) return rt;
        }
        return UpdateManager.RELEASE_TYPE;
    }

    public static List<String> listInstalledTags(Context ctx) {
        List<String> tags = new ArrayList<>();
        File base = patchesDir(ctx);
        File[] children = base.listFiles();
        if (children == null) return tags;
        for (File f : children) {
            if (!f.isDirectory() || f.getName().endsWith(".tmp")) continue;
            String norm = UpdateManager.normalizeTag(f.getName());
            if (!norm.isEmpty() && isValidPatchDir(f)) tags.add(norm);
        }
        Collections.sort(tags, (a, b) -> UpdateManager.compareVersions(b, a));
        return tags;
    }

    public static File stagePatchBytes(Context ctx, String tag, byte[] zipBytes, String expectedSha256) throws Exception {
        String norm = UpdateManager.normalizeTag(tag);
        if (norm.isEmpty()) throw new IllegalArgumentException("Invalid patch tag");
        if (isBroken(ctx, norm)) throw new IllegalStateException("Patch " + norm + " is quarantined as broken");
        if (zipBytes == null || zipBytes.length < 4 || zipBytes[0] != 'P' || zipBytes[1] != 'K') {
            throw new IllegalArgumentException("Invalid patch ZIP magic");
        }
        if (expectedSha256 != null && !expectedSha256.isEmpty()) {
            String actual = sha256Hex(zipBytes);
            if (!actual.equalsIgnoreCase(expectedSha256.trim())) {
                throw new IllegalStateException("Patch archive SHA-256 mismatch");
            }
        }

        File base = patchesDir(ctx);
        base.mkdirs();
        File tmpDir = new File(base, "." + norm + "." + System.currentTimeMillis() + ".tmp");
        File finalDir = new File(base, norm);
        deleteTree(tmpDir);
        tmpDir.mkdirs();

        try {
            String rootCanon = tmpDir.getCanonicalPath();
            try (ZipInputStream zis = new ZipInputStream(new ByteArrayInputStream(zipBytes))) {
                ZipEntry ze;
                byte[] buf = new byte[16384];
                while ((ze = zis.getNextEntry()) != null) {
                    if (ze.isDirectory()) continue;
                    String name = ze.getName().replace('\\', '/');
                    if (name.startsWith("/") || name.contains(":") || name.contains("..")) {
                        throw new SecurityException("Unsafe Zip-Slip entry: " + name);
                    }
                    if (!isAllowedWebExt(name)) {
                        throw new SecurityException("Disallowed file in Android UI patch: " + name);
                    }
                    File out = new File(tmpDir, name);
                    String outCanon = out.getCanonicalPath();
                    if (!outCanon.startsWith(rootCanon + File.separator)) {
                        throw new SecurityException("Zip-Slip path escape: " + name);
                    }
                    File parent = out.getParentFile();
                    if (parent != null) parent.mkdirs();
                    try (FileOutputStream fos = new FileOutputStream(out)) {
                        int n;
                        while ((n = zis.read(buf)) > 0) fos.write(buf, 0, n);
                    }
                }
            }

            File mfFile = new File(tmpDir, "manifest.json");
            if (!mfFile.isFile() || !new File(tmpDir, "index.html").isFile()) {
                throw new IllegalStateException("Patch missing manifest.json or index.html");
            }
            JSONObject mf = readJson(mfFile);
            int minMajor = mf.optInt("min_shell_major", 0);
            if (minMajor > SHELL_MAJOR) {
                throw new IllegalStateException("Patch requires APK Shell v" + minMajor + ".x");
            }
            JSONObject filesMap = mf.optJSONObject("files");
            if (filesMap == null || filesMap.length() == 0) {
                throw new IllegalStateException("Patch manifest missing files checksums");
            }
            Iterator<String> it = filesMap.keys();
            while (it.hasNext()) {
                String rel = it.next();
                String expHash = filesMap.optString(rel, "");
                File fp = new File(tmpDir, rel);
                if (!fp.getCanonicalPath().startsWith(rootCanon + File.separator) || !fp.isFile()) {
                    throw new IllegalStateException("Manifest file missing: " + rel);
                }
                if (!sha256Hex(readAllBytes(fp)).equalsIgnoreCase(expHash)) {
                    throw new IllegalStateException("File checksum mismatch: " + rel);
                }
            }

            if (finalDir.exists()) {
                File oldDir = new File(base, "." + norm + ".old." + System.currentTimeMillis() + ".tmp");
                deleteTree(oldDir);
                finalDir.renameTo(oldDir);
                if (!tmpDir.renameTo(finalDir)) {
                    oldDir.renameTo(finalDir);
                    throw new IllegalStateException("Atomic patch swap failed");
                }
                deleteTree(oldDir);
            } else if (!tmpDir.renameTo(finalDir)) {
                throw new IllegalStateException("Atomic patch rename failed");
            }
        } catch (Exception e) {
            deleteTree(tmpDir);
            throw e;
        }

        JSONObject pend = new JSONObject();
        pend.put("pending_tag", norm);
        pend.put("staged_at", System.currentTimeMillis() / 1000L);
        atomicWriteJson(new File(base, PENDING_FILE), pend);
        pruneOldPatches(ctx, 3);
        return finalDir;
    }

    public static String promotePending(Context ctx) {
        String pend = getPendingTag(ctx);
        if (pend.isEmpty()) return "";
        PatchState cur = getActiveState(ctx);
        String prev = cur.activeTag.equals(pend) ? cur.previousTag : cur.activeTag;
        try {
            JSONObject act = new JSONObject();
            act.put("active_tag", pend);
            act.put("previous_tag", prev);
            act.put("shell_major", SHELL_MAJOR);
            act.put("pending_verify", true);
            act.put("updated_at", System.currentTimeMillis() / 1000L);
            atomicWriteJson(new File(patchesDir(ctx), ACTIVE_FILE), act);
            new File(patchesDir(ctx), PENDING_FILE).delete();
            pruneOldPatches(ctx, 3);
            return pend;
        } catch (Exception e) {
            Log.w(TAG, "promotePending failed: " + e.getMessage());
            return "";
        }
    }

    public static void confirmBootHealthy(Context ctx) {
        PatchState cur = getActiveState(ctx);
        if (!cur.pendingVerify) return;
        try {
            JSONObject act = new JSONObject();
            act.put("active_tag", cur.activeTag);
            act.put("previous_tag", cur.previousTag);
            act.put("shell_major", SHELL_MAJOR);
            act.put("pending_verify", false);
            act.put("updated_at", System.currentTimeMillis() / 1000L);
            atomicWriteJson(new File(patchesDir(ctx), ACTIVE_FILE), act);
        } catch (Exception ignored) {}
    }

    public static boolean switchActivePatch(Context ctx, String tag) {
        String norm = (tag != null && !tag.isEmpty()) ? UpdateManager.normalizeTag(tag) : "";
        if (!norm.isEmpty()) {
            if (isBroken(ctx, norm) || !isValidPatchDir(new File(patchesDir(ctx), norm))) return false;
        }
        PatchState cur = getActiveState(ctx);
        String prev = cur.activeTag.equals(norm) ? cur.previousTag : cur.activeTag;
        try {
            JSONObject act = new JSONObject();
            act.put("active_tag", norm);
            act.put("previous_tag", prev);
            act.put("shell_major", SHELL_MAJOR);
            act.put("pending_verify", !norm.isEmpty());
            act.put("updated_at", System.currentTimeMillis() / 1000L);
            atomicWriteJson(new File(patchesDir(ctx), ACTIVE_FILE), act);
            if (norm.equals(getPendingTag(ctx))) {
                new File(patchesDir(ctx), PENDING_FILE).delete();
            }
            return true;
        } catch (Exception e) {
            return false;
        }
    }

    public static String markBrokenAndFallback(Context ctx, String badTag, String reason) {
        String norm = UpdateManager.normalizeTag(badTag);
        File base = patchesDir(ctx);
        if (!norm.isEmpty()) {
            try {
                File badDir = new File(base, norm);
                badDir.mkdirs();
                try (FileOutputStream fos = new FileOutputStream(new File(badDir, ".broken"))) {
                    fos.write((System.currentTimeMillis() + ": " + reason + "\n").getBytes(StandardCharsets.UTF_8));
                }
            } catch (Exception ignored) {}
            Log.w(TAG, "Quarantined broken Android patch " + norm + ": " + reason);
        }
        PatchState cur = getActiveState(ctx);
        String cand = cur.previousTag;
        String fallback = (!cand.isEmpty() && !cand.equals(norm) && !isBroken(ctx, cand) && isValidPatchDir(new File(base, cand)))
            ? cand : "";
        try {
            JSONObject act = new JSONObject();
            act.put("active_tag", fallback);
            act.put("previous_tag", "");
            act.put("shell_major", SHELL_MAJOR);
            act.put("pending_verify", false);
            act.put("updated_at", System.currentTimeMillis() / 1000L);
            atomicWriteJson(new File(base, ACTIVE_FILE), act);
            if (norm.equals(getPendingTag(ctx))) {
                new File(base, PENDING_FILE).delete();
            }
        } catch (Exception ignored) {}
        return fallback;
    }

    public static void pruneOldPatches(Context ctx, int maxKeep) {
        List<String> installed = listInstalledTags(ctx);
        if (installed.size() <= maxKeep) return;
        PatchState st = getActiveState(ctx);
        Set<String> keep = new HashSet<>();
        if (!st.activeTag.isEmpty()) keep.add(st.activeTag);
        if (!st.previousTag.isEmpty()) keep.add(st.previousTag);
        String pend = getPendingTag(ctx);
        if (!pend.isEmpty()) keep.add(pend);
        int kept = 0;
        File base = patchesDir(ctx);
        for (String t : installed) {
            if (kept < maxKeep || keep.contains(t)) {
                kept++;
                continue;
            }
            deleteTree(new File(base, t));
        }
    }

    private static boolean isAllowedWebExt(String path) {
        String low = path.toLowerCase(Locale.US);
        return low.endsWith(".html") || low.endsWith(".css") || low.endsWith(".js")
            || low.endsWith(".json") || low.endsWith(".svg");
    }

    private static JSONObject readJson(File f) {
        if (f == null || !f.isFile()) return new JSONObject();
        try {
            return new JSONObject(new String(readAllBytes(f), StandardCharsets.UTF_8));
        } catch (Exception e) {
            return new JSONObject();
        }
    }

    private static void atomicWriteJson(File target, JSONObject obj) throws Exception {
        File parent = target.getParentFile();
        if (parent != null) parent.mkdirs();
        File tmp = new File(parent, target.getName() + ".tmp");
        try (FileOutputStream fos = new FileOutputStream(tmp)) {
            fos.write(obj.toString(2).getBytes(StandardCharsets.UTF_8));
            fos.flush();
        }
        if (target.exists()) target.delete();
        if (!tmp.renameTo(target)) {
            throw new IllegalStateException("Failed atomic write to " + target.getName());
        }
    }

    private static byte[] readAllBytes(File f) throws Exception {
        ByteArrayOutputStream bos = new ByteArrayOutputStream();
        try (FileInputStream fis = new FileInputStream(f)) {
            byte[] buf = new byte[16384];
            int n;
            while ((n = fis.read(buf)) > 0) bos.write(buf, 0, n);
        }
        return bos.toByteArray();
    }

    private static String sha256Hex(byte[] data) throws Exception {
        MessageDigest md = MessageDigest.getInstance("SHA-256");
        byte[] digest = md.digest(data);
        StringBuilder sb = new StringBuilder(digest.length * 2);
        for (byte b : digest) sb.append(String.format(Locale.US, "%02x", b & 0xff));
        return sb.toString();
    }

    private static void deleteTree(File f) {
        if (f == null || !f.exists()) return;
        if (f.isDirectory()) {
            File[] kids = f.listFiles();
            if (kids != null) {
                for (File k : kids) deleteTree(k);
            }
        }
        f.delete();
    }
}
