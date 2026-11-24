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
it("默认只看我的资源，切换开发测试后可批量归类音频", async () => {
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
  const voice = {
    ...asset,
    id: "voice",
    name: "样例.wav",
    media_type: "audio/wav",
    can_delete: true,
  };
  const api = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    if (url === "/api/origins")
      return Response.json({ results: [{ id: "voice", status: "changed" }] });
    return Response.json(page(String(url).includes("origin=development") ? [voice as Asset] : []));
  });
  const view = render(<Assets csrf="csrf" />);
  expect(screen.getByLabelText("资源范围")).toHaveValue("user");
  await userEvent.selectOptions(screen.getByLabelText("资源范围"), "development");
  await userEvent.click(await screen.findByRole("checkbox", { name: "勾选 样例.wav" }));
  await userEvent.click(screen.getByRole("button", { name: "移到我的资源" }));
  await waitFor(() => expect(api.mock.calls.some(([url]) => url === "/api/origins")).toBe(true));
  const change = api.mock.calls.find(([url]) => url === "/api/origins");
  expect(JSON.parse(String(change?.[1]?.body))).toEqual({
    kind: "files",
    ids: ["voice"],
    origin: "user",
  });
  view.unmount();
});
it("图片选择仅查询图片并通过带 CSRF 的校验返回原图", async () => {
  const api = vi
    .spyOn(globalThis, "fetch")
    .mockImplementation(async (url) =>
      Response.json(String(url).endsWith("/reuse") ? asset : page()),
    );
  const onSelect = vi.fn();
  const onChanged = vi.fn();
  render(<Assets csrf="csrf" onSelect={onSelect} onClose={vi.fn()} onChanged={onChanged} />);
  expect(screen.getByRole("dialog", { name: "选择历史图片" })).toHaveAttribute(
    "aria-modal",
    "true",
  );
  await userEvent.click(await screen.findByRole("button", { name: "选择 原图.png" }));
  await waitFor(() => expect(onSelect).toHaveBeenCalledWith(asset));
  expect(onChanged).not.toHaveBeenCalled();
  expect(screen.getByText("直接使用原图，不创建副本。")).toBeInTheDocument();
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
    .mockImplementation(async (url) =>
      Response.json(
        url === "/api/assets/delete"
          ? { results: [{ id: "unused", deleted: true, error: null }] }
          : page([asset, unused]),
      ),
    );
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
  const onOpenJob = vi.fn();
  const onChanged = vi.fn();
  render(<Assets csrf="csrf" onOpenJob={onOpenJob} onChanged={onChanged} />);
  await userEvent.click(await screen.findByRole("button", { name: "清理 未用.png" }));
  expect(confirm).toHaveBeenCalledWith(expect.stringContaining("未用.png"));
  await waitFor(() =>
    expect(api.mock.calls.some(([url]) => url === "/api/assets/delete")).toBe(true),
  );
  await userEvent.click(screen.getByRole("button", { name: "查看任务 job-1" }));
  expect(onChanged).toHaveBeenCalledWith("unused");
  expect(onOpenJob).toHaveBeenCalledWith("job-1");
  expect(screen.getByText("生成结果请通过任务清理")).toBeInTheDocument();
});
it("加载失败可重试，视频只在资产库展示且不自动播放", async () => {
  let assetsFailed = false;
  const api = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    if (String(url).includes("/result-names"))
      return Response.json({
        total: 1,
        titled: 1,
        pending: 0,
        fallback: 0,
        without_prompt: 0,
        available: true,
      });
    if (!assetsFailed) {
      assetsFailed = true;
      return Response.json({ detail: "暂时不可用" }, { status: 503 });
    }
    return Response.json(
      page([{ ...asset, id: "video", name: "片段.mp4", media_type: "video/mp4", duration: 6 }]),
    );
  });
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
  expect(api.mock.calls.filter(([url]) => String(url).startsWith("/api/assets?"))).toHaveLength(2);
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
it("批量图片删除逐项处理并保留失败选择供重试", async () => {
  const second = { ...asset, id: "second", name: "失败.png", can_delete: true };
  const first = { ...asset, can_delete: true };
  let deleted = false;
  const api = vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    if (url === "/api/assets/delete") {
      deleted = true;
      return Response.json({
        results: [
          { id: "original", deleted: true, error: null },
          { id: "second", deleted: false, error: "仍被使用" },
        ],
      });
    }
    return Response.json(page(deleted ? [second] : [first, second]));
  });
  vi.spyOn(window, "confirm").mockReturnValue(true);
  const changed = vi.fn();
  render(<Assets csrf="csrf" onChanged={changed} />);
  await userEvent.click(await screen.findByRole("button", { name: "全选当前页图片" }));
  await userEvent.click(screen.getByRole("button", { name: "删除所选图片（2）" }));
  await screen.findByText(/仍被使用/);
  expect(changed).toHaveBeenCalledWith("original");
  expect(screen.getByRole("checkbox", { name: "勾选 失败.png" })).toBeChecked();
  expect(
    JSON.parse(String(api.mock.calls.find(([url]) => url === "/api/assets/delete")?.[1]?.body)),
  ).toEqual({ ids: ["original", "second"] });
});
it("图片删除逐项失败不清除图片，翻页和筛选清空选择且视频不参与图片删除", async () => {
  const image = { ...asset, can_delete: true };
  const video = { ...image, id: "video", name: "视频.mp4", media_type: "video/mp4" as const };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (url) =>
    Response.json(
      url === "/api/assets/delete"
        ? { results: [{ id: "original", deleted: false, error: "任务仍在使用" }] }
        : page([image, video], 25),
    ),
  );
  vi.spyOn(window, "confirm").mockReturnValue(true);
  const changed = vi.fn();
  render(<Assets csrf="csrf" onChanged={changed} />);
  await userEvent.click(await screen.findByRole("checkbox", { name: "勾选 原图.png" }));
  expect(screen.getByRole("checkbox", { name: "勾选 视频.mp4" })).not.toBeChecked();
  await userEvent.click(screen.getByRole("button", { name: "清理 原图.png" }));
  await screen.findByText("任务仍在使用");
  expect(changed).not.toHaveBeenCalled();
  expect(screen.getByRole("checkbox", { name: "勾选 原图.png" })).toBeChecked();
  await userEvent.click(screen.getByRole("button", { name: "下一页" }));
  await waitFor(() =>
    expect(screen.getByRole("checkbox", { name: "勾选 原图.png" })).not.toBeChecked(),
  );
  await userEvent.click(screen.getByRole("checkbox", { name: "勾选 原图.png" }));
  await userEvent.selectOptions(screen.getByLabelText("资产来源"), "input");
  await waitFor(() =>
    expect(screen.getByRole("checkbox", { name: "勾选 原图.png" })).not.toBeChecked(),
  );
});
it("同页外部刷新移除不可见图片选择并保留仍可见的选择", async () => {
  const first = { ...asset, can_delete: true };
  const second = { ...first, id: "second", name: "仍可见.png" };
  let changed = false;
  vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
    Response.json(page(changed ? [second] : [first, second])),
  );
  const view = render(<Assets csrf="csrf" revision={0} />);
  await userEvent.click(await screen.findByRole("button", { name: "全选当前页图片" }));
  changed = true;
  view.rerender(<Assets csrf="csrf" revision={1} />);
  await waitFor(() =>
    expect(screen.queryByRole("checkbox", { name: "勾选 原图.png" })).not.toBeInTheDocument(),
  );
  expect(await screen.findByRole("checkbox", { name: "勾选 仍可见.png" })).toBeChecked();
  expect(screen.getByRole("button", { name: "删除所选图片（1）" })).toBeEnabled();
});
it.each(["single", "batch"])("%s 删除成功即使资产页已卸载也通知父层", async (mode) => {
  let complete: (value: Response) => void = () => {};
  vi.spyOn(globalThis, "fetch").mockImplementation(async (url) =>
    url === "/api/assets/delete"
      ? new Promise<Response>((resolve) => {
          complete = resolve;
        })
      : Response.json(page([{ ...asset, can_delete: true }])),
  );
  vi.spyOn(window, "confirm").mockReturnValue(true);
  const changed = vi.fn();
  const view = render(<Assets csrf="csrf" onChanged={changed} />);
  await screen.findByText("原图.png");
  if (mode === "batch") {
    await userEvent.click(screen.getByRole("button", { name: "全选当前页图片" }));
    await userEvent.click(screen.getByRole("button", { name: "删除所选图片（1）" }));
  } else await userEvent.click(screen.getByRole("button", { name: "清理 原图.png" }));
  view.unmount();
  complete(Response.json({ results: [{ id: asset.id, deleted: true, error: null }] }));
  await waitFor(() => expect(changed).toHaveBeenCalledWith(asset.id));
});
it("音频选择只显示音频，复用原ID并传audio类型，不作为图片展示", async () => {
  const audio: Asset = {
    ...asset,
    id: "voice",
    name: "参考.flac",
    media_type: "audio/flac",
    width: 0,
    height: 0,
    duration: 5,
  };
  const api = vi
    .spyOn(globalThis, "fetch")
    .mockImplementation(async (url) =>
      Response.json(String(url).includes("/reuse") ? audio : page([asset, audio])),
    );
  const onSelect = vi.fn();
  const pause = vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
  const view = render(<Assets csrf="csrf" onSelect={onSelect} selectionType="audio" />);
  expect(await screen.findByLabelText("参考.flac")).toHaveAttribute("src", "/api/files/voice");
  expect(screen.queryByRole("img")).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "选择 参考.flac" }));
  expect(onSelect).toHaveBeenCalledWith(audio);
  expect(String(api.mock.calls[0][0])).toContain("media_type=audio");
  expect(
    api.mock.calls.some(
      ([url, opts]) => url === "/api/files/voice/reuse?media_type=audio" && opts?.method === "POST",
    ),
  ).toBe(true);
  view.unmount();
  pause.mockRestore();
});

it("可手动上传成片并在上传视频资源中查看，不创建生成任务", async () => {
  const media = await import("./mediaUpload");
  let uploaded = false;
  const video: Asset = {
    ...asset,
    id: "manual-film",
    name: "两党共识.mp4",
    media_type: "video/mp4",
    source: "input",
    job_ids: [],
    can_delete: true,
    delete_reason: null,
  };
  vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
    Response.json(page(uploaded ? [video] : [])),
  );
  const transfer = vi.spyOn(media, "uploadMedia").mockImplementation(async () => {
    uploaded = true;
    return video;
  });
  const changed = vi.fn();
  render(<Assets csrf="csrf" onChanged={changed} />);
  const file = new File(["video"], "两党共识.mp4", { type: "video/mp4" });
  await userEvent.upload(screen.getByLabelText("上传视频到资产库"), file);
  await screen.findByText("两党共识.mp4");
  expect(transfer.mock.calls[0][0]).toBe("/assets/video");
  expect((transfer.mock.calls[0][1] as FormData).get("file")).toBe(file);
  expect(changed).toHaveBeenCalledOnce();
  expect(screen.getByLabelText("资产类型")).toHaveValue("video");
});

it("离开资产库会取消正在进行的视频上传", async () => {
  const media = await import("./mediaUpload");
  let signal: AbortSignal | undefined;
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => Response.json(page([])));
  vi.spyOn(media, "uploadMedia").mockImplementation((_path, _body, _csrf, value) => {
    signal = value;
    return new Promise(() => {});
  });
  const changed = vi.fn();
  const view = render(<Assets csrf="csrf" onChanged={changed} />);
  await userEvent.upload(
    screen.getByLabelText("上传视频到资产库"),
    new File(["video"], "片段.mp4", { type: "video/mp4" }),
  );
  await screen.findByRole("button", { name: "取消上传" });
  view.unmount();
  expect(signal?.aborted).toBe(true);
  expect(changed).not.toHaveBeenCalled();
});
