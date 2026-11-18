import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { PromptOptimizer } from "./PromptOptimizer";

afterEach(() => vi.unstubAllGlobals());

it("rejects candidate edits beyond the field limit or changing storyboard count", async () => {
  mockApi();
  const change = vi.fn();
  const view = render(
    <PromptOptimizer
      id="music"
      label="音乐风格"
      value="轻快钢琴"
      task="music"
      model="ace_step"
      onChange={change}
    />,
  );
  await userEvent.click(screen.getByRole("button", { name: "优化音乐风格 Prompt" }));
  const preview = await screen.findByLabelText("音乐风格优化候选");
  fireEvent.change(preview, { target: { value: "字".repeat(2001) } });
  expect(screen.getByRole("button", { name: "采用" })).toBeDisabled();
  view.unmount();
  mockApi({ text: "挥手。\n点头。" });
  render(
    <PromptOptimizer
      id="story"
      label="分镜"
      value={"挥手\n点头"}
      task="storyboard"
      model="h3"
      onChange={change}
      parameters={{ segment_count: 2 }}
    />,
  );
  await userEvent.click(screen.getByRole("button", { name: "优化分镜 Prompt" }));
  const storyboard = await screen.findByLabelText("分镜优化候选");
  fireEvent.change(storyboard, { target: { value: "仅有一段" } });
  expect(screen.getByRole("button", { name: "采用" })).toBeDisabled();
  expect(change).not.toHaveBeenCalled();
});

function mockApi(result: unknown = { text: "优化后的狐狸" }) {
  const fetcher = vi.fn(async (url: string, _options?: RequestInit) => ({
    ok: true,
    json: async () =>
      url.endsWith("capabilities") ? { available: true, vision_available: true } : result,
  }));
  vi.stubGlobal("fetch", fetcher);
  return fetcher;
}

function Harness({ model = "moss", contextKey = "" }: { model?: string; contextKey?: string }) {
  const [text, setText] = useState("狐狸");
  return (
    <>
      <label htmlFor="source">原文</label>
      <textarea id="source" value={text} onChange={(event) => setText(event.target.value)} />
      <PromptOptimizer
        id="source"
        label="画面描述"
        value={text}
        onChange={setText}
        task="image"
        model={model}
        csrf="fixture-csrf"
        contextKey={contextKey}
      />
    </>
  );
}

it("previews editable candidate, applies it only on request, and restores the original", async () => {
  const fetcher = mockApi();
  render(<Harness />);
  await userEvent.click(screen.getByRole("button", { name: "优化画面描述 Prompt" }));
  const preview = await screen.findByLabelText("画面描述优化候选");
  expect(screen.getByLabelText("原文")).toHaveValue("狐狸");
  await userEvent.clear(preview);
  await userEvent.type(preview, "我编辑的候选");
  await userEvent.click(screen.getByRole("button", { name: "采用" }));
  expect(screen.getByLabelText("原文")).toHaveValue("我编辑的候选");
  await userEvent.click(screen.getByRole("button", { name: "恢复原文" }));
  expect(screen.getByLabelText("原文")).toHaveValue("狐狸");
  expect(JSON.parse(String(fetcher.mock.calls[1][1]?.body))).toMatchObject({
    task: "image",
    model: "moss",
    mode: "preserve",
    text: "狐狸",
  });
});

it("uses creative mode explicitly and never submits an empty source", async () => {
  const fetcher = mockApi();
  render(<Harness />);
  await userEvent.selectOptions(screen.getByLabelText("画面描述优化方式"), "creative");
  await userEvent.click(screen.getByRole("button", { name: "优化画面描述 Prompt" }));
  await screen.findByLabelText("画面描述优化候选");
  expect(JSON.parse(String(fetcher.mock.calls[1][1]?.body)).mode).toBe("creative");
  fireEvent.change(screen.getByLabelText("原文"), { target: { value: " " } });
  expect(screen.getByRole("button", { name: "优化画面描述 Prompt" })).toBeDisabled();
});

it("does not adopt a candidate after source, model, or context changes", async () => {
  mockApi();
  const view = render(<Harness />);
  await userEvent.click(screen.getByRole("button", { name: "优化画面描述 Prompt" }));
  await screen.findByLabelText("画面描述优化候选");
  view.rerender(<Harness model="h3_image" />);
  expect(screen.getByRole("button", { name: "采用" })).toBeDisabled();
  view.rerender(<Harness contextKey="new-reference" />);
  expect(screen.getByRole("button", { name: "采用" })).toBeDisabled();
  fireEvent.change(screen.getByLabelText("原文"), { target: { value: "新文字" } });
  expect(screen.getByRole("button", { name: "采用" })).toBeDisabled();
});

it("ignores late responses after cancellation and unmounts", async () => {
  let resolve: (value: unknown) => void = () => {};
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      if (url.endsWith("capabilities"))
        return { ok: true, json: async () => ({ available: true, vision_available: true }) };
      return new Promise((done) => {
        resolve = done;
      });
    }),
  );
  const view = render(<Harness />);
  await userEvent.click(screen.getByRole("button", { name: "优化画面描述 Prompt" }));
  await userEvent.click(screen.getByRole("button", { name: "取消优化" }));
  await act(async () => resolve({ ok: true, json: async () => ({ text: "晚到的结果" }) }));
  expect(screen.queryByLabelText("画面描述优化候选")).not.toBeInTheDocument();
  view.unmount();
});

it("keeps the source when vision is missing or request fails", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => ({
      ok: true,
      json: async () => ({ available: true, vision_available: false }),
    })),
  );
  render(
    <PromptOptimizer
      id="edit"
      label="编辑指令"
      value="换红衣"
      onChange={vi.fn()}
      task="edit"
      model="qwen"
      images={[{ id: "picture", name: "主图", width: 32, height: 32, deleted: false }]}
    />,
  );
  await userEvent.click(screen.getByRole("checkbox", { name: "结合图片优化" }));
  await userEvent.click(screen.getByRole("button", { name: "优化编辑指令 Prompt" }));
  await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("视觉"));
  expect(screen.queryByRole("button", { name: "采用" })).not.toBeInTheDocument();
});

it("does not restore over later manual edits", async () => {
  mockApi();
  render(<Harness />);
  await userEvent.click(screen.getByRole("button", { name: "优化画面描述 Prompt" }));
  await screen.findByLabelText("画面描述优化候选");
  await userEvent.click(screen.getByRole("button", { name: "采用" }));
  fireEvent.change(screen.getByLabelText("原文"), { target: { value: "稍后手动写的文字" } });
  expect(screen.getByRole("button", { name: "恢复原文" })).toBeDisabled();
});

it("omits images by default, opts in explicitly, and invalidates candidates when toggled", async () => {
  const fetcher = mockApi();
  render(
    <PromptOptimizer
      id="edit"
      label="编辑指令"
      value="换红衣"
      onChange={vi.fn()}
      task="edit"
      model="qwen"
      images={[{ id: "picture", name: "主图", width: 32, height: 32, deleted: false }]}
    />,
  );
  const toggle = screen.getByRole("checkbox", { name: "结合图片优化" });
  expect(toggle).not.toBeChecked();
  await userEvent.click(screen.getByRole("button", { name: "优化编辑指令 Prompt" }));
  await screen.findByLabelText("编辑指令优化候选");
  expect(JSON.parse(String(fetcher.mock.calls[1][1]?.body)).image_ids).toEqual([]);
  await userEvent.click(toggle);
  expect(screen.getByRole("button", { name: "采用" })).toBeDisabled();
  await userEvent.click(screen.getByRole("button", { name: "优化编辑指令 Prompt" }));
  await screen.findByLabelText("编辑指令优化候选");
  expect(JSON.parse(String(fetcher.mock.calls[3][1]?.body)).image_ids).toEqual(["picture"]);
});

it("allows text-only optimization with deleted images and no vision capability", async () => {
  const fetcher = vi.fn(async (url: string, _options?: RequestInit) => ({
    ok: true,
    json: async () =>
      url.endsWith("capabilities")
        ? { available: true, vision_available: false }
        : { text: "只换红衣" },
  }));
  vi.stubGlobal("fetch", fetcher);
  render(
    <PromptOptimizer
      id="edit"
      label="编辑指令"
      value="换红衣"
      onChange={vi.fn()}
      task="edit"
      model="qwen"
      images={[{ id: "old", name: "已删除", width: 32, height: 32, deleted: true }]}
    />,
  );
  await userEvent.click(screen.getByRole("button", { name: "优化编辑指令 Prompt" }));
  await screen.findByLabelText("编辑指令优化候选");
  expect(JSON.parse(String(fetcher.mock.calls[1][1]?.body)).image_ids).toEqual([]);
});
