package com.veyra.app;

import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Log;

import java.net.HttpURLConnection;
import java.net.URI;
import java.net.URL;
import java.util.Locale;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * 局域网 / 远程地址自动探活与无感切换。
 *
 * 复用连接页已有的 CapacitorStorage 键位：
 * - server_url_lan：局域网地址（在家优先）
 * - server_url_ts：远程地址（Tailscale 或自建 HTTPS）
 * - server_url：当前生效地址（供 WebView、通知服务、更新器共用）
 */
final class EndpointSwitcher {

    private static final String TAG = "VeyraSwitch";
    static final String ACTION_ENDPOINT_CHANGED = "com.veyra.app.ACTION_ENDPOINT_CHANGED";
    static final String EXTRA_URL = "url";
    static final String EXTRA_KIND = "kind";

    static final String PREFS = "CapacitorStorage";
    static final String KEY_ACTIVE = "server_url";
    static final String KEY_LAN = "server_url_lan";
    static final String KEY_REMOTE = "server_url_ts";

    static final String KIND_LAN = "lan";
    static final String KIND_REMOTE = "remote";

    private static final int PROBE_TIMEOUT_MS = 1500;
    private static final long RESUME_DEBOUNCE_MS = 10_000L;
    private static final long NETWORK_SETTLE_MS = 600L;

    static final class Choice {
        final String url;
        final String kind;

        Choice(String url, String kind) {
            this.url = url;
            this.kind = kind;
        }
    }

    interface Listener {
        /** 在主线程回调：已探出可用地址；savedChanged 表示 server_url 刚发生变更。 */
        void onEndpointReady(Choice choice, boolean savedChanged);
    }

    private final Context appContext;
    private final Listener listener;
    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private final AtomicBoolean probing = new AtomicBoolean(false);

    private ConnectivityManager connectivityManager;
    private ConnectivityManager.NetworkCallback networkCallback;
    private boolean registered = false;

    private volatile long lastSuccessAt = 0L;
    private volatile boolean networkChanged = true;
    private volatile int lastTransportMask = -1;

    private final Runnable debouncedNetworkProbe = () -> probeAsync(true, "network");

    EndpointSwitcher(Context context, Listener listener) {
        this.appContext = context.getApplicationContext();
        this.listener = listener;
        ensureMigrated(appContext);
    }

    /** 旧版只存了 server_url 时，按网段自动归入局域网或远程槽位。 */
    static void ensureMigrated(Context context) {
        SharedPreferences sp = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        String lan = trimOrEmpty(sp.getString(KEY_LAN, null));
        String remote = trimOrEmpty(sp.getString(KEY_REMOTE, null));
        String active = trimOrEmpty(sp.getString(KEY_ACTIVE, null));
        if (lan.isEmpty() && remote.isEmpty() && !active.isEmpty()) {
            String targetKey = KIND_LAN.equals(classifyKind(active)) ? KEY_LAN : KEY_REMOTE;
            sp.edit().putString(targetKey, active).apply();
            Log.i(TAG, "迁移旧 server_url 到 " + targetKey);
        }
    }

    /**
     * 判断地址属于局域网还是远程：
     * - 192.168.* / 10.* / 172.16-31.* / 127.* / localhost → lan
     * - 100.64.0.0/10（Tailscale CGNAT）/ .ts.net / 公网域名 → remote
     */
    static String classifyKind(String rawUrl) {
        String text = trimOrEmpty(rawUrl);
        if (text.isEmpty()) {
            return KIND_LAN;
        }
        try {
            String host = new URI(text).getHost();
            if (host == null) {
                return KIND_LAN;
            }
            host = host.trim().toLowerCase(Locale.US);
            if (host.startsWith("[") && host.endsWith("]")) {
                host = host.substring(1, host.length() - 1);
            }
            if ("localhost".equals(host) || "::1".equals(host)) {
                return KIND_LAN;
            }
            if (host.endsWith(".ts.net")) {
                return KIND_REMOTE;
            }
            int[] ipv4 = parseIpv4(host);
            if (ipv4 != null) {
                int a = ipv4[0];
                int b = ipv4[1];
                if (a == 10 || a == 127 || (a == 192 && b == 168)
                        || (a == 172 && b >= 16 && b <= 31)) {
                    return KIND_LAN;
                }
                if (a == 100 && b >= 64 && b <= 127) {
                    return KIND_REMOTE;
                }
                return KIND_REMOTE;
            }
            return KIND_REMOTE;
        } catch (Exception ignored) {
            return KIND_LAN;
        }
    }

    private static int[] parseIpv4(String host) {
        String[] parts = host.split("\\.");
        if (parts.length != 4) {
            return null;
        }
        int[] out = new int[4];
        for (int i = 0; i < 4; i++) {
            try {
                int v = Integer.parseInt(parts[i]);
                if (v < 0 || v > 255) {
                    return null;
                }
                out[i] = v;
            } catch (NumberFormatException exc) {
                return null;
            }
        }
        return out;
    }

    void startMonitoring() {
        if (registered) {
            return;
        }
        try {
            ConnectivityManager cm = (ConnectivityManager)
                    appContext.getSystemService(Context.CONNECTIVITY_SERVICE);
            if (cm == null) {
                return;
            }
            connectivityManager = cm;
            lastTransportMask = currentTransportMask(cm);
            networkCallback = new ConnectivityManager.NetworkCallback() {
                @Override
                public void onAvailable(Network network) {
                    scheduleNetworkProbe("available");
                }

                @Override
                public void onLost(Network network) {
                    scheduleNetworkProbe("lost");
                }

                @Override
                public void onCapabilitiesChanged(Network network, NetworkCapabilities caps) {
                    int mask = transportMask(caps);
                    if (mask != lastTransportMask) {
                        lastTransportMask = mask;
                        scheduleNetworkProbe("transport");
                    }
                }
            };
            cm.registerDefaultNetworkCallback(networkCallback);
            registered = true;
        } catch (SecurityException exc) {
            Log.w(TAG, "缺少网络状态权限，跳过自动网络监听：" + exc);
        } catch (Exception exc) {
            Log.w(TAG, "注册网络监听失败：" + exc);
        }
    }

    void stopMonitoring() {
        mainHandler.removeCallbacks(debouncedNetworkProbe);
        if (registered && connectivityManager != null && networkCallback != null) {
            try {
                connectivityManager.unregisterNetworkCallback(networkCallback);
            } catch (Exception ignored) {
                // 已经注销
            }
        }
        registered = false;
        networkCallback = null;
    }

    private void scheduleNetworkProbe(String reason) {
        networkChanged = true;
        mainHandler.removeCallbacks(debouncedNetworkProbe);
        mainHandler.postDelayed(debouncedNetworkProbe, NETWORK_SETTLE_MS);
        Log.d(TAG, "网络变化（" + reason + "），准备重新探活");
    }

    /** 回前台时调用：距上次成功不足 10 秒且网络未变则跳过。 */
    void probeOnResume() {
        long elapsed = SystemClock.elapsedRealtime() - lastSuccessAt;
        if (!networkChanged && lastSuccessAt > 0L && elapsed < RESUME_DEBOUNCE_MS) {
            return;
        }
        probeAsync(false, "resume");
    }

    void probeAsync(boolean force, String reason) {
        if (!force && !networkChanged && lastSuccessAt > 0L
                && (SystemClock.elapsedRealtime() - lastSuccessAt) < RESUME_DEBOUNCE_MS) {
            return;
        }
        if (!probing.compareAndSet(false, true)) {
            return;
        }
        new Thread(() -> {
            try {
                ensureMigrated(appContext);
                SharedPreferences sp = appContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
                String lan = trimOrEmpty(sp.getString(KEY_LAN, null));
                String remote = trimOrEmpty(sp.getString(KEY_REMOTE, null));
                String current = trimOrEmpty(sp.getString(KEY_ACTIVE, null));
                if (lan.isEmpty() && remote.isEmpty()) {
                    return;
                }
                Choice best = raceProbe(lan, remote);
                if (best == null) {
                    Log.d(TAG, "探活结束（" + reason + "）：两条地址均不可达，保持当前地址");
                    return;
                }
                lastSuccessAt = SystemClock.elapsedRealtime();
                networkChanged = false;

                boolean savedChanged = !best.url.equals(current);
                if (savedChanged) {
                    sp.edit().putString(KEY_ACTIVE, best.url).apply();
                    Log.i(TAG, "自动切源（" + reason + "）→ " + best.kind);
                    notifyEndpointChanged(best);
                }
                if (listener != null) {
                    mainHandler.post(() -> listener.onEndpointReady(best, savedChanged));
                }
            } finally {
                probing.set(false);
            }
        }, "veyra-endpoint-probe").start();
    }

    private void notifyEndpointChanged(Choice choice) {
        Intent broadcast = new Intent(ACTION_ENDPOINT_CHANGED);
        broadcast.setPackage(appContext.getPackageName());
        broadcast.putExtra(EXTRA_URL, choice.url);
        broadcast.putExtra(EXTRA_KIND, choice.kind);
        try {
            appContext.sendBroadcast(broadcast);
        } catch (Exception exc) {
            Log.w(TAG, "发送切源广播失败：" + exc);
        }
        VeyraNotifyService.notifyEndpointChanged(appContext);
    }

    /**
     * 并发探活，优先局域网：
     * - 两条都配了时同时发起 /api/health 请求；
     * - 局域网 1.5s 内返回 200 立刻选局域网；
     * - 局域网失败或超时后再看远程结果，避免在家误切远程。
     */
    private Choice raceProbe(String lan, String remote) {
        boolean hasLan = !lan.isEmpty();
        boolean hasRemote = !remote.isEmpty();
        if (hasLan && !hasRemote) {
            return checkHealth(lan) ? new Choice(lan, KIND_LAN) : null;
        }
        if (!hasLan && hasRemote) {
            return checkHealth(remote) ? new Choice(remote, KIND_REMOTE) : null;
        }

        final AtomicBoolean lanOk = new AtomicBoolean(false);
        final AtomicBoolean remoteOk = new AtomicBoolean(false);
        final CountDownLatch lanLatch = new CountDownLatch(1);
        final CountDownLatch remoteLatch = new CountDownLatch(1);

        Thread tLan = new Thread(() -> {
            try {
                lanOk.set(checkHealth(lan));
            } finally {
                lanLatch.countDown();
            }
        }, "veyra-probe-lan");
        Thread tRemote = new Thread(() -> {
            try {
                remoteOk.set(checkHealth(remote));
            } finally {
                remoteLatch.countDown();
            }
        }, "veyra-probe-remote");
        tLan.setDaemon(true);
        tRemote.setDaemon(true);
        tLan.start();
        tRemote.start();

        long deadline = SystemClock.elapsedRealtime() + PROBE_TIMEOUT_MS + 250L;
        try {
            long waitLan = Math.max(100L, deadline - SystemClock.elapsedRealtime());
            lanLatch.await(waitLan, TimeUnit.MILLISECONDS);
        } catch (InterruptedException ignored) {
            Thread.currentThread().interrupt();
        }
        if (lanOk.get()) {
            return new Choice(lan, KIND_LAN);
        }

        try {
            long waitRemote = Math.max(100L, deadline - SystemClock.elapsedRealtime());
            remoteLatch.await(waitRemote, TimeUnit.MILLISECONDS);
        } catch (InterruptedException ignored) {
            Thread.currentThread().interrupt();
        }
        if (remoteOk.get()) {
            return new Choice(remote, KIND_REMOTE);
        }
        return null;
    }

    static boolean checkHealth(String rawUrl) {
        String base = Sse.baseUrl(rawUrl);
        if (base == null) {
            return false;
        }
        HttpURLConnection conn = null;
        try {
            conn = (HttpURLConnection) new URL(base + "/api/health").openConnection();
            conn.setRequestMethod("GET");
            conn.setConnectTimeout(PROBE_TIMEOUT_MS);
            conn.setReadTimeout(PROBE_TIMEOUT_MS);
            conn.setUseCaches(false);
            conn.setInstanceFollowRedirects(false);
            return conn.getResponseCode() == 200;
        } catch (Exception ignored) {
            return false;
        } finally {
            if (conn != null) {
                try {
                    conn.disconnect();
                } catch (Exception ignored) {
                    // 忽略关闭异常
                }
            }
        }
    }

    private static int currentTransportMask(ConnectivityManager cm) {
        try {
            Network active = cm.getActiveNetwork();
            if (active == null) {
                return 0;
            }
            return transportMask(cm.getNetworkCapabilities(active));
        } catch (Exception ignored) {
            return 0;
        }
    }

    private static int transportMask(NetworkCapabilities caps) {
        if (caps == null) {
            return 0;
        }
        int mask = 0;
        if (caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)) {
            mask |= 1;
        }
        if (caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR)) {
            mask |= 2;
        }
        if (caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN)) {
            mask |= 4;
        }
        if (caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET)) {
            mask |= 8;
        }
        return mask;
    }

    private static String trimOrEmpty(String value) {
        return value == null ? "" : value.trim();
    }
}
