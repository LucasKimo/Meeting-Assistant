import type { JobState } from "../api";

export interface Progress {
  /** 0..100 */
  percent: number;
  message: string;
  /** A step whose inner progress is unknown is running (e.g. model loading, one LLM answer). */
  active: boolean;
  elapsedSec?: number;
}

/**
 * Progress bar with a percentage. The percentage is only what the server actually counted
 * (finished LangGraph nodes, transcribed clips, pyannote steps...). While a step with no inner
 * progress runs, the bar keeps its value and shows moving stripes instead of inventing numbers.
 */
export function ProgressBar({ progress }: { progress: Progress | null }) {
  if (!progress) return null;
  const pct = Math.max(0, Math.min(100, Math.round(progress.percent)));
  return (
    <div className="progress">
      <div className="progress-head">
        <span className="progress-msg">{progress.message || "Working…"}</span>
        <span className="progress-pct">
          {pct}%
          {progress.elapsedSec != null && progress.elapsedSec >= 1 && (
            <span className="muted"> · {formatElapsed(progress.elapsedSec)}</span>
          )}
        </span>
      </div>
      <div
        className={`progress-track ${progress.active ? "active" : ""}`}
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={pct}
        aria-valuetext={`${pct}% ${progress.message}`}
      >
        <div className="progress-fill" style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
}

function formatElapsed(sec: number): string {
  const s = Math.round(sec);
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s`;
}

/** Map a server job's 0..100 onto start..end of this screen's bar. */
export function fromJob(state: JobState<unknown>, start = 0, end = 100): Progress {
  return {
    percent: start + ((end - start) * state.progress) / 100,
    message: state.message,
    active: state.active,
    elapsedSec: state.elapsed_sec,
  };
}
