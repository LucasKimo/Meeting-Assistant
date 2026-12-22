import { useState } from "react";
import { api, errorMessage } from "../api";
import { Icon } from "./Icon";
import { Status, busy, fail, type StatusMsg } from "./Status";
import type { ActionItem, Meeting } from "../types";

/** Summary ▸ Edit: the meeting title, participants, agenda, the one-line summary, the summary, decisions and action items, all at once.
 *  Save writes them to the meeting (what Slack and Email send from then on); Cancel drops the draft.
 *  Empty decision or action-item rows are dropped on save. */
export function SummaryEditor({
  meeting,
  onSaved,
  onCancel,
}: {
  meeting: Meeting;
  onSaved: (m: Meeting) => void;
  onCancel: () => void;
}) {
  const [title, setTitle] = useState(meeting.title);
  const [titleMissing, setTitleMissing] = useState(false);
  // Comma-separated, like Create Meeting. Changing them does not change enrolled voices.
  const [participants, setParticipants] = useState((meeting.participants ?? []).join(", "));
  const [agenda, setAgenda] = useState(meeting.agenda ?? "");
  const [headline, setHeadline] = useState(meeting.headline ?? "");
  const [summary, setSummary] = useState(meeting.summary ?? "");
  const [decisions, setDecisions] = useState<string[]>(meeting.decisions?.length ? [...meeting.decisions] : [""]);
  const [actions, setActions] = useState<ActionItem[]>(
    meeting.action_items?.length ? meeting.action_items.map((a) => ({ ...a })) : [{ assignee: "", task: "" }],
  );
  const [status, setStatus] = useState<StatusMsg | null>(null);
  const saving = status?.tone === "busy";

  const setDecision = (i: number, v: string) => setDecisions((d) => d.map((x, j) => (j === i ? v : x)));
  const setAction = (i: number, field: keyof ActionItem, v: string) =>
    setActions((list) => list.map((a, j) => (j === i ? { ...a, [field]: v } : a)));

  async function save() {
    if (!title.trim()) {
      setTitleMissing(true);
      return setStatus(fail("Enter a title."));
    }
    setTitleMissing(false);
    setStatus(busy("Saving…"));
    try {
      const saved = await api.updateMeeting(meeting.id, {
        title,
        participants: participants
          .split(",")
          .map((p) => p.trim())
          .filter(Boolean),
        agenda,
        headline,
        summary,
        decisions: decisions.filter((d) => d.trim()),
        action_items: actions
          .filter((a) => (a.task ?? "").trim())
          .map((a) => ({ assignee: a.assignee ?? "", task: a.task ?? "", due: a.due ?? null, status: a.status ?? null })),
      });
      onSaved(saved);
    } catch (err) {
      setStatus(fail(`Could not save the summary: ${errorMessage(err)}`));
    }
  }

  return (
    <div
      className="summary-editor stack"
      onKeyDown={(e) => {
        if (e.key === "Escape" && !saving) onCancel();
      }}
    >
      <label>
        {"Title"}
        <input
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          maxLength={200}
          autoFocus
          aria-invalid={titleMissing && !title.trim() ? true : undefined}
        />
      </label>
      <label>
        {"Participants (comma-separated)"}
        <input
          value={participants}
          onChange={(e) => setParticipants(e.target.value)}
          placeholder={"e.g. Alex, Jordan, Sam"}
        />
      </label>
      <label>
        {"Agenda"}
        <input
          value={agenda}
          onChange={(e) => setAgenda(e.target.value)}
          maxLength={1000}
          placeholder={"e.g. Share sprint goals and fix the schedule"}
        />
      </label>
      <label>
        {"One-line summary"}
        <input
          value={headline}
          onChange={(e) => setHeadline(e.target.value)}
          maxLength={300}
          placeholder={"e.g. Budget trimmed for Q3"}
        />
      </label>
      <label>
        {"Summary"}
        <textarea value={summary} onChange={(e) => setSummary(e.target.value)} rows={8} maxLength={20000} />
      </label>

      <fieldset className="summary-editor-list">
        <legend>{"Decisions"}</legend>
        {decisions.map((d, i) => (
          <div key={i} className="summary-editor-row">
            <input
              value={d}
              onChange={(e) => setDecision(i, e.target.value)}
              aria-label={`Decision ${i + 1}`}
              placeholder={"e.g. Cut travel by 10%"}
            />
            <button
              type="button"
              className="ghost icon-only"
              onClick={() => setDecisions((list) => (list.length > 1 ? list.filter((_, j) => j !== i) : [""]))}
              aria-label={`Remove decision ${i + 1}`}
              title="Remove"
            >
              <Icon name="x" />
            </button>
          </div>
        ))}
        <div>
          <button type="button" className="secondary" onClick={() => setDecisions((list) => [...list, ""])}>
            <Icon name="plus" /> {"Add decision"}
          </button>
        </div>
      </fieldset>

      <fieldset className="summary-editor-list">
        <legend>{"Action Items"}</legend>
        {actions.map((a, i) => (
          <div key={i} className="summary-editor-row action-row">
            <input
              value={a.assignee ?? ""}
              onChange={(e) => setAction(i, "assignee", e.target.value)}
              aria-label={`Action item ${i + 1}: who`}
              placeholder={"Who"}
              maxLength={100}
              className="action-who"
            />
            <input
              value={a.task ?? ""}
              onChange={(e) => setAction(i, "task", e.target.value)}
              aria-label={`Action item ${i + 1}: task`}
              placeholder={"Task"}
              maxLength={1000}
              className="action-task"
            />
            <input
              value={a.due ?? ""}
              onChange={(e) => setAction(i, "due", e.target.value)}
              aria-label={`Action item ${i + 1}: due`}
              placeholder={"Due (optional)"}
              maxLength={50}
              className="action-due"
            />
            <button
              type="button"
              className="ghost icon-only"
              onClick={() =>
                setActions((list) => (list.length > 1 ? list.filter((_, j) => j !== i) : [{ assignee: "", task: "" }]))
              }
              aria-label={`Remove action item ${i + 1}`}
              title="Remove"
            >
              <Icon name="x" />
            </button>
          </div>
        ))}
        <div>
          <button
            type="button"
            className="secondary"
            onClick={() => setActions((list) => [...list, { assignee: "", task: "" }])}
          >
            <Icon name="plus" /> {"Add action item"}
          </button>
        </div>
      </fieldset>

      <div className="row">
        <button onClick={save} disabled={saving}>
          <Icon name="check" /> {"Save"}
        </button>
        <button className="ghost" onClick={onCancel} disabled={saving}>
          {"Cancel"}
        </button>
      </div>
      <Status msg={status} />
    </div>
  );
}
