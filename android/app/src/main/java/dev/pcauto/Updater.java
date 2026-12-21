package dev.pcauto;

import android.app.DownloadManager;
import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import android.os.Build;
import android.os.Environment;

import org.json.JSONObject;

/**
 * Update checks and APK install for the phone app.
 *
 * The PC serves the newest APK at {@code /api/update/apk}; we hand the download
 * to {@link DownloadManager} (no FileProvider needed) and then fire the package
 * installer, so an installed copy updates itself without a sideload dance.
 */
public final class Updater {

    public static final String VERSION = "1.2.2";

    private Updater() {
    }

    /** Ask the PC which release it knows about. */
    public static JSONObject check(String baseUrl, String token) throws Exception {
        return Api.getJson(baseUrl + "/api/update", token);
    }

    public static boolean isNewer(String candidate, String current) {
        String[] a = candidate.replaceAll("[^0-9.]", "").split("\\.");
        String[] b = current.replaceAll("[^0-9.]", "").split("\\.");
        int length = Math.max(a.length, b.length);
        for (int i = 0; i < length; i++) {
            int left = i < a.length && !a[i].isEmpty() ? Integer.parseInt(a[i]) : 0;
            int right = i < b.length && !b[i].isEmpty() ? Integer.parseInt(b[i]) : 0;
            if (left != right) {
                return left > right;
            }
        }
        return false;
    }

    /** Queue the APK download; returns the DownloadManager id. */
    public static long download(Context context, String baseUrl, String token, String version) {
        Uri uri = Uri.parse(baseUrl + "/api/update/apk");
        DownloadManager.Request request = new DownloadManager.Request(uri);
        request.addRequestHeader("Authorization", "Bearer " + token);
        request.setTitle("PC Auto " + version);
        request.setDescription("Updating the PC Auto phone app");
        request.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
        request.setMimeType("application/vnd.android.package-archive");
        request.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS,
                "PC-Auto-" + version + ".apk");
        DownloadManager manager = (DownloadManager) context.getSystemService(Context.DOWNLOAD_SERVICE);
        return manager.enqueue(request);
    }

    /** Open the installer for a finished download. */
    public static void install(Context context, long downloadId) {
        DownloadManager manager = (DownloadManager) context.getSystemService(Context.DOWNLOAD_SERVICE);
        Uri apk = manager.getUriForDownloadedFile(downloadId);
        if (apk == null) {
            return;
        }
        Intent intent = new Intent(Intent.ACTION_VIEW);
        intent.setDataAndType(apk, "application/vnd.android.package-archive");
        intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);
        if (Build.VERSION.SDK_INT >= 26) {
            // The user still has to allow installs from this app once.
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        }
        context.startActivity(intent);
    }
}
