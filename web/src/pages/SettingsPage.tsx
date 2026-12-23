import { useCallback, useEffect, useState } from "react";
import { ListSearch, matchesQuery } from "../components/ListSearch";
import { RowMenu } from "../components/RowMenu";
import { api, errorMessage } from "../api";
import { ClearablePassword } from "../components/ClearablePassword";
import { Icon, type IconName } from "../components/Icon";
import { Section } from "../components/Section";
import { Status, fail, ok, type StatusMsg } from "../components/Status";
import { passwordProblem } from "../passwordRules";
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
import { channelKind, rememberChannel } from "../slackChannels";
import { useAuth } from "../auth";
import { SpeakersPage } from "./SpeakersPage";
import type { EmailRecipient, SlackChannel, SpeakerProfile } from "../types";

// Settings, one part at a time, picked from the left menu:
//   Slack:    the channels meeting summaries and messages are posted to (Slack incoming
//             webhooks and Teams Workflows webhooks, one list; the server tells them apart by URL).
//             The backend never returns webhook URLs; only their masked tail is shown.
//   Email:    your address book for "Send by Email" on the summary (server DB, this account only).
//   Profile:  your name and which saved speaker is you (this browser only).
//   Speakers: people saved once with their voice, to pick in any new meeting (server DB).
//   Theme:    system / light / dark (this browser only).
//   Language: the language summaries, chatbot answers and Slack/Teams messages are written in.

const SLACK_WEBHOOK_RE =
  /^https:\/\/hooks\.slack\.com\/services\/[A-Za-z0-9_-]+\/[A-Za-z0-9_-]+\/[A-Za-z0-9_-]+$/;
// Rough first check only; the server checks Teams URLs fully (host, path, sig) before saving.
const TEAMS_WEBHOOK_RE =
  /^https:\/\/[A-Za-z0-9.-]+\.(logic\.azure\.com|environment\.api\.powerplatform\.com)(:443)?\/(powerautomate\/automations\/direct\/)?workflows\/[A-Za-z0-9-]+\/triggers\/manual\/paths\/invoke\/?\?\S*sig=\S+$/;

// label and desc head the page (big title and the line under it) while that part is open.
export const SETTINGS_SECTIONS = [
  {
    id: "slack",
    label: "Slack",
    icon: "send",
    desc: "Where meeting summaries (/slack) and messages (/message) are posted. Pick which ones to send to from + in the chat or Send to Slack on the summary.",
  },
  {
    id: "email",
    label: "Email",
    icon: "mail",
    desc: "Your address book for sending meeting summaries by email (Send by Email on the summary). Only you can see it.",
  },
  {
    id: "profile",
    label: "Profile",
    icon: "user",
    desc: "Your name, password and saved voice. Your saved voice (kept in this browser) is picked for you when you create a new meeting.",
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
] as const satisfies readonly {
  id: string;
  label: string;
  icon: IconName;
  desc: string;
}[];
export type SettingsSection = (typeof SETTINGS_SECTIONS)[number]["id"];

export function isSettingsSection(v: string): v is SettingsSection {
  return SETTINGS_SECTIONS.some((s) => s.id === v);
}

/** Section from a URL hash. The Slack part used to be "Webhooks": old #webhooks links still open it. */
export function settingsSectionFromHash(hash: string): SettingsSection | null {
  const h = hash.replace(/^#/, "");
  if (h === "webhooks") return "slack";
  return isSettingsSection(h) ? h : null;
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
            <li
              key={s.id}
              className={`chat-item ${section === s.id ? "active" : ""}`}
            >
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
      <div hidden={section !== "slack"}>
        <MessageChannels onUpdated={onUpdated} />
      </div>
      <div hidden={section !== "email"}>
        <EmailSettings onUpdated={onUpdated} />
      </div>
      <div hidden={section !== "profile"}>
        <ProfileSettings
          rev={rev}
          onOpenSpeakers={() => onSelect("speakers")}
        />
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

function ProfileSettings({
  rev,
  onOpenSpeakers,
}: {
  rev: number;
  onOpenSpeakers: () => void;
}) {
  const { user, setUser } = useAuth();
  const [name, setName] = useState(user.display_name);
  const [speakerId, setSpeakerId] = useState<number | null>(
    () => getProfile().speakerId,
  );
  const [speakers, setSpeakers] = useState<SpeakerProfile[] | null>(null);
  const [status, setStatus] = useState<StatusMsg | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    api
      .listSpeakers()
      .then(setSpeakers)
      .catch(() => setSpeakers([]));
  }, [rev]);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    const clean = name.trim().replace(/\s+/g, " ");
    if (!clean) return setStatus(fail("Enter your name."));
    setSaving(true);
    try {
      if (clean !== user.display_name)
        setUser((await api.updateMe(clean)).user);
      setProfile({ ...getProfile(), speakerId });
      setName(clean);
      setStatus(ok("Saved your profile."));
    } catch (err) {
      setStatus(fail(`Could not save: ${errorMessage(err)}`));
    } finally {
      setSaving(false);
    }
  }

  const missing =
    speakerId != null &&
    speakers != null &&
    !speakers.some((s) => s.id === speakerId);

  return (
    <>
      <Section>
        <form className="stack settings-form" onSubmit={save}>
          <p className="muted">{`Logged in as ${user.username}${user.is_site_admin ? " (admin)" : ""}.`}</p>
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
              onChange={(e) =>
                setSpeakerId(e.target.value ? Number(e.target.value) : null)
              }
            >
              <option value="">{"None"}</option>
              {(speakers ?? []).map((s) => (
                <option key={s.id} value={s.id}>
                  {`${s.name} (${s.speaker_key})`}
                </option>
              ))}
              {missing && (
                <option value={String(speakerId)}>{"(deleted speaker)"}</option>
              )}
            </select>
          </label>
          {speakers?.length === 0 && (
            <p className="muted small">
              {"No saved speakers yet. "}
              <button
                type="button"
                className="link-btn"
                onClick={onOpenSpeakers}
              >
                {"Save your voice in Speakers"}
              </button>
              {", then pick it here."}
            </p>
          )}
          <div>
            <button type="submit" disabled={saving}>
              {"Save profile"}
            </button>
          </div>
          <Status msg={status} />
        </form>
      </Section>
      <PasswordSettings />
    </>
  );
}

function PasswordSettings() {
  const { user } = useAuth();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<StatusMsg | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    const problem = passwordProblem(next, user.username);
    if (problem) return setStatus(fail(problem));
    if (next !== again) return setStatus(fail("Passwords do not match"));
    setBusy(true);
    try {
      await api.changePassword(current, next);
      setCurrent("");
      setNext("");
      setAgain("");
      setStatus(ok("Password changed. Other devices were logged out."));
    } catch (err) {
      setStatus(fail(`Could not change the password: ${errorMessage(err)}`));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Section title={"Change Password"}>
      <form className="stack settings-form" onSubmit={submit}>
        <label>
          {"Current password"}
          {/* "new-password", not "current-password": browsers ignore "off" on password fields and would
              otherwise fill in the saved login password here. The user must type it themselves. */}
          <ClearablePassword
            value={current}
            onChange={setCurrent}
            autoComplete="new-password"
          />
        </label>
        <label>
          {"Create new password (8+ characters)"}
          <ClearablePassword
            value={next}
            onChange={setNext}
            autoComplete="new-password"
          />
        </label>
        <label>
          {"Confirm new password"}
          <ClearablePassword
            value={again}
            onChange={setAgain}
            autoComplete="new-password"
          />
        </label>
        <div>
          <button type="submit" disabled={busy || !current || !next}>
            {"Change password"}
          </button>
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
    <div
      className="source-cards settings-choices"
      role="radiogroup"
      aria-label={name}
    >
      {options.map((opt) => (
        <label
          key={opt.id}
          className={`source-card ${value === opt.id ? "selected" : ""}`}
        >
          <input
            type="radio"
            name={name}
            value={opt.id}
            checked={value === opt.id}
            onChange={() => onChange(opt.id)}
          />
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
          {
            id: "system",
            title: "System",
            desc: "Follow your computer's light or dark setting.",
            icon: "monitor",
          },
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
          setStatus(
            ok(
              l === "ko"
                ? "Results will be written in Korean."
                : "Results will be written in English.",
            ),
          );
        }}
        options={[
          {
            id: "en",
            title: "English",
            desc: "Summaries and answers in English.",
            icon: "globe",
          },
          {
            id: "ko",
            title: "한국어",
            desc: "요약과 답변을 한국어로 씁니다.",
            icon: "globe",
          },
        ]}
      />
      <Status msg={status} />
    </Section>
  );
}

/* ---------- Email address book ---------- */

const EMAIL_RE = /^[^\s@,<>"]+@[^\s@,<>"]+\.[^\s@,<>"]+$/;

function EmailSettings({ onUpdated }: { onUpdated: () => void }) {
  const [recipients, setRecipients] = useState<EmailRecipient[]>([]);
  const [query, setQuery] = useState("");
  const [configured, setConfigured] = useState(true);
  const [sender, setSender] = useState("");
  const [loaded, setLoaded] = useState(false);
  const [name, setName] = useState("");
  const [address, setAddress] = useState("");
  // After a submit with blanks: each field still empty gets a red border (gone once filled).
  const [flagEmpty, setFlagEmpty] = useState(false);
  const [confirmId, setConfirmId] = useState<number | null>(null);
  const [status, setStatus] = useState<StatusMsg | null>(null);
  const [saving, setSaving] = useState(false);
  // Editing one row in place: its id and the draft values (one row at a time).
  const [editId, setEditId] = useState<number | null>(null);
  const [editName, setEditName] = useState("");
  const [editAddress, setEditAddress] = useState("");
  const [editFlagEmpty, setEditFlagEmpty] = useState(false);
  const [editSaving, setEditSaving] = useState(false);
  // The "Add Address" form shows only after "+ Add address" is pressed.
  const [adding, setAdding] = useState(false);

  const load = useCallback(async () => {
    try {
      const res = await api.listEmailRecipients();
      setRecipients(res.recipients);
      setConfigured(res.configured);
      setSender(res.sender);
    } catch (err) {
      setStatus(fail(`Could not load your address book: ${errorMessage(err)}`));
    } finally {
      setLoaded(true);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const red = (empty: boolean) => (flagEmpty && empty ? true : undefined);

  async function add(e: React.FormEvent) {
    e.preventDefault();
    const cleanName = name.trim().replace(/\s+/g, " ");
    const cleanAddress = address.trim();
    if (!cleanName || !cleanAddress) {
      setFlagEmpty(true);
      return setStatus(fail("Please fill out these fields"));
    }
    setFlagEmpty(false);
    if (!EMAIL_RE.test(cleanAddress))
      return setStatus(
        fail("Enter a valid email address (e.g. name@example.com)."),
      );
    setSaving(true);
    try {
      const created = await api.addEmailRecipient(cleanName, cleanAddress);
      setName("");
      setAddress("");
      setAdding(false);
      await load();
      onUpdated();
      setStatus(ok(`Added ${created.name} (${created.address}).`));
    } catch (err) {
      setStatus(fail(`Could not add the address: ${errorMessage(err)}`));
    } finally {
      setSaving(false);
    }
  }

  function startEdit(r: EmailRecipient) {
    setConfirmId(null);
    setEditId(r.id);
    setEditName(r.name);
    setEditAddress(r.address);
    setEditFlagEmpty(false);
  }

  function cancelEdit() {
    setEditId(null);
    setEditFlagEmpty(false);
  }

  async function saveEdit(r: EmailRecipient) {
    const cleanName = editName.trim().replace(/\s+/g, " ");
    const cleanAddress = editAddress.trim();
    if (!cleanName || !cleanAddress) {
      setEditFlagEmpty(true);
      return setStatus(fail("Please fill out these fields"));
    }
    setEditFlagEmpty(false);
    if (!EMAIL_RE.test(cleanAddress))
      return setStatus(
        fail("Enter a valid email address (e.g. name@example.com)."),
      );
    // Nothing changed: just close the row.
    if (cleanName === r.name && cleanAddress.toLowerCase() === r.address)
      return cancelEdit();
    setEditSaving(true);
    try {
      const updated = await api.updateEmailRecipient(
        r.id,
        cleanName,
        cleanAddress,
      );
      setEditId(null);
      await load();
      onUpdated();
      setStatus(ok(`Saved ${updated.name} (${updated.address}).`));
    } catch (err) {
      setStatus(fail(`Could not save the address: ${errorMessage(err)}`));
    } finally {
      setEditSaving(false);
    }
  }

  async function remove(r: EmailRecipient) {
    setConfirmId(null);
    try {
      await api.deleteEmailRecipient(r.id);
      await load();
      onUpdated();
      setStatus(ok(`Removed ${r.name || r.address}.`));
    } catch (err) {
      setStatus(fail(`Could not remove the address: ${errorMessage(err)}`));
    }
  }

  // Search: name and email. The row being edited stays visible.
  const shownRecipients = recipients.filter(
    (r) => r.id === editId || matchesQuery(query, r.name, r.address),
  );

  return (
    <Section>
      <div className="settings-subhead-row">
        <h3 className="settings-subhead">{"Address Book"}</h3>
        {!adding && (
          <button
            className="secondary"
            onClick={() => {
              cancelEdit();
              setFlagEmpty(false);
              setStatus(null);
              setAdding(true);
            }}
          >
            <Icon name="plus" /> {"Add address"}
          </button>
        )}
      </div>
      <p className="muted small">
        {loaded && !configured
          ? "Sending email is not set up on this server yet (SMTP settings in .env). You can still save addresses."
          : sender
            ? `Emails are sent from ${sender}; replies go to your account's email.`
            : "Your address book is private: only you can see or use it."}
      </p>
      {/* The form opens above the list, so a long list never pushes it out of sight. */}
      {adding && (
        /* noValidate: our own messages in the Status box instead of the browser's email popup. */
        <form className="stack settings-form" onSubmit={add} noValidate>
          <h4>{"Add Address"}</h4>
          <label>
            {"Name"}
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder={"e.g. Sam Lee"}
              maxLength={50}
              autoComplete="off"
              autoFocus
              aria-invalid={red(!name.trim())}
            />
          </label>
          <label>
            {"Email"}
            <input
              type="email"
              value={address}
              onChange={(e) => setAddress(e.target.value)}
              placeholder={"name@example.com"}
              maxLength={254}
              autoComplete="off"
              autoCapitalize="none"
              spellCheck={false}
              aria-invalid={red(!address.trim())}
            />
          </label>
          <div className="row">
            <button type="submit" disabled={saving}>
              {"Add address"}
            </button>
            <button
              type="button"
              className="ghost"
              disabled={saving}
              onClick={() => {
                // Closing clears the draft and its red borders.
                setAdding(false);
                setName("");
                setAddress("");
                setFlagEmpty(false);
                setStatus(null);
              }}
            >
              {"Cancel"}
            </button>
          </div>
        </form>
      )}
      <Status msg={status} />
      {loaded && recipients.length === 0 && (
        <p className="muted">
          {"No address yet. Press “Add address” above to save one."}
        </p>
      )}
      {recipients.length > 0 && (
        <div className="settings-search">
          <ListSearch
            value={query}
            onChange={setQuery}
            placeholder={"Search name or email"}
            label={"Search the address book"}
          />
        </div>
      )}
      {recipients.length > 0 && shownRecipients.length === 0 && (
        <p className="muted">
          {"No address matches. "}
          <button className="link-btn" onClick={() => setQuery("")}>
            {"Clear search"}
          </button>
        </p>
      )}
      {shownRecipients.length > 0 && (
        <ul className="channel-list">
          {shownRecipients.map((r) =>
            editId === r.id ? (
              // Edit in place: Enter saves, Escape cancels.
              <li key={r.id} className="recipient-edit">
                <input
                  value={editName}
                  onChange={(e) => setEditName(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") saveEdit(r);
                    if (e.key === "Escape") cancelEdit();
                  }}
                  aria-label={"Name"}
                  placeholder={"Name"}
                  maxLength={50}
                  autoComplete="off"
                  autoFocus
                  aria-invalid={
                    editFlagEmpty && !editName.trim() ? true : undefined
                  }
                />
                <input
                  type="email"
                  value={editAddress}
                  onChange={(e) => setEditAddress(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") saveEdit(r);
                    if (e.key === "Escape") cancelEdit();
                  }}
                  aria-label={"Email"}
                  placeholder={"name@example.com"}
                  maxLength={254}
                  autoComplete="off"
                  autoCapitalize="none"
                  spellCheck={false}
                  aria-invalid={
                    editFlagEmpty && !editAddress.trim() ? true : undefined
                  }
                />
                <span className="channel-actions">
                  <button onClick={() => saveEdit(r)} disabled={editSaving}>
                    {"Save"}
                  </button>
                  <button
                    className="secondary"
                    onClick={cancelEdit}
                    disabled={editSaving}
                  >
                    {"Cancel"}
                  </button>
                </span>
              </li>
            ) : (
              <li key={r.id}>
                <strong>{r.name}</strong>
                <span className="muted">{r.address}</span>
                {confirmId === r.id ? (
                  <span className="channel-actions">
                    <button className="danger" onClick={() => remove(r)}>
                      {"Yes, remove"}
                    </button>
                    <button
                      className="secondary"
                      onClick={() => setConfirmId(null)}
                    >
                      {"Cancel"}
                    </button>
                  </span>
                ) : (
                  <span className="channel-actions">
                    <RowMenu
                      label={`Actions for ${r.name || r.address}`}
                      items={[
                        {
                          label: "Edit",
                          icon: "edit",
                          onSelect: () => startEdit(r),
                        },
                        {
                          label: "Remove",
                          icon: "trash",
                          danger: true,
                          onSelect: () => setConfirmId(r.id),
                        },
                      ]}
                    />
                  </span>
                )}
              </li>
            ),
          )}
        </ul>
      )}
    </Section>
  );
}

/* ---------- Slack ---------- */

function MessageChannels({ onUpdated }: { onUpdated: () => void }) {
  const [channels, setChannels] = useState<SlackChannel[]>([]);
  const [query, setQuery] = useState("");
  const [editable, setEditable] = useState(false);
  // Teams is off unless the server turns it on (TEAMS_ENABLED); then the form also takes Teams URLs.
  const [teams, setTeams] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [description, setDescription] = useState("");
  // Edit in place: name and description only (the webhook URL stays).
  const [editId, setEditId] = useState<number | null>(null);
  const [editName, setEditName] = useState("");
  const [editDescription, setEditDescription] = useState("");
  const [editNameMissing, setEditNameMissing] = useState(false);
  const [editSaving, setEditSaving] = useState(false);
  const [confirmId, setConfirmId] = useState<number | null>(null);
  const [status, setStatus] = useState<StatusMsg | null>(null);
  const [saving, setSaving] = useState(false);
  // The "Add Slack Channel" form shows only after "+ Add Slack channel" is pressed (like Settings ▸ Email).
  const [adding, setAdding] = useState(false);

  const load = useCallback(async () => {
    try {
      const res = await api.listSlackChannels();
      setChannels(res.channels);
      setEditable(res.editable);
      setTeams(Boolean(res.teams));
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
    if (
      !SLACK_WEBHOOK_RE.test(cleanUrl) &&
      !(teams && TEAMS_WEBHOOK_RE.test(cleanUrl))
    ) {
      return setStatus(
        fail(
          teams
            ? "Enter a Slack webhook URL (https://hooks.slack.com/services/...) or a Teams Workflows webhook URL."
            : "Enter a webhook URL like https://hooks.slack.com/services/...",
        ),
      );
    }
    setSaving(true);
    try {
      const created = await api.addSlackChannel(
        cleanName,
        cleanUrl,
        description.trim(),
      );
      rememberChannel(created);
      setName("");
      setDescription("");
      setUrl("");
      setAdding(false);
      await load();
      onUpdated();
      const kind = teams ? ` (${channelKind(created)})` : "";
      setStatus(
        ok(
          `Added #${created.name}${kind}. It is checked for sending in the chat.`,
        ),
      );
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

  function startEdit(c: SlackChannel) {
    if (c.id == null) return;
    setConfirmId(null);
    setAdding(false);
    setEditId(c.id);
    setEditName(c.name);
    setEditDescription(c.description ?? "");
    setEditNameMissing(false);
  }

  function cancelEdit() {
    setEditId(null);
    setEditNameMissing(false);
  }

  async function saveEdit(c: SlackChannel) {
    if (c.id == null) return;
    const cleanName = editName.trim().replace(/^#/, "").trim();
    const cleanDescription = editDescription.trim().replace(/\s+/g, " ");
    if (!cleanName) {
      setEditNameMissing(true);
      return setStatus(fail("Enter a channel name."));
    }
    setEditNameMissing(false);
    // Nothing changed: just close the row.
    if (cleanName === c.name && cleanDescription === (c.description ?? ""))
      return cancelEdit();
    setEditSaving(true);
    try {
      const updated = await api.updateSlackChannel(
        c.id,
        cleanName,
        cleanDescription,
      );
      setEditId(null);
      await load();
      onUpdated();
      setStatus(ok(`Saved #${updated.name}.`));
    } catch (err) {
      setStatus(fail(`Could not save the channel: ${errorMessage(err)}`));
    } finally {
      setEditSaving(false);
    }
  }

  // Search: channel name, description and kind (the webhook address is hidden, so it is not searched).
  const shownChannels = channels.filter(
    (c) =>
      (c.id != null && c.id === editId) ||
      matchesQuery(query, c.name, c.description, c.kind),
  );

  return (
    <Section>
      <div className="settings-subhead-row">
        <h3 className="settings-subhead">{"Channels"}</h3>
        {editable && !adding && (
          <button
            className="secondary"
            onClick={() => {
              setStatus(null);
              setConfirmId(null);
              setAdding(true);
            }}
          >
            <Icon name="plus" /> {teams ? "Add channel" : "Add Slack channel"}
          </button>
        )}
      </div>
      <p className="muted small">
        {"Your channels are private: only you can see, use or remove them."}
      </p>
      {/* The form opens above the list, so a long list never pushes it out of sight. */}
      {editable && adding && (
        <form className="stack settings-form" onSubmit={add}>
          <h4>{teams ? "Add Channel" : "Add Slack Channel"}</h4>
          <label>
            {"Channel name"}
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder={"e.g. team-dev"}
              maxLength={50}
              autoComplete="off"
              autoFocus
              data-1p-ignore
              data-lpignore="true"
            />
          </label>
          <label>
            {"Channel description (optional)"}
            <input
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder={"e.g. Daily updates for the dev team"}
              maxLength={200}
              autoComplete="off"
              data-1p-ignore
              data-lpignore="true"
            />
          </label>
          <label>
            {"Webhook URL"}
            {/* A plain text field drawn as dots (.masked-input), not type="password": a password field
                makes the browser treat this form as a login and fill in the saved username/password. */}
            <input
              type="text"
              className="masked-input"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder={
                teams
                  ? "Slack or Teams webhook URL"
                  : "https://hooks.slack.com/services/..."
              }
              autoComplete="off"
              autoCapitalize="none"
              spellCheck={false}
              data-1p-ignore
              data-lpignore="true"
            />
          </label>
          <div className="row">
            <button type="submit" disabled={saving}>
              {"Add channel"}
            </button>
            <button
              type="button"
              className="ghost"
              disabled={saving}
              onClick={() => {
                // Closing clears the draft (the URL is a secret) and any message.
                setAdding(false);
                setName("");
                setDescription("");
                setUrl("");
                setStatus(null);
              }}
            >
              {"Cancel"}
            </button>
          </div>
          <div className="muted small webhook-help">
            <p>
              {
                "Slack: api.slack.com/apps → pick an app (or Create New App) → turn on Incoming Webhooks → Add New Webhook to Workspace → choose a channel."
              }
            </p>
            {teams && (
              <p>
                {
                  "Teams: in the channel, ⋯ → Workflows → “Post to a channel when a webhook request is received” → finish the steps → copy the URL."
                }
              </p>
            )}
            <p>
              {
                "Treat the URL like a password; after saving, only its last 4 characters are shown."
              }
            </p>
          </div>
        </form>
      )}
      <Status msg={status} />
      {loaded && channels.length === 0 && (
        <p className="muted">
          {editable
            ? teams
              ? "No channel yet. Press “Add channel” above to add a Slack or Teams webhook."
              : "No channel yet. Press “Add Slack channel” above to add one."
            : "No channel yet. An admin needs to set SLACK_WEBHOOK_URL in .env."}
        </p>
      )}
      {channels.length > 0 && (
        <div className="settings-search">
          <ListSearch
            value={query}
            onChange={setQuery}
            placeholder={"Search channels"}
            label={"Search channels"}
          />
        </div>
      )}
      {channels.length > 0 && shownChannels.length === 0 && (
        <p className="muted">
          {"No channel matches. "}
          <button className="link-btn" onClick={() => setQuery("")}>
            {"Clear search"}
          </button>
        </p>
      )}
      {shownChannels.length > 0 && (
        <ul className="channel-list">
          {shownChannels.map((c) =>
            c.id != null && editId === c.id ? (
              // Edit in place: Enter saves, Escape cancels. The webhook URL is not changed here.
              <li key={c.id} className="recipient-edit">
                <input
                  value={editName}
                  onChange={(e) => setEditName(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") saveEdit(c);
                    if (e.key === "Escape") cancelEdit();
                  }}
                  placeholder={"Channel name"}
                  aria-label={"Channel name"}
                  maxLength={50}
                  autoComplete="off"
                  autoFocus
                  data-1p-ignore
                  data-lpignore="true"
                  aria-invalid={
                    editNameMissing && !editName.trim() ? true : undefined
                  }
                />
                <input
                  value={editDescription}
                  onChange={(e) => setEditDescription(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") saveEdit(c);
                    if (e.key === "Escape") cancelEdit();
                  }}
                  placeholder={"Description (optional)"}
                  aria-label={"Channel description"}
                  maxLength={200}
                  autoComplete="off"
                  data-1p-ignore
                  data-lpignore="true"
                />
                <span className="channel-actions">
                  <button onClick={() => saveEdit(c)} disabled={editSaving}>
                    {"Save"}
                  </button>
                  <button
                    className="ghost"
                    onClick={cancelEdit}
                    disabled={editSaving}
                  >
                    {"Cancel"}
                  </button>
                </span>
              </li>
            ) : (
              <li key={c.id ?? "default"}>
                <strong>{c.default ? c.name : `#${c.name}`}</strong>
                {c.description && (
                  <span className="muted channel-desc">{c.description}</span>
                )}
                {teams && (
                  <span className="badge channel-kind">{channelKind(c)}</span>
                )}
                {c.default ? (
                  <span className="muted small">
                    {"From .env (SLACK_WEBHOOK_URL) — change it there"}
                  </span>
                ) : !editable ? null : confirmId === c.id ? (
                  <span className="channel-actions">
                    <button className="danger" onClick={() => remove(c)}>
                      {"Yes, remove"}
                    </button>
                    <button
                      className="secondary"
                      onClick={() => setConfirmId(null)}
                    >
                      {"Cancel"}
                    </button>
                  </span>
                ) : (
                  <span className="channel-actions">
                    <RowMenu
                      label={`Actions for #${c.name}`}
                      items={[
                        {
                          label: "Edit",
                          icon: "edit",
                          onSelect: () => startEdit(c),
                        },
                        {
                          label: "Remove",
                          icon: "trash",
                          danger: true,
                          onSelect: () => setConfirmId(c.id),
                        },
                      ]}
                    />
                  </span>
                )}
              </li>
            ),
          )}
        </ul>
      )}

      {loaded && !editable && (
        <p className="muted small">
          {
            "Adding and removing channels from the web is turned off on this server (SLACK_WEB_CHANNELS=false)."
          }
        </p>
      )}
    </Section>
  );
}
