import type { ImageFile } from "./api";
export type JobPayload = {
  id: string;
  workflow: "moss" | "qwen";
  prompt: string;
  aspect: string;
  seed: number | null;
  target_id: string | null;
  reference_id: string | null;
  fast: boolean;
};
export type PendingSubmission = { id: string; payload: JobPayload };
export function readStored<T>(key: string): T | null {
  try {
    const value = localStorage.getItem(key);
    return value ? (JSON.parse(value) as T) : null;
  } catch {
    return null;
  }
}
export function readSelection(): { target: ImageFile | null; reference: ImageFile | null } {
  return readStored("studio-selection") ?? { target: null, reference: null };
}
