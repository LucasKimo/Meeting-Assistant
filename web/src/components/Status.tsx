export type Tone = "info" | "ok" | "error" | "busy";

export interface StatusMsg {
  tone: Tone;
  text: string;
}

export function Status({ msg }: { msg: StatusMsg | null }) {
  if (!msg) return null;
  return (
    <p className={`status status-${msg.tone}`} role={msg.tone === "error" ? "alert" : "status"}>
      {msg.text}
    </p>
  );
}

export const ok = (text: string): StatusMsg => ({ tone: "ok", text });
export const info = (text: string): StatusMsg => ({ tone: "info", text });
export const busy = (text: string): StatusMsg => ({ tone: "busy", text });
export const fail = (text: string): StatusMsg => ({ tone: "error", text });
