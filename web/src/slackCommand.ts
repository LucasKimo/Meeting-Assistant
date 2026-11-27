import type { SlackChannel } from "./types";

// Slash commands typed in the chatbot input. Anything not starting with "/" is a chatbot question.
//
//   /message <text>                     post <text> as-is to the checked channels
//   /message #미팅 #개발 <text>          post to the named channels instead
//   /result                             selected meeting's summary -> checked channels
//   /result <meeting> to <channels>     e.g. "/result Test to 미팅2", "/result to 미팅, 개발", "/result #2 to all"
//   /help                               usage
//
// Korean aliases: /메시지, /결과, /도움말.
// Natural-language sending ("슬랙으로 보내줘") was removed on purpose: guessing message vs summary
// from free text misfired and posted wrong messages to real channels.

/** Minimal meeting info needed to find a meeting by title or number. */
export interface MeetingRef {
  id: number;
  title: string;
}

export type SlashCommand =
  | { kind: "message"; text: string; channels?: SlackChannel[] }
  | { kind: "result"; meetingId?: number; channels?: SlackChannel[] }
  | { kind: "help" }
  | { kind: "error"; message: string };

export interface CommandInfo {
  name: string;
  usage: string;
  description: string;
}

export const COMMANDS: CommandInfo[] = [
  {
    name: "/message",
    usage: "/message [#channel…] <text>",
    description:
      "Posts the text as-is. Put #channels first to choose them; otherwise the checked channels.",
  },
  {
    name: "/result",
    usage: "/result [meeting] [to channel, …]",
    description:
      "Posts a meeting's summary. No meeting = the selected one; no channel = the checked ones. “to all” = every channel.",
  },
  {
    name: "/help",
    usage: "/help",
    description: "Shows this help.",
  },
];

const ALIASES: Record<string, string> = {
  "/message": "/message",
  "/msg": "/message",
  "/메시지": "/message",
  "/result": "/result",
  "/results": "/result",
  "/결과": "/result",
  "/help": "/help",
  "/도움말": "/help",
};

const ALL_WORDS = new Set(["all", "everything", "모든", "모든채널", "전체", "전부", "모두"]);
const DEFAULT_WORDS = new Set(["default", "기본", "기본채널"]);

/** "미팅2, 개발" / "#미팅 #개발" / "all" -> channels. Returns the names it could not find. */
export function resolveChannels(spec: string, channels: SlackChannel[]): { found: SlackChannel[]; unknown: string[] } {
  const tokens = spec
    .split(/[,\s]+/)
    .map((t) => t.trim().replace(/^#/, ""))
    .filter((t) => t && !["and", "및", "&", "채널", "channel", "channels"].includes(t.toLowerCase()));
  const found: SlackChannel[] = [];
  const unknown: string[] = [];
  const add = (c: SlackChannel) => {
    if (!found.includes(c)) found.push(c);
  };
  for (const raw of tokens) {
    const t = raw.toLowerCase();
    if (ALL_WORDS.has(t)) {
      channels.forEach(add);
      continue;
    }
    if (DEFAULT_WORDS.has(t)) {
      const d = channels.find((c) => c.default);
      if (d) add(d);
      else unknown.push(raw);
      continue;
    }
    const match = channels.find((c) => !c.default && c.name.toLowerCase() === t);
    if (match) add(match);
    else unknown.push(raw);
  }
  return { found, unknown };
}

/** "Test" / "#2" / "2" -> meeting. Exact title first, then a unique partial match. */
export function resolveMeeting(spec: string, meetings: MeetingRef[]): MeetingRef | MeetingRef[] | null {
  const s = spec.trim();
  const num = s.match(/^#?(\d+)$/);
  if (num) return meetings.find((m) => m.id === Number(num[1])) ?? null;
  const lower = s.toLowerCase();
  const exact = meetings.filter((m) => m.title.trim().toLowerCase() === lower);
  if (exact.length === 1) return exact[0];
  if (exact.length > 1) return exact;
  const partial = meetings.filter((m) => m.title.toLowerCase().includes(lower));
  if (partial.length === 1) return partial[0];
  return partial.length > 1 ? partial : null;
}

const channelList = (channels: SlackChannel[]) =>
  channels.map((c) => (c.default ? c.name : `#${c.name}`)).join(", ") || "-";

/** null = not a slash command (send it to the chatbot). */
export function parseSlash(
  input: string,
  channels: SlackChannel[],
  meetings: MeetingRef[],
): SlashCommand | null {
  const text = input.trim();
  if (!text.startsWith("/")) return null;
  const head = text.split(/\s+/)[0];
  const rest = text.slice(head.length).trim();
  const name = ALIASES[head.toLowerCase()];
  if (!name) {
    return {
      kind: "error",
      message: `Unknown command: ${head}. Type /help for usage.`,
    };
  }
  if (name === "/help") return { kind: "help" };

  if (name === "/message") {
    // Leading #channel tokens pick the channels; the rest is the message.
    const picked: string[] = [];
    let body = rest;
    for (;;) {
      const m = body.match(/^#(\S+)\s*/);
      if (!m) break;
      picked.push(m[1]);
      body = body.slice(m[0].length);
    }
    if (!body.trim()) {
      return { kind: "error", message: "Write the text to send, e.g. /message Hello all" };
    }
    if (picked.length === 0) return { kind: "message", text: body.trim() };
    const { found, unknown } = resolveChannels(picked.join(" "), channels);
    if (unknown.length) {
      return {
        kind: "error",
        message: `Unknown channel: ${unknown.join(", ")}. Registered: ${channelList(channels)}`,
      };
    }
    return { kind: "message", text: body.trim(), channels: found };
  }

  // /result [meeting] [to channels]
  let meetingSpec = rest;
  let channelSpec = "";
  const to = rest.match(/(?:^|\s)to\s+(.+)$/i);
  if (to) {
    channelSpec = to[1];
    meetingSpec = rest.slice(0, to.index).trim();
  }
  let meetingId: number | undefined;
  if (meetingSpec) {
    const found = resolveMeeting(meetingSpec, meetings);
    if (found === null) {
      return {
        kind: "error",
        message: `No meeting matches “${meetingSpec}”. Use its title or number (e.g. #2).`,
      };
    }
    if (Array.isArray(found)) {
      const names = found.map((m) => `#${m.id} ${m.title}`).join(", ");
      return {
        kind: "error",
        message: `Several meetings match “${meetingSpec}”: ${names}. Pick one by number (e.g. /result #${found[0].id} to …).`,
      };
    }
    meetingId = found.id;
  }
  if (!channelSpec) return { kind: "result", meetingId };
  const { found, unknown } = resolveChannels(channelSpec, channels);
  if (unknown.length || found.length === 0) {
    return {
      kind: "error",
      message: `Unknown channel: ${unknown.join(", ") || channelSpec}. Registered: ${channelList(channels)}`,
    };
  }
  return { kind: "result", meetingId, channels: found };
}
