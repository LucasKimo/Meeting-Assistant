import type { SlackChannel } from "./types";

// Which channels the chat sends to is remembered in this browser (channel ids only, not secret).
// Shared by the chat picker and the Settings page, so a channel added in Settings starts checked.

const STORAGE_KEY = "slack-channels";

export const channelKey = (c: SlackChannel) => (c.id == null ? "default" : String(c.id));
export const channelLabel = (c: SlackChannel) => (c.default ? c.name : `#${c.name}`);
/** "Slack" / "Teams", for the small badge next to a channel name. */
export const channelKind = (c: SlackChannel) => (c.kind === "teams" ? "Teams" : "Slack");

/** Saved channel keys, or null when nothing was ever saved (first visit). */
export function savedChannelKeys(): string[] | null {
  const raw = localStorage.getItem(STORAGE_KEY);
  if (raw === null) return null;
  try {
    const list = JSON.parse(raw);
    return Array.isArray(list) ? list.map(String) : [];
  } catch {
    return [];
  }
}

export function saveChannelKeys(keys: string[]): void {
  localStorage.setItem(STORAGE_KEY, JSON.stringify([...new Set(keys)]));
}

/** Check a channel for sending (e.g. right after it is added in Settings). */
export function rememberChannel(c: SlackChannel): void {
  saveChannelKeys([...(savedChannelKeys() ?? []), channelKey(c)]);
}
