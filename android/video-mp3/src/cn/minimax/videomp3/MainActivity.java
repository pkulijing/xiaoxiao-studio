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
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicBoolean;

public final class MainActivity extends Activity {
    private static final int PICK = 1, SAVE = 2;
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private final AtomicBoolean cancel = new AtomicBoolean();
    private Uri source, saved;
    private final ArrayList<Uri> sources = new ArrayList<>();
    private final ArrayList<String> names = new ArrayList<>();
    private int mode;
    private boolean wav;
    private RadioGroup modes, formats;

    private LinearLayout files;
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
        root.addView(text("视频提取 · WAV 转 MP3 · 音频合并 · 完全离线", 17));
        root.addView(text("所有处理都在手机上完成，不上传，不使用模型。", 15));
        modes = new RadioGroup(this);
        String[] labels = {"视频转 MP3", "WAV 转 MP3", "MP3 / WAV 合并"};
        for (int i=0;i<labels.length;i++) { RadioButton option = new RadioButton(this); option.setText(labels[i]); option.setTextColor(0xffe3e9ef); option.setId(100+i); modes.addView(option); }
        modes.check(100); root.addView(modes);
        modes.setOnCheckedChangeListener((group,id) -> { mode=id-100; clearSelection(); update(); });
        formats = new RadioGroup(this); formats.setOrientation(LinearLayout.HORIZONTAL);
        RadioButton mp3 = new RadioButton(this); mp3.setId(200); mp3.setText("MP3 · 128 kbps"); mp3.setTextColor(0xffe3e9ef); formats.addView(mp3);
        RadioButton wavOption = new RadioButton(this); wavOption.setId(201); wavOption.setText("WAV · PCM16"); wavOption.setTextColor(0xffe3e9ef); formats.addView(wavOption);
        formats.check(200); root.addView(formats);
        formats.setOnCheckedChangeListener((group,id) -> { wav=id==201; clearResult(); update(); });
        choose = button(root, "选择视频", v -> pick());
        filename = text("还没有选择视频", 16); root.addView(filename);
        files = new LinearLayout(this); files.setOrientation(LinearLayout.VERTICAL); root.addView(files);
        convert = button(root, "转换为 MP3", v -> convert());
        progress = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progress.setMax(100); root.addView(progress, new LinearLayout.LayoutParams(-1, dp(12)));
        status = text("选择一个带声音的本地视频即可开始。", 15); root.addView(status);
        cancelButton = button(root, "取消转换", v -> { cancel.set(true); status.setText("正在取消…"); });
        play = button(root, "试听音频", v -> preview());
        save = button(root, "保存音频到手机", v -> saveAs());
        share = button(root, "分享已保存的音频", v -> share());
        root.addView(text("处理时请保持本页打开。合并按列表顺序拼接，不加间隔。统一为 44.1 kHz 立体声；支持系统能解码的 MP3、WAV 及视频音轨，原文件保留。MP3 会重新有损编码。", 14));
        button(root, "关于与开源许可", v -> licenses());
        if (state != null) {
            mode = state.getInt("mode",0); modes.check(100+mode);
            wav = state.getBoolean("wav"); formats.check(wav ? 201 : 200);
            ArrayList<String> restored = state.getStringArrayList("sources");
            ArrayList<String> restoredNames = state.getStringArrayList("names");
            if (restored != null && restoredNames != null && restored.size() == restoredNames.size()) {
                for(String value : restored) sources.add(Uri.parse(value)); names.addAll(restoredNames);
            }
            source = sources.isEmpty() ? null : sources.get(0); saved = uri(state.getString("saved"));
            sourceName = state.getString("name", ""); outputName = state.getString("output", "声音.mp3");
            String cache = state.getString("result");
            if (cache != null) {
                File candidate = new File(getCacheDir(), new File(cache).getName());
                if (candidate.isFile() && candidate.length() > 0) result = candidate;
            }
            if (result != null) status.setText("音频已就绪，可以试听或保存。");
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
        source = sources.isEmpty() ? null : sources.get(0);
        filename.setText(sources.isEmpty() ? "还没有选择文件" : mode == 2 ? "已选择 " + sources.size() + " 个文件，按下列顺序合并" : names.get(0));
        choose.setText(mode == 0 ? "选择视频" : mode == 1 ? "选择 WAV" : "添加 MP3 / WAV（可多选）");
        choose.setEnabled(!busy); convert.setEnabled(!sources.isEmpty() && (mode != 2 || sources.size() >= 2) && !busy);
        convert.setText(mode == 2 ? "按顺序合并为 " + (wav ? "WAV" : "MP3") : "转换为 MP3");
        formats.setVisibility(mode == 2 ? View.VISIBLE : View.GONE);
        for (int i=0;i<modes.getChildCount();i++) modes.getChildAt(i).setEnabled(!busy);
        for (int i=0;i<formats.getChildCount();i++) formats.getChildAt(i).setEnabled(!busy);
        files.removeAllViews();
        if (mode == 2) for (int i=0;i<sources.size();i++) {
            final int index=i;
            LinearLayout row = new LinearLayout(this); row.setOrientation(LinearLayout.VERTICAL);
            row.addView(text((i+1)+". "+names.get(i),15));
            LinearLayout actions = new LinearLayout(this);
            Button up=button(actions,"上移",v -> move(index,-1)); up.setEnabled(!busy && i>0);
            Button down=button(actions,"下移",v -> move(index,1)); down.setEnabled(!busy && i<sources.size()-1);
            Button remove=button(actions,"移除",v -> { sources.remove(index); names.remove(index); clearResult(); update(); }); remove.setEnabled(!busy);
            for(int j=0;j<actions.getChildCount();j++) actions.getChildAt(j).setLayoutParams(new LinearLayout.LayoutParams(0,-2,1));
            row.addView(actions); files.addView(row);
        }
        cancelButton.setVisibility(busy ? View.VISIBLE : View.GONE);
        play.setEnabled(result != null && !busy); save.setEnabled(result != null && !busy);
        share.setEnabled(saved != null && !busy);
        if (busy) getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        else getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
    }
    private void pick() {
        Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT).setType(mode == 0 ? "video/*" : "audio/*");
        if (mode != 0) intent.putExtra(Intent.EXTRA_MIME_TYPES, mode == 1 ? new String[]{"audio/wav", "audio/x-wav", "audio/wave", "audio/vnd.wave"} : new String[]{"audio/mpeg", "audio/mp3", "audio/wav", "audio/x-wav", "audio/wave", "audio/vnd.wave"});
        intent.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, mode == 2);
        intent.addCategory(Intent.CATEGORY_OPENABLE); startActivityForResult(intent, PICK);
    }
    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        if (busy) { Toast.makeText(this, "请先完成或取消当前转换，再分享视频。", Toast.LENGTH_LONG).show(); return; }
        setIntent(intent); acceptShare(intent); update();
    }
    private void acceptShare(Intent intent) {
        if (Intent.ACTION_SEND_MULTIPLE.equals(intent.getAction())) {
            ArrayList<Uri> values=intent.getParcelableArrayListExtra(Intent.EXTRA_STREAM);
            if(values != null) { modes.check(102); clearSelection(); for(Uri value:values) if(value!=null && "content".equals(value.getScheme())) select(value); }
        } else if (Intent.ACTION_SEND.equals(intent.getAction())) {
            Uri value = intent.getParcelableExtra(Intent.EXTRA_STREAM);
            if (value != null && "content".equals(value.getScheme())) {
                String type=intent.getType();
                modes.check(type!=null && type.startsWith("audio/") ? (type.contains("wav") || type.contains("wave") ? 101 : 102) : 100);
                clearSelection(); select(value);
            }
        }
    }
    private void clearResult() {
        stopPlayer(); if(result != null) result.delete(); result=null; saved=null;
    }
    private void clearSelection() {
        clearResult(); sources.clear(); names.clear(); source=null; wav=false;
        if(formats != null) formats.check(200);
    }
    private void move(int index,int direction) {
        Collections.swap(sources,index,index+direction); Collections.swap(names,index,index+direction); clearResult(); update();
    }
    private void select(Uri value) {
        if(mode != 2) { sources.clear(); names.clear(); }
        clearResult();
        String name="已选择的文件";
        try(Cursor cursor=getContentResolver().query(value,new String[]{OpenableColumns.DISPLAY_NAME},null,null,null)) {
            if(cursor != null && cursor.moveToFirst()) {
                String display = cursor.getString(0);
                if(display != null && !display.trim().isEmpty()) name=display.trim();
            }
        } catch(Exception ignored) {}
        sources.add(value); names.add(name); source=sources.get(0); sourceName=names.get(0);
        progress.setProgress(0); status.setText(mode == 2 ? "可以继续添加、调整顺序或移除文件。至少选择两个音频。" : "已选择文件，点击转换即可。原文件会保留。"); update();
    }
    private String mime() { return outputName.endsWith(".wav") ? "audio/wav" : "audio/mpeg"; }
    private void convert() {
        if (busy || source == null || (mode == 2 && sources.size() < 2)) return;
        stopPlayer();
        if (result != null) result.delete();
        result = null; saved = null;
        busy = true; cancel.set(false); progress.setProgress(0); progress.setIndeterminate(false);
        status.setText("正在读取音轨…"); update();
        final ArrayList<Uri> input = new ArrayList<>(sources);
        final boolean outputWav = mode == 2 && wav;
        String base = mode == 2 ? "合并音频" : sourceName.replaceAll("[\\p{Cntrl}/\\\\]", "_").trim();
        int dot=base.lastIndexOf('.'); if(dot>0) base=base.substring(0,dot).trim();
        if(base.isEmpty() || base.startsWith(".")) base="已选择的文件";
        if(base.length()>100) base=base.substring(0,100);
        outputName=base+(outputWav ? ".wav" : ".mp3");
        worker.execute(() -> {
            File target = null;
            try {
                target = File.createTempFile("audio-", outputWav ? ".wav" : ".mp3", getCacheDir());
                Converter.convert(getApplicationContext(), input, target, outputWav, cancel,
                    percent -> ui(() -> { progress.setProgress(percent); status.setText("正在转换 " + percent + "%"); }));
                final File completed = target;
                runOnUiThread(new ResultDelivery(completed, () -> destroyed, output -> {
                    result = output; busy = false;
                    status.setText("转换完成 · " + String.format(java.util.Locale.ROOT, "%.2f MB", output.length() / 1048576.0) + "，请保存到手机。"); update();
                }));
            } catch (Exception error) {
                if (target != null) target.delete();
                ui(() -> { busy = false; progress.setProgress(0); status.setText(cancel.get() ? "已取消，原文件未改动。" : "转换失败：" + message(error)); update(); });
            }
        });
    }
    private void ui(Runnable action) { runOnUiThread(() -> { if (!destroyed) action.run(); }); }
    private String message(Exception error) {
        if (error instanceof SecurityException) return "无法访问文件，请重新选择文件或保存位置。";
        String detail = error.getMessage(); return detail == null ? "无法处理此文件，请换一个文件重试。" : detail;
    }
    private void saveAs() {
        stopPlayer();
        Intent intent = new Intent(Intent.ACTION_CREATE_DOCUMENT).setType(mime());
        intent.addCategory(Intent.CATEGORY_OPENABLE); intent.putExtra(Intent.EXTRA_TITLE, outputName);
        startActivityForResult(intent, SAVE);
    }
    @Override protected void onActivityResult(int request, int code, Intent data) {
        super.onActivityResult(request, code, data);
        if (code != RESULT_OK || data == null) return;
        Uri value = data.getData();
        if (request == PICK) {
            ArrayList<Uri> picked = new ArrayList<>();
            if(data.getClipData() != null) {
                for(int i=0;i<data.getClipData().getItemCount();i++) {
                    Uri itemUri=data.getClipData().getItemAt(i).getUri();
                    if(itemUri != null) picked.add(itemUri);
                }
            } else if(value != null) picked.add(value);
            for(Uri item : picked) {
                try { getContentResolver().takePersistableUriPermission(item, Intent.FLAG_GRANT_READ_URI_PERMISSION); } catch(SecurityException ignored) {}
                select(item); if(mode != 2) break;
            }
        } else if (request == SAVE && result != null && value != null) {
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
                    ui(() -> { saved = value; busy = false; status.setText("音频已保存，可以在所选位置找到，也可以直接分享。"); update(); });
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
    private void stopPlayer() { if (player != null) { player.release(); player = null; } if (play != null) play.setText("试听音频"); }
    private void share() {
        stopPlayer();
        Intent intent = new Intent(Intent.ACTION_SEND).setType(mime());
        intent.putExtra(Intent.EXTRA_STREAM, saved);
        intent.setClipData(ClipData.newRawUri("音频", saved));
        intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        try { startActivity(Intent.createChooser(intent, "分享音频")); }
        catch (ActivityNotFoundException error) { status.setText("没有可接收音频的应用，请从保存位置打开。"); }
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
        ArrayList<String> values=new ArrayList<>(); for(Uri item:sources) values.add(item.toString());
        state.putStringArrayList("sources",values); state.putStringArrayList("names",new ArrayList<>(names));
        state.putInt("mode",mode); state.putBoolean("wav",wav);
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
