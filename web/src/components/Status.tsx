export type Tone = "info" | "ok" | "error" | "busy";

export interface StatusMsg {
  tone: Tone;
  text: string;
}

export function Status({ msg }: { msg: StatusMsg | null }) {
  if (!msg) return null;
  return (
    <p className={`status status-${msg.tone}`} role={msg.tone === "error" ? "alert" : "status"}>
      {msg.tone === "error" && <AlertIcon />}
      <span>{msg.text}</span>
    </p>
  );
}

/** Red disc with a white "!" at the start of every error message. Decorative: the text says it all. */
function AlertIcon() {
  return (
    <svg className="status-icon" width="18" height="18" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <circle cx="12" cy="12" r="11" fill="currentColor" />
      <path d="M12 6.5v7" stroke="var(--surface)" strokeWidth="2.4" strokeLinecap="round" />
      <circle cx="12" cy="17.25" r="1.4" fill="var(--surface)" />
    </svg>
  );
}

export const ok = (text: string): StatusMsg => ({ tone: "ok", text });
export const info = (text: string): StatusMsg => ({ tone: "info", text });
export const busy = (text: string): StatusMsg => ({ tone: "busy", text });
export const fail = (text: string): StatusMsg => ({ tone: "error", text });
