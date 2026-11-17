import { useEffect, useRef, useState } from "react";
import { Assets } from "./Assets";
import type { ImageFile, Job } from "./api";
import { initialUploadProgress, type UploadProgress, uploadMedia } from "./mediaUpload";
import { UploadStatus } from "./UploadStatus";

export function CharacterImage({
  csrf,
  image,
  disabled,
  onSelect,
  onBusy,
}: {
  csrf: string | null;
  image: ImageFile | null;
  disabled: boolean;
  onSelect: (file: ImageFile | null) => void;
  onBusy: (busy: boolean) => void;
}) {
  const [picker, setPicker] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState<UploadProgress>(initialUploadProgress);
  const [error, setError] = useState("");
  const upload = useRef<AbortController | null>(null);
  const latest = useRef({ disabled, onSelect, onBusy });
  latest.current = { disabled, onSelect, onBusy };
  useEffect(
    () => () => {
      const current = upload.current;
      upload.current = null;
      current?.abort();
      if (current) latest.current.onBusy(false);
    },
    [],
  );
  async function choose(file: File | undefined) {
    if (!file || disabled || upload.current) return;
    if (file.size > 20 * 1024 * 1024 || !/\.(png|jpe?g|webp)$/i.test(file.name)) {
      setError("请选择20 MiB以内的PNG、JPG或WebP图片。");
      return;
    }
    const abort = new AbortController();
    upload.current = abort;
    setUploading(true);
    setUploadProgress(initialUploadProgress);
    onBusy(true);
    setError("");
    try {
      const data = new FormData();
      data.append("file", file);
      const result = await uploadMedia("/files", data, csrf, abort.signal, (progress) => {
        if (upload.current === abort) setUploadProgress(progress);
      });
      if (upload.current === abort && !abort.signal.aborted && !latest.current.disabled)
        latest.current.onSelect(result);
    } catch (reason) {
      if (upload.current === abort)
        setError(
          abort.signal.aborted
            ? "上传已取消，可以重新选择文件。"
            : reason instanceof Error
              ? reason.message
              : "上传失败",
        );
    } finally {
      if (upload.current === abort) {
        upload.current = null;
        setUploading(false);
        latest.current.onBusy(false);
      }
    }
  }
  return (
    <section aria-label="角色初始图设置">
      <label htmlFor="voice-avatar-upload">上传角色初始图</label>
      <input
        id="voice-avatar-upload"
        type="file"
        accept=".png,.jpg,.jpeg,.webp,image/png,image/jpeg,image/webp"
        disabled={disabled || uploading}
        onChange={(event) => {
          void choose(event.target.files?.[0]);
          event.target.value = "";
        }}
      />
      <button type="button" disabled={disabled || uploading} onClick={() => setPicker(true)}>
        从资产库选择角色图
      </button>
      {image && (
        <>
          {!image.deleted && (
            <img
              className="voice-avatar"
              src={`/api/files/${encodeURIComponent(image.id)}`}
              alt="角色初始图"
            />
          )}
          <p>{image.name}</p>
          <button type="button" disabled={disabled || uploading} onClick={() => onSelect(null)}>
            移除角色图
          </button>
        </>
      )}
      {uploading && (
        <>
          <UploadStatus progress={uploadProgress} label="角色初始图" />
          <button type="button" onClick={() => upload.current?.abort()}>
            取消上传
          </button>
        </>
      )}
      {error && <p role="alert">{error}</p>}
      <p className="hint">
        每次从这张初始图编辑，尽量保持同一人物。你可以说“发一张穿蓝毛衣的照片”；生成期间继续聊天，完成后图片会出现在下方。
      </p>
      {picker && (
        <Assets
          csrf={csrf}
          selectionType="image"
          onClose={() => setPicker(false)}
          onSelect={(file) => {
            if (!latest.current.disabled) latest.current.onSelect(file);
            setPicker(false);
          }}
        />
      )}
    </section>
  );
}

const statuses: Record<string, string> = {
  preparing: "准备图片工具",
  generating: "正在生成，可以继续聊天",
  completed: "图片已生成",
  failed: "图片生成失败",
  cancelled: "图片已取消",
};

export function VoiceImages({ job }: { job: Job }) {
  if (!job.image_agent) return null;
  const avatar = job.inputs?.find((file) => file.id === job.avatar_id && !file.deleted);
  return (
    <section className="voice-images" aria-label="角色图片">
      {avatar && (
        <img
          className="voice-avatar"
          src={`/api/files/${encodeURIComponent(avatar.id)}`}
          alt="本次角色初始图"
        />
      )}
      {job.image_tasks?.map((task) => {
        const file = job.outputs?.find((item) => item.id === task.file_id && !item.deleted);
        return (
          <article className="voice-image-card" key={task.id}>
            <p>{statuses[task.status] ?? task.status}</p>
            <details>
              <summary>图片描述</summary>
              <p>{task.prompt}</p>
            </details>
            {task.error && <p>{task.error}</p>}
            {file && (
              <>
                <p className="hint" style={{ overflowWrap: "anywhere" }}>
                  {file.name}
                </p>
                <a
                  href={`/api/files/${encodeURIComponent(file.id)}`}
                  target="_blank"
                  rel="noreferrer"
                >
                  <img
                    src={`/api/files/${encodeURIComponent(file.id)}`}
                    alt={task.prompt}
                    loading="lazy"
                  />
                </a>
                <a href={`/api/files/${encodeURIComponent(file.id)}?download=true`}>下载角色图片</a>
              </>
            )}
            {task.status === "completed" && !file && <p className="hint">图片已删除或不可用。</p>}
          </article>
        );
      })}
    </section>
  );
}
