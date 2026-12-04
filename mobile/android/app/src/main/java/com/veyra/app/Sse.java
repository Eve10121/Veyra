package com.veyra.app;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.util.function.Consumer;

/**
 * SSE 的两个纯 Java 小工具：从「带 ?t= 的整条地址」里拆出事件流地址和令牌，
 * 以及按行分帧读取事件流。
 *
 * 单独拆出来是为了能在桌面 JVM 上直接跑（见 tools/sse-smoke），
 * 不用装到手机上才发现通知永远不响。
 */
final class Sse {

    private Sse() {}

    /** `https://host/?t=xxx` → `https://host`；地址不合法返回 null。 */
    static String baseUrl(String rawUrl) {
        try {
            URI uri = new URI(rawUrl.trim());
            String scheme = uri.getScheme();
            String authority = uri.getAuthority();
            if (scheme == null || authority == null || scheme.isEmpty()) {
                return null;
            }
            if (!"http".equalsIgnoreCase(scheme) && !"https".equalsIgnoreCase(scheme)) {
                return null;
            }
            return scheme + "://" + authority;
        } catch (Exception exc) {
            return null;
        }
    }

    /** `https://host/?t=xxx` → `https://host/api/events`；地址不合法返回 null。 */
    static String eventsUrl(String rawUrl) {
        String base = baseUrl(rawUrl);
        return base == null ? null : base + "/api/events";
    }

    /** 取查询串里的 `t`；没有就返回 null。 */
    static String tokenFrom(String rawUrl) {
        try {
            String query = new URI(rawUrl.trim()).getQuery();
            if (query == null) {
                return null;
            }
            for (String part : query.split("&")) {
                int eq = part.indexOf('=');
                if (eq > 0 && "t".equals(part.substring(0, eq))) {
                    String value = part.substring(eq + 1).trim();
                    return value.isEmpty() ? null : value;
                }
            }
        } catch (Exception exc) {
            return null;
        }
        return null;
    }

    /** 一直读到流结束；每凑满一帧就回调一次 data 文本（多行 data 用 \n 连）。 */
    static void read(InputStream in, Consumer<String> onData) throws IOException {
        BufferedReader reader = new BufferedReader(
                new InputStreamReader(in, StandardCharsets.UTF_8));
        StringBuilder data = new StringBuilder();
        String line;
        while ((line = reader.readLine()) != null) {
            if (line.isEmpty()) {
                if (data.length() > 0) {
                    onData.accept(data.toString());
                    data.setLength(0);
                }
            } else if (line.startsWith("data:")) {
                if (data.length() > 0) {
                    data.append('\n');
                }
                data.append(line.substring(5).trim());
            }
            // ":" 开头的是注释帧（服务端每 3 秒一个 ping），忽略
        }
    }
}
