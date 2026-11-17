import { type UploadProgress, uploadMedia } from "./mediaUpload";

export function uploadAudioSource(
  file: File,
  csrf: string | null,
  signal: AbortSignal,
  onProgress: (progress: UploadProgress) => void,
) {
  const body = new FormData();
  body.append("file", file);
  return uploadMedia("/audio/source", body, csrf, signal, onProgress);
}
