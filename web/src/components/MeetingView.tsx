import { statusLabel } from "../meetingStatus";
import type { Meeting, Utterance } from "../types";
import { SessionChangesView } from "./TaskChanges";

export function TranscriptList({ utterances, empty }: { utterances?: Utterance[]; empty?: string }) {
  if (!utterances || utterances.length === 0) {
    return <p className="muted">{empty ?? "No speech recognized yet."}</p>;
  }
  return (
    <ol className="transcript">
      {utterances.map((u) => (
        <li key={`${u.seq}-${u.speaker}`}>
          {u.timestamp && <time>{u.timestamp}</time>}
          <strong>{u.speaker}</strong>
          <span>{u.text}</span>
        </li>
      ))}
    </ol>
  );
}

/** headless: the page already shows the name and series above (Meeting Summary). */
export function MeetingView({ meeting, headless = false }: { meeting: Meeting; headless?: boolean }) {
  const meta = meeting.analysis_meta;
  const none = "(none)";
  return (
    <article className="meeting">
      {!headless && (
        <header>
          <h3>
            {meeting.title}
          </h3>
          <span className={`badge status-${meeting.status}`}>{statusLabel(meeting.status)}</span>
        </header>
      )}
      {headless ? null : meeting.series ? (
        <p className="session-tag">
          {`Session ${meeting.series.session_no} of `}
          <strong>{meeting.series.name}</strong>
          {" (recurring meeting)"}
        </p>
      ) : (
        meeting.series_id == null && <p className="session-tag muted">{"One-off meeting"}</p>
      )}
      <dl className="facts">
        <dt>{"Participants"}</dt>
        <dd>{meeting.participants.join(", ") || none}</dd>
        <dt>{"Agenda"}</dt>
        <dd>{meeting.agenda || none}</dd>
        <dt>{"Created / updated"}</dt>
        <dd>
          {meeting.created_at} / {meeting.updated_at}
        </dd>
        {meta && (
          <>
            <dt>{"Summary engine"}</dt>
            <dd>
              <code>{meta.engine}</code> · accuracy <code>{meta.accuracy_score}</code>
            </dd>
          </>
        )}
      </dl>

      {meeting.summary && (
        <section>
          <h4>{"Summary"}</h4>
          <p className="prewrap">{meeting.summary}</p>
        </section>
      )}
      {meeting.decisions && meeting.decisions.length > 0 && (
        <section>
          <h4>{"Decisions"}</h4>
          <ul>
            {meeting.decisions.map((d, i) => (
              <li key={i}>{d}</li>
            ))}
          </ul>
        </section>
      )}
      {meeting.action_items && meeting.action_items.length > 0 && (
        <section>
          <h4>{"Action Items"}</h4>
          <ul className="actions">
            {meeting.action_items.map((a, i) => (
              <li key={i}>
                <span className="badge">{a.status ?? "open"}</span>
                <strong>{a.assignee ?? "?"}</strong> {a.task}
              </li>
            ))}
          </ul>
        </section>
      )}
      {meeting.series_id != null && (
        <SessionChangesView meetingId={meeting.id} version={`${meeting.updated_at}-${meeting.status}`} />
      )}
      {meeting.transcript && meeting.transcript.length > 0 && (
        <details>
          <summary>
            {`Transcript (${meeting.transcript.length} utterances)`}
          </summary>
          <TranscriptList utterances={meeting.transcript} />
        </details>
      )}
    </article>
  );
}
