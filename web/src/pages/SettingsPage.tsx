import { useCallback, useEffect, useState } from "react";
import { api, errorMessage } from "../api";
import { Icon, type IconName } from "../components/Icon";
import { Section } from "../components/Section";
import { Status, fail, ok, type StatusMsg } from "../components/Status";
import {
  getLang,
  getProfile,
  getTheme,
  setLang,
  setProfile,
  setTheme,
  type LangPref,
  type ThemePref,
} from "../prefs";
import { rememberChannel } from "../slackChannels";
import { SpeakersPage } from "./SpeakersPage";
import type { EmailRecipientList, SlackChannel, SpeakerProfile } from "../types";

// Settings, one part at a time, picked from the left menu:
//   Webhooks: the channels meeting summaries and messages are posted to (Slack incoming
//             webhooks). The backend never returns webhook URLs; only their masked tail is shown.
//   Profile:  your name and which saved speaker is you (this browser only).
//   Speakers: people saved once with their voice, to pick in any new meeting (server DB).
//   Theme:    system / light / dark (this browser only).
//   Language: the language summaries, chatbot answers and Slack messages are written in.

const WEBHOOK_RE = /^https:\/\/hooks\.slack\.com\/services\/[A-Za-z0-9_-]+\/[A-Za-z0-9_-]+\/[A-Za-z0-9_-]+$/;

// label and desc head the page (big title and the line under it) while that part is open.
export const SETTINGS_SECTIONS = [
  {
    id: "webhooks",
    label: "Webhooks",
    icon: "send",
    desc: "Where meeting summaries (/slack) and messages (/message) are posted. Pick which ones to send to from + in the chat or Send to Slack on the summary.",
  },
  {
    id: "email",
    label: "Email",
    icon: "mail",
    desc: "People meeting notes can be emailed to, and the mail server they are sent from. Send from Send by Email on the summary.",
  },
  {
    id: "profile",
    label: "Profile",
    icon: "user",
    desc: "Your name and your saved voice, kept in this browser. Your voice is picked for you when you create a new meeting.",
  },
  {
    id: "speakers",
    label: "Speakers",
    icon: "users",
    desc: "Save people and their voices once, then pick them in any new meeting.",
  },
  {
    id: "theme",
    label: "Theme",
    icon: "moon",
    desc: "Light, dark, or follow your computer. Kept in this browser.",
  },
  {
    id: "language",
    label: "Language",
    icon: "globe",
    desc: "The language new summaries, chatbot answers, Slack messages and server messages are written in. Summaries already made keep their language until you regenerate them. The menus stay in English.",
  },
] as const satisfies readonly { id: string; label: string; icon: IconName; desc: string }[];
export type SettingsSection = (typeof SETTINGS_SECTIONS)[number]["id"];

export function isSettingsSection(v: string): v is SettingsSection {
  return SETTINGS_SECTIONS.some((s) => s.id === v);
}

/** Left menu of the Settings page (same look as the meeting sidebar). */
export function SettingsSidebar({
  section,
  onSelect,
}: {
  section: SettingsSection;
  onSelect: (s: SettingsSection) => void;
}) {
  return (
    <aside className="chat-sidebar meeting-sidebar settings-sidebar">
      <nav className="chat-sidebar-inner" aria-label="Settings">
        <div className="meeting-sidebar-head">
          <h2 className="chat-group-title">{"Settings"}</h2>
        </div>
        <ul className="chat-list">
          {SETTINGS_SECTIONS.map((s) => (
            <li key={s.id} className={`chat-item ${section === s.id ? "active" : ""}`}>
              <button
                type="button"
                className="chat-item-open settings-nav-item"
                onClick={() => onSelect(s.id)}
                aria-current={section === s.id ? "page" : undefined}
              >
                <Icon name={s.icon} size={16} />
                {s.label}
              </button>
            </li>
          ))}
        </ul>
      </nav>
    </aside>
  );
}

interface Props {
  section: SettingsSection;
  rev: number;
  /** Tell the rest of the app (the chat's channel picker, meeting forms) that something changed. */
  onUpdated: () => void;
  /** Switch to another part of Settings (links between parts). */
  onSelect: (s: SettingsSection) => void;
}

export function SettingsPage({ section, rev, onUpdated, onSelect }: Props) {
  return (
    <>
      <div hidden={section !== "webhooks"}>
        <MessageChannels onUpdated={onUpdated} />
      </div>
      <div hidden={section !== "email"}>
        <EmailSettings rev={rev} onUpdated={onUpdated} />
      </div>
      <div hidden={section !== "profile"}>
        <ProfileSettings rev={rev} onOpenSpeakers={() => onSelect("speakers")} />
      </div>
      <div hidden={section !== "speakers"}>
        <SpeakersPage rev={rev} onUpdated={onUpdated} />
      </div>
      <div hidden={section !== "theme"}>
        <ThemeSettings />
      </div>
      <div hidden={section !== "language"}>
        <LanguageSettings />
      </div>
    </>
  );
}

/* ---------- Profile ---------- */

function ProfileSettings({ rev, onOpenSpeakers }: { rev: number; onOpenSpeakers: () => void }) {
  const [initial] = useState(getProfile);
  const [name, setName] = useState(initial.name);
  const [speakerId, setSpeakerId] = useState<number | null>(initial.speakerId);
  const [speakers, setSpeakers] = useState<SpeakerProfile[] | null>(null);
  const [status, setStatus] = useState<StatusMsg | null>(null);

  useEffect(() => {
    api
      .listSpeakers()
      .then(setSpeakers)
      .catch(() => setSpeakers([]));
  }, [rev]);

  function save(e: React.FormEvent) {
    e.preventDefault();
    const clean = name.trim().replace(/\s+/g, " ");
    setProfile({ name: clean, speakerId });
    setName(clean);
    setStatus(ok("Saved your profile."));
  }

  const missing = speakerId != null && speakers != null && !speakers.some((s) => s.id === speakerId);

  return (
    <Section>
      <form className="stack settings-form" onSubmit={save}>
        <label>
          {"Your name"}
          <input
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder={"e.g. Lucas Kim"}
            maxLength={50}
            autoComplete="name"
          />
        </label>
        <label>
          {"Your saved voice"}
          <select
            value={speakerId == null ? "" : String(speakerId)}
            onChange={(e) => setSpeakerId(e.target.value ? Number(e.target.value) : null)}
          >
            <option value="">{"None"}</option>
            {(speakers ?? []).map((s) => (
              <option key={s.id} value={s.id}>
                {`${s.name} (${s.speaker_key})`}
              </option>
            ))}
            {missing && <option value={String(speakerId)}>{"(deleted speaker)"}</option>}
          </select>
        </label>
        {speakers?.length === 0 && (
          <p className="muted small">
            {"No saved speakers yet. "}
            <button type="button" className="link-btn" onClick={onOpenSpeakers}>
              {"Save your voice in Speakers"}
            </button>
            {", then pick it here."}
          </p>
        )}
        <div>
          <button type="submit">{"Save profile"}</button>
        </div>
        <Status msg={status} />
      </form>
    </Section>
  );
}

/* ---------- Theme & language: one card per choice ---------- */

function ChoiceCards<T extends string>({
  name,
  value,
  options,
  onChange,
}: {
  name: string;
  value: T;
  options: { id: T; title: string; desc: string; icon: IconName }[];
  onChange: (v: T) => void;
}) {
  return (
    <div className="source-cards settings-choices" role="radiogroup" aria-label={name}>
      {options.map((opt) => (
        <label key={opt.id} className={`source-card ${value === opt.id ? "selected" : ""}`}>
          <input type="radio" name={name} value={opt.id} checked={value === opt.id} onChange={() => onChange(opt.id)} />
          <span className="source-icon" aria-hidden="true">
            <Icon name={opt.icon} />
          </span>
          <span className="source-title">{opt.title}</span>
          <span className="source-desc">{opt.desc}</span>
        </label>
      ))}
    </div>
  );
}

function ThemeSettings() {
  const [theme, setThemeState] = useState<ThemePref>(getTheme);
  return (
    <Section>
      <ChoiceCards<ThemePref>
        name="Theme"
        value={theme}
        onChange={(t) => {
          setThemeState(t);
          setTheme(t);
        }}
        options={[
          { id: "system", title: "System", desc: "Follow your computer's light or dark setting.", icon: "monitor" },
          { id: "light", title: "Light", desc: "Always light.", icon: "sun" },
          { id: "dark", title: "Dark", desc: "Always dark.", icon: "moon" },
        ]}
      />
    </Section>
  );
}

function LanguageSettings() {
  const [lang, setLangState] = useState<LangPref>(getLang);
  const [status, setStatus] = useState<StatusMsg | null>(null);
  return (
    <Section>
      <ChoiceCards<LangPref>
        name="Language"
        value={lang}
        onChange={(l) => {
          setLangState(l);
          setLang(l);
          setStatus(ok(l === "ko" ? "Results will be written in Korean." : "Results will be written in English."));
        }}
        options={[
          { id: "en", title: "English", desc: "Summaries and answers in English.", icon: "globe" },
          { id: "ko", title: "한국어", desc: "요약과 답변을 한국어로 씁니다.", icon: "globe" },
        ]}
      />
      <Status msg={status} />
    </Section>
  );
}

/* ---------- Email ---------- */

const EMAIL_RE = /^[^\s@,<>"]+@[^\s@,<>"]+\.[^\s@,<>"]+$/;

function EmailSettings({ rev, onUpdated }: { rev: number; onUpdated: () => void }) {
  const [data, setData] = useState<EmailRecipientList | null>(null);
  const [name, setName] = useState("");
  const [address, setAddress] = useState("");
  const [confirmId, setConfirmId] = useState<number | null>(null);
  const [saving, setSaving] = useState(false);
  const [status, setStatus] = useState<StatusMsg | null>(null);

  const load = useCallback(async () => {
    try {
      setData(await api.listEmailRecipients());
    } catch (err) {
      setStatus(fail(`Could not load the recipients: ${errorMessage(err)}`));
    }
  }, []);

  useEffect(() => {
    load();
  }, [load, rev]);

  async function add(e: React.FormEvent) {
    e.preventDefault();
    const clean = address.trim();
    if (!EMAIL_RE.test(clean)) return setStatus(fail("Enter an email address like name@example.com."));
    setSaving(true);
    try {
      const r = await api.addEmailRecipient(name.trim(), clean);
      setName("");
      setAddress("");
      await load();
      onUpdated();
      setStatus(ok(`Saved ${r.name || r.address}.`));
    } catch (err) {
      setStatus(fail(`Could not save: ${errorMessage(err)}`));
    } finally {
      setSaving(false);
    }
  }

  async function remove(id: number, label: string) {
    setConfirmId(null);
    try {
      await api.deleteEmailRecipient(id);
      await load();
      onUpdated();
      setStatus(ok(`Removed ${label}.`));
    } catch (err) {
      setStatus(fail(`Could not remove: ${errorMessage(err)}`));
    }
  }

  const recipients = data?.recipients ?? [];
  return (
    <Section>
      <h3 className="settings-subhead">{"Mail server"}</h3>
      {data &&
        (data.configured ? (
          <p className="muted">{`Sending from ${data.sender} through ${data.host}.`}</p>
        ) : (
          <div className="stack-tight">
            <p className="muted">
              {"Not set up yet. Put these in .env (the password stays there and is never shown here), then restart the backend:"}
            </p>
            <pre className="env-sample">
              {`SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_SECURITY=starttls
SMTP_USER=you@example.com
SMTP_PASSWORD=your-app-password
SMTP_FROM=Meeting Recap <you@example.com>`}
            </pre>
            <p className="muted small">{"Gmail needs an app password (Google Account ▸ Security ▸ App passwords), not your normal password."}</p>
          </div>
        ))}

      <h3 className="settings-subhead settings-subhead-gap">{"Recipients"}</h3>
      {data && recipients.length === 0 && <p className="muted">{"No one saved yet. You can still type addresses when sending."}</p>}
      {recipients.length > 0 && (
        <ul className="channel-list">
          {recipients.map((r) => (
            <li key={r.id}>
              <strong>{r.name || r.address}</strong>
              {r.name && <code className="muted">{r.address}</code>}
              {!data?.editable ? null : confirmId === r.id ? (
                <span className="channel-actions">
                  <button className="danger" onClick={() => remove(r.id, r.name || r.address)}>
                    {"Yes, remove"}
                  </button>
                  <button className="secondary" onClick={() => setConfirmId(null)}>
                    {"Cancel"}
                  </button>
                </span>
              ) : (
                <span className="channel-actions">
                  <button className="danger-outline" onClick={() => setConfirmId(r.id)}>
                    {"Remove"}
                  </button>
                </span>
              )}
            </li>
          ))}
        </ul>
      )}
      {data?.editable ? (
        <form className="stack settings-form" onSubmit={add}>
          <h4>{"Add Recipient"}</h4>
          <label>
            {"Name (optional)"}
            <input value={name} onChange={(e) => setName(e.target.value)} placeholder={"e.g. Jack Kim"} maxLength={50} />
          </label>
          <label>
            {"Email address"}
            <input
              type="email"
              value={address}
              onChange={(e) => setAddress(e.target.value)}
              placeholder={"name@example.com"}
              maxLength={254}
              autoComplete="off"
              spellCheck={false}
            />
          </label>
          <div>
            <button type="submit" disabled={saving}>
              {"Save recipient"}
            </button>
          </div>
        </form>
      ) : (
        data && (
          <p className="muted small">{"Adding and removing recipients from the web is turned off on this server (EMAIL_WEB_RECIPIENTS=false)."}</p>
        )
      )}
      <Status msg={status} />
    </Section>
  );
}

/* ---------- Webhooks ---------- */

function MessageChannels({ onUpdated }: { onUpdated: () => void }) {
  const [channels, setChannels] = useState<SlackChannel[]>([]);
  const [editable, setEditable] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [confirmId, setConfirmId] = useState<number | null>(null);
  const [status, setStatus] = useState<StatusMsg | null>(null);
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    try {
      const res = await api.listSlackChannels();
      setChannels(res.channels);
      setEditable(res.editable);
    } catch (err) {
      setStatus(fail(`Could not load the channels: ${errorMessage(err)}`));
    } finally {
      setLoaded(true);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  async function add(e: React.FormEvent) {
    e.preventDefault();
    const cleanName = name.trim().replace(/^#/, "").trim();
    const cleanUrl = url.trim();
    if (!cleanName) return setStatus(fail("Enter a channel name."));
    if (!WEBHOOK_RE.test(cleanUrl)) {
      return setStatus(fail("Enter a webhook URL like https://hooks.slack.com/services/..."));
    }
    setSaving(true);
    try {
      const created = await api.addSlackChannel(cleanName, cleanUrl);
      rememberChannel(created);
      setName("");
      setUrl("");
      await load();
      onUpdated();
      setStatus(ok(`Added #${created.name}. It is checked for sending in the chat.`));
    } catch (err) {
      setStatus(fail(`Could not add the channel: ${errorMessage(err)}`));
    } finally {
      setSaving(false);
    }
  }

  async function remove(channel: SlackChannel) {
    if (channel.id == null) return;
    setConfirmId(null);
    try {
      await api.deleteSlackChannel(channel.id);
      await load();
      onUpdated();
      setStatus(ok(`Removed #${channel.name}.`));
    } catch (err) {
      setStatus(fail(`Could not remove the channel: ${errorMessage(err)}`));
    }
  }

  return (
    <Section>
      <h3 className="settings-subhead">{"Slack"}</h3>
      {loaded && channels.length === 0 && (
        <p className="muted">
          {editable
            ? "No channel yet. Add a Slack incoming webhook below."
            : "No channel yet. An admin needs to set SLACK_WEBHOOK_URL in .env."}
        </p>
      )}
      {channels.length > 0 && (
        <ul className="channel-list">
          {channels.map((c) => (
            <li key={c.id ?? "default"}>
              <strong>{c.default ? c.name : `#${c.name}`}</strong>
              <code className="muted">{c.masked}</code>
              {c.default ? (
                <span className="muted small">{"From .env (SLACK_WEBHOOK_URL) — change it there"}</span>
              ) : !editable ? null : confirmId === c.id ? (
                <span className="channel-actions">
                  <button className="danger" onClick={() => remove(c)}>
                    {"Yes, remove"}
                  </button>
                  <button className="secondary" onClick={() => setConfirmId(null)}>
                    {"Cancel"}
                  </button>
                </span>
              ) : (
                <span className="channel-actions">
                  <button className="danger-outline" onClick={() => setConfirmId(c.id)}>
                    {"Remove"}
                  </button>
                </span>
              )}
            </li>
          ))}
        </ul>
      )}

      {editable ? (
        <form className="stack settings-form" onSubmit={add}>
          <h4>{"Add Slack Channel"}</h4>
          <label>
            {"Channel name"}
            <input value={name} onChange={(e) => setName(e.target.value)} placeholder={"e.g. team-dev"} maxLength={50} />
          </label>
          <label>
            {"Webhook URL"}
            <input
              type="password"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder="https://hooks.slack.com/services/..."
              autoComplete="off"
              spellCheck={false}
            />
          </label>
          <div>
            <button type="submit" disabled={saving}>
              {"Add channel"}
            </button>
          </div>
          <p className="muted small">
            {"To get a webhook: api.slack.com/apps → pick an app (or Create New App) → turn on Incoming Webhooks → Add New Webhook to Workspace → choose a channel. Treat the URL like a password; after saving, only its last 4 characters are shown."}
          </p>
        </form>
      ) : (
        loaded && (
          <p className="muted small">
            {"Adding and removing channels from the web is turned off on this server (SLACK_WEB_CHANNELS=false)."}
          </p>
        )
      )}
      <Status msg={status} />
    </Section>
  );
}
