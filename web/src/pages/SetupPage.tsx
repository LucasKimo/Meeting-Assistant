import { useCallback, useEffect, useRef, useState } from "react";
import { api, errorMessage } from "../api";
import { MeetingView } from "../components/MeetingView";
import { Icon } from "../components/Icon";
import { Status, busy, fail, ok, type StatusMsg } from "../components/Status";
import { Section } from "../components/Section";
import { VoiceInput, useVoiceClip } from "../components/VoiceInput";
import { LiveMeeting } from "./LiveMeeting";
import type { Meeting, Series, SpeakerProfile, Utterance, VoiceRegistration } from "../types";

interface Props {
  meetingId: number | null;
  rev: number;
  onUpdated: () => void;
  onCreated: (meeting: Meeting) => Promise<void>;
  /** Recurring meeting the next meeting belongs to (from "Start new session"); null = one-off. */
  sessionFor: Series | null;
  onSessionForChange: (series: Series | null) => void;
  /** Changes when a new meeting is started; resets the step 1 form. */
  draftKey: number;
}

export function SetupPage({
  meetingId,
  rev,
  onUpdated,
  onCreated,
  sessionFor,
  onSessionForChange,
  draftKey,
}: Props) {
  const [voices, setVoices] = useState<VoiceRegistration | null>(null);
  const [transcript, setTranscript] = useState<Utterance[]>([]);
  const [meeting, setMeeting] = useState<Meeting | null>(null);
  // Bumps on every load; a slower answer for a meeting we already left is dropped.
  const loadRef = useRef(0);
  const shownRef = useRef<number | null>(null);

  const reload = useCallback(async () => {
    const token = ++loadRef.current;
    if (shownRef.current !== meetingId) {
      // Another meeting: clear right away so the previous transcript never shows under it.
      shownRef.current = meetingId;
      setVoices(null);
      setTranscript([]);
      setMeeting(null);
    }
    if (meetingId == null) return;
    try {
      const [m, v] = await Promise.all([api.getMeeting(meetingId), api.voices(meetingId)]);
      if (token !== loadRef.current) return;
      setVoices(v);
      setTranscript(m.transcript ?? []);
      setMeeting(m);
    } catch {
      // keep the cleared state
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [meetingId, rev]);

  useEffect(() => {
    reload();
  }, [reload]);

  // Live updates from step 3 belong to the meeting on screen only.
  const onTranscript = useCallback((t: Utterance[]) => setTranscript(t), []);

  return (
    <>
      <CreateMeeting key={draftKey} rev={rev} onCreated={onCreated} sessionFor={sessionFor} onSessionForChange={onSessionForChange} />
      <EnrollVoices meetingId={meetingId} voices={voices} onSaved={setVoices} />
      <LiveMeeting
        meetingId={meetingId}
        meeting={meeting}
        ready={voices?.ready ?? false}
        transcript={transcript}
        onTranscript={onTranscript}
        onUpdated={onUpdated}
      />
    </>
  );
}

/* ---------- Step 1 ---------- */

interface CreateProps {
  rev: number;
  onCreated: (m: Meeting) => Promise<void>;
  sessionFor: Series | null;
  onSessionForChange: (series: Series | null) => void;
}

function CreateMeeting({ rev, onCreated, sessionFor, onSessionForChange }: CreateProps) {
  const [title, setTitle] = useState("");
  const [participants, setParticipants] = useState("");
  const [agenda, setAgenda] = useState("");
  const [status, setStatus] = useState<StatusMsg | null>(null);
  const [created, setCreated] = useState<Meeting | null>(null);
  const [saved, setSaved] = useState<SpeakerProfile[]>([]);
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [seriesList, setSeriesList] = useState<Series[]>([]);

  useEffect(() => {
    api
      .listSeries()
      .then(setSeriesList)
      .catch(() => setSeriesList([]));
  }, [rev, sessionFor?.id]);

  const series = sessionFor ? (seriesList.find((s) => s.id === sessionFor.id) ?? sessionFor) : null;
  const nextNo = (series?.session_count ?? 0) + 1;

  // Started from "Start new session": suggest a title for the new session.
  useEffect(() => {
    if (sessionFor) setTitle(`${sessionFor.name} — Session ${nextNo}`);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sessionFor?.id, nextNo]);

  // Saved speakers (Speakers page). Re-read when anything changes elsewhere in the app.
  useEffect(() => {
    api
      .listSpeakers()
      .then((list) => {
        setSaved(list);
        setPicked((cur) => new Set([...cur].filter((id) => list.some((s) => s.id === id))));
      })
      .catch(() => setSaved([]));
  }, [rev]);

  function toggle(id: number) {
    setPicked((cur) => {
      const next = new Set(cur);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    const people = participants
      .split(",")
      .map((p) => p.trim())
      .filter(Boolean);
    if (!title.trim()) return setStatus(fail("Enter a title."));
    const speakerIds = saved.filter((s) => picked.has(s.id)).map((s) => s.id);
    if (people.length === 0 && speakerIds.length === 0) {
      return setStatus(fail("Choose saved speakers or enter participants separated by commas."));
    }
    setStatus(busy("Creating the meeting…"));
    try {
      const meeting = await api.createMeeting(title.trim(), people, agenda, speakerIds, series?.id ?? null);
      setCreated(await api.getMeeting(meeting.id));
      setPicked(new Set());
      const what = series ? `Session ${nextNo} of ${series.name}` : `One-off meeting #${meeting.id}`;
      setStatus(
        ok(
          people.length === 0
            ? `Created ${what}. Every speaker has a saved voice — start the live meeting below.`
            : `Created ${what}. Enroll the new participants' voices below.`,
        ),
      );
      if (series) onSessionForChange(null);
      await onCreated(meeting);
    } catch (err) {
      setStatus(fail(`Could not create the meeting: ${errorMessage(err)}`));
    }
  }

  return (
    <Section label={"Step 01"} title={series ? `New session · ${series.name}` : "Create a meeting"}
    >
      <form onSubmit={submit} className="stack">
        <label>
          {"Recurring meeting"}
          <select
            value={series?.id ?? ""}
            onChange={(e) => {
              const id = e.target.value ? Number(e.target.value) : null;
              const next = seriesList.find((s) => s.id === id) ?? null;
              onSessionForChange(next);
              if (!next) setTitle("");
            }}
          >
            <option value="">{"None — one-off meeting"}</option>
            {seriesList.map((s) => (
              <option key={s.id} value={s.id}>
                {`${s.name} (#${s.id}) · next session ${(s.session_count ?? 0) + 1}`}
              </option>
            ))}
          </select>
        </label>
        {series && (
          <p className="muted small">
            {`This creates session ${nextNo} of “${series.name}”. When it ends, its tasks are compared with the ones this recurring meeting tracks.`}
          </p>
        )}
        <label>
          {"Title"}
          <input
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder={"e.g. Sprint planning"}
          />
        </label>
        <fieldset className="speaker-picker">
          <legend>{"Saved speakers"}</legend>
          {saved.length === 0 ? (
            <p className="muted small">
              {"No saved speakers yet. Register people once on the Speakers page to reuse their voices."}
            </p>
          ) : (
            <div className="speaker-options">
              {saved.map((s) => (
                <label key={s.id} className="check">
                  <input type="checkbox" checked={picked.has(s.id)} onChange={() => toggle(s.id)} />
                  <span>
                    {s.name} <code>{s.speaker_key}</code>
                  </span>
                </label>
              ))}
            </div>
          )}
        </fieldset>
        <label>
          {"Other participants, this meeting only (comma-separated)"}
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
            {series ? "Create session" : "Create meeting"}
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
  const [status, setStatus] = useState<StatusMsg | null>(null);
  const voice = useVoiceClip(setStatus);
  const { recording, clip, clearClip } = voice;

  const participants = voices?.participants ?? [];
  const registered = new Set(voices?.registered ?? []);
  // Saved speakers already carry a voice; only this meeting's own participants are enrolled here.
  const fromProfiles = new Map((voices?.profiles ?? []).map((p) => [p.label, p]));
  const enrollable = participants.filter((p) => !fromProfiles.has(p));
  const missing = participants.filter((p) => !registered.has(p));

  // Default to the first person still missing a voice.
  useEffect(() => {
    if (!enrollable.includes(speaker)) {
      setSpeaker(enrollable.find((p) => !registered.has(p)) ?? enrollable[0] ?? "");
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [voices]);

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
      const view = await api.enrollVoice(meetingId, speaker, clip.blob, clip.filename);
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
                <span className="muted">
                  {" "}
                  {fromProfiles.has(p)
                    ? `saved voice · ${fromProfiles.get(p)!.speaker_key}`
                    : registered.has(p)
                      ? "enrolled"
                      : "not yet"}
                </span>
              </li>
            ))}
          </ul>
          {enrollable.length > 0 && (
            <>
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
              {enrollable.map((p) => (
                <option key={p} value={p}>
                  {p}
                </option>
              ))}
            </select>
          </label>
          <p className="muted small">{"Read this sentence aloud."}</p>
          <blockquote className="prompt">{voices.prompt}</blockquote>
          <VoiceInput voice={voice} allowFile />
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
            </>
          )}
          {missing.length === 0 && (
            <p className="status status-ok">{"Everyone is enrolled. Go to step 3."}</p>
          )}
        </div>
      )}
      <Status msg={status} />
    </Section>
  );
}
