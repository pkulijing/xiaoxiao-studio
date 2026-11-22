package cn.minimax.videomp3;
import java.io.*;
public final class EncoderTest {
    public static void main(String[] args) throws Exception {
        for (int channels : new int[]{1, 2}) {
            for (int rate : new int[]{16000, 44100, 48000}) {
                File file = new File(args[0], "tone-" + channels + "-" + rate + ".mp3");
                try (OutputStream out = new FileOutputStream(file);
                     Mp3Encoder encoder = new Mp3Encoder(rate, channels, out)) {
                    for (int pos = 0; pos < rate * 2; pos += 1024) {
                        int n = Math.min(1024, rate * 2 - pos);
                        short[] pcm = new short[n * channels];
                        for (int i = 0; i < n; i++) {
                            pcm[i * channels] = (short)(Math.sin((pos + i) * 2 * Math.PI * 440 / rate) * 12000);
                            if (channels == 2) pcm[i * 2 + 1] = (short)(Math.sin((pos + i) * 2 * Math.PI * 880 / rate) * 6000);
                        }
                        encoder.write(pcm);
                    }
                    encoder.finish();
                }
                if (file.length() < 1000) throw new AssertionError("empty MP3");
            }
        }
        try { new Mp3Encoder(48000, 6, new ByteArrayOutputStream()); throw new AssertionError("channels"); }
        catch (IllegalArgumentException expected) { }
        try { new Mp3Encoder(0, 1, new ByteArrayOutputStream()); throw new AssertionError("rate"); }
        catch (IllegalArgumentException expected) { }
        try (Mp3Encoder encoder = new Mp3Encoder(44100, 2, new ByteArrayOutputStream())) {
            try { encoder.write(new short[3]); throw new AssertionError("partial frame"); }
            catch (IllegalArgumentException expected) { }
        }
        System.out.println("Encoder tests passed");
    }
}
