import { useCallback, useEffect, useState } from "react";
import { api, errorMessage } from "../api";
import { Status, fail, ok, type StatusMsg } from "./Status";
import { Icon } from "./Icon";
import type { SlackChannel } from "../types";

// Pick which Slack channels to send to (one or more), and (when the server allows it)
// register or remove channels. The backend never returns webhook URLs; we only show
// the masked tail.

const STORAGE_KEY = "slack-channels"; // remembers the chosen channel ids only (not secret)
const WEBHOOK_RE = /^https:\/\/hooks\.slack\.com\/services\/[A-Za-z0-9_-]+\/[A-Za-z0-9_-]+\/[A-Za-z0-9_-]+$/;

const keyOf = (c: SlackChannel) => (c.id == null ? "default" : String(c.id));
export const channelLabel = (c: SlackChannel) => (c.default ? c.name : `#${c.name}`);

function savedKeys(): string[] {
  try {
    const raw = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "[]");
    return Array.isArray(raw) ? raw.map(String) : [];
  } catch {
    return [];
  }
}

const saveKeys = (list: SlackChannel[]) => localStorage.setItem(STORAGE_KEY, JSON.stringify(list.map(keyOf)));

interface Props {
  selected: SlackChannel[];
  onSelect: (channels: SlackChannel[]) => void;
  onSend: () => void;
  sending: boolean;
  /** Called with the channel list whenever it (re)loads. */
  onChannels?: (channels: SlackChannel[]) => void;
}

export function SlackPanel({ selected, onSelect, onSend, sending, onChannels }: Props) {
  const [channels, setChannels] = useState<SlackChannel[]>([]);
  const [editable, setEditable] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [confirmId, setConfirmId] = useState<number | null>(null);
  const [status, setStatus] = useState<StatusMsg | null>(null);

  const load = useCallback(
    async (wantKeys?: string[]) => {
      try {
        const res = await api.listSlackChannels();
        setChannels(res.channels);
        onChannels?.(res.channels);
        setEditable(res.editable);
        const want = new Set(wantKeys ?? savedKeys());
        let pick = res.channels.filter((c) => want.has(keyOf(c)));
        // First visit (nothing saved yet): start with the first channel checked.
        if (pick.length === 0 && wantKeys === undefined && localStorage.getItem(STORAGE_KEY) === null) {
          pick = res.channels.slice(0, 1);
        }
        saveKeys(pick);
        onSelect(pick);
      } catch (err) {
        setStatus(fail(`Could not load Slack channels: ${errorMessage(err)}`));
      } finally {
        setLoaded(true);
      }
    },
    [onSelect, onChannels],
  );

  // Load once on start.
  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function toggle(channel: SlackChannel, on: boolean) {
    const keys = new Set(selected.map(keyOf));
    if (on) keys.add(keyOf(channel));
    else keys.delete(keyOf(channel));
    const next = channels.filter((c) => keys.has(keyOf(c)));
    saveKeys(next);
    onSelect(next);
  }

  function selectAll(on: boolean) {
    const next = on ? channels : [];
    saveKeys(next);
    onSelect(next);
  }

  async function add(e: React.FormEvent) {
    e.preventDefault();
    const cleanName = name.trim().replace(/^#/, "").trim();
    const cleanUrl = url.trim();
    if (!cleanName) return setStatus(fail("Enter a channel name."));
    if (!WEBHOOK_RE.test(cleanUrl)) {
      return setStatus(
        fail(
          "Enter a webhook URL like https://hooks.slack.com/services/...",
        ),
      );
    }
    try {
      const created = await api.addSlackChannel(cleanName, cleanUrl);
      setName("");
      setUrl("");
      await load([...selected.map(keyOf), keyOf(created)]);
      setStatus(ok(`Added #${created.name}.`));
    } catch (err) {
      setStatus(fail(`Could not add the channel: ${errorMessage(err)}`));
    }
  }

  async function remove(channel: SlackChannel) {
    if (channel.id == null) return;
    setConfirmId(null);
    try {
      await api.deleteSlackChannel(channel.id);
      await load(selected.map(keyOf).filter((k) => k !== keyOf(channel)));
      setStatus(ok(`Removed #${channel.name}.`));
    } catch (err) {
      setStatus(fail(`Could not remove the channel: ${errorMessage(err)}`));
    }
  }

  const registered = channels.filter((c) => !c.default);

  return (
    <div className="slack-panel">
      {channels.length > 0 && (
        <fieldset className="channel-picker">
          <legend>{"Slack channels to send to (pick one or more)"}</legend>
          {channels.map((c) => {
            const on = selected.some((s) => keyOf(s) === keyOf(c));
            return (
              <label key={keyOf(c)} className={`chip ${on ? "on" : ""}`}>
                <input type="checkbox" checked={on} onChange={(e) => toggle(c, e.target.checked)} />
                {channelLabel(c)}
              </label>
            );
          })}
          {channels.length > 1 && (
            <button type="button" className="link" onClick={() => selectAll(selected.length !== channels.length)}>
              {selected.length === channels.length ? "Clear all" : "Select all"}
            </button>
          )}
        </fieldset>
      )}
      <div className="row">
        <button className="secondary" onClick={onSend} disabled={sending || selected.length === 0}>
          <Icon name="send" />
          {selected.length > 1
            ? `Send the meeting to ${selected.length} channels`
            : "Send the meeting to Slack"}
        </button>
      </div>
      {loaded && channels.length === 0 && (
        <p className="muted">
          {editable
            ? "There is no channel yet. Register a Slack webhook under “Manage channels” below."
            : "There is no channel yet. An admin needs to set SLACK_WEBHOOK_URL in .env."}
        </p>
      )}

      {editable && (
        <details className="slack-manage">
          <summary>{"Manage channels"}</summary>
          {registered.length > 0 && (
            <ul className="channel-list">
              {registered.map((c) => (
                <li key={keyOf(c)}>
                  <strong>#{c.name}</strong>
                  <code className="muted">{c.masked}</code>
                  {confirmId === c.id ? (
                    <>
                      <button className="danger" onClick={() => remove(c)}>
                        {"Yes, remove"}
                      </button>
                      <button className="secondary" onClick={() => setConfirmId(null)}>
                        {"Cancel"}
                      </button>
                    </>
                  ) : (
                    <button className="danger-outline" onClick={() => setConfirmId(c.id)}>
                      {"Remove"}
                    </button>
                  )}
                </li>
              ))}
            </ul>
          )}
          <form className="stack" onSubmit={add}>
            <label>
              {"Channel name"}
              <input
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder={"e.g. team-dev"}
                maxLength={50}
              />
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
              <button type="submit">{"Add"}</button>
            </div>
          </form>
          <p className="muted small">
            {"To get a webhook: api.slack.com/apps → pick an app (or Create New App) → turn on Incoming Webhooks → Add New Webhook to Workspace → choose a channel. Treat the URL like a password; after saving, only its last 4 characters are shown."}
          </p>
        </details>
      )}
      <Status msg={status} />
    </div>
  );
}
