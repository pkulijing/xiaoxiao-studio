package cn.minimax.videomp3;

import android.content.Context;
import android.media.*;
import android.net.Uri;
import android.os.SystemClock;
import java.io.*;
import java.nio.*;
import java.util.*;
import java.util.concurrent.CancellationException;
import java.util.concurrent.atomic.AtomicBoolean;

public final class Converter {
    public interface Progress { void update(int percent); }
    public static void convert(Context context, Uri source, File target,
                               AtomicBoolean cancel, Progress progress) throws Exception {
        convert(context, Collections.singletonList(source), target, false, cancel, progress);
    }
    public static void convert(Context context, List<Uri> sources, File target, boolean wav,
                               AtomicBoolean cancel, Progress progress) throws Exception {
        if (sources.isEmpty()) throw new IOException("请先选择文件。");
        boolean success = false;
        try {
            if (wav) {
                try (AudioPipeline.WavOutput output = new AudioPipeline.WavOutput(target)) {
                    decodeAll(context, sources, output::write, cancel, progress);
                    output.finish();
                }
            } else {
                try (OutputStream out = new BufferedOutputStream(new FileOutputStream(target));
                     Mp3Encoder encoder = new Mp3Encoder(AudioPipeline.RATE, 2, out)) {
                    decodeAll(context, sources, encoder::write, cancel, progress);
                    encoder.finish();
                }
            }
            if (cancel.get()) throw new CancellationException();
            progress.update(100); success = true;
        } finally { if (!success) target.delete(); }
    }
    private static void decodeAll(Context context, List<Uri> sources, AudioPipeline.Sink sink,
                                  AtomicBoolean cancel, Progress progress) throws Exception {
        for (int i=0;i<sources.size();i++) {
            final int part = i;
            decode(context, sources.get(i), sink, cancel,
                percent -> progress.update((part*100+percent)/sources.size()));
        }
    }
    private static void decode(Context context, Uri source, AudioPipeline.Sink sink,
                               AtomicBoolean cancel, Progress progress) throws Exception {
        // Read RIFF WAV ourselves: support is independent of manufacturer extractor/codec lists.
        try (InputStream stream = context.getContentResolver().openInputStream(source)) {
            if (stream == null) throw new IOException("无法打开音频文件。");
            BufferedInputStream input = new BufferedInputStream(stream); input.mark(12);
            byte[] header = new byte[12]; int offset=0, count;
            while(offset<12 && (count=input.read(header,offset,12-offset))!=-1) offset+=count;
            input.reset();
            if(offset==12 && WavReader.isWave(header)) {
                WavReader.decode(input,sink,cancel::get,progress::update); return;
            }
        }
        MediaExtractor extractor = new MediaExtractor();
        MediaCodec decoder = null;
        AudioPipeline.Normalizer normalizer = null;
        try {
            extractor.setDataSource(context, source, null);
            MediaFormat format = null;
            for (int i = 0; i < extractor.getTrackCount(); i++) {
                MediaFormat track = extractor.getTrackFormat(i);
                String mime = track.getString(MediaFormat.KEY_MIME);
                if (mime != null && mime.startsWith("audio/")) {
                    extractor.selectTrack(i); format = track; break;
                }
            }
            if (format == null) throw new IOException("文件没有可读取的音轨，请选择视频、MP3 或 WAV。");
            long duration = format.containsKey(MediaFormat.KEY_DURATION)
                    ? format.getLong(MediaFormat.KEY_DURATION) : 0;
            // WAV PCM is already decoded. Devices need not provide a MediaCodec raw decoder.
            if ("audio/raw".equals(format.getString(MediaFormat.KEY_MIME))) {
                decodeRaw(extractor, format, sink, cancel, progress, duration);
                return;
            }
            format.setInteger(MediaFormat.KEY_PCM_ENCODING, AudioFormat.ENCODING_PCM_16BIT);
            decoder = MediaCodec.createDecoderByType(format.getString(MediaFormat.KEY_MIME));
            decoder.configure(format, null, null, 0);
            decoder.start();
            MediaCodec.BufferInfo info = new MediaCodec.BufferInfo();
            boolean inputDone = false, outputDone = false;
            long lastActivity = SystemClock.elapsedRealtime();
            long frames = 0;
            int channels = 0, rate = 0, pcmEncoding = AudioFormat.ENCODING_PCM_16BIT;
            int lastPercent = -1;
            while (!outputDone) {
                if (cancel.get()) throw new CancellationException();
                if (SystemClock.elapsedRealtime() - lastActivity > 30000)
                    throw new IOException("读取音轨超时，请重试或换一个本地文件。");
                if (!inputDone) {
                    int index = decoder.dequeueInputBuffer(10000);
                    if (index >= 0) {
                        ByteBuffer input = decoder.getInputBuffer(index);
                        int size = extractor.readSampleData(input, 0);
                        if (size < 0) {
                            decoder.queueInputBuffer(index, 0, 0, 0, MediaCodec.BUFFER_FLAG_END_OF_STREAM);
                            inputDone = true;
                        } else {
                            decoder.queueInputBuffer(index, 0, size, extractor.getSampleTime(), 0);
                            extractor.advance();
                        }
                        lastActivity = SystemClock.elapsedRealtime();
                    }
                }
                int index = decoder.dequeueOutputBuffer(info, 10000);
                if (index == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED) {
                    MediaFormat pcm = decoder.getOutputFormat();
                    int nextChannels = pcm.getInteger(MediaFormat.KEY_CHANNEL_COUNT);
                    int nextRate = pcm.getInteger(MediaFormat.KEY_SAMPLE_RATE);
                    if (normalizer != null && (channels != nextChannels || rate != nextRate))
                        throw new IOException("暂不支持中途改变采样率或声道的文件。");
                    channels = nextChannels; rate = nextRate;
                    pcmEncoding = pcm.containsKey(MediaFormat.KEY_PCM_ENCODING)
                            ? pcm.getInteger(MediaFormat.KEY_PCM_ENCODING) : AudioFormat.ENCODING_PCM_16BIT;
                    if (pcmEncoding != AudioFormat.ENCODING_PCM_16BIT && pcmEncoding != AudioFormat.ENCODING_PCM_FLOAT)
                        throw new IOException("暂不支持此音轨的 PCM 格式。");
                    if (normalizer == null) normalizer = new AudioPipeline.Normalizer(rate, channels, sink);
                    lastActivity = SystemClock.elapsedRealtime();
                } else if (index >= 0) {
                    try {
                        if (info.size > 0 && (info.flags & MediaCodec.BUFFER_FLAG_CODEC_CONFIG) == 0) {
                            if (normalizer == null) throw new IOException("未能读取音轨格式。");
                            ByteBuffer pcm = decoder.getOutputBuffer(index).order(ByteOrder.nativeOrder());
                            pcm.position(info.offset); pcm.limit(info.offset + info.size);
                            int bytes = pcmEncoding == AudioFormat.ENCODING_PCM_FLOAT ? 4 : 2;
                            if (info.size % (bytes * channels) != 0) throw new IOException("音轨数据不完整。");
                            short[] samples = new short[info.size / bytes];
                            for (int i = 0; i < samples.length; i++) {
                                if (bytes == 2) samples[i] = pcm.getShort();
                                else samples[i] = (short)Math.round(Math.max(-1f, Math.min(1f, pcm.getFloat())) * 32767);
                            }
                            normalizer.write(samples);
                            frames += samples.length / channels;
                            int percent = duration > 0 ? (int)Math.min(99, Math.max(0, info.presentationTimeUs * 100 / duration)) : 0;
                            if (percent != lastPercent) { progress.update(percent); lastPercent = percent; }
                        }
                        outputDone = (info.flags & MediaCodec.BUFFER_FLAG_END_OF_STREAM) != 0;
                        lastActivity = SystemClock.elapsedRealtime();
                    } finally { decoder.releaseOutputBuffer(index, false); }
                }
            }
            if (cancel.get()) throw new CancellationException();
            if (normalizer == null || frames == 0) throw new IOException("文件中没有可转换的声音。");
            normalizer.finish();
        } finally {
            if (decoder != null) decoder.release();
            extractor.release();
        }
    }
    private static void decodeRaw(MediaExtractor extractor, MediaFormat format, AudioPipeline.Sink sink,
                                  AtomicBoolean cancel, Progress progress, long duration) throws Exception {
        int channels = format.getInteger(MediaFormat.KEY_CHANNEL_COUNT);
        int rate = format.getInteger(MediaFormat.KEY_SAMPLE_RATE);
        int encoding = format.containsKey(MediaFormat.KEY_PCM_ENCODING)
                ? format.getInteger(MediaFormat.KEY_PCM_ENCODING) : AudioFormat.ENCODING_PCM_16BIT;
        int bytes = encoding == AudioFormat.ENCODING_PCM_8BIT ? 1 : encoding == AudioFormat.ENCODING_PCM_16BIT ? 2
                : encoding == 21 ? 3 : encoding == 22 || encoding == AudioFormat.ENCODING_PCM_FLOAT ? 4 : 0;
        if (bytes == 0) throw new IOException("暂不支持此 WAV 的 PCM 格式。");
        int capacity = format.containsKey(MediaFormat.KEY_MAX_INPUT_SIZE) ? format.getInteger(MediaFormat.KEY_MAX_INPUT_SIZE) : 1024*1024;
        if (capacity <= 0 || capacity > 16*1024*1024) throw new IOException("WAV 数据块过大或格式无效。");
        ByteBuffer buffer = ByteBuffer.allocate(capacity).order(ByteOrder.LITTLE_ENDIAN);
        AudioPipeline.Normalizer normalizer = new AudioPipeline.Normalizer(rate,channels,sink);
        long frames = 0; int lastPercent = -1;
        while (true) {
            if (cancel.get()) throw new CancellationException();
            buffer.clear(); int size = extractor.readSampleData(buffer,0);
            if (size < 0) break;
            if (size == 0 || size % (bytes*channels) != 0) throw new IOException("WAV 数据不完整。");
            buffer.position(0); buffer.limit(size);
            short[] pcm = new short[size/bytes];
            for(int i=0;i<pcm.length;i++) {
                if(bytes == 1) pcm[i]=(short)(((buffer.get() & 255)-128)<<8);
                else if(bytes == 2) pcm[i]=buffer.getShort();
                else if(encoding == AudioFormat.ENCODING_PCM_FLOAT)
                    pcm[i]=(short)Math.round(Math.max(-1f,Math.min(1f,buffer.getFloat()))*32767);
                else if(bytes == 4) pcm[i]=(short)(buffer.getInt()>>16);
                else { buffer.get(); int low=buffer.get() & 255; pcm[i]=(short)(low | buffer.get()<<8); }
            }
            normalizer.write(pcm); frames += pcm.length/channels;
            int percent = duration > 0 ? (int)Math.min(99,Math.max(0,extractor.getSampleTime()*100/duration)) : 0;
            if(percent != lastPercent) { progress.update(percent); lastPercent=percent; }
            if(!extractor.advance()) break;
        }
        if(frames == 0) throw new IOException("WAV 中没有可转换的声音。");
        if(cancel.get()) throw new CancellationException();
        normalizer.finish();
    }

}
