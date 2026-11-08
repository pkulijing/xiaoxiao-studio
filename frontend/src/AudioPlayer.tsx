import { useEffect, useRef } from "react";

const players = new Set<HTMLAudioElement>();
export function pauseAudioPlayers() {
  for (const player of players) player.pause();
}
export function AudioPlayer({ id, label }: { id: string; label: string }) {
  const ref = useRef<HTMLAudioElement>(null);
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
      src={`/api/files/${encodeURIComponent(id)}`}
      controls
      preload="none"
      aria-label={label}
      onPlay={() => {
        for (const player of players) if (player !== ref.current) player.pause();
      }}
    />
  );
}
