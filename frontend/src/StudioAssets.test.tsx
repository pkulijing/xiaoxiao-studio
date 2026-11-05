import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import App from "./App";

const image = {
  id: "original",
  name: "历史图片.png",
  width: 32,
  height: 32,
  deleted: false,
  media_type: "image/png",
};
beforeEach(() => {
  localStorage.clear();
  vi.spyOn(window, "scrollTo").mockImplementation(() => {});
});
afterEach(() => vi.restoreAllMocks());
function api() {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
    const path = String(url);
    if (path === "/api/session") return Response.json({ authenticated: true, csrf_token: "csrf" });
    if (path === "/api/health") return Response.json({ comfy_available: true });
    if (path.startsWith("/api/jobs"))
      return Response.json({ jobs: [], total: 0, page: 1, page_size: 12, snapshot: 0 });
    if (path.startsWith("/api/assets"))
      return Response.json({
        assets: [
          {
            ...image,
            source: "output",
            available: true,
            job_ids: [],
            can_delete: false,
            delete_reason: "请通过任务清理",
          },
        ],
        total: 1,
        page: 1,
        page_size: 24,
      });
    if (path === "/api/files/original/reuse") return Response.json({ ...image, id: "copy" });
    throw new Error(path);
  });
}
it("四个图片入口都可选择历史图片且只填回发起字段", async () => {
  api();
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "千问换头" }));
  for (const field of ["底图", "身份参考"]) {
    const buttons = screen.getAllByRole("button", { name: /从资产库选择/ });
    await userEvent.click(buttons[field === "底图" ? 0 : 1]);
    await screen.findByRole("dialog");
    await userEvent.click(await screen.findByRole("button", { name: /选择.*历史图片/ }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  }
  expect(screen.getAllByRole("img")).toHaveLength(2);
  for (const workflow of ["图片编辑", "图生视频"]) {
    await userEvent.click(screen.getByRole("button", { name: workflow }));
    await userEvent.click(screen.getByRole("button", { name: /从资产库选择/ }));
    await userEvent.click(await screen.findByRole("button", { name: /选择.*历史图片/ }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(screen.getByRole("img", { name: "输入图片" })).toHaveAttribute("src", "/api/files/copy");
  }
});
it("移除选择不删除原资产，资产库按需打开", async () => {
  localStorage.setItem("studio-selection", JSON.stringify({ target: image, reference: null }));
  const fetch = api();
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "移除选择" }));
  expect(fetch.mock.calls.some(([url]) => String(url).endsWith("/delete"))).toBe(false);
  expect(fetch.mock.calls.some(([url]) => String(url).startsWith("/api/assets"))).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "资产库" }));
  await screen.findByText("历史图片.png");
  expect(fetch.mock.calls.some(([url]) => String(url).startsWith("/api/assets"))).toBe(true);
});
