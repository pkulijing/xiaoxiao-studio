package cn.minimax.videomp3;
import java.io.*;
import java.util.*;
public final class AudioPipelineTest {
    private static void check(boolean value) { if (!value) throw new AssertionError(); }
    public static void main(String[] args) throws Exception {
        List<Short> values = new ArrayList<>();
        AudioPipeline.Normalizer n = new AudioPipeline.Normalizer(22050, 1, pcm -> { for (short v : pcm) values.add(v); });
        n.write(new short[]{0}); n.write(new short[]{1000}); n.finish();
        check(values.equals(Arrays.asList((short)0,(short)0,(short)500,(short)500,(short)1000,(short)1000,(short)1000,(short)1000)));
        for (int rate : new int[]{8000,16000,44100,48000,96000}) {
            final long[] count = {0};
            AudioPipeline.Normalizer normalizer = new AudioPipeline.Normalizer(rate,2,pcm -> { count[0] += pcm.length / 2; for(int i=0;i<pcm.length;i+=2) { check(pcm[i]==1234); check(pcm[i+1]==-456); } });
            short[] pcm = new short[rate * 2];
            for (int i=0;i<pcm.length;i+=2) { pcm[i]=1234; pcm[i+1]=-456; }
            for(int start=0;start<pcm.length;start+=514) normalizer.write(Arrays.copyOfRange(pcm,start,Math.min(start+514,pcm.length)));
            normalizer.finish(); check(count[0] == 44100);
        }
        try { new AudioPipeline.Normalizer(44100,3, pcm -> {}); throw new AssertionError(); } catch(IllegalArgumentException expected) {}
        File target = new File(args[0],"merged.wav");
        try(AudioPipeline.WavOutput wav = new AudioPipeline.WavOutput(target)) {
            for(int rate : new int[]{16000,48000}) {
                AudioPipeline.Normalizer normalizer = new AudioPipeline.Normalizer(rate,1,wav::write);
                short[] pcm = new short[rate];
                for(int i=0;i<rate;i++) pcm[i]=(short)(10000*Math.sin(2*Math.PI*(rate==16000?440:880)*i/rate));
                normalizer.write(pcm); normalizer.finish();
            }
            wav.finish();
        }
        try(RandomAccessFile wav=new RandomAccessFile(target,"r")) { check(wav.length()==44+44100*2*2*2); }
        try(OutputStream output = new FileOutputStream(new File(args[0],"merged.mp3"));
            Mp3Encoder encoder = new Mp3Encoder(44100,2,output);
            RandomAccessFile wav = new RandomAccessFile(target,"r")) {
            wav.seek(44); byte[] bytes=new byte[4096]; int size;
            while((size=wav.read(bytes))!=-1) {
                short[] samples=new short[size/2];
                for(int i=0;i<samples.length;i++) samples[i]=(short)((bytes[2*i]&255)|(bytes[2*i+1]<<8));
                encoder.write(samples);
            }
            encoder.finish();
        }
        AudioPipeline.Normalizer empty = new AudioPipeline.Normalizer(44100,1,pcm -> { throw new AssertionError(); }); empty.finish();
        try { new AudioPipeline.Normalizer(44100,2,pcm -> {}).write(new short[]{1}); throw new AssertionError(); } catch(IOException expected) {}
        final long[] decoded={0};
        try(InputStream in = new FileInputStream(target)) {
            WavReader.decode(in,pcm -> decoded[0]+=pcm.length/2,()->false,percent -> {});
        }
        check(decoded[0]==88200);
        byte[] wave=java.nio.file.Files.readAllBytes(target.toPath());
        for(int kind : new int[]{1,3}) for(int bits : (kind==1 ? new int[]{8,16,24,32} : new int[]{32})) {
            int width=bits/8;
            java.nio.ByteBuffer b=java.nio.ByteBuffer.allocate(44+width*2).order(java.nio.ByteOrder.LITTLE_ENDIAN);
            b.put("RIFF".getBytes("US-ASCII")).putInt(36+width*2).put("WAVEfmt ".getBytes("US-ASCII"));
            b.putInt(16).putShort((short)kind).putShort((short)1).putInt(44100).putInt(44100*width).putShort((short)width).putShort((short)bits);
            b.put("data".getBytes("US-ASCII")).putInt(width*2);
            if(kind==3) b.putFloat(0.5f).putFloat(-0.5f);
            else if(bits==8) b.put((byte)192).put((byte)64);
            else if(bits==16) b.putShort((short)16384).putShort((short)-16384);
            else if(bits==32) b.putInt(1073741824).putInt(-1073741824);
            else b.put(new byte[]{0,0,64,0,0,(byte)192});
            List<Short> samples=new ArrayList<>();
            WavReader.decode(new ByteArrayInputStream(b.array()),pcm->{ for(short v:pcm) samples.add(v); },()->false,percent->{});
            check(samples.size()==4); check(Math.abs(samples.get(0)-16384)<=1); check(Math.abs(samples.get(2)+16384)<=1);
        }
        try { WavReader.decode(new ByteArrayInputStream(Arrays.copyOf(wave,wave.length-8)),pcm->{},()->false,pct->{}); throw new AssertionError(); } catch(EOFException expected) {}
        try { WavReader.decode(new ByteArrayInputStream(wave),pcm->{},()->true,pct->{}); throw new AssertionError(); } catch(java.util.concurrent.CancellationException expected) {}
        System.out.println("Audio normalization: chunk continuity, rates, channels, WAV merge passed");
    }
}
