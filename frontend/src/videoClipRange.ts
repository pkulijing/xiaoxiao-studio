export const MAX_VIDEO_BYTES = 200 * 1024 * 1024;
export const MIN_VIDEO_SECONDS = 1 / 24;
export function videoRangeError(start: number, end: number, duration: number | null): string {
  if (duration === null || !Number.isFinite(duration) || duration <= 0)
    return "正在读取视频时长，请稍候。";
  if (
    !Number.isFinite(start) ||
    !Number.isFinite(end) ||
    start < 0 ||
    end - start < MIN_VIDEO_SECONDS - 1e-9
  )
    return "开始时间须不小于 0，选段至少保留一帧（1/24 秒）。";
  if (end > duration + 1e-6) return "结束时间不能超过视频时长。";
  return "";
}
