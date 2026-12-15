import type { EditModel, ImageFile, MusicEngine, VideoModel, Workflow } from "./api";
export type JobPayload = {
  id: string;
  workflow: Workflow;
  edit_model?: EditModel;
  edit_task?: "edit" | "identity";
  seconds?: number;
  video_model?: VideoModel;
  video_steps?: number;
  prompt: string;
  aspect: string;
  seed: number | null;
  target_id: string | null;
  reference_id: string | null;
  fast: boolean;
  self_correction?: boolean;
  audio_model?: string;
  audio_format?: "mp3" | "wav";
  music_mode?: "song" | "instrumental";
  music_engine?: MusicEngine;
  comparison_case?: string;
  music_seconds?: number;
  lyrics?: string;
  bpm?: number;
  music_language?: string;
  music_key?: string;
  music_timesignature?: string;
  lip_sync_model?: "soulx" | "h3";
  segments?: { prompt: string; seconds: number }[];
  continuity?: "tail" | "reference";
  live_source?: "text" | "llm";
  language?: string;
  voice?: string;
  instruct?: string;
  persona?: string;
  voice_mode?: "reference" | "description";
  reference_text?: string;
  conversion_mode?: string;
};
export type PendingSubmission = { id: string; payload: JobPayload };
export function readPendingSubmission(): PendingSubmission | null {
  const pending = readStored<PendingSubmission>("studio-pending");
  if (!pending?.payload) return pending;
  const payload = { ...pending.payload } as JobPayload & { enhance?: unknown };
  delete payload.enhance;
  return { ...pending, payload };
}
export function readStored<T>(key: string): T | null {
  try {
    const value = localStorage.getItem(key);
    return value ? (JSON.parse(value) as T) : null;
  } catch {
    return null;
  }
}
export function readSelection(): {
  target: ImageFile | null;
  reference: ImageFile | null;
  videoTarget?: ImageFile | null;
  lipAudio?: ImageFile | null;
} {
  return readStored("studio-selection") ?? { target: null, reference: null };
}

export type ComposerDraft = {
  video_model?: VideoModel;
  video_steps?: number;
  headSwapDescription?: string;
  motionTransferPrompt?: string;
  generation_model?: "moss" | "h3_image" | "z_image" | "sensenova";
  head_swap_model?: EditModel;
  workflow: Workflow;
  edit_model?: EditModel;
  edit_task?: "edit" | "identity";
  prompt: string;
  aspect: string;
  seed: string;
  fast: boolean;
  self_correction?: boolean;
  seconds: number;
};
