package cn.minimax.videomp3;

import de.sciss.jump3r.mp3.*;
import de.sciss.jump3r.mpg.*;
import java.io.*;

/** Small streaming adapter: PCM16 interleaved -> CBR MP3; no desktop sound APIs. */
public final class Mp3Encoder implements AutoCloseable {
    private final Lame lame = new Lame();
    private final LameGlobalFlags flags;
    private final OutputStream output;
    private final int channels;
    private boolean finished;
    private boolean closed;
    public Mp3Encoder(int rate, int channels, OutputStream output) {
        if ((channels != 1 && channels != 2) || rate < 8000 || rate > 192000)
            throw new IllegalArgumentException("仅支持 8–192 kHz 的单声道或立体声音轨");
        this.channels = channels;
        this.output = output;
        GainAnalysis gain = new GainAnalysis();
        BitStream bits = new BitStream();
        Presets presets = new Presets();
        QuantizePVT privateQuant = new QuantizePVT();
        Quantize quant = new Quantize();
        VBRTag vbr = new VBRTag();
        de.sciss.jump3r.mp3.Version version = new de.sciss.jump3r.mp3.Version();
        ID3Tag id3 = new ID3Tag();
        Reservoir reservoir = new Reservoir();
        Takehiro takehiro = new Takehiro();
        MPGLib mpg = new MPGLib();
        Interface intf = new Interface();
        Common common = new Common();
        lame.setModules(gain, bits, presets, privateQuant, quant, vbr, version, id3, mpg);
        bits.setModules(gain, mpg, version, vbr);
        id3.setModules(bits, version);
        presets.setModules(lame);
        quant.setModules(bits, reservoir, privateQuant, takehiro);
        privateQuant.setModules(takehiro, reservoir, lame.enc.psy);
        reservoir.setModules(bits);
        takehiro.setModules(privateQuant);
        vbr.setModules(lame, bits, version);
        mpg.setModules(intf, common);
        intf.setModules(vbr, common);
        flags = lame.lame_init();
        flags.num_channels = channels;
        flags.in_samplerate = rate;
        flags.mode = channels == 1 ? MPEGMode.MONO : MPEGMode.JOINT_STEREO;
        flags.brate = 128;
        flags.quality = 5;
        flags.bWriteVbrTag = false; // streaming output cannot rewrite the first frame
        flags.write_id3tag_automatic = false;
        if (lame.lame_init_params(flags) < 0) {
            lame.lame_close(flags);
            throw new IllegalArgumentException("无法初始化 MP3 编码器");
        }
    }
    public void write(short[] pcm) throws IOException {
        if (finished || closed) throw new IllegalStateException("encoder finished");
        if (pcm.length % channels != 0) throw new IllegalArgumentException("PCM frame incomplete");
        // Bound encoder buffers regardless of decoder output size.
        for (int start = 0; start < pcm.length; start += 1152 * channels) {
            int count = Math.min(1152, (pcm.length - start) / channels);
            int[] left = new int[count];
            int[] right = new int[count];
            for (int i = 0; i < count; i++) {
                left[i] = pcm[start + i * channels] << 16;
                right[i] = channels == 2 ? pcm[start + i * channels + 1] << 16 : left[i];
            }
            byte[] encoded = new byte[10000];
            int size = lame.lame_encode_buffer_int(flags, left, right, count, encoded, 0, encoded.length);
            emit(encoded, size);
        }
    }
    private void emit(byte[] data, int size) throws IOException {
        if (size < 0) throw new IOException("MP3 编码失败：" + size);
        output.write(data, 0, size);
    }
    public void finish() throws IOException {
        if (closed) throw new IllegalStateException("encoder closed");
        if (!finished) {
            byte[] tail = new byte[16384];
            emit(tail, lame.lame_encode_flush(flags, tail, 0, tail.length));
            output.flush();
            finished = true;
        }
    }
    public void close() {
        if (!closed) { lame.lame_close(flags); closed = true; }
    }
}
