import { useEffect, useRef, useState } from "react";
import { request } from "./api";

type Row = { engine: string; label: string; count: number; means: Record<string, number | null> };
type Summary = {
  models: Row[];
  invites?: { id: string; enabled: number }[];
  reviewers: { id: string; nickname: string; count: number; models: Row[] }[];
};

export function MusicReviewSummary({ csrf }: { csrf: string | null }) {
  const [data, setData] = useState<Summary | null>(null);
  const [error, setError] = useState("");
  const [selected, setSelected] = useState("baseline");
  const [invitation, setInvitation] = useState<{ id: string; token: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const action = useRef(false);
  const [revision, setRevision] = useState(0);
  const share = invitation
    ? `${window.location.origin}/?music_blind=1#invite=${encodeURIComponent(invitation.token)}`
    : "";
  useEffect(() => {
    void revision;
    const controller = new AbortController();
    let active = true;
    let pending = false;
    const refresh = async () => {
      if (pending) return;
      pending = true;
      try {
        const value = await request<Summary>("/music/comparison/reviews", null, {
          signal: controller.signal,
        });
        if (active) {
          setData(value);
          setError("");
        }
      } catch (failure) {
        if (active) setError(failure instanceof Error ? failure.message : "汇总读取失败");
      } finally {
        pending = false;
      }
    };
    void refresh();
    const timer = window.setInterval(() => void refresh(), 15000);
    return () => {
      active = false;
      controller.abort();
      window.clearInterval(timer);
    };
  }, [revision]);
  const rows =
    selected === "all" ? data?.models : data?.reviewers?.find((r) => r.id === selected)?.models;
  return (
    <section className="review-summary">
      <h4>邀请他人盲评</h4>
      <button
        type="button"
        disabled={busy}
        onClick={async () => {
          if (action.current) return;
          action.current = true;
          setBusy(true);
          setError("");
          try {
            setInvitation(
              await request<{ id: string; token: string }>("/music/comparison/invites", csrf, {
                method: "POST",
              }),
            );
            setRevision((v) => v + 1);
          } catch (failure) {
            setError(failure instanceof Error ? failure.message : "邀请生成失败");
          } finally {
            action.current = false;
            setBusy(false);
          }
        }}
      >
        生成盲评邀请
      </button>
      <label htmlFor="music-blind-link">盲评链接</label>
      <input
        id="music-blind-link"
        readOnly
        value={share}
        placeholder="生成邀请后复制此处链接"
        onFocus={(event) => event.target.select()}
      />
      {share && (
        <a href={share} target="_blank" rel="noreferrer">
          打开独立盲评页
        </a>
      )}
      <p className="hint">
        访客通过链接进入并填写昵称，无需网站总密码。链接只开放本案例试听和评分，可随时停用；访客仍需能访问当前网站地址。
      </p>
      {data?.invites?.map((item) => (
        <p key={item.id}>
          邀请 {item.id.slice(0, 6)} · {item.enabled ? "有效" : "已停用"}
          {item.enabled ? (
            <button
              type="button"
              disabled={busy}
              onClick={async () => {
                if (action.current) return;
                action.current = true;
                setBusy(true);
                setError("");
                try {
                  await request(`/music/comparison/invites/${item.id}`, csrf, { method: "DELETE" });
                  if (invitation?.id === item.id) setInvitation(null);
                  setRevision((v) => v + 1);
                } catch (failure) {
                  setError(failure instanceof Error ? failure.message : "停用失败");
                } finally {
                  action.current = false;
                  setBusy(false);
                }
              }}
            >
              停用邀请 {item.id.slice(0, 6)}
            </button>
          ) : null}
        </p>
      ))}
      {error && <p role="alert">{error}</p>}
      {data?.reviewers && (
        <>
          <label htmlFor="music-reviewer-filter">查看评审者</label>
          <select
            id="music-reviewer-filter"
            value={selected}
            onChange={(event) => setSelected(event.target.value)}
          >
            <option value="all">全部评审（均分参考）</option>
            {data.reviewers.map((r) => (
              <option key={r.id} value={r.id}>
                {r.nickname} · {r.count}条
              </option>
            ))}
          </select>
          <div className="review-table">
            <table>
              <thead>
                <tr>
                  <th>模型</th>
                  <th>评价数</th>
                  <th>人声</th>
                  <th>低频</th>
                  <th>高频</th>
                  <th>分离</th>
                  <th>旋律</th>
                  <th>综合</th>
                </tr>
              </thead>
              <tbody>
                {rows?.map((row) => (
                  <tr key={row.engine}>
                    <td>{row.label}</td>
                    <td>{row.count}</td>
                    {["clarity", "bass", "treble", "separation", "melody", "overall"].map((key) => (
                      <td key={key}>{row.means[key]?.toFixed(2) ?? "—"}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  );
}
