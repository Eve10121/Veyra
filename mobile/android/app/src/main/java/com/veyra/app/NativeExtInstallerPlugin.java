package com.veyra.app;

import android.util.Log;

import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;

/**
 * 手机端直接安装 / 更新 SillyTavern Git 扩展的原生桥。
 *
 * 手机没有 git：把 `.git` 链接换成 GitHub 归档 zip，用 Android 自带的 HttpURLConnection +
 * ZipInputStream 在后台线程下载解压，只保留「离线运行需要的最小文件集」，返回与 PC 后端
 * `/api/theater/extensions/{id}/bundle` 完全同构的 { meta, files }，由前端写进 IndexedDB 后热加载。
 *
 * 零新增 Gradle 依赖；不碰伙伴模式任何东西。
 */
@CapacitorPlugin(name = "NativeExtInstaller")
public class NativeExtInstallerPlugin extends Plugin {

    private static final String TAG = "VeyraExtInstaller";

    private static final int CONNECT_TIMEOUT_MS = 15_000;
    private static final int READ_TIMEOUT_MS = 30_000;
    private static final int MAX_REDIRECTS = 5;
    private static final long MAX_FILE_BYTES = 5L * 1024L * 1024L;
    private static final long MAX_TOTAL_BYTES = 12L * 1024L * 1024L;
    private static final int MAX_FILES = 400;
    private static final String USER_AGENT = "Veyra-Android";

    private static final String[] SKIP_DIRS = {
            ".git", ".github", ".vscode", "node_modules", "__pycache__",
            "src", "docs", "tests", "test", "examples", "backup",
    };

    @PluginMethod
    public void installFromGitUrl(PluginCall call) {
        final String rawUrl = call.getString("url", "");
        final String branch = call.getString("branch", "");
        if (rawUrl == null || rawUrl.trim().isEmpty()) {
            call.reject("缺少扩展仓库链接 url");
            return;
        }

        // 网络与解压一律在后台线程，绝不阻塞主线程
        new Thread(() -> {
            try {
                String repoUrl = rawUrl.trim();
                String base = normalizeRepoBase(repoUrl);
                String repoName = repoNameOf(base);
                byte[] zipBytes = downloadArchive(base, branch);

                Map<String, byte[]> collected = unzipCandidateFiles(zipBytes);
                byte[] manifestBytes = collected.get("manifest.json");
                if (manifestBytes == null) {
                    throw new IllegalStateException("仓库根目录缺少 manifest.json，不是合法的 SillyTavern 扩展");
                }
                JSONObject manifest = new JSONObject(new String(manifestBytes, StandardCharsets.UTF_8));

                String jsRaw = manifest.optString("js", "").trim();
                if (jsRaw.isEmpty()) {
                    throw new IllegalStateException("manifest.json 缺少 js 入口字段");
                }
                String jsPath = stripQuery(jsRaw);
                if (!collected.containsKey(jsPath)) {
                    throw new IllegalStateException("manifest.json 声明的入口文件不存在：" + jsPath);
                }

                String cssRaw = manifest.optString("css", "").trim();
                String cssPath = cssRaw.isEmpty() ? "" : stripQuery(cssRaw);
                if (!cssPath.isEmpty() && !collected.containsKey(cssPath)) {
                    cssPath = "";
                }

                Map<String, String> files = selectFilesForBundle(collected, jsPath, cssPath);
                if (!files.containsKey(jsPath)) {
                    throw new IllegalStateException("入口文件为空或不可读：" + jsPath);
                }

                String extId = extensionIdFrom(repoName);
                JSObject meta = new JSObject();
                meta.put("id", extId);
                meta.put("repo_url", repoUrl);
                meta.put("display_name", manifest.optString("display_name",
                        manifest.optString("name", repoName)));
                meta.put("version", manifest.optString("version", "0.0.0"));
                meta.put("author", manifest.optString("author", ""));
                meta.put("js", jsRaw);
                meta.put("css", cssRaw);
                meta.put("generate_interceptor", manifest.optString("generate_interceptor", ""));
                int order = manifest.optInt("loading_order", 100);
                meta.put("loading_order", order <= 0 ? 100 : order);
                meta.put("enabled", true);
                meta.put("updated_at", System.currentTimeMillis());

                JSObject outFiles = new JSObject();
                for (Map.Entry<String, String> entry : files.entrySet()) {
                    outFiles.put(entry.getKey(), entry.getValue());
                }

                JSObject ret = new JSObject();
                ret.put("meta", meta);
                ret.put("files", outFiles);
                Log.i(TAG, "扩展安装包就绪：" + extId + " files=" + files.size());
                call.resolve(ret);
            } catch (Exception exc) {
                Log.w(TAG, "安装扩展失败", exc);
                String message = exc.getMessage() == null ? exc.toString() : exc.getMessage();
                call.reject("安装失败: " + message);
            }
        }, "veyra-ext-install").start();
    }

    // ── 链接处理 ────────────────────────────────────────────────────────────

    /** 去掉首尾空白、末尾 `/` 与末尾 `.git`，保留 gh-proxy 之类的前缀。 */
    static String normalizeRepoBase(String rawUrl) {
        String url = rawUrl == null ? "" : rawUrl.trim();
        while (url.endsWith("/")) {
            url = url.substring(0, url.length() - 1);
        }
        if (url.toLowerCase(Locale.US).endsWith(".git")) {
            url = url.substring(0, url.length() - 4);
        }
        while (url.endsWith("/")) {
            url = url.substring(0, url.length() - 1);
        }
        return url;
    }

    /** 仓库名：`.../ST-BaiBai-Book` → `ST-BaiBai-Book`。 */
    static String repoNameOf(String base) {
        String clean = normalizeRepoBase(base);
        int idx = clean.lastIndexOf('/');
        String name = idx >= 0 ? clean.substring(idx + 1) : clean;
        return name.isEmpty() ? "extension" : name;
    }

    /** 稳定 id：小写、非字母数字转 `-`、压缩重复的连字符。 */
    static String extensionIdFrom(String repoName) {
        String lowered = repoName == null ? "" : repoName.toLowerCase(Locale.US);
        StringBuilder sb = new StringBuilder();
        boolean lastDash = false;
        for (int i = 0; i < lowered.length(); i++) {
            char c = lowered.charAt(i);
            boolean ok = (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9');
            if (ok) {
                sb.append(c);
                lastDash = false;
            } else if (!lastDash && sb.length() > 0) {
                sb.append('-');
                lastDash = true;
            }
        }
        String id = sb.toString();
        while (id.endsWith("-")) {
            id = id.substring(0, id.length() - 1);
        }
        if (id.length() > 80) {
            id = id.substring(0, 80);
        }
        return id.isEmpty() ? "extension" : id;
    }

    private static List<String> candidateZipUrls(String base, String branch) {
        List<String> urls = new ArrayList<>();
        String cleanBranch = branch == null ? "" : branch.trim();
        if (base.toLowerCase(Locale.US).endsWith(".zip")) {
            urls.add(base);
            return urls;
        }
        if (!cleanBranch.isEmpty()) {
            urls.add(base + "/archive/refs/heads/" + cleanBranch + ".zip");
        }
        urls.add(base + "/archive/refs/heads/main.zip");
        urls.add(base + "/archive/refs/heads/master.zip");
        return urls;
    }

    private byte[] downloadArchive(String base, String branch) throws IOException {
        IOException last = null;
        for (String candidate : candidateZipUrls(base, branch)) {
            try {
                byte[] data = httpGetFollowRedirects(candidate);
                if (data != null && data.length > 0) {
                    return data;
                }
            } catch (IOException exc) {
                last = exc;
                Log.w(TAG, "下载失败，换下一个候选：" + candidate, exc);
            }
        }
        if (last != null) {
            throw last;
        }
        throw new IOException("无法下载扩展压缩包（main / master 都不通）");
    }

    /** 手动跟随最多 5 次重定向（HttpURLConnection 对跨协议跳转不可靠，自己处理更稳）。 */
    private byte[] httpGetFollowRedirects(String urlStr) throws IOException {
        String current = urlStr;
        for (int hop = 0; hop <= MAX_REDIRECTS; hop++) {
            HttpURLConnection conn = null;
            try {
                conn = (HttpURLConnection) new URL(current).openConnection();
                conn.setInstanceFollowRedirects(false);
                conn.setConnectTimeout(CONNECT_TIMEOUT_MS);
                conn.setReadTimeout(READ_TIMEOUT_MS);
                conn.setRequestProperty("User-Agent", USER_AGENT);
                conn.setRequestProperty("Accept", "application/zip,application/octet-stream,*/*");

                int status = conn.getResponseCode();
                if (status == 301 || status == 302 || status == 303 || status == 307 || status == 308) {
                    String location = conn.getHeaderField("Location");
                    if (location == null || location.trim().isEmpty()) {
                        throw new IOException("重定向缺少 Location（HTTP " + status + "）");
                    }
                    current = new URL(new URL(current), location.trim()).toString();
                    continue;
                }
                if (status >= 400) {
                    throw new IOException("HTTP " + status + "（" + current + "）");
                }
                try (InputStream in = conn.getInputStream()) {
                    ByteArrayOutputStream buffer = new ByteArrayOutputStream();
                    byte[] chunk = new byte[16 * 1024];
                    int read;
                    while ((read = in.read(chunk)) != -1) {
                        buffer.write(chunk, 0, read);
                        if (buffer.size() > MAX_TOTAL_BYTES) {
                            throw new IOException("扩展压缩包超过 12 MB 上限");
                        }
                    }
                    return buffer.toByteArray();
                }
            } finally {
                if (conn != null) {
                    conn.disconnect();
                }
            }
        }
        throw new IOException("重定向次数过多（限额 " + MAX_REDIRECTS + "）");
    }

    // ── 解压与文件筛选 ──────────────────────────────────────────────────────

    /** 剥掉 GitHub 归档的顶层目录，返回相对路径；不合法返回 null。 */
    static String relativeEntryPath(String entryName) {
        if (entryName == null) {
            return null;
        }
        String name = entryName.replace('\\', '/');
        if (name.startsWith("/")) {
            return null;
        }
        int slash = name.indexOf('/');
        if (slash < 0) {
            return null; // 顶层只有目录，文件不会直接在最外层
        }
        String rel = name.substring(slash + 1);
        if (rel.isEmpty() || rel.endsWith("/")) {
            return null;
        }
        for (String part : rel.split("/")) {
            if ("..".equals(part) || ".".equals(part)) {
                return null;
            }
        }
        return rel;
    }

    static boolean shouldSkipDirectory(String relPath) {
        String[] parts = relPath.split("/");
        for (int i = 0; i < parts.length - 1; i++) {
            for (String skip : SKIP_DIRS) {
                if (skip.equals(parts[i])) {
                    return true;
                }
            }
        }
        return false;
    }

    static boolean isTextSuffix(String relPath) {
        String lower = relPath.toLowerCase(Locale.US);
        return lower.endsWith(".js") || lower.endsWith(".mjs")
                || lower.endsWith(".css") || lower.endsWith(".json");
    }

    /** 流式解压，只保留文本类候选文件（带单文件 5 MB / 总计 12 MB / 数量上限）。 */
    private Map<String, byte[]> unzipCandidateFiles(byte[] zipBytes) throws IOException {
        Map<String, byte[]> out = new LinkedHashMap<>();
        long total = 0;
        try (ZipInputStream zis = new ZipInputStream(new java.io.ByteArrayInputStream(zipBytes))) {
            ZipEntry entry;
            byte[] chunk = new byte[16 * 1024];
            while ((entry = zis.getNextEntry()) != null) {
                if (entry.isDirectory()) {
                    continue;
                }
                String rel = relativeEntryPath(entry.getName());
                if (rel == null || shouldSkipDirectory(rel)) {
                    continue;
                }
                if (!isTextSuffix(rel) && !"manifest.json".equals(rel)) {
                    continue;
                }
                if (out.size() >= MAX_FILES) {
                    break;
                }
                ByteArrayOutputStream item = new ByteArrayOutputStream();
                long written = 0;
                int read;
                boolean tooBig = false;
                while ((read = zis.read(chunk)) != -1) {
                    written += read;
                    if (written > MAX_FILE_BYTES) {
                        tooBig = true;
                        break;
                    }
                    item.write(chunk, 0, read);
                }
                if (tooBig) {
                    Log.w(TAG, "跳过超大文件：" + rel);
                    continue;
                }
                if (total + written > MAX_TOTAL_BYTES) {
                    Log.w(TAG, "候选文件总量超限，停止解压");
                    break;
                }
                total += written;
                out.put(rel, item.toByteArray());
            }
        }
        return out;
    }

    /** manifest + 入口 js/css + 入口同目录静态资源。 */
    private Map<String, String> selectFilesForBundle(Map<String, byte[]> collected,
                                                     String jsPath, String cssPath) {
        Map<String, String> out = new LinkedHashMap<>();
        String jsDir = parentDir(jsPath);
        for (Map.Entry<String, byte[]> entry : collected.entrySet()) {
            String rel = entry.getKey();
            boolean keep = "manifest.json".equals(rel) || rel.equals(jsPath)
                    || (!cssPath.isEmpty() && rel.equals(cssPath))
                    || (parentDir(rel).equals(jsDir) && isTextSuffix(rel));
            if (!keep) {
                continue;
            }
            String text = new String(entry.getValue(), StandardCharsets.UTF_8);
            if (text.isEmpty()) {
                continue;
            }
            out.put(rel, text);
        }
        return out;
    }

    private static String parentDir(String relPath) {
        int idx = relPath.lastIndexOf('/');
        return idx < 0 ? "" : relPath.substring(0, idx);
    }

    /** 剥掉 `?ver=1.3.5` / `#frag` 与前导斜杠。 */
    static String stripQuery(String raw) {
        String value = raw == null ? "" : raw.trim();
        int q = value.indexOf('?');
        if (q >= 0) {
            value = value.substring(0, q);
        }
        int h = value.indexOf('#');
        if (h >= 0) {
            value = value.substring(0, h);
        }
        while (value.startsWith("/")) {
            value = value.substring(1);
        }
        return value;
    }
}
