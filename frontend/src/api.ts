export type Origin = "user" | "development";
export type OriginFilter = Origin | "all";
export type OriginResult = { id: string; status: "changed" | "failed"; error?: string | null };
export function submissionOrigin(): Origin {
  return sessionStorage.getItem("minimax.origin") === "development" ? "development" : "user";
}

export type Workflow =
  | "moss"
  | "h3_image"
  | "z_image"
  | "sensenova"
  | "qwen"
  | "i2i"
  | "i2v"
  | "video_head_swap"
  | "video_motion_transfer"
  | "lip_sync"
  | "long_video"
  | "live_avatar"
  | "avatar_chat"
  | "voice_chat"
  | "tts"
  | "music"
  | "voice_convert";
export type HistoryWorkflow = Workflow | "image_generation";
export type EditModel = "qwen" | "moss" | "h3_image" | "sensenova";
export type VideoModel = "h3" | "sulphur3_int8" | "flash_int8" | "flash_q8" | "flash_q4";
export type MusicEngine = "ace" | "minimax3" | "yue2" | "heartmula3";
export type MusicModel = {
  id: MusicEngine;
  label: string;
  available: boolean;
  reason?: string;
  precision?: string;
  tier?: "default" | "alternative" | "research";
};
export type MusicAnalysis = {
  integrated_lufs: number;
  true_peak_dbtp: number;
  loudness_range_lu: number;
  gain_db: number;
  sample_rate: number;
  duration: number;
  matched_id: string;
  spectrum_id: string;
  source_id: string;
};
export type ImageFile = {
  origin?: Origin;
  id: string;
  name: string;
  name_pending?: boolean;
  width: number;
  height: number;
  deleted: boolean;
  media_type?: "image/png" | "video/mp4" | `audio/${string}`;
  duration?: number | null;
  sample_rate?: number | null;
  channels?: number | null;
};
export type Job = {
  origin?: Origin;
  progress?: {
    phase: string;
    value: number | null;
    max: number | null;
    updated_at: string | null;
    connection: "connected" | "reconnecting" | "syncing";
  };
  id: string;
  hidden?: boolean;
  queue_position?: number;
  waiting_reason?: string;
  delete_outputs_pending?: boolean;
  cleanup_requested?: boolean;
  workflow: Workflow;
  video_model?: VideoModel;
  video_steps?: number;
  video_sample_frames?: number;
  video_execution_seconds?: number;
  video_sampling_cached?: boolean;
  edit_model?: EditModel;
  edit_task?: "edit" | "identity";
  lip_sync_model?: "soulx" | "h3";
  segments?: {
    index: number;
    prompt?: string;
    seconds: number;
    status: string;
    start_frame?: number;
    frames?: number;
    attempt?: number;
    seed?: number;
    backend_id?: string;
    file_id?: string;
  }[];
  current_index?: number;
  continuity?: "tail" | "reference";
  final_id?: string;
  revision?: number;
  live_source?: "text" | "llm";
  audio_model?: string;
  music_model?: string;
  music_engine?: MusicEngine;
  comparison_case?: string;
  music_analysis?: MusicAnalysis;
  music_source_id?: string;
  music_rating?: Record<string, number>;
  music_precision?: string;
  music_mode?: "song" | "instrumental";
  music_seconds?: number;
  lyrics?: string;
  bpm?: number;
  music_language?: string;
  music_key?: string;
  music_timesignature?: string;
  live_video_model?: string;
  live_phase?: string;
  chat_phase?: string;
  input_samples?: number;
  audio_protocol?: number;
  audio_stream?: string;
  conversation_mode?: "dialogue" | "ramble";
  topic?: string;
  ramble_paused?: boolean;
  voice_state?: "connected" | "paused" | "releasing" | "cold";
  persona?: string;
  voice_mode?: "reference" | "description";
  instruct?: string;
  reference_text?: string;
  chat_revision?: number;
  prepare_seconds?: number;
  llm_context_max_chars?: number;
  chat_turns?: ChatTurn[];
  image_agent?: boolean;
  avatar_id?: string | null;
  image_tasks?: {
    id: string;
    turn_id: string;
    prompt: string;
    status: "preparing" | "generating" | "completed" | "failed" | "cancelled";
    file_id?: string | null;
    error?: string | null;
  }[];
  live_chunks?: { index: number; file_id: string; seconds: number; ready_after_seconds?: number }[];
  spoken_text?: string;
  sentence_count?: number;
  first_chunk_seconds?: number;
  stop_requested?: boolean;
  target_id?: string | null;
  reference_id?: string | null;
  seconds?: number;
  aspect?: string;
  fast?: boolean;
  self_correction?: boolean;
  status:
    | "waiting"
    | "cancelled"
    | "submitting"
    | "queued"
    | "running"
    | "paused"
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
export type ChatTurn = {
  automatic?: boolean;
  id: string;
  user: string;
  reply: string;
  voice_instruction?: string;
  status: "waiting" | "running" | "completed" | "interrupted" | "failed";
  error: string | null;
  chunks: { index: number; file_id: string; seconds: number }[];
  first_text_seconds?: number;
  first_chunk_seconds?: number;
  elapsed_seconds?: number;
  llm_diagnostic_error?: string | null;
  llm_usage?: {
    model?: string | null;
    provider?: string | null;
    requested_model?: string | null;
    fallback?: boolean | null;
    cost_usd?: number | null;
    completion_tokens?: number | null;
    elapsed_seconds?: number | null;
    prompt_tokens: number | null;
    prompt_cache_hit_tokens: number | null;
    prompt_cache_miss_tokens: number | null;
  }[];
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
  if (submissionOrigin() === "development") headers.set("X-MiniMax-Origin", "development");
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

export type AudioModel = {
  id: string;
  label: string;
  workflow: "tts" | "voice_convert";
  available: boolean;
  reason?: string;
  capabilities: {
    max_text?: number;
    voice_design?: boolean;
    voices?: string[];
    languages?: string[];
    reference_audio?: boolean;
    reference_audio_optional?: boolean;
    reference_text?: boolean;
    reference_text_optional?: boolean;
    instruct?: boolean;
    conversion_modes?: string[];
  };
};
export type LipSyncModel = {
  id: "soulx" | "h3";
  label: string;
  available: boolean;
  reason?: string;
  description?: string;
  capabilities: { max_seconds: number; prompt: boolean; seed: boolean };
};
export function isAudio(file: ImageFile) {
  return file.media_type?.startsWith("audio/") ?? false;
}
