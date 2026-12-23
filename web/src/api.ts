import { getLang } from "./prefs";
import type {
  AuthUser,
  CaptureDevices,
  CaptureFinish,
  CaptureSaved,
  CaptureStatus,
  ChatMessage,
  ChatResponse,
  ChatSession,
  EmailRecipient,
  EmailRecipientList,
  LiveResult,
  Meeting,
  PartialResult,
  SlackChannel,
  SlackChannelList,
  Series,
  SeriesDetail,
  SessionChanges,
  SpeakerProfile,
  TranscribeResponse,
  Utterance,
  VoiceRegistration,
} from "./types";

// Paths are relative: the Vite dev server proxies /api and /health to the Backend (:8000).
// The ASR service (:8001) is reached through the backend at /api/v1/asr/* (login checked there).
//
// Login (backend/app/auth.py): the session is an HttpOnly cookie the browser sends by itself.
// Every request also carries X-Requested-With (the backend refuses changes without it: CSRF).
// A 401 on any call other than the login itself tells the AuthGate (auth.tsx) to show the login page.

const CSRF = { "X-Requested-With": "meetcap" };
const AUTH_EVENT = "auth-required";

/** Subscribe to "the session is gone"; returns the unsubscribe function. */
export function onAuthRequired(fn: () => void): () => void {
  window.addEventListener(AUTH_EVENT, fn);
  return () => window.removeEventListener(AUTH_EVENT, fn);
}

function authLost(path: string) {
  if (!path.startsWith("/api/v1/auth/")) window.dispatchEvent(new Event(AUTH_EVENT));
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  // X-Lang: the output language from Settings ▸ Language (English by default). Error messages,
  // chatbot answers and analysis results come back in it (see shared/i18n.py). Menus stay English.
  const headers = new Headers(init?.headers);
  headers.set("X-Lang", getLang());
  headers.set("X-Requested-With", CSRF["X-Requested-With"]);
  let res: Response;
  try {
    res = await fetch(path, { ...init, headers, credentials: "same-origin" });
  } catch (err) {
    const msg = "Could not reach the server";
    throw new ApiError(0, `${msg}: ${String(err)}`);
  }
  if (!res.ok) {
    if (res.status === 401) authLost(path);
    const raw = await res.text().catch(() => "");
    let detail = raw || res.statusText;
    try {
      const body = JSON.parse(raw);
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail ?? body);
    } catch {
      // not JSON; keep raw text
    }
    throw new ApiError(res.status, detail.slice(0, 500));
  }
  return res.json() as Promise<T>;
}

const json = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export const api = {
  // ── Login (backend/app/auth.py) ──
  me: () => request<{ user: AuthUser; auth: boolean }>("/api/v1/auth/me"),
  login: (username: string, password: string) =>
    request<{ user: AuthUser }>("/api/v1/auth/login", json("POST", { username, password })),
  logout: () => request<{ ok: boolean }>("/api/v1/auth/logout", { method: "POST" }),
  signupInfo: () => request<{ enabled: boolean; code_required: boolean }>("/api/v1/auth/signup"),
  // Sign-up sends a 6-digit code to the email; the account is created only by verifySignup.
  signup: (username: string, email: string, password: string, code: string) =>
    request<{ pending: true; email: string }>("/api/v1/auth/signup", json("POST", { username, email, password, code })),
  verifySignup: (email: string, code: string) =>
    request<{ user: AuthUser }>("/api/v1/auth/signup/verify", json("POST", { email, code })),
  resendSignup: (email: string) => request<{ ok: boolean }>("/api/v1/auth/signup/resend", json("POST", { email })),
  updateMe: (displayName: string) =>
    request<{ user: AuthUser }>("/api/v1/auth/me", json("PATCH", { display_name: displayName })),
  changePassword: (current: string, next: string) =>
    request<{ ok: boolean }>("/api/v1/auth/password", json("POST", { current, new: next })),

  listMeetings: () => request<Meeting[]>("/api/v1/meetings"),
  getMeeting: (id: number) => request<Meeting>(`/api/v1/meetings/${id}`),
  createMeeting: (
    title: string,
    participants: string[],
    agenda: string,
    speakerIds: number[] = [],
    seriesId: number | null = null,
  ) =>
    request<Meeting>(
      "/api/v1/meetings",
      json("POST", { title, participants, agenda, speaker_ids: speakerIds, series_id: seriesId }),
    ),
  taskChanges: (id: number) => request<SessionChanges>(`/api/v1/meetings/${id}/task-changes`),

  listSeries: () => request<Series[]>("/api/v1/series"),
  createSeries: (name: string, description: string) =>
    request<Series>("/api/v1/series", json("POST", { name, description })),
  getSeries: (id: number) => request<SeriesDetail>(`/api/v1/series/${id}`),
  updateMeeting: (
    id: number,
    fields: {
      title?: string;
      participants?: string[];
      agenda?: string;
      // Summary ▸ Edit
      headline?: string;
      summary?: string;
      decisions?: string[];
      action_items?: { assignee: string; task: string; due: string | null; status: string | null }[];
    },
  ) =>
    request<Meeting>(`/api/v1/meetings/${id}`, json("PATCH", fields)),
  deleteMeeting: (id: number) =>
    request<{ deleted: boolean; id: number }>(`/api/v1/meetings/${id}`, { method: "DELETE" }),

  saveTranscript: (id: number, utterances: Utterance[], source: "manual" | "asr") =>
    request<Meeting>(
      `/api/v1/meetings/${id}/transcript`,
      json("PUT", { meeting_id: id, utterances, source }),
    ),
  /** Rename transcript speakers (e.g. "Speaker 1" → a real name); summary, actions and tasks follow. */
  renameSpeakers: (id: number, renames: Record<string, string>) =>
    request<Meeting>(`/api/v1/meetings/${id}/speakers/rename`, json("POST", { renames })),
  makeHeadline: (id: number) => request<Meeting>(`/api/v1/meetings/${id}/headline`, { method: "POST" }),
  analyze: (id: number) =>
    request<Meeting>("/api/v1/meetings/analyze", json("POST", { meeting_id: id })),
  finish: (id: number) => request<Meeting>(`/api/v1/meetings/${id}/finish`, { method: "POST" }),
  sendSlack: (id: number, channelId: number | null) =>
    request<{ title?: string; channel?: string }>(
      `/api/v1/meetings/${id}/slack`,
      json("POST", { channel_id: channelId }),
    ),
  sendSlackText: (text: string, channelId: number | null) =>
    request<{ channel?: string; text: string }>(
      "/api/v1/slack/message",
      json("POST", { text, channel_id: channelId }),
    ),
  listSlackChannels: () => request<SlackChannelList>("/api/v1/slack/channels"),
  addSlackChannel: (name: string, webhookUrl: string, description = "") =>
    request<SlackChannel>(
      "/api/v1/slack/channels",
      json("POST", { name, description, webhook_url: webhookUrl }),
    ),
  updateSlackChannel: (id: number, name: string, description: string) =>
    request<SlackChannel>(`/api/v1/slack/channels/${id}`, json("PUT", { name, description })),
  deleteSlackChannel: (id: number) =>
    request<{ deleted: boolean; id: number }>(`/api/v1/slack/channels/${id}`, { method: "DELETE" }),

  // ── Meeting email (backend/app/email_export.py) ──
  sendMeetingEmail: (id: number, recipientIds: number[], addresses: string[]) =>
    request<{ ok: boolean; title: string; to: string[] }>(
      `/api/v1/meetings/${id}/email`,
      json("POST", { recipient_ids: recipientIds, addresses }),
    ),
  listEmailRecipients: () => request<EmailRecipientList>("/api/v1/email/recipients"),
  addEmailRecipient: (name: string, address: string) =>
    request<EmailRecipient>("/api/v1/email/recipients", json("POST", { name, address })),
  updateEmailRecipient: (id: number, name: string, address: string) =>
    request<EmailRecipient>(`/api/v1/email/recipients/${id}`, json("PUT", { name, address })),
  deleteEmailRecipient: (id: number) =>
    request<{ deleted: boolean; id: number }>(`/api/v1/email/recipients/${id}`, { method: "DELETE" }),

  voices: (id: number) => request<VoiceRegistration>(`/api/v1/meetings/${id}/voices`),
  listSpeakers: () => request<SpeakerProfile[]>("/api/v1/speakers"),
  speakerPrompt: () => request<{ prompt: string }>("/api/v1/speakers/prompt"),
  createSpeaker: (name: string, speakerKey: string, audio: Blob, filename = "voice.wav") => {
    const form = new FormData();
    form.append("name", name);
    form.append("speaker_key", speakerKey);
    form.append("file", audio, filename);
    return request<SpeakerProfile>("/api/v1/speakers", { method: "POST", body: form });
  },
  deleteSpeaker: (id: number) =>
    request<{ deleted: boolean; id: number }>(`/api/v1/speakers/${id}`, { method: "DELETE" }),

  /** add: a name that is not a participant yet becomes one (someone joining a meeting already made). */
  enrollVoice: (id: number, speaker: string, wav: Blob, filename = "voice.wav", add = false) => {
    const form = new FormData();
    form.append("speaker", speaker);
    if (add) form.append("add", "true");
    form.append("file", wav, filename);
    return request<VoiceRegistration>(`/api/v1/meetings/${id}/voices`, {
      method: "POST",
      body: form,
    });
  },
  liveUtterance: (id: number, wav: Blob) => {
    const form = new FormData();
    form.append("file", wav, "utterance.wav");
    return request<LiveResult>(`/api/v1/meetings/${id}/live`, { method: "POST", body: form });
  },
  livePartial: (id: number, wav: Blob) => {
    const form = new FormData();
    form.append("file", wav, "partial.wav");
    return request<PartialResult>(`/api/v1/meetings/${id}/live/partial`, { method: "POST", body: form });
  },

  chat: (question: string, sessionId: string, meetingId?: number) =>
    request<ChatResponse>(
      "/api/v1/chat",
      json("POST", { question, session_id: sessionId, meeting_id: meetingId ?? null }),
    ),
  /** Conversations for the sidebar, newest first. */
  listChats: () => request<ChatSession[]>("/api/v1/chat/sessions"),
  getChat: (sessionId: string) => request<ChatMessage[]>(`/api/v1/chat/${encodeURIComponent(sessionId)}?limit=1000`),
  /** Keep a message that did not go through the LLM (slash commands, /help, Slack results). */
  addChatMessage: (sessionId: string, role: "user" | "app", content: string) =>
    request<ChatMessage>(`/api/v1/chat/${encodeURIComponent(sessionId)}/messages`, json("POST", { role, content })),
  deleteChat: (sessionId: string) =>
    request<{ deleted: number; session_id: string }>(`/api/v1/chat/${encodeURIComponent(sessionId)}`, {
      method: "DELETE",
    }),

  transcribe: (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return request<TranscribeResponse>("/api/v1/asr/transcribe", { method: "POST", body: form });
  },
};

// ───────────── Background jobs with progress ─────────────

export interface JobState<T> {
  id: string;
  kind: string;
  status: "running" | "done" | "error";
  progress: number; // 0..100
  message: string;
  active: boolean;
  result: T | null;
  error: string | null;
  elapsed_sec: number;
}

export type OnJob = (state: JobState<unknown>) => void;

/** Poll a job every 500 ms until it finishes; returns its result or throws its error. */
export async function waitForJob<T>(url: string, onUpdate?: OnJob): Promise<T> {
  for (;;) {
    const state = await request<JobState<T>>(url);
    onUpdate?.(state as JobState<unknown>);
    if (state.status === "done") return state.result as T;
    if (state.status === "error") throw new ApiError(500, state.error || "job failed");
    await new Promise((r) => setTimeout(r, 500));
  }
}

/** Upload with real byte progress (fetch cannot report upload progress, XHR can). */
function uploadForm<T>(url: string, form: FormData, onUpload?: (fraction: number) => void): Promise<T> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", url);
    xhr.setRequestHeader("X-Lang", getLang());
    xhr.setRequestHeader("X-Requested-With", CSRF["X-Requested-With"]);
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onUpload?.(e.loaded / e.total);
    };
    xhr.onload = () => {
      let body: unknown = null;
      try {
        body = JSON.parse(xhr.responseText);
      } catch {
        // not JSON
      }
      if (xhr.status >= 200 && xhr.status < 300) return resolve(body as T);
      if (xhr.status === 401) authLost(url);
      const detail = (body as { detail?: unknown } | null)?.detail;
      reject(new ApiError(xhr.status, typeof detail === "string" ? detail : xhr.responseText.slice(0, 500)));
    };
    xhr.onerror = () =>
      reject(new ApiError(0, "Could not reach the server"));
    xhr.send(form);
  });
}

export const jobs = {
  /** LangGraph analysis of a saved transcript (tab 3). */
  analyze: async (meetingId: number, onUpdate?: OnJob) => {
    const { job_id } = await request<{ job_id: string }>(
      "/api/v1/jobs/analyze",
      json("POST", { meeting_id: meetingId }),
    );
    return waitForJob<Meeting>(`/api/v1/jobs/${job_id}`, onUpdate);
  },
  /** End of a live meeting: Qwen3 final transcript, then analysis. */
  finish: async (meetingId: number, onUpdate?: OnJob) => {
    const { job_id } = await request<{ job_id: string }>(`/api/v1/jobs/finish/${meetingId}`, { method: "POST" });
    return waitForJob<Meeting>(`/api/v1/jobs/${job_id}`, onUpdate);
  },
  /** Upload a recording (byte progress), then diarize + transcribe on the ASR service. */
  transcribe: async (file: File, onUpload?: (fraction: number) => void, onUpdate?: OnJob) => {
    const form = new FormData();
    form.append("file", file);
    const { job_id } = await uploadForm<{ job_id: string }>("/api/v1/asr/jobs/transcribe", form, onUpload);
    return waitForJob<TranscribeResponse>(`/api/v1/asr/jobs/${job_id}`, onUpdate);
  },
};

// Device audio recording. The backend only takes these from apps on this PC; the custom header
// (plus the Origin/Host checks on the server) keeps other websites from starting a recording.
const CAPTURE = { "X-Meeting-Capture": "1" };
const captureJson = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json", ...CAPTURE },
  body: JSON.stringify(body),
});

export const capture = {
  devices: () => request<CaptureDevices>("/api/v1/capture/devices", { headers: CAPTURE }),
  active: () => request<{ active: boolean; meeting_id: number | null }>("/api/v1/capture/active", { headers: CAPTURE }),
  start: (meetingId: number, deviceIndex: number | null, micIndex: number | null = null) =>
    request<CaptureStatus>(
      `/api/v1/capture/${meetingId}/start`,
      captureJson("POST", { device_index: deviceIndex, mic_index: micIndex }),
    ),
  status: (meetingId: number, sinceSeq?: number) =>
    request<CaptureStatus>(
      `/api/v1/capture/${meetingId}/status${sinceSeq != null ? `?since_seq=${sinceSeq}` : ""}`,
      { headers: CAPTURE },
    ),
  stop: (meetingId: number) => request<CaptureSaved>(`/api/v1/capture/${meetingId}/stop`, captureJson("POST", {})),
  /** Stop (if needed), check the save, then start the meeting-end job once; repeat calls get the same job. */
  finish: async (meetingId: number, retry: boolean, onUpdate?: OnJob) => {
    const res = await request<CaptureFinish>(`/api/v1/capture/${meetingId}/finish`, captureJson("POST", { retry }));
    if (!res.job_id) return { saved: res.saved, meeting: await api.getMeeting(meetingId), alreadyFinished: true };
    const meeting = await waitForJob<Meeting>(`/api/v1/jobs/${res.job_id}`, onUpdate);
    return { saved: res.saved, meeting, alreadyFinished: false };
  },
};

export function errorMessage(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}
