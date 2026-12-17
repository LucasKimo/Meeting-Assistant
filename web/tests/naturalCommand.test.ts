// Plain sentences that ask to post to Slack (src/naturalCommand.ts).
import { test } from "node:test";
import assert from "node:assert/strict";
import { suggestSlash } from "../src/naturalCommand.ts";

const slackOnly = [{ id: 1, name: "dev", kind: "slack", masked: "", created_at: null, default: false }];
const withTeams = [...slackOnly, { id: 2, name: "개발팀", kind: "teams", masked: "", created_at: null, default: false }];
const meetings = [{ id: 3, title: "Test" }];
const s = (text: string, ch: unknown[] = slackOnly) => suggestSlash(text, ch as never, meetings);

test("meeting result to a named channel", () => {
  assert.equal(s("Test 회의 결과 dev 채널에 보내줘"), "/slack Test to dev");
  assert.equal(s("Test 회의 결과 슬랙에 보내줘"), "/slack Test");
});

test("a message to a channel", () => {
  assert.equal(s("dev 채널에 '배포 끝' 보내줘"), "/message #dev 배포 끝");
});

test("teams words count only when a Teams channel is listed", () => {
  assert.equal(s("Test 회의 결과 팀즈에 보내줘"), null);
  assert.equal(s("Test 회의 결과 팀즈에 보내줘", withTeams), "/slack Test");
});

test("ordinary questions go to the chatbot", () => {
  assert.equal(s("지난 회의에서 뭐 결정했어?"), null);
});
