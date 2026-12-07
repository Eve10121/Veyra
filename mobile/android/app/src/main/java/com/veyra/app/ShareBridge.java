package com.veyra.app;

import android.content.ContentResolver;
import android.content.Context;
import android.content.Intent;
import android.database.Cursor;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.provider.OpenableColumns;
import android.util.Base64;
import android.util.Log;
import android.webkit.JavascriptInterface;
import android.webkit.WebView;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.util.ArrayList;
import java.util.List;

/**
 * 系统分享菜单桥接（暴露给 WebView 为 window.VeyraAndroidShare）。
 *
 * 设计要点：
 * 1. 所有 URI 读取与大图压缩都在后台线程完成，不阻塞主线程；
 * 2. 分享内容先写入内存缓冲 pendingShareJson，前端初始化后主动 consumePending() 拉取，
 *    热启动时由原生轻触发 window.veyraCheckPendingShare()，不经 evaluateJavascript 拼大段 base64，
 *    冷启动、热启动和跨源切源重载均不丢数据。
 */
final class ShareBridge {

    private static final String TAG = "VeyraShare";
    private static final int MAX_IMAGES = 4;
    private static final int MAX_EDGE_PX = 1600;
    private static final int DIRECT_KEEP_MAX_BYTES = 1536 * 1024; // 1.5 MB 以内且尺寸合适直接保留原图
    private static final int RAW_READ_LIMIT_BYTES = 24 * 1024 * 1024; // 防止异常大文件 OOM
    private static final int JPEG_QUALITY = 82;

    static final String EXTRA_SHORTCUT_ACTION = "veyra_action";

    private static final Object PENDING_LOCK = new Object();
    private static String pendingShareJson = null;
    private static String pendingAction = null;

    private final Context appContext;
    private final Handler mainHandler = new Handler(Looper.getMainLooper());

    ShareBridge(Context context) {
        this.appContext = context.getApplicationContext();
    }

    /** 前端初始化完毕或收到热启动通知时拉取并清空待消费分享数据。 */
    @JavascriptInterface
    public String consumePending() {
        synchronized (PENDING_LOCK) {
            String out = pendingShareJson;
            pendingShareJson = null;
            return out == null ? "" : out;
        }
    }

    /** 前端初始化完毕或收到热启动通知时拉取并清空待执行快捷入口动作。 */
    @JavascriptInterface
    public String consumePendingAction() {
        synchronized (PENDING_LOCK) {
            String out = pendingAction;
            pendingAction = null;
            return out == null ? "" : out;
        }
    }

    /** 处理快捷入口与 ACTION_SEND / ACTION_SEND_MULTIPLE 分享意图；无关意图返回 false。 */
    boolean handleIntent(Intent intent, WebView webView) {
        if (intent == null) {
            return false;
        }
        String shortcutAction = safeTrim(intent.getStringExtra(EXTRA_SHORTCUT_ACTION));
        if (!shortcutAction.isEmpty()) {
            intent.removeExtra(EXTRA_SHORTCUT_ACTION);
            synchronized (PENDING_LOCK) {
                pendingAction = shortcutAction;
            }
            Log.i(TAG, "已缓存快捷入口动作：" + shortcutAction);
            triggerWebAction(webView);
            return true;
        }
        String action = intent.getAction();
        String type = intent.getType();
        if (type == null) {
            return false;
        }
        boolean isSingle = Intent.ACTION_SEND.equals(action);
        boolean isMultiple = Intent.ACTION_SEND_MULTIPLE.equals(action);
        if (!isSingle && !isMultiple) {
            return false;
        }

        final String subject = safeTrim(intent.getStringExtra(Intent.EXTRA_SUBJECT));
        final String extraText = safeTrim(intent.getStringExtra(Intent.EXTRA_TEXT));
        final List<Uri> imageUris = new ArrayList<>();

        if (type.startsWith("image/")) {
            if (isSingle) {
                Uri uri = getParcelableExtraCompat(intent, Intent.EXTRA_STREAM, Uri.class);
                if (uri != null) {
                    imageUris.add(uri);
                }
            } else {
                List<Uri> uris = getParcelableArrayListExtraCompat(intent, Intent.EXTRA_STREAM, Uri.class);
                if (uris != null) {
                    for (Uri uri : uris) {
                        if (uri != null && imageUris.size() < MAX_IMAGES) {
                            imageUris.add(uri);
                        }
                    }
                }
            }
        }

        final String combinedText = combineText(subject, extraText);
        if (combinedText.isEmpty() && imageUris.isEmpty()) {
            return false;
        }

        // 清掉原 Intent 里的 action，防止配置变化重建时重复消费
        intent.setAction(Intent.ACTION_MAIN);

        new Thread(() -> {
            try {
                JSONObject payload = new JSONObject();
                if (!combinedText.isEmpty()) {
                    payload.put("text", combinedText);
                }
                if (!imageUris.isEmpty()) {
                    JSONArray arr = new JSONArray();
                    for (Uri uri : imageUris) {
                        JSONObject imgObj = readAndEncodeImage(uri);
                        if (imgObj != null) {
                            arr.put(imgObj);
                        }
                    }
                    if (arr.length() > 0) {
                        payload.put("images", arr);
                    }
                }
                if (!payload.has("text") && !payload.has("images")) {
                    return;
                }
                synchronized (PENDING_LOCK) {
                    pendingShareJson = payload.toString();
                }
                Log.i(TAG, "已缓存系统分享内容：text=" + combinedText.length()
                        + "字 images=" + (payload.has("images") ? payload.optJSONArray("images").length() : 0));
                triggerWebConsume(webView);
            } catch (Exception exc) {
                Log.w(TAG, "处理系统分享失败：" + exc);
            }
        }, "veyra-share-read").start();
        return true;
    }

    void triggerWebConsume(WebView webView) {
        if (webView == null) {
            return;
        }
        mainHandler.post(() -> {
            try {
                webView.evaluateJavascript(
                        "window.veyraCheckPendingShare && window.veyraCheckPendingShare();",
                        null
                );
            } catch (Exception exc) {
                Log.d(TAG, "触发页面消费分享失败（等待页面加载后自取）：" + exc);
            }
        });
    }

    void triggerWebAction(WebView webView) {
        if (webView == null) {
            return;
        }
        mainHandler.post(() -> {
            try {
                webView.evaluateJavascript(
                        "window.veyraCheckPendingAction && window.veyraCheckPendingAction();",
                        null
                );
            } catch (Exception exc) {
                Log.d(TAG, "触发页面执行快捷动作失败（等待页面加载后自取）：" + exc);
            }
        });
    }

    private JSONObject readAndEncodeImage(Uri uri) {
        ContentResolver resolver = appContext.getContentResolver();
        String filename = queryDisplayName(resolver, uri);
        String mime = resolver.getType(uri);
        if (mime == null || !mime.startsWith("image/")) {
            mime = "image/jpeg";
        }

        byte[] raw = readBytesBounded(resolver, uri, RAW_READ_LIMIT_BYTES);
        if (raw == null || raw.length == 0) {
            return null;
        }

        BitmapFactory.Options bounds = new BitmapFactory.Options();
        bounds.inJustDecodeBounds = true;
        BitmapFactory.decodeByteArray(raw, 0, raw.length, bounds);
        int origW = bounds.outWidth;
        int origH = bounds.outHeight;
        int maxSide = Math.max(origW, origH);

        byte[] outBytes = raw;
        String outMime = mime;
        boolean standardMime = "image/jpeg".equals(mime)
                || "image/png".equals(mime)
                || "image/webp".equals(mime)
                || "image/gif".equals(mime);

        boolean needCompress = !standardMime
                || raw.length > DIRECT_KEEP_MAX_BYTES
                || maxSide > MAX_EDGE_PX;

        if (needCompress && origW > 0 && origH > 0) {
            byte[] compressed = compressToJpeg(raw, origW, origH);
            if (compressed != null && compressed.length > 0) {
                outBytes = compressed;
                outMime = "image/jpeg";
                if (!filename.toLowerCase(java.util.Locale.US).endsWith(".jpg")
                        && !filename.toLowerCase(java.util.Locale.US).endsWith(".jpeg")) {
                    filename = filename + ".jpg";
                }
            }
        }

        String dataUrl = "data:" + outMime + ";base64,"
                + Base64.encodeToString(outBytes, Base64.NO_WRAP);
        try {
            JSONObject obj = new JSONObject();
            obj.put("dataUrl", dataUrl);
            obj.put("filename", filename);
            return obj;
        } catch (Exception exc) {
            Log.w(TAG, "组装分享图片 JSON 失败：" + exc);
            return null;
        }
    }

    private byte[] compressToJpeg(byte[] raw, int origW, int origH) {
        Bitmap decoded = null;
        Bitmap scaled = null;
        try {
            int sample = 1;
            int maxSide = Math.max(origW, origH);
            while (maxSide / (sample * 2) >= MAX_EDGE_PX) {
                sample *= 2;
            }
            BitmapFactory.Options opts = new BitmapFactory.Options();
            opts.inSampleSize = sample;
            decoded = BitmapFactory.decodeByteArray(raw, 0, raw.length, opts);
            if (decoded == null) {
                return null;
            }
            int w = decoded.getWidth();
            int h = decoded.getHeight();
            int curMax = Math.max(w, h);
            Bitmap target = decoded;
            if (curMax > MAX_EDGE_PX) {
                float ratio = (float) MAX_EDGE_PX / (float) curMax;
                int dstW = Math.max(1, Math.round(w * ratio));
                int dstH = Math.max(1, Math.round(h * ratio));
                scaled = Bitmap.createScaledBitmap(decoded, dstW, dstH, true);
                target = scaled;
            }
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            target.compress(Bitmap.CompressFormat.JPEG, JPEG_QUALITY, out);
            return out.toByteArray();
        } catch (OutOfMemoryError | Exception exc) {
            Log.w(TAG, "压缩分享图片失败：" + exc);
            return null;
        } finally {
            if (scaled != null && scaled != decoded) {
                scaled.recycle();
            }
            if (decoded != null) {
                decoded.recycle();
            }
        }
    }

    private byte[] readBytesBounded(ContentResolver resolver, Uri uri, int maxBytes) {
        try (InputStream in = resolver.openInputStream(uri)) {
            if (in == null) {
                return null;
            }
            ByteArrayOutputStream out = new ByteArrayOutputStream(32768);
            byte[] buf = new byte[16384];
            int total = 0;
            int n;
            while ((n = in.read(buf)) > 0) {
                total += n;
                if (total > maxBytes) {
                    Log.w(TAG, "分享图片超过 24MB 上限，已跳过");
                    return null;
                }
                out.write(buf, 0, n);
            }
            return out.toByteArray();
        } catch (Exception exc) {
            Log.w(TAG, "读取分享图片流失败：" + exc);
            return null;
        }
    }

    private String queryDisplayName(ContentResolver resolver, Uri uri) {
        Cursor cursor = null;
        try {
            cursor = resolver.query(uri, new String[]{OpenableColumns.DISPLAY_NAME}, null, null, null);
            if (cursor != null && cursor.moveToFirst()) {
                int idx = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME);
                if (idx >= 0) {
                    String name = safeTrim(cursor.getString(idx));
                    if (!name.isEmpty()) {
                        return name;
                    }
                }
            }
        } catch (Exception ignored) {
            // 某些内容提供方不暴露文件名
        } finally {
            if (cursor != null) {
                cursor.close();
            }
        }
        return "shared-image.jpg";
    }

    private static String combineText(String subject, String text) {
        if (subject.isEmpty()) {
            return text;
        }
        if (text.isEmpty()) {
            return subject;
        }
        if (text.contains(subject)) {
            return text;
        }
        return subject + "\n" + text;
    }

    private static String safeTrim(String text) {
        return text == null ? "" : text.trim();
    }

    @SuppressWarnings("deprecation")
    private static <T> T getParcelableExtraCompat(Intent intent, String key, Class<T> clazz) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            return intent.getParcelableExtra(key, clazz);
        }
        Object raw = intent.getParcelableExtra(key);
        return clazz.isInstance(raw) ? clazz.cast(raw) : null;
    }

    @SuppressWarnings({"deprecation", "unchecked"})
    private static <T> ArrayList<T> getParcelableArrayListExtraCompat(
            Intent intent, String key, Class<T> clazz) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            return intent.getParcelableArrayListExtra(key, clazz);
        }
        return (ArrayList<T>) intent.getParcelableArrayListExtra(key);
    }
}
