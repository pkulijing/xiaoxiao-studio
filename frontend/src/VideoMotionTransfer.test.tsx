import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "./App";

const image = { id: "img-ref", name: "joel.png", width: 768, height: 768, media_type: "image/png" };
const video = {
  id: "vid-src",
  name: "dance.mp4",
  width: 480,
  height: 768,
  duration: 2.5,
  media_type: "video/mp4",
};

function mockMotionApi({
  available = true,
  reason = null as string | null,
  jobs = [] as unknown[],
} = {}) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = typeof input === "string" ? input : input.toString();
    if (url === "/api/session")
      return Response.json({ authenticated: true, csrf_token: "csrf-token" });
    if (url.startsWith("/api/jobs?"))
      return Response.json({ jobs, total: jobs.length, page: 1, page_size: 12, snapshot: 1 });
    if (url === "/api/jobs" && init?.method === "POST") {
      const payload = JSON.parse(String(init.body));
      return Response.json({
        id: payload.id,
        workflow: payload.workflow,
        prompt: payload.prompt,
        status: "queued",
        inputs: [video, image],
        outputs: [],
        seed: 42,
        created_at: "2026-01-01",
        error: null,
      });
    }
    if (url === "/api/gpu")
      return Response.json({ allocated_bytes: 0, reserved_bytes: 0, total_bytes: 24e9 });
    if (url === "/api/result-names?origin=user") return Response.json({ pending: 0, failed: 0 });
    if (url === "/api/motion-transfer/capabilities")
      return Response.json({ available, model: "wan_animate_2_distill_int8", reason });
    if (url === "/api/video-head-swaps/source" && init?.method === "POST")
      return Response.json(video);
    if (url === "/api/files" && init?.method === "POST") return Response.json(image);
    if (url === `/api/files/${video.id}/reuse?media_type=video` && init?.method === "POST")
      return Response.json(video);
    return Response.json({});
  });
}

describe("动作迁移网页入口", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    localStorage.clear();
    sessionStorage.clear();
  });

  it("模型不可用时禁用提交并展示后端原因", async () => {
    mockMotionApi({ available: false, reason: "缺少 Wan-Animate-2 权重" });
    localStorage.setItem(
      "studio-selection",
      JSON.stringify({ target: null, reference: image, videoTarget: video }),
    );
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: "视频" }));
    await userEvent.click(await screen.findByRole("button", { name: "动作迁移" }));
    expect(await screen.findByText(/缺少 Wan-Animate-2 权重/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "开始动作迁移" })).toBeDisabled();
  });

  it("可切换动作迁移页签、上传原视频与角色图并提交任务", async () => {
    const fetchSpy = mockMotionApi({ available: true });
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: "视频" }));
    await userEvent.click(await screen.findByRole("button", { name: "动作迁移" }));
    expect(screen.getByRole("button", { name: "开始动作迁移" })).toBeDisabled();

    await userEvent.upload(
      document.getElementById("target") as HTMLInputElement,
      new File(["mp4"], "dance.mp4", { type: "video/mp4" }),
    );
    await userEvent.upload(
      document.getElementById("reference") as HTMLInputElement,
      new File(["png"], "joel.png", { type: "image/png" }),
    );
    await waitFor(() => expect(screen.getByRole("button", { name: "开始动作迁移" })).toBeEnabled());

    await userEvent.click(screen.getByText("高级设置"));
    await userEvent.type(screen.getByLabelText("场景与人物补充（可选）"), "  柔和舞台追光  ");
    await userEvent.click(screen.getByRole("button", { name: "开始动作迁移" }));

    await waitFor(() =>
      expect(
        fetchSpy.mock.calls.some(([url, opts]) => url === "/api/jobs" && opts?.method === "POST"),
      ).toBe(true),
    );
    const submitCall = fetchSpy.mock.calls.find(
      ([url, opts]) => url === "/api/jobs" && opts?.method === "POST",
    );
    expect(JSON.parse(String(submitCall?.[1]?.body))).toMatchObject({
      workflow: "video_motion_transfer",
      target_id: video.id,
      reference_id: image.id,
      prompt: "柔和舞台追光",
      fast: false,
    });
  });

  it("历史视频支持一键用于动作迁移", async () => {
    mockMotionApi({
      available: true,
      jobs: [
        {
          id: "job-done",
          workflow: "i2v",
          prompt: "舞蹈参考",
          status: "completed",
          outputs: [video],
          inputs: [],
          seed: 1,
          created_at: "2026-01-01",
          error: null,
        },
      ],
    });
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: "用于动作迁移 →" }));
    expect(await screen.findByLabelText("原视频预览")).toHaveAttribute("src", "/api/files/vid-src");
    expect(screen.getByRole("button", { name: "动作迁移" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });
});
