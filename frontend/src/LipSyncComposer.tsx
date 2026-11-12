import { useEffect, useRef, useState } from "react";
import { Assets } from "./Assets";
import { AudioPlayer } from "./AudioPlayer";
import { type ImageFile, isAudio, request } from "./api";
import { uploadAudioSource } from "./audioSourceUpload";
import type { JobPayload } from "./storage";

export function LipSyncComposer({
  csrf,
  disabled,
  image,
  audio,
  onImageChange,
  onAudioChange,
  onChanged,
  revision,
  onSubmit,
}: {
  csrf: string | null;
  disabled: boolean;
  image: ImageFile | null;
  audio: ImageFile | null;
  onImageChange: (file: ImageFile | null) => void;
  onAudioChange: (file: ImageFile | null) => void;
  onChanged: () => void;
  revision: number;
  onSubmit: (payload: Omit<JobPayload, "id">) => Promise<void>;
}) {
  const [picker, setPicker] = useState<"image" | "audio" | null>(null);
  const [working, setWorking] = useState(false);
  const [progress, setProgress] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const controller = useRef<AbortController | null>(null);
  const locked = useRef(false);
  const alive = useRef(false);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      controller.current?.abort();
    };
  }, []);
  const durationError =
    audio && typeof audio.duration === "number" && audio.duration > 60
      ? "语音最长 60 秒，请截取后重新选择。"
      : "";
  const ready = Boolean(
    image &&
      !image.deleted &&
      (!image.media_type || image.media_type === "image/png") &&
      audio &&
      !audio.deleted &&
      isAudio(audio) &&
      !durationError,
  );
  async function upload(file: File | undefined, kind: "image" | "audio") {
    if (!file || disabled || locked.current) return;
    setError("");
    const heic = /\.(heic|heif)$/i.test(file.name) || /^image\/hei[cf]/i.test(file.type);
    const supportedImage =
      !heic &&
      (/^image\/(jpeg|png|webp)$/i.test(file.type) || /\.(jpe?g|png|webp)$/i.test(file.name));
    if (kind === "audio" ? !/\.(wav|mp3|flac)$/i.test(file.name) : !supportedImage) {
      setError(
        kind === "audio" ? "请上传 WAV、MP3 或 FLAC 音频。" : "请上传 JPEG、PNG 或 WebP 图片。",
      );
      return;
    }
    // 安卓相册临时 File 不能预读 size；图片大小继续由主站后端校验。
    if (kind === "audio" && file.size > 200 * 1024 * 1024) {
      setError("语音不能超过 200 MiB。");
      return;
    }
    locked.current = true;
    setWorking(true);
    setProgress(null);
    const abort = new AbortController();
    controller.current = abort;
    try {
      const form = new FormData();
      const extensions: Record<string, string> = {
        "image/jpeg": "jpg",
        "image/png": "png",
        "image/webp": "webp",
      };
      const extension =
        extensions[file.type.toLowerCase()] ??
        file.name.match(/\.(jpe?g|png|webp)$/i)?.[1]?.toLowerCase() ??
        "jpg";
      form.append("file", file, `upload.${extension}`);
      const result =
        kind === "audio"
          ? await uploadAudioSource(file, csrf, abort.signal, (value) => {
              if (alive.current) setProgress(value);
            })
          : await request<ImageFile>("/files", csrf, {
              method: "POST",
              body: form,
              signal: abort.signal,
            });
      if (!alive.current || abort.signal.aborted) return;
      if (kind === "audio") onAudioChange(result);
      else onImageChange(result);
      onChanged();
    } catch (e) {
      if (alive.current)
        setError(
          abort.signal.aborted
            ? "上传已取消，可以重新选择。"
            : e instanceof Error
              ? e.message
              : "上传失败",
        );
    } finally {
      if (controller.current === abort) {
        controller.current = null;
        locked.current = false;
        if (alive.current) setWorking(false);
      }
    }
  }
  async function release() {
    if (disabled || locked.current) return;
    locked.current = true;
    setWorking(true);
    setError("");
    const abort = new AbortController();
    controller.current = abort;
    try {
      await request("/lip-sync/release", csrf, { method: "POST", signal: abort.signal });
      if (alive.current) setNotice("模型已释放，下次生成会重新加载。");
    } catch (e) {
      if (alive.current) setError(e instanceof Error ? e.message : "释放失败");
    } finally {
      controller.current = null;
      locked.current = false;
      if (alive.current) setWorking(false);
    }
  }
  return (
    <section className="lip-sync-composer" aria-label="语音驱动人像工作台">
      <p className="workflow-note">
        一张单人人像和一段现成语音，生成保留原声的说话视频，无需提示词。
      </p>
      <p className="hint">
        正脸清晰、嘴部无遮挡；跟随图片比例生成，支持 16:9 横屏、9:16 竖屏和方形，保留完整画面。
        横竖屏最高 1024 像素长边，方形 512×512。语音最长 60
        秒；新画幅首次生成需编译，可能等待数分钟， 空闲约一分钟自动释放。
      </p>
      <div className="uploads">
        <div className="upload-card">
          <label className="field-title" htmlFor="lip-sync-image">
            人物图片
          </label>
          <input
            id="lip-sync-image"
            type="file"
            accept="image/jpeg,image/png,image/webp,.jpg,.jpeg,.png,.webp"
            disabled={disabled || working}
            onChange={(e) => {
              void upload(e.target.files?.[0], "image");
              e.target.value = "";
            }}
          />
          {image && !image.deleted && (
            <>
              <img src={`/api/files/${image.id}`} alt="对口型人物图片" />
              <p>{image.name}</p>
              <button
                type="button"
                disabled={disabled || working}
                onClick={() => onImageChange(null)}
              >
                移除人物图片
              </button>
            </>
          )}
          <button
            className="reuse"
            type="button"
            disabled={disabled || working}
            onClick={() => setPicker("image")}
          >
            从资产库选择人物图片
          </button>
        </div>
        <div className="upload-card">
          <label className="field-title" htmlFor="lip-sync-audio">
            源语音
          </label>
          <input
            id="lip-sync-audio"
            type="file"
            accept="audio/wav,audio/mpeg,audio/flac,.wav,.mp3,.flac"
            disabled={disabled || working}
            onChange={(e) => {
              void upload(e.target.files?.[0], "audio");
              e.target.value = "";
            }}
          />
          <p className="hint">WAV / MP3 / FLAC，最长 60 秒，最大 200 MiB。</p>
          {audio && !audio.deleted && (
            <>
              <p>{audio.name}</p>
              <AudioPlayer id={audio.id} label="源语音试听" />
              <button
                type="button"
                disabled={disabled || working}
                onClick={() => onAudioChange(null)}
              >
                移除源语音
              </button>
            </>
          )}
          <button
            className="reuse"
            type="button"
            disabled={disabled || working}
            onClick={() => setPicker("audio")}
          >
            从资产库选择源语音
          </button>
        </div>
      </div>
      {durationError && <p role="alert">{durationError}</p>}
      {working && controller.current && (
        <output>
          {progress === null
            ? "正在处理…"
            : progress < 100
              ? `上传语音：${progress}%`
              : "上传完成，正在校验语音…"}
          <button type="button" onClick={() => controller.current?.abort()}>
            取消操作
          </button>
        </output>
      )}
      <button
        className="primary generate"
        type="button"
        disabled={disabled || working || !ready}
        onClick={() => {
          if (!ready || disabled || locked.current) return;
          void onSubmit({
            workflow: "lip_sync",
            prompt: "",
            aspect: "source",
            seed: null,
            fast: false,
            target_id: image?.id ?? null,
            reference_id: audio?.id ?? null,
          });
        }}
      >
        生成对口型视频
      </button>
      <button type="button" disabled={disabled || working} onClick={() => void release()}>
        释放模型
      </button>
      {notice && <output>{notice}</output>}
      {error && <p role="alert">{error}</p>}
      {picker && (
        <Assets
          csrf={csrf}
          revision={revision}
          selectionType={picker}
          onClose={() => setPicker(null)}
          onSelect={(file) => {
            if (picker === "image") onImageChange(file);
            else onAudioChange(file);
            setPicker(null);
          }}
        />
      )}
    </section>
  );
}
