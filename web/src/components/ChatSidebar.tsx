import { useEffect, useState } from "react";
import { Icon } from "./Icon";
import type { ChatSession } from "../types";

// Left sidebar of the chat home: "New chat" and past conversations, grouped by date like
// other AI chat tools. Deleting asks once more inline (Delete? Yes / No).

interface Props {
  sessions: ChatSession[];
  activeId: string;
  loading: boolean;
  error: string | null;
  /** True while an answer is on its way: switching then would mix two conversations. */
  busy: boolean;
  onNew: () => void;
  onOpen: (id: string) => void;
  onDelete: (id: string) => void;
}

/** Server times are KST ("2026-11-28 01:30:00"). */
const parseKst = (s: string) => new Date(`${s.replace(" ", "T")}+09:00`);

export function groupOf(updated: string, now = new Date()): string {
  const d = parseKst(updated);
  if (Number.isNaN(d.getTime())) return "Older";
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const day = 24 * 60 * 60 * 1000;
  if (d.getTime() >= startOfToday) return "Today";
  if (d.getTime() >= startOfToday - day) return "Yesterday";
  if (d.getTime() >= startOfToday - 7 * day) return "Previous 7 days";
  return "Older";
}

export function ChatSidebar({ sessions, activeId, loading, error, busy, onNew, onOpen, onDelete }: Props) {
  const [confirmId, setConfirmId] = useState<string | null>(null);

  // Forget a pending "Delete?" when the list changes underneath it.
  useEffect(() => {
    if (confirmId && !sessions.some((s) => s.session_id === confirmId)) setConfirmId(null);
  }, [sessions, confirmId]);

  const groups: { name: string; items: ChatSession[] }[] = [];
  for (const s of sessions) {
    const name = groupOf(s.updated_at);
    const last = groups[groups.length - 1];
    if (last?.name === name) last.items.push(s);
    else groups.push({ name, items: [s] });
  }

  return (
    <nav className="chat-sidebar-inner" aria-label="Conversations">
      <button type="button" className="new-chat-btn" onClick={onNew} disabled={busy}>
        <Icon name="plus" size={18} />
        New chat
      </button>

      {error && <p className="sidebar-note error">{error}</p>}
      {!error && !loading && sessions.length === 0 && <p className="sidebar-note">No conversations yet.</p>}

      {groups.map((g) => (
        <section key={g.name} className="chat-group" aria-label={g.name}>
          <h2 className="chat-group-title">{g.name}</h2>
          <ul className="chat-list">
            {g.items.map((s) => {
              const title = s.title || "Untitled chat";
              const active = s.session_id === activeId;
              return (
                <li key={s.session_id} className={`chat-item ${active ? "active" : ""}`}>
                  {confirmId === s.session_id ? (
                    <div className="chat-item-confirm" role="group" aria-label={`Delete “${title}”?`}>
                      <span>Delete?</span>
                      <button
                        type="button"
                        className="mini danger-text"
                        onClick={() => {
                          setConfirmId(null);
                          onDelete(s.session_id);
                        }}
                      >
                        Delete
                      </button>
                      <button type="button" className="mini" onClick={() => setConfirmId(null)} autoFocus>
                        Cancel
                      </button>
                    </div>
                  ) : (
                    <>
                      <button
                        type="button"
                        className="chat-item-open"
                        onClick={() => onOpen(s.session_id)}
                        disabled={busy && !active}
                        aria-current={active ? "page" : undefined}
                        title={title}
                      >
                        {title}
                      </button>
                      <button
                        type="button"
                        className="chat-item-delete"
                        onClick={() => setConfirmId(s.session_id)}
                        disabled={busy}
                        aria-label={`Delete “${title}”`}
                      >
                        <Icon name="trash" size={16} />
                      </button>
                    </>
                  )}
                </li>
              );
            })}
          </ul>
        </section>
      ))}
    </nav>
  );
}
