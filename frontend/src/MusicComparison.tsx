import { useEffect, useState } from "react";
import { AudioPlayer } from "./AudioPlayer";
import { type ImageFile, type Job, type MusicModel, request } from "./api";
import { MusicRating } from "./MusicRating";
import { MusicReviewSummary } from "./MusicReviewSummary";
import type { JobPayload } from "./storage";

type Case = {
  id: string;
  label: string;
  prompt: string;
  lyrics: string;
  music_seconds: number;
  source_page: string;
  source_audio: string;
  suno_version: string;
  seeds: number[];
  unknown: string[];
  reference_file: ImageFile;
  reference_info: { duration: number; codec: string; sample_rate: number };
  reference_matched_file?: ImageFile;
  reference_analysis?: { gain_db: number; integrated_lufs: number };
};
type Comparison = { available: boolean; reason?: string; case?: Case; jobs: Job[] };
export function MusicComparison({
  models,
  disabled,
  onSubmit,
  csrf,
}: {
  models: MusicModel[];
  disabled: boolean;
  onSubmit: (payload: JobPayload) => Promise<void>;
  csrf: string | null;
}) {
  const [data, setData] = useState<Comparison | null>(null);
  const [error, setError] = useState("");
  const [reveal, setReveal] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    let current = true;
    let pending = false;
    const refresh = async () => {
      if (pending) return;
      pending = true;
      try {
        const value = await request<Comparison>("/music/comparison", null, {
          signal: controller.signal,
        });
        if (current) {
          setData(value);
          setError("");
        }
      } catch (failure) {
        if (current) setError(failure instanceof Error ? failure.message : "读取失败");
      } finally {
        pending = false;
      }
    };
    void revision;
    void refresh();
    const timer = window.setInterval(() => void refresh(), 5000);
    return () => {
      current = false;
      controller.abort();
      window.clearInterval(timer);
    };
  }, [revision]);
  const sample = data?.case;
  if (!sample)
    return (
      <section aria-label="模型对比">
        <h3>模型对比</h3>
        <output>{error || data?.reason || "正在读取公开案例…"}</output>
      </section>
    );
  return (
    <section className="music-comparison" aria-label="模型对比">
      <h3>同一要求，听听五种结果</h3>
      <p>
        {sample.label} · Suno {sample.suno_version} · 公开原始音频{" "}
        {sample.reference_info.duration.toFixed(1)}秒
      </p>
      <AudioPlayer releaseOnPause id={sample.reference_file.id} label="Suno公开参考" />
      {sample.reference_matched_file && (
        <>
          <p>Suno音量匹配版</p>
          <AudioPlayer
            releaseOnPause
            id={sample.reference_matched_file.id}
            label="Suno音量匹配参考"
          />
        </>
      )}
      <p>
        <a href={sample.source_page} target="_blank" rel="noreferrer">
          公开案例来源
        </a>{" "}
        · <a href={`/api/files/${sample.reference_file.id}?download=true`}>下载Suno原始MP3</a>
      </p>
      <p className="hint">
        统一使用下面的风格与完整歌词。Suno未知项：{sample.unknown.join("、")}
        。公开精选样本不能用于比较成功率。
      </p>
      <details>
        <summary>查看共同输入与实验设置</summary>
        <p>{sample.prompt}</p>
        <pre className="music-lyrics">{sample.lyrics}</pre>
        <p>
          各本地模型生成3条，目标{sample.music_seconds}
          秒；保留各模型原生采样参数。ACE-Step另有默认120 BPM、C大调、4/4控制，公开Suno设置未知。
        </p>
      </details>
      <div className="compare-grid">
        {models.map((model) => (
          <div className="compare-card" key={model.id}>
            <h4>{model.label}</h4>
            <p className="hint">
              {model.precision} · {model.available ? "可生成" : model.reason}
            </p>
            {sample.seeds.map((seed) => {
              const previous = data.jobs.find(
                (job) =>
                  job.music_engine === model.id &&
                  job.seed === seed &&
                  job.status !== "failed" &&
                  job.status !== "deleted",
              );
              return (
                <button
                  type="button"
                  key={seed}
                  disabled={disabled || busy !== null || !model.available || Boolean(previous)}
                  onClick={async () => {
                    setBusy(`${model.id}-${seed}`);
                    setError("");
                    try {
                      await onSubmit({
                        id: "",
                        workflow: "music",
                        music_engine: model.id,
                        comparison_case: sample.id,
                        prompt: sample.prompt,
                        lyrics: sample.lyrics,
                        music_mode: "song",
                        music_seconds: sample.music_seconds,
                        seed,
                        music_language: "zh",
                        bpm: 120,
                        music_key: "C major",
                        music_timesignature: "4",
                        aspect: "square",
                        target_id: null,
                        reference_id: null,
                        fast: false,
                      });
                      setRevision((value) => value + 1);
                    } catch (failure) {
                      setError(failure instanceof Error ? failure.message : "提交失败");
                    } finally {
                      setBusy(null);
                    }
                  }}
                >
                  {previous
                    ? `${seed} · ${previous.status === "completed" ? "已生成" : "已提交"}`
                    : `生成 ${model.label} · seed ${seed}`}
                </button>
              );
            })}
          </div>
        ))}
      </div>
      {error && <p role="alert">{error}</p>}
      <MusicReviewSummary csrf={csrf} />
      <h4>本地样本试听</h4>
      <label>
        <input
          type="checkbox"
          checked={reveal}
          onChange={(event) => setReveal(event.target.checked)}
        />
        显示模型和参数
      </label>
      <p className="hint">
        先听原始版，再用线性增益匹配版比较。匹配只调整音量，不修复、不压缩；频谱用于诊断，不代表听感评分。
      </p>
      <div className="compare-grid">
        {[...data.jobs]
          .sort((a, b) => a.id.localeCompare(b.id))
          .map((job) => {
            const raw = job.outputs.find(
              (file) => file.id === job.music_source_id && !file.deleted,
            );
            const metrics = job.music_analysis;
            const valid =
              metrics &&
              [metrics.matched_id, metrics.spectrum_id].every((id) =>
                job.outputs.some((file) => file.id === id && !file.deleted),
              );
            return (
              <article className="compare-card" key={job.id}>
                <h4>样本 {job.id.slice(0, 6)}</h4>
                {reveal && (
                  <p>
                    {job.music_model} · {job.music_precision} · seed {job.seed}
                  </p>
                )}
                <p>
                  {job.status === "completed" ? "生成完成" : job.status}
                  {job.error && ` · ${job.error}`}
                </p>
                {job.status === "failed" && job.error?.startsWith("生成结果无法读取") && (
                  <button
                    type="button"
                    disabled={busy !== null}
                    onClick={async () => {
                      setBusy(job.id);
                      setError("");
                      try {
                        await request(`/music/comparison/${job.id}/recover`, csrf, {
                          method: "POST",
                        });
                        setRevision((value) => value + 1);
                      } catch (failure) {
                        setError(failure instanceof Error ? failure.message : "重新校验失败");
                      } finally {
                        setBusy(null);
                      }
                    }}
                  >
                    重新校验已有音频
                  </button>
                )}
                {raw && (
                  <>
                    <AudioPlayer
                      releaseOnPause
                      id={raw.id}
                      label={`原始样本 ${job.id.slice(0, 6)}`}
                    />
                    <a href={`/api/files/${raw.id}?download=true`}>下载原始WAV</a>
                  </>
                )}
                {raw && !valid && (
                  <button
                    type="button"
                    disabled={busy !== null}
                    onClick={async () => {
                      setBusy(job.id);
                      setError("");
                      try {
                        await request(`/music/comparison/${job.id}/analyze`, csrf, {
                          method: "POST",
                        });
                        setRevision((value) => value + 1);
                      } catch (failure) {
                        setError(failure instanceof Error ? failure.message : "分析失败");
                      } finally {
                        setBusy(null);
                      }
                    }}
                  >
                    准备音量匹配试听与频谱
                  </button>
                )}
                {valid && metrics && (
                  <>
                    <p>
                      音量匹配版 · 增益 {metrics.gain_db.toFixed(1)} dB · 预计
                      {(metrics.integrated_lufs + metrics.gain_db).toFixed(1)} LUFS（受峰值限制）
                    </p>
                    <AudioPlayer
                      releaseOnPause
                      id={metrics.matched_id}
                      label={`音量匹配样本 ${job.id.slice(0, 6)}`}
                    />
                    <a href={`/api/files/${metrics.matched_id}?download=true`}>下载匹配版WAV</a>
                    <details>
                      <summary>查看音频诊断</summary>
                      <p>
                        {metrics.duration.toFixed(2)}秒 · {metrics.sample_rate} Hz ·{" "}
                        {metrics.integrated_lufs} LUFS · 真峰值 {metrics.true_peak_dbtp} dBTP
                      </p>
                      <img
                        src={`/api/files/${metrics.spectrum_id}`}
                        alt={`样本${job.id.slice(0, 6)}频谱`}
                        loading="lazy"
                      />
                    </details>
                  </>
                )}
                {raw && (
                  <MusicRating
                    job={job}
                    csrf={csrf}
                    saved={() => setRevision((value) => value + 1)}
                  />
                )}
              </article>
            );
          })}
      </div>
    </section>
  );
}
