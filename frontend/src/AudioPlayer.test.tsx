import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { AudioPlayer } from "./AudioPlayer";

it("对照音频互斥播放，卸载释放播放", () => {
  const pause = vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
  const { unmount } = render(
    <>
      <AudioPlayer id="source" label="原录音" />
      <AudioPlayer id="result" label="生成音频" />
    </>,
  );
  fireEvent.play(screen.getByLabelText("原录音"));
  expect(pause).toHaveBeenCalledTimes(1);
  unmount();
  expect(pause).toHaveBeenCalledTimes(3);
  pause.mockRestore();
});

it("密集试听暂停后释放媒体连接，再次载入保留位置", () => {
  const pause = vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
  const load = vi.spyOn(HTMLMediaElement.prototype, "load").mockImplementation(() => {});
  const view = render(<AudioPlayer id="stream" label="长音乐" releaseOnPause />);
  const player = screen.getByLabelText("长音乐") as HTMLAudioElement;
  Object.defineProperty(player, "currentSrc", { configurable: true, value: player.src });
  player.currentTime = 23;
  fireEvent.pause(player);
  expect(load).toHaveBeenCalledTimes(1);
  player.currentTime = 0;
  fireEvent.loadedMetadata(player);
  expect(player.currentTime).toBe(23);
  view.unmount();
  load.mockRestore();
  pause.mockRestore();
});
