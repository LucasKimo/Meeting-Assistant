import { useEffect, useMemo, useState } from "react";
import { api, errorMessage } from "../api";
import { MeetingView } from "../components/MeetingView";
import { Icon } from "../components/Icon";
import {
  Status,
  busy,
  fail,
  info,
  ok,
  type StatusMsg,
} from "../components/Status";
import { Section } from "../components/Section";
import { statusLabel } from "../meetingStatus";
import type { Meeting } from "../types";

// All Meetings: every meeting as a compact row (title + one-line explanation). The ▸ toggle opens the
// full record (summary, decisions, action items, transcript). <details> keeps it keyboard- and
// screen-reader-friendly without extra code.
//
// The list comes from the light list endpoint (no transcripts, just utterance_count); a row
// fetches its full record only when it is opened.
//
// Sessions of a recurring meeting are not listed one by one at the top level: the recurring
// meeting gets a single row, and opening it lists its sessions (each opens like any meeting).
//
// Toolbar: search (title, participants, agenda, summary, recurring meeting name; as you type, no
// request), a status filter and a kind filter (one-off / recurring). "Select" turns on checkboxes
// (one per meeting or session; a recurring meeting's box picks all its shown sessions) and a
// "Delete N" button that asks once more before deleting.

const SHORT_MAX = 140;

const STATUS_OPTIONS = ["draft", "voices_ready", "live", "analyzed"] as const;
type StatusFilter = "all" | (typeof STATUS_OPTIONS)[number];
type KindFilter = "all" | "oneoff" | "recurring";

/** One line that explains the meeting: the summary's first sentence, else the agenda. */
function shortExplanation(m: Meeting): string {
  const summary = (m.summary || "").trim();
  if (summary) {
    const first = summary.split(/(?<=[.!?。])\s+|\n/)[0].trim();
    return first.length > SHORT_MAX
      ? `${first.slice(0, SHORT_MAX - 1).trimEnd()}…`
      : first;
  }
  if (m.agenda?.trim()) return m.agenda.trim();
  const n = m.utterance_count ?? m.transcript?.length ?? 0;
  return n ? `Not summarized yet · ${n} utterances` : "No transcript yet";
}

const seriesIdOf = (m: Meeting) => m.series_id ?? m.series?.id ?? null;

/** Does the meeting contain every word of the search (case ignored)? */
function matches(m: Meeting, words: string[]): boolean {
  if (words.length === 0) return true;
  const hay = [
    m.title,
    m.participants.join(" "),
    m.agenda,
    m.summary,
    m.headline,
    m.series?.name,
  ]
    .filter(Boolean)
    .join(" ")
    .toLowerCase();
  return words.every((w) => hay.includes(w));
}

type Row =
  | { kind: "meeting"; meeting: Meeting }
  | {
      kind: "series";
      id: number;
      name: string;
      sessions: Meeting[];
      total: number;
    };

/** Top-level rows, newest first: one-off meetings as they are, sessions folded into their recurring meeting.
 *  `all` is the unfiltered list, so a recurring meeting can say "2 of 5 sessions". */
function buildRows(shown: Meeting[], all: Meeting[]): Row[] {
  const totals = new Map<number, number>();
  for (const m of all) {
    const sid = seriesIdOf(m);
    if (sid != null) totals.set(sid, (totals.get(sid) ?? 0) + 1);
  }
  const rows: Row[] = [];
  const groups = new Map<number, Extract<Row, { kind: "series" }>>();
  // meetings arrive newest first, so a group lands where its newest session would have been.
  for (const m of shown) {
    const sid = seriesIdOf(m);
    if (sid == null) {
      rows.push({ kind: "meeting", meeting: m });
      continue;
    }
    let group = groups.get(sid);
    if (!group) {
      group = {
        kind: "series",
        id: sid,
        name: m.series?.name ?? `Recurring meeting #${sid}`,
        sessions: [],
        total: totals.get(sid) ?? 0,
      };
      groups.set(sid, group);
      rows.push(group);
    }
    group.sessions.push(m);
  }
  return rows;
}

/** A checkbox beside a row (outside <details>, so ticking it never opens the row). */
function RowCheck({
  checked,
  indeterminate = false,
  onChange,
  label,
}: {
  checked: boolean;
  indeterminate?: boolean;
  onChange: (checked: boolean) => void;
  label: string;
}) {
  return (
    <input
      type="checkbox"
      className="row-check"
      checked={checked}
      ref={(el) => {
        if (el) el.indeterminate = indeterminate;
      }}
      onChange={(e) => onChange(e.target.checked)}
      aria-label={label}
    />
  );
}

function MeetingRow({
  m,
  label,
  rev,
}: {
  m: Meeting;
  label?: string;
  rev: number;
}) {
  const [open, setOpen] = useState(false);
  const [full, setFull] = useState<Meeting | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Something changed elsewhere (rev) or this meeting was saved again: drop the copy we hold.
  useEffect(() => {
    setFull(null);
  }, [rev, m.updated_at]);

  // Fetch the full record (transcript included) only while the row is open.
  useEffect(() => {
    if (!open || full) return;
    let cancelled = false;
    setError(null);
    api
      .getMeeting(m.id)
      .then((r) => !cancelled && setFull(r))
      .catch((err) => !cancelled && setError(errorMessage(err)));
    return () => {
      cancelled = true;
    };
  }, [open, full, m.id]);

  return (
    <details
      className="meeting-row"
      onToggle={(e) => setOpen((e.currentTarget as HTMLDetailsElement).open)}
    >
      <summary>
        <Icon name="chevron" className="chevron" />
        <span className="row-main">
          <span className="row-title">
            {label && <span className="muted">{label}</span>} {m.title}
          </span>
          <span className="row-short">{shortExplanation(m)}</span>
        </span>
        <span className="row-meta">
          <span className={`badge status-${m.status}`}>
            {statusLabel(m.status)}
          </span>
          <span className="muted small">
            {(m.created_at || "").slice(0, 10)} ·{" "}
            {`${m.participants.length} people`}
          </span>
        </span>
      </summary>
      {open &&
        (full ? (
          <MeetingView meeting={full} />
        ) : error ? (
          <p className="status status-error">{`Could not load this meeting: ${error}`}</p>
        ) : (
          <p className="muted">{"Loading…"}</p>
        ))}
    </details>
  );
}

interface SelectProps {
  selecting: boolean;
  picked: Set<number>;
  setPicked: (ids: number[], on: boolean) => void;
}

function SeriesRow({
  name,
  sessions,
  total,
  rev,
  filtered,
  select,
}: {
  name: string;
  sessions: Meeting[];
  total: number;
  rev: number;
  filtered: boolean;
  select: SelectProps;
}) {
  const latest = sessions[0];
  const count = sessions.length;
  const ids = sessions.map((m) => m.id);
  const pickedHere = ids.filter((id) => select.picked.has(id)).length;
  const what =
    filtered && count < total
      ? `${count} of ${total} sessions`
      : `${count} session${count === 1 ? "" : "s"}`;
  return (
    <div className={`list-item ${select.selecting ? "selecting" : ""}`}>
      {select.selecting && (
        <RowCheck
          checked={pickedHere === count}
          indeterminate={pickedHere > 0 && pickedHere < count}
          onChange={(on) => select.setPicked(ids, on)}
          label={`Select all shown sessions of ${name}`}
        />
      )}
      {/* While searching or filtering, the matching sessions are shown open. */}
      <details className="meeting-row series-row" open={filtered || undefined}>
        <summary>
          <Icon name="chevron" className="chevron" />
          <span className="row-main">
            <span className="row-title">{name}</span>
            <span className="row-short">{`${what} · latest: ${latest.title}`}</span>
          </span>
          {/* Tags sit at the right edge, like the status tag on one-off meeting rows. */}
          <span className="row-meta">
            <span className="badge">{"Recurring"}</span>
            <span className="muted small">{`last ${(latest.created_at || "").slice(0, 10)}`}</span>
          </span>
        </summary>
        <ul className="meeting-list session-list">
          {sessions.map((m) => (
            <li
              key={m.id}
              className={`list-item ${select.selecting ? "selecting" : ""}`}
            >
              {select.selecting && (
                <RowCheck
                  checked={select.picked.has(m.id)}
                  onChange={(on) => select.setPicked([m.id], on)}
                  label={`Select ${m.title}`}
                />
              )}
              <MeetingRow
                m={m}
                label={m.series ? `Session ${m.series.session_no}` : undefined}
                rev={rev}
              />
            </li>
          ))}
        </ul>
      </details>
    </div>
  );
}

export function ListPage({
  meetings,
  rev,
  onDeleted,
}: {
  meetings: Meeting[];
  rev: number;
  /** After deleting: the app re-reads its meeting list (sidebar, selected meeting). */
  onDeleted?: () => Promise<void> | void;
}) {
  const [details, setDetails] = useState<Meeting[]>(meetings);
  const [status, setStatus] = useState<StatusMsg | null>(null);
  const [query, setQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [kindFilter, setKindFilter] = useState<KindFilter>("all");
  const [selecting, setSelecting] = useState(false);
  const [picked, setPickedState] = useState<Set<number>>(new Set());
  const [confirming, setConfirming] = useState(false);
  const [deleting, setDeleting] = useState(false);

  // One light request for the whole list (no transcripts), re-read when anything changes (rev),
  // so a new summary or status shows here without reloading the page.
  useEffect(() => {
    let cancelled = false;
    api
      .listMeetings()
      .then((list) => !cancelled && setDetails(list))
      .catch(
        (err) =>
          !cancelled &&
          setStatus(fail(`Could not load the list: ${errorMessage(err)}`)),
      );
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [meetings, rev]);

  const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const filtered =
    words.length > 0 || statusFilter !== "all" || kindFilter !== "all";
  const shown = useMemo(
    () =>
      details.filter((m) => {
        if (statusFilter !== "all" && m.status !== statusFilter) return false;
        const recurring = seriesIdOf(m) != null;
        if (kindFilter === "oneoff" && recurring) return false;
        if (kindFilter === "recurring" && !recurring) return false;
        return matches(m, words);
      }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [details, statusFilter, kindFilter, query],
  );

  // A meeting that is no longer shown (filtered out or deleted) cannot stay picked.
  useEffect(() => {
    setPickedState((cur) => {
      const ids = new Set(shown.map((m) => m.id));
      const next = new Set([...cur].filter((id) => ids.has(id)));
      return next.size === cur.size ? cur : next;
    });
  }, [shown]);
  useEffect(() => {
    if (picked.size === 0) setConfirming(false);
  }, [picked]);

  const setPicked = (ids: number[], on: boolean) =>
    setPickedState((cur) => {
      const next = new Set(cur);
      for (const id of ids) {
        if (on) next.add(id);
        else next.delete(id);
      }
      return next;
    });

  function stopSelecting() {
    setSelecting(false);
    setPickedState(new Set());
    setConfirming(false);
  }

  function clearFilters() {
    setQuery("");
    setStatusFilter("all");
    setKindFilter("all");
  }

  async function deletePicked() {
    const targets = details.filter((m) => picked.has(m.id));
    if (targets.length === 0) return;
    setDeleting(true);
    setStatus(
      busy(
        `Deleting ${targets.length} meeting${targets.length === 1 ? "" : "s"}…`,
      ),
    );
    const failed: string[] = [];
    for (const m of targets) {
      try {
        await api.deleteMeeting(m.id);
      } catch (err) {
        failed.push(`“${m.title}” (${errorMessage(err)})`);
      }
    }
    const done = targets.length - failed.length;
    try {
      setDetails(await api.listMeetings());
    } catch {
      // the next change (rev) reloads it
    }
    await onDeleted?.();
    setDeleting(false);
    setConfirming(false);
    setPickedState(new Set());
    if (failed.length === 0) {
      setSelecting(false);
      setStatus(ok(`Deleted ${done} meeting${done === 1 ? "" : "s"}.`));
    } else {
      setStatus(
        fail(`Deleted ${done}, but could not delete ${failed.join(", ")}.`),
      );
    }
  }

  const rows = buildRows(shown, details);
  const oneOff = buildRows(details, details).filter(
    (r) => r.kind === "meeting",
  ).length;
  const series = buildRows(details, details).length - oneOff;
  const heading =
    details.length === 1 ? "1 Meeting" : `${details.length} Meetings`;
  const allShownPicked =
    shown.length > 0 && shown.every((m) => picked.has(m.id));
  const somePicked = picked.size > 0;
  const n = picked.size;
  const select: SelectProps = { selecting, picked, setPicked };

  // Search and filters sit above the "Archive" heading.
  const toolbar = details.length > 0 && (
    <div className="list-toolbar">
      <label className="list-search">
        <Icon name="search" size={16} />
        <input
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder={"Search title, people, agenda or summary"}
          aria-label={"Search meetings"}
          onKeyDown={(e) => {
            if (e.key === "Escape") setQuery("");
          }}
        />
      </label>
      <select
        value={statusFilter}
        onChange={(e) => setStatusFilter(e.target.value as StatusFilter)}
        aria-label={"Filter by status"}
      >
        <option value="all">{"All statuses"}</option>
        {STATUS_OPTIONS.map((s) => (
          <option key={s} value={s}>
            {statusLabel(s)}
          </option>
        ))}
      </select>
      <select
        value={kindFilter}
        onChange={(e) => setKindFilter(e.target.value as KindFilter)}
        aria-label={"Filter by kind"}
      >
        <option value="all">{"All kinds"}</option>
        <option value="oneoff">{"One-off"}</option>
        <option value="recurring">{"Recurring"}</option>
      </select>
      {!selecting && (
        <button
          className="secondary"
          onClick={() => {
            setStatus(null);
            setSelecting(true);
          }}
        >
          <Icon name="check" /> {"Select"}
        </button>
      )}
    </div>
  );

  return (
    <Section
      top={toolbar}
      label={"Archive"}
      title={heading}
      intro={
        series > 0 ? (
          <p className="muted">
            {`${oneOff} one-off · ${series} recurring meeting${series === 1 ? "" : "s"}. Open a recurring meeting to pick a session.`}
          </p>
        ) : undefined
      }
    >
      {selecting && (
        <div
          className="list-selectbar"
          role="region"
          aria-label={"Selected meetings"}
        >
          <label className="check">
            <input
              type="checkbox"
              checked={allShownPicked}
              ref={(el) => {
                if (el) el.indeterminate = somePicked && !allShownPicked;
              }}
              onChange={(e) =>
                setPicked(
                  shown.map((m) => m.id),
                  e.target.checked,
                )
              }
              disabled={shown.length === 0 || deleting}
            />
            <span>
              {filtered
                ? `Select all shown (${shown.length})`
                : `Select all (${shown.length})`}
            </span>
          </label>
          <span className="muted small">{`${n} selected`}</span>
          <span className="list-selectbar-actions">
            {confirming ? (
              <>
                <button
                  className="danger"
                  onClick={deletePicked}
                  disabled={deleting}
                >
                  {`Yes, delete ${n}`}
                </button>
                <button
                  className="secondary"
                  onClick={() => setConfirming(false)}
                  disabled={deleting}
                >
                  {"Cancel"}
                </button>
              </>
            ) : (
              <>
                <button
                  className="danger-outline"
                  onClick={() => {
                    setConfirming(true);
                    setStatus(
                      info(
                        `Delete ${n} meeting${n === 1 ? "" : "s"} for good? Their transcripts, voice enrollments, recordings and chatbot history are deleted too.`,
                      ),
                    );
                  }}
                  disabled={!somePicked || deleting}
                >
                  <Icon name="trash" /> {n > 0 ? `Delete ${n}` : "Delete"}
                </button>
                <button
                  className="ghost"
                  onClick={stopSelecting}
                  disabled={deleting}
                >
                  {"Done"}
                </button>
              </>
            )}
          </span>
        </div>
      )}

      <Status msg={status} />
      {details.length === 0 && <p className="muted">{"No meetings yet."}</p>}
      {details.length > 0 && shown.length === 0 && (
        <p className="muted">
          {"No meetings match. "}
          <button className="link-btn" onClick={clearFilters}>
            {"Clear search and filters"}
          </button>
        </p>
      )}
      {filtered && shown.length > 0 && (
        <p className="muted small list-count">
          {`Showing ${shown.length} of ${details.length}. `}
          <button className="link-btn" onClick={clearFilters}>
            {"Clear"}
          </button>
        </p>
      )}
      <ul className="meeting-list">
        {rows.map((r) =>
          r.kind === "meeting" ? (
            <li
              key={`m-${r.meeting.id}`}
              className={`list-item ${selecting ? "selecting" : ""}`}
            >
              {selecting && (
                <RowCheck
                  checked={picked.has(r.meeting.id)}
                  onChange={(on) => setPicked([r.meeting.id], on)}
                  label={`Select ${r.meeting.title}`}
                />
              )}
              <MeetingRow m={r.meeting} rev={rev} />
            </li>
          ) : (
            <li key={`s-${r.id}`}>
              <SeriesRow
                name={r.name}
                sessions={r.sessions}
                total={r.total}
                rev={rev}
                filtered={filtered}
                select={select}
              />
            </li>
          ),
        )}
      </ul>
    </Section>
  );
}
