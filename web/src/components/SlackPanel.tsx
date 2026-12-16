import { useCallback, useEffect, useState } from "react";
import { api, errorMessage } from "../api";
import { Status, fail, type StatusMsg } from "./Status";
import { Icon } from "./Icon";
import { channelKey, channelKind, channelLabel, saveChannelKeys, savedChannelKeys } from "../slackChannels";
import type { SlackChannel } from "../types";

// In the chat's + menu and on the summary: pick which channels (Slack and/or Teams) to send to,
// one or more, and send the selected meeting. Adding and removing channels lives on the Settings page.

export { channelLabel };

interface Props {
  selected: SlackChannel[];
  onSelect: (channels: SlackChannel[]) => void;
  onSend: () => void;
  sending: boolean;
  /** Called with the channel list whenever it (re)loads. */
  onChannels?: (channels: SlackChannel[]) => void;
  /** Bumps when channels change elsewhere (Settings), so the list reloads. */
  rev: number;
  onManage: () => void;
}

export function SlackPanel({ selected, onSelect, onSend, sending, onChannels, rev, onManage }: Props) {
  const [channels, setChannels] = useState<SlackChannel[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [status, setStatus] = useState<StatusMsg | null>(null);

  const load = useCallback(async () => {
    try {
      const res = await api.listSlackChannels();
      setChannels(res.channels);
      onChannels?.(res.channels);
      const saved = savedChannelKeys();
      let pick = res.channels.filter((c) => (saved ?? []).includes(channelKey(c)));
      // First visit (nothing saved yet): start with the first channel checked.
      if (saved === null) pick = res.channels.slice(0, 1);
      saveChannelKeys(pick.map(channelKey));
      onSelect(pick);
      setStatus(null);
    } catch (err) {
      setStatus(fail(`Could not load Slack channels: ${errorMessage(err)}`));
    } finally {
      setLoaded(true);
    }
  }, [onSelect, onChannels]);

  // Load on start and whenever channels change on the Settings page.
  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rev]);

  // Kind badges only matter when Teams channels are listed (the server hides them while Teams is off).
  const hasTeams = channels.some((c) => c.kind === "teams");

  function choose(next: SlackChannel[]) {
    saveChannelKeys(next.map(channelKey));
    onSelect(next);
  }

  function toggle(channel: SlackChannel, on: boolean) {
    const keys = new Set(selected.map(channelKey));
    if (on) keys.add(channelKey(channel));
    else keys.delete(channelKey(channel));
    choose(channels.filter((c) => keys.has(channelKey(c))));
  }

  return (
    <div className="slack-panel">
      {channels.length > 0 && (
        <fieldset className="channel-picker">
          <legend>{"Slack channels to send to (pick one or more)"}</legend>
          {channels.map((c) => {
            const on = selected.some((s) => channelKey(s) === channelKey(c));
            return (
              <label key={channelKey(c)} className={`chip ${on ? "on" : ""}`}>
                <input type="checkbox" checked={on} onChange={(e) => toggle(c, e.target.checked)} />
                {channelLabel(c)}
                {hasTeams && <span className="badge channel-kind">{channelKind(c)}</span>}
              </label>
            );
          })}
          {channels.length > 1 && (
            <button
              type="button"
              className="link"
              onClick={() => choose(selected.length !== channels.length ? channels : [])}
            >
              {selected.length === channels.length ? "Clear all" : "Select all"}
            </button>
          )}
        </fieldset>
      )}
      {loaded && channels.length === 0 && <p className="muted">{"There is no Slack channel yet."}</p>}
      <div className="row">
        <button className="secondary" onClick={onSend} disabled={sending || selected.length === 0}>
          <Icon name="send" />
          {selected.length > 1 ? `Send the meeting to ${selected.length} channels` : "Send the meeting to Slack"}
        </button>
        <button type="button" className="ghost" onClick={onManage}>
          <Icon name="settings" />
          {channels.length === 0 ? "Add a channel in Settings" : "Manage channels in Settings"}
        </button>
      </div>
      <Status msg={status} />
    </div>
  );
}
