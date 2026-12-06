package com.lana.wirelessup;

import android.app.DownloadManager;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.net.Uri;
import android.provider.DocumentsContract;
import android.provider.Settings;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

public final class FileOpener {
    public static final String MODE_CHOOSER = "chooser";
    public static final String MODE_DEFAULT = "default";

    private static final String[] PRIORITY_PKGS = {
        "ru.zdevs.zarchiver",
        "ru.zdevs.zarchiver.pro",
        "com.rarlab.rar",
        "com.google.android.apps.nbu.files",
        "com.sec.android.app.myfiles",
        "com.mi.android.globalFileexplorer",
        "com.google.android.documentsui",
        "com.android.documentsui",
        "pl.solidexplorer2",
        "com.mixplorer",
        "com.mixplorer.silver",
        "bin.mt.plus",
        "com.cxinventor.file.explorer",
        "com.ghisler.android.TotalCommander",
    };

    private static volatile long lastAutoOpenMs = 0L;

    static final class AppOption {
        final String pkg;
        final String label;
        AppOption(String pkg, String label) {
            this.pkg = pkg;
            this.label = label;
        }
    }

    @SuppressWarnings("deprecation")
    public static List<AppOption> listCandidateApps(Context ctx) {
        PackageManager pm = ctx.getPackageManager();
        Map<String, String> found = new LinkedHashMap<>();
        found.put(MODE_CHOOSER, "Ask every time (Chooser)");
        found.put(MODE_DEFAULT, "System Default App");

        for (String pkg : PRIORITY_PKGS) {
            try {
                ApplicationInfo ai = pm.getApplicationInfo(pkg, 0);
                CharSequence lbl = pm.getApplicationLabel(ai);
                found.put(pkg, lbl != null ? lbl.toString() : pkg);
            } catch (Exception ignored) {}
        }

        String[] probes = {"application/zip", "*/*", DocumentsContract.Document.MIME_TYPE_DIR};
        String selfPkg = ctx.getPackageName();
        for (String mime : probes) {
            Intent q = new Intent(Intent.ACTION_VIEW);
            q.setType(mime);
            List<ResolveInfo> ris = pm.queryIntentActivities(q, 0);
            if (ris == null) continue;
            for (ResolveInfo ri : ris) {
                if (ri.activityInfo == null) continue;
                String pkg = ri.activityInfo.packageName;
                if (pkg == null || pkg.equals(selfPkg) || found.containsKey(pkg)) continue;
                CharSequence lbl = ri.loadLabel(pm);
                found.put(pkg, lbl != null ? lbl.toString() : pkg);
            }
        }

        List<AppOption> out = new ArrayList<>();
        for (Map.Entry<String, String> e : found.entrySet()) {
            out.add(new AppOption(e.getKey(), e.getValue()));
        }
        return out;
    }

    public static String resolveLabel(Context ctx, String pkg) {
        if (pkg == null || pkg.isEmpty() || MODE_CHOOSER.equals(pkg)) return "Chooser";
        if (MODE_DEFAULT.equals(pkg)) return "Default App";
        try {
            PackageManager pm = ctx.getPackageManager();
            ApplicationInfo ai = pm.getApplicationInfo(pkg, 0);
            CharSequence lbl = pm.getApplicationLabel(ai);
            return lbl != null ? lbl.toString() : pkg;
        } catch (Exception e) {
            return pkg;
        }
    }

    public static Intent buildFileIntent(Context ctx, Uri fileUri, String mime, String chosenPkg) {
        Intent view = new Intent(Intent.ACTION_VIEW);
        view.setDataAndType(fileUri, mime != null ? mime : "*/*");
        view.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);

        if (chosenPkg != null && !chosenPkg.isEmpty() && !MODE_CHOOSER.equals(chosenPkg) && !MODE_DEFAULT.equals(chosenPkg)) {
            view.setPackage(chosenPkg);
            if (view.resolveActivity(ctx.getPackageManager()) != null) {
                return view;
            }
            view.setPackage(null);
        }
        if (MODE_CHOOSER.equals(chosenPkg)) {
            Intent chooser = Intent.createChooser(view, "Open with");
            chooser.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            return chooser;
        }
        return view;
    }

    public static Intent buildFolderIntent(Context ctx, String customTreeUri, String chosenPkg) {
        PackageManager pm = ctx.getPackageManager();
        if (customTreeUri != null && !customTreeUri.isEmpty()) {
            try {
                Uri tree = Uri.parse(customTreeUri);
                String docId = DocumentsContract.getTreeDocumentId(tree);
                Uri dirUri = DocumentsContract.buildDocumentUriUsingTree(tree, docId);
                Intent dir = new Intent(Intent.ACTION_VIEW);
                dir.setDataAndType(dirUri, DocumentsContract.Document.MIME_TYPE_DIR);
                dir.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);
                if (chosenPkg != null && !MODE_CHOOSER.equals(chosenPkg) && !MODE_DEFAULT.equals(chosenPkg)) {
                    dir.setPackage(chosenPkg);
                    if (dir.resolveActivity(pm) != null) return dir;
                    dir.setPackage(null);
                }
                if (dir.resolveActivity(pm) != null) return dir;
            } catch (Exception ignored) {}
        }
        if (chosenPkg != null && !MODE_CHOOSER.equals(chosenPkg) && !MODE_DEFAULT.equals(chosenPkg)) {
            Intent launch = pm.getLaunchIntentForPackage(chosenPkg);
            if (launch != null) {
                launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                return launch;
            }
        }
        Intent dl = new Intent(DownloadManager.ACTION_VIEW_DOWNLOADS);
        dl.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        return dl;
    }

    public static boolean openAfterDownload(Context ctx, Uri fileUri, String mime) {
        if (fileUri == null) return false;
        SharedPreferences sp = ctx.getSharedPreferences("wirelessup", Context.MODE_PRIVATE);
        if (!sp.getBoolean("auto_open_received", true)) return false;

        long now = System.currentTimeMillis();
        if (now - lastAutoOpenMs < 2500L) return false;
        lastAutoOpenMs = now;

        String chosenPkg = sp.getString("open_app_pkg", MODE_CHOOSER);
        boolean canBgLaunch = Settings.canDrawOverlays(ctx);
        if (!canBgLaunch && !MainActivity.isForeground()) return false;

        try {
            ctx.startActivity(buildFileIntent(ctx, fileUri, mime, chosenPkg));
            return true;
        } catch (Exception e) {
            try {
                ctx.startActivity(buildFolderIntent(ctx, sp.getString("save_tree_uri", ""), chosenPkg));
                return true;
            } catch (Exception ignored) {
                return false;
            }
        }
    }
}
