package com.veyra.app;

import android.Manifest;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.ViewGroup;
import android.webkit.WebView;
import android.widget.FrameLayout;
import android.widget.TextView;

import com.getcapacitor.Bridge;
import com.getcapacitor.BridgeActivity;


public class MainActivity extends BridgeActivity {

    private NativeMicBridge micBridge = null;
    private ShareBridge shareBridge = null;
    private EndpointSwitcher endpointSwitcher = null;
    private boolean initialAutoConnectPending = true;
    private final Handler uiHandler = new Handler(Looper.getMainLooper());
    private TextView switchBannerView = null;
    private Runnable hideBannerTask = null;

    @Override
    public void onCreate(Bundle savedInstanceState) {
        // 局域网自动发现、离线剧场流式直连、离线扩展直装走 Capacitor 插件：必须在 super.onCreate 之前注册
        registerPlugin(LanFinderPlugin.class);
        registerPlugin(NativeLlmPlugin.class);
        registerPlugin(TheaterSecretsPlugin.class);
        registerPlugin(NativeExtInstallerPlugin.class);
        super.onCreate(savedInstanceState);
        attachNativeMicBridge();
        clearPageCacheOnUpgrade();
        askNotificationPermission();
        startNotifyService();
        endpointSwitcher = new EndpointSwitcher(this, this::onEndpointReady);
        endpointSwitcher.startMonitoring();
        handleShareIntent(getIntent());
        checkUpdate();
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        handleShareIntent(intent);
    }

    private void handleShareIntent(Intent intent) {
        if (shareBridge == null || intent == null) {
            return;
        }
        WebView web = getBridge() == null ? null : getBridge().getWebView();
        shareBridge.handleIntent(intent, web);
    }

    private void attachNativeMicBridge() {
        try {
            WebView web = getBridge() == null ? null : getBridge().getWebView();
            if (web != null) {
                micBridge = new NativeMicBridge(this);
                shareBridge = new ShareBridge(this);
                web.addJavascriptInterface(micBridge, "VeyraAndroidMic");
                web.addJavascriptInterface(shareBridge, "VeyraAndroidShare");
                web.addJavascriptInterface(new Object() {
                    @android.webkit.JavascriptInterface
                    public void notifySaved() {
                        VeyraNotifyService.notifyEndpointChanged(getApplicationContext());
                    }

                    /** 电脑在线时，也能一键切到 WebView 里的本地离线剧场。 */
                    @android.webkit.JavascriptInterface
                    public void openOfflineTheater() {
                        runOnUiThread(() -> {
                            Bridge bridge = getBridge();
                            WebView w = bridge == null ? null : bridge.getWebView();
                            if (bridge == null || w == null) return;
                            initialAutoConnectPending = false;
                            String local = bridge.getLocalUrl();
                            if (local != null) {
                                String base = local.endsWith("/") ? local.substring(0, local.length() - 1) : local;
                                w.loadUrl(base + "/theater/index.html");
                                showSwitchBanner("已切至手机离线剧场");
                            }
                        });
                    }

                    /** 离线剧场里点「伙伴」：先试着连回电脑，电脑离线就留在本地。 */
                    @android.webkit.JavascriptInterface
                    public void openPcEndpoint() {
                        runOnUiThread(() -> {
                            Bridge bridge = getBridge();
                            WebView w = bridge == null ? null : bridge.getWebView();
                            if (bridge == null || w == null) return;
                            initialAutoConnectPending = true;
                            String local = bridge.getLocalUrl();
                            if (local != null) {
                                w.loadUrl(local);
                            }
                            if (endpointSwitcher != null) {
                                endpointSwitcher.probeOnResume();
                            }
                        });
                    }

                    /** 手动立即检查 App 更新（跳过 5 分钟节流，含免限流 GitHub 兜底）。 */
                    @android.webkit.JavascriptInterface
                    public void checkUpdateNow() {
                        runOnUiThread(() -> {
                            showSwitchBanner("正在检查更新…");
                            UpdateChecker.checkNow(MainActivity.this, (release, message) -> {
                                if (isFinishing() || isDestroyed()) return;
                                if (release != null) {
                                    UpdateDialog.show(MainActivity.this, release);
                                } else {
                                    android.widget.Toast.makeText(
                                            getApplicationContext(),
                                            message != null && !message.isEmpty() ? message : "已是最新版本",
                                            android.widget.Toast.LENGTH_SHORT
                                    ).show();
                                }
                            });
                        });
                    }
                }, "VeyraAndroidNet");
            }
        } catch (Exception exc) {
            android.util.Log.w("Veyra", "挂载原生麦克风桥失败：" + exc);
        }
    }

    @Override
    public void onDestroy() {
        if (endpointSwitcher != null) {
            endpointSwitcher.stopMonitoring();
            endpointSwitcher = null;
        }
        if (hideBannerTask != null) {
            uiHandler.removeCallbacks(hideBannerTask);
            hideBannerTask = null;
        }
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
        if (endpointSwitcher != null) {
            endpointSwitcher.probeOnResume();
        }
        resync();
        checkUpdate(); // 内部有 5 分钟节流，回前台顺手看一眼
    }

    /** 路由探活器选出可用地址：按当前页面状态决定是否无感切源并弹 2 秒轻提示。 */
    private void onEndpointReady(EndpointSwitcher.Choice choice, boolean savedChanged) {
        if (choice == null || isFinishing() || isDestroyed()) {
            return;
        }
        Bridge bridge = getBridge();
        WebView web = bridge == null ? null : bridge.getWebView();
        if (web == null) {
            return;
        }
        String local = bridge.getLocalUrl();
        String cur = web.getUrl();
        boolean onOfflineTheater = cur != null && cur.contains("/theater/");
        if (onOfflineTheater) {
            initialAutoConnectPending = false;
            showSwitchBanner("电脑已上线，可随时切回伙伴模式");
            return;
        }
        boolean onConnectPage = local != null && cur != null && cur.startsWith(local);

        if (onConnectPage) {
            if (!initialAutoConnectPending) {
                return; // 用户主动停留在连接页改地址，不抢跳
            }
            initialAutoConnectPending = false;
            android.util.Log.i("Veyra", "首次启动自动进入：" + choice.kind);
            web.loadUrl(choice.url);
            showSwitchBanner(EndpointSwitcher.KIND_LAN.equals(choice.kind)
                    ? "已连上局域网直连"
                    : "已切至远程连接");
            return;
        }

        initialAutoConnectPending = false;
        String curBase = cur == null ? null : Sse.baseUrl(cur);
        String targetBase = Sse.baseUrl(choice.url);
        if (targetBase != null && (curBase == null || !targetBase.equalsIgnoreCase(curBase))) {
            android.util.Log.i("Veyra", "热切 WebView 到 " + choice.kind + "：" + targetBase);
            web.loadUrl(choice.url);
            showSwitchBanner(EndpointSwitcher.KIND_LAN.equals(choice.kind)
                    ? "已切至局域网直连"
                    : "已切至远程连接");
        } else if (savedChanged) {
            resync();
        }
    }

    /** 顶部 2 秒轻提示：不依赖页面 JS，切源重载期间也能平滑显示。 */
    private void showSwitchBanner(String message) {
        if (isFinishing() || isDestroyed() || message == null || message.isEmpty()) {
            return;
        }
        ViewGroup root = findViewById(android.R.id.content);
        if (root == null) {
            return;
        }
        if (switchBannerView == null) {
            float dp = getResources().getDisplayMetrics().density;
            TextView tv = new TextView(this);
            tv.setTextColor(Color.WHITE);
            tv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f);
            tv.setGravity(Gravity.CENTER);
            tv.setPadding((int) (16 * dp), (int) (8 * dp), (int) (16 * dp), (int) (8 * dp));
            GradientDrawable bg = new GradientDrawable();
            bg.setColor(Color.argb(220, 28, 36, 48));
            bg.setCornerRadius(20 * dp);
            tv.setBackground(bg);
            tv.setElevation(8 * dp);
            tv.setClickable(false);
            tv.setFocusable(false);

            FrameLayout.LayoutParams lp = new FrameLayout.LayoutParams(
                    ViewGroup.LayoutParams.WRAP_CONTENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT,
                    Gravity.TOP | Gravity.CENTER_HORIZONTAL
            );
            lp.topMargin = (int) (42 * dp);
            root.addView(tv, lp);
            switchBannerView = tv;
        }

        switchBannerView.setText(message);
        switchBannerView.animate().cancel();
        switchBannerView.setAlpha(0f);
        switchBannerView.setVisibility(android.view.View.VISIBLE);
        switchBannerView.animate().alpha(1f).setDuration(180L).start();

        if (hideBannerTask != null) {
            uiHandler.removeCallbacks(hideBannerTask);
        }
        hideBannerTask = () -> {
            if (switchBannerView != null) {
                switchBannerView.animate()
                        .alpha(0f)
                        .setDuration(220L)
                        .withEndAction(() -> {
                            if (switchBannerView != null) {
                                switchBannerView.setVisibility(android.view.View.GONE);
                            }
                        })
                        .start();
            }
        };
        uiHandler.postDelayed(hideBannerTask, 2000L);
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

    @Override
    public void onStop() {
        // 部分 WebView 切到后台会直接暂停 JS，来不及响应 visibilitychange。
        if (micBridge != null) {
            micBridge.cancel();
        }
        super.onStop();
    }

    /**
     * 返回键先交给页面里的导航栈处理：
     * - 侧边栏开着 → 关侧边栏，留在当前界面；
     * - 在「开始 / 习惯 / 设置…」→ 退回上一个面板；
     * - 在对话首页 → moveTaskToBack，不再退到选择连接方式的页面。
     * 只有页面没有 hook（连接页 / 加载失败）才走原来的兜底。
     */
    @Override
    @SuppressWarnings("deprecation")
    public void onBackPressed() {
        Bridge bridge = getBridge();
        WebView web = bridge == null ? null : bridge.getWebView();
        if (web == null) {
            super.onBackPressed();
            return;
        }
        web.evaluateJavascript(
                "(function(){try{if(!window.veyraHandleBack)return 'none';"
                        + "return window.veyraHandleBack()?'handled':'root';}"
                        + "catch(e){return 'none';}})()",
                value -> {
                    String result = value == null ? "" : value.replace("\"", "");
                    if ("handled".equals(result)) {
                        return;
                    }
                    if ("root".equals(result)) {
                        moveTaskToBack(true);
                        return;
                    }
                    fallbackBack(bridge, web);
                });
    }

    /** 页面没有导航 hook 时的旧兜底：连不上就载回连接页，别把用户困在错误页。 */
    @SuppressWarnings("deprecation")
    private void fallbackBack(Bridge bridge, WebView web) {
        String local = bridge == null ? null : bridge.getLocalUrl();
        String cur = web.getUrl();
        boolean onConnectPage = local != null && cur != null && cur.startsWith(local);
        if (!web.canGoBack() && !onConnectPage) {
            if (local != null) {
                web.loadUrl(local);
                return;
            }
            super.onBackPressed();
            return;
        }
        if (web.canGoBack()) {
            web.goBack();
            return;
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
