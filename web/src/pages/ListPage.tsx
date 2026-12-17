import { useEffect, useState } from "react";
import { api, errorMessage } from "../api";
import { MeetingView } from "../components/MeetingView";
import { Icon } from "../components/Icon";
import { Status, fail, type StatusMsg } from "../components/Status";
import { Section } from "../components/Section";
import { statusLabel } from "../meetingStatus";
import type { Meeting } from "../types";

// Tab 5: every meeting as a compact row (title + one-line explanation). The ▸ toggle opens the
// full record (summary, decisions, action items, transcript). <details> keeps it keyboard- and
// screen-reader-friendly without extra code.
//
// The list comes from the light list endpoint (no transcripts, just utterance_count); a row
// fetches its full record only when it is opened.
//
// Sessions of a recurring meeting are not listed one by one at the top level: the recurring
// meeting gets a single row, and opening it lists its sessions (each opens like any meeting).

const SHORT_MAX = 140;

/** One line that explains the meeting: the summary's first sentence, else the agenda. */
function shortExplanation(m: Meeting): string {
  const summary = (m.summary || "").trim();
  if (summary) {
    const first = summary.split(/(?<=[.!?。])\s+|\n/)[0].trim();
    return first.length > SHORT_MAX ? `${first.slice(0, SHORT_MAX - 1).trimEnd()}…` : first;
  }
  if (m.agenda?.trim()) return m.agenda.trim();
  const n = m.utterance_count ?? m.transcript?.length ?? 0;
  return n
    ? `Not summarized yet · ${n} utterances`
    : "No transcript yet";
}

type Row =
  | { kind: "meeting"; meeting: Meeting }
  | { kind: "series"; id: number; name: string; sessions: Meeting[] };

/** Top-level rows, newest first: one-off meetings as they are, sessions folded into their recurring meeting. */
function buildRows(meetings: Meeting[]): Row[] {
  const rows: Row[] = [];
  const groups = new Map<number, Extract<Row, { kind: "series" }>>();
  // meetings arrive newest first, so a group lands where its newest session would have been.
  for (const m of meetings) {
    const sid = m.series_id ?? m.series?.id ?? null;
    if (sid == null) {
      rows.push({ kind: "meeting", meeting: m });
      continue;
    }
    let group = groups.get(sid);
    if (!group) {
      group = { kind: "series", id: sid, name: m.series?.name ?? `Recurring meeting #${sid}`, sessions: [] };
      groups.set(sid, group);
      rows.push(group);
    }
    group.sessions.push(m);
  }
  return rows;
}

function MeetingRow({ m, label, rev }: { m: Meeting; label?: string; rev: number }) {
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
    <details className="meeting-row" onToggle={(e) => setOpen((e.currentTarget as HTMLDetailsElement).open)}>
      <summary>
        <Icon name="chevron" className="chevron" />
        <span className="row-main">
          <span className="row-title">
            {label && <span className="muted">{label}</span>} {m.title}
          </span>
          <span className="row-short">{shortExplanation(m)}</span>
        </span>
        <span className="row-meta">
          <span className={`badge status-${m.status}`}>{statusLabel(m.status)}</span>
          <span className="muted small">
            {(m.created_at || "").slice(0, 10)} · {`${m.participants.length} people`}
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

function SeriesRow({ name, sessions, rev }: { name: string; sessions: Meeting[]; rev: number }) {
  const latest = sessions[0];
  const count = sessions.length;
  return (
    <details className="meeting-row series-row">
      <summary>
        <Icon name="chevron" className="chevron" />
        <span className="row-main">
          <span className="row-title">{name}</span>
          <span className="row-short">
            {`${count} session${count === 1 ? "" : "s"} · latest: ${latest.title}`}
          </span>
        </span>
        {/* Tags sit at the right edge, like the status tag on one-off meeting rows. */}
        <span className="row-meta">
          <span className="badge">{"Recurring"}</span>
          <span className="muted small">{`last ${(latest.created_at || "").slice(0, 10)}`}</span>
        </span>
      </summary>
      <ul className="meeting-list session-list">
        {sessions.map((m) => (
          <li key={m.id}>
            <MeetingRow m={m} label={m.series ? `Session ${m.series.session_no}` : undefined} rev={rev} />
          </li>
        ))}
      </ul>
    </details>
  );
}

export function ListPage({ meetings, rev }: { meetings: Meeting[]; rev: number }) {
  const [details, setDetails] = useState<Meeting[]>(meetings);
  const [status, setStatus] = useState<StatusMsg | null>(null);

  // One light request for the whole list (no transcripts), re-read when anything changes (rev),
  // so a new summary or status shows here without reloading the page.
  useEffect(() => {
    let cancelled = false;
    api
      .listMeetings()
      .then((list) => !cancelled && setDetails(list))
      .catch(
        (err) =>
          !cancelled && setStatus(fail(`Could not load the list: ${errorMessage(err)}`)),
      );
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [meetings, rev]);

  const rows = buildRows(details);
  const oneOff = rows.filter((r) => r.kind === "meeting").length;
  const series = rows.length - oneOff;
  const heading =
    details.length === 1 ? "1 Meeting" : `${details.length} Meetings`;

  return (
    <Section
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
      <Status msg={status} />
      {details.length === 0 && <p className="muted">{"No meetings yet."}</p>}
      <ul className="meeting-list">
        {rows.map((r) =>
          r.kind === "meeting" ? (
            <li key={`m-${r.meeting.id}`}>
              <MeetingRow m={r.meeting} rev={rev} />
            </li>
          ) : (
            <li key={`s-${r.id}`}>
              <SeriesRow name={r.name} sessions={r.sessions} rev={rev} />
            </li>
          ),
        )}
      </ul>
    </Section>
  );
}
