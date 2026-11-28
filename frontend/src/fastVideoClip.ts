import {
  ALL_FORMATS,
  BlobSource,
  BufferTarget,
  Conversion,
  Input,
  Mp4OutputFormat,
  Output,
} from "mediabunny";

import { MAX_VIDEO_BYTES, videoRangeError } from "./videoClipRange";

/** Conversion streams decoded frames rather than retaining the selected video's frames in memory. */
export async function convertVideoClip(
  file: File,
  start: number,
  end: number,
  onProgress?: (fraction: number) => void,
): Promise<ArrayBuffer> {
  const input = new Input({ source: new BlobSource(file), formats: ALL_FORMATS });
  let conversion: Conversion | undefined;
  try {
    const video = await input.getPrimaryVideoTrack();
    if (!video) throw new Error("没有可用的视频轨道。");
    const audio = await input.getPrimaryAudioTrack();
    const duration = await input.computeDuration([video]);
    const hint = videoRangeError(start, end, duration);
    if (hint) throw new Error(hint);
    const target = new BufferTarget();
    const output = new Output({ format: new Mp4OutputFormat(), target });
    // Reserve room for the MP4 container and encoder bitrate variability without changing resolution.
    const budget = (MAX_VIDEO_BYTES * 8 * 0.8) / (end - start);
    const audioBitrate = Math.min(128_000, Math.max(8_000, budget * 0.08));
    conversion = await Conversion.init({
      input,
      output,
      tracks: "primary",
      trim: { start, end },
      copy: false,
      video: {
        codec: "avc",
        bitrate: Math.max(1_000, Math.min(4_000_000, budget - audioBitrate)),
        forceTranscode: true,
      },
      audio: { codec: "aac", bitrate: audioBitrate, forceTranscode: true },
      showWarnings: false,
    });
    if (
      !conversion.isValid ||
      !conversion.utilizedTracks.includes(video) ||
      (audio && !conversion.utilizedTracks.includes(audio)) ||
      conversion.discardedTracks.some(({ track }) => track === video || track === audio)
    ) {
      throw new Error("浏览器无法完整保留视频和原音轨，请改用服务器截取。");
    }
    conversion.onProgress = (fraction) => onProgress?.(Math.max(0, Math.min(1, fraction)));
    await conversion.execute();
    if (!target.buffer?.byteLength || target.buffer.byteLength > MAX_VIDEO_BYTES)
      throw new Error("裁剪结果为空或超过 200 MiB，请缩短选段或改用服务器截取。");
    return target.buffer;
  } finally {
    try {
      await conversion?.cancel();
    } finally {
      input.dispose();
    }
  }
}
