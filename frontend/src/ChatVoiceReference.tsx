import { useEffect, useRef, useState } from "react";
import { Assets } from "./Assets";
import { AudioPlayer } from "./AudioPlayer";
import { AudioReferenceMaker } from "./AudioReferenceMaker";
import { type ImageFile, isAudio, request } from "./api";
import { initialUploadProgress, type UploadProgress, uploadMedia } from "./mediaUpload";
import { UploadStatus } from "./UploadStatus";

export function ChatVoiceReference({
  csrf,
  idPrefix = "chat",
  referenceLabel = "聊天参考音",
  reference,
  text,
  disabled,
  onSelect,
  onText,
}: {
  csrf: string | null;
  idPrefix?: string;
  referenceLabel?: string;
  reference: ImageFile | null;
  text: string;
  disabled: boolean;
  onSelect: (file: ImageFile | null) => void;
  onText: (text: string) => void;
}) {
  const [picker, setPicker] = useState(false);
  const [maker, setMaker] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState<UploadProgress>(initialUploadProgress);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [retry, setRetry] = useState(0);
  const latest = useRef({ reference, text, onSelect, onText });
  latest.current = { reference, text, onSelect, onText };
  const upload = useRef<AbortController | null>(null);
  const durationOK =
    reference &&
    isAudio(reference) &&
    !reference.deleted &&
    typeof reference.duration === "number" &&
    reference.duration >= 0.3 &&
    reference.duration <= 30;
  useEffect(
    () => () => {
      const current = upload.current;
      upload.current = null;
      current?.abort();
    },
    [],
  );
  useEffect(() => {
    void retry;
    const abort = new AbortController();
    setLoading(false);
    setError("");
    if (!reference || !durationOK || latest.current.text.trim()) return () => abort.abort();
    const id = reference.id;
    setLoading(true);
    void request<{ text: string }>(`/files/${id}/transcript`, csrf, {
      method: "POST",
      signal: abort.signal,
    })
      .then((result) => {
        if (abort.signal.aborted || latest.current.reference?.id !== id) return;
        if (!result.text.trim() || result.text.length > 1000)
          throw new Error("参考文字为空或过长，请手工校正。");
        if (!latest.current.text.trim()) latest.current.onText(result.text);
      })
      .catch((reason) => {
        if (!abort.signal.aborted)
          setError(reason instanceof Error ? reason.message : "参考音识别失败，请手工填写准确文字");
      })
      .finally(() => {
        if (!abort.signal.aborted) setLoading(false);
      });
    return () => abort.abort();
  }, [reference, durationOK, csrf, retry]);

  async function choose(file: File | undefined) {
    if (!file || upload.current || disabled) return;
    if (!/\.(wav|mp3|flac)$/i.test(file.name) || file.size > 20 * 1024 * 1024) {
      setError("请选择20 MiB以内的 WAV、MP3 或 FLAC；视频或长素材可用制作参考音。");
      return;
    }
    const abort = new AbortController();
    upload.current = abort;
    setUploading(true);
    setUploadProgress(initialUploadProgress);
    setError("");
    try {
      const form = new FormData();
      form.append("file", file);
      const result = await uploadMedia("/files", form, csrf, abort.signal, (progress) => {
        if (upload.current === abort) setUploadProgress(progress);
      });
      if (upload.current === abort && !abort.signal.aborted) latest.current.onSelect(result);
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
      }
    }
  }
  return (
    <section aria-label={referenceLabel}>
      <label htmlFor={`${idPrefix}-reference-upload`}>上传声音参考</label>
      <input
        id={`${idPrefix}-reference-upload`}
        type="file"
        accept=".wav,.mp3,.flac,audio/wav,audio/mpeg,audio/flac"
        disabled={disabled || uploading}
        onChange={(event) => {
          void choose(event.target.files?.[0]);
          event.target.value = "";
        }}
      />
      <button type="button" disabled={disabled || uploading} onClick={() => setPicker(true)}>
        从资产库选择{referenceLabel}
      </button>
      <button type="button" disabled={disabled || uploading} onClick={() => setMaker(true)}>
        制作{referenceLabel}
      </button>
      <p className="hint">
        可直接选择已有录音或生成语音。推荐5–30秒，最长30秒；较长的本地音视频请先用“制作
        {referenceLabel}”截取。
      </p>
      {reference && (
        <>
          <p>{reference.name}</p>
          {!reference.deleted && isAudio(reference) && (
            <AudioPlayer id={reference.id} label={`${referenceLabel}试听`} />
          )}
          <button type="button" disabled={disabled || uploading} onClick={() => onSelect(null)}>
            移除{referenceLabel}
          </button>
        </>
      )}
      {reference && !durationOK && (
        <p role="alert">参考素材已删除、不是音频或超出0.3–30秒，请重新选择或截取。</p>
      )}
      <label htmlFor={`${idPrefix}-reference-text`}>参考音实际文字</label>
      <textarea
        id={`${idPrefix}-reference-text`}
        value={text}
        maxLength={1000}
        disabled={disabled || uploading}
        onChange={(event) => onText(event.target.value)}
        placeholder="选择素材后自动识别，可按录音校正。用于本地声音克隆，不作为人物设定。"
      />
      {loading && <output>正在识别参考音，您也可以手工填写。</output>}
      {uploading && (
        <>
          <UploadStatus progress={uploadProgress} label="声音参考" />
          <button type="button" onClick={() => upload.current?.abort()}>
            取消上传
          </button>
        </>
      )}
      {error && <p role="alert">{error}</p>}
      {reference && durationOK && !text.trim() && !loading && (
        <button type="button" disabled={disabled} onClick={() => setRetry((value) => value + 1)}>
          重试参考音识别
        </button>
      )}
      {picker && (
        <Assets
          csrf={csrf}
          selectionType="audio"
          revision={0}
          onClose={() => setPicker(false)}
          onSelect={(file) => {
            onSelect(file);
            setPicker(false);
          }}
        />
      )}
      {maker && (
        <AudioReferenceMaker
          csrf={csrf}
          onClose={() => setMaker(false)}
          onSelect={(file) => {
            onSelect(file);
            setMaker(false);
          }}
        />
      )}
    </section>
  );
}
