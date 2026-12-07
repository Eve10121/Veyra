package com.veyra.app;

import android.app.ForegroundServiceStartNotAllowedException;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;
import android.net.ConnectivityManager;
import android.net.Network;
import android.os.Build;
import android.os.IBinder;
import android.util.Log;

import androidx.core.app.NotificationCompat;
import androidx.core.content.ContextCompat;
import androidx.core.graphics.drawable.IconCompat;

import org.json.JSONObject;

import java.net.HttpURLConnection;
import java.net.URL;

/**
 * 后台守着她说话：常驻前台服务挂一条 SSE 到电脑上的 /api/events，
 * 收到 reply 就发通知。
 *
 * 为什么不在网页里做：手机一切后台，WebView 的 JS 就被冻住，通知也就没了。
 * 这条连接走的是原生 HttpURLConnection，跟页面死活无关。
 *
 * 地址和令牌复用网页那边存下的 Capacitor Preferences（SharedPreferences
 * 文件 CapacitorStorage，键 server_url，值是带 ?t= 的整条地址）。
 */
public class VeyraNotifyService extends Service {

    private static final String TAG = "VeyraNotify";
    private static final String PREFS = "CapacitorStorage";
    private static final String KEY_URL = "server_url";

    private static final String CH_LINK = "veyra_link";
    private static final String CH_REPLY = "veyra_reply";
    private static final int ID_ONGOING = 1001;
    private static final int ID_REPLY = 1002;

    static final String ACTION_STOP = "com.veyra.app.STOP_NOTIFY";
    static final String ACTION_RECONNECT = "com.veyra.app.RECONNECT_NOTIFY";

    /** MainActivity 维护：app 在前台时不发通知（页面自己会显示） */
    static volatile boolean appInForeground = false;
    private static volatile VeyraNotifyService activeInstance = null;

    private static final long[] BACKOFF_MS = {2000L, 5000L, 15000L, 30000L};

    private final Object sleepLock = new Object();
    private volatile boolean running = false;
    private volatile boolean reconnectRequested = false;
    private volatile int backoffIndex = 0;
    private volatile HttpURLConnection current = null;
    private Thread worker;
    private long lastNotifyAt = 0L;
    private String lastNotifyText = "";
    private BroadcastReceiver endpointReceiver = null;
    private ConnectivityManager connectivityManager = null;
    private ConnectivityManager.NetworkCallback networkCallback = null;
    private volatile Network lastNetwork = null;

    static void notifyEndpointChanged(Context context) {
        VeyraNotifyService svc = activeInstance;
        if (svc != null) {
            svc.reconnectNow("地址已切换");
            return;
        }
        try {
            Intent intent = new Intent(context, VeyraNotifyService.class)
                    .setAction(ACTION_RECONNECT);
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                context.startForegroundService(intent);
            } else {
                context.startService(intent);
            }
        } catch (Exception exc) {
            Log.d(TAG, "服务未运行，切源通知已忽略：" + exc);
        }
    }

    @Override
    public void onCreate() {
        super.onCreate();
        activeInstance = this;
        createChannels();
        registerEndpointReceiver();
        registerNetworkCallback();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent != null && ACTION_STOP.equals(intent.getAction())) {
            stopSelf();
            return START_NOT_STICKY;
        }
        startForegroundSafely();
        if (!running) {
            running = true;
            worker = new Thread(this::loop, "veyra-sse");
            worker.setDaemon(true);
            worker.start();
        } else if (intent != null && ACTION_RECONNECT.equals(intent.getAction())) {
            reconnectNow("收到重连指令");
        }
        return START_STICKY;
    }

    @Override
    public void onDestroy() {
        activeInstance = null;
        running = false;
        unregisterEndpointReceiver();
        unregisterNetworkCallback();
        disconnectCurrentAsync();
        synchronized (sleepLock) {
            sleepLock.notifyAll();
        }
        if (worker != null) {
            worker.interrupt();
            worker = null;
        }
        super.onDestroy();
    }

    /** Android 14+ 前台服务超时回调：平滑停止而非被系统抛 RemoteServiceException 杀掉。 */
    @Override
    public void onTimeout(int startId) {
        Log.w(TAG, "前台服务达到系统时长上限（API 34），平滑停止");
        stopSafelyOnTimeout(startId);
    }

    /** Android 15+ dataSync 6 小时超时回调：平滑停止而非闪退。 */
    @Override
    public void onTimeout(int startId, int fgsType) {
        Log.w(TAG, "前台服务达到系统时长上限（type=" + fgsType + "），平滑停止");
        stopSafelyOnTimeout(startId);
    }

    private void stopSafelyOnTimeout(int startId) {
        running = false;
        disconnectCurrentAsync();
        synchronized (sleepLock) {
            sleepLock.notifyAll();
        }
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.N) {
                stopForeground(STOP_FOREGROUND_REMOVE);
            } else {
                stopForeground(true);
            }
        } catch (Exception ignored) {
            // 已经不在前台
        }
        stopSelf(startId);
    }

    private void registerNetworkCallback() {
        if (networkCallback != null) {
            return;
        }
        try {
            ConnectivityManager cm = (ConnectivityManager)
                    getSystemService(Context.CONNECTIVITY_SERVICE);
            if (cm == null) {
                return;
            }
            connectivityManager = cm;
            networkCallback = new ConnectivityManager.NetworkCallback() {
                @Override
                public void onAvailable(Network network) {
                    Network prev = lastNetwork;
                    lastNetwork = network;
                    // 刚注册时的首次回调若连接正正常，不打断；断线重试中或切网时立刻归零重连
                    backoffIndex = 0;
                    if (current == null || (prev != null && !prev.equals(network))) {
                        reconnectNow("网络已恢复");
                    }
                }
            };
            cm.registerDefaultNetworkCallback(networkCallback);
        } catch (SecurityException exc) {
            Log.w(TAG, "缺少网络状态权限，通知服务跳过网络回调：" + exc);
        } catch (Exception exc) {
            Log.w(TAG, "注册通知服务网络回调失败：" + exc);
        }
    }

    private void unregisterNetworkCallback() {
        if (connectivityManager != null && networkCallback != null) {
            try {
                connectivityManager.unregisterNetworkCallback(networkCallback);
            } catch (Exception ignored) {
                // 已经注销
            }
        }
        networkCallback = null;
        connectivityManager = null;
    }

    private void registerEndpointReceiver() {
        if (endpointReceiver != null) {
            return;
        }
        endpointReceiver = new BroadcastReceiver() {
            @Override
            public void onReceive(Context context, Intent intent) {
                if (intent != null
                        && EndpointSwitcher.ACTION_ENDPOINT_CHANGED.equals(intent.getAction())) {
                    reconnectNow("收到切源广播");
                }
            }
        };
        try {
            ContextCompat.registerReceiver(
                    this,
                    endpointReceiver,
                    new IntentFilter(EndpointSwitcher.ACTION_ENDPOINT_CHANGED),
                    ContextCompat.RECEIVER_NOT_EXPORTED
            );
        } catch (Exception exc) {
            Log.w(TAG, "注册切源广播失败：" + exc);
        }
    }

    private void unregisterEndpointReceiver() {
        if (endpointReceiver != null) {
            try {
                unregisterReceiver(endpointReceiver);
            } catch (Exception ignored) {
                // 已经注销
            }
            endpointReceiver = null;
        }
    }

    /** 立刻断开旧 SSE 并唤醒重连循环，用最新 server_url 重连。 */
    void reconnectNow(String reason) {
        Log.i(TAG, "触发立即重连（" + reason + "）");
        backoffIndex = 0;
        reconnectRequested = true;
        disconnectCurrentAsync();
        synchronized (sleepLock) {
            sleepLock.notifyAll();
        }
    }

    private void disconnectCurrentAsync() {
        final HttpURLConnection conn = current;
        if (conn == null) {
            return;
        }
        new Thread(() -> {
            try {
                conn.disconnect(); // 让阻塞在 readLine 的线程立刻醒
            } catch (Exception ignored) {
                // 已经断了
            }
        }, "veyra-sse-close").start();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    // —— 通知 ——

    private void createChannels() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) {
            return;
        }
        NotificationManager nm = getSystemService(NotificationManager.class);
        if (nm == null) {
            return;
        }
        NotificationChannel link = new NotificationChannel(
                CH_LINK, "后台连接", NotificationManager.IMPORTANCE_MIN);
        link.setDescription("她说话时能在后台收到通知（常驻，别关）");
        link.setShowBadge(false);
        nm.createNotificationChannel(link);

        NotificationChannel reply = new NotificationChannel(
                CH_REPLY, "她的回复", NotificationManager.IMPORTANCE_HIGH);
        reply.setDescription("回到手机时看到她说的话");
        nm.createNotificationChannel(reply);
    }

    private void startForegroundSafely() {
        Notification n = ongoing("正在等你说话");
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                startForeground(ID_ONGOING, n,
                        android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC);
            } else {
                startForeground(ID_ONGOING, n);
            }
        } catch (Exception exc) {
            // Android 12+ 后台不允许拉起前台服务（含 ForegroundServiceStartNotAllowedException）：平滑退出不闪退
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S
                    && exc instanceof ForegroundServiceStartNotAllowedException) {
                Log.w(TAG, "系统限制后台启动前台服务，已平滑退出：" + exc);
            } else {
                Log.w(TAG, "前台服务起不来：" + exc);
            }
            stopSelf();
        }
    }

    /** 常驻通知：文案跟着连接状态走，用户一眼能看出后台链路是不是活着。 */
    private Notification ongoing(String text) {
        return new NotificationCompat.Builder(this, CH_LINK)
                .setSmallIcon(R.drawable.ic_notify)
                // 通知卡片上那张大图显式给成启动图标：不能指望系统自己取（某些 ROM 会显示旧缓存）
                .setLargeIcon(IconCompat.createWithResource(this, R.mipmap.ic_launcher).toIcon())
                .setContentTitle("Veyra")
                .setContentText(text)
                .setOngoing(true)
                .setOnlyAlertOnce(true)
                .setPriority(NotificationCompat.PRIORITY_MIN)
                .setContentIntent(openApp())
                .addAction(0, "断开", stopIntent())
                .build();
    }

    private void updateOngoing(String text) {
        NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        if (nm != null) {
            nm.notify(ID_ONGOING, ongoing(text));
        }
    }

    private PendingIntent openApp() {
        Intent it = new Intent(this, MainActivity.class);
        it.setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        int flags = PendingIntent.FLAG_UPDATE_CURRENT;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
            flags |= PendingIntent.FLAG_IMMUTABLE;
        }
        return PendingIntent.getActivity(this, 0, it, flags);
    }

    private PendingIntent stopIntent() {
        Intent it = new Intent(this, VeyraNotifyService.class).setAction(ACTION_STOP);
        int flags = PendingIntent.FLAG_UPDATE_CURRENT;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
            flags |= PendingIntent.FLAG_IMMUTABLE;
        }
        return PendingIntent.getService(this, 1, it, flags);
    }

    private void notifyReply(String text) {
        if (appInForeground) {
            return; // 页面自己会显示，别重复弹
        }
        String body = text == null ? "" : text.trim();
        if (body.isEmpty()) {
            return;
        }
        // 同一条消息在几秒内重复到达（重连时）就只弹一次
        long now = System.currentTimeMillis();
        if (body.equals(lastNotifyText) && now - lastNotifyAt < 4000) {
            return;
        }
        lastNotifyText = body;
        lastNotifyAt = now;
        if (body.length() > 160) {
            body = body.substring(0, 160) + "…";
        }
        Notification n = new NotificationCompat.Builder(this, CH_REPLY)
                .setSmallIcon(R.drawable.ic_notify)
                // 通知卡片上那张大图显式给成启动图标：不能指望系统自己取（某些 ROM 会显示旧缓存）
                .setLargeIcon(IconCompat.createWithResource(this, R.mipmap.ic_launcher).toIcon())
                .setContentTitle("Veyra")
                .setContentText(body)
                .setStyle(new NotificationCompat.BigTextStyle().bigText(body))
                .setAutoCancel(true)
                .setPriority(NotificationCompat.PRIORITY_HIGH)
                .setContentIntent(openApp())
                .build();
        NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        if (nm != null) {
            nm.notify(ID_REPLY, n);
        }
    }

    // —— SSE ——

    private String savedUrl() {
        EndpointSwitcher.ensureMigrated(this);
        SharedPreferences sp = getSharedPreferences(PREFS, MODE_PRIVATE);
        return sp.getString(KEY_URL, null);
    }

    private void loop() {
        while (running) {
            reconnectRequested = false;
            String raw = savedUrl();
            if (raw == null || raw.trim().isEmpty()) {
                updateOngoing("还没设置地址 —— 回到 app 里填");
                sleep(5000);
                continue;
            }
            try {
                String events = Sse.eventsUrl(raw);
                String token = Sse.tokenFrom(raw);
                if (events == null || token == null) {
                    updateOngoing("地址不对 —— 回到 app 里重新填");
                    sleep(10000);
                    continue;
                }
                readStream(events, token);
                if (reconnectRequested && running) {
                    updateOngoing("地址已切换，正在重连");
                    continue;
                }
            } catch (InterruptedException stop) {
                return;
            } catch (Exception exc) {
                if (!running) {
                    return;
                }
                if (reconnectRequested) {
                    updateOngoing("地址已切换，正在重连");
                    continue;
                }
                long waitMs = BACKOFF_MS[Math.min(backoffIndex, BACKOFF_MS.length - 1)];
                backoffIndex = Math.min(backoffIndex + 1, BACKOFF_MS.length - 1);
                Log.w(TAG, "连接断了，" + (waitMs / 1000L) + " 秒后重试：" + exc);
                updateOngoing("连接断了，" + (waitMs / 1000L) + " 秒后重试");
                sleep(waitMs);
            }
        }
    }

    private void readStream(String events, String token) throws Exception {
        HttpURLConnection conn = (HttpURLConnection) new URL(events).openConnection();
        conn.setRequestMethod("GET");
        conn.setRequestProperty("X-Auth-Token", token);
        conn.setRequestProperty("Accept", "text/event-stream");
        conn.setConnectTimeout(10000);
        // 服务端每 3 秒发一次 `: ping` 心跳；设 15 秒读超时，避免锁屏/切网/重启后半开连接假死
        conn.setReadTimeout(15000);
        conn.connect();
        if (conn.getResponseCode() != 200) {
            conn.disconnect();
            throw new IllegalStateException("HTTP " + conn.getResponseCode());
        }
        backoffIndex = 0;
        Log.i(TAG, "SSE 已连上：" + events);
        updateOngoing("已连上电脑");
        current = conn;
        try {
            Sse.read(conn.getInputStream(), this::onEvent);
        } finally {
            current = null;
            conn.disconnect();
        }
    }

    private void onEvent(String json) {
        try {
            JSONObject obj = new JSONObject(json);
            if (!"reply".equals(obj.optString("type"))) {
                return;
            }
            String text = obj.optString("text", "");
            if (text.trim().isEmpty() && !obj.optString("sticker", "").isEmpty()) {
                text = "（发来一个表情）";
            }
            notifyReply(text);
        } catch (Exception ignored) {
            // 坏帧就算了
        }
    }

    private void sleep(long ms) {
        synchronized (sleepLock) {
            if (!running || reconnectRequested) {
                return;
            }
            try {
                sleepLock.wait(ms);
            } catch (InterruptedException stop) {
                Thread.currentThread().interrupt();
            }
        }
    }
}
