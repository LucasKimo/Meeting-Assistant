// What a meeting's stored status means, in words for the screen. The stored value (draft,
// voices_ready, live, analyzed) stays in CSS classes (status-…) and API calls; only the label changes.

const LABELS: Record<string, string> = {
  draft: "Draft",
  voices_ready: "Voices ready",
  live: "Transcribed",
  analyzed: "Summarized",
};

export function statusLabel(status: string | null | undefined): string {
  if (!status) return "";
  return LABELS[status] ?? status;
}
