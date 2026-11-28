import { useCallback, useEffect, useRef, useState } from "react";
import { api, errorMessage, jobs } from "../api";
import { openMicrophone, type MicStream } from "../audio/microphone";
import { UtteranceSegmenter } from "../audio/segmenter";
import { chunksToWav } from "../audio/wav";
import { MeetingView, TranscriptList } from "../components/MeetingView";
import { Icon } from "../components/Icon";
import { ProgressBar, fromJob, type Progress } from "../components/ProgressBar";
import { Status, fail, info, ok, type StatusMsg } from "../components/Status";
import { Section } from "../components/Section";
import type { Meeting, Utterance } from "../types";

// Step 3: live meeting.
//
// Two kinds of requests go to the backend while recording:
//   - partial: every PARTIAL_EVERY_MS while someone is still talking, the audio of the
//     utterance so far goes to /live/partial. Shown in grey; never saved.
//   - final: when the segmenter closes an utterance (0.7 s of silence or 12 s max), it
//     goes to /live, which saves it to the transcript. That replaces the grey line.

const PARTIAL_EVERY_MS = 1200;
const PARTIAL_MIN_SPEECH_SEC = 0.8;

interface Interim {
  speaker: string | null;
  text: string;
}

interface Props {
  meetingId: number | null;
  /** The meeting Step 3 records into (null until it has loaded or while making a new one). */
  meeting: Meeting | null;
  ready: boolean;
  transcript: Utterance[];
  onTranscript: (t: Utterance[]) => void;
  /** Tell other tabs (analysis, list) that this meeting changed. */
  onUpdated: () => void;
}

export function LiveMeeting({ meetingId, meeting, ready, transcript, onTranscript, onUpdated }: Props) {
  const [recording, setRecording] = useState(false);
  const [listening, setListening] = useState(false);
  const [status, setStatus] = useState<StatusMsg | null>(null);
  const [result, setResult] = useState<Meeting | null>(null);
  const [progress, setProgress] = useState<Progress | null>(null);
  // Text of the utterance being spoken right now (interim, not saved).
  const [interim, setInterim] = useState<Interim | null>(null);
  // Utterances that ended and are waiting for their final (saved) result.
  const [pending, setPending] = useState<{ id: number; interim: Interim | null }[]>([]);

  const micRef = useRef<MicStream | null>(null);
  const segRef = useRef<UtteranceSegmenter | null>(null);
  const rateRef = useRef(48000);
  // Serialize final uploads so utterances land in order.
  const queueRef = useRef<Promise<void>>(Promise.resolve());
  // Id of the utterance currently being spoken; bumps when one closes.
  const uttIdRef = useRef(0);
  const interimRef = useRef<Interim | null>(null);
  const partialBusyRef = useRef(false);
  const lastPartialRef = useRef(0);

  useEffect(() => () => void micRef.current?.stop(), []);
  useEffect(() => {
    setResult(null);
    setInterim(null);
    setPending([]);
    setStatus(null);
    setProgress(null);
  }, [meetingId]);

  const showInterim = (value: Interim | null) => {
    interimRef.current = value;
    setInterim(value);
  };

  const requestPartial = useCallback(
    (chunks: Float32Array[]) => {
      if (meetingId == null || chunks.length === 0) return;
      const id = uttIdRef.current;
      partialBusyRef.current = true;
      lastPartialRef.current = performance.now();
      api
        .livePartial(meetingId, chunksToWav(chunks, rateRef.current))
        .then((res) => {
          // Ignore answers for an utterance that has already ended.
          if (id !== uttIdRef.current || !res.text) return;
          showInterim({ speaker: res.speaker, text: res.text });
        })
        .catch(() => {
          // Interim text is best-effort; the final result still arrives.
        })
        .finally(() => {
          partialBusyRef.current = false;
        });
    },
    [meetingId],
  );

  const sendFinal = useCallback(
    (chunks: Float32Array[]) => {
      if (meetingId == null) return;
      const id = uttIdRef.current;
      uttIdRef.current += 1;
      const lastInterim = interimRef.current;
      showInterim(null);
      setPending((p) => [...p, { id, interim: lastInterim }]);
      const wav = chunksToWav(chunks, rateRef.current);
      queueRef.current = queueRef.current.then(async () => {
        try {
          const res = await api.liveUtterance(meetingId, wav);
          onTranscript(res.transcript ?? []);
          if (res.skipped) setStatus(info(res.reason ?? "Skipped this part."));
          else {
            const score =
              typeof res.score === "number" ? ` (similarity ${res.score.toFixed(2)})` : "";
            setStatus(ok(`Recognized: ${res.speaker ?? "Unknown"}${score}`));
          }
        } catch (err) {
          setStatus(fail(`Recognition error: ${errorMessage(err)}`));
        } finally {
          setPending((p) => p.filter((x) => x.id !== id));
        }
      });
    },
    [meetingId, onTranscript],
  );

  async function start() {
    if (meetingId == null) return setStatus(fail("Choose a meeting first."));
    if (!ready) {
      return setStatus(
        fail("Some participants are not enrolled yet. Enroll everyone first."),
      );
    }
    try {
      const mic = await openMicrophone((block) => {
        const seg = segRef.current;
        if (!seg) return;
        const utterance = seg.push(block);
        setListening(seg.heardSpeech);
        if (utterance) {
          sendFinal(utterance);
          return;
        }
        if (!seg.heardSpeech) {
          // Speech ended but was too short to keep: drop its interim text.
          if (interimRef.current) {
            uttIdRef.current += 1;
            showInterim(null);
          }
          return;
        }
        const due = performance.now() - lastPartialRef.current >= PARTIAL_EVERY_MS;
        if (due && !partialBusyRef.current && seg.currentSpeechSec >= PARTIAL_MIN_SPEECH_SEC) {
          requestPartial(seg.snapshot());
        }
      });
      rateRef.current = mic.sampleRate;
      segRef.current = new UtteranceSegmenter(mic.sampleRate);
      micRef.current = mic;
      setRecording(true);
      setStatus(
        info(
          "Recording. Text appears in grey while someone talks, then is confirmed and saved when they pause.",
        ),
      );
    } catch (err) {
      setStatus(fail(`Could not open the microphone: ${errorMessage(err)}`));
    }
  }

  async function stop() {
    const mic = micRef.current;
    const seg = segRef.current;
    micRef.current = null;
    setRecording(false);
    setListening(false);
    if (!mic || !seg) return;
    await mic.stop();
    const rest = seg.flush();
    segRef.current = null;
    if (rest) sendFinal(rest);
    else {
      uttIdRef.current += 1;
      showInterim(null);
      setStatus(info("Recording stopped."));
    }
    await queueRef.current;
  }

  // If the meeting on screen changes while recording, stop and flush into the meeting that was
  // being recorded (this render's stop() still points at it), so nothing lands in the new one.
  const stopRef = useRef(stop);
  stopRef.current = stop;
  useEffect(() => {
    const stopThisMeeting = stopRef.current;
    return () => {
      if (micRef.current) void stopThisMeeting();
    };
  }, [meetingId]);

  async function finish() {
    if (meetingId == null) return setStatus(fail("Choose a meeting first."));
    if (recording) await stop();
    await queueRef.current;
    setStatus(null);
    setProgress({ percent: 0, message: "Starting…", active: true });
    try {
      const meeting = await jobs.finish(meetingId, (state) => setProgress(fromJob(state)));
      setResult(meeting);
      onTranscript(meeting.transcript ?? []);
      const f = meeting.final_asr;
      const asrNote =
        f?.status === "ok"
          ? ` Qwen3-ASR re-transcribed ${f.clips} utterances (${f.changed} changed, ${f.transcribe_sec}s).` +
            (f.audio_deleted
              ? ` Deleted ${f.audio_deleted} audio files, keeping only the voice enrollments.`
              : "")
          : f?.status === "failed"
            ? ` The Qwen3 final pass failed, so the live text was kept: ${f.error ?? ""}`
            : "";
      setStatus(
        (f?.status === "failed" ? info : ok)(
          "Meeting notes are ready. You can also find them on the Summary page." + asrNote,
        ),
      );
      onUpdated();
    } catch (err) {
      setStatus(fail(`Could not create meeting notes: ${errorMessage(err)}`));
    } finally {
      setProgress(null);
    }
  }

  const hasLive = transcript.length > 0 || pending.length > 0 || interim != null;

  return (
    <Section label={"Step 03"} title={"Record live"}
      intro={
        <>
          <p className="muted">
              {"Start once everyone is enrolled. Speakers are told apart better when one person talks at a time."}
          </p>
        </>
      }
    >
      <p className="muted small">
        {meetingId == null
          ? "No meeting yet. Create it in step 1; recording goes into that new meeting."
          : meeting
            ? `Records into #${meeting.id} · ${meeting.title}`
            : "Loading the meeting…"}
      </p>
      <div className="row">
        {recording ? (
          <button className="danger" onClick={stop}>
            <Icon name="stop" /> {"Stop recording"}
          </button>
        ) : (
          <button className="secondary" onClick={start} disabled={meetingId == null || !ready}>
            <Icon name="mic" /> {"Start meeting (mic)"}
          </button>
        )}
        {recording && (
          <span className={`live-indicator ${listening ? "hearing" : ""}`}>
            {listening ? "Listening…" : "Waiting"}
          </span>
        )}
        <button onClick={finish} disabled={meetingId == null || progress !== null}>
          <Icon name="sparkle" />
          {"End meeting and create notes"}
        </button>
      </div>
      <ProgressBar progress={progress} />
      <Status msg={status} />
      {hasLive ? (
        <ol className="transcript" aria-live="polite">
          {transcript.map((u) => (
            <li key={`${u.seq}-${u.speaker}`}>
              {u.timestamp && <time>{u.timestamp}</time>}
              <strong>{u.speaker}</strong>
              <span>{u.text}</span>
            </li>
          ))}
          {pending.map((p) => (
            <li key={`pending-${p.id}`} className="interim">
              <strong>{p.interim?.speaker ?? "…"}</strong>
              <span className="interim-text">{p.interim?.text ?? "Recognizing…"}</span>
              <span className="badge">{"Confirming"}</span>
            </li>
          ))}
          {interim && (
            <li className="interim speaking">
              <strong>{interim.speaker ?? "…"}</strong>
              <span className="interim-text">{interim.text}</span>
            </li>
          )}
        </ol>
      ) : (
        <TranscriptList utterances={transcript} />
      )}
      {result && <MeetingView meeting={result} />}
    </Section>
  );
}
