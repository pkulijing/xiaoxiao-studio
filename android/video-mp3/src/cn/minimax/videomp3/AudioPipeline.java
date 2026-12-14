package cn.minimax.videomp3;

import java.io.*;
import java.util.Arrays;

/** Bounded-memory PCM16 normalization for sequential audio, independent of Android. */
public final class AudioPipeline {
    public static final int RATE = 44100;
    public interface Sink { void write(short[] samples) throws IOException; }
    public static final class Normalizer {
        private final int rate, channels;
        private final Sink sink;
        private long inputFrames, outputFrames;
        private short left, right;
        private final short[] buffer = new short[4096];
        private int used;
        private boolean finished;
        public Normalizer(int rate, int channels, Sink sink) {
            if (rate < 8000 || rate > 192000 || (channels != 1 && channels != 2))
                throw new IllegalArgumentException("仅支持 8–192 kHz 单声道或立体声。");
            this.rate = rate; this.channels = channels; this.sink = sink;
        }
        public void write(short[] samples) throws IOException {
            if (finished) throw new IllegalStateException("normalizer finished");
            if (samples.length % channels != 0) throw new IOException("音轨数据不完整。");
            for (int i = 0; i < samples.length; i += channels) {
                short l = samples[i], r = channels == 1 ? l : samples[i+1];
                long position = inputFrames++;
                if (position == 0) { left = l; right = r; }
                while (outputFrames * rate <= position * RATE) {
                    double blend = position == 0 ? 1 : (outputFrames * rate - (position - 1) * RATE) / (double)RATE;
                    emit((short)Math.round(left + (l-left)*blend), (short)Math.round(right + (r-right)*blend));
                    outputFrames++;
                }
                left = l; right = r;
            }
            flush();
        }
        private void emit(short l, short r) throws IOException {
            buffer[used++] = l; buffer[used++] = r;
            if (used == buffer.length) flush();
        }
        private void flush() throws IOException {
            if (used != 0) { sink.write(Arrays.copyOf(buffer,used)); used = 0; }
        }
        public void finish() throws IOException {
            if (finished) return;
            while (outputFrames * rate < inputFrames * RATE) { emit(left,right); outputFrames++; }
            flush(); finished = true;
        }
    }
    public static final class WavOutput implements AutoCloseable {
        private final RandomAccessFile output;
        private long bytes;
        private boolean finished;
        public WavOutput(File target) throws IOException {
            RandomAccessFile file = new RandomAccessFile(target, "rw");
            try {
                file.setLength(0);
                file.write(new byte[44]);
            } catch (IOException | RuntimeException error) {
                try { file.close(); } catch (IOException suppressed) { error.addSuppressed(suppressed); }
                throw error;
            }
            output = file;
        }
        public void write(short[] pcm) throws IOException {
            if (finished) throw new IllegalStateException("WAV finished");
            if (pcm.length % 2 != 0) throw new IOException("PCM frame incomplete");
            if (bytes + pcm.length * 2L > 0xffffffffL - 36) throw new IOException("WAV 超过 4 GB，请缩短音频或选择 MP3。");
            byte[] buffer = new byte[pcm.length*2];
            for (int i=0;i<pcm.length;i++) { buffer[2*i]=(byte)pcm[i]; buffer[2*i+1]=(byte)(pcm[i]>>>8); }
            output.write(buffer); bytes += buffer.length;
        }
        private void little(long n, int size) throws IOException { for (int i=0;i<size;i++) output.write((int)(n >>> (8*i)) & 255); }
        public void finish() throws IOException {
            if (finished) return;
            output.seek(0); output.writeBytes("RIFF"); little(36+bytes,4); output.writeBytes("WAVEfmt ");
            little(16,4); little(1,2); little(2,2); little(RATE,4); little(RATE*4,4); little(4,2); little(16,2);
            output.writeBytes("data"); little(bytes,4); finished=true;
        }
        public void close() throws IOException { output.close(); }
    }
}
