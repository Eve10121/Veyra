package com.veyra.app;

import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

import org.json.JSONObject;

import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;

/**
 * 局域网自动发现：电脑那边每 3 秒往 udp/47667 广播一次
 * {"app":"veyra","url":"http://192.168.x.x:8766/?t=…"}（见 services/remote_access.py）。
 * 手机在同一 Wi-Fi 下收到就能直接连，不用再从电脑上复制地址。
 *
 * 走 Capacitor 插件而不是 addJavascriptInterface：后者在 Bridge 还没建好 WebView 时
 * 调用会静默失败（2026-11-19 实测：v14 的按钮一直不出现）。
 */
@CapacitorPlugin(name = "LanFinder")
public class LanFinderPlugin extends Plugin {

    static final int LAN_ADVERT_PORT = 47667;

    @PluginMethod
    public void find(PluginCall call) {
        new Thread(() -> {
            String url = listen(4500);
            JSObject ret = new JSObject();
            ret.put("url", url);
            call.resolve(ret);
        }, "lan-find").start();
    }

    private String listen(int timeoutMs) {
        DatagramSocket sock = null;
        try {
            sock = new DatagramSocket(null);
            sock.setReuseAddress(true);
            sock.bind(new InetSocketAddress(LAN_ADVERT_PORT));
            sock.setSoTimeout(timeoutMs);
            byte[] buf = new byte[2048];
            long deadline = System.currentTimeMillis() + timeoutMs;
            while (System.currentTimeMillis() < deadline) {
                DatagramPacket packet = new DatagramPacket(buf, buf.length);
                sock.receive(packet);
                String text = new String(packet.getData(), 0, packet.getLength(),
                        StandardCharsets.UTF_8);
                JSONObject obj = new JSONObject(text);
                if ("veyra".equals(obj.optString("app"))) {
                    android.util.Log.i("Veyra", "局域网发现成功：" + obj.optString("lan_ip"));
                    return obj.optString("url");
                }
            }
            android.util.Log.i("Veyra", "局域网发现超时：没收到广播");
        } catch (Exception exc) {
            android.util.Log.w("Veyra", "局域网查找失败：" + exc);
        } finally {
            if (sock != null) {
                sock.close();
            }
        }
        return "";
    }
}
