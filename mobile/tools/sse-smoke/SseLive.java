package com.veyra.app;

import java.net.HttpURLConnection;
import java.net.URL;

/**
 * 拿真实的 Veyra 服务端验一遍通知服务的前半段：
 * 从「带 ?t= 的整条地址」拆出事件流地址和令牌 → 带 X-Auth-Token 连上去 → 确认是 200 且长连接能一直挂着。
 *
 *   java -cp tools/sse-smoke/out com.veyra.app.SseLive "http://127.0.0.1:8765/?t=<token>"
 *
 * 注意不能靠读超时判断：服务端每 3 秒发一个 `: ping`，readLine 永远能返回，
 * 所以这里开个线程读 8 秒，看它在这 8 秒里有没有提前断掉。
 */
public final class SseLive {

    private static final long WINDOW_MS = 8000L;

    public static void main(String[] args) throws Exception {
        if (args.length < 1) {
            System.err.println("用法：SseLive <带 ?t= 的地址>");
            System.exit(1);
        }
        String raw = args[0];
        String events = Sse.eventsUrl(raw);
        String token = Sse.tokenFrom(raw);
        System.out.println("events = " + events);
        System.out.println("token  = " + (token == null ? "null"
                : token.substring(0, Math.min(4, token.length())) + "…（" + token.length() + " 字）"));
        if (events == null || token == null) {
            fail("地址解析失败");
        }

        HttpURLConnection conn = (HttpURLConnection) new URL(events).openConnection();
        conn.setRequestProperty("X-Auth-Token", token);
        conn.setRequestProperty("Accept", "text/event-stream");
        conn.setConnectTimeout(5000);
        conn.setReadTimeout(0); // 长连接：不设读超时（服务端每 3 秒有 ping）
        conn.connect();
        int code = conn.getResponseCode();
        System.out.println("HTTP " + code);
        if (code != 200) {
            fail("不是 200：服务端不认这个令牌？");
        }

        final boolean[] alive = {true};
        final String[] why = {""};
        Thread reader = new Thread(() -> {
            try {
                Sse.read(conn.getInputStream(), data -> System.out.println("frame: " + data));
                alive[0] = false;
                why[0] = "服务端主动关了流";
            } catch (Exception exc) {
                alive[0] = false;
                why[0] = exc.toString();
            }
        }, "sse-live-reader");
        reader.setDaemon(true);
        reader.start();

        Thread.sleep(WINDOW_MS);
        if (!alive[0]) {
            fail("连接在 " + WINDOW_MS + " 毫秒内断了：" + why[0]);
        }
        System.out.println(WINDOW_MS + " 毫秒内连接一直挂着（只有 : ping 保活帧）—— 正常");
        conn.disconnect();
        reader.join(1500);
        System.out.println("OK");
    }

    private static void fail(String message) {
        System.err.println(message);
        System.exit(1);
    }
}
