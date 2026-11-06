export type Workflow = "moss" | "qwen" | "i2i" | "i2v" | "video_head_swap";
export type ImageFile = {
  id: string;
  name: string;
  width: number;
  height: number;
  deleted: boolean;
  media_type?: "image/png" | "video/mp4";
  duration?: number | null;
};
export type Job = {
  id: string;
  hidden?: boolean;
  delete_outputs_pending?: boolean;
  workflow: Workflow;
  seconds?: number;
  aspect?: string;
  fast?: boolean;
  status:
    | "submitting"
    | "queued"
    | "running"
    | "completed"
    | "failed"
    | "unknown"
    | "deleted"
    | "delete_failed";
  prompt: string;
  seed: number;
  created_at: string;
  error: string | null;
  inputs: ImageFile[];
  outputs: ImageFile[];
};
export type DeleteResult = { id: string; deleted: boolean; error: string | null };
export type JobDeleteResult = DeleteResult & { pending: boolean; file_results: DeleteResult[] };
export type Session = { authenticated: boolean; csrf_token: string | null };
export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
  ) {
    super(message);
  }
}
export async function request<T>(
  path: string,
  token: string | null = null,
  options: RequestInit = {},
): Promise<T> {
  const headers = new Headers(options.headers);
  if (token) headers.set("X-CSRF-Token", token);
  if (typeof options.body === "string") headers.set("Content-Type", "application/json");
  const response = await fetch(`/api${path}`, { ...options, headers, credentials: "same-origin" });
  if (!response.ok) {
    if (response.status === 401 && path !== "/login")
      window.dispatchEvent(new Event("studio-auth-required"));
    let detail = `请求失败（${response.status}）`;
    try {
      const body = await response.json();
      if (typeof body.detail === "string") detail = body.detail;
    } catch {
      /* 保留状态码 */
    }
    throw new ApiError(detail, response.status);
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}
