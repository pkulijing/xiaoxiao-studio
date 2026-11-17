import { useEffect, useRef, useState } from "react";
import { request } from "./api";
import "./quark.css";

type Item = { fid: string; name: string; size: number | null; is_dir: boolean };
type LibraryFile = { id: string; name: string; size: number; source_id: string };
type Source = { id: string; title: string; url: string };
type Task = {
  id: string;
  kind: string;
  status: string;
  message: string;
  notice?: string;
  percent?: number;
  authorization_url?: string;
  source_id?: string;
  result: {
    items?: Item[];
    source_id?: string;
    title?: string;
    parent_fid?: string;
    page?: number;
    has_more?: boolean;
    path?: string;
    connected?: boolean;
    errors?: { fid: string; message: string }[];
  };
};
type Snapshot = { installed: boolean; tasks: Task[]; sources: Source[]; files: LibraryFile[] };
const active = (task: Task) => task.status === "queued" || task.status === "running";
const names: Record<string, string> = {
  share: "查看分享",
  browse: "浏览网盘",
  save: "云端转存",
  download: "下载资料",
  login: "连接账号",
  account: "检查账号",
};
function bytes(size: number | null) {
  if (size === null) return "大小未知";
  if (size < 1024) return `${size} B`;
  if (size < 1024 ** 2) return `${(size / 1024).toFixed(1)} KB`;
  if (size < 1024 ** 3) return `${(size / 1024 ** 2).toFixed(1)} MB`;
  return `${(size / 1024 ** 3).toFixed(2)} GB`;
}

export function QuarkLibrary({ csrf }: { csrf: string | null }) {
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [url, setUrl] = useState("");
  const [passcode, setPasscode] = useState("");
  const [token, setToken] = useState("");
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [listingId, setListingId] = useState<string | null>(null);
  const [selected, setSelected] = useState<string[]>([]);
  const [trail, setTrail] = useState<{ fid: string; name: string }[]>([]);
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const refresh = async () => {
      try {
        const value = await request<Snapshot>("/quark", null, { signal: controller.signal });
        if (!controller.signal.aborted) {
          setSnapshot(value);
          timer = setTimeout(refresh, value.tasks.some(active) ? 1000 : 5000);
        }
      } catch (error) {
        if (!controller.signal.aborted) {
          setError(error instanceof Error ? error.message : "连接失败");
          timer = setTimeout(refresh, 5000);
        }
      }
    };
    void refresh();
    return () => {
      alive.current = false;
      controller.abort();
      clearTimeout(timer);
    };
  }, []);

  const running = snapshot?.tasks.find(active);
  const busy = submitting || Boolean(running);
  const listing = snapshot?.tasks.find((task) => task.id === listingId);
  const completedListing = listing?.status === "completed" ? listing : null;
  const items = completedListing?.result.items ?? [];
  const latestConnection = snapshot?.tasks.find(
    (task) => (task.kind === "login" || task.kind === "account") && !active(task),
  );
  const connected = latestConnection?.result.connected;
  const lastAuth = snapshot?.tasks.find((task) => task.authorization_url);

  async function submit(kind: string, values: Record<string, unknown> = {}) {
    setSubmitting(true);
    setError("");
    try {
      const task = await request<Task>("/quark/tasks", csrf, {
        method: "POST",
        body: JSON.stringify({ kind, ...values }),
      });
      if (!alive.current) return;
      setSnapshot((old) => (old ? { ...old, tasks: [task, ...old.tasks] } : old));
      if (kind === "share" || kind === "browse") {
        setListingId(task.id);
        setSelected([]);
      }
    } catch (error) {
      if (alive.current) setError(error instanceof Error ? error.message : "操作失败");
    } finally {
      if (alive.current) setSubmitting(false);
    }
  }

  function browse(parent: string, sourceId = "", nextTrail = [{ fid: "0", name: "我的网盘" }]) {
    setTrail(nextTrail);
    void submit("browse", { parent_fid: parent, source_id: sourceId });
  }
  function openFolder(item: Item) {
    if (!completedListing) return;
    const next = [...trail, { fid: item.fid, name: item.name }];
    setTrail(next);
    if (completedListing.kind === "share") {
      const source = snapshot?.sources.find(
        (item) => item.id === completedListing.result.source_id,
      );
      if (source) void submit("share", { url: source.url, parent_fid: item.fid });
    } else browse(item.fid, completedListing.result.source_id, next);
  }

  return (
    <div className="quark-library">
      <section className="panel">
        <span className="eyebrow">LEARN FROM REFERENCES</span>
        <h2>参考资料</h2>
        <p>从夸克分享中挑选教程、说明和工作流，保存后随时研究。先看目录，再下载需要的文件。</p>
        {!snapshot && <output>正在连接资料库…</output>}
        {snapshot && !snapshot.installed && (
          <p role="alert">夸克工具尚未准备好，请按项目的夸克网盘使用说明安装官方 CLI。</p>
        )}
        {error && <p role="alert">{error}</p>}
        <div className="quark-toolbar">
          <strong>{connected ? "账号连接已验证" : "账号尚未验证"}</strong>
          <button
            type="button"
            disabled={busy || !snapshot?.installed}
            onClick={() => void submit("account")}
          >
            检查连接
          </button>
          <button
            type="button"
            disabled={busy || !snapshot?.installed}
            onClick={() => void submit("login")}
          >
            获取官方授权链接
          </button>
        </div>
        {lastAuth?.authorization_url && (
          <p>
            <a href={lastAuth.authorization_url} target="_blank" rel="noreferrer">
              打开夸克官方授权页
            </a>
            ，扫码后将授权码填入下方。链接过期时重新获取。
          </p>
        )}
        <form
          className="quark-toolbar"
          onSubmit={(event) => {
            event.preventDefault();
            const code = token.trim();
            setToken("");
            void submit("login", { token: code });
          }}
        >
          <label htmlFor="quark-token">授权码</label>
          <input
            id="quark-token"
            type="password"
            autoComplete="off"
            placeholder="仅在夸克官方授权后填写"
            value={token}
            onChange={(event) => setToken(event.target.value)}
          />
          <button type="submit" disabled={busy || !token.trim() || !snapshot?.installed}>
            完成绑定
          </button>
        </form>
      </section>

      <section className="panel">
        <h2>打开分享资料</h2>
        <form
          onSubmit={(event) => {
            event.preventDefault();
            setTrail([{ fid: "0", name: "分享根目录" }]);
            void submit("share", { url, passcode });
          }}
        >
          <label htmlFor="quark-share">夸克分享链接</label>
          <input
            id="quark-share"
            type="url"
            required
            placeholder="https://pan.quark.cn/s/…"
            value={url}
            onChange={(event) => setUrl(event.target.value)}
          />
          <label htmlFor="quark-passcode">提取码（可选）</label>
          <input
            id="quark-passcode"
            autoComplete="off"
            value={passcode}
            onChange={(event) => setPasscode(event.target.value)}
          />
          <div className="quark-toolbar">
            <button className="primary" type="submit" disabled={busy || !snapshot?.installed}>
              查看分享目录
            </button>
            <button
              type="button"
              disabled={busy || !snapshot?.installed}
              onClick={() => browse("0")}
            >
              浏览我的网盘
            </button>
          </div>
        </form>
        {listing && active(listing) && <output>正在读取目录…</output>}
        {completedListing && (
          <>
            <h3>{completedListing.result.title ?? "网盘目录"}</h3>
            <nav className="quark-toolbar" aria-label="资料目录路径">
              {trail.map((part, index) => (
                <button
                  type="button"
                  key={`${index}-${part.fid}`}
                  disabled={busy || index === trail.length - 1}
                  onClick={() => {
                    const next = trail.slice(0, index + 1);
                    setTrail(next);
                    if (completedListing.kind === "share") {
                      const source = snapshot?.sources.find(
                        (item) => item.id === completedListing.result.source_id,
                      );
                      if (source) void submit("share", { url: source.url, parent_fid: part.fid });
                    } else browse(part.fid, completedListing.result.source_id, next);
                  }}
                >
                  {part.name}
                </button>
              ))}
            </nav>
            <p>
              {items.length ? `本次显示 ${items.length} 项。` : "当前目录为空。"}
              {completedListing.result.has_more ? "还有下一页；当前列表并非全部文件。" : ""}
            </p>
            <div className="quark-items">
              {items.map((item) => (
                <div className="quark-item" key={item.fid}>
                  <input
                    type="checkbox"
                    aria-label={`选择 ${item.name}`}
                    disabled={busy || (completedListing.kind === "browse" && item.is_dir)}
                    checked={selected.includes(item.fid)}
                    onChange={(event) =>
                      setSelected((old) =>
                        event.target.checked
                          ? [...old, item.fid]
                          : old.filter((fid) => fid !== item.fid),
                      )
                    }
                  />
                  <div>
                    {item.is_dir ? (
                      <button type="button" disabled={busy} onClick={() => openFolder(item)}>
                        📁 {item.name}
                      </button>
                    ) : (
                      <strong>{item.name}</strong>
                    )}
                    <small>{item.is_dir ? "文件夹" : bytes(item.size)}</small>
                  </div>
                </div>
              ))}
            </div>
            <div className="quark-toolbar">
              <button
                type="button"
                disabled={busy || selected.length === 0 || selected.length > 100}
                onClick={() =>
                  void submit(completedListing.kind === "share" ? "save" : "download", {
                    source_id: completedListing.result.source_id ?? "",
                    fids: selected,
                  })
                }
              >
                {completedListing.kind === "share"
                  ? "转存选中项到我的网盘"
                  : "下载选中文件到资料库"}
                （{selected.length}）
              </button>
              {completedListing.kind === "share" && (
                <>
                  <button
                    type="button"
                    disabled={busy || (completedListing.result.page ?? 1) <= 1}
                    onClick={() => {
                      const source = snapshot?.sources.find(
                        (item) => item.id === completedListing.result.source_id,
                      );
                      if (source)
                        void submit("share", {
                          url: source.url,
                          parent_fid: completedListing.result.parent_fid,
                          page: (completedListing.result.page ?? 1) - 1,
                        });
                    }}
                  >
                    上一页
                  </button>
                  <span>第 {completedListing.result.page ?? 1} 页</span>
                  <button
                    type="button"
                    disabled={busy || !completedListing.result.has_more}
                    onClick={() => {
                      const source = snapshot?.sources.find(
                        (item) => item.id === completedListing.result.source_id,
                      );
                      if (source)
                        void submit("share", {
                          url: source.url,
                          parent_fid: completedListing.result.parent_fid,
                          page: (completedListing.result.page ?? 1) + 1,
                        });
                    }}
                  >
                    下一页
                  </button>
                </>
              )}
            </div>
          </>
        )}
      </section>

      <section className="panel">
        <h2>资料来源</h2>
        {!snapshot?.sources.length && <p>查看过的分享会保存在这里，方便以后继续学习。</p>}
        {snapshot?.sources.map((source) => (
          <div key={source.id} className="quark-toolbar">
            <a href={source.url} target="_blank" rel="noreferrer">
              {source.title}
            </a>
            <button
              type="button"
              disabled={busy}
              onClick={() => {
                setUrl(source.url);
                setPasscode("");
                setTrail([{ fid: "0", name: "分享根目录" }]);
                void submit("share", { url: source.url });
              }}
            >
              继续查看
            </button>
          </div>
        ))}
      </section>
      <section className="panel" aria-label="参考资料任务">
        <h2>操作记录</h2>
        {!snapshot?.tasks.length && <p>云端转存和本地下载分别记录，关闭页面后任务仍会继续。</p>}
        {snapshot?.tasks.slice(0, 12).map((task) => (
          <article key={task.id} className="quark-task">
            <strong>
              {names[task.kind]} ·{" "}
              {task.status === "completed"
                ? "已完成"
                : task.status === "partial"
                  ? "部分完成"
                  : active(task)
                    ? "进行中"
                    : task.status === "waiting_auth"
                      ? "等待授权"
                      : task.status === "cancelled"
                        ? "已停止"
                        : "请核对"}
            </strong>
            <p>{task.message}</p>
            {typeof task.percent === "number" && active(task) && (
              <progress max={100} value={task.percent} aria-label="下载进度" />
            )}
            {task.notice && <p className="quark-notice">{task.notice}</p>}
            {task.result.errors?.map((item) => (
              <p key={item.fid}>{item.message}</p>
            ))}
            {task.kind === "save" && task.status === "completed" && task.result.parent_fid && (
              <button
                type="button"
                disabled={busy}
                onClick={() =>
                  browse(task.result.parent_fid ?? "0", task.result.source_id, [
                    { fid: task.result.parent_fid ?? "0", name: task.result.path || "转存目录" },
                  ])
                }
              >
                浏览转存目录
              </button>
            )}
            {active(task) && (
              <button
                type="button"
                onClick={async () => {
                  try {
                    await request(`/quark/tasks/${task.id}/stop`, csrf, { method: "POST" });
                  } catch (error) {
                    if (alive.current)
                      setError(error instanceof Error ? error.message : "停止失败");
                  }
                }}
              >
                停止操作
              </button>
            )}
          </article>
        ))}
      </section>
      <section className="panel">
        <h2>已下载资料</h2>
        {!snapshot?.files.length && (
          <p>下载完成的文件会出现在这里。优先选择说明文档和工作流，再决定是否需要大型模型。</p>
        )}
        {snapshot?.files.map((file) => (
          <div className="quark-toolbar" key={file.id}>
            <a href={`/api/quark/files/${file.id}`}>{file.name}</a>
            <small>{bytes(file.size)}</small>
            <span>
              {snapshot.sources.find((source) => source.id === file.source_id)?.title ?? "我的网盘"}
            </span>
          </div>
        ))}
      </section>
    </div>
  );
}
