import { type ReactNode, useRef } from "react";
import { AudioPlayer } from "./AudioPlayer";
import type { ImageFile } from "./api";
import type { UploadProgress } from "./mediaUpload";
import { UploadStatus } from "./UploadStatus";

export const mediaAccept = {
  image: "image/jpeg,image/png,image/webp,.jpg,.jpeg,.png,.webp",
  audio:
    "audio/wav,audio/mpeg,audio/flac,audio/webm,audio/mp4,audio/ogg,.wav,.mp3,.flac,.webm,.m4a,.ogg",
  video: "video/mp4,.mp4",
};

export type MediaInputProps = {
  id: string;
  label: string;
  media: "image" | "audio" | "video";
  value?: ImageFile | null;
  description?: ReactNode;
  accept?: string;
  disabled?: boolean;
  onUpload: (file: File | undefined) => void;
  onPick?: () => void;
  pickLabel?: string;
  onClear?: () => void;
  clearLabel?: string;
  previewLabel?: string;
  progress?: UploadProgress | null;
  progressLabel?: string;
  feedback?: string;
  onCancel?: () => void;
  children?: ReactNode;
};

/** 媒体输入的共同交互；业务校验和上传目的由调用方决定。 */
export function MediaInput({
  id,
  label,
  media,
  value,
  description,
  accept,
  disabled = false,
  onUpload,
  onPick,
  pickLabel = `从资产库选择${label}`,
  onClear,
  clearLabel = "移除选择",
  previewLabel = label,
  progress,
  progressLabel = label,
  feedback,
  onCancel,
  children,
}: MediaInputProps) {
  const locked = disabled || Boolean(progress);
  const fileInput = useRef<HTMLInputElement>(null);
  const mediaLabel = { image: "图片", audio: "音频", video: "视频" }[media];
  return (
    <section className={`upload-card media-input media-input-${media}`} aria-label={`${label}输入`}>
      <label className="field-title" htmlFor={id}>
        {label}
      </label>
      {description && (
        <p className="hint media-input-description" id={`${id}-hint`}>
          {description}
        </p>
      )}
      {value && !value.deleted && (
        <div className="media-input-preview">
          {media === "image" ? (
            <img src={`/api/files/${encodeURIComponent(value.id)}`} alt={previewLabel} />
          ) : media === "video" ? (
            // biome-ignore lint/a11y/useMediaCaption: 用户上传的原视频未提供字幕轨道。
            <video
              src={`/api/files/${encodeURIComponent(value.id)}`}
              controls
              playsInline
              preload="metadata"
              aria-label={previewLabel}
            />
          ) : (
            <AudioPlayer id={value.id} label={previewLabel} />
          )}
          <p className="media-input-name">{value.name}</p>
          {value.duration != null && <p className="hint">时长 {value.duration} 秒</p>}
        </div>
      )}
      {value?.deleted && <p role="alert">素材已删除，请重新选择。</p>}
      <input
        ref={fileInput}
        id={id}
        className="media-file-input visually-hidden"
        type="file"
        accept={accept ?? mediaAccept[media]}
        aria-describedby={description ? `${id}-hint` : undefined}
        disabled={locked}
        onChange={(event) => {
          onUpload(event.target.files?.[0]);
          event.target.value = "";
        }}
      />
      <div className="media-input-actions">
        <button
          type="button"
          className="media-input-upload"
          disabled={locked}
          onClick={() => fileInput.current?.click()}
        >
          {value ? `重新上传${mediaLabel}` : `上传${mediaLabel}`}
        </button>
        {onPick && (
          <button type="button" disabled={locked} onClick={onPick} aria-label={pickLabel}>
            从资产库选择
          </button>
        )}
        {children}
        {value && onClear && (
          <button className="quiet" type="button" disabled={locked} onClick={onClear}>
            {clearLabel}
          </button>
        )}
      </div>
      {progress && <UploadStatus progress={progress} label={progressLabel} />}
      {progress && onCancel && (
        <button type="button" onClick={onCancel}>
          取消上传
        </button>
      )}
      {feedback && (
        <output className="hint" aria-label={`${label}上传状态`}>
          {feedback}
        </output>
      )}
    </section>
  );
}
