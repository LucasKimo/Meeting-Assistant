import { useEffect, useState } from "react";
import { api, errorMessage, jobs } from "../api";
import { MeetingView } from "../components/MeetingView";
import { Icon } from "../components/Icon";
import { ProgressBar, fromJob, type Progress } from "../components/ProgressBar";
import { Status, fail, ok, type StatusMsg } from "../components/Status";
import { Section } from "../components/Section";
import type { Meeting } from "../types";

interface Props {
  meetingId: number | null;
  /** Bumps whenever any tab changes a meeting (e.g. "End meeting and create notes" in step 3). */
  rev: number;
  onUpdated: () => void;
}

// Shows the analysis saved for the selected meeting. "End meeting and create notes" runs the
// same LangGraph analysis and saves it, so its result appears here too.
export function AnalyzePage({ meetingId, rev, onUpdated }: Props) {
  const [status, setStatus] = useState<StatusMsg | null>(null);
  const [meeting, setMeeting] = useState<Meeting | null>(null);
  const [running, setRunning] = useState(false);
  const [progress, setProgress] = useState<Progress | null>(null);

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

  useEffect(() => {
    if (!running) setStatus(null);
  }, [meetingId]); // eslint-disable-line react-hooks/exhaustive-deps

  async function run() {
    if (meetingId == null) return setStatus(fail("Choose a meeting."));
    setRunning(true);
    setStatus(null);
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

  const analyzed = Boolean(meeting && (meeting.summary || meeting.decisions?.length || meeting.action_items?.length));

  return (
    <Section label={"Analysis"} title={"Summary, decisions, actions"}
      intro={
        <>
          <p className="muted">
              {"Builds the meeting summary from the transcript (summary → decisions → action items → check) and saves it. “End meeting and create notes” on the Live meeting page makes the same summary, and it shows up here."}
          </p>
        </>
      }
    >
      <div className="row">
        <button onClick={run} disabled={running || meetingId == null}>
          <Icon name="sparkle" />
          {analyzed ? "Regenerate summary" : "Create meeting summary"}
        </button>
      </div>
      <ProgressBar progress={progress} />
      <Status msg={status} />
      {meetingId == null ? (
        <p className="muted">{"Choose a meeting above."}</p>
      ) : meeting && meeting.id === meetingId ? (
        <>
          {!analyzed && (
            <p className="muted">
              {"No meeting summary yet. If the meeting has a transcript, create one with the button above."}
            </p>
          )}
          <MeetingView meeting={meeting} />
        </>
      ) : null}
    </Section>
  );
}
