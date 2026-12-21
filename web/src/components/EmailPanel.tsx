import { useEffect, useState } from "react";
import { api, errorMessage } from "../api";
import { Icon } from "./Icon";
import { Status, fail, ok, type StatusMsg } from "./Status";
import type { EmailRecipient } from "../types";

// Summary ▸ Send by Email: tick people from your address book (Settings ▸ Email) and/or type
// addresses, then send the meeting summary as one email (everyone in To, replies come to you).
// The ticked people are remembered in this browser.

const PICK_KEY = "email.picked";
// Same shape the server accepts (backend/app/mailer.py valid_address); the server checks again.
const ADDRESS_RE = /^[^\s@,<>"]+@[^\s@,<>"]+\.[^\s@,<>"]+$/;

function savedPicks(): number[] {
  try {
    const v = JSON.parse(localStorage.getItem(PICK_KEY) ?? "[]");
    return Array.isArray(v) ? v.filter((x) => typeof x === "number") : [];
  } catch {
    return [];
  }
}

function savePicks(ids: number[]) {
  try {
    localStorage.setItem(PICK_KEY, JSON.stringify(ids));
  } catch {
    // storage blocked: forget after reload
  }
}

interface Props {
  meetingId: number;
  /** Bumps when the address book changes elsewhere (Settings), so the list reloads. */
  rev: number;
  onManage: () => void;
}

export function EmailPanel({ meetingId, rev, onManage }: Props) {
  const [recipients, setRecipients] = useState<EmailRecipient[]>([]);
  const [configured, setConfigured] = useState(true);
  const [loaded, setLoaded] = useState(false);
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [extra, setExtra] = useState("");
  const [sending, setSending] = useState(false);
  const [status, setStatus] = useState<StatusMsg | null>(null);

  useEffect(() => {
    api
      .listEmailRecipients()
      .then((res) => {
        setRecipients(res.recipients);
        setConfigured(res.configured);
        const keep = savedPicks();
        setPicked(new Set(res.recipients.filter((r) => keep.includes(r.id)).map((r) => r.id)));
      })
      .catch((err) => setStatus(fail(`Could not load your address book: ${errorMessage(err)}`)))
      .finally(() => setLoaded(true));
  }, [rev]);

  useEffect(() => setStatus(null), [meetingId]);

  function choose(next: Set<number>) {
    setPicked(next);
    savePicks([...next]);
  }

  function toggle(id: number, on: boolean) {
    const next = new Set(picked);
    if (on) next.add(id);
    else next.delete(id);
    choose(next);
  }

  const typed = extra
    .split(/[,;\s]+/)
    .map((a) => a.trim())
    .filter(Boolean);
  const badTyped = typed.filter((a) => !ADDRESS_RE.test(a));
  const count = picked.size + typed.length;

  async function send() {
    if (badTyped.length) return setStatus(fail(`Not an email address: ${badTyped.join(", ")}`));
    if (count === 0) return setStatus(fail("Tick someone or type an email address."));
    setSending(true);
    setStatus(null);
    try {
      const res = await api.sendMeetingEmail(meetingId, [...picked], typed);
      setExtra("");
      setStatus(ok(`Sent the summary to ${res.to.join(", ")}.`));
    } catch (err) {
      setStatus(fail(`Could not send the email: ${errorMessage(err)}`));
    } finally {
      setSending(false);
    }
  }

  if (loaded && !configured) {
    return (
      <div className="slack-panel">
        <p className="muted">
          {"Email is not set up on this server yet. An admin needs to add the SMTP settings (SMTP_HOST, SMTP_USER, SMTP_PASSWORD) to .env and restart the backend."}
        </p>
        <Status msg={status} />
      </div>
    );
  }

  return (
    <div className="slack-panel">
      {recipients.length > 0 && (
        <fieldset className="channel-picker">
          <legend>{"Send to (pick one or more)"}</legend>
          {recipients.map((r) => {
            const on = picked.has(r.id);
            return (
              <label key={r.id} className={`chip ${on ? "on" : ""}`} title={r.address}>
                <input type="checkbox" checked={on} onChange={(e) => toggle(r.id, e.target.checked)} />
                {r.name || r.address}
              </label>
            );
          })}
          {recipients.length > 1 && (
            <button
              type="button"
              className="link"
              onClick={() =>
                choose(picked.size === recipients.length ? new Set() : new Set(recipients.map((r) => r.id)))
              }
            >
              {picked.size === recipients.length ? "Clear all" : "Select all"}
            </button>
          )}
        </fieldset>
      )}
      <label className="email-extra">
        {recipients.length > 0 ? "Other addresses (optional)" : "Email addresses"}
        <input
          type="text"
          value={extra}
          onChange={(e) => setExtra(e.target.value)}
          placeholder={"name@example.com, other@example.com"}
          autoComplete="off"
          autoCapitalize="none"
          spellCheck={false}
          inputMode="email"
          aria-invalid={badTyped.length ? true : undefined}
        />
      </label>
      <div className="row">
        <button className="secondary" onClick={send} disabled={sending || count === 0}>
          <Icon name="mail" />
          {sending ? "Sending…" : count > 1 ? `Send the summary to ${count} people` : "Send the summary"}
        </button>
        <button type="button" className="ghost" onClick={onManage}>
          <Icon name="settings" />
          {recipients.length === 0 ? "Save addresses in Settings" : "Manage addresses in Settings"}
        </button>
      </div>
      <p className="muted small">{"Everyone gets the same email and can see each other's address. Replies come to your account's email."}</p>
      <Status msg={status} />
    </div>
  );
}
