package com.veyra.app;

import java.net.HttpURLConnection;
import java.net.URL;
import java.util.ArrayList;
import java.util.List;

/**
 * 桌面 JVM 上的 SSE 冒烟测试：不碰 Android，只验证 Sse.read 能正确分帧和按 UTF-8 解码。
 *
 *   node tools/sse-smoke/server.mjs 18099
 *   javac -encoding UTF-8 -d tools/sse-smoke/out app/src/main/java/com/veyra/app/Sse.java tools/sse-smoke/SseSmoke.java
 *   java -cp tools/sse-smoke/out com.veyra.app.SseSmoke http://127.0.0.1:18099/api/events
 */
public final class SseSmoke {

    public static void main(String[] args) throws Exception {
        // 先验纯解析（不需要网络）
        checkParse();

        String url = args.length > 0 ? args[0] : "http://127.0.0.1:18099/api/events";
        HttpURLConnection conn = (HttpURLConnection) new URL(url).openConnection();
        conn.setRequestProperty("X-Auth-Token", "smoke");
        conn.setRequestProperty("Accept", "text/event-stream");
        conn.setConnectTimeout(3000);
        conn.setReadTimeout(5000);
        conn.connect();
        System.out.println("HTTP " + conn.getResponseCode());

        final List<String> frames = new ArrayList<>();
        Sse.read(conn.getInputStream(), frames::add);
        conn.disconnect();

        System.out.println("frames=" + frames.size());
        for (int i = 0; i < frames.size(); i++) {
            System.out.println("  " + (i + 1) + ": " + frames.get(i));
        }

        // 冒号注释帧不算，单行 data 各一帧，多行 data 合成一帧，中文要原样出来
        String[] want = {
                "{\"type\":\"status\",\"state\":\"thinking\"}",
                "{\"type\":\"reply\",\"text\":\"你好呀\"}",
                "{\"type\":\"reply\",\n\"text\":\"多行\"}",
        };
        if (frames.size() != want.length) {
            fail("期望 " + want.length + " 帧，实际 " + frames.size());
        }
        for (int i = 0; i < want.length; i++) {
            if (!want[i].equals(frames.get(i))) {
                fail("第 " + (i + 1) + " 帧不对：\n  期望 " + want[i] + "\n  实际 " + frames.get(i));
            }
        }
        System.out.println("OK");
    }

    private static void checkParse() {
        expect("https://example-host.tail000000.ts.net/?t=abc", "https://example-host.tail000000.ts.net/api/events", "abc");
        expect("http://192.168.10.10:8766/?t=x&y=2", "http://192.168.10.10:8766/api/events", "x");
        expect("http://100.64.0.10:8766/?a=1&t=zz", "http://100.64.0.10:8766/api/events", "zz");
        if (Sse.eventsUrl("not a url") != null) {
            fail("坏地址应该返回 null");
        }
        if (Sse.tokenFrom("https://host/") != null) {
            fail("没有 t 参数应该返回 null");
        }
        System.out.println("parse OK");
    }

    private static void expect(String raw, String wantEvents, String wantToken) {
        String events = Sse.eventsUrl(raw);
        String token = Sse.tokenFrom(raw);
        if (!wantEvents.equals(events)) {
            fail("eventsUrl(" + raw + ") = " + events + "，期望 " + wantEvents);
        }
        if (!wantToken.equals(token)) {
            fail("tokenFrom(" + raw + ") = " + token + "，期望 " + wantToken);
        }
    }

    private static void fail(String message) {
        System.err.println(message);
        System.exit(1);
    }
}
