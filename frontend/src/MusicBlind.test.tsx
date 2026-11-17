import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { MusicBlindApp } from "./MusicBlind";

afterEach(() => {
  window.history.replaceState(null, "", "/");
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

it("邀请链接直接建立受限会话，不要求访客提供网站密码", async () => {
  window.history.replaceState(null, "", "/?music_blind=1#invite=fixture-link");
  const calls: { url: string; options?: RequestInit }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, options?: RequestInit) => {
      calls.push({ url, options });
      return {
        ok: true,
        json: async () =>
          url.endsWith("/invite-login")
            ? { authenticated: true, csrf_token: "guest-csrf", guest: true }
            : { available: false, reason: "测试邀请已加载", reviewer: null, samples: [] },
      };
    }),
  );
  render(<MusicBlindApp />);
  await screen.findByText("测试邀请已加载");
  expect(calls[0].url).toBe("/api/music/comparison/invite-login");
  expect(JSON.parse(String(calls[0].options?.body))).toEqual({ token: "fixture-link" });
  expect(screen.queryByLabelText("网站密码")).not.toBeInTheDocument();
});

it("独立盲评只读取匿名接口，昵称后可保存自己的评分", async () => {
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
  let reviewer: { id: string; nickname: string } | null = null;
  let rating = {};
  const calls: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, options?: RequestInit) => {
      calls.push(url);
      let data: unknown;
      if (url.endsWith("/session")) data = { authenticated: true, csrf_token: "csrf" };
      else if (url.endsWith("/reviewer")) {
        reviewer = { id: "person", nickname: "小王" };
        data = reviewer;
      } else if (options?.method === "PUT") {
        rating = JSON.parse(String(options.body));
        data = rating;
      } else
        data = {
          available: true,
          reviewer,
          samples: [
            {
              id: "job",
              label: "样本 ABC",
              status: "completed",
              original_url: "/api/music/comparison/blind/files/raw",
              matched_url: "/api/music/comparison/blind/files/matched",
              duration: 30,
              gain_db: -3,
              music_rating: rating,
            },
          ],
          reference_url: "/api/music/comparison/blind/files/reference",
        };
      return { ok: true, json: async () => data };
    }),
  );
  render(<MusicBlindApp />);
  expect(await screen.findByRole("heading", { name: "音乐盲评" })).toBeInTheDocument();
  await screen.findByRole("heading", { name: "样本 ABC" });
  expect(screen.getByRole("button", { name: "保存评分" })).toBeDisabled();
  fireEvent.change(screen.getByLabelText("评审昵称"), { target: { value: "小王" } });
  fireEvent.click(screen.getByRole("button", { name: "开始盲评" }));
  await waitFor(() => expect(screen.getByRole("button", { name: "保存评分" })).toBeEnabled());
  for (const select of screen.getAllByRole("combobox"))
    fireEvent.change(select, { target: { value: "4" } });
  fireEvent.click(screen.getByRole("button", { name: "保存评分" }));
  await screen.findByText("评分已保存");
  expect(rating).toMatchObject({
    clarity: 4,
    bass: 4,
    treble: 4,
    separation: 4,
    melody: 4,
    overall: 4,
  });
  expect(calls).toContain("/api/music/comparison/blind/job/rating");
  expect(calls).not.toContain("/api/jobs");
  expect(calls).not.toContain("/api/music/comparison");
  expect(screen.queryByRole("checkbox", { name: "显示模型和参数" })).not.toBeInTheDocument();
});

it("离开盲评页取消未完成的读取", async () => {
  let signal: AbortSignal | undefined;
  vi.stubGlobal(
    "fetch",
    vi.fn((_url: string, options?: RequestInit) => {
      signal = options?.signal ?? undefined;
      return new Promise(() => {});
    }),
  );
  const view = render(<MusicBlindApp />);
  view.unmount();
  expect(signal?.aborted).toBe(true);
});
