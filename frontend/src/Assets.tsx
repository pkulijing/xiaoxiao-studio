import { useEffect, useId, useRef, useState } from "react";
import {
  type DeleteResult,
  type ImageFile,
  isAudio,
  type Origin,
  type OriginFilter,
  type OriginResult,
  request,
} from "./api";
import "./assets.css";
import { AudioPlayer } from "./AudioPlayer";
import { initialUploadProgress, type UploadProgress, uploadMedia } from "./mediaUpload";
import { OriginOptions, useOriginScope } from "./OriginScope";
import { ResultNaming } from "./ResultNaming";
import { UploadStatus } from "./UploadStatus";

export type Asset = ImageFile & {
  source: "input" | "output";
  available: boolean;
  job_ids: string[];
  can_delete: boolean;
  delete_reason: string | null;
};
type AssetPage = { assets: Asset[]; total: number; page: number; page_size: number };
type Props = {
  csrf: string | null;
  onSelect?: (image: ImageFile) => void;
  onClose?: () => void;
  onOpenJob?: (id: string) => void;
  onChanged?: (deletedId?: string) => void;
  revision?: number;
  selectionType?: "image" | "video" | "audio";
};

export function Assets({
  csrf,
  onSelect,
  onClose,
  onOpenJob,
  onChanged,
  revision = 0,
  selectionType = "image",
}: Props) {
  const selecting = Boolean(onSelect);
  const { origin, setOrigin } = useOriginScope();
  const [originResults, setOriginResults] = useState<OriginResult[]>([]);
  const [page, setPage] = useState(1);
  const [query, setQuery] = useState("");
  const [mediaType, setMediaType] = useState("");
  const [source, setSource] = useState("");
  const [data, setData] = useState<AssetPage | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [actionError, setActionError] = useState("");
  const [busy, setBusy] = useState(false);
  const [uploadProgress, setUploadProgress] = useState<UploadProgress | null>(null);
  const uploadController = useRef<AbortController | null>(null);
  const [refresh, setRefresh] = useState(0);
  const [selected, setSelected] = useState<string[]>([]);
  const [results, setResults] = useState<DeleteResult[]>([]);
  const deleted = useRef(new Set<string>());
  const dialog = useRef<HTMLDialogElement>(null);
  const alive = useRef(false);
  const close = useRef(onClose);
  close.current = onClose;
  const id = useId();
  const deletableSelected = selected.filter((id) =>
    data?.assets.some(
      (asset) =>
        asset.id === id && asset.can_delete && !isAudio(asset) && asset.media_type !== "video/mp4",
    ),
  );

  useEffect(() => {
    void page;
    void query;
    void source;
    void mediaType;
    void origin;
    setSelected([]);
  }, [page, query, source, mediaType, origin]);
  useEffect(() => {
    const visible = new Set(data?.assets.map((asset) => asset.id) ?? []);
    setSelected((old) => {
      const remaining = old.filter((id) => visible.has(id));
      return remaining.length === old.length ? old : remaining;
    });
  }, [data]);

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      uploadController.current?.abort();
      uploadController.current = null;
    };
  }, []);
  useEffect(() => {
    if (!selecting) return;
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const overflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    dialog.current?.querySelector<HTMLElement>("button")?.focus();
    const keyboard = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        close.current?.();
      }
      if (event.key !== "Tab") return;
      const nodes = Array.from(
        dialog.current?.querySelectorAll<HTMLElement>(
          "button:not(:disabled), a[href], input:not(:disabled), select:not(:disabled), video[controls], audio[controls]",
        ) ?? [],
      );
      const first = nodes[0];
      const last = nodes.at(-1);
      if (
        event.shiftKey &&
        (document.activeElement === first || !dialog.current?.contains(document.activeElement))
      ) {
        event.preventDefault();
        last?.focus();
      } else if (
        !event.shiftKey &&
        (document.activeElement === last || !dialog.current?.contains(document.activeElement))
      ) {
        event.preventDefault();
        first?.focus();
      }
    };
    document.addEventListener("keydown", keyboard);
    return () => {
      document.removeEventListener("keydown", keyboard);
      document.body.style.overflow = overflow;
      previous?.focus();
    };
  }, [selecting]);

  useEffect(() => {
    // 外部资产变更与显式刷新均使当前查询失效。
    void revision;
    void refresh;
    const controller = new AbortController();
    let current = true;
    setLoading(true);
    setLoadError("");
    const params = new URLSearchParams({ page: String(page), page_size: "24" });
    params.set("origin", origin);
    if (query.trim()) params.set("query", query.trim());
    if (selecting || mediaType) params.set("media_type", selecting ? selectionType : mediaType);
    if (source) params.set("source", source);
    void request<AssetPage>(`/assets?${params}`, null, { signal: controller.signal })
      .then((result) => {
        if (!current) return;
        const lastPage = Math.max(1, Math.ceil(result.total / 24));
        if (page > lastPage) {
          setPage(lastPage);
          return;
        }
        setData({
          ...result,
          assets: result.assets.filter((asset) => !deleted.current.has(asset.id)),
        });
      })
      .catch((error: unknown) => {
        if (current) setLoadError(error instanceof Error ? error.message : "资产加载失败");
      })
      .finally(() => {
        if (current) setLoading(false);
      });
    return () => {
      current = false;
      controller.abort();
    };
  }, [page, query, source, mediaType, selecting, selectionType, revision, refresh, origin]);

  async function moveSelected(next: Origin) {
    if (busy || !selected.length) return;
    setBusy(true);
    setActionError("");
    try {
      const result = await request<{ results: OriginResult[] }>("/origins", csrf, {
        method: "POST",
        body: JSON.stringify({ kind: "files", ids: selected, origin: next }),
      });
      onChanged?.();
      if (!alive.current) return;
      setOriginResults(result.results);
      const moved = new Set(
        result.results.filter((item) => item.status === "changed").map((item) => item.id),
      );
      setSelected((old) => old.filter((item) => !moved.has(item)));
      setRefresh((value) => value + 1);
    } catch (error) {
      if (alive.current) setActionError(error instanceof Error ? error.message : "分类失败");
    } finally {
      if (alive.current) setBusy(false);
    }
  }

  async function select(asset: Asset) {
    if (
      busy ||
      !asset.available ||
      asset.deleted ||
      (selectionType === "audio"
        ? !isAudio(asset)
        : isAudio(asset) || (asset.media_type === "video/mp4") !== (selectionType === "video"))
    )
      return;
    setBusy(true);
    setActionError("");
    try {
      const image = await request<ImageFile>(
        `/files/${encodeURIComponent(asset.id)}/reuse${selectionType !== "image" ? `?media_type=${selectionType}` : ""}`,
        csrf,
        {
          method: "POST",
        },
      );
      if (alive.current) {
        onSelect?.(image);
      }
    } catch (error) {
      if (alive.current) setActionError(error instanceof Error ? error.message : "图片选择失败");
    } finally {
      if (alive.current) setBusy(false);
    }
  }
  async function remove(asset: Asset) {
    if (
      !asset.can_delete ||
      busy ||
      !window.confirm(`删除“${asset.name}”的电脑副本？此操作不可撤销。`)
    )
      return;
    setBusy(true);
    setActionError("");
    try {
      if (asset.media_type !== "video/mp4") {
        const result = await request<{ results: DeleteResult[] }>("/assets/delete", csrf, {
          method: "POST",
          body: JSON.stringify({ ids: [asset.id] }),
        });
        const item = result.results.find((item) => item.id === asset.id);
        if (!item?.deleted) throw new Error(item?.error || "图片未删除，请重试");
      } else {
        const result = await request<{ deleted: boolean }>(
          `/files/${encodeURIComponent(asset.id)}/delete`,
          csrf,
          { method: "POST" },
        );
        if (!result.deleted) throw new Error("文件未删除，请重试");
      }
      deleted.current.add(asset.id);
      onChanged?.(asset.id);
      if (alive.current) {
        setSelected((old) => old.filter((id) => id !== asset.id));
        setRefresh((value) => value + 1);
      }
    } catch (error) {
      if (alive.current) setActionError(error instanceof Error ? error.message : "清理失败");
    } finally {
      if (alive.current) setBusy(false);
    }
  }

  async function removeSelected() {
    if (
      busy ||
      !deletableSelected.length ||
      !window.confirm(`删除所选 ${deletableSelected.length} 张图片的电脑副本？此操作不可撤销。`)
    )
      return;
    setBusy(true);
    setActionError("");
    try {
      const result = await request<{ results: DeleteResult[] }>("/assets/delete", csrf, {
        method: "POST",
        body: JSON.stringify({ ids: deletableSelected }),
      });
      const successes = new Set(
        result.results.filter((item) => item.deleted).map((item) => item.id),
      );
      for (const item of successes) {
        deleted.current.add(item);
        onChanged?.(item);
      }
      if (!alive.current) return;
      setResults(result.results);
      setSelected((old) => old.filter((item) => !successes.has(item)));
      setData((old) =>
        old ? { ...old, assets: old.assets.filter((item) => !successes.has(item.id)) } : old,
      );
      setRefresh((value) => value + 1);
    } catch (error) {
      if (alive.current) setActionError(error instanceof Error ? error.message : "清理失败");
    } finally {
      if (alive.current) setBusy(false);
    }
  }

  async function uploadVideo(file: File | undefined) {
    if (!file || busy || uploadController.current) return;
    if (!/\.mp4$/i.test(file.name) || file.size > 20 * 1024 * 1024) {
      setActionError("请上传不超过 20 MiB 的 MP4 视频。");
      return;
    }
    const controller = new AbortController();
    uploadController.current = controller;
    setBusy(true);
    setActionError("");
    setUploadProgress(initialUploadProgress);
    const body = new FormData();
    body.append("file", file);
    try {
      const result = await uploadMedia(
        "/assets/video",
        body,
        csrf,
        controller.signal,
        (progress) => {
          if (uploadController.current === controller) setUploadProgress(progress);
        },
      );
      if (uploadController.current !== controller || controller.signal.aborted) return;
      setQuery("");
      setSource("input");
      setMediaType("video");
      setPage(1);
      setOrigin(result.origin ?? "user");
      setRefresh((value) => value + 1);
      onChanged?.();
    } catch (error) {
      if (uploadController.current === controller) {
        setActionError(
          controller.signal.aborted
            ? "上传已取消。"
            : error instanceof Error
              ? error.message
              : "上传失败，请重试。",
        );
      }
    } finally {
      if (uploadController.current === controller) {
        uploadController.current = null;
        setUploadProgress(null);
        setBusy(false);
      }
    }
  }

  const content = (
    <>
      <div className="assets-heading">
        <div>
          <h2 id={`${id}-title`}>
            {selecting
              ? selectionType === "audio"
                ? "选择历史音频"
                : selectionType === "video"
                  ? "选择历史视频"
                  : "选择历史图片"
              : "资产库"}
          </h2>
          <p>
            {selecting
              ? selectionType === "audio"
                ? "直接使用原音频，不创建副本。"
                : selectionType === "video"
                  ? "直接使用原视频，不创建副本。"
                  : "直接使用原图，不创建副本。"
              : "集中查看图片、视频、录音和生成结果。"}
          </p>
        </div>
        {onClose && (
          <button type="button" onClick={onClose}>
            关闭
          </button>
        )}
      </div>
      {!selecting && (
        <div className="panel">
          <label htmlFor={`${id}-video-upload`}>上传视频到资产库</label>
          <input
            id={`${id}-video-upload`}
            type="file"
            accept="video/mp4,.mp4"
            disabled={busy}
            onChange={(event) => {
              const file = event.currentTarget.files?.[0];
              event.currentTarget.value = "";
              void uploadVideo(file);
            }}
          />
          <p className="muted">MP4，最长 5 分钟、最大 20 MiB。保存为上传素材，不创建生成任务。</p>
          {uploadProgress && (
            <>
              <UploadStatus progress={uploadProgress} label="视频" />
              <button type="button" onClick={() => uploadController.current?.abort()}>
                取消上传
              </button>
            </>
          )}
        </div>
      )}
      {!selecting && (
        <ResultNaming
          csrf={csrf}
          revision={revision}
          onChanged={() => setRefresh((value) => value + 1)}
        />
      )}
      <div className="assets-filters">
        <label htmlFor={`${id}-origin`}>
          资源范围
          <select
            id={`${id}-origin`}
            value={origin}
            onChange={(event) => {
              setOrigin(event.target.value as OriginFilter);
              setPage(1);
            }}
          >
            <OriginOptions />
          </select>
        </label>
        <label htmlFor={`${id}-query`}>
          搜索文件名
          <input
            id={`${id}-query`}
            type="search"
            value={query}
            placeholder="输入文件名"
            onChange={(event) => {
              setQuery(event.target.value);
              setPage(1);
            }}
          />
        </label>
        {!selecting && (
          <label htmlFor={`${id}-type`}>
            资产类型
            <select
              id={`${id}-type`}
              value={mediaType}
              onChange={(event) => {
                setMediaType(event.target.value);
                setPage(1);
              }}
            >
              <option value="">全部类型</option>
              <option value="image">图片</option>
              <option value="video">视频</option>
              <option value="audio">音频</option>
            </select>
          </label>
        )}
        <label htmlFor={`${id}-source`}>
          资产来源
          <select
            id={`${id}-source`}
            value={source}
            onChange={(event) => {
              setSource(event.target.value);
              setPage(1);
            }}
          >
            <option value="">全部来源</option>
            <option value="input">上传</option>
            <option value="output">生成</option>
          </select>
        </label>
      </div>
      {actionError && <p role="alert">{actionError}</p>}
      {!selecting && (
        <div className="batch-actions">
          <button
            type="button"
            disabled={busy || loading || !data?.assets.length}
            onClick={() =>
              setSelected(
                data?.assets.filter((asset) => !asset.deleted).map((asset) => asset.id) ?? [],
              )
            }
          >
            全选当前页资源
          </button>
          <button
            type="button"
            disabled={busy || loading}
            onClick={() =>
              setSelected(
                data?.assets
                  .filter(
                    (asset) =>
                      !isAudio(asset) &&
                      asset.media_type !== "video/mp4" &&
                      asset.can_delete &&
                      !asset.deleted,
                  )
                  .map((asset) => asset.id) ?? [],
              )
            }
          >
            全选当前页图片
          </button>
          <button type="button" disabled={busy || !selected.length} onClick={() => setSelected([])}>
            取消选择
          </button>
          <button
            type="button"
            disabled={busy || loading || !selected.length}
            onClick={() => void moveSelected("development")}
          >
            移到开发测试
          </button>
          <button
            type="button"
            disabled={busy || loading || !selected.length}
            onClick={() => void moveSelected("user")}
          >
            移到我的资源
          </button>
          <button
            type="button"
            className="danger"
            disabled={busy || loading || !deletableSelected.length}
            onClick={() => void removeSelected()}
          >
            删除所选图片（{deletableSelected.length}）
          </button>
        </div>
      )}
      {originResults.length > 0 && (
        <section className="notice" aria-label="资源分类结果">
          <ul>
            {originResults.map((item) => (
              <li key={item.id}>
                {item.id}：
                {item.status === "changed" ? "分类已更新" : `未更新 · ${item.error || "请重试"}`}
              </li>
            ))}
          </ul>
        </section>
      )}
      {results.length > 0 && (
        <section className="notice" aria-label="图片删除结果">
          <ul>
            {results.map((item) => (
              <li key={item.id}>
                {data?.assets.find((asset) => asset.id === item.id)?.name || item.id}：
                {item.deleted ? "已删除" : `未删除 · ${item.error || "请重试"}`}
              </li>
            ))}
          </ul>
        </section>
      )}
      {loading ? (
        <output>正在加载资产…</output>
      ) : loadError ? (
        <div role="alert">
          <p>{loadError}</p>
          <button type="button" onClick={() => setRefresh((value) => value + 1)}>
            重试
          </button>
        </div>
      ) : data?.assets.length ? (
        <div className="assets-grid">
          {data.assets
            .filter(
              (asset) =>
                !selecting ||
                (selectionType === "audio"
                  ? isAudio(asset)
                  : !isAudio(asset) &&
                    (asset.media_type === "video/mp4") === (selectionType === "video")),
            )
            .map((asset) => {
              const url = `/api/files/${encodeURIComponent(asset.id)}`;
              const available = asset.available && !asset.deleted;
              return (
                <article className="asset-card" key={asset.id}>
                  {!selecting && (
                    <label className="check" htmlFor={`${id}-${asset.id}`}>
                      <input
                        id={`${id}-${asset.id}`}
                        type="checkbox"
                        aria-label={`勾选 ${asset.name}`}
                        disabled={busy || asset.deleted}
                        checked={selected.includes(asset.id)}
                        onChange={(event) =>
                          setSelected((old) =>
                            event.target.checked
                              ? [...old, asset.id]
                              : old.filter((item) => item !== asset.id),
                          )
                        }
                      />
                      选择资源
                    </label>
                  )}
                  {available ? (
                    isAudio(asset) ? (
                      <AudioPlayer id={asset.id} label={asset.name} />
                    ) : asset.media_type === "video/mp4" ? (
                      // biome-ignore lint/a11y/useMediaCaption: 生成视频暂无字幕转录，不能伪造字幕轨道。
                      <video
                        className="asset-media"
                        src={url}
                        controls
                        preload="metadata"
                        aria-label={asset.name}
                      />
                    ) : (
                      <a
                        href={url}
                        target="_blank"
                        rel="noreferrer"
                        aria-label={`预览 ${asset.name}`}
                      >
                        <img className="asset-media" src={url} alt={asset.name} loading="lazy" />
                      </a>
                    )
                  ) : (
                    <div className="asset-unavailable">文件不可用</div>
                  )}
                  <h3>{asset.name}</h3>
                  <p>
                    {asset.origin === "development" ? "开发测试 · " : "我的 · "}
                    {asset.source === "input" ? "上传" : "生成"}
                    {!isAudio(asset) && ` · ${asset.width} × ${asset.height}`}
                    {asset.duration != null ? ` · ${asset.duration} 秒` : ""}
                  </p>
                  {selecting ? (
                    <button
                      type="button"
                      disabled={!available || busy}
                      onClick={() => void select(asset)}
                      aria-label={`选择 ${asset.name}`}
                    >
                      {busy
                        ? "处理中…"
                        : selectionType === "audio"
                          ? "选择音频"
                          : selectionType === "video"
                            ? "选择视频"
                            : "选择图片"}
                    </button>
                  ) : (
                    <>
                      {available && (
                        <a className="button" href={`${url}?download=true`} download>
                          下载
                        </a>
                      )}
                      {asset.can_delete ? (
                        <button
                          type="button"
                          disabled={busy}
                          aria-label={`清理 ${asset.name}`}
                          onClick={() => void remove(asset)}
                        >
                          删除电脑副本
                        </button>
                      ) : (
                        <p className="asset-reason">
                          {asset.delete_reason || "此资产不能单独清理"}
                        </p>
                      )}
                      {asset.job_ids.length > 0 && (
                        <div className="asset-jobs">
                          {asset.job_ids.map((jobId) => (
                            <button
                              type="button"
                              key={jobId}
                              disabled={!onOpenJob}
                              onClick={() => onOpenJob?.(jobId)}
                              aria-label={`查看任务 ${jobId}`}
                            >
                              查看任务 {jobId.slice(0, 8)}
                            </button>
                          ))}
                        </div>
                      )}
                      {asset.source === "output" &&
                        asset.media_type === "video/mp4" &&
                        asset.job_ids.length > 0 && (
                          <p className="asset-reason">
                            请进入相关任务清理，可能同时清理任务的输入、输出和临时文件。
                          </p>
                        )}
                    </>
                  )}
                </article>
              );
            })}
        </div>
      ) : (
        <p>没有符合条件的资产</p>
      )}
      <nav className="assets-pagination" aria-label="资产分页">
        <button type="button" disabled={page <= 1} onClick={() => setPage((value) => value - 1)}>
          上一页
        </button>
        <span>
          第 {page} / {Math.max(1, Math.ceil((data?.total ?? 0) / 24))} 页 · 共 {data?.total ?? 0}{" "}
          项
        </span>
        <button
          type="button"
          disabled={!data || page * 24 >= data.total}
          onClick={() => setPage((value) => value + 1)}
        >
          下一页
        </button>
      </nav>
    </>
  );
  return selecting ? (
    <div className="assets-overlay">
      <dialog
        ref={dialog}
        open
        aria-modal="true"
        aria-labelledby={`${id}-title`}
        className="assets-dialog"
      >
        {content}
      </dialog>
    </div>
  ) : (
    <section className="assets-library" aria-labelledby={`${id}-title`}>
      {content}
    </section>
  );
}
