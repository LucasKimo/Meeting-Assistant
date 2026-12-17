import { useCallback, useEffect, useState } from "react";
import { api, errorMessage } from "../api";
import { Icon } from "../components/Icon";
import { Section } from "../components/Section";
import { Status, busy, fail, ok, type StatusMsg } from "../components/Status";
import { EvidenceList, TaskLine, formatValue } from "../components/TaskChanges";
import { statusLabel } from "../meetingStatus";
import type { Series, SeriesDetail, TrackedTask } from "../types";

interface Props {
  rev: number;
  onUpdated: () => void;
  /** "Start new session": open the live meeting setup with this recurring meeting attached. */
  onStartSession: (series: Series) => void;
  /** Open a past session in the meeting detail (Summary) page. */
  onOpenSession: (meetingId: number) => void;
}

/** Recurring meetings: pick one or create one, then see its sessions and the tasks still open. */
export function RecurringPage({ rev, onUpdated, onStartSession, onOpenSession }: Props) {
  const [list, setList] = useState<Series[]>([]);
  const [selected, setSelected] = useState<number | null>(null);
  const [status, setStatus] = useState<StatusMsg | null>(null);

  const reload = useCallback(async () => {
    try {
      const items = await api.listSeries();
      setList(items);
      setSelected((cur) => (cur != null && items.some((s) => s.id === cur) ? cur : (items[0]?.id ?? null)));
    } catch (err) {
      setStatus(fail(`Could not load recurring meetings: ${errorMessage(err)}`));
    }
  }, []);

  useEffect(() => {
    reload();
  }, [reload, rev]);

  return (
    <>
      <Section label={"Recurring"} title={"Recurring Meetings"}>
        {list.length === 0 ? (
          <p className="muted">{"No recurring meetings yet. Create one below, e.g. “Weekly dev meeting”."}</p>
        ) : (
          <ul className="series-list" role="list">
            {list.map((s) => (
              <li key={s.id}>
                <button
                  className={`series-item ${selected === s.id ? "selected" : ""}`}
                  aria-pressed={selected === s.id}
                  onClick={() => setSelected(s.id)}
                >
                  <span className="row-title">{s.name}</span>
                  <span className="muted small">
                    {`${s.session_count ?? 0} sessions · ${s.open_tasks ?? 0} open tasks`}
                    {s.last_session_at ? ` · last ${s.last_session_at.slice(0, 10)}` : ""}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
        <Status msg={status} />
        <CreateSeries
          onCreated={async (s) => {
            await reload();
            setSelected(s.id);
            onUpdated();
          }}
        />
      </Section>
      {selected != null && (
        <SeriesView
          seriesId={selected}
          rev={rev}
          onStartSession={onStartSession}
          onOpenSession={onOpenSession}
        />
      )}
    </>
  );
}

function CreateSeries({ onCreated }: { onCreated: (s: Series) => Promise<void> }) {
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [status, setStatus] = useState<StatusMsg | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!name.trim()) return setStatus(fail("Enter a name."));
    setStatus(busy("Creating…"));
    try {
      const s = await api.createSeries(name.trim(), description.trim());
      setName("");
      setDescription("");
      setOpen(false);
      setStatus(ok(`Created “${s.name}”.`));
      await onCreated(s);
    } catch (err) {
      setStatus(fail(`Could not create it: ${errorMessage(err)}`));
    }
  }

  return (
    <div className="stack create-series">
      {!open ? (
        <div>
          <button className="secondary" onClick={() => setOpen(true)}>
            <Icon name="plus" /> {"New recurring meeting"}
          </button>
        </div>
      ) : (
        <form onSubmit={submit} className="stack">
          <label>
            {"Name"}
            <input value={name} onChange={(e) => setName(e.target.value)} placeholder={"e.g. Weekly dev meeting"} autoFocus />
          </label>
          <label>
            {"Description (optional)"}
            <input
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder={"e.g. Monday sync for the platform team"}
            />
          </label>
          <div className="row">
            <button type="submit" disabled={status?.tone === "busy"}>
              <Icon name="check" /> {"Create"}
            </button>
            <button type="button" className="ghost" onClick={() => setOpen(false)}>
              {"Cancel"}
            </button>
          </div>
        </form>
      )}
      <Status msg={status} />
    </div>
  );
}

function TaskHistory({ task }: { task: TrackedTask }) {
  const changes = (task.history ?? []).filter((h) => h.kind === "changed");
  return (
    <details className="task-history">
      <summary className="muted small">
        {`Created in session ${task.created_session_no ?? "?"}`}
        {changes.length > 0 ? ` · ${changes.length} change${changes.length === 1 ? "" : "s"}` : ""}
      </summary>
      <ol>
        {(task.history ?? []).map((h, i) =>
          h.kind === "created" && h.field === "status" ? (
            <li key={i}>
              <span className="muted small">Session {h.session_no}</span> {"Registered"}
              <EvidenceList evidence={h.evidence} />
            </li>
          ) : h.kind === "created" ? null : (
            <li key={i}>
              <span className="muted small">Session {h.session_no}</span>{" "}
              {h.field === "status"
                ? h.new_value === "done"
                  ? "Marked done"
                  : "Reopened"
                : `${h.field === "assignee" ? "Owner" : "Due"} ${formatValue(h.field, h.old_value)} → ${formatValue(h.field, h.new_value)}`}
              <EvidenceList evidence={h.evidence} />
            </li>
          ),
        )}
      </ol>
    </details>
  );
}

function SeriesView({
  seriesId,
  rev,
  onStartSession,
  onOpenSession,
}: {
  seriesId: number;
  rev: number;
  onStartSession: (s: Series) => void;
  onOpenSession: (id: number) => void;
}) {
  const [detail, setDetail] = useState<SeriesDetail | null>(null);
  const [status, setStatus] = useState<StatusMsg | null>(null);

  useEffect(() => {
    let cancelled = false;
    api
      .getSeries(seriesId)
      .then((d) => !cancelled && setDetail(d))
      .catch((err) => !cancelled && setStatus(fail(`Could not load it: ${errorMessage(err)}`)));
    return () => {
      cancelled = true;
    };
  }, [seriesId, rev]);

  if (!detail || detail.id !== seriesId) return <Status msg={status} />;

  return (
    <>
      <Section
        label={"Recurring meeting"}
        title={detail.name}
        intro={detail.description ? <p className="muted">{detail.description}</p> : undefined}
      >
        <div className="row">
          <button
            onClick={() =>
              onStartSession({
                id: detail.id,
                name: detail.name,
                description: detail.description,
                created_at: detail.created_at,
                session_count: detail.sessions.length,
              })
            }
          >
            <Icon name="mic" /> {"Start new session"}
          </button>
          <span className="muted small">{`Next: session ${detail.sessions.length + 1}`}</span>
        </div>
        <Status msg={status} />
      </Section>

      <Section label={"Open"} title={"Tasks Still Open"}>
        {detail.open_tasks.length === 0 ? (
          <p className="muted">
            {detail.sessions.length === 0
              ? "No tasks yet. Tasks agreed in the first session are registered here."
              : "No open tasks."}
          </p>
        ) : (
          <ul className="task-list">
            {detail.open_tasks.map((t) => (
              <li key={t.id}>
                <TaskLine task={t} />
                <TaskHistory task={t} />
              </li>
            ))}
          </ul>
        )}
        {detail.done_tasks.length > 0 && (
          <details className="done-tasks">
            <summary className="muted">{`Done (${detail.done_tasks.length})`}</summary>
            <ul className="task-list">
              {detail.done_tasks.map((t) => (
                <li key={t.id}>
                  <TaskLine task={t} />
                  <TaskHistory task={t} />
                </li>
              ))}
            </ul>
          </details>
        )}
      </Section>

      <Section label={"Sessions"} title={"Past Sessions"}>
        {detail.sessions.length === 0 ? (
          <p className="muted">{"No sessions yet. Start the first one above."}</p>
        ) : (
          <ul className="meeting-list">
            {[...detail.sessions].reverse().map((s) => (
              <li key={s.id}>
                <button className="session-row" onClick={() => onOpenSession(s.id)}>
                  <span className="row-main">
                    <span className="row-title">
                      <span className="muted">{`Session ${s.session_no}`}</span> {s.title}
                    </span>
                    <span className="row-short">
                      {s.summary ? s.summary.split("\n")[0].slice(0, 140) : `${s.utterances} utterances · not summarized yet`}
                    </span>
                  </span>
                  <span className="row-meta">
                    <span className={`badge status-${s.status}`}>{statusLabel(s.status)}</span>
                    <span className="muted small">{s.created_at.slice(0, 16)}</span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </Section>
    </>
  );
}
