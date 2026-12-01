import { useEffect, useMemo, useState } from "react";
import { api, errorMessage } from "../api";
import { Icon } from "./Icon";
import { Status, busy, fail, ok, type StatusMsg } from "./Status";
import type { Meeting } from "../types";

interface Props {
  meeting: Meeting;
  onRenamed: (m: Meeting) => void;
}

interface SpeakerRow {
  label: string;
  count: number;
  sample: string;
}

/** Placeholder labels the app gave (Speaker 1 / 화자 1 / Unknown) — everything else is a real name. */
const AUTO_LABEL = /^(?:Speaker|화자) \d+$/;
const UNKNOWN = new Set(["Unknown", "미확인"]);
const hasName = (label: string) => !AUTO_LABEL.test(label) && !UNKNOWN.has(label);

/**
 * Rename the speakers found in a meeting's transcript (e.g. "Speaker 1" → a real name).
 * The backend also rewrites the summary, decisions, action items and tracked tasks, so a
 * Slack post sent afterwards uses the real names. Two speakers given the same name are merged.
 */
export function SpeakerNames({ meeting, onRenamed }: Props) {
  const rows = useMemo<SpeakerRow[]>(() => {
    const byLabel = new Map<string, SpeakerRow>();
    for (const u of meeting.transcript ?? []) {
      if (!u.speaker) continue;
      const row = byLabel.get(u.speaker);
      if (row) row.count += 1;
      else byLabel.set(u.speaker, { label: u.speaker, count: 1, sample: u.text });
    }
    return [...byLabel.values()];
  }, [meeting.transcript]);
  const [names, setNames] = useState<Record<string, string>>({});
  // Named speakers show "Edit name" until clicked; then they get a box like the others.
  const [editing, setEditing] = useState<Set<string>>(new Set());
  const [status, setStatus] = useState<StatusMsg | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    setNames({});
    setEditing(new Set());
    setStatus(null);
  }, [meeting.id]);

  function startEdit(label: string) {
    setEditing((cur) => new Set(cur).add(label));
    setNames((cur) => ({ ...cur, [label]: label }));
  }

  function cancelEdit(label: string) {
    setEditing((cur) => {
      const next = new Set(cur);
      next.delete(label);
      return next;
    });
    setNames(({ [label]: _drop, ...rest }) => rest);
  }

  if (rows.length === 0) return null;

  const renames = Object.fromEntries(
    Object.entries(names)
      .map(([label, name]) => [label, name.trim()] as const)
      .filter(([label, name]) => name && name !== label),
  );
  const pending = Object.keys(renames).length;

  async function save() {
    setSaving(true);
    setStatus(busy("Saving names…"));
    try {
      const updated = await api.renameSpeakers(meeting.id, renames);
      setNames({});
      setEditing(new Set());
      setStatus(ok(`Renamed ${pending} speaker${pending === 1 ? "" : "s"}. Slack posts now use these names.`));
      onRenamed(updated);
    } catch (err) {
      setStatus(fail(`Could not rename: ${errorMessage(err)}`));
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="speaker-names">
      <h4>{"Speaker Names"}</h4>
      <p className="muted small">
        {"Give each speaker a real name. The transcript, summary, decisions and action items are updated. Use the same name twice to merge two speakers."}
      </p>
      <ul>
        {rows.map((r) => (
          <li key={r.label}>
            <span className="speaker-label">
              <strong>{r.label}</strong>
              <span className="muted small">{` · ${r.count} line${r.count === 1 ? "" : "s"}`}</span>
            </span>
            <q className="muted small">{r.sample}</q>
            {hasName(r.label) && !editing.has(r.label) ? (
              <span className="speaker-edit">
                <button type="button" className="ghost" onClick={() => startEdit(r.label)}>
                  <Icon name="edit" size={16} />
                  {"Edit name"}
                </button>
              </span>
            ) : (
              <span className="speaker-edit">
                <input
                  type="text"
                  maxLength={50}
                  placeholder={"New name"}
                  aria-label={`New name for ${r.label}`}
                  value={names[r.label] ?? ""}
                  autoFocus={editing.has(r.label)}
                  onFocus={(e) => editing.has(r.label) && e.target.select()}
                  onChange={(e) => setNames((cur) => ({ ...cur, [r.label]: e.target.value }))}
                />
                {editing.has(r.label) && (
                  <button
                    type="button"
                    className="ghost icon-only"
                    onClick={() => cancelEdit(r.label)}
                    aria-label={`Cancel editing ${r.label}`}
                    title="Cancel"
                  >
                    {"Cancel"}
                  </button>
                )}
              </span>
            )}
          </li>
        ))}
      </ul>
      <div className="row">
        <button onClick={save} disabled={saving || pending === 0}>
          {"Save names"}
        </button>
      </div>
      <Status msg={status} />
    </section>
  );
}
