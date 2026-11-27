import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { LongVideoComposer } from "./LongVideoComposer";

beforeEach(() => localStorage.clear());
afterEach(() => vi.unstubAllGlobals());

it("creates a two-minute plan from five-second segments", async () => {
  const submit = vi.fn().mockResolvedValue(undefined);
  render(
    <LongVideoComposer
      disabled={false}
      image={{ id: "picture", name: "image.png", width: 512, height: 512, deleted: false }}
      imageInput={<span>首帧输入</span>}
      onSubmit={submit}
    />,
  );
  fireEvent.change(screen.getByLabelText("共用动作描述"), {
    target: { value: "The woman looks at the camera." },
  });
  fireEvent.change(screen.getByLabelText("目标时长"), { target: { value: "120" } });
  fireEvent.click(screen.getByRole("button", { name: "生成分段长视频" }));
  expect(submit).toHaveBeenCalledOnce();
  const value = submit.mock.calls[0][0];
  expect(value.workflow).toBe("long_video");
  expect(value.segments).toHaveLength(24);
  expect(value.segments[23].seconds).toBe(5);
  expect(value.target_id).toBe("picture");
});

it("requires all shot descriptions when an explicit storyboard is provided", () => {
  render(
    <LongVideoComposer
      disabled={false}
      image={{ id: "picture", name: "image.png", width: 512, height: 512, deleted: false }}
      imageInput={null}
      onSubmit={vi.fn()}
    />,
  );
  fireEvent.change(screen.getByLabelText("逐段分镜描述"), { target: { value: "Only one shot" } });
  expect(screen.getByRole("button", { name: "生成分段长视频" })).toBeDisabled();
});

it("长视频选择 Sulphur 后提交10秒分段并保存模型草稿", async () => {
  vi.stubGlobal(
    "fetch",
    vi
      .fn()
      .mockResolvedValue(Response.json({ models: [{ id: "sulphur3_int8", available: true }] })),
  );
  const submit = vi.fn().mockResolvedValue(undefined);
  render(
    <LongVideoComposer
      disabled={false}
      image={{ id: "picture", name: "image.png", width: 512, height: 512, deleted: false }}
      imageInput={null}
      onSubmit={submit}
    />,
  );
  fireEvent.change(screen.getByLabelText("共用动作描述"), { target: { value: "turn" } });
  fireEvent.change(screen.getByLabelText("目标时长"), { target: { value: "30" } });
  fireEvent.change(screen.getByLabelText("单段时长"), { target: { value: "10" } });
  fireEvent.change(screen.getByLabelText("视频模型"), { target: { value: "sulphur3_int8" } });
  const { waitFor } = await import("@testing-library/react");
  await waitFor(() => expect(screen.getByRole("button", { name: "生成分段长视频" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "生成分段长视频" }));
  expect(submit.mock.calls[0][0]).toMatchObject({
    video_model: "sulphur3_int8",
    segments: [
      { prompt: "turn", seconds: 10 },
      { prompt: "turn", seconds: 10 },
      { prompt: "turn", seconds: 10 },
    ],
  });
  expect(JSON.parse(localStorage.getItem("long-video-draft") ?? "{}").video_model).toBe(
    "sulphur3_int8",
  );
  vi.unstubAllGlobals();
});

it("复用长视频历史保留模型、种子和每段时长", async () => {
  vi.stubGlobal(
    "fetch",
    vi
      .fn()
      .mockResolvedValue(Response.json({ models: [{ id: "sulphur3_int8", available: true }] })),
  );
  const submit = vi.fn().mockResolvedValue(undefined);
  const job = {
    id: "history",
    workflow: "long_video",
    video_model: "sulphur3_int8",
    seed: 42,
    prompt: "old",
    continuity: "reference",
    segments: [
      { prompt: "first", seconds: 5 },
      { prompt: "second", seconds: 10 },
    ],
  } as unknown as import("./api").Job;
  render(
    <LongVideoComposer
      initialJob={job}
      disabled={false}
      image={{ id: "picture", name: "image.png", width: 512, height: 512, deleted: false }}
      imageInput={null}
      onSubmit={submit}
    />,
  );
  expect(screen.getByLabelText("视频模型")).toHaveValue("sulphur3_int8");
  const { waitFor } = await import("@testing-library/react");
  await waitFor(() => expect(screen.getByRole("button", { name: "生成分段长视频" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "生成分段长视频" }));
  expect(submit.mock.calls[0][0]).toMatchObject({
    video_model: "sulphur3_int8",
    seed: 42,
    continuity: "reference",
    segments: [
      { prompt: "first", seconds: 5 },
      { prompt: "second", seconds: 10 },
    ],
  });
});

it("复用混合时长后改为统一分段，拒绝非整数段数", async () => {
  const job = {
    id: "history",
    workflow: "long_video",
    seed: 42,
    prompt: "first",
    segments: [
      { prompt: "first", seconds: 10 },
      { prompt: "second", seconds: 5 },
    ],
  } as unknown as import("./api").Job;
  render(
    <LongVideoComposer
      initialJob={job}
      disabled={false}
      image={{ id: "picture", name: "image.png", width: 512, height: 512, deleted: false }}
      imageInput={null}
      onSubmit={vi.fn()}
    />,
  );
  fireEvent.change(screen.getByLabelText("单段时长"), { target: { value: "10" } });
  fireEvent.change(screen.getByLabelText("逐段分镜描述"), { target: { value: "" } });
  expect(screen.getByRole("button", { name: "生成分段长视频" })).toBeDisabled();
});

it.each([
  ["woman waves\ncamera stays still", "woman waves\ncamera stays still"],
  ["woman waves\ncamera stays still", "woman turns\nno cuts"],
])("历史复用保留段内换行且不会多拆分镜：%s", async (first, second) => {
  const submit = vi.fn().mockResolvedValue(undefined);
  const job = {
    id: "multiline",
    workflow: "long_video",
    seed: 42,
    prompt: `${first}\n${second}`,
    segments: [
      { prompt: first, seconds: 5 },
      { prompt: second, seconds: 5 },
    ],
  } as unknown as import("./api").Job;
  render(
    <LongVideoComposer
      initialJob={job}
      disabled={false}
      image={{ id: "picture", name: "image.png", width: 512, height: 512, deleted: false }}
      imageInput={null}
      onSubmit={submit}
    />,
  );
  expect(screen.getByRole("button", { name: "生成分段长视频" })).toBeEnabled();
  fireEvent.click(screen.getByRole("button", { name: "生成分段长视频" }));
  expect(submit.mock.calls[0][0].segments).toEqual([
    { prompt: first, seconds: 5 },
    { prompt: second, seconds: 5 },
  ]);
  fireEvent.change(screen.getByLabelText("第 1 段描述"), { target: { value: "" } });
  expect(screen.getByRole("button", { name: "生成分段长视频" })).toBeDisabled();
});
