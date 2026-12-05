package com.veyra.app;

import android.Manifest;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Bundle;
import android.webkit.WebView;

import com.getcapacitor.Bridge;
import com.getcapacitor.BridgeActivity;


public class MainActivity extends BridgeActivity {

    private NativeMicBridge micBridge = null;

    @Override
    public void onCreate(Bundle savedInstanceState) {
        // 局域网自动发现走 Capacitor 插件（LanFinderPlugin）：必须在 super.onCreate 之前注册
        registerPlugin(LanFinderPlugin.class);
        super.onCreate(savedInstanceState);
        attachNativeMicBridge();
        clearPageCacheOnUpgrade();
        askNotificationPermission();
        startNotifyService();
        checkUpdate();
    }

    private void attachNativeMicBridge() {
        try {
            WebView web = getBridge() == null ? null : getBridge().getWebView();
            if (web != null) {
                micBridge = new NativeMicBridge(this);
                web.addJavascriptInterface(micBridge, "VeyraAndroidMic");
            }
        } catch (Exception exc) {
            android.util.Log.w("Veyra", "挂载原生麦克风桥失败：" + exc);
        }
    }

    @Override
    public void onDestroy() {
        if (micBridge != null) {
            micBridge.cancel();
        }
        super.onDestroy();
    }

    /**
     * app 升级后，WebView 可能还拿着旧版的本地页面（https://localhost/index.html），
     * 新加的元素看不到（2026-11-19 实测：v16 装了，页面还是 v14 的样子）。
     * 只在版本号变化时清一次缓存，不影响正常使用。
     */
    private void clearPageCacheOnUpgrade() {
        try {
            android.content.SharedPreferences sp = getSharedPreferences("veyra", MODE_PRIVATE);
            int now = getPackageManager().getPackageInfo(getPackageName(), 0).versionCode;
            if (sp.getInt("page_cache_version", -1) == now) {
                return;
            }
            WebView web = getBridge() == null ? null : getBridge().getWebView();
            if (web != null) {
                web.clearCache(true);
                web.clearFormData();
            }
            sp.edit().putInt("page_cache_version", now).apply();
            android.util.Log.i("Veyra", "版本变了，已清 WebView 缓存：" + now);
        } catch (Exception exc) {
            android.util.Log.w("Veyra", "清 WebView 缓存失败：" + exc);
        }
    }

    /**
     * 局域网自动发现：电脑那边每 3 秒往 udp/47667 广播一次
     * {"app":"veyra","url":"http://192.168.x.x:8766/?t=…"}（见 services/remote_access.py）。
     * 手机在同一 Wi-Fi 下收到就能直接连，不用再从电脑上复制地址。
     * 找不到 = 不在同一 Wi-Fi（或路由器开了 AP 隔离）。
     */
    @Override
    public void onResume() {
        super.onResume();
        VeyraNotifyService.appInForeground = true;
        resync();
        checkUpdate(); // 内部有一小时节流，回前台顺手看一眼
    }

    /** 电脑上打了新包就问一句：版本号比本地大就提示更新。 */
    private void checkUpdate() {
        UpdateChecker.check(this, release -> {
            if (release == null || isFinishing() || isDestroyed()) {
                return;
            }
            UpdateDialog.show(this, release);
        });
    }

    @Override
    public void onPause() {
        // 页面看不见了，回复改由常驻服务发通知
        VeyraNotifyService.appInForeground = false;
        super.onPause();
    }

    /**
     * 连接失败时的兜底：远程地址打不开，WebView 停在自己的错误页，没有历史可退，
     * 按返回键会直接退出 app——用户就只能杀进程，换不了地址（2026-11-19 实测）。
     * 这里拦一下：只要当前不是连接页，就载回连接页。
     */
    @Override
    public void onBackPressed() {
        Bridge bridge = getBridge();
        WebView web = bridge == null ? null : bridge.getWebView();
        if (web != null) {
            String local = bridge.getLocalUrl();
            String cur = web.getUrl();
            boolean onConnectPage = local != null && cur != null && cur.startsWith(local);
            if (!web.canGoBack() && !onConnectPage) {
                web.loadUrl(local);
                return;
            }
        }
        super.onBackPressed();
    }

    private void resync() {
        if (getBridge() == null) {
            return;
        }
        final WebView web = getBridge().getWebView();
        if (web == null) {
            return;
        }
        android.util.Log.i("Veyra", "onResume：让页面 resync（换连接 + 补齐后台漏掉的回复）");
        web.post(() -> web.evaluateJavascript(
                "window.veyraResync && window.veyraResync();", null));
    }

    private void askNotificationPermission() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) {
            return;
        }
        if (checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                == PackageManager.PERMISSION_GRANTED) {
            return;
        }
        requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, 1);
    }

    private void startNotifyService() {
        Intent intent = new Intent(this, VeyraNotifyService.class);
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                startForegroundService(intent);
            } else {
                startService(intent);
            }
        } catch (Exception exc) {
            // 拉不起来就算了：页面本身还能用，只是后台收不到通知
            android.util.Log.w("Veyra", "常驻通知服务没起来：" + exc);
        }
    }
}
