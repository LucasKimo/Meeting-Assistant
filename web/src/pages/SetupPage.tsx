import { useCallback, useEffect, useRef, useState } from "react";
import { api, errorMessage } from "../api";
import { MeetingView } from "../components/MeetingView";
import { Icon } from "../components/Icon";
import { Status, busy, fail, ok, type StatusMsg } from "../components/Status";
import { Section } from "../components/Section";
import { VoiceInput, useVoiceClip } from "../components/VoiceInput";
import { LiveMeeting } from "./LiveMeeting";
import { getProfile } from "../prefs";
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
  /** Go to the Summary page on this meeting. */
  onOpenSummary: (meetingId: number) => void;
  /** Go to Settings ▸ Speakers (saved speakers). */
  onManageSpeakers: () => void;
}

export function SetupPage({
  meetingId,
  rev,
  onUpdated,
  onCreated,
  sessionFor,
  onSessionForChange,
  draftKey,
  onOpenSummary,
  onManageSpeakers,
}: Props) {
  const [voices, setVoices] = useState<VoiceRegistration | null>(null);
  const [transcript, setTranscript] = useState<Utterance[]>([]);
  const [meeting, setMeeting] = useState<Meeting | null>(null);
  // Bumps on every load; a slower answer for a meeting we already left is dropped.
  const loadRef = useRef(0);
  const shownRef = useRef<number | null>(null);
  // "Create Meeting" is for new meetings only: hidden when a saved meeting is picked in the
  // sidebar, but kept right after creating one so its confirmation stays readable.
  const [justCreated, setJustCreated] = useState<number | null>(null);
  const showCreate = meetingId == null || meetingId === justCreated;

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
      {showCreate && (
        <CreateMeeting
          onManageSpeakers={onManageSpeakers}
          key={draftKey}
          rev={rev}
          onCreated={async (m) => {
            setJustCreated(m.id);
            await onCreated(m);
          }}
          sessionFor={sessionFor}
          onSessionForChange={onSessionForChange}
        />
      )}
      <EnrollVoices meetingId={meetingId} voices={voices} onSaved={setVoices} />
      <LiveMeeting
        meetingId={meetingId}
        meeting={meeting}
        ready={voices?.ready ?? false}
        transcript={transcript}
        onTranscript={onTranscript}
        onUpdated={onUpdated}
        onOpenSummary={onOpenSummary}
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
  onManageSpeakers: () => void;
}

function CreateMeeting({ rev, onCreated, sessionFor, onSessionForChange, onManageSpeakers }: CreateProps) {
  const [title, setTitle] = useState("");
  const [participants, setParticipants] = useState("");
  const [agenda, setAgenda] = useState("");
  const [status, setStatus] = useState<StatusMsg | null>(null);
  const [created, setCreated] = useState<Meeting | null>(null);
  const [saved, setSaved] = useState<SpeakerProfile[]>([]);
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const prefilled = useRef(false);
  const [seriesList, setSeriesList] = useState<Series[]>([]);
  // "+ Create new recurring meeting" picked in the Meeting select: the recurring meeting is made together
  // with its first session when the form is sent.
  const [newSeries, setNewSeries] = useState(false);
  const [seriesName, setSeriesName] = useState("");
  const [seriesDescription, setSeriesDescription] = useState("");
  const [seriesNameMissing, setSeriesNameMissing] = useState(false);

  useEffect(() => {
    api
      .listSeries()
      .then(setSeriesList)
      .catch(() => setSeriesList([]));
  }, [rev, sessionFor?.id]);

  // Picking an existing recurring meeting elsewhere (e.g. "Start new session") leaves new-series mode.
  useEffect(() => {
    if (sessionFor) setNewSeries(false);
  }, [sessionFor]);

  const series = sessionFor ? (seriesList.find((s) => s.id === sessionFor.id) ?? sessionFor) : null;
  const nextNo = (series?.session_count ?? 0) + 1;

  // Started from "Start new session": suggest a title for the new session.
  useEffect(() => {
    if (sessionFor) setTitle(`${sessionFor.name} — Session ${nextNo}`);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sessionFor?.id, nextNo]);

  // Saved speakers (Settings ▸ Speakers). Re-read when anything changes elsewhere in the app.
  useEffect(() => {
    api
      .listSpeakers()
      .then((list) => {
        setSaved(list);
        setPicked((cur) => {
          const next = new Set([...cur].filter((id) => list.some((s) => s.id === id)));
          // A new form: start with the user's own voice (Settings ▸ Profile) checked.
          if (!prefilled.current) {
            prefilled.current = true;
            const me = getProfile().speakerId;
            if (me != null && list.some((s) => s.id === me)) next.add(me);
          }
          return next;
        });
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
    const name = seriesName.trim().replace(/\s+/g, " ");
    // A new recurring meeting: the title may stay empty and becomes "<name> — Session 1".
    const finalTitle = title.trim() || (newSeries && name ? `${name} — Session 1` : "");
    if (newSeries && !name) {
      setSeriesNameMissing(true);
      return setStatus(fail("Enter a name for the recurring meeting."));
    }
    if (newSeries && seriesList.some((s) => s.name.trim().toLowerCase() === name.toLowerCase())) {
      return setStatus(fail(`You already have a recurring meeting named “${name}”. Pick it from the Meeting list.`));
    }
    if (!finalTitle) return setStatus(fail("Enter a title."));
    const speakerIds = saved.filter((s) => picked.has(s.id)).map((s) => s.id);
    setStatus(busy(newSeries ? "Creating the recurring meeting…" : "Creating the meeting…"));
    // The recurring meeting this meeting joins: an existing one, or the one made just now.
    let target = series;
    try {
      if (newSeries) {
        target = await api.createSeries(name, seriesDescription.trim());
        // If creating the session fails below, a retry joins this recurring meeting instead of making a second one.
        setNewSeries(false);
        setSeriesName("");
        setSeriesDescription("");
        onSessionForChange(target);
      }
      const meeting = await api.createMeeting(finalTitle, people, agenda, speakerIds, target?.id ?? null);
      setCreated(await api.getMeeting(meeting.id));
      setPicked(new Set());
      const what = !target
        ? `one-off meeting “${meeting.title}”`
        : target !== series
          ? `the recurring meeting “${target.name}” and its first session`
          : `Session ${nextNo} of ${target.name}`;
      setStatus(
        ok(
          people.length === 0 && speakerIds.length === 0
            ? `Created ${what} with no participants. Record device audio in the live meeting: speakers are numbered automatically (Speaker 1, 2, …) and you can rename them after the meeting.`
            : people.length === 0
              ? `Created ${what}. Every speaker has a saved voice — start the live meeting below.`
              : `Created ${what}. Enroll the new participants' voices below.`,
        ),
      );
      if (target) onSessionForChange(null);
      await onCreated(meeting);
    } catch (err) {
      setStatus(fail(`Could not create the meeting: ${errorMessage(err)}`));
    }
  }

  return (
    <Section
      title={newSeries ? "New Recurring Meeting" : series ? `New Session · ${series.name}` : "Create Meeting"}
    >
      <form onSubmit={submit} className="stack">
        <label>
          {"Meeting"}
          <select
            value={newSeries ? "new" : (series?.id ?? "")}
            onChange={(e) => {
              if (e.target.value === "new") {
                onSessionForChange(null);
                setNewSeries(true);
                setSeriesNameMissing(false);
                setTitle("");
                return;
              }
              setNewSeries(false);
              const id = e.target.value ? Number(e.target.value) : null;
              const next = seriesList.find((s) => s.id === id) ?? null;
              onSessionForChange(next);
              if (!next) setTitle("");
            }}
          >
            {/* Default: a one-off meeting (not part of a recurring meeting). Recurring meetings are grouped below it. */}
            <option value="">{"One-off meeting"}</option>
            {(() => {
              // Until the list loads, keep the attached recurring meeting selectable so the
              // select never shows "One-off meeting" for a session that is attached.
              const options =
                series && !seriesList.some((s) => s.id === series.id) ? [series, ...seriesList] : seriesList;
              return (
                <optgroup label={"Recurring"}>
                  {options.map((s) => (
                    <option key={s.id} value={s.id}>
                      {`${s.name} · next session ${(s.session_count ?? 0) + 1}`}
                    </option>
                  ))}
                  <option value="new">{"+ Create new recurring meeting"}</option>
                </optgroup>
              );
            })()}
          </select>
        </label>
        {series && !newSeries && (
          <p className="muted small">
            {`This creates session ${nextNo} of “${series.name}”. When it ends, its tasks are compared with the ones this recurring meeting tracks.`}
          </p>
        )}
        {newSeries && (
          <>
            <label>
              {"Recurring meeting name"}
              <input
                value={seriesName}
                onChange={(e) => {
                  setSeriesName(e.target.value);
                  if (e.target.value.trim()) setSeriesNameMissing(false);
                }}
                placeholder={"e.g. Weekly Sync"}
                maxLength={100}
                autoFocus
                aria-invalid={seriesNameMissing && !seriesName.trim() ? true : undefined}
              />
            </label>
            {/* Same fields as Meetings ▸ Recurring ▸ New recurring meeting. */}
            <label>
              {"Description (optional)"}
              <input
                value={seriesDescription}
                onChange={(e) => setSeriesDescription(e.target.value)}
                placeholder={"e.g. Monday sync for the platform team"}
                maxLength={500}
              />
            </label>
            <p className="muted small">
              {"This makes a new recurring meeting and this meeting becomes its session 1. Later sessions track the same tasks. You can also find it under Meetings ▸ Recurring."}
            </p>
          </>
        )}
        <label>
          {"Title"}
          <input
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder={
              newSeries ? `${seriesName.trim() || "Weekly Sync"} — Session 1` : "e.g. Sprint planning"
            }
          />
        </label>
        <fieldset className="speaker-picker">
          <legend className="speaker-picker-legend">
            {"Saved speakers"}
            <button type="button" className="link-btn" onClick={onManageSpeakers}>
              {"Manage in Settings"}
            </button>
          </legend>
          {saved.length === 0 ? (
            <p className="muted small">
              {"No saved speakers yet. Save people once in Settings ▸ Speakers to reuse their voices."}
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
          {"Other participants, this meeting only (comma-separated, optional for device audio)"}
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
            {newSeries ? "Create recurring meeting" : series ? "Create session" : "Create meeting"}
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

/** Value of the "someone new" choice in the participant list (no real name can be this). */
const NEW_PERSON = "\u0000new";
const AUTO_LABEL = /^(?:Speaker|화자) \d+$/;

function EnrollVoices({ meetingId, voices, onSaved }: EnrollProps) {
  const [speaker, setSpeaker] = useState("");
  // Someone who is not a participant yet: a meeting already made can still take new people.
  const [newName, setNewName] = useState("");
  const [status, setStatus] = useState<StatusMsg | null>(null);
  const voice = useVoiceClip(setStatus);
  const { recording, clip, clearClip } = voice;

  const participants = voices?.participants ?? [];
  const registered = new Set(voices?.registered ?? []);
  // Saved speakers already carry a voice; only this meeting's own participants are enrolled here.
  const fromProfiles = new Map((voices?.profiles ?? []).map((p) => [p.label, p]));
  const enrollable = participants.filter((p) => !fromProfiles.has(p));
  const missing = participants.filter((p) => !registered.has(p));

  // Default to the first person still missing a voice; with nobody left to pick, a new person.
  useEffect(() => {
    if (speaker !== NEW_PERSON && !enrollable.includes(speaker)) {
      setSpeaker(enrollable.find((p) => !registered.has(p)) ?? enrollable[0] ?? NEW_PERSON);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [voices]);

  useEffect(() => {
    setNewName("");
    setStatus(null);
  }, [meetingId]);

  const adding = speaker === NEW_PERSON;

  async function save() {
    if (meetingId == null) return setStatus(fail("Create a meeting first."));
    const name = adding ? newName.trim().replace(/\s+/g, " ") : speaker;
    if (!name) return setStatus(fail(adding ? "Enter the new participant's name." : "Choose who to enroll."));
    if (adding && participants.includes(name)) {
      return setStatus(fail(`${name} is already in this meeting. Pick them from the list.`));
    }
    if (adding && AUTO_LABEL.test(name)) {
      return setStatus(fail(`“${name}” is a label the app gives automatically. Enter a real name.`));
    }
    if (!clip) {
      return setStatus(
        fail("No recording yet. Press Record, read the sentence, then Stop."),
      );
    }
    setStatus(busy("Saving the voice…"));
    try {
      const view = await api.enrollVoice(meetingId, name, clip.blob, clip.filename, adding);
      onSaved(view);
      clearClip();
      if (adding) {
        setNewName("");
        setSpeaker(name);
      }
      setStatus(ok(adding ? `Added ${name} to this meeting and saved their voice.` : `Saved ${name}'s voice.`));
    } catch (err) {
      setStatus(fail(`Could not save the voice: ${errorMessage(err)}`));
    }
  }

  return (
    <Section title={"Enroll Voices"}
    >
      {meetingId == null || !voices ? (
        <p className="muted">
          {"Create or choose a meeting to see who to record first."}
        </p>
      ) : (
        <div className="stack">
          {participants.length === 0 && (
            <p className="muted">
              {"No participants yet. With device audio, speakers are numbered automatically (Speaker 1, 2, …). For the microphone mode, add each person below with their voice."}
            </p>
          )}
          {participants.length > 0 && (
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
          )}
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
                  {registered.has(p) ? `${p} (enrolled — record again)` : p}
                </option>
              ))}
              <option value={NEW_PERSON}>{"+ Add a new participant…"}</option>
            </select>
          </label>
          {adding && (
            <label>
              {"New participant's name"}
              <input
                value={newName}
                onChange={(e) => setNewName(e.target.value)}
                placeholder={"e.g. Jamie Park"}
                maxLength={50}
                disabled={recording}
              />
            </label>
          )}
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
          {participants.length > 0 && missing.length === 0 && (
            <p className="status status-ok">{"Everyone is enrolled. Start recording in Record Live below."}</p>
          )}
        </div>
      )}
      <Status msg={status} />
    </Section>
  );
}
