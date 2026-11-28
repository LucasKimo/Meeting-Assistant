import { useCallback, useEffect, useState } from "react";
import { api, errorMessage } from "../api";
import { Icon } from "../components/Icon";
import { Section } from "../components/Section";
import { Status, busy, fail, ok, type StatusMsg } from "../components/Status";
import { VoiceInput, useVoiceClip } from "../components/VoiceInput";
import type { SpeakerProfile } from "../types";

const KEY_PATTERN = /^[a-z0-9][a-z0-9._-]{1,49}$/;

/** Suggest an ID from the name, e.g. "Lucas Kim" -> "lucas-kim". */
function suggestKey(name: string): string {
  return name
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9._-]+/g, "-")
    .replace(/^[-._]+|[-._]+$/g, "")
    .slice(0, 50);
}

interface Props {
  rev: number;
  onUpdated: () => void;
}

/** Register speakers once (name + unique ID + voice) and reuse them in any new meeting. */
export function SpeakersPage({ rev, onUpdated }: Props) {
  const [speakers, setSpeakers] = useState<SpeakerProfile[]>([]);
  const [listStatus, setListStatus] = useState<StatusMsg | null>(null);

  const reload = useCallback(async () => {
    try {
      setSpeakers(await api.listSpeakers());
    } catch (err) {
      setListStatus(fail(`Could not load speakers: ${errorMessage(err)}`));
    }
  }, []);

  useEffect(() => {
    reload();
  }, [reload, rev]);

  async function remove(s: SpeakerProfile) {
    try {
      await api.deleteSpeaker(s.id);
      setListStatus(ok(`Removed ${s.name} (${s.speaker_key}).`));
      onUpdated();
    } catch (err) {
      setListStatus(fail(`Could not remove: ${errorMessage(err)}`));
    }
  }

  return (
    <>
      <RegisterSpeaker onSaved={onUpdated} />
      <Section label={"Saved"} title={"Saved speakers"}>
        {speakers.length === 0 ? (
          <p className="muted">{"No saved speakers yet."}</p>
        ) : (
          <ul className="speaker-list">
            {speakers.map((s) => (
              <li key={s.id}>
                <span>
                  <strong>{s.name}</strong> <code>{s.speaker_key}</code>
                </span>
                <span className="muted small">{s.created_at}</span>
                <button className="ghost danger-text" onClick={() => remove(s)}>
                  <Icon name="trash" />
                  {"Remove"}
                </button>
              </li>
            ))}
          </ul>
        )}
        <p className="muted small">
          {"Choose saved speakers when you create a live meeting; their voices are used without recording again."}
        </p>
        <Status msg={listStatus} />
      </Section>
    </>
  );
}

function RegisterSpeaker({ onSaved }: { onSaved: () => void }) {
  const [name, setName] = useState("");
  const [key, setKey] = useState("");
  const [keyTouched, setKeyTouched] = useState(false);
  const [prompt, setPrompt] = useState("");
  const [status, setStatus] = useState<StatusMsg | null>(null);
  const voice = useVoiceClip(setStatus);

  useEffect(() => {
    // The sentence follows the backend's live-recognition language.
    api
      .speakerPrompt()
      .then((r) => setPrompt(r.prompt))
      .catch(() => undefined);
  }, []);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    const cleanName = name.trim();
    const cleanKey = key.trim().toLowerCase();
    if (!cleanName) return setStatus(fail("Enter a name."));
    if (!KEY_PATTERN.test(cleanKey)) {
      return setStatus(
        fail("Speaker ID: 2–50 lowercase letters, digits, '.', '_' or '-', e.g. lucas-kim."),
      );
    }
    if (!voice.clip) return setStatus(fail("Record the sentence or choose an audio file first."));
    setStatus(busy("Saving the speaker…"));
    try {
      const saved = await api.createSpeaker(cleanName, cleanKey, voice.clip.blob, voice.clip.filename);
      voice.clearClip();
      setName("");
      setKey("");
      setKeyTouched(false);
      setStatus(ok(`Saved ${saved.name} (${saved.speaker_key}). Choose them when you create a meeting.`));
      onSaved();
    } catch (err) {
      setStatus(fail(`Could not save the speaker: ${errorMessage(err)}`));
    }
  }

  return (
    <Section label={"Register"} title={"Register a speaker"}>
      <form onSubmit={save} className="stack">
        <label>
          {"Name"}
          <input
            value={name}
            onChange={(e) => {
              setName(e.target.value);
              if (!keyTouched) setKey(suggestKey(e.target.value));
            }}
            placeholder={"e.g. Lucas"}
          />
        </label>
        <label>
          {"Speaker ID (unique)"}
          <input
            value={key}
            onChange={(e) => {
              setKey(e.target.value);
              setKeyTouched(true);
            }}
            placeholder={"e.g. lucas-kim"}
            autoCapitalize="off"
            spellCheck={false}
          />
        </label>
        <p className="muted small">{"Read this sentence aloud, or choose a recording of this person."}</p>
        <blockquote className="prompt">
          {prompt ||
            "Hello. I am a participant in this meeting. I am reading this sentence clearly so the system can learn my voice."}
        </blockquote>
        <VoiceInput voice={voice} allowFile />
        <div>
          <button type="submit" disabled={!voice.clip || voice.recording || status?.tone === "busy"}>
            <Icon name="check" />
            {"Save speaker"}
          </button>
        </div>
      </form>
      <Status msg={status} />
    </Section>
  );
}
