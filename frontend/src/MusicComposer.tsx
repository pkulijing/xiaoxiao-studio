import { useEffect, useState } from "react";
import { type Job, request } from "./api";
import { PromptOptimizer } from "./PromptOptimizer";
import { type JobPayload, readStored } from "./storage";

type Draft = {
  mode: "song" | "instrumental";
  prompt: string;
  lyrics: string;
  seconds: number;
  seed: string;
  bpm: number;
  language: string;
  key: string;
  signature: string;
};
const exampleLyrics =
  "[Intro]\n[Verse]\n晚风经过小街口\n灯光落在你肩头\n把今天的烦恼放下\n沿着月色慢慢走\n[Chorus]\n让这首歌陪着你\n穿过人海和四季\n每个平凡的日子里\n都有微光在心底\n[Outro]";
const initial: Draft = {
  mode: "song",
  prompt:
    "Warm acoustic Mandarin pop, gentle expressive female vocal, acoustic guitar and soft piano, relaxed drums, uplifting chorus, natural ending.",
  lyrics: exampleLyrics,
  seconds: 60,
  seed: "",
  bpm: 100,
  language: "zh",
  key: "C major",
  signature: "4",
};

export function MusicComposer({
  csrf = null,
  disabled,
  onSubmit,
  reuse,
  onReuseApplied,
}: {
  csrf?: string | null;
  disabled: boolean;
  onSubmit: (payload: JobPayload) => Promise<void>;
  reuse?: Job | null;
  onReuseApplied?: () => void;
}) {
  const [draft, setDraft] = useState<Draft>(
    () => readStored<Draft>("studio-music-draft") ?? initial,
  );
  const [capability, setCapability] = useState<{ available: boolean; reason?: string } | null>(
    null,
  );
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    void retry;
    const controller = new AbortController();
    let current = true;
    setCapability(null);
    request<{ available: boolean; reason?: string }>("/music/capabilities", null, {
      signal: controller.signal,
    })
      .then((value) => {
        if (current) setCapability(value);
      })
      .catch((error: unknown) => {
        if (current)
          setCapability({
            available: false,
            reason: error instanceof Error ? error.message : "音乐模型暂不可用",
          });
      });
    return () => {
      current = false;
      controller.abort();
    };
  }, [retry]);
  useEffect(() => {
    if (reuse?.workflow === "music") {
      setDraft({
        mode: reuse.music_mode ?? "song",
        prompt: reuse.prompt,
        lyrics: reuse.lyrics ?? "",
        seconds: reuse.music_seconds ?? 60,
        seed: String(reuse.seed),
        bpm: reuse.bpm ?? 120,
        language: reuse.music_language ?? "zh",
        key: reuse.music_key ?? "C major",
        signature: reuse.music_timesignature ?? "4",
      });
      onReuseApplied?.();
    }
  }, [reuse, onReuseApplied]);
  useEffect(() => {
    localStorage.setItem("studio-music-draft", JSON.stringify(draft));
  }, [draft]);
  const update = (value: Partial<Draft>) => setDraft((old) => ({ ...old, ...value }));
  return (
    <section className="panel composer" aria-label="音乐创作">
      <h2>写一首自己的歌</h2>
      <p className="workflow-note">
        ACE-Step 1.5 XL-SFT · 本地生成。描述曲风和乐器，填写歌词，或制作一段纯音乐。
      </p>
      <nav className="tabs" aria-label="音乐模式">
        <button
          type="button"
          aria-pressed={draft.mode === "song"}
          onClick={() => update({ mode: "song" })}
        >
          歌曲
        </button>
        <button
          type="button"
          aria-pressed={draft.mode === "instrumental"}
          onClick={() => update({ mode: "instrumental" })}
        >
          纯音乐
        </button>
      </nav>
      {!capability && <output>正在检查音乐模型…</output>}
      {capability && !capability.available && (
        <div role="alert">
          <p>{capability.reason || "音乐模型尚未准备"}</p>
          <button type="button" onClick={() => setRetry((value) => value + 1)}>
            重新检查模型
          </button>
        </div>
      )}
      <form
        onSubmit={(event) => {
          event.preventDefault();
          if (disabled || !capability?.available) return;
          void onSubmit({
            id: "",
            workflow: "music",
            prompt: draft.prompt.trim(),
            music_mode: draft.mode,
            lyrics: draft.mode === "song" ? draft.lyrics : "",
            music_seconds: draft.seconds,
            seed: draft.seed.trim() ? Number(draft.seed) : null,
            bpm: draft.bpm,
            music_language: draft.language,
            music_key: draft.key,
            music_timesignature: draft.signature,
            aspect: "square",
            target_id: null,
            reference_id: null,
            fast: false,
          });
        }}
      >
        <label htmlFor="music-style">音乐风格</label>
        <textarea
          id="music-style"
          required
          maxLength={2000}
          rows={4}
          value={draft.prompt}
          onChange={(event) => update({ prompt: event.target.value })}
        />
        <p className="hint">
          可描述曲风、乐器、人声、氛围和段落变化；英文风格描述也适用于中文歌曲。
        </p>
        <PromptOptimizer
          id="music-style"
          label="音乐风格"
          value={draft.prompt}
          onChange={(prompt) => update({ prompt })}
          task="music"
          model="ace_step"
          csrf={csrf}
          disabled={disabled}
          parameters={{
            music_mode: draft.mode,
            seconds: draft.seconds,
            bpm: draft.bpm,
            language: draft.language,
            music_key: draft.key,
            signature: draft.signature,
          }}
          contextKey={draft.lyrics}
        />
        {draft.mode === "song" && (
          <>
            <label htmlFor="music-lyrics">歌词</label>
            <textarea
              id="music-lyrics"
              required
              maxLength={6000}
              rows={10}
              value={draft.lyrics}
              onChange={(event) => update({ lyrics: event.target.value })}
            />
            <p className="hint">
              用 [Verse]、[Chorus]、[Outro] 标记段落。歌词应与所选时长相称，模型可能漏字或改变唱法。
            </p>
          </>
        )}
        <label htmlFor="music-duration">音乐时长（秒）</label>
        <input
          id="music-duration"
          type="number"
          required
          min={30}
          max={180}
          step={1}
          value={draft.seconds}
          onChange={(event) => update({ seconds: Number(event.target.value) })}
        />
        <details>
          <summary>高级设置</summary>
          <label htmlFor="music-seed">随机种子（留空随机）</label>
          <input
            id="music-seed"
            type="number"
            min={0}
            max={4294967295}
            step={1}
            value={draft.seed}
            onChange={(event) => update({ seed: event.target.value })}
          />
          <label htmlFor="music-bpm">BPM</label>
          <input
            id="music-bpm"
            type="number"
            required
            min={10}
            max={300}
            step={1}
            value={draft.bpm}
            onChange={(event) => update({ bpm: Number(event.target.value) })}
          />
          {draft.mode === "song" && (
            <>
              <label htmlFor="music-language">演唱语言</label>
              <select
                id="music-language"
                value={draft.language}
                onChange={(event) => update({ language: event.target.value })}
              >
                <option value="zh">普通话</option>
                <option value="yue">粤语</option>
                <option value="en">英语</option>
                <option value="ja">日语</option>
                <option value="ko">韩语</option>
                <option value="unknown">其他／混合</option>
              </select>
            </>
          )}
          <label htmlFor="music-key">调性</label>
          <select
            id="music-key"
            value={draft.key}
            onChange={(event) => update({ key: event.target.value })}
          >
            {[
              "C",
              "C#",
              "Db",
              "D",
              "D#",
              "Eb",
              "E",
              "F",
              "F#",
              "Gb",
              "G",
              "G#",
              "Ab",
              "A",
              "A#",
              "Bb",
              "B",
            ].flatMap((note) =>
              ["major", "minor"].map((quality) => (
                <option key={`${note} ${quality}`} value={`${note} ${quality}`}>
                  {note} {quality === "major" ? "大调" : "小调"}
                </option>
              )),
            )}
          </select>
          <label htmlFor="music-signature">拍号</label>
          <select
            id="music-signature"
            value={draft.signature}
            onChange={(event) => update({ signature: event.target.value })}
          >
            <option value="2">2/4</option>
            <option value="3">3/4</option>
            <option value="4">4/4</option>
            <option value="6">6/8</option>
          </select>
        </details>
        <p className="hint">
          生成期间可离开页面，完成后在最近作品中试听和下载 WAV。首次加载模型需要更久。
        </p>
        <button type="submit" className="primary" disabled={disabled || !capability?.available}>
          {disabled ? "正在提交…" : "生成音乐"}
        </button>
      </form>
    </section>
  );
}
