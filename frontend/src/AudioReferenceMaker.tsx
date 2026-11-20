import { useEffect, useRef, useState } from "react";
import { pauseAudioPlayers } from "./AudioPlayer";
import type { ImageFile } from "./api";
import {
  extractLocalAudioClip,
  fastLocalClipAvailable,
  localClipUnavailable,
} from "./localAudioClip";
import { MediaInput } from "./MediaInput";
import { initialUploadProgress, type UploadProgress, uploadMedia } from "./mediaUpload";
import { UploadStatus } from "./UploadStatus";
import { useAudioRecording } from "./useAudioRecording";

const reading =
  "今天忙完以后，我想出去走走。你要不要一起？如果下雨，我们就在家喝杯热茶，聊聊最近发生的事情。";
const accepted = /\.(mp3|mp4|wav|flac|m4a|webm|ogg)$/i;
export function AudioReferenceMaker({
  csrf,
  onSelect,
  onClose,
  purpose = "reference",
  maxSeconds = purpose === "source" ? 600 : 30,
}: {
  csrf: string | null;
  purpose?: "source" | "reference";
  maxSeconds?: number;
  onSelect: (file: ImageFile) => void;
  onClose: () => void;
}) {
  const source = purpose === "source";
  const minSeconds = source ? 0.3 : 5;
  const limit = Math.min(source ? 600 : 30, Math.max(minSeconds, maxSeconds));
  const title = source ? "录制源语音" : "制作参考音";
  const [tab, setTab] = useState<"file" | "record">(source ? "record" : "file");
  const [file, setFile] = useState<File | null>(null);
  const [url, setUrl] = useState("");
  const [start, setStart] = useState(0);
  const [end, setEnd] = useState(12);
  const [duration, setDuration] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [uploading, setUploading] = useState(false);
  const [phase, setPhase] = useState<"local" | "upload" | "full" | "">("");
  const [clipProgress, setClipProgress] = useState(0);
  const [fastExtraction, setFastExtraction] = useState(false);
  const [uploadProgress, setUploadProgress] = useState<UploadProgress>(initialUploadProgress);
  const alive = useRef(false);
  const generation = useRef(0);
  const abort = useRef<AbortController | null>(null);
  const preview = useRef<HTMLMediaElement | null>(null);
  const recorded = useRef(false);
  const {
    recording,
    requesting,
    elapsed,
    unavailable,
    start: beginRecording,
    stop,
    cancel: cancelRecording,
  } = useAudioRecording({
    maxSeconds: limit,
    filename: source ? "现场录音" : "现场参考录音",
    onRecorded: (file, seconds) => choose(file, seconds),
    onError: setError,
  });
  function cancelUpload() {
    generation.current++;
    abort.current?.abort();
    setUploading(false);
  }
  function choose(file: File | undefined, seconds: number | null = null) {
    cancelUpload();
    cancelRecording();
    setError("");
    setFile(null);
    if (!file) return;
    if (!accepted.test(file.name)) {
      setError("请选择 MP3、MP4、WAV、FLAC、M4A、WebM 或 OGG 文件。");
      return;
    }
    recorded.current = seconds !== null;
    setFile(file);
    setDuration(seconds);
    setStart(0);
    setEnd(seconds ?? 12);
  }
  useEffect(() => {
    alive.current = true;
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const overflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      alive.current = false;
      generation.current++;
      abort.current?.abort();
      cancelRecording();
      document.body.style.overflow = overflow;
      previous?.focus();
    };
  }, [cancelRecording]);
  useEffect(() => {
    if (!file) {
      setUrl("");
      return;
    }
    const objectUrl = URL.createObjectURL(file);
    setUrl(objectUrl);
    return () => URL.revokeObjectURL(objectUrl);
  }, [file]);
  useEffect(() => {
    void url;
    const player = preview.current;
    return () => player?.pause();
  }, [url]);
  async function startRecording() {
    choose(undefined);
    await beginRecording();
  }
  function close() {
    cancelUpload();
    cancelRecording();
    preview.current?.pause();
    onClose();
  }
  function switchTab(next: "file" | "record") {
    if (next === tab) return;
    choose(undefined);
    setTab(next);
  }
  const length = end - start;
  let hint = "";
  if (
    file &&
    !source &&
    (!Number.isFinite(start) ||
      !Number.isFinite(end) ||
      start < 0 ||
      length < minSeconds ||
      length > limit)
  )
    hint = `选段须为 ${minSeconds}–${limit} 秒，开始时间不能小于 0。`;
  else if (!source && duration !== null && end > duration + 0.05)
    hint = "结束时间不能超过文件时长。";
  const ready = Boolean(file && !hint && !recording && !requesting);
  const needsExtraction =
    !source &&
    !(recorded.current && start === 0 && duration !== null && Math.abs(end - duration) < 0.05);
  const extractionUnavailable = needsExtraction ? localClipUnavailable() : "";
  async function upload(fullFile = false, compatible = false) {
    if (!file || !ready || uploading) return;
    if (fullFile && file.size > 200 * 1024 * 1024) {
      setError("整段上传上限为 200 MiB；请选择支持本地提取的浏览器。");
      return;
    }
    if (!fullFile && extractionUnavailable) {
      setError(extractionUnavailable);
      return;
    }
    const version = ++generation.current;
    const controller = new AbortController();
    abort.current = controller;
    setUploading(true);
    setError("");
    setPhase(fullFile ? "full" : needsExtraction ? "local" : "upload");
    setClipProgress(0);
    setFastExtraction(!compatible && fastLocalClipAvailable());
    pauseAudioPlayers();
    preview.current?.pause();
    setUploadProgress(initialUploadProgress);
    try {
      const clip =
        fullFile || !needsExtraction
          ? file
          : await extractLocalAudioClip(file, {
              start,
              end,
              mode: compatible ? "realtime" : undefined,
              signal: controller.signal,
              onProgress: (seconds) => {
                if (alive.current && generation.current === version) setClipProgress(seconds);
              },
            });
      if (!alive.current || generation.current !== version || controller.signal.aborted) return;
      if (!clip.size || (!fullFile && clip.size > 200 * 1024 * 1024))
        throw new Error("本地提取结果为空或过大，未上传源文件。");
      setPhase(fullFile ? "full" : "upload");
      const body = new FormData();
      body.append("file", clip);
      if (source) body.append("recording_limit", String(limit));
      if (!source) {
        body.append("start", String(fullFile ? start : 0));
        body.append("end", String(fullFile ? end : length));
      }
      const result = await uploadMedia(
        source ? "/audio/source" : "/audio/reference",
        body,
        csrf,
        controller.signal,
        (progress) => {
          if (alive.current && generation.current === version) setUploadProgress(progress);
        },
      );
      if (alive.current && generation.current === version) onSelect(result);
    } catch (e) {
      if (alive.current && generation.current === version)
        setError(
          controller.signal.aborted
            ? "本次处理已取消，可以重试。"
            : e instanceof Error
              ? e.message
              : "参考音制作失败",
        );
    } finally {
      if (alive.current && generation.current === version) setUploading(false);
    }
  }
  const video = Boolean(file && (file.type.startsWith("video/") || /\.mp4$/i.test(file.name)));
  function metadata() {
    const seconds = preview.current?.duration;
    if (seconds && Number.isFinite(seconds)) {
      setDuration(seconds);
      if (!recorded.current) setEnd((value) => Math.min(value, Math.round(seconds * 10) / 10));
    }
  }
  function timeUpdate() {
    if (!source && preview.current && preview.current.currentTime >= end) preview.current.pause();
  }
  return (
    <div className="assets-overlay">
      <dialog
        open
        aria-modal="true"
        aria-label={title}
        className="assets-dialog reference-maker"
        onCancel={(event) => {
          event.preventDefault();
          close();
        }}
      >
        <div className="assets-heading">
          <div>
            <h2>{title}</h2>
            <p>
              {source
                ? "录下要使用的内容，试听确认后上传。"
                : "现场录一段，或从已有音频、视频中选出清楚的单人讲话。"}
            </p>
          </div>
          <button type="button" onClick={close}>
            关闭
          </button>
        </div>
        {!source && (
          <div className="tabs">
            <button type="button" aria-pressed={tab === "file"} onClick={() => switchTab("file")}>
              音频或视频截取
            </button>
            <button
              type="button"
              aria-pressed={tab === "record"}
              onClick={() => switchTab("record")}
            >
              现场录音
            </button>
          </div>
        )}
        {tab === "file" ? (
          <>
            <MediaInput
              id="reference-source-file"
              label="选择音频或视频"
              media="audio"
              accept=".mp3,.mp4,.wav,.flac,.m4a,.webm,.ogg,audio/*,video/mp4,video/webm"
              onUpload={choose}
            />
            <p className="hint">
              支持 MP3 / MP4 / WAV / FLAC / M4A / WebM /
              OGG，先在本地提取所选音轨，只上传短片段；源文件不会整段上传。
            </p>
          </>
        ) : (
          <>
            <p>
              {source
                ? `最多保留 ${limit} 秒；到时自动停止，超出部分不保留。`
                : `请自然朗读约 10–15 秒，不要只念元音或持续“啊”。录音至少 5 秒，最长 ${limit} 秒后自动停止。`}
            </p>
            {!source && <blockquote>{reading}</blockquote>}
            {unavailable ? (
              <output className="hint">{unavailable}</output>
            ) : (
              <>
                <button
                  type="button"
                  disabled={requesting || recording}
                  onClick={() => void startRecording()}
                >
                  {requesting ? "等待麦克风授权…" : file ? "重录" : "开始录音"}
                </button>
                {recording && (
                  <>
                    <output aria-label="已录秒数">
                      已录 {elapsed.toFixed(1)} 秒 / {limit} 秒
                    </output>
                    <button type="button" onClick={stop}>
                      停止录音
                    </button>
                  </>
                )}
              </>
            )}
          </>
        )}
        {file && (
          <section>
            <h3>{file.name}</h3>
            {video ? (
              <>
                <span className="hint">本地视频预览</span>
                {/* biome-ignore lint/a11y/useMediaCaption: 用户本地原片未提供字幕，这里只预览选段。 */}
                <video
                  key={url}
                  ref={(element) => {
                    preview.current = element;
                  }}
                  src={url || undefined}
                  controls
                  playsInline
                  preload="metadata"
                  aria-label="选中视频预览"
                  onLoadedMetadata={metadata}
                  onTimeUpdate={timeUpdate}
                  onPlay={pauseAudioPlayers}
                />
              </>
            ) : (
              <>
                {/* biome-ignore lint/a11y/useMediaCaption: 原始参考录音尚无文字轨道，使用后自动转写。 */}
                <audio
                  key={url}
                  ref={(element) => {
                    preview.current = element;
                  }}
                  src={url || undefined}
                  controls
                  preload="metadata"
                  aria-label="选中音频预览"
                  onLoadedMetadata={metadata}
                  onTimeUpdate={timeUpdate}
                  onPlay={pauseAudioPlayers}
                />
              </>
            )}
            {!source && (
              <div className="reference-times">
                <label htmlFor="reference-start">
                  开始时间（秒）
                  <input
                    id="reference-start"
                    type="number"
                    min="0"
                    step="0.1"
                    value={start}
                    onChange={(event) => {
                      cancelUpload();
                      setStart(Number(event.target.value));
                    }}
                  />
                </label>
                <label htmlFor="reference-end">
                  结束时间（秒）
                  <input
                    id="reference-end"
                    type="number"
                    min="0"
                    step="0.1"
                    value={end}
                    onChange={(event) => {
                      cancelUpload();
                      setEnd(Number(event.target.value));
                    }}
                  />
                </label>
              </div>
            )}
            <p className="hint">
              {source ? (
                <>录音时长 {(duration ?? length).toFixed(1)} 秒</>
              ) : (
                <>
                  所选 {Math.max(0, length).toFixed(1)} 秒
                  {duration !== null ? ` · 文件时长 ${duration.toFixed(1)} 秒` : ""}
                  。两处时间均以秒填写，例如 1 分 10 秒填 70。
                </>
              )}
            </p>
            <button
              type="button"
              disabled={Boolean(hint)}
              onClick={() => {
                if (preview.current) {
                  preview.current.currentTime = start;
                  void preview.current
                    .play()
                    .catch(() => setError("无法播放此格式，请更换文件或浏览器。"));
                }
              }}
            >
              {source ? "试听录音" : "试听选段"}
            </button>
          </section>
        )}
        {hint && <output className="hint">{hint}</output>}
        {error && <p role="alert">{error}</p>}
        <button
          type="button"
          className="primary"
          disabled={!ready || uploading || Boolean(extractionUnavailable)}
          onClick={() => void upload()}
        >
          {uploading
            ? phase === "local"
              ? `本地提取${fastExtraction ? "（快速）" : "（兼容）"} ${clipProgress.toFixed(1)} / ${length.toFixed(1)} 秒…`
              : phase === "full"
                ? "正在上传原文件…"
                : source
                  ? "正在上传录音…"
                  : "正在上传短片段…"
            : source
              ? "使用这段录音"
              : "截取并使用"}
        </button>
        {file && !recording && !source && (
          <p className="hint">
            {fastLocalClipAvailable()
              ? "本地快速提取，无需等待选段播放完毕。只上传提取出的短音频。"
              : "当前使用兼容提取，约需选段本身的时长，请保持页面在前台。通过 HTTPS 使用新版 Chrome 可尝试快速提取。只上传短音频。"}
          </p>
        )}
        {extractionUnavailable && file && <p className="hint">{extractionUnavailable}</p>}
        {error && file && !source && !uploading && fastLocalClipAvailable() && (
          <button type="button" disabled={!ready} onClick={() => void upload(false, true)}>
            改用兼容提取（约需 {length.toFixed(1)} 秒，只上传短音频）
          </button>
        )}
        {(extractionUnavailable || error) && file && !uploading && (
          <>
            <button
              type="button"
              disabled={!ready || file.size > 200 * 1024 * 1024}
              onClick={() => void upload(true)}
            >
              仍上传整段并由服务器截取（{(file.size / 1024 / 1024).toFixed(1)} MiB）
            </button>
            <p className="hint">
              这是主动选择的备用方式，会发送整个源文件，弱网可能很慢；整段上传最大 200 MiB。
            </p>
          </>
        )}
        {uploading && phase !== "local" && (
          <UploadStatus
            progress={uploadProgress}
            label={source ? "源录音" : phase === "full" ? "原文件" : "短片段"}
          />
        )}
        {uploading && (
          <button type="button" onClick={cancelUpload}>
            取消本次处理
          </button>
        )}
        {!file && !recording && !requesting && (
          <p className="hint">
            {source
              ? "点击开始录音，结束后可试听、重录或使用。"
              : "先选择文件，或切到现场录音录制一段参考声音。"}
          </p>
        )}
      </dialog>
    </div>
  );
}
