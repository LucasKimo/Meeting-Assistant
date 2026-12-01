import { useEffect, useState } from "react";
import { api } from "../api";
import type { Evidence, SessionChange, SessionChanges, SessionReview, TaskField, TrackedTask } from "../types";

// Shared pieces for recurring meetings: how a task value, a change and its evidence are shown.
// Terms used everywhere: "Recurring meeting" (the space), "Session" (one recorded meeting in it),
// "One-off meeting" (a meeting outside any recurring meeting).

const FIELD_LABEL: Record<TaskField, string> = { assignee: "Owner", due: "Due", status: "Status" };

export const REVIEW_REASON: Record<string, string> = {
  proposal: "Suggested, not agreed",
  question: "Asked as a question, not confirmed",
  ambiguous: "Could be one of several tasks",
  similar_existing: "Looks like an existing task",
  invalid_candidate: "Matched a task outside this recurring meeting",
  no_evidence: "No supporting utterance",
  evidence_outside_session: "Evidence is not in this session",
  not_supported: "The utterance does not back this change",
  date_unresolved: "The date could not be pinned to one day",
};

/** "2026-12-04" -> "Dec 4 (Fri)". Anything else is shown as is. */
export function formatDate(value: string | null | undefined): string {
  if (!value) return "—";
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  if (!m) return value;
  const d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  const md = d.toLocaleDateString("en-US", { month: "short", day: "numeric" });
  const wd = d.toLocaleDateString("en-US", { weekday: "short" });
  const year = d.getFullYear() !== new Date().getFullYear() ? `, ${d.getFullYear()}` : "";
  return `${md}${year} (${wd})`;
}

export function formatValue(field: TaskField | null, value: string | null | undefined): string {
  if (value == null || value === "") return "—";
  if (field === "due") return formatDate(value);
  if (field === "status") return value === "done" ? "Done" : "Open";
  return value;
}

export function EvidenceList({ evidence }: { evidence: Evidence[] }) {
  if (evidence.length === 0) return null;
  return (
    <ul className="evidence">
      {evidence.map((e) => (
        <li key={e.seq}>
          <span className="muted small">
            #{e.seq}
            {e.timestamp ? ` · ${e.timestamp.slice(11, 16)}` : ""}
          </span>{" "}
          <strong>{e.speaker ?? "?"}</strong> <q>{e.text}</q>
        </li>
      ))}
    </ul>
  );
}

export function TaskLine({ task }: { task: TrackedTask }) {
  return (
    <span className="task-line">
      <span className="muted">#{task.id}</span> <strong>{task.title}</strong>
      <span className="task-facts">
        <span>Owner {task.assignee ?? "—"}</span>
        <span>Due {formatDate(task.due_date)}</span>
      </span>
    </span>
  );
}

interface Group {
  taskId: number;
  title: string;
  created: SessionChange[];
  changed: SessionChange[];
}

function groupChanges(changes: SessionChange[]): Group[] {
  const map = new Map<number, Group>();
  for (const c of changes) {
    const g = map.get(c.task_id) ?? { taskId: c.task_id, title: c.task_title, created: [], changed: [] };
    (c.kind === "created" ? g.created : g.changed).push(c);
    map.set(c.task_id, g);
  }
  return [...map.values()];
}

function changeLabel(c: SessionChange): string {
  if (c.field === "status") return c.new_value === "done" ? "Done" : "Reopened";
  return c.field === "assignee" ? "Owner changed" : "Due date changed";
}

function ChangeRow({ c }: { c: SessionChange }) {
  const tone = c.field === "status" && c.new_value === "done" ? "done" : c.field;
  return (
    <div className="change">
      <span className={`badge change-${tone}`}>{changeLabel(c)}</span>{" "}
      {c.field !== "status" && (
        <span>
          {formatValue(c.field, c.old_value)} → <strong>{formatValue(c.field, c.new_value)}</strong>
          {c.field === "due" && c.raw_text && <span className="muted small"> (“{c.raw_text}”)</span>}
        </span>
      )}
      <EvidenceList evidence={c.evidence} />
    </div>
  );
}

function ReviewRow({ r }: { r: SessionReview }) {
  const subject = r.task_title ? `#${r.task_id} ${r.task_title}` : r.title || "Task";
  return (
    <li className="review">
      <span className="badge change-review">Needs review</span> <strong>{subject}</strong>
      {r.field && (
        <span>
          {" "}
          · {FIELD_LABEL[r.field]} → {r.field === "due" && r.raw_text ? `“${r.raw_text}”` : formatValue(r.field, r.proposed_value)}
        </span>
      )}
      <div className="muted small">
        {REVIEW_REASON[r.reason_code] ?? r.reason_code}
        {r.candidate_ids.length > 0 && ` · candidates ${r.candidate_ids.map((id) => `#${id}`).join(", ")}`}
        {r.field === "due" || r.field === "assignee" ? " · the current value is kept" : ""}
      </div>
      <EvidenceList evidence={r.evidence} />
    </li>
  );
}

/** "Changes in this session" for a session of a recurring meeting. */
export function SessionChangesView({ meetingId, version }: { meetingId: number; version?: string }) {
  const [data, setData] = useState<SessionChanges | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    api
      .taskChanges(meetingId)
      .then((d) => !cancelled && setData(d))
      .catch((err) => !cancelled && setError(String(err?.message ?? err)));
    return () => {
      cancelled = true;
    };
  }, [meetingId, version]);

  if (error) return <p className="status status-error">Could not load the changes: {error}</p>;
  if (!data || !data.series) return null;
  const groups = groupChanges(data.changes);
  const created = groups.filter((g) => g.created.length > 0);
  const changed = groups.filter((g) => g.changed.length > 0);

  return (
    <section className="session-changes">
      <h4>{"Changes In This Session"}</h4>
      {!data.tracked ? (
        <p className="muted">{"Not compared yet. End the meeting or create the summary to compare with tracked tasks."}</p>
      ) : (
        <>
          {created.length === 0 && changed.length === 0 && data.reviews.length === 0 && (
            <p className="muted">{"No changes."}</p>
          )}
          {created.length > 0 && (
            <>
              <p className="eyebrow">{data.series.session_no === 1 ? "Initial tasks" : "New tasks"}</p>
              <ul className="change-list">
                {created.map((g) => {
                  const pick = (f: TaskField) => g.created.find((c) => c.field === f);
                  const ev = g.created.flatMap((c) => c.evidence).filter(
                    (e, i, all) => all.findIndex((x) => x.seq === e.seq) === i,
                  );
                  return (
                    <li key={g.taskId}>
                      <span className="badge change-new">New task</span> <span className="muted">#{g.taskId}</span>{" "}
                      <strong>{g.title}</strong>
                      <span className="task-facts">
                        <span>Owner {pick("assignee")?.new_value ?? "—"}</span>
                        <span>Due {formatDate(pick("due")?.new_value)}</span>
                      </span>
                      <EvidenceList evidence={ev} />
                    </li>
                  );
                })}
              </ul>
            </>
          )}
          {changed.length > 0 && (
            <ul className="change-list">
              {changed.map((g) => (
                <li key={g.taskId}>
                  <span className="muted">#{g.taskId}</span> <strong>{g.title}</strong>
                  {g.changed.map((c) => (
                    <ChangeRow key={`${c.field}`} c={c} />
                  ))}
                </li>
              ))}
            </ul>
          )}
          {data.reviews.length > 0 && (
            <>
              <p className="eyebrow">{"Needs review — not applied"}</p>
              <ul className="change-list">
                {data.reviews.map((r, i) => (
                  <ReviewRow key={i} r={r} />
                ))}
              </ul>
            </>
          )}
        </>
      )}
    </section>
  );
}
