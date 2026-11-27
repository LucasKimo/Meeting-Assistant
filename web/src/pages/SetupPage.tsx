import { useCallback, useEffect, useRef, useState } from "react";
import { api, errorMessage } from "../api";
import { openMicrophone, type MicStream } from "../audio/microphone";
import { chunksToWav } from "../audio/wav";
import { MeetingView } from "../components/MeetingView";
import { Icon } from "../components/Icon";
import { Status, busy, fail, info, ok, type StatusMsg } from "../components/Status";
import { Section } from "../components/Section";
import { LiveMeeting } from "./LiveMeeting";
import type { Meeting, Utterance, VoiceRegistration } from "../types";

interface Props {
  meetingId: number | null;
  rev: number;
  onUpdated: () => void;
  onCreated: (meeting: Meeting) => Promise<void>;
}

export function SetupPage({ meetingId, rev, onUpdated, onCreated }: Props) {
  const [voices, setVoices] = useState<VoiceRegistration | null>(null);
  const [transcript, setTranscript] = useState<Utterance[]>([]);

  const reload = useCallback(async () => {
    if (meetingId == null) {
      setVoices(null);
      setTranscript([]);
      return;
    }
    try {
      const [m, v] = await Promise.all([api.getMeeting(meetingId), api.voices(meetingId)]);
      setVoices(v);
      setTranscript(m.transcript ?? []);
    } catch {
      setVoices(null);
      setTranscript([]);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [meetingId, rev]);

  useEffect(() => {
    reload();
  }, [reload]);

  return (
    <>
      <CreateMeeting onCreated={onCreated} />
      <EnrollVoices meetingId={meetingId} voices={voices} onSaved={setVoices} />
      <LiveMeeting
        meetingId={meetingId}
        ready={voices?.ready ?? false}
        transcript={transcript}
        onTranscript={setTranscript}
        onUpdated={onUpdated}
      />
    </>
  );
}

/* ---------- Step 1 ---------- */

function CreateMeeting({ onCreated }: { onCreated: (m: Meeting) => Promise<void> }) {
  const [title, setTitle] = useState("");
  const [participants, setParticipants] = useState("");
  const [agenda, setAgenda] = useState("");
  const [status, setStatus] = useState<StatusMsg | null>(null);
  const [created, setCreated] = useState<Meeting | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    const people = participants
      .split(",")
      .map((p) => p.trim())
      .filter(Boolean);
    if (!title.trim()) return setStatus(fail("Enter a title."));
    if (people.length === 0) {
      return setStatus(fail("Enter participants separated by commas."));
    }
    setStatus(busy("Creating the meeting…"));
    try {
      const meeting = await api.createMeeting(title.trim(), people, agenda);
      setCreated(meeting);
      setStatus(
        ok(
          `Created meeting #${meeting.id}. Enroll voices below.`,
        ),
      );
      await onCreated(meeting);
    } catch (err) {
      setStatus(fail(`Could not create the meeting: ${errorMessage(err)}`));
    }
  }

  return (
    <Section label={"Step 01"} title={"Create a meeting"}
    >
      <form onSubmit={submit} className="stack">
        <label>
          {"Title"}
          <input
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder={"e.g. Sprint planning"}
          />
        </label>
        <label>
          {"Participants (comma-separated)"}
          <input
            value={participants}
            onChange={(e) => setParticipants(e.target.value)}
            placeholder={"e.g. Alex, Jordan, Sam"}
          />
        </label>
        <label>
          {"Agenda"}
          <input
            value={agenda}
            onChange={(e) => setAgenda(e.target.value)}
            placeholder={"e.g. Share sprint goals and fix the schedule"}
          />
        </label>
        <div>
          <button type="submit" disabled={status?.tone === "busy"}>
            {"Create meeting"}
          </button>
        </div>
      </form>
      <Status msg={status} />
      {created && <MeetingView meeting={created} />}
    </Section>
  );
}

/* ---------- Step 2 ---------- */

interface EnrollProps {
  meetingId: number | null;
  voices: VoiceRegistration | null;
  onSaved: (v: VoiceRegistration) => void;
}

function EnrollVoices({ meetingId, voices, onSaved }: EnrollProps) {
  const [speaker, setSpeaker] = useState("");
  const [recording, setRecording] = useState(false);
  const [clip, setClip] = useState<{ blob: Blob; url: string } | null>(null);
  const [status, setStatus] = useState<StatusMsg | null>(null);
  const micRef = useRef<MicStream | null>(null);
  const chunksRef = useRef<Float32Array[]>([]);

  const participants = voices?.participants ?? [];
  const registered = new Set(voices?.registered ?? []);
  const missing = participants.filter((p) => !registered.has(p));

  // Default to the first person still missing a voice.
  useEffect(() => {
    if (!participants.includes(speaker)) setSpeaker(missing[0] ?? participants[0] ?? "");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [voices]);

  const clearClip = useCallback(() => {
    setClip((c) => {
      if (c) URL.revokeObjectURL(c.url);
      return null;
    });
  }, []);

  useEffect(() => () => void micRef.current?.stop(), []);

  async function start() {
    clearClip();
    chunksRef.current = [];
    try {
      micRef.current = await openMicrophone((b) => chunksRef.current.push(b));
      setRecording(true);
      setStatus(info("Recording. Read the whole sentence, then press Stop."));
    } catch (err) {
      setStatus(fail(`Could not open the microphone: ${errorMessage(err)}`));
    }
  }

  async function stop() {
    const mic = micRef.current;
    micRef.current = null;
    setRecording(false);
    if (!mic) return;
    await mic.stop();
    if (chunksRef.current.length === 0) {
      setStatus(fail("The recording is empty. Please record again."));
      return;
    }
    const blob = chunksToWav(chunksRef.current, mic.sampleRate);
    setClip({ blob, url: URL.createObjectURL(blob) });
    setStatus(info("Recorded. Listen to it, then press Save this voice."));
  }

  async function save() {
    if (meetingId == null) return setStatus(fail("Create a meeting first."));
    if (!speaker) return setStatus(fail("Choose who to enroll."));
    if (!clip) {
      return setStatus(
        fail("No recording yet. Press Record, read the sentence, then Stop."),
      );
    }
    setStatus(busy("Saving the voice…"));
    try {
      const view = await api.enrollVoice(meetingId, speaker, clip.blob);
      onSaved(view);
      clearClip();
      setStatus(ok(`Saved ${speaker}'s voice.`));
    } catch (err) {
      setStatus(fail(`Could not save the voice: ${errorMessage(err)}`));
    }
  }

  return (
    <Section label={"Step 02"} title={"Enroll voices"}
    >
      {meetingId == null || !voices ? (
        <p className="muted">
          {"Create or choose a meeting to see who to record first."}
        </p>
      ) : participants.length === 0 ? (
        <p className="muted">
          {"This meeting has no participants. Create it again in step 1 with comma-separated names."}
        </p>
      ) : (
        <div className="stack">
          <ul className="checklist">
            {participants.map((p) => (
              <li key={p} className={registered.has(p) ? "done" : ""}>
                <Icon name={registered.has(p) ? "check" : "circle"} size={16} /> {p}
                <span className="muted"> {registered.has(p) ? "enrolled" : "not yet"}</span>
              </li>
            ))}
          </ul>
          <label>
            {"Participant to enroll"}
            <select
              value={speaker}
              onChange={(e) => {
                setSpeaker(e.target.value);
                clearClip();
              }}
              disabled={recording}
            >
              {participants.map((p) => (
                <option key={p} value={p}>
                  {p}
                </option>
              ))}
            </select>
          </label>
          <p className="muted small">{"Read this sentence aloud."}</p>
          <blockquote className="prompt">{voices.prompt}</blockquote>
          <div className="row">
            {recording ? (
              <button className="danger" onClick={stop}>
                <Icon name="stop" /> Stop
              </button>
            ) : (
              <button className="secondary" onClick={start}>
                <Icon name="mic" /> Record
              </button>
            )}
            {clip && <audio controls src={clip.url} />}
          </div>
          <div className="row">
            <button onClick={save} disabled={!clip || recording || status?.tone === "busy"}>
              <Icon name="check" />
              {"Save this voice"}
            </button>
            {clip && (
              <button className="secondary" onClick={clearClip}>
                {"Record again"}
              </button>
            )}
          </div>
          {missing.length === 0 && (
            <p className="status status-ok">{"Everyone is enrolled. Go to step 3."}</p>
          )}
        </div>
      )}
      <Status msg={status} />
    </Section>
  );
}
