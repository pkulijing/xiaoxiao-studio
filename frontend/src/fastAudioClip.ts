import { ALL_FORMATS, AudioSampleSink, BlobSource, Input } from "mediabunny";

/** 在 worker 中按时间范围解码，仅分配短选段的 PCM，不展开整个源文件。 */
export async function extractFastAudioClip(
  file: File,
  start: number,
  end: number,
  onProgress?: (seconds: number) => void,
): Promise<ArrayBuffer> {
  if (
    !Number.isFinite(start) ||
    !Number.isFinite(end) ||
    start < 0 ||
    end - start < 5 ||
    end - start > 30
  )
    throw new Error("本地选段须为 5–30 秒。");
  const input = new Input({ source: new BlobSource(file), formats: ALL_FORMATS });
  try {
    const track = await input.getPrimaryAudioTrack();
    if (!track || !(await track.canDecode()))
      throw new Error("浏览器无法快速解码此音轨，请尝试兼容提取。");
    if ((await track.computeDuration()) + 0.05 < end)
      throw new Error("所选位置超过音轨末尾，请缩短选段。");
    const rate = await track.getSampleRate();
    if (!Number.isInteger(rate) || rate <= 0 || rate > 192_000)
      throw new Error("音轨采样率不支持快速提取，请尝试兼容提取。");
    const frames = Math.round((end - start) * rate);
    const mono = new Float32Array(frames);
    let copied = 0;
    let coveredEnd = start;
    for await (const sample of new AudioSampleSink(track).samples(start, end)) {
      try {
        if (sample.sampleRate !== rate || sample.numberOfChannels < 1)
          throw new Error("音轨参数发生变化，请尝试兼容提取。");
        const offset = Math.round((sample.timestamp - start) * rate);
        const first = Math.max(0, -offset);
        const last = Math.min(sample.numberOfFrames, frames - offset);
        if (last <= first) continue;
        const channel = new Float32Array(sample.numberOfFrames);
        for (let c = 0; c < sample.numberOfChannels; c++) {
          sample.copyTo(channel, { format: "f32-planar", planeIndex: c });
          for (let i = first; i < last; i++)
            mono[offset + i] += channel[i] / sample.numberOfChannels;
        }
        copied += last - first;
        coveredEnd = Math.max(coveredEnd, sample.timestamp + last / rate);
        onProgress?.(Math.min(end - start, coveredEnd - start));
      } finally {
        sample.close();
      }
    }
    if (!copied || coveredEnd + 0.05 < end)
      throw new Error("未提取到完整音频选段，请尝试兼容提取或调整时间。");
    // PCM WAV 避免再次有损压缩；30 秒单声道 48kHz 约 2.9 MB。
    const wav = new ArrayBuffer(44 + frames * 2);
    const view = new DataView(wav);
    const tag = (offset: number, value: string) => {
      for (let i = 0; i < value.length; i++) view.setUint8(offset + i, value.charCodeAt(i));
    };
    tag(0, "RIFF");
    view.setUint32(4, wav.byteLength - 8, true);
    tag(8, "WAVEfmt ");
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);
    view.setUint16(22, 1, true);
    view.setUint32(24, rate, true);
    view.setUint32(28, rate * 2, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    tag(36, "data");
    view.setUint32(40, frames * 2, true);
    for (let i = 0; i < frames; i++) {
      const value = Math.max(-1, Math.min(1, mono[i]));
      view.setInt16(44 + i * 2, Math.round(value * (value < 0 ? 32768 : 32767)), true);
    }
    onProgress?.(end - start);
    return wav;
  } finally {
    input.dispose();
  }
}
