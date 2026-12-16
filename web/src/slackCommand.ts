import type { SlackChannel } from "./types";

// Slash commands typed in the chatbot input. Anything not starting with "/" is a chatbot question.
//
//   /result                             show the selected meeting's summary here (what the Summary page shows)
//   /result <meeting>                   e.g. "/result Test", "/result #2"
//   /slack                              selected meeting's summary -> checked channels (Teams ones too, if Teams is on)
//   /slack <meeting> to <channels>      e.g. "/slack Test to 미팅2", "/slack to 미팅, 개발", "/slack #2 to all"
//   /slack <meeting> #<channel> …       e.g. "/slack Speaker Test #미팅", "/slack #2 #미팅 #개발"
//   Square brackets copied from the usage line are ignored: "/slack [Speaker Test] [#미팅]".
//   /message <text>                     post <text> as-is to the checked channels
//   /message #미팅 #개발 <text>          post to the named channels instead
//   /help                               usage
//
// Korean aliases: /결과, /요약, /슬랙, /메시지, /도움말.
// Natural-language sending ("슬랙으로 보내줘") was removed on purpose: guessing message vs summary
// from free text misfired and posted wrong messages to real channels.

/** Minimal meeting info needed to find a meeting by title or number. */
export interface MeetingRef {
  id: number;
  title: string;
}

export type SlashCommand =
  | { kind: "message"; text: string; channels?: SlackChannel[] }
  /** Show a meeting's summary in the chat (nothing is sent). */
  | { kind: "result"; meetingId?: number }
  /** Post a meeting's summary to the chosen channels. */
  | { kind: "slack"; meetingId?: number; channels?: SlackChannel[] }
  | { kind: "help" }
  | { kind: "error"; message: string };

export interface CommandInfo {
  name: string;
  usage: string;
  description: string;
}

export const COMMANDS: CommandInfo[] = [
  {
    name: "/result",
    usage: "/result [meeting]",
    description:
      "Shows a meeting's summary, decisions and action items here, as on the Summary page. No meeting = the selected one.",
  },
  {
    name: "/slack",
    usage: "/slack [meeting] [#channel …]",
    description:
      "Posts a meeting's summary to Slack, e.g. /slack Speaker Test #미팅. No meeting = the selected one; no channel = the checked ones. “to all” = every channel (“to 미팅, 개발” also works).",
  },
  {
    name: "/message",
    usage: "/message [#channel…] <text>",
    description:
      "Posts the text to Slack as-is. Put #channels first to choose them; otherwise the checked channels.",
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
  "/summary": "/result",
  "/결과": "/result",
  "/요약": "/result",
  "/slack": "/slack",
  "/슬랙": "/slack",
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

/** "[Speaker Test] [#미팅]" -> "Speaker Test #미팅": people copy the brackets from the usage line. */
const unbracket = (s: string) =>
  s
    .replace(/\[([^[\]]*)\]/g, " $1 ")
    .replace(/\s+/g, " ")
    .trim();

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
      // "#미팅" or "[#미팅]" (brackets copied from the usage line).
      const m = body.match(/^\[?#([^\s\]]+)\]?\s*/);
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

  // /result [meeting] · /slack [meeting] [to channels] · /slack [meeting] #channel …
  // Square brackets copied from the usage line ("[Speaker Test] [#미팅]") are dropped.
  const args = unbracket(rest);
  let meetingSpec = args;
  let channelSpec = "";
  const to = args.match(/(?:^|\s)to\s+(.+)$/i);
  if (to) {
    channelSpec = to[1];
    meetingSpec = args.slice(0, to.index).trim();
  } else {
    // Trailing #channel tokens pick the channels ("/slack Speaker Test #미팅 #개발").
    // "#2" is a meeting number, not a channel, so a number stops the peeling.
    const tokens = args.split(/\s+/).filter(Boolean);
    const picked: string[] = [];
    while (tokens.length > 0) {
      const m = tokens[tokens.length - 1].replace(/,+$/, "").match(/^#(.+)$/);
      if (!m || /^\d+$/.test(m[1])) break;
      picked.unshift(m[1]);
      tokens.pop();
    }
    if (picked.length > 0) {
      channelSpec = picked.join(" ");
      meetingSpec = tokens.join(" ").replace(/,+$/, "").trim();
    }
  }
  if (name === "/result" && channelSpec) {
    return {
      kind: "error",
      message: `/result only shows the summary here. To post it to Slack, use /slack ${rest}`,
    };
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
      const example = name === "/slack" ? `/slack #${found[0].id} to …` : `/result #${found[0].id}`;
      return {
        kind: "error",
        message: `Several meetings match “${meetingSpec}”: ${names}. Pick one by number (e.g. ${example}).`,
      };
    }
    meetingId = found.id;
  }
  if (name === "/result") return { kind: "result", meetingId };
  if (!channelSpec) return { kind: "slack", meetingId };
  const { found, unknown } = resolveChannels(channelSpec, channels);
  if (unknown.length || found.length === 0) {
    return {
      kind: "error",
      message: `Unknown channel: ${unknown.join(", ") || channelSpec}. Registered: ${channelList(channels)}`,
    };
  }
  return { kind: "slack", meetingId, channels: found };
}
