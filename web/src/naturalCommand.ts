import type { MeetingRef } from "./slackCommand";
import type { SlackChannel } from "./types";

// Turns a plain sentence that asks to post to Slack into the matching slash command, e.g.
//   send meeting "Test" result to #미팅 channel   ->  /slack Test to 미팅
//   Test 회의 결과 미팅 채널에 보내줘            ->  /slack Test to 미팅
//   (팀즈/teams words count only while a Teams channel is listed, i.e. TEAMS_ENABLED is on.)
//   개발 채널에 '배포 끝났어요' 보내줘           ->  /message #개발 배포 끝났어요
//   send hello everyone to all channels          ->  /message #미팅 #개발 hello everyone
// It never sends anything itself; the chat runs the returned command right away (no confirm step).
// Returns null when the sentence does not look like a Slack request; it then goes to the chatbot.

const SEND = /(보내|전송|공유|올려|올리|\bsend\b|\bpost\b|\bshare\b)/i;
const TARGET = /(슬랙|slack|채널|channel)/i;
const TARGET_TEAMS = /(팀즈|teams)/i;
const ALL = /(?:모든|전체|전부|모두)\s*(?:슬랙\s*)?(?:채널|channel)s?|(?:채널|channel)s?\s*(?:전부|모두)|\ball\s+(?:the\s+)?(?:slack\s+)?channels?\b|\bevery\s+channel\b/i;
const DEFAULT = /기본\s*(?:슬랙\s*)?(?:채널|channel)|\bdefault\s+channel\b/i;
const QUOTED = /["“”'‘’「『]([^"“”'‘’」』]+)["“”'‘’」』]/;
// The sentence is about a meeting's result when it uses one of these (prefix match for English
// so plurals, -ed forms and common misspellings count: analysed/analyzed/analised, results...).
const RESULT_KO = /(요약|결과|회의록|정리|분석)/;
const RESULT_EN_PREFIX = ["summar", "result", "analy", "anali", "recap", "minute", "note", "report", "outcome", "decision"];
const PARTICLE = "(?:에다가|에다|에게|한테|으로|로|에|이랑|랑|하고|,|\\s*및)";

const esc = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** Registered channels named in the sentence: "#미팅" anywhere, or "미팅 채널" / "미팅에" / "미팅이랑". */
function namedChannels(text: string, channels: SlackChannel[]): SlackChannel[] {
  const found: SlackChannel[] = [];
  let rest = text;
  for (const c of [...channels].filter((x) => !x.default).sort((a, b) => b.name.length - a.name.length)) {
    const n = esc(c.name);
    const re = new RegExp(
      `#${n}(?=[\\s.,!?]|$|${PARTICLE}|\\s*(?:채널|channel))|(?<=^|[\\s"'“‘(])${n}(?:\\s*(?:채널|channel)s?${PARTICLE}?|${PARTICLE})(?=[\\s.,!?]|$)`,
      "i",
    );
    if (re.test(rest)) {
      found.push(c);
      rest = rest.replace(new RegExp(re.source, "gi"), " ");
    }
  }
  return found;
}

function mentionsResult(text: string): boolean {
  if (RESULT_KO.test(text)) return true;
  return text
    .toLowerCase()
    .split(/[^a-z]+/)
    .some((w) => RESULT_EN_PREFIX.some((p) => w.startsWith(p)));
}

/** Longest meeting title that appears in the text as a whole word (or inside quotes). */
function findMeeting(text: string, meetings: MeetingRef[]): MeetingRef | undefined {
  return [...meetings]
    .filter((m) => m.title.trim())
    .sort((a, b) => b.title.length - a.title.length)
    .find((m) =>
      new RegExp(`(?<=^|[\\s"'“‘「(])${esc(m.title.trim())}(?=$|[\\s"'”’」).,!?]|회의|의|을|를|은|는|이|가)`, "i").test(text),
    );
}

/** What is left after removing the command words: the message to post. */
function leftover(text: string, named: SlackChannel[], teams: boolean): string {
  const M = "\u0001";
  let s = ` ${text} `.replace(new RegExp(ALL.source, "gi"), M).replace(new RegExp(DEFAULT.source, "gi"), M);
  for (const c of named) {
    const n = esc(c.name);
    s = s.replace(new RegExp(`#?${n}(?:\\s*(?:채널|channel))?${PARTICLE}?`, "gi"), M);
  }
  return s
    .replace(/(슬랙|slack|채널|channel)s?(에다가|에다|에게|한테|으로|로|에)?/gi, M)
    .replace(teams ? /(팀즈|teams)(에다가|에다|에게|한테|으로|로|에)?/gi : /(?!)/g, M)
    .replace(new RegExp(String.raw`\b(?:to|into|on|in)\s+(?:(?:the|our|my|a)\s+)?(?=${M})`, "gi"), " ")
    .replace(new RegExp(String.raw`(?:\b(?:the|our|my|a)\s+)+(?=${M})`, "gi"), " ")
    .replaceAll(M, " ")
    .replace(/(보내|전송|올려|올리|공유|\bsend\b|\bpost\b|\bshare\b)\S*/gi, " ")
    .replace(/(해\s*줘|해\s*주세요|해라|주세요|좀|please)/gi, " ")
    .replace(/\s+/g, " ")
    .trim()
    .replace(/(이라고|라고|을|를)$/, "")
    .trim();
}

function channelArg(all: boolean, useDefault: boolean, named: SlackChannel[]): string {
  if (all) return "all";
  const parts = [...(useDefault ? ["default"] : []), ...named.map((c) => c.name)];
  return parts.join(", ");
}

/** Returns the slash command this sentence most likely means, or null. */
export function suggestSlash(input: string, channels: SlackChannel[], meetings: MeetingRef[]): string | null {
  const text = input.trim();
  if (!text || text.startsWith("/") || !SEND.test(text)) return null;
  const quoted = text.match(QUOTED);
  const where = quoted ? text.replace(quoted[0], " ") : text; // channel words inside quotes don't count
  const all = ALL.test(where);
  const useDefault = !all && DEFAULT.test(where);
  const named = all ? [] : namedChannels(where, channels);
  const teams = channels.some((c) => c.kind === "teams");
  if (!all && !useDefault && named.length === 0 && !TARGET.test(where) && !(teams && TARGET_TEAMS.test(where))) {
    return null;
  }
  const to = channelArg(all, useDefault, named);

  // Quoted text that is a meeting title means that meeting ("send meeting "Test" result").
  const quotedMeeting = quoted ? meetings.find((m) => m.title.trim().toLowerCase() === quoted[1].trim().toLowerCase()) : undefined;
  const meeting = quotedMeeting ?? findMeeting(where, meetings);
  const wantsResult = mentionsResult(quoted && !quotedMeeting ? where : text) || Boolean(quotedMeeting);

  if (wantsResult && !(quoted && !quotedMeeting)) {
    const title = meeting ? (/\sto\s/i.test(` ${meeting.title} `) ? `#${meeting.id}` : meeting.title) : "";
    return ["/slack", title, to ? `to ${to}` : ""].filter(Boolean).join(" ");
  }

  const body = quoted && !quotedMeeting ? quoted[1].trim() : leftover(text, named, teams);
  if (!body) return null;
  if (all) return `/message #all ${body}`;
  const tags = [...(useDefault ? ["#default"] : []), ...named.filter((c) => !/\s/.test(c.name)).map((c) => `#${c.name}`)];
  return ["/message", ...tags, body].join(" ");
}
