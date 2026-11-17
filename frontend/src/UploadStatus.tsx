import type { UploadProgress } from "./mediaUpload";

export function UploadStatus({ progress, label }: { progress: UploadProgress; label: string }) {
  return (
    <div className="upload-progress">
      <output aria-label={`${label}上传状态`}>
        {progress.phase === "processing"
          ? "100%，文件已传输，服务器处理中…"
          : `正在上传${label}：${progress.percent === null ? "等待传输进度…" : `${progress.percent}%`}`}
      </output>
      <progress aria-label={`${label}上传进度`} max={100} value={progress.percent ?? undefined} />
      {progress.phase === "upload" && (
        <small className="muted">慢速上传可继续等待，也可以取消。</small>
      )}
    </div>
  );
}
