import { useEffect, useState } from "react";
import { request, type VideoModel } from "./api";

export const videoModelNames: Record<VideoModel, string> = {
  h3: "MiniMax H3 INT8",
  sulphur3_int8: "Sulphur-3 INT8（RL版）",
  flash_int8: "HyperFlow Flash INT8（实验）",
  flash_q8: "HyperFlow Flash Q8_0（实验）",
  flash_q4: "HyperFlow Flash Q4_K_M（实验）",
};
export function isFlashModel(model: VideoModel) {
  return model === "flash_int8" || model === "flash_q8" || model === "flash_q4";
}
type Capability = { id: VideoModel; available: boolean; reason?: string };

export function VideoOptions({
  model,
  steps,
  onModel,
  onSteps,
  onReady,
  workflow = "i2v",
  disabled = false,
}: {
  model: VideoModel;
  steps: number;
  onModel: (value: VideoModel) => void;
  onSteps: (value: number) => void;
  onReady: (value: boolean) => void;
  workflow?: "i2v" | "long_video";
  disabled?: boolean;
}) {
  const [models, setModels] = useState<Capability[] | null>(null);
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    void revision;
    const controller = new AbortController();
    setModels(null);
    setError("");
    request<{ models: Capability[] }>("/video/capabilities", null, { signal: controller.signal })
      .then((result) => {
        if (!controller.signal.aborted)
          setModels(Array.isArray(result.models) ? result.models : []);
      })
      .catch(() => {
        if (!controller.signal.aborted) setError("暂时无法核对视频后端，可稍后刷新状态。");
      });
    return () => controller.abort();
  }, [revision]);
  const selected = models?.find((row) => row.id === model);
  const ready = model === "h3" || selected?.available === true;
  useEffect(() => {
    void model;
    onReady(ready);
  }, [model, ready, onReady]);
  const modelId = workflow === "long_video" ? "long-video-model" : "video-model";
  return (
    <>
      <label htmlFor={modelId}>视频模型</label>
      <select
        id={modelId}
        value={model}
        disabled={disabled}
        onChange={(event) => onModel(event.target.value as VideoModel)}
      >
        {(Object.entries(videoModelNames) as [VideoModel, string][]).map(
          ([id, label]) =>
            (workflow !== "long_video" || !isFlashModel(id)) && (
              <option key={id} value={id}>
                {label}
              </option>
            ),
        )}
      </select>
      {isFlashModel(model) && (
        <>
          <label htmlFor="video-steps">Flash采样步数</label>
          <select
            id="video-steps"
            value={steps}
            disabled={disabled}
            onChange={(event) => onSteps(Number(event.target.value))}
          >
            <option value={4}>4 步 · 预览</option>
            <option value={6}>6 步 · 均衡</option>
            <option value={8}>8 步 · 质量</option>
          </select>
          <p className="hint">
            实验模型 · 5–8秒；人物与音画效果待对照验证。指定配音请使用语音生视频。
          </p>
          <p className="hint">
            <a
              href="https://huggingface.co/VideoRebirthAI/hyperflow-h3-flash/blob/main/LICENSE"
              target="_blank"
              rel="noreferrer"
            >
              MiniMax H3 模型许可
            </a>
            {" · "}
            <a
              href="https://github.com/Video-Rebirth/ComfyUI-HyperFlow-Flash"
              target="_blank"
              rel="noreferrer"
            >
              HyperFlow 节点（GPL-3.0）
            </a>
          </p>
        </>
      )}
      {model === "sulphur3_int8" && (
        <p className="hint">
          正式 RL 版 · INT8 ConvRot · 固定20步。复用 H3 音视频生成；指定配音请使用语音生视频。{" "}
          <a href="https://huggingface.co/SulphurAI/Sulphur-3" target="_blank" rel="noreferrer">
            模型说明与许可
          </a>
          {" · "}
          <a
            href="https://huggingface.co/n3k0d3v/Sulphur3-INT8-ConvRot"
            target="_blank"
            rel="noreferrer"
          >
            量化来源
          </a>
        </p>
      )}
      {model !== "h3" && (
        <>
          {!ready && (
            <p className="error-text">
              {error || selected?.reason || (models ? "该模型尚未就绪" : "正在核对模型状态…")}
            </p>
          )}
          <button
            type="button"
            className="quiet"
            disabled={disabled}
            onClick={() => setRevision((value) => value + 1)}
          >
            刷新模型状态
          </button>
        </>
      )}
    </>
  );
}
