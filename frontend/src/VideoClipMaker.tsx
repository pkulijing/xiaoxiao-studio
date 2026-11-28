import { useEffect, useRef, useState } from "react";
import type { ImageFile } from "./api";
import { extractLocalVideoClip, localVideoClipUnavailable } from "./localVideoClip";
import { initialUploadProgress, type UploadProgress, uploadMedia } from "./mediaUpload";
import { UploadStatus } from "./UploadStatus";
import { MAX_VIDEO_BYTES, videoRangeError } from "./videoClipRange";
import "./VideoClipMaker.css";

type Props = {
  csrf: string | null;
  initialFile?: File;
  source?: ImageFile;
  onSelect: (file: ImageFile) => void;
  onClose: () => void;
};
export function VideoClipMaker({ csrf, initialFile, source, onSelect, onClose }: Props) {
  const [file, setFile] = useState<File | null>(initialFile ?? null);
  const [asset, setAsset] = useState(source);
  const [url, setUrl] = useState("");
  const initialDuration =
    source?.duration && Number.isFinite(source.duration) ? source.duration : null;
  const [duration, setDuration] = useState<number | null>(initialDuration);
  const [start, setStart] = useState(0);
  const [end, setEnd] = useState(initialDuration ?? 0);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [phase, setPhase] = useState<"local" | "upload">("local");
  const [fraction, setFraction] = useState(0);
  const [progress, setProgress] = useState<UploadProgress>(initialUploadProgress);
  const alive = useRef(false);
  const generation = useRef(0);
  const controller = useRef<AbortController | null>(null);
  const preview = useRef<HTMLVideoElement | null>(null);
  const dialog = useRef<HTMLDialogElement | null>(null);
  const closeAction = useRef<() => void>(() => {});
  const previewing = useRef(false);
  const edited = useRef(false);
  function cancel() {
    generation.current++;
    controller.current?.abort();
    controller.current = null;
    setBusy(false);
  }
  function close() {
    cancel();
    preview.current?.pause();
    onClose();
  }
  closeAction.current = close;
  useEffect(() => {
    alive.current = true;
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const overflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    dialog.current?.querySelector<HTMLElement>("button")?.focus();
    const keyboard = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        closeAction.current();
      }
      if (event.key !== "Tab") return;
      const nodes = Array.from(
        dialog.current?.querySelectorAll<HTMLElement>(
          "button:not(:disabled), input:not(:disabled), video[controls]",
        ) ?? [],
      );
      const first = nodes[0];
      const last = nodes.at(-1);
      const outside = !dialog.current?.contains(document.activeElement);
      if (event.shiftKey && (document.activeElement === first || outside)) {
        event.preventDefault();
        last?.focus();
      } else if (!event.shiftKey && (document.activeElement === last || outside)) {
        event.preventDefault();
        first?.focus();
      }
    };
    document.addEventListener("keydown", keyboard);
    return () => {
      document.removeEventListener("keydown", keyboard);
      alive.current = false;
      generation.current++;
      controller.current?.abort();
      document.body.style.overflow = overflow;
      previous?.focus();
    };
  }, []);
  useEffect(() => {
    if (!file) {
      setUrl("");
      return;
    }
    const next = URL.createObjectURL(file);
    setUrl(next);
    return () => URL.revokeObjectURL(next);
  }, [file]);
  useEffect(() => {
    void url;
    void asset;
    const player = preview.current;
    return () => player?.pause();
  }, [url, asset]);
  function choose(next: File | undefined) {
    cancel();
    setError("");
    preview.current?.pause();
    previewing.current = false;
    edited.current = false;
    setAsset(undefined);
    setFile(null);
    setDuration(null);
    setStart(0);
    setEnd(0);
    if (!next) return;
    if (!/\.mp4$/i.test(next.name)) {
      setError("请选择 MP4 视频。");
      return;
    }
    setFile(next);
  }
  function change(which: "start" | "end", value: number) {
    cancel();
    edited.current = true;
    previewing.current = false;
    preview.current?.pause();
    setError("");
    if (which === "start") setStart(value);
    else setEnd(value);
  }
  const hint = videoRangeError(start, end, duration);
  const available = Boolean(file || asset);
  const ready = available && !hint;
  const unavailable = file ? localVideoClipUnavailable() : "";
  async function submit(server = false) {
    if (!ready || busy) return;
    if (file && server && file.size > MAX_VIDEO_BYTES) {
      setError("服务器截取须上传原视频，原视频不能超过 200 MiB。");
      return;
    }
    const version = ++generation.current;
    const abort = new AbortController();
    controller.current = abort;
    const current = () => alive.current && generation.current === version && !abort.signal.aborted;
    setBusy(true);
    setError("");
    setFraction(0);
    setProgress(initialUploadProgress);
    setPhase(file && !server ? "local" : "upload");
    preview.current?.pause();
    try {
      const body = new FormData();
      let path: "/video/clip" | "/video-head-swaps/source" = "/video/clip";
      if (asset) {
        body.append("source_id", asset.id);
      } else if (file && server) {
        body.append("file", file);
      } else if (file) {
        const clip = await extractLocalVideoClip(file, {
          start,
          end,
          signal: abort.signal,
          onProgress: (value) => {
            if (current()) setFraction(value);
          },
        });
        if (!current()) return;
        if (!clip.size || clip.size > MAX_VIDEO_BYTES)
          throw new Error("本地截取结果为空或超过 200 MiB，未上传原视频。");
        body.append("file", clip);
        path = "/video-head-swaps/source";
      }
      if (path === "/video/clip") {
        body.append("start", String(start));
        body.append("end", String(end));
      }
      if (!current()) return;
      setPhase("upload");
      const result = await uploadMedia(path, body, csrf, abort.signal, (value) => {
        if (current()) setProgress(value);
      });
      if (current()) onSelect(result);
    } catch (reason) {
      if (current()) setError(reason instanceof Error ? reason.message : "视频截取失败，请重试。");
    } finally {
      if (current()) {
        setBusy(false);
        controller.current = null;
      }
    }
  }
  const name = asset?.name ?? file?.name;
  const src = asset ? `/api/files/${encodeURIComponent(asset.id)}` : url;
  return (
    <div className="assets-overlay">
      <dialog
        ref={dialog}
        open
        aria-modal="true"
        aria-label="截取视频"
        className="assets-dialog video-clip-maker"
        onCancel={(event) => {
          event.preventDefault();
          close();
        }}
      >
        <div className="assets-heading">
          <div>
            <h2>截取视频</h2>
            <p>自由选择起止位置，选多长就处理多长；默认选择整个视频。</p>
          </div>
          <button type="button" onClick={close}>
            关闭
          </button>
        </div>
        <label htmlFor="video-clip-file">选择本地 MP4 视频</label>
        <input
          id="video-clip-file"
          type="file"
          accept=".mp4,video/mp4"
          onChange={(event) => {
            choose(event.target.files?.[0]);
            event.target.value = "";
          }}
        />
        {available && (
          <section className="video-clip-selection">
            <h3>{name}</h3>
            {/* biome-ignore lint/a11y/useMediaCaption: 用户原视频未提供字幕，此处用于选择处理区间。 */}
            <video
              key={src}
              ref={preview}
              src={src || undefined}
              controls
              playsInline
              preload="metadata"
              aria-label="视频选段预览"
              onLoadedMetadata={() => {
                const seconds = preview.current?.duration;
                if (seconds && Number.isFinite(seconds)) {
                  setDuration(seconds);
                  if (!edited.current) setEnd(seconds);
                }
              }}
              onError={() => setError("无法预览此视频，请确认它是有效的 MP4 文件。")}
              onTimeUpdate={() => {
                if (previewing.current && preview.current && preview.current.currentTime >= end) {
                  preview.current.pause();
                  previewing.current = false;
                }
              }}
            />
            <p className="hint">
              {duration === null
                ? "正在读取视频时长…"
                : `视频总长 ${duration.toFixed(2)} 秒 · 已选 ${Math.max(0, end - start).toFixed(2)} 秒`}
            </p>
            <div className="video-clip-times">
              <label htmlFor="video-clip-start">
                开始时间（秒）
                <input
                  id="video-clip-start"
                  type="number"
                  min="0"
                  max={duration ?? undefined}
                  step="any"
                  value={Number.isFinite(start) ? start : ""}
                  disabled={busy}
                  onChange={(event) => change("start", event.target.valueAsNumber)}
                />
              </label>
              <label htmlFor="video-clip-end">
                结束时间（秒）
                <input
                  id="video-clip-end"
                  type="number"
                  min="0"
                  max={duration ?? undefined}
                  step="any"
                  value={Number.isFinite(end) ? end : ""}
                  disabled={busy}
                  onChange={(event) => change("end", event.target.valueAsNumber)}
                />
              </label>
            </div>
            <label htmlFor="video-clip-start-range">
              开始滑杆
              <input
                id="video-clip-start-range"
                type="range"
                min="0"
                max={duration ?? 0}
                step="0.01"
                value={Number.isFinite(start) ? start : 0}
                disabled={busy || duration === null}
                onChange={(event) => change("start", event.target.valueAsNumber)}
              />
            </label>
            <label htmlFor="video-clip-end-range">
              结束滑杆
              <input
                id="video-clip-end-range"
                type="range"
                min="0"
                max={duration ?? 0}
                step="0.01"
                value={Number.isFinite(end) ? end : 0}
                disabled={busy || duration === null}
                onChange={(event) => change("end", event.target.valueAsNumber)}
              />
            </label>
            <div className="video-clip-actions">
              <button
                type="button"
                disabled={busy || duration === null}
                onClick={() => change("start", preview.current?.currentTime ?? 0)}
              >
                当前位置设为起点
              </button>
              <button
                type="button"
                disabled={busy || duration === null}
                onClick={() => change("end", preview.current?.currentTime ?? 0)}
              >
                当前位置设为终点
              </button>
              <button
                type="button"
                disabled={!ready || busy}
                onClick={() => {
                  if (preview.current) {
                    preview.current.currentTime = start;
                    previewing.current = true;
                    void preview.current.play().catch(() => {
                      previewing.current = false;
                      setError("无法播放此视频，请更换文件或浏览器。");
                    });
                  }
                }}
              >
                预览选段
              </button>
            </div>
          </section>
        )}
        {available && hint && <output className="hint">{hint}</output>}
        {error && <p role="alert">{error}</p>}
        <button
          type="button"
          className="primary"
          disabled={!ready || busy || Boolean(unavailable)}
          onClick={() => void submit()}
        >
          {busy
            ? phase === "local"
              ? `本地截取 ${Math.round(fraction * 100)}%…`
              : "正在提交选段…"
            : "截取并使用"}
        </button>
        {busy && phase === "local" && (
          <progress aria-label="本地截取进度" value={fraction} max="1" />
        )}
        {busy && phase === "upload" && (
          <UploadStatus label={asset ? "选段请求" : "视频"} progress={progress} />
        )}
        {file && (
          <p className="hint">
            优先在浏览器本地截取，只上传所选片段。裁剪后视频最大 200
            MiB，保留画面比例、方向和原音轨。
          </p>
        )}
        {asset && <p className="hint">直接从素材库原视频截取，不重复上传。</p>}
        {file && unavailable && <p className="hint">{unavailable}</p>}
        {file && (unavailable || error) && !busy && (
          <>
            <button
              type="button"
              disabled={!ready || file.size > MAX_VIDEO_BYTES}
              onClick={() => void submit(true)}
            >
              上传原视频并由服务器截取（{(file.size / 1024 / 1024).toFixed(1)} MiB）
            </button>
            <p className="hint">
              备用方式会上传整个原视频，最大 200 MiB；较大的原视频请使用支持本地截取的浏览器。
            </p>
          </>
        )}
        {busy && (
          <button type="button" onClick={cancel}>
            取消本次处理
          </button>
        )}
      </dialog>
    </div>
  );
}
