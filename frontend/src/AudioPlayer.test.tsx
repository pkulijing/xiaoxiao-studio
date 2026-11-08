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
