import { useState } from "react";
import { api, errorMessage, jobs } from "../api";
import { MeetingView } from "../components/MeetingView";
import { Icon } from "../components/Icon";
import { ProgressBar, fromJob, type Progress } from "../components/ProgressBar";
import { Status, fail, ok, type StatusMsg } from "../components/Status";
import { Section } from "../components/Section";
import type { Meeting, TranscribeResponse } from "../types";

// Tab 2: make a NEW meeting from a recording. Existing meetings are never overwritten.
//
// Order matters: transcribe first, and only create the meeting once that worked, so a failed
// upload does not leave an empty meeting behind. The ASR service (:8001) splits the audio by
// speaker (pyannote) and transcribes each part (Qwen3-ASR); the speaker labels it finds
// (SPEAKER_00, SPEAKER_01, ...) become the meeting's participants.
//
// Progress bar: upload 0-5 % (real bytes), server job 5-95 % (pyannote steps, model load,
// transcribed parts), creating + saving the meeting 95-100 %.

interface Props {
  /** Called with the new meeting so the app can refresh the list and select it. */
  onCreated: (meeting: Meeting) => Promise<void>;
}

export function TranscriptPage({ onCreated }: Props) {
  const [title, setTitle] = useState("");
  const [agenda, setAgenda] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [fileKey, setFileKey] = useState(0); // remount the file input to clear it
  const [status, setStatus] = useState<StatusMsg | null>(null);
  const [meeting, setMeeting] = useState<Meeting | null>(null);
  const [progress, setProgress] = useState<Progress | null>(null);

  const working = progress !== null;

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!title.trim()) return setStatus(fail("Enter a meeting title."));
    if (!file) return setStatus(fail("Choose an audio file."));

    setMeeting(null);
    setStatus(null);
    setProgress({ percent: 0, message: "Uploading…", active: false });
    try {
      let res: TranscribeResponse;
      try {
        res = await jobs.transcribe(
          file,
          (f) =>
            setProgress({
              percent: 5 * f,
              message: f < 1 ? "Uploading…" : "Preparing on the server…",
              active: f >= 1,
            }),
          (state) => setProgress(fromJob(state, 5, 95)),
        );
      } catch (err) {
        return setStatus(fail(`ASR error: ${errorMessage(err)}`));
      }
      if (!res.utterances.length) {
        return setStatus(
          fail("No speech was recognized. Try another file."),
        );
      }

      setProgress({ percent: 96, message: "Creating the new meeting…", active: true });
      try {
        const speakers = [...new Set(res.utterances.map((u) => u.speaker).filter(Boolean))];
        const created = await api.createMeeting(title.trim(), speakers, agenda.trim());
        const saved = await api.saveTranscript(created.id, res.utterances, "asr");
        setMeeting(saved);
        await onCreated(saved);
        setStatus(
          ok(
            `Created meeting #${saved.id} “${saved.title}”: ${speakers.length} speakers, ${res.utterances.length} utterances. Create its summary on the Summary page.`,
          ),
        );
        setTitle("");
        setAgenda("");
        setFile(null);
        setFileKey((k) => k + 1);
      } catch (err) {
        setStatus(fail(`Could not save the meeting: ${errorMessage(err)}`));
      }
    } finally {
      setProgress(null);
    }
  }

  return (
    <>
      <Section label={"Upload"} title={"Start from a recording"}
        intro={
          <>
            <p className="muted">
                {"Upload a recording: pyannote splits the speakers, Qwen3-ASR transcribes them, and the result is saved as a new meeting. Existing meetings are not changed. Speakers are numbered, like SPEAKER_00."}
            </p>
          </>
        }
      >
        <form className="stack" onSubmit={submit}>
          <label>
            {"Title"}
            <input
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder={"e.g. Weekly sync, November"}
              maxLength={200}
            />
          </label>
          <label>
            {"Agenda (optional)"}
            <input
              value={agenda}
              onChange={(e) => setAgenda(e.target.value)}
              placeholder={"e.g. Schedule check"}
            />
          </label>
          <label>
            {"Audio file"}
            <input key={fileKey} type="file" accept="audio/*" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
          </label>
          <div>
            <button type="submit" disabled={working || !file || !title.trim()}>
              <Icon name="upload" />
              {"Upload and create meeting"}
            </button>
          </div>
        </form>
        <ProgressBar progress={progress} />
        <Status msg={status} />
        {meeting && <MeetingView meeting={meeting} />}
      </Section>
    </>
  );
}
