import type {
  ChatMessage,
  ChatResponse,
  ChatSession,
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

// Paths are relative: the Vite dev server proxies /api and /health to the
// Backend (:8000) and /asr to the ASR service (:8001). See vite.config.ts.

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  // X-Lang: the UI is English-only, so error messages, chatbot answers and analysis
  // results come back in English (see shared/i18n.py).
  const headers = new Headers(init?.headers);
  headers.set("X-Lang", "en");
  let res: Response;
  try {
    res = await fetch(path, { ...init, headers });
  } catch (err) {
    const msg = "Could not reach the server";
    throw new ApiError(0, `${msg}: ${String(err)}`);
  }
  if (!res.ok) {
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
  updateMeeting: (id: number, fields: { title?: string; participants?: string[]; agenda?: string }) =>
    request<Meeting>(`/api/v1/meetings/${id}`, json("PATCH", fields)),
  deleteMeeting: (id: number) =>
    request<{ deleted: boolean; id: number }>(`/api/v1/meetings/${id}`, { method: "DELETE" }),

  saveTranscript: (id: number, utterances: Utterance[], source: "manual" | "asr") =>
    request<Meeting>(
      `/api/v1/meetings/${id}/transcript`,
      json("PUT", { meeting_id: id, utterances, source }),
    ),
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
  addSlackChannel: (name: string, webhookUrl: string) =>
    request<SlackChannel>("/api/v1/slack/channels", json("POST", { name, webhook_url: webhookUrl })),
  deleteSlackChannel: (id: number) =>
    request<{ deleted: boolean; id: number }>(`/api/v1/slack/channels/${id}`, { method: "DELETE" }),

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

  enrollVoice: (id: number, speaker: string, wav: Blob, filename = "voice.wav") => {
    const form = new FormData();
    form.append("speaker", speaker);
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
    return request<TranscribeResponse>("/asr/transcribe", { method: "POST", body: form });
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
    xhr.setRequestHeader("X-Lang", "en");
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
    const { job_id } = await uploadForm<{ job_id: string }>("/asr/jobs/transcribe", form, onUpload);
    return waitForJob<TranscribeResponse>(`/asr/jobs/${job_id}`, onUpdate);
  },
};

export function errorMessage(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}
