package cn.minimax.videomp3;

import android.content.Context;
import android.media.*;
import android.net.Uri;
import android.os.SystemClock;
import java.io.*;
import java.nio.*;
import java.util.concurrent.CancellationException;
import java.util.concurrent.atomic.AtomicBoolean;

public final class Converter {
    public interface Progress { void update(int percent); }
    public static void convert(Context context, Uri source, File target,
                               AtomicBoolean cancel, Progress progress) throws Exception {
        MediaExtractor extractor = new MediaExtractor();
        MediaCodec decoder = null;
        Mp3Encoder encoder = null;
        boolean success = false;
        try (OutputStream out = new BufferedOutputStream(new FileOutputStream(target))) {
            extractor.setDataSource(context, source, null);
            MediaFormat format = null;
            for (int i = 0; i < extractor.getTrackCount(); i++) {
                MediaFormat track = extractor.getTrackFormat(i);
                String mime = track.getString(MediaFormat.KEY_MIME);
                if (mime != null && mime.startsWith("audio/")) {
                    extractor.selectTrack(i); format = track; break;
                }
            }
            if (format == null) throw new IOException("这个视频没有音轨，请选择带声音的视频。");
            long duration = format.containsKey(MediaFormat.KEY_DURATION)
                    ? format.getLong(MediaFormat.KEY_DURATION) : 0;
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
                    throw new IOException("读取音轨超时，请重试或换一个本地视频。");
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
                    if (encoder != null && (channels != nextChannels || rate != nextRate))
                        throw new IOException("暂不支持中途改变采样率或声道的视频。");
                    channels = nextChannels; rate = nextRate;
                    pcmEncoding = pcm.containsKey(MediaFormat.KEY_PCM_ENCODING)
                            ? pcm.getInteger(MediaFormat.KEY_PCM_ENCODING) : AudioFormat.ENCODING_PCM_16BIT;
                    if (pcmEncoding != AudioFormat.ENCODING_PCM_16BIT && pcmEncoding != AudioFormat.ENCODING_PCM_FLOAT)
                        throw new IOException("暂不支持此音轨的 PCM 格式。");
                    if (encoder == null) encoder = new Mp3Encoder(rate, channels, out);
                    lastActivity = SystemClock.elapsedRealtime();
                } else if (index >= 0) {
                    try {
                        if (info.size > 0 && (info.flags & MediaCodec.BUFFER_FLAG_CODEC_CONFIG) == 0) {
                            if (encoder == null) throw new IOException("未能读取音轨格式。");
                            ByteBuffer pcm = decoder.getOutputBuffer(index).order(ByteOrder.nativeOrder());
                            pcm.position(info.offset); pcm.limit(info.offset + info.size);
                            int bytes = pcmEncoding == AudioFormat.ENCODING_PCM_FLOAT ? 4 : 2;
                            if (info.size % (bytes * channels) != 0) throw new IOException("音轨数据不完整。");
                            short[] samples = new short[info.size / bytes];
                            for (int i = 0; i < samples.length; i++) {
                                if (bytes == 2) samples[i] = pcm.getShort();
                                else samples[i] = (short)Math.round(Math.max(-1f, Math.min(1f, pcm.getFloat())) * 32767);
                            }
                            encoder.write(samples);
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
            if (encoder == null || frames == 0) throw new IOException("视频中没有可转换的声音。");
            encoder.finish();
            progress.update(100);
            success = true;
        } finally {
            if (encoder != null) encoder.close();
            if (decoder != null) decoder.release();
            extractor.release();
            if (!success) target.delete();
        }
    }
}
