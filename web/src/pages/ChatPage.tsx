import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { api, errorMessage } from "../api";
import { ChatSidebar } from "../components/ChatSidebar";
import { Icon, type IconName } from "../components/Icon";
import { Markdown } from "../components/Markdown";
import { SlackPanel, channelLabel } from "../components/SlackPanel";
import { suggestSlash } from "../naturalCommand";
import { COMMANDS, parseSlash, type MeetingRef } from "../slackCommand";
import type { ChatMessage, ChatSession, ChatSource, SlackChannel } from "../types";

// The home page: past conversations on the left, one question box over the saved meetings.
// Empty: a centered heading, the composer and a row of suggestions.
// After the first message: the conversation, with the composer docked at the bottom.
//
// Each conversation is a backend chat session. LLM answers are stored by POST /api/v1/chat;
// messages that never reach the LLM (slash commands, /help, Slack results) are stored here
// through POST /api/v1/chat/{id}/messages, so reopening a conversation shows all of it.

interface Message {
  role: "user" | "assistant";
  content: string;
  /** Chatbot answers are Markdown; app messages (help, Slack results) are plain text. */
  markdown?: boolean;
  sources?: string;
}

const MAX_INPUT_HEIGHT = 220;

const newSessionId = () => `web-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;

const sourceLine = (sources: ChatSource[] | undefined) =>
  (sources ?? [])
    .slice(0, 3)
    .map((s) => `#${s.meeting_id} ${s.title}`)
    .join(", ") || undefined;

/** Stored message -> what the chat shows. */
const fromStored = (m: ChatMessage): Message =>
  m.role === "user"
    ? { role: "user", content: m.content }
    : m.role === "assistant"
      ? { role: "assistant", content: m.content, markdown: true, sources: sourceLine(m.sources) }
      : { role: "assistant", content: m.content };

export type ChatLink = "setup" | "transcript" | "list";

interface Props {
  /** The app's selected meeting: the default for /result and for "this meeting only". */
  meetingId: number | null;
  /** All meetings, so "/result Test to 미팅2" can find the meeting titled "Test". */
  meetings: MeetingRef[];
  onSelectMeeting: (id: number) => void;
  onNavigate: (to: ChatLink) => void;
}

export function ChatPage({ meetingId, meetings, onSelectMeeting, onNavigate }: Props) {
  const [sessionId, setSessionId] = useState(newSessionId);
  const [sessions, setSessions] = useState<ChatSession[]>([]);
  const [sessionsLoading, setSessionsLoading] = useState(true);
  const [sessionsError, setSessionsError] = useState<string | null>(null);
  const [loadingChat, setLoadingChat] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState("");
  const [scoped, setScoped] = useState(false);
  const [pending, setPending] = useState(false);
  const [optionsOpen, setOptionsOpen] = useState(false);
  const [slackSelected, setSlackSelected] = useState<SlackChannel[]>([]);
  const [slackChannels, setSlackChannels] = useState<SlackChannel[]>([]);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const endRef = useRef<HTMLDivElement>(null);
  // Stored one after another so a conversation keeps its order on the server.
  const saveQueue = useRef<Promise<unknown>>(Promise.resolve());
  // Command menu keyboard state: highlighted row, and whether Esc closed it for this "/…" text.
  const [activeCmd, setActiveCmd] = useState(0);
  const [menuClosedFor, setMenuClosedFor] = useState<string | null>(null);

  const started = messages.length > 0;

  // ── Conversations ────────────────────────────────────────────
  const loadSessions = useCallback(async () => {
    try {
      setSessions(await api.listChats());
      setSessionsError(null);
    } catch (err) {
      setSessionsError(`Could not load conversations: ${errorMessage(err)}`);
    } finally {
      setSessionsLoading(false);
    }
  }, []);

  useEffect(() => {
    loadSessions();
  }, [loadSessions]);

  // Esc closes the drawer on small screens.
  useEffect(() => {
    if (!drawerOpen) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setDrawerOpen(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [drawerOpen]);

  /** Keep a non-LLM message in this conversation's history (best effort). */
  function persist(sid: string, role: "user" | "app", content: string) {
    saveQueue.current = saveQueue.current.then(() => api.addChatMessage(sid, role, content)).catch(() => undefined);
    return saveQueue.current;
  }

  function newChat() {
    if (pending) return;
    setSessionId(newSessionId());
    setMessages([]);
    setInput("");
    setDrawerOpen(false);
    requestAnimationFrame(() => inputRef.current?.focus());
  }

  async function openChat(id: string) {
    if (pending) return;
    setDrawerOpen(false);
    if (id === sessionId && messages.length) return;
    setSessionId(id);
    setMessages([]);
    setLoadingChat(true);
    try {
      const stored = await api.getChat(id);
      setMessages(stored.map(fromStored));
    } catch (err) {
      setMessages([{ role: "assistant", content: `Could not open this conversation: ${errorMessage(err)}` }]);
    } finally {
      setLoadingChat(false);
    }
  }

  async function deleteChat(id: string) {
    try {
      await api.deleteChat(id);
      if (id === sessionId) newChat();
    } catch (err) {
      setSessionsError(`Could not delete the conversation: ${errorMessage(err)}`);
    }
    loadSessions();
  }

  // ── Chat ─────────────────────────────────────────────────────
  useEffect(() => {
    if (started) endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages, pending, started]);

  // Grow the textarea with its text, up to a limit.
  useLayoutEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, MAX_INPUT_HEIGHT)}px`;
  }, [input]);

  const push = (...m: Message[]) => setMessages((prev) => [...prev, ...m]);

  /** Show an app reply (not from the LLM) and keep it in the conversation. */
  function reply(sid: string, content: string) {
    push({ role: "assistant", content });
    persist(sid, "app", content);
  }

  const helpText = () =>
    [
      "Slack commands (type them in the chat box):",
      ...COMMANDS.map((c) => `• ${c.usage}\n   ${c.description}`),
      "",
      "e.g. /message Hello all · /message #dev Starting 10 min late · /result · /result Test to dev · /result to all",
      "Anything not starting with “/” is a chatbot question.",
    ].join("\n");

  /**
   * Send to every target channel at once and report each channel's outcome.
   * text = null sends a meeting summary; otherwise the text as written.
   */
  async function slackReply(targets: SlackChannel[], text: string | null, forMeeting: number | null): Promise<string> {
    if (text === null && forMeeting == null) {
      return "No meeting to send. Pick one below the box or write /result <meeting title>.";
    }
    if (targets.length === 0) {
      return slackChannels.length === 0
        ? "There is no Slack channel yet. Open + and register a webhook under “Manage channels”."
        : "No channel is checked. Check channels under + or add “to <channel>”.";
    }
    const results = await Promise.allSettled(
      targets.map((c) => (text === null ? api.sendSlack(forMeeting as number, c.id) : api.sendSlackText(text, c.id))),
    );
    let title = "Meeting";
    const sent: string[] = [];
    const failed: string[] = [];
    results.forEach((r, i) => {
      const label = channelLabel(targets[i]);
      if (r.status === "fulfilled") {
        if ("title" in r.value && r.value.title) title = r.value.title;
        sent.push(label);
      } else {
        failed.push(`${label}: ${errorMessage(r.reason)}`);
      }
    });
    const lines: string[] = [];
    if (sent.length > 0) {
      const where = sent.join(", ");
      lines.push(text === null ? `Sent the “${title}” summary to ${where}.` : `Sent a message to ${where}:\n“${text}”`);
    }
    if (failed.length > 0) lines.push(`Failed\n${failed.map((f) => `• ${f}`).join("\n")}`);
    return lines.join("\n\n");
  }

  async function sendSelectedMeeting() {
    const sid = sessionId;
    setPending(true);
    push({ role: "user", content: "/result" });
    persist(sid, "user", "/result");
    reply(sid, await slackReply(slackSelected, null, meetingId));
    setPending(false);
    loadSessions();
  }

  /** Run a slash command and post the reply. Returns false if the text was not a slash command. */
  async function runSlash(sid: string, text: string): Promise<boolean> {
    const command = parseSlash(text, slackChannels, meetings);
    if (command === null) return false;
    if (command.kind === "help") reply(sid, helpText());
    else if (command.kind === "error") reply(sid, command.message);
    else if (command.kind === "message") {
      reply(sid, await slackReply(command.channels ?? slackSelected, command.text, null));
    } else {
      reply(sid, await slackReply(command.channels ?? slackSelected, null, command.meetingId ?? meetingId));
    }
    return true;
  }

  async function send(text: string) {
    const question = text.trim();
    if (!question || pending) return;
    const sid = sessionId;
    setInput("");
    push({ role: "user", content: question });
    setPending(true);
    try {
      // Slash commands, and plain sentences that ask to post to Slack, run right away
      // (no LLM); both the request and the result are kept in this conversation.
      const command = question.startsWith("/") ? question : suggestSlash(question, slackChannels, meetings);
      if (command) {
        persist(sid, "user", question);
        await runSlash(sid, command);
        return;
      }
      if (scoped && meetingId == null) {
        persist(sid, "user", question);
        reply(sid, "Pick a meeting below the box to search only that meeting.");
        return;
      }
      // The backend stores both the question and the answer for this session.
      const res = await api.chat(question, sid, scoped ? meetingId ?? undefined : undefined);
      push({ role: "assistant", content: res.answer || "(empty answer)", markdown: true, sources: sourceLine(res.sources) });
    } catch (err) {
      reply(sid, `Chatbot failed: ${errorMessage(err)}`);
    } finally {
      setPending(false);
      inputRef.current?.focus();
      await saveQueue.current;
      loadSessions();
    }
  }

  // Command suggestions while the input is just "/" or "/res…" (no space yet).
  const typed = input.trimStart();
  const commandList =
    typed.startsWith("/") && !/\s/.test(typed) && menuClosedFor !== typed
      ? COMMANDS.filter((c) => c.name.startsWith(typed.toLowerCase()) || typed === "/")
      : [];
  const active = commandList.length ? Math.min(activeCmd, commandList.length - 1) : -1;

  function pickCommand(name: string) {
    setInput(`${name} `);
    setActiveCmd(0);
    inputRef.current?.focus();
  }

  /** Enter sends (Shift+Enter = new line). With the command menu open: ↑/↓ move, Enter/Tab pick, Esc closes. */
  function onKeyDown(e: React.KeyboardEvent<HTMLTextAreaElement>) {
    if (e.nativeEvent.isComposing) return;
    if (commandList.length) {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        return setActiveCmd((active + 1) % commandList.length);
      }
      if (e.key === "ArrowUp") {
        e.preventDefault();
        return setActiveCmd((active - 1 + commandList.length) % commandList.length);
      }
      if (e.key === "Enter" || e.key === "Tab") {
        e.preventDefault(); // pick the command instead of sending "/res"
        return pickCommand(commandList[active].name);
      }
      if (e.key === "Escape") {
        e.preventDefault();
        return setMenuClosedFor(typed);
      }
    }
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      send(input);
    }
  }

  const scopeValue = scoped && meetingId != null ? String(meetingId) : "all";

  const suggestions: { icon: IconName; label: string; run: () => void }[] = [
    { icon: "sparkle", label: "Summarize the latest meeting", run: () => send("Summarize the most recent meeting") },
    { icon: "check", label: "Open action items", run: () => send("List the open action items by owner") },
    { icon: "send", label: "Post to Slack", run: () => pickCommand("/result") },
    { icon: "mic", label: "Live meeting", run: () => onNavigate("setup") },
    { icon: "upload", label: "Upload a recording", run: () => onNavigate("transcript") },
  ];

  const composer = (
    <div className={`composer ${started ? "docked" : ""}`}>
      <form
        className="composer-box"
        onSubmit={(e) => {
          e.preventDefault();
          send(input);
        }}
      >
        <label htmlFor="chat-input" className="visually-hidden">
          Question or command
        </label>
        <textarea
          id="chat-input"
          ref={inputRef}
          rows={started ? 1 : 3}
          value={input}
          onChange={(e) => {
            setInput(e.target.value);
            setActiveCmd(0);
            setMenuClosedFor(null);
          }}
          onKeyDown={onKeyDown}
          role="combobox"
          aria-expanded={commandList.length > 0}
          aria-controls="command-menu"
          aria-autocomplete="list"
          aria-activedescendant={active >= 0 ? `cmd-${commandList[active].name.slice(1)}` : undefined}
          placeholder="Ask about your meetings, or type / for commands"
        />
        {commandList.length > 0 && (
          <ul className="command-menu" id="command-menu" role="listbox" aria-label="Commands">
            {commandList.map((c, i) => (
              <li
                key={c.name}
                id={`cmd-${c.name.slice(1)}`}
                role="option"
                aria-selected={i === active}
                className={i === active ? "active" : ""}
                onMouseEnter={() => setActiveCmd(i)}
                onMouseDown={(e) => e.preventDefault() /* keep focus in the input */}
                onClick={() => pickCommand(c.name)}
              >
                <code>{c.usage}</code>
                <span className="muted">{c.description}</span>
              </li>
            ))}
            <li className="command-hint muted" aria-hidden>
              ↑↓ move · Enter/Tab pick · Esc close
            </li>
          </ul>
        )}
        <div className="composer-bar">
          <div className="composer-tools">
            <button
              type="button"
              className="icon-btn"
              aria-label="Slack channels"
              aria-expanded={optionsOpen}
              aria-controls="composer-options"
              onClick={() => setOptionsOpen((o) => !o)}
            >
              <Icon name="plus" size={20} />
            </button>
            <label className="scope">
              <span className="visually-hidden">Search in</span>
              <select
                value={scopeValue}
                onChange={(e) => {
                  if (e.target.value === "all") return setScoped(false);
                  setScoped(true);
                  onSelectMeeting(Number(e.target.value));
                }}
              >
                <option value="all">All meetings</option>
                {meetings.map((m) => (
                  <option key={m.id} value={m.id}>
                    #{m.id} · {m.title}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <button type="submit" className="send-btn" disabled={pending || !input.trim()} aria-label="Send">
            <Icon name="arrowUp" size={20} />
          </button>
        </div>
      </form>
      {/* Kept mounted while closed: it loads the channel list that slash commands use. */}
      <div id="composer-options" className="composer-options" hidden={!optionsOpen}>
        <SlackPanel
          selected={slackSelected}
          onSelect={setSlackSelected}
          onChannels={setSlackChannels}
          onSend={sendSelectedMeeting}
          sending={pending}
        />
      </div>
    </div>
  );

  return (
    <div className={`chat-layout ${drawerOpen ? "drawer-open" : ""}`}>
      <aside id="chat-sidebar" className="chat-sidebar">
        <ChatSidebar
          sessions={sessions}
          activeId={sessionId}
          loading={sessionsLoading}
          error={sessionsError}
          busy={pending}
          onNew={newChat}
          onOpen={openChat}
          onDelete={deleteChat}
        />
      </aside>
      {drawerOpen && (
        <button type="button" className="chat-scrim" aria-label="Close conversations" onClick={() => setDrawerOpen(false)} />
      )}

      <div className={`chat-home ${started || loadingChat ? "started" : "empty"}`}>
        <div className="chat-mobile-bar">
          <button
            type="button"
            className="secondary"
            aria-expanded={drawerOpen}
            aria-controls="chat-sidebar"
            onClick={() => setDrawerOpen(true)}
          >
            <Icon name="list" size={18} />
            Chats
          </button>
          <button type="button" className="ghost" onClick={newChat} disabled={pending}>
            <Icon name="plus" size={18} />
            New chat
          </button>
        </div>

        {!started && !loadingChat ? (
          <div className="chat-intro">
            <h1 id="title-home" className="chat-title" tabIndex={-1}>
              What should we recall?
            </h1>
            {composer}
            <ul className="suggestions" aria-label="Suggestions">
              {suggestions.map((s) => (
                <li key={s.label}>
                  <button type="button" className="suggestion" onClick={s.run} disabled={pending}>
                    <Icon name={s.icon} size={18} />
                    {s.label}
                  </button>
                </li>
              ))}
            </ul>
          </div>
        ) : (
          <>
            <h1 id="title-home" className="visually-hidden" tabIndex={-1}>
              Meeting chat
            </h1>
            <ol className="thread" aria-live="polite" aria-busy={loadingChat}>
              {loadingChat && (
                <li className="msg assistant thinking">
                  <span className="dots" aria-hidden>
                    <i />
                    <i />
                    <i />
                  </span>
                  <span className="visually-hidden">Loading the conversation…</span>
                </li>
              )}
              {messages.map((m, i) => (
                <li key={i} className={`msg ${m.role}`}>
                  {m.markdown ? <Markdown text={m.content} /> : <p className="prewrap">{m.content}</p>}
                  {m.sources && <p className="sources">Sources: {m.sources}</p>}
                </li>
              ))}
              {pending && (
                <li className="msg assistant thinking">
                  <span className="dots" aria-hidden>
                    <i />
                    <i />
                    <i />
                  </span>
                  <span className="visually-hidden">Working…</span>
                </li>
              )}
            </ol>
            <div className="composer-dock">{composer}</div>
            {/* Scroll target after the docked composer: scrolling here puts the newest message
                just above the composer instead of underneath it. */}
            <div ref={endRef} />
          </>
        )}
      </div>
    </div>
  );
}
