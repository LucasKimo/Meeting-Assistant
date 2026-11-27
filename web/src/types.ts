// Mirrors shared/schemas.py and the dicts returned by backend/app/main.py.

export interface Utterance {
  seq: number;
  speaker: string;
  text: string;
  timestamp?: string | null;
  /** Text from the live (Whisper) pass, kept when Qwen3-ASR re-transcribed it at meeting end. */
  live_text?: string;
  start?: number | null;
  end?: number | null;
}

export interface ActionItem {
  assignee?: string;
  task?: string;
  status?: string;
  due?: string | null;
}

export interface AnalysisMeta {
  engine?: string;
  accuracy_score?: number;
  errors?: string[];
}

export interface FinalAsr {
  status: "ok" | "skipped" | "failed" | "off";
  model?: string;
  clips?: number;
  changed?: number;
  /** Audio files deleted after a successful pass (enrollment recordings are kept). */
  audio_deleted?: number;
  load_sec?: number;
  transcribe_sec?: number;
  reason?: string;
  error?: string;
}

export interface Meeting {
  id: number;
  title: string;
  participants: string[];
  agenda: string;
  status: string;
  transcript?: Utterance[];
  summary?: string | null;
  decisions?: string[];
  action_items?: ActionItem[];
  created_at?: string;
  updated_at?: string;
  analysis_meta?: AnalysisMeta;
  /** Meeting-end re-transcription with Qwen3-ASR (only on /finish responses). */
  final_asr?: FinalAsr;
}

export interface VoiceRegistration {
  participants: string[];
  registered: string[];
  ready: boolean;
  prompt: string;
}

export interface LiveResult {
  skipped: boolean;
  reason?: string;
  speaker?: string;
  score?: number;
  transcript: Utterance[];
}

/** Interim result for speech still in progress; never saved to the transcript. */
export interface PartialResult {
  text: string;
  speaker: string | null;
  score: number | null;
}

/** A Slack channel as the backend shows it: the webhook URL itself is never sent. */
export interface SlackChannel {
  id: number | null; // null = default channel from .env
  name: string;
  masked: string;
  created_at: string | null;
  default: boolean;
}

export interface SlackChannelList {
  channels: SlackChannel[];
  editable: boolean;
}

export interface ChatSource {
  meeting_id: number;
  title: string;
}

export interface ChatSession {
  session_id: string;
  /** The conversation's first question. */
  title: string;
  updated_at: string;
  message_count: number;
}

/** A stored chat message. "assistant" = LLM answer (Markdown), "app" = slash-command / Slack result. */
export interface ChatMessage {
  id: number;
  session_id: string;
  meeting_id: number | null;
  role: "user" | "assistant" | "app";
  content: string;
  sources: ChatSource[];
  created_at: string;
}

export interface ChatResponse {
  session_id: string;
  question: string;
  answer: string;
  sources: ChatSource[];
  engine: string;
}

export interface TranscribeResponse {
  utterances: Utterance[];
  mode: string;
  message: string;
  segment_count: number;
}

export interface HealthResponse {
  status: string;
  service: string;
  time: string;
  details: Record<string, unknown>;
}
