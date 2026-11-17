import type { EditModel, ImageFile, Workflow } from "./api";
export type JobPayload = {
  id: string;
  workflow: Workflow;
  edit_model?: EditModel;
  enhance?: boolean;
  seconds?: number;
  prompt: string;
  aspect: string;
  seed: number | null;
  target_id: string | null;
  reference_id: string | null;
  fast: boolean;
  audio_model?: string;
  music_mode?: "song" | "instrumental";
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
  if (
    pending?.payload &&
    pending.payload.enhance === undefined &&
    (pending.payload.workflow === "h3_image" ||
      (pending.payload.workflow === "i2i" && pending.payload.edit_model === "h3_image"))
  ) {
    // 旧网站始终开启H3扩写，恢复未知提交时不能改成新的文生图默认值。
    return { ...pending, payload: { ...pending.payload, enhance: true } };
  }
  return pending;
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
  headSwapDescription?: string;
  workflow: Workflow;
  edit_model?: EditModel;
  enhance?: boolean;
  prompt: string;
  aspect: string;
  seed: string;
  fast: boolean;
  seconds: number;
};
