import { useEffect, useRef } from "react";

const players = new Set<HTMLAudioElement>();
export function pauseAudioPlayers() {
  for (const player of players) player.pause();
}
export function AudioPlayer({
  id,
  label,
  releaseOnPause = false,
  src,
}: {
  id: string;
  label: string;
  releaseOnPause?: boolean;
  src?: string;
}) {
  const ref = useRef<HTMLAudioElement>(null);
  const resumeAt = useRef(0);
  useEffect(() => {
    const player = ref.current;
    if (!player) return;
    players.add(player);
    return () => {
      player.pause();
      players.delete(player);
    };
  }, []);
  return (
    // biome-ignore lint/a11y/useMediaCaption: 原录音没有转录轨道，台词与原始文件信息在播放器旁展示。
    <audio
      ref={ref}
      src={src ?? `/api/files/${encodeURIComponent(id)}`}
      controls
      preload="none"
      aria-label={label}
      onPause={() => {
        const player = ref.current;
        // 暂停的长WAV仍可能占用HTTP连接；密集对比只保留正在播放的流。
        if (releaseOnPause && player?.currentSrc) {
          resumeAt.current = player.currentTime;
          player.load();
        }
      }}
      onLoadedMetadata={() => {
        const player = ref.current;
        if (releaseOnPause && player && resumeAt.current > 0) {
          player.currentTime = resumeAt.current;
          resumeAt.current = 0;
        }
      }}
      onPlay={() => {
        for (const player of players) if (player !== ref.current) player.pause();
      }}
    />
  );
}
