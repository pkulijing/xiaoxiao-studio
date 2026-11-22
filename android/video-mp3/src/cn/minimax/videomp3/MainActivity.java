package cn.minimax.videomp3;

import android.app.*;
import android.content.*;
import android.database.Cursor;
import android.media.MediaPlayer;
import android.net.Uri;
import android.os.*;
import android.provider.OpenableColumns;
import android.view.*;
import android.widget.*;
import java.io.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicBoolean;

public final class MainActivity extends Activity {
    private static final int PICK = 1, SAVE = 2;
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private final AtomicBoolean cancel = new AtomicBoolean();
    private Uri source, saved;
    private File result;
    private String sourceName = "", outputName = "声音.mp3";
    private boolean busy;
    private volatile boolean destroyed;
    private TextView filename, status;
    private ProgressBar progress;
    private Button choose, convert, cancelButton, save, play, share;
    private MediaPlayer player;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(24), dp(24), dp(24), dp(24));
        root.setFitsSystemWindows(true);
        root.setBackgroundColor(0xff11151c);
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true); scroll.addView(root); setContentView(scroll);
        TextView title = text("声音提取", 30); root.addView(title);
        root.addView(text("视频转 MP3 · 完全离线", 17));
        root.addView(text("只去掉画面，保留原视频里的说话声、音乐和其他声音。视频不会上传。", 15));
        choose = button(root, "选择视频", v -> pick());
        filename = text("还没有选择视频", 16); root.addView(filename);
        convert = button(root, "转换为 MP3", v -> convert());
        progress = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progress.setMax(100); root.addView(progress, new LinearLayout.LayoutParams(-1, dp(12)));
        status = text("选择一个带声音的本地视频即可开始。", 15); root.addView(status);
        cancelButton = button(root, "取消转换", v -> { cancel.set(true); status.setText("正在取消…"); });
        play = button(root, "试听 MP3", v -> preview());
        save = button(root, "保存 MP3 到手机", v -> saveAs());
        share = button(root, "分享已保存的 MP3", v -> share());
        root.addView(text("转换时请保持本页打开。默认取第一条音轨，输出 128 kbps MP3；不改变播放速度。支持系统能解码的单声道和立体声音轨。", 14));
        button(root, "关于与开源许可", v -> licenses());
        if (state != null) {
            source = uri(state.getString("source")); saved = uri(state.getString("saved"));
            sourceName = state.getString("name", ""); outputName = state.getString("output", "声音.mp3");
            String cache = state.getString("result");
            if (cache != null) {
                File candidate = new File(getCacheDir(), new File(cache).getName());
                if (candidate.isFile() && candidate.length() > 0) result = candidate;
            }
            if (result != null) status.setText("MP3 已就绪，可以试听或保存。");
            else if (state.getBoolean("busy")) status.setText("上次转换已中断，请重新转换。");
        } else acceptShare(getIntent());
        update();
    }
    private Uri uri(String value) { return value == null ? null : Uri.parse(value); }
    private int dp(int n) { return Math.round(n * getResources().getDisplayMetrics().density); }
    private TextView text(String value, int size) {
        TextView label = new TextView(this); label.setText(value); label.setTextSize(size);
        label.setTextColor(0xffe3e9ef); label.setPadding(0, dp(12), 0, dp(12)); return label;
    }
    private Button button(LinearLayout root, String title, View.OnClickListener action) {
        Button button = new Button(this); button.setText(title); button.setAllCaps(false);
        button.setOnClickListener(action); root.addView(button, new LinearLayout.LayoutParams(-1, -2));
        return button;
    }
    private void update() {
        filename.setText(source == null ? "还没有选择视频" : sourceName);
        choose.setEnabled(!busy); convert.setEnabled(source != null && !busy);
        cancelButton.setVisibility(busy ? View.VISIBLE : View.GONE);
        play.setEnabled(result != null && !busy); save.setEnabled(result != null && !busy);
        share.setEnabled(saved != null && !busy);
        if (busy) getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        else getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
    }
    private void pick() {
        Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT).setType("video/*");
        intent.addCategory(Intent.CATEGORY_OPENABLE); startActivityForResult(intent, PICK);
    }
    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        if (busy) { Toast.makeText(this, "请先完成或取消当前转换，再分享视频。", Toast.LENGTH_LONG).show(); return; }
        setIntent(intent); acceptShare(intent); update();
    }
    private void acceptShare(Intent intent) {
        if (Intent.ACTION_SEND.equals(intent.getAction())) {
            Uri value = intent.getParcelableExtra(Intent.EXTRA_STREAM);
            if (value != null && "content".equals(value.getScheme())) select(value);
        }
    }
    private void select(Uri value) {
        stopPlayer();
        if (result != null) result.delete();
        result = null; saved = null; source = value; sourceName = "已选择的视频";
        try (Cursor cursor = getContentResolver().query(value, new String[]{OpenableColumns.DISPLAY_NAME}, null, null, null)) {
            if (cursor != null && cursor.moveToFirst()) sourceName = cursor.getString(0);
        } catch (Exception ignored) { }
        if (sourceName == null || sourceName.trim().isEmpty()) sourceName = "视频";
        String base = sourceName.replaceAll("[\\p{Cntrl}/\\\\]", "_");
        int dot = base.lastIndexOf('.'); if (dot > 0) base = base.substring(0, dot);
        if (base.length() > 100) base = base.substring(0, 100);
        outputName = base + ".mp3";
        progress.setProgress(0); status.setText("已选择视频，点击转换即可。原视频会保留。"); update();
    }
    private void convert() {
        if (busy || source == null) return;
        stopPlayer();
        if (result != null) result.delete();
        result = null; saved = null;
        busy = true; cancel.set(false); progress.setProgress(0); progress.setIndeterminate(false);
        status.setText("正在读取音轨…"); update();
        final Uri input = source;
        worker.execute(() -> {
            File target = null;
            try {
                target = File.createTempFile("audio-", ".mp3", getCacheDir());
                Converter.convert(getApplicationContext(), input, target, cancel,
                    percent -> ui(() -> { progress.setProgress(percent); status.setText("正在转换 " + percent + "%"); }));
                final File completed = target;
                runOnUiThread(new ResultDelivery(completed, () -> destroyed, output -> {
                    result = output; busy = false;
                    status.setText("转换完成 · " + String.format(java.util.Locale.ROOT, "%.2f MB", output.length() / 1048576.0) + "，请保存到手机。"); update();
                }));
            } catch (Exception error) {
                if (target != null) target.delete();
                ui(() -> { busy = false; progress.setProgress(0); status.setText(cancel.get() ? "已取消，原视频未改动。" : "转换失败：" + message(error)); update(); });
            }
        });
    }
    private void ui(Runnable action) { runOnUiThread(() -> { if (!destroyed) action.run(); }); }
    private String message(Exception error) {
        if (error instanceof SecurityException) return "无法访问文件，请重新选择视频或保存位置。";
        String detail = error.getMessage(); return detail == null ? "无法处理此文件，请换一个视频重试。" : detail;
    }
    private void saveAs() {
        stopPlayer();
        Intent intent = new Intent(Intent.ACTION_CREATE_DOCUMENT).setType("audio/mpeg");
        intent.addCategory(Intent.CATEGORY_OPENABLE); intent.putExtra(Intent.EXTRA_TITLE, outputName);
        startActivityForResult(intent, SAVE);
    }
    @Override protected void onActivityResult(int request, int code, Intent data) {
        super.onActivityResult(request, code, data);
        if (code != RESULT_OK || data == null || data.getData() == null) return;
        Uri value = data.getData();
        if (request == PICK) {
            try { getContentResolver().takePersistableUriPermission(value, Intent.FLAG_GRANT_READ_URI_PERMISSION); }
            catch (SecurityException ignored) { }
            select(value);
        } else if (request == SAVE && result != null) {
            busy = true; cancel.set(false); status.setText("正在保存…"); update();
            final File input = result;
            worker.execute(() -> {
                try {
                    try (InputStream in = new FileInputStream(input);
                         OutputStream out = getContentResolver().openOutputStream(value, "w")) {
                        if (out == null) throw new IOException("无法打开保存位置");
                        byte[] buffer = new byte[65536]; int n;
                        while ((n = in.read(buffer)) != -1) {
                            if (cancel.get()) throw new CancellationException();
                            out.write(buffer, 0, n);
                        }
                    }
                    if (cancel.get()) throw new CancellationException();
                    ui(() -> { saved = value; busy = false; status.setText("MP3 已保存，可以在所选位置找到，也可以直接分享。"); update(); });
                } catch (Exception error) {
                    try { android.provider.DocumentsContract.deleteDocument(getContentResolver(), value); } catch (Exception ignored) { }
                    ui(() -> { busy = false; status.setText(cancel.get() ? "已取消保存，可重新选择位置。" : "保存失败：" + message(error)); update(); });
                }
            });
        }
    }
    private void preview() {
        if (player != null) { stopPlayer(); return; }
        try {
            player = new MediaPlayer(); player.setDataSource(result.getAbsolutePath());
            player.setOnPreparedListener(p -> { p.start(); play.setText("停止试听"); });
            player.setOnCompletionListener(p -> stopPlayer());
            player.setOnErrorListener((p, what, extra) -> { stopPlayer(); status.setText("试听失败，可以先保存后用音乐播放器打开。"); return true; });
            play.setText("正在准备试听…"); player.prepareAsync();
        } catch (Exception error) { stopPlayer(); status.setText("试听失败：" + message(error)); }
    }
    private void stopPlayer() { if (player != null) { player.release(); player = null; } if (play != null) play.setText("试听 MP3"); }
    private void share() {
        stopPlayer();
        Intent intent = new Intent(Intent.ACTION_SEND).setType("audio/mpeg");
        intent.putExtra(Intent.EXTRA_STREAM, saved);
        intent.setClipData(ClipData.newRawUri("MP3", saved));
        intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        try { startActivity(Intent.createChooser(intent, "分享 MP3")); }
        catch (ActivityNotFoundException error) { status.setText("没有可接收 MP3 的应用，请从保存位置打开。"); }
    }
    private void licenses() {
        try (InputStream in = getAssets().open("LICENSE.txt")) {
            ByteArrayOutputStream out = new ByteArrayOutputStream(); byte[] buffer = new byte[4096]; int n;
            while ((n = in.read(buffer)) != -1) out.write(buffer, 0, n);
            TextView content = text(new String(out.toByteArray(), java.nio.charset.StandardCharsets.UTF_8), 13);
            content.setPadding(dp(16), 0, dp(16), 0); ScrollView scroll = new ScrollView(this); scroll.addView(content);
            new AlertDialog.Builder(this).setTitle("关于与开源许可").setView(scroll).setPositiveButton("关闭", null).show();
        } catch (IOException error) { status.setText("许可文件无法读取。"); }
    }
    @Override protected void onSaveInstanceState(Bundle state) {
        super.onSaveInstanceState(state);
        if (source != null) state.putString("source", source.toString());
        if (saved != null) state.putString("saved", saved.toString());
        if (result != null) state.putString("result", result.getName());
        state.putString("name", sourceName); state.putString("output", outputName); state.putBoolean("busy", busy);
    }
    @Override public void onBackPressed() {
        if (!busy) { super.onBackPressed(); return; }
        new AlertDialog.Builder(this).setMessage("要取消当前操作并退出吗？")
                .setNegativeButton("继续", null).setPositiveButton("取消并退出", (d, which) -> { cancel.set(true); finish(); }).show();
    }
    @Override protected void onPause() { stopPlayer(); super.onPause(); }
    @Override protected void onDestroy() {
        destroyed = true; cancel.set(true); stopPlayer(); worker.shutdown();
        if (isFinishing() && result != null) result.delete();
        super.onDestroy();
    }
}
