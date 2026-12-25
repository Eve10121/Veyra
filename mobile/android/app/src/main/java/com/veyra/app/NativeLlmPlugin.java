package com.veyra.app;

import android.util.Log;

import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.Iterator;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * 原生 OpenAI 兼容 SSE 流式请求桥（供离线手机剧场直连任意大模型 API）。
 *
 * 彻底绕过 Android WebView 的 CORS 跨域拦截，不引入任何第三方依赖。
 * 通过 notifyListeners("llmChunk", ...) 逐块回传 delta / done / error 事件。
 */
@CapacitorPlugin(name = "NativeLlm")
public class NativeLlmPlugin extends Plugin {

    private static final String TAG = "VeyraNativeLlm";
    private static final String EVENT_CHUNK = "llmChunk";

    private static final class ActiveStream {
        final AtomicBoolean aborted = new AtomicBoolean(false);
        volatile HttpURLConnection conn;
    }

    private final ConcurrentHashMap<String, ActiveStream> active = new ConcurrentHashMap<>();

    @PluginMethod
    public void stream(PluginCall call) {
        String rawUrl = call.getString("url", "");
        if (rawUrl == null || rawUrl.trim().isEmpty()) {
            call.reject("缺少请求地址 url");
            return;
        }
        String url = rawUrl.trim();
        String body = call.getString("body", "");
        JSObject headersObj = call.getObject("headers", new JSObject());
        String reqId = call.getString("requestId", "");
        if (reqId == null || reqId.trim().isEmpty()) {
            reqId = "mth_" + UUID.randomUUID().toString().replace("-", "").substring(0, 12);
        }
        final String requestId = reqId.trim();

        ActiveStream slot = new ActiveStream();
        active.put(requestId, slot);

        JSObject ack = new JSObject();
        ack.put("started", true);
        ack.put("requestId", requestId);
        call.resolve(ack);

        final boolean rawMode = Boolean.TRUE.equals(call.getBoolean("raw", false));
        Thread worker = new Thread(() -> runStream(requestId, url, headersObj, body, slot, rawMode),
                "veyra-llm-" + requestId);
        worker.setDaemon(true);
        worker.start();
    }

    @PluginMethod
    public void abort(PluginCall call) {
        String reqId = call.getString("requestId", "");
        boolean cancelled = false;
        if (reqId != null && !reqId.trim().isEmpty()) {
            ActiveStream slot = active.get(reqId.trim());
            if (slot != null) {
                slot.aborted.set(true);
                cancelled = true;
                HttpURLConnection conn = slot.conn;
                if (conn != null) {
                    try {
                        conn.disconnect();
                    } catch (Exception ignored) {
                    }
                }
            }
        }
        JSObject ret = new JSObject();
        ret.put("aborted", cancelled);
        call.resolve(ret);
    }

    /**
     * 通用原生 HTTP JSON 请求桥（供 Phase 3 手机离线剧场向电脑端执行增量同步与配置导入，
     * 绕过 WebView 跨源限制，且不附带浏览器 Origin 头）。
     */
    @PluginMethod
    public void request(PluginCall call) {
        String rawUrl = call.getString("url", "");
        if (rawUrl == null || rawUrl.trim().isEmpty()) {
            call.reject("缺少请求地址 url");
            return;
        }
        final String urlStr = rawUrl.trim();
        final String method = call.getString("method", "GET").trim().toUpperCase();
        final JSObject headersObj = call.getObject("headers", new JSObject());
        final String body = call.getString("body", "");

        Thread worker = new Thread(() -> {
            HttpURLConnection conn = null;
            try {
                URL url = new URL(urlStr);
                conn = (HttpURLConnection) url.openConnection();
                conn.setRequestMethod(method);
                conn.setConnectTimeout(15_000);
                conn.setReadTimeout(120_000);
                conn.setDoInput(true);
                boolean hasUa = false;
                if (headersObj != null) {
                    Iterator<String> keys = headersObj.keys();
                    while (keys.hasNext()) {
                        String k = keys.next();
                        String v = headersObj.optString(k, "");
                        if (k != null && !k.trim().isEmpty() && v != null && !v.isEmpty()) {
                            if ("user-agent".equalsIgnoreCase(k.trim())) {
                                hasUa = true;
                            }
                            conn.setRequestProperty(k.trim(), v);
                        }
                    }
                }
                if (!hasUa) {
                    conn.setRequestProperty("User-Agent", "Veyra/1.0");
                }
                if ("POST".equals(method) || "PUT".equals(method)) {
                    conn.setDoOutput(true);
                    byte[] payload = (body == null ? "" : body).getBytes(StandardCharsets.UTF_8);
                    conn.setFixedLengthStreamingMode(payload.length);
                    try (OutputStream out = conn.getOutputStream()) {
                        out.write(payload);
                        out.flush();
                    }
                }
                int status = conn.getResponseCode();
                InputStream stream = status >= 400 ? conn.getErrorStream() : conn.getInputStream();
                StringBuilder sb = new StringBuilder();
                if (stream != null) {
                    try (BufferedReader r = new BufferedReader(
                            new InputStreamReader(stream, StandardCharsets.UTF_8))) {
                        String line;
                        while ((line = r.readLine()) != null) {
                            sb.append(line).append('\n');
                        }
                    }
                }
                JSObject res = new JSObject();
                res.put("status", status);
                res.put("body", sb.toString().trim());
                call.resolve(res);
            } catch (Exception exc) {
                Log.w(TAG, "原生 HTTP 请求异常：" + exc);
                String targetHost = "";
                try {
                    targetHost = new URL(urlStr).getHost();
                } catch (Exception ignored) {
                }
                String detail = exc.getMessage() != null && !exc.getMessage().isEmpty()
                        ? exc.getMessage()
                        : exc.getClass().getSimpleName();
                String prefix = (targetHost != null && !targetHost.isEmpty())
                        ? ("网络请求失败（" + targetHost + "）：")
                        : "网络请求失败：";
                call.reject(prefix + detail);
            } finally {
                if (conn != null) {
                    try {
                        conn.disconnect();
                    } catch (Exception ignored) {
                    }
                }
            }
        }, "veyra-sync-http");
        worker.setDaemon(true);
        worker.start();
    }

    private void runStream(String requestId, String urlStr, JSObject headersObj, String body,
                           ActiveStream slot, boolean rawMode) {
        StringBuilder full = new StringBuilder();
        StringBuilder reasoning = new StringBuilder();
        HttpURLConnection conn = null;
        try {
            URL url = new URL(urlStr);
            conn = (HttpURLConnection) url.openConnection();
            slot.conn = conn;
            conn.setRequestMethod("POST");
            conn.setConnectTimeout(20_000);
            conn.setReadTimeout(300_000);
            conn.setDoInput(true);
            conn.setDoOutput(true);
            conn.setRequestProperty("Content-Type", "application/json; charset=utf-8");
            conn.setRequestProperty("Accept", "text/event-stream, application/json, */*");

            boolean hasUa = false;
            if (headersObj != null) {
                Iterator<String> keys = headersObj.keys();
                while (keys.hasNext()) {
                    String k = keys.next();
                    String v = headersObj.optString(k, "");
                    if (k != null && !k.trim().isEmpty() && v != null && !v.isEmpty()) {
                        if ("user-agent".equalsIgnoreCase(k.trim())) {
                            hasUa = true;
                        }
                        conn.setRequestProperty(k.trim(), v);
                    }
                }
            }
            if (!hasUa) {
                conn.setRequestProperty("User-Agent", "Veyra/1.0");
            }

            long startedAt = System.currentTimeMillis();
            byte[] payload = (body == null ? "" : body).getBytes(StandardCharsets.UTF_8);
            conn.setFixedLengthStreamingMode(payload.length);
            try (OutputStream out = conn.getOutputStream()) {
                out.write(payload);
                out.flush();
            }

            int status = conn.getResponseCode();
            String contentType = conn.getContentType();
            String location = conn.getHeaderField("Location");
            long contentLen = conn.getContentLengthLong();
            if (status >= 400) {
                String errBody = readError(conn.getErrorStream());
                String msg = "模型接口返回错误（HTTP " + status + "）"
                        + (errBody.isEmpty() ? "" : "：" + errBody);
                emitError(requestId, msg);
                return;
            }

            boolean sawToolCalls = false;
            boolean sawSseData = false;
            int totalLines = 0;
            int commentLines = 0;
            String firstComment = "";
            int sseChunkCount = 0;
            StringBuilder sseSample = new StringBuilder();
            StringBuilder nonSseBody = new StringBuilder();
            String streamError = "";

            try (BufferedReader reader = new BufferedReader(
                    new InputStreamReader(conn.getInputStream(), StandardCharsets.UTF_8))) {
                String line;
                while ((line = reader.readLine()) != null) {
                    if (slot.aborted.get()) {
                        break;
                    }
                    totalLines += 1;
                    String trimmed = line.trim();
                    if (trimmed.isEmpty()) {
                        continue;
                    }
                    if (trimmed.startsWith(":")) {
                        commentLines += 1;
                        if (firstComment.isEmpty()) {
                            firstComment = trimmed.length() > 120 ? trimmed.substring(0, 120) : trimmed;
                        }
                        continue;
                    }
                    if (!trimmed.startsWith("data:")) {
                        if (nonSseBody.length() < 65536) {
                            nonSseBody.append(line).append('\n');
                        }
                        continue;
                    }
                    sawSseData = true;
                    String dataStr = trimmed.substring(5).trim();
                    if (rawMode) {
                        emitRawData(requestId, dataStr);
                        if ("[DONE]".equals(dataStr)) {
                            break;
                        }
                        continue;
                    }
                    if ("[DONE]".equals(dataStr)) {
                        break;
                    }
                    sseChunkCount += 1;
                    if (sseSample.length() < 300) {
                        if (sseSample.length() > 0) sseSample.append(" | ");
                        sseSample.append(dataStr.length() > 140 ? dataStr.substring(0, 140) : dataStr);
                    }
                    try {
                        JSONObject chunk = new JSONObject(dataStr);
                        String chunkErr = extractErrorMessage(chunk);
                        if (!chunkErr.isEmpty()) {
                            streamError = chunkErr;
                            break;
                        }
                        if (consumeChoiceChunk(requestId, chunk, full, reasoning)) {
                            sawToolCalls = true;
                        }
                    } catch (Exception ignored) {
                        // 跳过非标准心跳或残缺帧
                    }
                }
            }

            if (rawMode) {
                emitDoneWithReasoning(requestId, "", "", slot.aborted.get());
                return;
            }

            if (!streamError.isEmpty() && full.length() == 0 && reasoning.length() == 0 && !sawToolCalls) {
                emitError(requestId, "模型接口返回错误：" + streamError);
                return;
            }

            if (!slot.aborted.get() && sawSseData && full.length() == 0 && reasoning.length() == 0 && !sawToolCalls) {
                String sample = sseSample.toString().trim();
                emitError(requestId, "模型流式返回了空内容（HTTP " + status + "，共 " + sseChunkCount + " 帧）"
                        + (sample.isEmpty() ? "" : "：" + sample));
                return;
            }

            if (!slot.aborted.get() && !sawSseData && full.length() == 0 && reasoning.length() == 0 && !sawToolCalls) {
                String rawResp = nonSseBody.toString().trim();
                if (!rawResp.isEmpty()) {
                    try {
                        JSONObject parsed = new JSONObject(rawResp);
                        String jsonErr = extractErrorMessage(parsed);
                        if (!jsonErr.isEmpty()) {
                            emitError(requestId, "模型接口返回错误：" + jsonErr);
                            return;
                        }
                        if (consumeChoiceChunk(requestId, parsed, full, reasoning)) {
                            sawToolCalls = true;
                        }
                    } catch (Exception ignored) {
                        // 非 JSON 原始文本，下面给出可读诊断
                    }
                    if (full.length() == 0 && reasoning.length() == 0 && !sawToolCalls) {
                        String snippet = rawResp.replaceAll("\\s+", " ");
                        if (snippet.length() > 220) {
                            snippet = snippet.substring(0, 220) + "…";
                        }
                        emitError(requestId, "模型接口返回了非流式/异常响应：" + snippet);
                        return;
                    }
                } else {
                    long elapsed = Math.max(0L, System.currentTimeMillis() - startedAt);
                    StringBuilder diag = new StringBuilder();
                    diag.append("模型返回了空响应体（HTTP ").append(status)
                            .append("，耗时 ").append(elapsed).append("ms")
                            .append("，请求 ").append(payload.length).append("B")
                            .append("，总行 ").append(totalLines);
                    if (commentLines > 0) {
                        diag.append("，注释行 ").append(commentLines);
                    }
                    if (contentType != null && !contentType.isEmpty()) {
                        diag.append("，CT=").append(contentType);
                    }
                    if (contentLen >= 0) {
                        diag.append("，CL=").append(contentLen);
                    }
                    if (location != null && !location.isEmpty()) {
                        diag.append("，Location=").append(location);
                    }
                    diag.append("）");
                    if (!firstComment.isEmpty()) {
                        diag.append(" 注释：").append(firstComment);
                    }
                    emitError(requestId, diag.toString());
                    return;
                }
            }

            emitDoneWithReasoning(requestId, full.toString(), reasoning.toString(), slot.aborted.get());
        } catch (Exception exc) {
            if (slot.aborted.get()) {
                emitDoneWithReasoning(requestId, full.toString(), reasoning.toString(), true);
            } else {
                Log.w(TAG, "流式请求异常：" + exc);
                emitError(requestId, "网络请求失败：" + exc.getMessage());
            }
        } finally {
            active.remove(requestId);
            if (conn != null) {
                try {
                    conn.disconnect();
                } catch (Exception ignored) {
                }
            }
        }
    }

    private boolean consumeChoiceChunk(String requestId, JSONObject chunk,
                                       StringBuilder full, StringBuilder reasoning) {
        if (chunk == null) {
            return false;
        }
        JSONArray choices = chunk.optJSONArray("choices");
        if (choices == null || choices.length() == 0) {
            return false;
        }
        JSONObject first = choices.optJSONObject(0);
        if (first == null) {
            return false;
        }
        JSONObject delta = first.optJSONObject("delta");
        if (delta == null) {
            delta = first.optJSONObject("message");
        }
        if (delta == null) {
            return false;
        }
        if (!delta.isNull("content")) {
            String piece = delta.optString("content", "");
            if (!piece.isEmpty()) {
                full.append(piece);
                emitDelta(requestId, piece);
            }
        }
        // 思考模型：reasoning_content / reasoning 单独累计，不拼进正文
        String reasoningPiece = delta.isNull("reasoning_content")
                ? "" : delta.optString("reasoning_content", "");
        if (reasoningPiece.isEmpty()) {
            reasoningPiece = delta.isNull("reasoning")
                    ? "" : delta.optString("reasoning", "");
        }
        if (!reasoningPiece.isEmpty()) {
            reasoning.append(reasoningPiece);
            emitReasoning(requestId, reasoningPiece);
        }
        boolean sawTools = false;
        JSONArray toolCalls = delta.optJSONArray("tool_calls");
        if (toolCalls != null && toolCalls.length() > 0) {
            emitToolCalls(requestId, toolCalls.toString());
            sawTools = true;
        } else {
            JSONObject fnCall = delta.optJSONObject("function_call");
            if (fnCall != null) {
                try {
                    JSONObject wrapped = new JSONObject();
                    wrapped.put("index", 0);
                    wrapped.put("function", fnCall);
                    JSONArray arr = new JSONArray();
                    arr.put(wrapped);
                    emitToolCalls(requestId, arr.toString());
                    sawTools = true;
                } catch (Exception ignored) {
                }
            }
        }
        return sawTools;
    }

    private String extractErrorMessage(JSONObject obj) {
        if (obj == null || obj.isNull("error")) {
            return "";
        }
        Object err = obj.opt("error");
        if (err instanceof JSONObject) {
            JSONObject errObj = (JSONObject) err;
            String msg = errObj.optString("message", "").trim();
            if (!msg.isEmpty()) {
                return msg;
            }
            return errObj.toString();
        }
        if (err instanceof String) {
            return ((String) err).trim();
        }
        return "";
    }

    private String readError(InputStream errStream) {
        if (errStream == null) {
            return "";
        }
        try (BufferedReader r = new BufferedReader(
                new InputStreamReader(errStream, StandardCharsets.UTF_8))) {
            StringBuilder sb = new StringBuilder();
            String line;
            while ((line = r.readLine()) != null && sb.length() < 320) {
                sb.append(line);
            }
            return sb.toString().trim();
        } catch (Exception ignored) {
            return "";
        }
    }

    private void emitDelta(String requestId, String text) {
        JSObject ev = new JSObject();
        ev.put("requestId", requestId);
        ev.put("type", "delta");
        ev.put("text", text);
        notifyListeners(EVENT_CHUNK, ev);
    }

    private void emitReasoning(String requestId, String text) {
        JSObject ev = new JSObject();
        ev.put("requestId", requestId);
        ev.put("type", "reasoning");
        ev.put("text", text);
        notifyListeners(EVENT_CHUNK, ev);
    }

    private void emitToolCalls(String requestId, String toolCallsJson) {
        JSObject ev = new JSObject();
        ev.put("requestId", requestId);
        ev.put("type", "tool_calls");
        ev.put("tool_calls", toolCallsJson);
        notifyListeners(EVENT_CHUNK, ev);
    }

    private void emitDone(String requestId, String text, boolean aborted) {
        JSObject ev = new JSObject();
        ev.put("requestId", requestId);
        ev.put("type", "done");
        ev.put("text", text);
        ev.put("aborted", aborted);
        notifyListeners(EVENT_CHUNK, ev);
    }

    private void emitDoneWithReasoning(String requestId, String text, String reasoning, boolean aborted) {
        JSObject ev = new JSObject();
        ev.put("requestId", requestId);
        ev.put("type", "done");
        ev.put("text", text);
        ev.put("reasoning", reasoning == null ? "" : reasoning);
        ev.put("aborted", aborted);
        notifyListeners(EVENT_CHUNK, ev);
    }

    private void emitRawData(String requestId, String data) {
        JSObject ev = new JSObject();
        ev.put("requestId", requestId);
        ev.put("type", "rawData");
        ev.put("data", data);
        notifyListeners(EVENT_CHUNK, ev);
    }

    private void emitError(String requestId, String error) {
        JSObject ev = new JSObject();
        ev.put("requestId", requestId);
        ev.put("type", "error");
        ev.put("error", error);
        notifyListeners(EVENT_CHUNK, ev);
    }

    @Override
    protected void handleOnDestroy() {
        for (ActiveStream slot : active.values()) {
            slot.aborted.set(true);
            HttpURLConnection conn = slot.conn;
            if (conn != null) {
                try {
                    conn.disconnect();
                } catch (Exception ignored) {
                }
            }
        }
        active.clear();
        super.handleOnDestroy();
    }
}
