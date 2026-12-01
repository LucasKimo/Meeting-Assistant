import { useEffect, useState } from "react";
import { api, errorMessage } from "../api";
import { Icon } from "./Icon";
import { Status, fail, ok, type StatusMsg } from "./Status";
import type { EmailRecipient } from "../types";

// Summary ▸ Send by Email: tick saved recipients (Settings ▸ Email) and/or type addresses, then
// send the meeting as one email. The ticked people are remembered in this browser.

const PICK_KEY = "email.picked";
const ADDRESS_RE = /^[^\s@,<>"]+@[^\s@,<>"]+\.[^\s@,<>"]+$/;

function savedPicks(): number[] | null {
  try {
    const v = JSON.parse(localStorage.getItem(PICK_KEY) ?? "null");
    return Array.isArray(v) ? v.filter((x) => typeof x === "number") : null;
  } catch {
    return null;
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
  /** Bumps when recipients change elsewhere (Settings). */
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
        setPicked(new Set(res.recipients.filter((r) => keep?.includes(r.id)).map((r) => r.id)));
      })
      .catch((err) => setStatus(fail(`Could not load recipients: ${errorMessage(err)}`)))
      .finally(() => setLoaded(true));
  }, [rev]);

  useEffect(() => setStatus(null), [meetingId]);

  function toggle(id: number, on: boolean) {
    const next = new Set(picked);
    if (on) next.add(id);
    else next.delete(id);
    setPicked(next);
    savePicks([...next]);
  }

  const typed = extra
    .split(/[,;\s]+/)
    .map((a) => a.trim())
    .filter(Boolean);
  const badTyped = typed.filter((a) => !ADDRESS_RE.test(a));
  const count = picked.size + typed.length;

  async function send() {
    if (badTyped.length) return setStatus(fail(`Not an email address: ${badTyped.join(", ")}`));
    if (count === 0) return setStatus(fail("Tick a recipient or type an address."));
    setSending(true);
    setStatus(null);
    try {
      const res = await api.sendEmail(meetingId, [...picked], typed);
      setStatus(ok(`Sent the meeting to ${res.to.join(", ")}.`));
      setExtra("");
    } catch (err) {
      setStatus(fail(`Could not send the email: ${errorMessage(err)}`));
    } finally {
      setSending(false);
    }
  }

  return (
    <div className="slack-panel email-panel">
      {loaded && !configured && (
        <p className="status status-error">
          {"No mail server is set up yet. Add the SMTP settings in .env (see Settings ▸ Email), then restart the backend."}
        </p>
      )}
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
        </fieldset>
      )}
      <label className="email-extra">
        {recipients.length > 0 ? "Other addresses (optional)" : "Email addresses"}
        <input
          type="text"
          inputMode="email"
          value={extra}
          onChange={(e) => setExtra(e.target.value)}
          placeholder={"name@example.com, another@example.com"}
          autoComplete="off"
          spellCheck={false}
        />
      </label>
      <div className="row">
        <button className="secondary" onClick={send} disabled={sending || !configured || count === 0}>
          <Icon name="mail" />
          {sending ? "Sending…" : count > 1 ? `Email the meeting to ${count} people` : "Email the meeting"}
        </button>
        <button type="button" className="ghost" onClick={onManage}>
          <Icon name="settings" />
          {recipients.length === 0 ? "Save recipients in Settings" : "Manage recipients in Settings"}
        </button>
      </div>
      <Status msg={status} />
    </div>
  );
}
