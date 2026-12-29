package com.veyra.app;

import android.Manifest;
import android.app.Activity;
import android.content.pm.PackageManager;
import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.MediaRecorder;
import android.os.Build;
import android.util.Base64;
import android.webkit.JavascriptInterface;

import java.io.ByteArrayOutputStream;

/**
 * 原生麦克风录音桥（暴露给 WebView 为 window.VeyraAndroidMic）。
 *
 * 为什么不走 WebView 的 navigator.mediaDevices.getUserMedia：
 * 手机连局域网电脑走的是 http://192.168.x.x:8766（明文 HTTP），Chromium WebView
 * 会把非 HTTPS/localhost 的 getUserMedia 直接禁用。通过原生 AudioRecord 直接采
 * 16kHz 单声道 16bit PCM，既绕开 HTTP 安全上下文限制，又省去 WebM 解码开销。
 */
public class NativeMicBridge {

    private static final int SAMPLE_RATE = 16000;
    private static final int MAX_BYTES = SAMPLE_RATE * 2 * 60; // 单次最长约 60 秒
    private static final int REQ_RECORD_AUDIO = 201;

    private final Activity activity;
    private final Object lock = new Object();

    private volatile boolean recording = false;
    private AudioRecord recorder = null;
    private Thread worker = null;
    private ByteArrayOutputStream buffer = null;

    public NativeMicBridge(Activity activity) {
        this.activity = activity;
    }

    @JavascriptInterface
    public boolean hasPermission() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.M) {
            return true;
        }
        return activity.checkSelfPermission(Manifest.permission.RECORD_AUDIO)
                == PackageManager.PERMISSION_GRANTED;
    }

    @JavascriptInterface
    public void requestPermission() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.M || hasPermission()) {
            return;
        }
        activity.runOnUiThread(() -> {
            if (!activity.isFinishing() && !activity.isDestroyed()) {
                activity.requestPermissions(
                        new String[]{Manifest.permission.RECORD_AUDIO},
                        REQ_RECORD_AUDIO
                );
            }
        });
    }

    @JavascriptInterface
    public String start() {
        if (!hasPermission()) {
            requestPermission();
            return "NEED_PERMISSION";
        }
        synchronized (lock) {
            if (recording) {
                return "OK";
            }
            int minBuf = AudioRecord.getMinBufferSize(
                    SAMPLE_RATE,
                    AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT
            );
            if (minBuf <= 0) {
                return "ERR:设备不支持 16kHz 录音";
            }
            int bufSize = Math.max(minBuf * 2, 4096);
            AudioRecord rec = createRecorder(bufSize);
            if (rec == null || rec.getState() != AudioRecord.STATE_INITIALIZED) {
                if (rec != null) {
                    try { rec.release(); } catch (Exception ignored) {}
                }
                return "ERR:无法初始化麦克风";
            }
            try {
                rec.startRecording();
            } catch (Exception exc) {
                try { rec.release(); } catch (Exception ignored) {}
                return "ERR:启动录音失败：" + exc.getMessage();
            }

            final ByteArrayOutputStream out = new ByteArrayOutputStream(32768);
            recorder = rec;
            buffer = out;
            recording = true;

            worker = new Thread(() -> {
                byte[] chunk = new byte[2048];
                while (recording) {
                    int n = rec.read(chunk, 0, chunk.length);
                    if (n > 0) {
                        synchronized (out) {
                            if (out.size() < MAX_BYTES) {
                                int allow = Math.min(n, MAX_BYTES - out.size());
                                out.write(chunk, 0, allow);
                            }
                        }
                    } else if (n < 0) {
                        break;
                    }
                }
            }, "veyra-native-mic");
            worker.start();
            return "OK";
        }
    }

    @JavascriptInterface
    public String takeSamples() {
        // 通话每次只取新录入的 16 kHz PCM，无需反复释放、重开 AudioRecord。
        ByteArrayOutputStream out;
        synchronized (lock) {
            if (!recording || buffer == null || worker == null || !worker.isAlive()) return null;
            out = buffer;
        }
        synchronized (out) {
            if (out.size() == 0) return "";
            byte[] samples = out.toByteArray();
            out.reset();
            return Base64.encodeToString(samples, Base64.NO_WRAP);
        }
    }

    @JavascriptInterface
    public String stop() {
        byte[] pcm = finishRecording(true);
        if (pcm == null || pcm.length == 0) {
            return "";
        }
        return Base64.encodeToString(pcm, Base64.NO_WRAP);
    }

    @JavascriptInterface
    public void cancel() {
        finishRecording(false);
    }

    private AudioRecord createRecorder(int bufSize) {
        int[] sources = new int[]{
                MediaRecorder.AudioSource.VOICE_RECOGNITION,
                MediaRecorder.AudioSource.MIC
        };
        for (int src : sources) {
            try {
                AudioRecord rec = new AudioRecord(
                        src,
                        SAMPLE_RATE,
                        AudioFormat.CHANNEL_IN_MONO,
                        AudioFormat.ENCODING_PCM_16BIT,
                        bufSize
                );
                if (rec.getState() == AudioRecord.STATE_INITIALIZED) {
                    return rec;
                }
                rec.release();
            } catch (SecurityException exc) {
                android.util.Log.w("Veyra", "录音权限异常：" + exc);
                return null;
            } catch (Exception exc) {
                android.util.Log.w("Veyra", "AudioRecord 初始化失败 source=" + src + "：" + exc);
            }
        }
        return null;
    }

    private byte[] finishRecording(boolean collect) {
        AudioRecord rec;
        Thread t;
        ByteArrayOutputStream out;
        synchronized (lock) {
            recording = false;
            rec = recorder;
            t = worker;
            out = buffer;
            recorder = null;
            worker = null;
            buffer = null;
        }
        if (rec != null) {
            try { rec.stop(); } catch (Exception ignored) {}
        }
        if (t != null) {
            try { t.join(1500); } catch (InterruptedException ignored) {}
        }
        if (rec != null) {
            try { rec.release(); } catch (Exception ignored) {}
        }
        if (!collect || out == null) {
            return null;
        }
        synchronized (out) {
            return out.toByteArray();
        }
    }
}
