import { act, cleanup, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import type { Job } from "./api";
import { JobProgress } from "./JobProgress";

const progress: NonNullable<Job["progress"]> = {
  phase: "sampling",
  value: 13,
  max: 20,
  connection: "connected",
  updated_at: "2026-01-01T00:01:00Z",
};
const job: Job = {
  id: "test",
  workflow: "i2v",
  status: "running",
  created_at: "2026-01-01T00:00:00Z",
  prompt: "",
  seed: 42,
  error: null,
  inputs: [],
  outputs: [],
  progress,
};

it("语音通话显示会话状态，不显示ComfyUI进度", () => {
  render(<JobProgress job={{ ...job, workflow: "voice_chat", chat_phase: "ready" }} />);
  expect(screen.getByText("通话进行中")).toBeInTheDocument();
  expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
  expect(screen.queryByText(/正在生成/)).not.toBeInTheDocument();
});

it("显示采样阶段百分比，解码后不再显示采样进度", () => {
  const { rerender } = render(<JobProgress job={job} now={Date.parse("2026-01-01T00:02:00Z")} />);
  expect(screen.getByText(/采样 13\/20 · 65%/)).toBeInTheDocument();
  expect(screen.getByRole("progressbar")).toHaveAttribute("value", "65");
  expect(screen.getByText(/已用 2分0秒/)).toBeInTheDocument();
  rerender(
    <JobProgress
      job={{ ...job, progress: { ...progress, phase: "decoding", value: null, max: null } }}
    />,
  );
  expect(screen.getByText("视频／图片解码")).toBeInTheDocument();
  expect(screen.queryByText(/65%/)).not.toBeInTheDocument();
  expect(screen.getByRole("progressbar")).not.toHaveAttribute("value");
});

it("断线保留最近计数并提示，完成任务隐藏进度", () => {
  const { rerender } = render(
    <JobProgress job={{ ...job, progress: { ...progress, connection: "reconnecting" } }} />,
  );
  expect(screen.getByText(/进度连接中断，正在重连/)).toBeInTheDocument();
  expect(screen.getByText(/最近更新/)).toBeInTheDocument();
  rerender(<JobProgress job={{ ...job, status: "completed" }} />);
  expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
});

it("旧任务无计数仍显示状态，采样满步不显示整个任务完成", () => {
  const { rerender } = render(<JobProgress job={{ ...job, progress: undefined }} />);
  expect(screen.getByText(/正在生成/)).toBeInTheDocument();
  rerender(<JobProgress job={{ ...job, progress: { ...progress, value: 20 } }} />);
  expect(screen.getByText(/采样 20\/20 · 100%/)).toBeInTheDocument();
  expect(screen.getByText(/仅表示当前阶段/)).toBeInTheDocument();
});

it("已用时间持续更新，卸载后清理计时器", () => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date("2026-01-01T00:02:00Z"));
  try {
    const { unmount } = render(<JobProgress job={job} />);
    expect(screen.getByText(/已用 2分0秒/)).toBeInTheDocument();
    act(() => vi.advanceTimersByTime(1000));
    expect(screen.getByText(/已用 2分1秒/)).toBeInTheDocument();
    unmount();
    expect(vi.getTimerCount()).toBe(0);
  } finally {
    cleanup();
    vi.useRealTimers();
  }
});

it("等待执行只显示队列与阻塞原因，不显示采样进度", () => {
  const { rerender } = render(
    <JobProgress
      job={{ ...job, status: "waiting", queue_position: 2, waiting_reason: "正在等待当前任务完成" }}
    />,
  );
  expect(screen.getByText("等待执行 · 队列第 2 位")).toBeInTheDocument();
  expect(screen.getByText("正在等待当前任务完成")).toBeInTheDocument();
  expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
  expect(screen.queryByText(/65%|采样|最近更新/)).not.toBeInTheDocument();
  rerender(<JobProgress job={{ ...job, status: "cancelled" }} />);
  expect(screen.queryByText(/等待执行|正在生成/)).not.toBeInTheDocument();
});
