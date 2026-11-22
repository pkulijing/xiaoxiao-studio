import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { MobileTools } from "./MobileTools";

it("离线工具页提供 APK、完整源码和本地转换操作步骤", () => {
  render(<MobileTools />);
  expect(screen.getByRole("heading", { name: "把视频，变成随身听。" })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: /下载 Android APK/ })).toHaveAttribute(
    "href",
    "/tools/video-mp3/video-mp3.apk",
  );
  expect(screen.getByRole("link", { name: "完整源码与许可" })).toHaveAttribute(
    "href",
    "/tools/video-mp3/video-mp3-source.zip",
  );
  expect(screen.getByText(/保存 MP3 到手机/)).toBeInTheDocument();
  expect(screen.getByText(/背景音乐和其他声音也会保留/)).toBeInTheDocument();
});
