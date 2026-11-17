import { useEffect, useRef, useState } from "react";
import { AudioPlayer } from "./AudioPlayer";
import { request, type Session } from "./api";
import { MusicRating } from "./MusicRating";

type Reviewer = { id: string; nickname: string };
type BlindSample = {
  id: string;
  label: string;
  status: string;
  original_url: string | null;
  matched_url: string | null;
  duration: number | null;
  gain_db: number | null;
  music_rating: Record<string, number>;
};
type BlindData = {
  available: boolean;
  reason?: string;
  reviewer: Reviewer | null;
  samples: BlindSample[];
  reference_url?: string;
};

function MusicBlind({ csrf }: { csrf: string | null }) {
  const [data, setData] = useState<BlindData | null>(null);
  const [error, setError] = useState("");
  const [nickname, setNickname] = useState("");
  const initialized = useRef(false);
  const [busy, setBusy] = useState(false);
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    let active = true;
    void revision;
    request<BlindData>("/music/comparison/blind", null, { signal: controller.signal })
      .then((value) => {
        if (!active) return;
        setData(value);
        setError("");
        if (!initialized.current && value.reviewer) {
          setNickname(value.reviewer.nickname);
          initialized.current = true;
        }
      })
      .catch((failure) => {
        if (active) setError(failure instanceof Error ? failure.message : "读取失败");
      });
    return () => {
      active = false;
      controller.abort();
    };
  }, [revision]);
  if (!data?.available)
    return (
      <section className="panel">
        <output>{error || data?.reason || "正在读取盲评样本…"}</output>
      </section>
    );
  return (
    <>
      <section className="panel">
        <p>
          请按个人听感评分：1分很差，3分可接受，5分很好。模型和他人评分在此隐藏，旋律喜爱度可稍后补评。
        </p>
        <form
          onSubmit={async (event) => {
            event.preventDefault();
            if (busy) return;
            setBusy(true);
            setError("");
            try {
              const reviewer = await request<Reviewer>("/music/comparison/reviewer", csrf, {
                method: "POST",
                body: JSON.stringify({ nickname }),
              });
              setData((old) => (old ? { ...old, reviewer } : old));
              setRevision((value) => value + 1);
            } catch (failure) {
              setError(failure instanceof Error ? failure.message : "昵称保存失败");
            } finally {
              setBusy(false);
            }
          }}
        >
          <label htmlFor="reviewer-nickname">评审昵称</label>
          <input
            id="reviewer-nickname"
            value={nickname}
            maxLength={40}
            required
            disabled={busy}
            onChange={(event) => setNickname(event.target.value)}
          />
          <button type="submit" disabled={busy || !nickname.trim()}>
            {data.reviewer ? "更新昵称" : "开始盲评"}
          </button>
        </form>
        <p className="hint">
          评分会保留在此浏览器的评审身份下；清除浏览器数据或换设备会成为新的评审者。
        </p>
        {error && <p role="alert">{error}</p>}
        {data.reference_url && (
          <>
            <h2>公开参考</h2>
            <AudioPlayer
              id="blind-reference"
              releaseOnPause
              src={data.reference_url}
              label="公开参考音频"
            />
          </>
        )}
      </section>
      <section className="compare-grid" aria-label="盲评样本">
        {data.samples.map((sample) => (
          <article className="compare-card" key={sample.id}>
            <h2>{sample.label}</h2>
            {sample.duration !== null && <p>文件时长 {sample.duration.toFixed(2)} 秒</p>}
            {sample.original_url && (
              <>
                <p>原始版</p>
                <AudioPlayer
                  id={`${sample.id}-raw`}
                  releaseOnPause
                  src={sample.original_url}
                  label={`${sample.label}原始音频`}
                />
                <a href={`${sample.original_url}?download=true`}>下载原始WAV</a>
              </>
            )}
            {sample.matched_url && (
              <>
                <p>
                  音量匹配版
                  {sample.gain_db !== null ? ` · 增益 ${sample.gain_db.toFixed(1)} dB` : ""}
                </p>
                <AudioPlayer
                  id={`${sample.id}-matched`}
                  releaseOnPause
                  src={sample.matched_url}
                  label={`${sample.label}音量匹配音频`}
                />
                <a href={`${sample.matched_url}?download=true`}>下载匹配版WAV</a>
              </>
            )}
            {sample.original_url ? (
              <MusicRating
                key={`${data.reviewer?.id ?? "anonymous"}-${sample.id}`}
                job={sample}
                csrf={csrf}
                disabled={!data.reviewer || busy}
                endpoint={`/music/comparison/blind/${sample.id}/rating`}
                saved={() => setRevision((value) => value + 1)}
              />
            ) : (
              <p>该音频暂不可用</p>
            )}
          </article>
        ))}
      </section>
    </>
  );
}

export function MusicBlindApp() {
  const [session, setSession] = useState<Session | null>(null);
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    let active = true;
    const requireLogin = () => setSession({ authenticated: false, csrf_token: null });
    window.addEventListener("studio-auth-required", requireLogin);
    const token = new URLSearchParams(window.location.hash.slice(1)).get("invite");
    request<Session>(
      token ? "/music/comparison/invite-login" : "/music/comparison/blind/session",
      null,
      token
        ? { signal: controller.signal, method: "POST", body: JSON.stringify({ token }) }
        : { signal: controller.signal },
    )
      .then((value) => {
        if (active) setSession(value);
      })
      .catch((failure) => {
        if (active) {
          setError(failure instanceof Error ? failure.message : "读取登录状态失败");
          requireLogin();
        }
      });
    return () => {
      active = false;
      controller.abort();
      window.removeEventListener("studio-auth-required", requireLogin);
    };
  }, []);
  return (
    <main className="shell music-blind">
      <header>
        <h1>音乐盲评</h1>
      </header>
      {session?.authenticated ? (
        <MusicBlind csrf={session.csrf_token} />
      ) : (
        <section className="panel">
          {!session ? (
            <output>正在检查登录…</output>
          ) : new URLSearchParams(window.location.hash.slice(1)).has("invite") ? (
            <p>邀请不可用或已停用，请向邀请人索取新链接。</p>
          ) : (
            <form
              onSubmit={async (event) => {
                event.preventDefault();
                if (busy) return;
                setBusy(true);
                setError("");
                try {
                  const value = await request<Session>("/login", null, {
                    method: "POST",
                    body: JSON.stringify({ password }),
                  });
                  setSession(value);
                  setPassword("");
                } catch (failure) {
                  setError(failure instanceof Error ? failure.message : "登录失败");
                } finally {
                  setBusy(false);
                }
              }}
            >
              <label htmlFor="blind-password">网站密码</label>
              <input
                id="blind-password"
                type="password"
                autoComplete="current-password"
                value={password}
                required
                disabled={busy}
                onChange={(event) => setPassword(event.target.value)}
              />
              <button type="submit" disabled={busy}>
                登录
              </button>
            </form>
          )}
          {error && <p role="alert">{error}</p>}
        </section>
      )}
    </main>
  );
}
