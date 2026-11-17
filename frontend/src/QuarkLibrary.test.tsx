import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { QuarkLibrary } from "./QuarkLibrary";

afterEach(() => vi.restoreAllMocks());

it("查看分享、选择转存，保留来源和下载入口", async () => {
  const task = {
    id: "listing",
    kind: "share",
    status: "completed",
    message: "操作完成",
    result: {
      source_id: "source",
      title: "像素幻想Lab",
      page: 1,
      has_more: false,
      items: [{ fid: "workflow", name: "工作流.json", size: 2048, is_dir: false }],
    },
  };
  const snapshot = {
    installed: true,
    tasks: [],
    sources: [{ id: "source", title: "像素幻想Lab", url: "https://pan.quark.cn/s/abc" }],
    files: [{ id: "downloaded", name: "教程.txt", size: 100, source_id: "source" }],
  };
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (_url, options) => {
    const body = options?.body ? JSON.parse(String(options.body)) : null;
    return Response.json(
      body
        ? body.kind === "share"
          ? task
          : { ...task, id: "saved", kind: "save", result: {} }
        : snapshot,
    );
  });
  render(<QuarkLibrary csrf="csrf" />);
  await screen.findByRole("link", { name: "教程.txt" });
  await userEvent.type(screen.getByLabelText("夸克分享链接"), "https://pan.quark.cn/s/abc");
  await userEvent.click(screen.getByRole("button", { name: "查看分享目录" }));
  await userEvent.click(await screen.findByRole("checkbox", { name: "选择 工作流.json" }));
  await userEvent.click(screen.getByRole("button", { name: /转存选中项到我的网盘/ }));
  const call = fetch.mock.calls.find(([, options]) =>
    String(options?.body).includes('"kind":"save"'),
  );
  expect(JSON.parse(String(call?.[1]?.body))).toEqual({
    kind: "save",
    source_id: "source",
    fids: ["workflow"],
  });
  expect(new Headers(call?.[1]?.headers).get("X-CSRF-Token")).toBe("csrf");
  expect(screen.getByRole("link", { name: "教程.txt" })).toHaveAttribute(
    "href",
    "/api/quark/files/downloaded",
  );
});

it("未安装时不提交；卸载组件会中止轮询", async () => {
  let signal: AbortSignal | undefined;
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (_url, options) => {
    signal = options?.signal ?? undefined;
    return Response.json({ installed: false, tasks: [], sources: [], files: [] });
  });
  const view = render(<QuarkLibrary csrf="csrf" />);
  await waitFor(() => expect(screen.getByRole("button", { name: "查看分享目录" })).toBeDisabled());
  expect(fetch).toHaveBeenCalledTimes(1);
  view.unmount();
  expect(signal?.aborted).toBe(true);
});
