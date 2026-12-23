import { useEffect, useState } from "react";
import { createPortal } from "react-dom";

export type Tone = "info" | "ok" | "error" | "busy";

export interface StatusMsg {
  tone: Tone;
  text: string;
  /** Show as a toast that goes away by itself (always true for "ok"). */
  toast?: boolean;
}

/** How long a success message stays before it goes away by itself. */
export const OK_HIDE_MS = 2500;
const OK_FADE_MS = 320; // matches .toast.leaving in styles.css

export function Status({ msg }: { msg: StatusMsg | null }) {
  if (!msg) return null;
  // Success messages ("Saved …", "Deleted …") show as a small toast at the top of the screen, so
  // nothing on the page moves, and go away after 3 seconds. Errors, progress and notes (such as a
  // delete confirmation) stay in place next to what they are about.
  // A note made with toastInfo() goes the same way.
  if (msg.tone === "ok" || msg.toast) return <Toast key={toastKey(msg)} msg={msg} />;
  return (
    <p className={`status status-${msg.tone}`} role={msg.tone === "error" ? "alert" : "status"}>
      {msg.tone === "error" && <AlertIcon />}
      <span>{msg.text}</span>
    </p>
  );
}

// Each ok() call makes a new object: give each one its own key so the same text shown again
// starts a fresh toast (and a fresh 3 seconds).
const keys = new WeakMap<StatusMsg, number>();
let nextKey = 1;
function toastKey(msg: StatusMsg): number {
  let k = keys.get(msg);
  if (k == null) {
    k = nextKey++;
    keys.set(msg, k);
  }
  return k;
}

/** One shared fixed box at the top centre; toasts stack inside it. */
function toastHost(): HTMLElement {
  let host = document.getElementById("toast-host");
  if (!host) {
    host = document.createElement("div");
    host.id = "toast-host";
    host.className = "toast-host";
    host.setAttribute("role", "status");
    host.setAttribute("aria-live", "polite");
    document.body.appendChild(host);
  }
  return host;
}

function Toast({ msg }: { msg: StatusMsg }) {
  const [phase, setPhase] = useState<"in" | "out" | "gone">("in");
  useEffect(() => {
    const fade = window.setTimeout(() => setPhase("out"), OK_HIDE_MS - OK_FADE_MS);
    const gone = window.setTimeout(() => setPhase("gone"), OK_HIDE_MS);
    return () => {
      window.clearTimeout(fade);
      window.clearTimeout(gone);
    };
  }, []);
  if (phase === "gone") return null;
  return createPortal(
    <div className={`toast ${phase === "out" ? "leaving" : ""}`}>
      {msg.tone === "ok" ? <CheckIcon /> : <InfoIcon />}
      <span>{msg.text}</span>
    </div>,
    toastHost(),
  );
}

function CheckIcon() {
  return (
    <svg className="toast-icon" width="16" height="16" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <circle cx="12" cy="12" r="11" fill="currentColor" />
      <path d="m7.5 12.5 3 3 6-6.5" fill="none" stroke="var(--surface)" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

/** Grey disc with an "i": a short note shown as a toast (toastInfo). */
function InfoIcon() {
  return (
    <svg className="toast-icon toast-icon-info" width="16" height="16" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <circle cx="12" cy="12" r="11" fill="currentColor" />
      <circle cx="12" cy="7.25" r="1.4" fill="var(--surface)" />
      <path d="M12 11v6.5" stroke="var(--surface)" strokeWidth="2.4" strokeLinecap="round" />
    </svg>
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
/** A note that shows as a toast and goes away by itself, like ok(). */
export const toastInfo = (text: string): StatusMsg => ({ tone: "info", text, toast: true });
export const busy = (text: string): StatusMsg => ({ tone: "busy", text });
export const fail = (text: string): StatusMsg => ({ tone: "error", text });
