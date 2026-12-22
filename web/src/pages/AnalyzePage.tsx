import { useEffect, useState } from "react";
import { api, errorMessage, jobs } from "../api";
import { MeetingView } from "../components/MeetingView";
import { SpeakerNames } from "../components/SpeakerNames";
import { Icon } from "../components/Icon";
import { ProgressBar, fromJob, type Progress } from "../components/ProgressBar";
import { Status, fail, ok, type StatusMsg } from "../components/Status";
import { Section } from "../components/Section";
import { SlackPanel, channelLabel } from "../components/SlackPanel";
import { EmailPanel } from "../components/EmailPanel";
import { SummaryEditor } from "../components/SummaryEditor";
import type { Meeting, SlackChannel } from "../types";

interface Props {
  meetingId: number | null;
  /** Bumps whenever any tab changes a meeting (e.g. "End meeting and create notes" in step 3). */
  rev: number;
  onUpdated: () => void;
  /** After Summary ▸ Edit saves: the app re-reads the meeting list so the sidebar shows the new title. */
  onMeetingSaved?: () => void;
  /** Go to Settings ▸ Slack (Slack/Teams channels) or ▸ Email (address book). */
  onOpenSettings: (section: "slack" | "email") => void;
}

// Shows the analysis saved for the selected meeting. "End meeting and create notes" runs the
// same LangGraph analysis and saves it, so its result appears here too.
export function AnalyzePage({ meetingId, rev, onUpdated, onMeetingSaved, onOpenSettings }: Props) {
  const [status, setStatus] = useState<StatusMsg | null>(null);
  const [meeting, setMeeting] = useState<Meeting | null>(null);
  const [running, setRunning] = useState(false);
  const [progress, setProgress] = useState<Progress | null>(null);
  // Which share panel is open under the buttons (one at a time).
  const [share, setShare] = useState<"slack" | "email" | null>(null);
  const slackOpen = share === "slack";
  const emailOpen = share === "email";
  const [slackSelected, setSlackSelected] = useState<SlackChannel[]>([]);
  const [sending, setSending] = useState(false);
  const [slackStatus, setSlackStatus] = useState<StatusMsg | null>(null);
  // Set after speakers are renamed: the summary text was patched word by word, so offer a rewrite.
  const [renamedHint, setRenamedHint] = useState(false);
  // Summary ▸ Edit: the summary, decisions and action items turn into fields until Save or Cancel.
  const [editing, setEditing] = useState(false);
  useEffect(() => setEditing(false), [meetingId]);

  useEffect(() => {
    if (meetingId == null) {
      setMeeting(null);
      return;
    }
    let cancelled = false;
    api
      .getMeeting(meetingId)
      .then((m) => !cancelled && setMeeting(m))
      .catch(
        (err) =>
          !cancelled && setStatus(fail(`Could not load the meeting: ${errorMessage(err)}`)),
      );
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [meetingId, rev]);

  // Summaries made before one-line summaries existed: write the line once, the first time it is shown.
  const needsHeadline = meeting && meeting.id === meetingId && meeting.summary && !meeting.headline ? meeting.id : null;
  useEffect(() => {
    if (needsHeadline == null) return;
    let cancelled = false;
    api
      .makeHeadline(needsHeadline)
      .then((m) => !cancelled && setMeeting((cur) => (cur && cur.id === m.id ? { ...cur, headline: m.headline } : cur)))
      .catch(() => undefined); // the head just shows no line
    return () => {
      cancelled = true;
    };
  }, [needsHeadline]);

  useEffect(() => {
    if (!running) setStatus(null);
    setSlackStatus(null);
    setRenamedHint(false);
  }, [meetingId]); // eslint-disable-line react-hooks/exhaustive-deps

  /** Post this meeting's summary to every checked channel at once; report each channel. */
  async function sendToSlack() {
    if (meetingId == null || slackSelected.length === 0) return;
    const targets = slackSelected;
    setSending(true);
    setSlackStatus(null);
    const results = await Promise.allSettled(targets.map((c) => api.sendSlack(meetingId, c.id)));
    const sent: string[] = [];
    const failed: string[] = [];
    results.forEach((r, i) => {
      if (r.status === "fulfilled") sent.push(channelLabel(targets[i]));
      else failed.push(`${channelLabel(targets[i])}: ${errorMessage(r.reason)}`);
    });
    setSending(false);
    if (failed.length === 0) setSlackStatus(ok(`Sent the summary to ${sent.join(", ")}.`));
    else
      setSlackStatus(
        fail((sent.length ? `Sent to ${sent.join(", ")}. ` : "") + `Failed — ${failed.join(" · ")}`),
      );
  }

  async function run() {
    if (meetingId == null) return setStatus(fail("Choose a meeting."));
    setRunning(true);
    setStatus(null);
    setRenamedHint(false);
    setProgress({ percent: 0, message: "Starting…", active: true });
    try {
      setMeeting(await jobs.analyze(meetingId, (state) => setProgress(fromJob(state))));
      setStatus(ok("Meeting summary is ready."));
      onUpdated();
    } catch (err) {
      setStatus(fail(`Meeting summary failed: ${errorMessage(err)}`));
    } finally {
      setRunning(false);
      setProgress(null);
    }
  }

  // Card head: the meeting itself (when / which series, its name, the gist of the summary).
  const current = meeting && meeting.id === meetingId ? meeting : null;
  const headLabel = current
    ? [
        current.created_at?.slice(0, 16),
        current.series ? `${current.series.name} · Session ${current.series.session_no}` : "One-off meeting",
      ]
        .filter(Boolean)
        .join(" · ")
    : "Meeting summary";
  const headTitle = current ? current.title : meetingId == null ? "No meeting chosen" : "Loading…";
  const gist = current?.summary ? current.headline || null : null;

  const analyzed = Boolean(meeting && (meeting.summary || meeting.decisions?.length || meeting.action_items?.length));

  return (
    <Section
      label={headLabel}
      title={headTitle}
      intro={gist ? <p className="summary-gist">{gist}</p> : undefined}
    >
      <div className="row">
        {analyzed ? (
          <>
            {/* With a summary, sharing it is the main action; rewriting it is the rare one. */}
            <button
              onClick={() => setShare((s) => (s === "slack" ? null : "slack"))}
              aria-expanded={slackOpen}
              aria-controls="summary-slack"
            >
              <Icon name="send" />
              {"Send to Slack"}
            </button>
            <button
              className="secondary"
              onClick={() => setShare((s) => (s === "email" ? null : "email"))}
              aria-expanded={emailOpen}
              aria-controls="summary-email"
            >
              <Icon name="mail" />
              {"Send by Email"}
            </button>
            <button
              className="secondary"
              onClick={() => {
                setShare(null);
                setEditing(true);
              }}
              disabled={editing || running}
              title="Change the summary, decisions and action items yourself"
            >
              <Icon name="edit" />
              {"Edit"}
            </button>
            <button
              className="ghost"
              onClick={run}
              disabled={running || editing}
              title="Write the summary, decisions and action items again from the transcript"
            >
              <Icon name="refresh" />
              {"Regenerate"}
            </button>
          </>
        ) : (
          <button onClick={run} disabled={running || meetingId == null}>
            <Icon name="sparkle" />
            {"Create meeting summary"}
          </button>
        )}
      </div>
      {/* Kept mounted while closed so the checked channels are ready when it opens. */}
      <div id="summary-slack" className="summary-slack" hidden={!slackOpen || !analyzed}>
        <SlackPanel
          selected={slackSelected}
          onSelect={setSlackSelected}
          onSend={sendToSlack}
          sending={sending}
          rev={rev}
          onManage={() => onOpenSettings("slack")}
        />
        <Status msg={slackStatus} />
      </div>
      <div id="summary-email" className="summary-slack" hidden={!emailOpen || !analyzed}>
        {meetingId != null && (
          <EmailPanel meetingId={meetingId} rev={rev} onManage={() => onOpenSettings("email")} />
        )}
      </div>
      <ProgressBar progress={progress} />
      <Status msg={status} />
      {meetingId == null ? (
        <p className="muted">{"Choose a meeting on the left."}</p>
      ) : meeting && meeting.id === meetingId ? (
        <>
          {!analyzed && (
            <p className="muted">
              {"No meeting summary yet. If the meeting has a transcript, create one with the button above (“End meeting and create notes” on the Live Meeting page makes it automatically)."}
            </p>
          )}
          <SpeakerNames
            meeting={meeting}
            onRenamed={(m) => {
              setMeeting(m);
              setRenamedHint(Boolean(m.summary || m.decisions?.length || m.action_items?.length));
              onUpdated();
            }}
          />
          {renamedHint && (
            <div className="regen-hint" role="status">
              <span>
                {"The new names were put into the summary word for word, so some sentences may read oddly. Write the summary again with the new names?"}
              </span>
              <span className="regen-hint-actions">
                <button className="secondary" onClick={run} disabled={running}>
                  <Icon name="refresh" />
                  {"Regenerate"}
                </button>
                <button className="ghost" onClick={() => setRenamedHint(false)}>
                  {"Keep as is"}
                </button>
              </span>
            </div>
          )}
          {editing ? (
            <SummaryEditor
              meeting={meeting}
              onCancel={() => setEditing(false)}
              onSaved={(m) => {
                setMeeting(m);
                setEditing(false);
                setRenamedHint(false);
                setStatus(ok("Saved your changes to the summary."));
                onUpdated();
                onMeetingSaved?.();
              }}
            />
          ) : (
            <MeetingView meeting={meeting} headless />
          )}
        </>
      ) : null}
    </Section>
  );
}
