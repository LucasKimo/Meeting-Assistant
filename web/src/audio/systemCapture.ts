// Device audio (this PC's speaker/headset) recorded by the local backend over WASAPI loopback,
// optionally mixed with this PC's microphone ("Call + my voice").
//
// The browser never touches the audio here: it starts/stops the backend recorder and polls its
// status every POLL_MS (state, level, saved length, interim text, new transcript lines). The poll
// doubles as a heartbeat: if it stops for 30 s (tab closed), the backend stops the recording.

import { useCallback, useEffect, useRef, useState } from "react";
import { capture } from "../api";
import type { CaptureSaved, CaptureStatus, Utterance } from "../types";

const POLL_MS = 500;

export function formatClock(sec: number | null | undefined): string {
  const s = Math.max(0, Math.floor(sec ?? 0));
  const h = Math.floor(s / 3600);
  const mm = String(Math.floor((s % 3600) / 60)).padStart(2, "0");
  const ss = String(s % 60).padStart(2, "0");
  return h ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
}

export function useDeviceCapture(meetingId: number | null, onTranscript: (t: Utterance[]) => void) {
  const [status, setStatus] = useState<CaptureStatus | null>(null);
  const timer = useRef<number | null>(null);
  const lastSeq = useRef<number | undefined>(undefined);
  const activeRef = useRef(false);
  const onTranscriptRef = useRef(onTranscript);
  onTranscriptRef.current = onTranscript;

  const stopPolling = () => {
    if (timer.current != null) window.clearTimeout(timer.current);
    timer.current = null;
  };

  const poll = useCallback(
    (id: number) => {
      stopPolling();
      const tick = async () => {
        try {
          const st = await capture.status(id, lastSeq.current);
          setStatus(st);
          activeRef.current = st.active;
          if (st.transcript) onTranscriptRef.current(st.transcript);
          lastSeq.current = st.last_seq;
          if (!st.active) return; // stopped: the final status stays on screen
        } catch {
          // a missed poll is fine; try again
        }
        timer.current = window.setTimeout(tick, POLL_MS);
      };
      void tick();
    },
    [],
  );

  // On a meeting change: pick up a recording already running for it (e.g. after a reload).
  useEffect(() => {
    setStatus(null);
    lastSeq.current = undefined;
    stopPolling();
    if (meetingId == null) return;
    let cancelled = false;
    capture
      .status(meetingId)
      .then((st) => {
        if (cancelled) return;
        if (st.active) poll(meetingId);
        else if (st.state) setStatus(st);
      })
      .catch(() => {
        // device recording not available here: nothing to pick up
      });
    return () => {
      cancelled = true;
      stopPolling();
      // Switching to another meeting (or leaving) stops and saves this one's recording, so
      // nothing keeps recording into a meeting that is no longer on screen.
      if (activeRef.current) void capture.stop(meetingId).catch(() => undefined);
      activeRef.current = false;
    };
  }, [meetingId, poll]);

  const start = useCallback(
    async (deviceIndex: number | null, micIndex: number | null = null) => {
      if (meetingId == null) return;
      lastSeq.current = undefined;
      const st = await capture.start(meetingId, deviceIndex, micIndex);
      activeRef.current = true;
      setStatus(st);
      poll(meetingId);
    },
    [meetingId, poll],
  );

  const stop = useCallback(async (): Promise<CaptureSaved | null> => {
    if (meetingId == null) return null;
    const saved = await capture.stop(meetingId);
    activeRef.current = false;
    stopPolling();
    const st = await capture.status(meetingId).catch(() => null);
    if (st) {
      setStatus(st);
      if (st.transcript) onTranscriptRef.current(st.transcript);
    }
    return saved;
  }, [meetingId]);

  return { status, recording: !!status?.active, start, stop, setStatus };
}
