import { useEffect, useRef, useState } from "react";
import { AudioPlayer } from "./AudioPlayer";
import { type ImageFile, request } from "./api";

export function AudioTools({ csrf, onChanged }: { csrf: string | null; onChanged?: () => void }) {
  const [mode, setMode] = useState<"convert" | "merge">("convert");
  const [files, setFiles] = useState<{ id: number; file: File }[]>([]);
  const sequence = useRef(0);
  const [format, setFormat] = useState("mp3");
  const [result, setResult] = useState<ImageFile | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const controller = useRef<AbortController | null>(null);
  useEffect(
    () => () => {
      controller.current?.abort();
      controller.current = null;
    },
    [],
  );
  function add(selected: File[]) {
    if (
      selected.some((file) => !(mode === "convert" ? /\.wav$/i : /\.(mp3|wav)$/i).test(file.name))
    ) {
      setError(mode === "convert" ? "请选择 WAV 文件。" : "请选择 MP3 或 WAV 文件。");
      return;
    }
    const next =
      mode === "convert" ? selected.slice(0, 1) : [...files.map((item) => item.file), ...selected];
    if (next.length > 20 || next.reduce((sum, file) => sum + file.size, 0) > 200 * 1024 * 1024) {
      setError("最多 20 个文件，输入文件合计不能超过 200 MiB。");
      return;
    }
    setFiles(next.map((file) => ({ id: ++sequence.current, file })));
    setError("");
    setResult(null);
  }
  function move(index: number, delta: number) {
    setFiles((current) => {
      const next = [...current];
      [next[index], next[index + delta]] = [next[index + delta], next[index]];
      return next;
    });
  }
  async function run() {
    if (controller.current) return;
    const abort = new AbortController();
    controller.current = abort;
    setBusy(true);
    setError("");
    setResult(null);
    const body = new FormData();
    for (const { file } of files) body.append(mode === "convert" ? "file" : "files", file);
    if (mode === "merge") body.append("output_format", format);
    try {
      const output = await request<ImageFile>(`/audio/tools/${mode}`, csrf, {
        method: "POST",
        body,
        signal: abort.signal,
      });
      if (controller.current !== abort || abort.signal.aborted) return;
      setResult(output);
      onChanged?.();
    } catch (reason) {
      if (controller.current === abort && !abort.signal.aborted)
        setError(reason instanceof Error ? reason.message : "音频处理失败，请重试。");
    } finally {
      if (controller.current === abort) {
        controller.current = null;
        setBusy(false);
      }
    }
  }
  return (
    <section className="panel composer" aria-label="音频工具">
      <h2>音频工具</h2>
      <p className="hint">
        直接转换与拼接，不调用模型。最多 20 个文件、合计 200 MiB、60 分钟；MP3 为 128 kbps。
      </p>
      <nav className="tabs" aria-label="音频工具模式">
        {(
          [
            ["convert", "WAV 转 MP3"],
            ["merge", "MP3 / WAV 合并"],
          ] as const
        ).map(([value, label]) => (
          <button
            key={value}
            type="button"
            disabled={busy}
            aria-pressed={mode === value}
            onClick={() => {
              setMode(value);
              setFiles([]);
              setResult(null);
              setError("");
            }}
          >
            {label}
          </button>
        ))}
      </nav>
      <label htmlFor="audio-tool-input">
        {mode === "convert" ? "选择 WAV 文件" : "添加 MP3 / WAV 文件"}
      </label>
      <input
        id="audio-tool-input"
        type="file"
        accept={mode === "convert" ? ".wav,audio/wav" : ".mp3,.wav,audio/mpeg,audio/wav"}
        multiple={mode === "merge"}
        disabled={busy}
        onChange={(event) => {
          add(Array.from(event.target.files ?? []));
          event.target.value = "";
        }}
      />
      <ol className="audio-tool-files">
        {files.map(({ id, file }, index) => (
          <li key={id}>
            <span>{file.name}</span>
            <div className="batch-actions">
              {mode === "merge" && (
                <>
                  <button
                    type="button"
                    disabled={busy || index === 0}
                    aria-label={`上移 ${file.name}`}
                    onClick={() => move(index, -1)}
                  >
                    上移
                  </button>
                  <button
                    type="button"
                    disabled={busy || index === files.length - 1}
                    aria-label={`下移 ${file.name}`}
                    onClick={() => move(index, 1)}
                  >
                    下移
                  </button>
                </>
              )}
              <button
                type="button"
                disabled={busy}
                aria-label={`移除 ${file.name}`}
                onClick={() => setFiles((current) => current.filter((item) => item.id !== id))}
              >
                移除
              </button>
            </div>
          </li>
        ))}
      </ol>
      {mode === "merge" && (
        <>
          <p className="hint">按列表顺序依次拼接，不叠加、不加间隔，统一为 44.1 kHz 立体声。</p>
          <label htmlFor="audio-tool-format">合并输出格式</label>
          <select
            id="audio-tool-format"
            value={format}
            disabled={busy}
            onChange={(event) => setFormat(event.target.value)}
          >
            <option value="mp3">MP3（体积小）</option>
            <option value="wav">WAV（无损）</option>
          </select>
        </>
      )}
      <div className="batch-actions">
        <button
          type="button"
          className="primary"
          disabled={busy || files.length < (mode === "convert" ? 1 : 2)}
          onClick={() => void run()}
        >
          {busy ? "正在处理…" : mode === "convert" ? "转换为 MP3" : "按顺序合并"}
        </button>
        {busy && (
          <button
            type="button"
            onClick={() => {
              controller.current?.abort();
              controller.current = null;
              setBusy(false);
              setError("已取消，可以重新处理。");
            }}
          >
            取消
          </button>
        )}
      </div>
      {error && (
        <p role="alert" className="error-text">
          {error}
        </p>
      )}
      {result && (
        <div className="audio-tool-result">
          <p>{result.name}</p>
          <AudioPlayer id={result.id} label="音频工具结果" />
          <a href={`/api/files/${encodeURIComponent(result.id)}?download=true`}>
            下载 {result.name} ↓
          </a>
        </div>
      )}
      <p className="hint">原文件保留。处理结果也可在资产库的音频中找到。</p>
    </section>
  );
}
