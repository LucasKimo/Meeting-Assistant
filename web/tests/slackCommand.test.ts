// Chat slash commands (src/slackCommand.ts). Run: npm test (node --test, no install needed).
import { test } from "node:test";
import assert from "node:assert/strict";
import { parseSlash } from "../src/slackCommand.ts";

const channels = [
  { id: null, name: "Default channel (.env)", kind: "slack", masked: "", created_at: null, default: true },
  { id: 1, name: "미팅", kind: "slack", masked: "", created_at: null, default: false },
  { id: 2, name: "개발", kind: "slack", masked: "", created_at: null, default: false },
] as const;
const meetings = [
  { id: 5, title: "Speaker Test" },
  { id: 2, title: "Weekly" },
];
const parse = (text: string) => parseSlash(text, channels as never, meetings);
const names = (r: ReturnType<typeof parse>) =>
  r && "channels" in r ? r.channels?.map((c) => c.name) : undefined;

test("meeting + #channel, with or without brackets", () => {
  for (const t of ["/slack Speaker Test #미팅", "/slack Speaker Test [#미팅]", "/slack [Speaker Test] [#미팅]"]) {
    const r = parse(t);
    assert.equal(r?.kind, "slack", t);
    assert.equal(r && "meetingId" in r ? r.meetingId : undefined, 5, t);
    assert.deepEqual(names(r), ["미팅"], t);
  }
});

test("'to' form and several channels", () => {
  assert.deepEqual(names(parse("/slack Speaker Test to 미팅")), ["미팅"]);
  assert.deepEqual(names(parse("/slack Speaker Test #미팅, #개발")), ["미팅", "개발"]);
  assert.equal(names(parse("/slack to all"))?.length, 3);
});

test("#number is a meeting, not a channel", () => {
  const r = parse("/slack #2 #미팅");
  assert.equal(r && "meetingId" in r ? r.meetingId : undefined, 2);
  assert.deepEqual(names(r), ["미팅"]);
  assert.deepEqual(parse("/slack #2"), { kind: "slack", meetingId: 2 });
});

test("unknown channel and unknown command", () => {
  const r = parse("/slack Speaker Test #없는채널");
  assert.equal(r?.kind, "error");
  assert.match(r && "message" in r ? r.message : "", /Unknown channel: 없는채널/);
  assert.equal(parse("/send")?.kind, "error");
  assert.equal(parse("hello"), null);
});

test("/message keeps brackets in the text", () => {
  assert.deepEqual(parse("/message [#미팅] hello [x]"), { kind: "message", text: "hello [x]", channels: [channels[1]] });
  assert.equal(parse("/message #미팅")?.kind, "error");
});

test("/result with a channel points to /slack", () => {
  const r = parse("/result Speaker Test #미팅");
  assert.equal(r?.kind, "error");
  assert.match(r && "message" in r ? r.message : "", /use \/slack/);
});
