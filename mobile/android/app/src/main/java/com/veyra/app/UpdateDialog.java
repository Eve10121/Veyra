package com.veyra.app;

import android.app.Activity;
import android.app.Dialog;
import android.graphics.Color;
import android.graphics.drawable.ColorDrawable;
import android.util.DisplayMetrics;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;

import java.util.Locale;

/**
 * 版本更新弹窗：圆角卡片 + 更新日志 + 弹窗内实时下载进度。
 *
 * 不引 Material 依赖，只用系统 Dialog + 自定义 drawable；同一个时间只显示一个实例，
 * 避免切回前台时重复弹（更新检查和 onResume 都会调 check）。
 */
final class UpdateDialog {

    private static UpdateDialog current;

    private final Activity activity;
    private final UpdateChecker.Release release;
    private final Dialog dialog;
    private final Button updateNow;
    private final Button later;
    private final View progressBox;
    private final ProgressBar progressBar;
    private final TextView progressText;
    private final TextView errorText;
    private final ScrollView notesScroll;

    private boolean downloading;

    static void show(Activity activity, UpdateChecker.Release release) {
        if (activity == null || release == null
                || activity.isFinishing() || activity.isDestroyed()) {
            return;
        }
        if (current != null) {
            if (current.activity == activity && current.dialog.isShowing()) {
                return; // 同一时间只留一个
            }
            if (current.dialog.isShowing()) {
                current.dialog.dismiss();
            }
            current = null;
        }
        current = new UpdateDialog(activity, release);
        current.dialog.show();
        current.applyWindowSize();
    }

    /** 屏幕宽度的 86%，最多 380dp；show 之后再设定，避免被窗口默认尺寸盖掉。 */
    private void applyWindowSize() {
        Window window = dialog.getWindow();
        if (window == null) {
            return;
        }
        DisplayMetrics metrics = activity.getResources().getDisplayMetrics();
        int width = Math.min((int) (metrics.widthPixels * 0.86f), dp(380));
        window.setLayout(width, ViewGroup.LayoutParams.WRAP_CONTENT);
    }

    private UpdateDialog(Activity activity, UpdateChecker.Release release) {
        this.activity = activity;
        this.release = release;
        this.dialog = new Dialog(activity);
        dialog.requestWindowFeature(Window.FEATURE_NO_TITLE);
        dialog.setContentView(R.layout.dialog_update);
        dialog.setCancelable(true);
        dialog.setCanceledOnTouchOutside(true);
        dialog.setOnDismissListener(d -> {
            if (current == this) {
                current = null;
            }
        });

        Window window = dialog.getWindow();
        if (window != null) {
            window.setBackgroundDrawable(new ColorDrawable(Color.TRANSPARENT));
            window.addFlags(WindowManager.LayoutParams.FLAG_DIM_BEHIND);
            WindowManager.LayoutParams params = window.getAttributes();
            params.dimAmount = 0.5f;
            params.gravity = Gravity.CENTER;
            window.setAttributes(params);

            DisplayMetrics metrics = activity.getResources().getDisplayMetrics();
            int width = Math.min((int) (metrics.widthPixels * 0.86f), dp(380));
            window.setLayout(width, ViewGroup.LayoutParams.WRAP_CONTENT);
        }

        TextView badge = dialog.findViewById(R.id.updateBadge);
        TextView notes = dialog.findViewById(R.id.updateNotes);
        notesScroll = dialog.findViewById(R.id.updateNotesScroll);
        errorText = dialog.findViewById(R.id.updateError);
        progressBox = dialog.findViewById(R.id.updateProgressBox);
        progressBar = dialog.findViewById(R.id.updateProgress);
        progressText = dialog.findViewById(R.id.updateProgressText);
        updateNow = dialog.findViewById(R.id.updateNow);
        later = dialog.findViewById(R.id.updateLater);

        badge.setText(versionLabel());
        notes.setText(release.notes == null || release.notes.trim().isEmpty()
                ? "更新后手机端就跟电脑上的壳对上了。"
                : release.notes);
        capNotesHeight();

        updateNow.setOnClickListener(v -> startDownload());
        later.setOnClickListener(v -> dialog.dismiss());
    }

    private String versionLabel() {
        String name = release.versionName == null ? "" : release.versionName.trim();
        if (name.isEmpty()) {
            name = "v" + release.versionCode;
        } else if (!name.startsWith("v") && !name.startsWith("V")) {
            name = "v" + name;
        }
        return release.versionCode > 0 ? name + " · #" + release.versionCode : name;
    }

    /** ScrollView 没有 maxHeight 属性，首帧绘制前量一下子 View，超过 180dp 就封顶。 */
    private void capNotesHeight() {
        notesScroll.getViewTreeObserver().addOnPreDrawListener(
                new android.view.ViewTreeObserver.OnPreDrawListener() {
                    @Override
                    public boolean onPreDraw() {
                        notesScroll.getViewTreeObserver().removeOnPreDrawListener(this);
                        int max = dp(180);
                        View child = notesScroll.getChildAt(0);
                        int available = notesScroll.getWidth()
                                - notesScroll.getPaddingLeft() - notesScroll.getPaddingRight();
                        if (child == null || available <= 0) {
                            return true;
                        }
                        child.measure(
                                View.MeasureSpec.makeMeasureSpec(available, View.MeasureSpec.AT_MOST),
                                View.MeasureSpec.makeMeasureSpec(0, View.MeasureSpec.UNSPECIFIED));
                        if (child.getMeasuredHeight() > max) {
                            ViewGroup.LayoutParams lp = notesScroll.getLayoutParams();
                            lp.height = max;
                            notesScroll.setLayoutParams(lp);
                        }
                        return true;
                    }
                });
    }

    private void startDownload() {
        if (downloading) {
            return;
        }
        downloading = true;
        dialog.setCancelable(false);
        dialog.setCanceledOnTouchOutside(false);
        later.setEnabled(false);
        updateNow.setEnabled(false);
        updateNow.setText("正在下载…");
        errorText.setVisibility(View.GONE);
        progressBox.setVisibility(View.VISIBLE);
        progressBar.setProgress(0);
        progressText.setText("正在准备下载…");

        UpdateChecker.downloadAndInstall(activity, release, new UpdateChecker.DownloadListener() {
            @Override
            public void onProgress(long downloaded, long total) {
                if (!dialog.isShowing()) {
                    return;
                }
                if (total > 0) {
                    int percent = (int) Math.min(100L, downloaded * 100L / total);
                    progressBar.setProgress(percent);
                    progressText.setText(String.format(Locale.US,
                            "正在下载 %.1f MB / %.1f MB (%d%%)",
                            mb(downloaded), mb(total), percent));
                } else {
                    progressText.setText(String.format(Locale.US,
                            "正在下载 %.1f MB", mb(downloaded)));
                }
            }

            @Override
            public void onReady() {
                // 安装由 UpdateChecker 接着调起，这里只负责关弹窗
                if (dialog.isShowing()) {
                    dialog.dismiss();
                }
            }

            @Override
            public void onError(String message) {
                downloading = false;
                if (!dialog.isShowing()) {
                    return;
                }
                dialog.setCancelable(true);
                dialog.setCanceledOnTouchOutside(true);
                later.setEnabled(true);
                updateNow.setEnabled(true);
                updateNow.setText("重试");
                progressBox.setVisibility(View.GONE);
                errorText.setVisibility(View.VISIBLE);
                errorText.setText(message == null || message.trim().isEmpty()
                        ? "下载失败，请重试" : message);
            }
        });
    }

    private static double mb(long bytes) {
        return bytes / 1048576.0;
    }

    private int dp(int value) {
        return (int) TypedValue.applyDimension(
                TypedValue.COMPLEX_UNIT_DIP, value, activity.getResources().getDisplayMetrics());
    }
}
