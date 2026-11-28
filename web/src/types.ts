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
  /** Recurring meeting id; null for a one-off meeting. */
  series_id?: number | null;
  /** Set on single-meeting responses when the meeting is a session of a recurring meeting. */
  series?: SessionInfo | null;
}

// ───── Recurring meetings (backend: shared/task_store.py, backend/app/task_tracking.py) ─────

export interface SessionInfo {
  id: number;
  name: string;
  session_no: number;
}

export interface Series {
  id: number;
  name: string;
  description: string;
  created_at: string;
  session_count?: number;
  last_session_at?: string | null;
  open_tasks?: number;
}

export interface SessionSummary {
  id: number;
  session_no: number;
  title: string;
  status: string;
  created_at: string;
  summary: string;
  utterances: number;
}

/** An utterance looked up in the stored transcript (never text written by the model). */
export interface Evidence {
  seq: number;
  speaker: string | null;
  timestamp: string | null;
  text: string | null;
}

export type TaskField = "assignee" | "due" | "status";

export interface TaskHistoryEntry {
  meeting_id: number;
  session_no: number | null;
  field: TaskField;
  kind: "created" | "changed";
  old_value: string | null;
  new_value: string | null;
  raw_text: string | null;
  speaker: string | null;
  evidence: Evidence[];
}

export interface TrackedTask {
  id: number;
  series_id: number;
  title: string;
  assignee: string | null;
  due_date: string | null;
  status: "open" | "done";
  created_meeting_id: number;
  created_session_no?: number | null;
  history?: TaskHistoryEntry[];
}

export interface SeriesDetail extends Omit<Series, "open_tasks"> {
  sessions: SessionSummary[];
  open_tasks: TrackedTask[];
  done_tasks: TrackedTask[];
}

export interface SessionChange {
  task_id: number;
  task_title: string;
  field: TaskField;
  kind: "created" | "changed";
  old_value: string | null;
  new_value: string | null;
  raw_text: string | null;
  speaker: string | null;
  evidence: Evidence[];
  current: TrackedTask | null;
}

export interface SessionReview {
  task_id: number | null;
  task_title: string | null;
  candidate_ids: number[];
  title: string;
  field: TaskField | null;
  proposed_value: string | null;
  raw_text: string | null;
  reason_code: string;
  speaker: string | null;
  evidence: Evidence[];
}

export interface SessionChanges {
  series: SessionInfo | null;
  /** True once change detection has run for this session. */
  tracked: boolean;
  changes: SessionChange[];
  reviews: SessionReview[];
}

/** A speaker saved once on the Speakers page, independent of any meeting. */
export interface SpeakerProfile {
  id: number;
  /** Unique ID chosen at registration (e.g. "lucas-kim"); tells apart people with the same name. */
  speaker_key: string;
  name: string;
  created_at: string;
}

/** A saved speaker linked to one meeting; label is the name used in that meeting's transcript. */
export interface MeetingSpeaker {
  id: number;
  speaker_key: string;
  name: string;
  label: string;
}

export interface VoiceRegistration {
  participants: string[];
  registered: string[];
  /** Saved speakers chosen for this meeting (no recording needed). */
  profiles: MeetingSpeaker[];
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
