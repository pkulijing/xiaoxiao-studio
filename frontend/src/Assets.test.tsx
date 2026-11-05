import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { type Asset, Assets } from "./Assets";

const asset: Asset = {
  id: "original",
  name: "原图.png",
  width: 640,
  height: 480,
  deleted: false,
  media_type: "image/png",
  source: "output",
  available: true,
  job_ids: ["job-1"],
  can_delete: false,
  delete_reason: "生成结果请通过任务清理",
};
const page = (assets = [asset], total = assets.length) => ({
  assets,
  total,
  page: 1,
  page_size: 24,
});
afterEach(() => vi.restoreAllMocks());
it("图片选择仅查询图片并通过带 CSRF 的复用返回独立副本", async () => {
  const copy = { ...asset, id: "copy" };
  const api = vi
    .spyOn(globalThis, "fetch")
    .mockImplementation(async (url) =>
      Response.json(String(url).endsWith("/reuse") ? copy : page()),
    );
  const onSelect = vi.fn();
  const onChanged = vi.fn();
  render(<Assets csrf="csrf" onSelect={onSelect} onClose={vi.fn()} onChanged={onChanged} />);
  expect(screen.getByRole("dialog", { name: "选择历史图片" })).toHaveAttribute(
    "aria-modal",
    "true",
  );
  await userEvent.click(await screen.findByRole("button", { name: "选择 原图.png" }));
  await waitFor(() => expect(onSelect).toHaveBeenCalledWith(copy));
  expect(onChanged).toHaveBeenCalledWith();
  expect(String(api.mock.calls[0][0])).toContain("media_type=image");
  const reuse = api.mock.calls.find(([url]) => String(url).endsWith("/reuse"));
  expect(reuse?.[1]?.method).toBe("POST");
  expect(new Headers(reuse?.[1]?.headers).get("X-CSRF-Token")).toBe("csrf");
});
it("复用失败不改变选择，缺失图片不可选择，Escape 关闭并归还焦点", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (url) =>
    String(url).endsWith("/reuse")
      ? Response.json({ detail: "文件已清理" }, { status: 409 })
      : Response.json(
          page([asset, { ...asset, id: "missing", name: "缺失.png", available: false }]),
        ),
  );
  const onSelect = vi.fn();
  const onClose = vi.fn();
  const opener = document.createElement("button");
  document.body.append(opener);
  opener.focus();
  const view = render(<Assets csrf="csrf" onSelect={onSelect} onClose={onClose} />);
  expect(await screen.findByRole("button", { name: "选择 缺失.png" })).toBeDisabled();
  await userEvent.click(screen.getByRole("button", { name: "选择 原图.png" }));
  await screen.findByText("文件已清理");
  expect(onSelect).not.toHaveBeenCalled();
  fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
  expect(onClose).toHaveBeenCalledOnce();
  view.unmount();
  expect(opener).toHaveFocus();
  opener.remove();
});
it("分页按需查询，切换来源回首页且不被旧响应覆盖", async () => {
  let resolveOld: ((response: Response) => void) | undefined;
  const api = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    if (String(url).includes("page=2"))
      return new Promise<Response>((resolve) => {
        resolveOld = resolve;
      });
    return Response.json(page(String(url).includes("source=input") ? [] : [asset], 25));
  });
  render(<Assets csrf="csrf" />);
  await screen.findByText("原图.png");
  await userEvent.click(screen.getByRole("button", { name: "下一页" }));
  await userEvent.selectOptions(screen.getByLabelText("资产来源"), "input");
  await screen.findByText("没有符合条件的资产");
  resolveOld?.(Response.json({ ...page([asset], 25), page: 2 }));
  await waitFor(() => expect(screen.queryByText("原图.png")).not.toBeInTheDocument());
  expect(String(api.mock.calls.at(-1)?.[0])).toContain("page=1");
});
it("未引用上传确认后可清理，关联生成资产引导任务级清理", async () => {
  const unused = {
    ...asset,
    id: "unused",
    name: "未用.png",
    source: "input" as const,
    job_ids: [],
    can_delete: true,
    delete_reason: null,
  };
  const api = vi
    .spyOn(globalThis, "fetch")
    .mockImplementation(async () => Response.json(page([asset, unused])));
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
  const onOpenJob = vi.fn();
  const onChanged = vi.fn();
  render(<Assets csrf="csrf" onOpenJob={onOpenJob} onChanged={onChanged} />);
  await userEvent.click(await screen.findByRole("button", { name: "清理 未用.png" }));
  expect(confirm).toHaveBeenCalledWith(expect.stringContaining("未用.png"));
  await waitFor(() =>
    expect(api.mock.calls.some(([url]) => url === "/api/files/unused/delete")).toBe(true),
  );
  await userEvent.click(screen.getByRole("button", { name: "查看任务 job-1" }));
  expect(onChanged).toHaveBeenCalledWith("unused");
  expect(onOpenJob).toHaveBeenCalledWith("job-1");
  expect(screen.getByText(/可能同时清理任务的输入、输出和临时文件/)).toBeInTheDocument();
});
it("加载失败可重试，视频只在资产库展示且不自动播放", async () => {
  const api = vi
    .spyOn(globalThis, "fetch")
    .mockResolvedValueOnce(Response.json({ detail: "暂时不可用" }, { status: 503 }))
    .mockImplementation(async () =>
      Response.json(
        page([{ ...asset, id: "video", name: "片段.mp4", media_type: "video/mp4", duration: 6 }]),
      ),
    );
  render(<Assets csrf="csrf" />);
  await screen.findByText("暂时不可用");
  await userEvent.click(screen.getByRole("button", { name: "重试" }));
  const video = await screen.findByLabelText("片段.mp4");
  expect(video).toHaveAttribute("controls");
  expect(video).not.toHaveAttribute("autoplay");
  expect(screen.getByText(/6 秒/)).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "下载" })).toHaveAttribute(
    "href",
    "/api/files/video?download=true",
  );
  expect(api).toHaveBeenCalledTimes(2);
});
it("弹层 Tab 焦点保持内部，关闭后不会回填迟到的复用响应", async () => {
  let complete: ((response: Response) => void) | undefined;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (url) =>
    String(url).endsWith("/reuse")
      ? new Promise<Response>((resolve) => {
          complete = resolve;
        })
      : Response.json(page()),
  );
  const onSelect = vi.fn();
  const view = render(<Assets csrf="csrf" onSelect={onSelect} onClose={vi.fn()} />);
  const choose = await screen.findByRole("button", { name: "选择 原图.png" });
  const close = screen.getByRole("button", { name: "关闭" });
  close.focus();
  fireEvent.keyDown(close, { key: "Tab", shiftKey: true });
  expect(screen.getByRole("button", { name: "上一页" })).not.toHaveFocus();
  expect(choose).toHaveFocus();
  await userEvent.click(choose);
  view.unmount();
  complete?.(Response.json({ ...asset, id: "late-copy" }));
  await Promise.resolve();
  expect(onSelect).not.toHaveBeenCalled();
});
