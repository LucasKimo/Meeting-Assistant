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
  /** Device-audio recordings: every saved segment goes to Qwen3, with or without a live line. */
  source?: "device";
  segments?: number;
  /** Segments still without text (the live pass failed and the final pass did not run). */
  untranscribed?: number;
  /** Segments whose live (Whisper) pass failed and that Qwen3 transcribed. */
  recovered?: number;
  /** Device meetings: pyannote re-split of the speakers at the end of the meeting. */
  diarize?: { status: "ok" | "failed" | "off"; speakers?: number; turns?: number; error?: string };
}

export interface Meeting {
  id: number;
  title: string;
  participants: string[];
  agenda: string;
  status: string;
  /** Only on single-meeting responses; the list endpoint leaves it out (see utterance_count). */
  transcript?: Utterance[];
  /** Number of utterances, on list responses (which carry no transcript). */
  utterance_count?: number;
  summary?: string | null;
  /** One sentence with the meeting's main outcome (written with the summary). */
  headline?: string;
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
  /** "device" when recorded from this PC's speaker/headset (WASAPI loopback). */
  audio_source?: "mic" | "device";
  /** Device-audio finish only: false when any step failed or only part was processed. */
  complete?: boolean;
  capture?: CaptureFileInfo[];
}

// ───── Device audio recording (backend: backend/app/system_capture.py) ─────

export interface CaptureDevice {
  index: number;
  name: string;
  default: boolean;
}

export interface CaptureDevices {
  available: boolean;
  reason: string | null;
  devices: CaptureDevice[];
  /** Microphones that can be recorded together with the device audio. */
  inputs?: CaptureDevice[];
}

export type CaptureState =
  | "starting"
  | "recording"
  | "silent"
  | "stopping"
  | "disconnected"
  | "save_failed"
  | "stopped";

export interface CaptureSaved {
  capture_id: string;
  saved: boolean;
  state: CaptureState;
  error: string | null;
  seconds: number;
  disconnected_at: number | null;
  segments: number;
  live_ok: number;
  live_failed: number;
  live_skipped: number;
  live_pending: number;
  path: string;
}

export interface CaptureStatus {
  active: boolean;
  capture_id?: string;
  meeting_id: number;
  device?: string;
  /** Microphone mixed into the recording ("Call + my voice"), if any. */
  mic?: string | null;
  state: CaptureState | null;
  error?: string | null;
  elapsed_sec?: number | null;
  saved_sec?: number;
  disconnected_at?: number | null;
  level_db?: number;
  peak_db?: number;
  pending?: number;
  segments?: number;
  interim?: { speaker: string | null; text: string } | null;
  result?: CaptureSaved | null;
  last_seq?: number;
  transcript?: Utterance[];
}

export interface CaptureFileInfo {
  capture_id: string;
  state: CaptureState;
  seconds: number;
  error: string | null;
  disconnected_at: number | null;
  path: string;
}

export interface CaptureFinish {
  job_id: string | null;
  saved: CaptureSaved | null;
  reused?: boolean;
  already_finished?: boolean;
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

/** A speaker saved once in Settings ▸ Speakers, independent of any meeting. */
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

/** The logged-in account (GET /api/v1/auth/me). */
export interface AuthUser {
  id: number;
  username: string;
  display_name: string;
  is_site_admin: boolean;
}

/** A Slack or Teams channel as the backend shows it: the webhook URL itself is never sent. */
export interface SlackChannel {
  id: number | null; // null = default channel from .env (always Slack)
  name: string;
  /** Optional, shown beside the name. "" when none. */
  description: string;
  kind: "slack" | "teams";
  masked: string;
  created_at: string | null;
  default: boolean;
}

export interface SlackChannelList {
  channels: SlackChannel[];
  editable: boolean;
  /** Why channels cannot be changed: "off" = SLACK_WEB_CHANNELS=false. Channels are per person. */
  reason?: "off" | null;
  /** Teams channels are on (TEAMS_ENABLED in .env). Off = the screens are Slack-only. */
  teams?: boolean;
}

/** One saved address in Settings ▸ Email (this account only). */
export interface EmailRecipient {
  id: number;
  name: string;
  address: string;
  created_at: string;
}

export interface EmailRecipientList {
  recipients: EmailRecipient[];
  /** The server has SMTP settings in .env; false = sending is not possible yet. */
  configured: boolean;
  /** The app's sending address (shown, not secret). Empty when not configured. */
  sender: string;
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
