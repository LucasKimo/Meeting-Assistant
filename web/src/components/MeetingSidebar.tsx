import { useEffect, useState } from "react";
import { Icon } from "./Icon";
import { groupOf } from "./ChatSidebar";
import type { Meeting, Series } from "../types";

// Left sidebar of the pages that work on one meeting (Live meeting, Summary): pick the current
// meeting, refresh the list, delete a meeting (asks once more inline). Same look as the chat
// history sidebar. Sessions of one recurring meeting are folded under its name and open like a
// dropdown; the one holding the current meeting starts open. On narrow screens the sidebar sits
// above the page instead of beside it.

interface Props {
  meetings: Meeting[];
  /** Recurring meetings, for the names of the folded groups. */
  series: Series[];
  selectedId: number | null;
  /** Live meeting page: a new meeting is being made, so no existing meeting is current. */
  drafting: boolean;
  /** Shown only on the Live meeting page. */
  onNew?: () => void;
  onSelect: (id: number) => void;
  onRefresh: () => void;
  /** Ask the app to explain what a delete removes (status line). */
  onConfirmDelete: (m: Meeting) => void;
  onDelete: (m: Meeting) => void;
  onCancelDelete: () => void;
}

type Entry =
  | { kind: "meeting"; meeting: Meeting }
  | { kind: "series"; id: number; name: string; sessions: { meeting: Meeting; no: number }[] };

/** Newest first. A recurring meeting appears once, where its newest session would be. */
function buildEntries(meetings: Meeting[], series: Series[]): Entry[] {
  const names = new Map(series.map((s) => [s.id, s.name]));
  // Session numbers count from the oldest session (as on the Recurring page).
  const numbers = new Map<number, number>();
  const bySeries = new Map<number, Meeting[]>();
  for (const m of [...meetings].sort((a, b) => a.id - b.id)) {
    if (m.series_id == null) continue;
    const list = bySeries.get(m.series_id) ?? [];
    list.push(m);
    bySeries.set(m.series_id, list);
    numbers.set(m.id, list.length);
  }
  const entries: Entry[] = [];
  const placed = new Set<number>();
  for (const m of meetings) {
    if (m.series_id == null) {
      entries.push({ kind: "meeting", meeting: m });
      continue;
    }
    if (placed.has(m.series_id)) continue;
    placed.add(m.series_id);
    const sessions = (bySeries.get(m.series_id) ?? [])
      .map((s) => ({ meeting: s, no: numbers.get(s.id) ?? 0 }))
      .reverse(); // newest session first
    entries.push({
      kind: "series",
      id: m.series_id,
      name: names.get(m.series_id) ?? `Recurring meeting #${m.series_id}`,
      sessions,
    });
  }
  return entries;
}

const newestOf = (e: Entry) => (e.kind === "meeting" ? e.meeting : e.sessions[0].meeting);

export function MeetingSidebar({
  meetings,
  series,
  selectedId,
  drafting,
  onNew,
  onSelect,
  onRefresh,
  onConfirmDelete,
  onDelete,
  onCancelDelete,
}: Props) {
  const [confirmId, setConfirmId] = useState<number | null>(null);
  const [open, setOpen] = useState<Set<number>>(new Set());

  useEffect(() => {
    if (confirmId != null && !meetings.some((m) => m.id === confirmId)) setConfirmId(null);
  }, [meetings, confirmId]);

  // Open the recurring meeting that holds the current meeting (e.g. picked on another page).
  const currentSeries = meetings.find((m) => m.id === selectedId)?.series_id ?? null;
  useEffect(() => {
    if (currentSeries != null) setOpen((cur) => (cur.has(currentSeries) ? cur : new Set(cur).add(currentSeries)));
  }, [currentSeries]);

  function toggle(id: number) {
    setOpen((cur) => {
      const next = new Set(cur);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  const groups: { name: string; items: Entry[] }[] = [];
  for (const e of buildEntries(meetings, series)) {
    const name = groupOf(newestOf(e).created_at ?? "");
    const last = groups[groups.length - 1];
    if (last?.name === name) last.items.push(e);
    else groups.push({ name, items: [e] });
  }

  function item(m: Meeting, text: React.ReactNode, label: string, nested = false) {
    const active = !drafting && m.id === selectedId;
    return (
      <li key={m.id} className={`chat-item ${nested ? "nested" : ""} ${active ? "active" : ""}`}>
        {confirmId === m.id ? (
          <div className="chat-item-confirm" role="group" aria-label={`Delete ${label}?`}>
            <span>{"Delete?"}</span>
            <button
              type="button"
              className="mini danger-text"
              onClick={() => {
                setConfirmId(null);
                onDelete(m);
              }}
            >
              {"Delete"}
            </button>
            <button
              type="button"
              className="mini"
              autoFocus
              onClick={() => {
                setConfirmId(null);
                onCancelDelete();
              }}
            >
              {"Cancel"}
            </button>
          </div>
        ) : (
          <>
            <button
              type="button"
              className="chat-item-open"
              onClick={() => onSelect(m.id)}
              aria-current={active ? "page" : undefined}
              title={label}
            >
              {text}
            </button>
            <button
              type="button"
              className="chat-item-delete"
              onClick={() => {
                setConfirmId(m.id);
                onConfirmDelete(m);
              }}
              aria-label={`Delete ${label}`}
            >
              <Icon name="trash" size={16} />
            </button>
          </>
        )}
      </li>
    );
  }

  return (
    <aside className="chat-sidebar meeting-sidebar">
      <nav className="chat-sidebar-inner" aria-label="Meetings">
        <div className="meeting-sidebar-head">
          <h2 className="chat-group-title">{"Current meeting"}</h2>
          <button type="button" className="mini" onClick={onRefresh} aria-label="Refresh the meeting list">
            <Icon name="refresh" size={15} />
          </button>
        </div>
        {onNew && (
          <button
            type="button"
            className={`new-chat-btn ${drafting ? "active" : ""}`}
            onClick={onNew}
            aria-current={drafting ? "page" : undefined}
          >
            <Icon name="plus" size={18} />
            {"New meeting"}
          </button>
        )}

        {meetings.length === 0 && <p className="sidebar-note">{"No meetings yet."}</p>}

        {groups.map((g) => (
          <section key={g.name} className="chat-group" aria-label={g.name}>
            <h3 className="chat-group-title">{g.name}</h3>
            <ul className="chat-list">
              {g.items.map((e) => {
                if (e.kind === "meeting") {
                  const m = e.meeting;
                  return item(m, m.title, m.title);
                }
                const isOpen = open.has(e.id);
                const holdsCurrent = !drafting && e.sessions.some((s) => s.meeting.id === selectedId);
                const listId = `series-${e.id}-sessions`;
                return (
                  <li key={`series-${e.id}`} className="series-group">
                    <button
                      type="button"
                      className={`series-toggle ${holdsCurrent ? "holds-current" : ""}`}
                      aria-expanded={isOpen}
                      aria-controls={listId}
                      onClick={() => toggle(e.id)}
                      title={e.name}
                    >
                      <Icon name="chevron" size={14} className="series-chevron" />
                      <span className="series-name">{e.name}</span>
                      <span className="series-count">{e.sessions.length}</span>
                    </button>
                    <ul id={listId} className="chat-list series-sessions" hidden={!isOpen}>
                      {e.sessions.map(({ meeting: m, no }) =>
                        item(
                          m,
                          <>
                            <span className="meeting-item-no">{`Session ${no}`}</span> {m.title}
                          </>,
                          `${e.name} · Session ${no} · ${m.title}`,
                          true,
                        ),
                      )}
                    </ul>
                  </li>
                );
              })}
            </ul>
          </section>
        ))}
      </nav>
    </aside>
  );
}
