import { useEffect, useState } from "react";
import { api, errorMessage } from "../api";
import { MeetingView } from "../components/MeetingView";
import { Icon } from "../components/Icon";
import { Status, fail, type StatusMsg } from "../components/Status";
import { Section } from "../components/Section";
import type { Meeting } from "../types";

// Tab 5: every meeting as a compact row (title + one-line explanation). The ▸ toggle opens the
// full record (summary, decisions, action items, transcript). <details> keeps it keyboard- and
// screen-reader-friendly without extra code.

const SHORT_MAX = 140;

/** One line that explains the meeting: the summary's first sentence, else the agenda. */
function shortExplanation(m: Meeting): string {
  const summary = (m.summary || "").trim();
  if (summary) {
    const first = summary.split(/(?<=[.!?。])\s+|\n/)[0].trim();
    return first.length > SHORT_MAX ? `${first.slice(0, SHORT_MAX - 1).trimEnd()}…` : first;
  }
  if (m.agenda?.trim()) return m.agenda.trim();
  const n = m.transcript?.length ?? 0;
  return n
    ? `Not analyzed yet · ${n} utterances`
    : "No transcript yet";
}

export function ListPage({ meetings, rev }: { meetings: Meeting[]; rev: number }) {
  const [details, setDetails] = useState<Meeting[]>([]);
  const [status, setStatus] = useState<StatusMsg | null>(null);

  // The list endpoint may return summary rows; fetch full records for display.
  useEffect(() => {
    let cancelled = false;
    Promise.all(meetings.map((m) => api.getMeeting(m.id)))
      .then((full) => !cancelled && setDetails(full))
      .catch(
        (err) =>
          !cancelled && setStatus(fail(`Could not load the list: ${errorMessage(err)}`)),
      );
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [meetings, rev]);

  return (
    <Section label={"Archive"} title={(meetings.length === 1 ? "1 meeting" : `${meetings.length} meetings`)}
    >
      <Status msg={status} />
      {meetings.length === 0 && <p className="muted">{"No meetings yet."}</p>}
      <ul className="meeting-list">
        {details.map((m) => (
          <li key={m.id}>
            <details className="meeting-row">
              <summary>
                <Icon name="chevron" className="chevron" />
                <span className="row-main">
                  <span className="row-title">
                    <span className="muted">#{m.id}</span> {m.title}
                  </span>
                  <span className="row-short">{shortExplanation(m)}</span>
                </span>
                <span className="row-meta">
                  <span className={`badge status-${m.status}`}>{m.status}</span>
                  <span className="muted small">
                    {(m.created_at || "").slice(0, 10)} ·{" "}
                    {`${m.participants.length} people`}
                  </span>
                </span>
              </summary>
              <MeetingView meeting={m} />
            </details>
          </li>
        ))}
      </ul>
    </Section>
  );
}
