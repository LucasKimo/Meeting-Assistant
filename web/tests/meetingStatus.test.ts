// Meeting status words on screen (src/meetingStatus.ts).
import { test } from "node:test";
import assert from "node:assert/strict";
import { statusLabel } from "../src/meetingStatus.ts";

test("stored status -> label", () => {
  assert.equal(statusLabel("analyzed"), "Summarized");
  assert.equal(statusLabel("live"), "Transcribed");
  assert.equal(statusLabel("draft"), "Draft");
  assert.equal(statusLabel("voices_ready"), "Voices ready");
  assert.equal(statusLabel("something_new"), "something_new");
  assert.equal(statusLabel(undefined), "");
});
