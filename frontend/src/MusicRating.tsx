import { useRef, useState } from "react";
import { type Job, request } from "./api";

const dimensions = {
  clarity: "人声清晰度",
  bass: "低频表现",
  treble: "高频自然度",
  separation: "乐器分离",
  melody: "旋律喜爱度（可选）",
  overall: "总体偏好",
};

export function MusicRating({
  job,
  csrf,
  saved,
  endpoint,
  disabled = false,
}: {
  job: Pick<Job, "id" | "music_rating">;
  csrf: string | null;
  saved: () => void;
  endpoint?: string;
  disabled?: boolean;
}) {
  const [scores, setScores] = useState<Record<string, number | null>>(job.music_rating ?? {});
  const [state, setState] = useState("");
  const [busy, setBusy] = useState(false);
  const saving = useRef(false);
  return (
    <form
      onSubmit={async (event) => {
        event.preventDefault();
        if (disabled || saving.current) return;
        saving.current = true;
        setBusy(true);
        setState("正在保存…");
        try {
          const updated = await request<Record<string, number>>(
            endpoint ?? `/music/comparison/${job.id}/rating`,
            csrf,
            {
              method: "PUT",
              body: JSON.stringify(scores),
            },
          );
          setScores(updated);
          setState("评分已保存");
          saved();
        } catch (error) {
          setState(error instanceof Error ? error.message : "保存失败");
        } finally {
          saving.current = false;
          setBusy(false);
        }
      }}
    >
      {Object.entries(dimensions).map(([key, title]) => (
        <label key={key} htmlFor={`${job.id}-${key}`}>
          {title}
          <select
            id={`${job.id}-${key}`}
            required={key !== "melody"}
            disabled={busy || disabled}
            value={scores[key] ?? ""}
            onChange={(event) => {
              const selected = event.target.value;
              setScores((value) => ({
                ...value,
                [key]: selected === "" ? null : Number(selected),
              }));
            }}
          >
            <option value="">未评分</option>
            {[1, 2, 3, 4, 5].map((value) => (
              <option key={value} value={value}>
                {value}分
              </option>
            ))}
          </select>
        </label>
      ))}
      <button type="submit" disabled={busy || disabled}>
        保存评分
      </button>
      <output>{state}</output>
    </form>
  );
}
