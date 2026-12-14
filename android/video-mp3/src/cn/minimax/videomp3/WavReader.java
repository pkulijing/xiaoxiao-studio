package cn.minimax.videomp3;

import java.io.*;
import java.nio.*;
import java.util.Arrays;
import java.util.concurrent.CancellationException;
import java.util.function.BooleanSupplier;
import java.util.function.IntConsumer;

/** RIFF/WAVE PCM reader: does not rely on a device MediaExtractor or raw decoder. */
public final class WavReader {
    private static void cancelled(BooleanSupplier cancel) { if(cancel.getAsBoolean()) throw new CancellationException(); }
    private static byte[] read(InputStream in,int count) throws IOException {
        byte[] data=new byte[count]; int offset=0;
        while(offset<count) { int size=in.read(data,offset,count-offset); if(size<0) throw new EOFException("WAV 文件不完整。"); offset+=size; }
        return data;
    }
    private static long unsigned(byte[] data,int offset) { return ByteBuffer.wrap(data,offset,4).order(ByteOrder.LITTLE_ENDIAN).getInt() & 0xffffffffL; }
    private static String tag(byte[] data,int offset) { return new String(data,offset,4,java.nio.charset.StandardCharsets.US_ASCII); }
    public static boolean isWave(byte[] header) { return header.length==12 && tag(header,0).equals("RIFF") && tag(header,8).equals("WAVE"); }
    public static void decode(InputStream in, AudioPipeline.Sink sink, BooleanSupplier cancel, IntConsumer progress) throws IOException {
        byte[] header=read(in,12);
        if(!isWave(header)) throw new IOException("不是 RIFF WAV 文件。");
        long remaining=unsigned(header,4)-4;
        int channels=0,rate=0,bits=0,kind=0,block=0;
        while(remaining>=8) {
            cancelled(cancel); byte[] chunk=read(in,8); long size=unsigned(chunk,4); remaining-=8;
            if(size>remaining) throw new IOException("WAV 数据块长度无效。");
            String name=tag(chunk,0);
            if(name.equals("fmt ")) {
                if(size<16 || size>65536) throw new IOException("WAV 格式块无效。");
                byte[] fmt=read(in,(int)size); ByteBuffer b=ByteBuffer.wrap(fmt).order(ByteOrder.LITTLE_ENDIAN);
                kind=b.getShort() & 65535; channels=b.getShort() & 65535; rate=b.getInt(); b.getInt(); block=b.getShort() & 65535; bits=b.getShort() & 65535;
                if(kind==65534) {
                    if(size<40 || (b.getShort() & 65535)<22) throw new IOException("WAV 扩展格式无效。");
                    int valid=b.getShort() & 65535; b.getInt();
                    byte[] guid=new byte[16]; b.get(guid);
                    byte[] suffix={0,0,0,0,16,0,(byte)128,0,0,(byte)170,0,56,(byte)155,113};
                    if(!Arrays.equals(Arrays.copyOfRange(guid,2,16),suffix) || (valid!=0 && valid!=bits)) throw new IOException("暂不支持此 WAV 扩展格式。");
                    kind=(guid[0]&255)|((guid[1]&255)<<8);
                }
                if((kind!=1 && kind!=3) || (kind==3 && bits!=32) || (kind==1 && bits!=8 && bits!=16 && bits!=24 && bits!=32)
                        || (channels!=1 && channels!=2) || block!=channels*(bits/8) || rate<8000 || rate>192000)
                    throw new IOException("支持 8–192 kHz 单/双声道 PCM WAV（8/16/24/32 位或 float32）。");
            } else if(name.equals("data")) {
                if(channels==0 || size==0 || size%block!=0) throw new IOException("WAV 音频为空或数据不完整。");
                AudioPipeline.Normalizer normalizer=new AudioPipeline.Normalizer(rate,channels,sink);
                long consumed=0; int lastPercent=-1;
                while(consumed<size) {
                    cancelled(cancel); int count=(int)Math.min(size-consumed,(65536/block)*block);
                    ByteBuffer pcm=ByteBuffer.wrap(read(in,count)).order(ByteOrder.LITTLE_ENDIAN);
                    short[] samples=new short[count/(bits/8)];
                    for(int i=0;i<samples.length;i++) {
                        if(kind==3) samples[i]=(short)Math.round(Math.max(-1f,Math.min(1f,pcm.getFloat()))*32767);
                        else if(bits==8) samples[i]=(short)(((pcm.get() & 255)-128)<<8);
                        else if(bits==16) samples[i]=pcm.getShort();
                        else if(bits==32) samples[i]=(short)(pcm.getInt()>>16);
                        else { pcm.get(); int low=pcm.get() & 255; samples[i]=(short)(low | pcm.get()<<8); }
                    }
                    normalizer.write(samples); consumed+=count;
                    int percent=(int)(consumed*99/size);
                    if(percent!=lastPercent) { lastPercent=percent; progress.accept(percent); }
                }
                cancelled(cancel); normalizer.finish(); return;
            } else {
                long skipped=0; byte[] buffer=new byte[8192];
                while(skipped<size) { cancelled(cancel); int n=in.read(buffer,0,(int)Math.min(buffer.length,size-skipped)); if(n<0) throw new EOFException("WAV 文件不完整。"); skipped+=n; }
            }
            if((size&1)!=0) { read(in,1); size++; }
            remaining-=size;
        }
        throw new IOException("WAV 没有音频数据块。");
    }
}
