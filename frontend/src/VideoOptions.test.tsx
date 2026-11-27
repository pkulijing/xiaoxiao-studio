import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import type { VideoModel } from "./api";
import { VideoOptions } from "./VideoOptions";

afterEach(() => vi.unstubAllGlobals());

it("在两个已就绪Flash模型间切换后仍可生成", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(
      Response.json({
        models: [
          { id: "flash_int8", available: true },
          { id: "flash_q8", available: true },
        ],
      }),
    ),
  );
  function Harness() {
    const [model, setModel] = useState<VideoModel>("flash_int8");
    const [ready, setReady] = useState(false);
    return (
      <>
        <VideoOptions
          model={model}
          steps={6}
          onSteps={vi.fn()}
          onReady={setReady}
          onModel={(next) => {
            setModel(next);
            setReady(false);
          }}
        />
        <button type="button" disabled={!ready}>
          生成
        </button>
      </>
    );
  }
  render(<Harness />);
  await waitFor(() => expect(screen.getByRole("button", { name: "生成" })).toBeEnabled());
  await userEvent.selectOptions(screen.getByLabelText("视频模型"), "flash_q8");
  await waitFor(() => expect(screen.getByRole("button", { name: "生成" })).toBeEnabled());
});

it("展示Flash配置及就绪状态，允许切换8步", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(Response.json({ models: [{ id: "flash_int8", available: true }] })),
  );
  const onSteps = vi.fn();
  const onReady = vi.fn();
  render(
    <VideoOptions
      model="flash_int8"
      steps={6}
      onModel={vi.fn()}
      onSteps={onSteps}
      onReady={onReady}
    />,
  );
  expect(screen.getByLabelText("视频模型")).toHaveValue("flash_int8");
  await waitFor(() => expect(onReady).toHaveBeenLastCalledWith(true));
  await userEvent.selectOptions(screen.getByLabelText("Flash采样步数"), "8");
  expect(onSteps).toHaveBeenCalledWith(8);
});

it("缺少节点时显示原因并禁用生成，不把文件存在当可运行", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(
      Response.json({
        models: [{ id: "flash_q4", available: false, reason: "ComfyUI-GGUF 节点尚未加载" }],
      }),
    ),
  );
  const onReady = vi.fn();
  render(
    <VideoOptions
      model="flash_q4"
      steps={6}
      onModel={vi.fn()}
      onSteps={vi.fn()}
      onReady={onReady}
    />,
  );
  expect(await screen.findByText("ComfyUI-GGUF 节点尚未加载")).toBeInTheDocument();
  expect(onReady).toHaveBeenLastCalledWith(false);
});

it("Sulphur 使用普通20步配置，并等待后端就绪", async () => {
  vi.stubGlobal(
    "fetch",
    vi
      .fn()
      .mockResolvedValue(Response.json({ models: [{ id: "sulphur3_int8", available: true }] })),
  );
  const onReady = vi.fn();
  render(
    <VideoOptions
      model={"sulphur3_int8" as VideoModel}
      steps={6}
      onModel={vi.fn()}
      onSteps={vi.fn()}
      onReady={onReady}
    />,
  );
  expect(screen.getByLabelText("视频模型")).toHaveValue("sulphur3_int8");
  expect(screen.queryByLabelText("Flash采样步数")).not.toBeInTheDocument();
  await waitFor(() => expect(onReady).toHaveBeenLastCalledWith(true));
});
