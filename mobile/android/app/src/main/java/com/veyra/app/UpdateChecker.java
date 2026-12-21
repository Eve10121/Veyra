package com.veyra.app;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.util.Log;
import android.widget.Toast;

import androidx.core.content.FileProvider;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.Locale;

/**
 * 壳的自我更新：问电脑上的 `/api/app/version`，versionCode 比本地大就下载新 APK 并调起系统安装器。
 *
 * 网页那层（chat.html / app.js）本来就是每次从电脑上加载的，不用发版；
 * 只有壳里的原生代码（通知服务、图标、权限）变了才需要这条路。
 */
final class UpdateChecker {

    private static final String TAG = "VeyraUpdate";
    private static final String PREFS = "CapacitorStorage";
    private static final String KEY_URL = "server_url";
    // 进程活着时最多每 5 分钟查一次（以前是 1 小时：电脑刚打完包、手机又在后台挂着时，
    // 回前台那次检查会被节流掉，看起来像「没收到更新推送」）。进程被杀重开时会立刻查。
    private static final long THROTTLE_MS = 5L * 60L * 1000L;
    private static final int LOCAL_TIMEOUT_MS = 3000;
    private static final String GITHUB_LATEST =
            "https://api.github.com/repos/Eve10121/Veyra/releases/latest";
    private static final String GITHUB_WEB_LATEST =
            "https://github.com/Eve10121/Veyra/releases/latest";
    private static final String GITHUB_DOWNLOAD_FMT =
            "https://github.com/Eve10121/Veyra/releases/download/%s/Veyra-%s-android.apk";
    private static final String UA = "Veyra-Android";

    private static long lastCheckAt = 0L;

    static final class Release {
        int versionCode;
        String versionName;
        String notes;
        String url;
    }

    interface OnRelease {
        /** 没有新版本 / 没配地址 / 查失败都回调 null。 */
        void onRelease(Release release);
    }

    interface OnManualResult {
        void onResult(Release release, String message);
    }

    /** 下载进度回调：都在主线程执行。 */
    interface DownloadListener {
        void onProgress(long downloaded, long total);

        void onReady();

        void onError(String message);
    }

    private UpdateChecker() {}

    private static String serverUrl(Context ctx) {
        SharedPreferences sp = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        return sp.getString(KEY_URL, null);
    }

    /**
     * 一行一条的调试记录，写在 cacheDir/update-check.log。
     * （Java 连注释里都认反斜杠加 u 的转义，所以路径一律用正斜杠写。）
     * 这台手机上 logcat 基本读不到（缓冲区只有十几行），排查只能靠这个：
     * `adb shell run-as com.veyra.app cat cache/update-check.log`
     */
    private static void trace(Context ctx, String line) {
        try {
            File file = new File(ctx.getCacheDir(), "update-check.log");
            if (file.length() > 8192) {
                file.delete();
            }
            String stamp = new java.text.SimpleDateFormat("MM-dd HH:mm:ss", java.util.Locale.US)
                    .format(new java.util.Date());
            try (FileOutputStream fos = new FileOutputStream(file, true)) {
                fos.write((stamp + " " + line + "\n").getBytes(StandardCharsets.UTF_8));
            }
        } catch (Exception ignored) {
            // 记不下来也不能影响更新
        }
    }

    static int currentVersionCode(Context ctx) {
        try {
            return ctx.getPackageManager().getPackageInfo(ctx.getPackageName(), 0).versionCode;
        } catch (Exception exc) {
            return 0;
        }
    }

    static String currentVersionName(Context ctx) {
        try {
            return ctx.getPackageManager().getPackageInfo(ctx.getPackageName(), 0).versionName;
        } catch (Exception exc) {
            return "";
        }
    }

    static void check(Activity activity, OnRelease callback) {
        long now = System.currentTimeMillis();
        if (now - lastCheckAt < THROTTLE_MS) {
            return;
        }
        lastCheckAt = now;
        runCheck(activity, (release, message) -> callback.onRelease(release));
    }

    /** 手动检查更新：跳过 5 分钟节流，并返回可读状态文案。 */
    static void checkNow(Activity activity, OnManualResult callback) {
        lastCheckAt = System.currentTimeMillis();
        runCheck(activity, callback);
    }

    private static void runCheck(Activity activity, OnManualResult callback) {
        final Context app = activity.getApplicationContext();
        final String raw = serverUrl(app);
        final int mine = currentVersionCode(app);
        final String mineName = currentVersionName(app);
        trace(app, "check start mine=" + mine + " (" + mineName + ") url=" + raw);
        new Thread(() -> {
            Release found = null;
            String lastErr = "";
            if (raw != null && !raw.trim().isEmpty()) {
                try {
                    String base = Sse.baseUrl(raw);
                    String token = Sse.tokenFrom(raw);
                    trace(app, "parsed base=" + base + " token=" + (token == null ? "null" : "ok"));
                    if (base != null && token != null) {
                        JSONObject obj = getJson(base + "/api/app/version", token, LOCAL_TIMEOUT_MS);
                        trace(app, "version resp=" + obj);
                        if (obj != null && obj.optBoolean("available")) {
                            int code = obj.optInt("versionCode", 0);
                            if (code > mine) {
                                found = new Release();
                                found.versionCode = code;
                                found.versionName = obj.optString("versionName", "");
                                found.notes = obj.optString("notes", "");
                                found.url = obj.optString("url", "/api/app/apk");
                            }
                        }
                    }
                } catch (Exception exc) {
                    trace(app, "local check fail " + exc);
                    Log.w(TAG, "查版本失败：" + exc);
                }
            }
            if (found == null) {
                // 电脑上没托管新包（或还没连电脑）时，退回 GitHub Releases（先 API，限流/失败则走网页重定向免限流）
                try {
                    found = fetchGithub(app);
                } catch (Exception exc) {
                    lastErr = exc.getMessage() != null ? exc.getMessage() : exc.getClass().getSimpleName();
                }
            }
            final Release result = found;
            final String msg;
            if (result != null) {
                msg = "发现新版本 v" + result.versionName;
            } else if (!lastErr.isEmpty()) {
                msg = "检查更新失败：" + lastErr;
            } else {
                msg = "已是最新版本（v" + (mineName.isEmpty() ? "?" : mineName) + " / " + mine + "）";
            }
            trace(app, "check done -> " + msg);
            new Handler(Looper.getMainLooper()).post(() -> callback.onResult(result, msg));
        }, "veyra-update-check").start();
    }

    /** GitHub Releases 兜底：优先 API（含更新日志），遇 403 限流或失败时自动走网页 302 重定向免限流通道。 */
    private static Release fetchGithub(Context app) throws Exception {
        Exception apiErr = null;
        try {
            JSONObject obj = getJson(GITHUB_LATEST, null, 8000);
            if (obj != null && !obj.optBoolean("draft") && !obj.optBoolean("prerelease")) {
                String tag = obj.optString("tag_name", "");
                String current = currentVersionName(app);
                trace(app, "github api latest=" + tag + " current=" + current);
                if (!isNewer(tag, current)) {
                    return null;
                }
                JSONArray assets = obj.optJSONArray("assets");
                String apkUrl = "";
                if (assets != null) {
                    for (int i = 0; i < assets.length(); i++) {
                        JSONObject asset = assets.optJSONObject(i);
                        if (asset == null) {
                            continue;
                        }
                        String name = asset.optString("name", "");
                        if (name.toLowerCase(Locale.US).endsWith(".apk")) {
                            apkUrl = asset.optString("browser_download_url", "");
                            break;
                        }
                    }
                }
                if (!apkUrl.isEmpty()) {
                    Release found = new Release();
                    found.versionCode = 0;
                    found.versionName = tag.replaceFirst("^[vV]", "");
                    found.notes = obj.optString("body", "");
                    found.url = apkUrl;
                    return found;
                }
                trace(app, "github release has no apk asset");
                return null;
            }
        } catch (Exception exc) {
            apiErr = exc;
            trace(app, "github api fail " + exc);
        }

        // api.github.com 在公共 VPN 出口极易触发 403 未认证限流，自动改走 github.com 302 重定向
        try {
            return fetchGithubViaRedirect(app);
        } catch (Exception redirErr) {
            trace(app, "github redirect fail " + redirErr);
            throw (apiErr != null ? apiErr : redirErr);
        }
    }

    /** 免限流兜底：请求 github.com/.../releases/latest 的 302 Location 提取最新 tag。 */
    private static Release fetchGithubViaRedirect(Context app) throws Exception {
        HttpURLConnection conn = (HttpURLConnection) new URL(GITHUB_WEB_LATEST).openConnection();
        conn.setInstanceFollowRedirects(false);
        conn.setRequestMethod("HEAD");
        conn.setRequestProperty("User-Agent", UA);
        conn.setConnectTimeout(8000);
        conn.setReadTimeout(8000);
        try {
            int code = conn.getResponseCode();
            String loc = conn.getHeaderField("Location");
            trace(app, "github redirect status=" + code + " loc=" + loc);
            if (loc == null || loc.isEmpty()) {
                return null;
            }
            int idx = loc.lastIndexOf("/tag/");
            if (idx < 0) {
                return null;
            }
            String tag = loc.substring(idx + 5).trim();
            int q = tag.indexOf('?');
            if (q >= 0) tag = tag.substring(0, q);
            int hash = tag.indexOf('#');
            if (hash >= 0) tag = tag.substring(0, hash);
            String current = currentVersionName(app);
            trace(app, "github redirect latest=" + tag + " current=" + current);
            if (tag.isEmpty() || !isNewer(tag, current)) {
                return null;
            }
            String cleanVer = tag.replaceFirst("^[vV]", "");
            Release found = new Release();
            found.versionCode = 0;
            found.versionName = cleanVer;
            found.notes = "检测到 GitHub 新版本 v" + cleanVer + "（免限流通道），点击立即更新下载安装。";
            found.url = String.format(Locale.US, GITHUB_DOWNLOAD_FMT, tag, cleanVer);
            return found;
        } finally {
            conn.disconnect();
        }
    }

    /** 按数字段比较版本（忽略 v 前缀和非数字分隔），认不出来就当不是新版。 */
    private static boolean isNewer(String latest, String current) {
        int[] a = versionNumbers(latest);
        int[] b = versionNumbers(current);
        if (a.length == 0 || b.length == 0) {
            return false;
        }
        int width = Math.max(a.length, b.length);
        for (int i = 0; i < width; i++) {
            int left = i < a.length ? a[i] : 0;
            int right = i < b.length ? b[i] : 0;
            if (left != right) {
                return left > right;
            }
        }
        return false;
    }

    private static int[] versionNumbers(String text) {
        String raw = text == null ? "" : text.trim().replaceFirst("^[vV]", "");
        String[] parts = raw.split("[^0-9]+");
        int[] out = new int[parts.length];
        int count = 0;
        for (String part : parts) {
            if (part.isEmpty()) {
                continue;
            }
            try {
                out[count++] = Integer.parseInt(part);
            } catch (NumberFormatException ignored) {
                // 跳过异常段，按剩下的数字比
            }
        }
        return Arrays.copyOf(out, count);
    }

    /** 老签名：保留兼容，失败时还是用 Toast。 */
    static void downloadAndInstall(Activity activity, Release release) {
        downloadAndInstall(activity, release, new DownloadListener() {
            @Override
            public void onProgress(long downloaded, long total) {
                // 老调用方不显示进度
            }

            @Override
            public void onReady() {
                // 安装由 downloadAndInstall 统一调起
            }

            @Override
            public void onError(String message) {
                Toast.makeText(activity.getApplicationContext(),
                        message == null ? "下载失败" : message, Toast.LENGTH_LONG).show();
            }
        });
    }

    static void downloadAndInstall(Activity activity, Release release, DownloadListener listener) {
        if (listener == null) {
            return;
        }
        final Context app = activity.getApplicationContext();
        final String raw = serverUrl(app);
        final boolean remote = release != null && release.url != null
                && release.url.startsWith("http");
        final Handler main = new Handler(Looper.getMainLooper());
        if (!remote && raw == null) {
            main.post(() -> listener.onError("还没连接电脑，先回连接页填一下地址"));
            return;
        }
        new Thread(() -> {
            try {
                String url;
                String token = null;
                if (remote) {
                    url = release.url; // GitHub 公开 asset，不需要令牌
                } else {
                    String base = Sse.baseUrl(raw);
                    token = Sse.tokenFrom(raw);
                    if (base == null || token == null) {
                        throw new IllegalStateException("服务器地址没配好");
                    }
                    url = base + release.url;
                }
                File dir = new File(app.getCacheDir(), "update");
                if (!dir.isDirectory() && !dir.mkdirs()) {
                    throw new IllegalStateException("建不了缓存目录");
                }
                File apk = new File(dir, "veyra.apk");
                trace(app, "download start " + url);
                download(url, token, apk, listener, main);
                trace(app, "download ok " + apk.length() + " 字节");
                Log.i(TAG, "新版本已下载：" + apk.length() + " 字节");
                main.post(() -> {
                    listener.onReady();
                    install(activity, apk);
                });
            } catch (Exception exc) {
                trace(app, "download fail " + exc);
                Log.w(TAG, "下载失败：" + exc);
                main.post(() -> listener.onError(readableError(exc)));
            }
        }, "veyra-update-download").start();
    }

    private static String readableError(Exception exc) {
        String message = exc == null ? "" : String.valueOf(exc.getMessage());
        if (message.contains("HTTP 401") || message.contains("HTTP 403")) {
            return "下载被拒绝：令牌可能过期了，回连接页重新连一次电脑";
        }
        if (message.contains("HTTP 404")) {
            return "电脑上还没有可下载的新安装包";
        }
        if (message.contains("timeout") || message.contains("Timeout")) {
            return "下载超时，检查手机和电脑是不是在同一个网络";
        }
        if (message.isEmpty()) {
            return "下载失败，请重试";
        }
        return "下载失败：" + message;
    }

    private static void install(Activity activity, File apk) {
        trace(activity, "install apk=" + apk.length() + " 字节");
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O
                && !activity.getPackageManager().canRequestPackageInstalls()) {
            // 还没允许「安装未知应用」：把用户送到那个开关，回来再点一次更新
            trace(activity, "没有「安装未知应用」权限，跳设置");
            Toast.makeText(activity, "先允许 Veyra 安装应用，再点一次更新", Toast.LENGTH_LONG).show();
            try {
                activity.startActivity(new Intent(
                        Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                        Uri.parse("package:" + activity.getPackageName())));
            } catch (Exception exc) {
                Log.w(TAG, "打不开安装权限页：" + exc);
            }
            return;
        }
        Uri uri = FileProvider.getUriForFile(
                activity, activity.getPackageName() + ".fileprovider", apk);
        Intent it = new Intent(Intent.ACTION_VIEW)
                .setDataAndType(uri, "application/vnd.android.package-archive")
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        trace(activity, "调起系统安装器 " + uri);
        activity.startActivity(it);
    }

    private static JSONObject getJson(String url, String token, int timeoutMs) throws Exception {
        HttpURLConnection conn = (HttpURLConnection) new URL(url).openConnection();
        conn.setRequestProperty("User-Agent", UA);
        conn.setRequestProperty("Accept", "application/vnd.github+json");
        if (token != null) {
            conn.setRequestProperty("X-Auth-Token", token);
        }
        conn.setConnectTimeout(timeoutMs);
        conn.setReadTimeout(timeoutMs);
        try {
            if (conn.getResponseCode() != 200) {
                return null;
            }
            StringBuilder sb = new StringBuilder();
            try (BufferedReader reader = new BufferedReader(
                    new InputStreamReader(conn.getInputStream(), StandardCharsets.UTF_8))) {
                String line;
                while ((line = reader.readLine()) != null) {
                    sb.append(line);
                }
            }
            return new JSONObject(sb.toString());
        } finally {
            conn.disconnect();
        }
    }

    private static void download(String url, String token, File out,
                                 DownloadListener listener, Handler main) throws Exception {
        HttpURLConnection conn = (HttpURLConnection) new URL(url).openConnection();
        conn.setRequestProperty("User-Agent", UA);
        if (token != null && !token.isEmpty()) {
            conn.setRequestProperty("X-Auth-Token", token);
        }
        conn.setConnectTimeout(15000);
        conn.setReadTimeout(60000);
        conn.connect();
        int status = conn.getResponseCode();
        if (status != 200) {
            conn.disconnect();
            throw new IllegalStateException("HTTP " + status);
        }
        long total = conn.getContentLengthLong();
        long downloaded = 0L;
        long lastSentAt = 0L;
        int lastPercent = -1;
        byte[] buffer = new byte[16384];
        int n;
        try (InputStream in = conn.getInputStream();
             FileOutputStream fos = new FileOutputStream(out)) {
            while ((n = in.read(buffer)) > 0) {
                fos.write(buffer, 0, n);
                downloaded += n;
                long now = System.currentTimeMillis();
                int percent = total > 0 ? (int) Math.min(100L, downloaded * 100L / total) : -1;
                boolean finished = total > 0 && downloaded >= total;
                if (now - lastSentAt >= 200L || finished
                        || (percent >= 0 && percent != lastPercent)) {
                    lastSentAt = now;
                    lastPercent = percent;
                    final long done = downloaded;
                    final long size = total;
                    main.post(() -> listener.onProgress(done, size));
                }
            }
        } finally {
            conn.disconnect();
        }
    }
}
