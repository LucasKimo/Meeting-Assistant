import { useCallback, useEffect, useRef, useState } from "react";
import { api, capture, errorMessage, jobs } from "../api";
import { openMicrophone, type MicStream } from "../audio/microphone";
import { UtteranceSegmenter } from "../audio/segmenter";
import { chunksToWav } from "../audio/wav";
import { formatClock, useDeviceCapture } from "../audio/systemCapture";
import { TranscriptList } from "../components/MeetingView";
import { Icon } from "../components/Icon";
import { ProgressBar, fromJob, type Progress } from "../components/ProgressBar";
import { Status, busy, fail, info, ok, type StatusMsg } from "../components/Status";
import { Section } from "../components/Section";
import type { CaptureDevices, CaptureStatus, Meeting, Utterance } from "../types";

// Step 3: live meeting.
//
// Two kinds of requests go to the backend while recording:
//   - partial: every PARTIAL_EVERY_MS while someone is still talking, the audio of the
//     utterance so far goes to /live/partial. Shown in grey; never saved.
//   - final: when the segmenter closes an utterance (0.7 s of silence or 12 s max), it
//     goes to /live, which saves it to the transcript. That replaces the grey line.

const PARTIAL_EVERY_MS = 1200;
const PARTIAL_MIN_SPEECH_SEC = 0.8;

/** mic: browser microphone (in the room) · device: this PC's playback · both: playback + this PC's microphone. */
type Source = "mic" | "device" | "both";

/** -60 dBFS .. 0 dBFS -> 0..100 % */
function levelPercent(db: number | undefined): number {
  if (db == null) return 0;
  return Math.max(0, Math.min(100, ((db + 60) / 60) * 100));
}

function deviceStateText(st: CaptureStatus): string {
  switch (st.state) {
    case "silent":
      return "Silent — nothing is playing. Still recording.";
    case "disconnected":
      return `Device disconnected — audio up to ${formatClock(st.disconnected_at)} is saved.`;
    case "save_failed":
      return `Saving the recording failed: ${st.error ?? ""}`;
    case "stopping":
      return "Saving the last audio…";
    case "stopped":
      return "Recording stopped and saved.";
    default:
      return "Recording";
  }
}

/** One line on what the meeting-end job did with a device recording, and whether it is complete. */
function deviceFinishNote(m: Meeting): { done: boolean; text: string } {
  const f = m.final_asr;
  const audio = m.capture?.[0]?.path ? ` Audio kept at ${m.capture[0].path}.` : "";
  const cut = m.capture?.find((c) => c.state === "disconnected");
  const cutNote = cut ? ` The device disconnected at ${formatClock(cut.disconnected_at)}; audio up to there was used.` : "";
  if (f?.status === "failed") {
    return {
      done: false,
      text:
        `Final transcript failed — the live text was kept and summarized, but ${f.untranscribed ?? 0} ` +
        `segment(s) have no text yet. ${f.error ?? ""}${audio} Retry the final transcript.` + cutNote,
    };
  }
  if (m.complete === false) {
    const errs = m.analysis_meta?.errors?.length ? ` Analysis notes: ${m.analysis_meta.errors.join("; ")}.` : "";
    return { done: false, text: `Partly processed — not every step finished.${errs}${audio}` + cutNote };
  }
  const rec = f?.recovered ? `, ${f.recovered} the live pass missed` : "";
  const d = f?.diarize;
  const who =
    d?.status === "ok"
      ? ` Speakers were re-checked: ${d.speakers ?? 0} found.`
      : d?.status === "failed"
        ? ` Re-checking speakers failed, so the live speaker labels were kept (${d.error ?? "unknown error"}).`
        : "";
  return {
    done: true,
    text:
      `Qwen3 transcribed all ${f?.clips ?? 0} recorded segments${rec}.${who}` + cutNote,
  };
}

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
  /** Open the Summary page on this meeting (after the notes are made). */
  onOpenSummary: (meetingId: number) => void;
}

const SOURCES: { id: Source; icon: "mic" | "speaker" | "users"; title: string; desc: string; recommended?: boolean }[] = [
  {
    id: "both",
    icon: "users",
    title: "Online call + my voice",
    desc: "The call playing on this PC and your microphone, together.",
    recommended: true,
  },
  {
    id: "device",
    icon: "speaker",
    title: "Call or lecture only",
    desc: "Only what plays on this PC. Your microphone stays off.",
  },
  {
    id: "mic",
    icon: "mic",
    title: "In the room",
    desc: "Everyone talks into this browser's microphone.",
  },
];

export function LiveMeeting({ meetingId, meeting, ready, transcript, onTranscript, onUpdated, onOpenSummary }: Props) {
  // Input: the browser microphone (in-person meeting) or this PC's playback (lecture, online call).
  const [source, setSource] = useState<Source>("mic");
  const [devices, setDevices] = useState<CaptureDevices | null>(null);
  const [deviceIndex, setDeviceIndex] = useState<number | null>(null);
  const [micIndex, setMicIndex] = useState<number | null>(null);
  const isDevice = source !== "mic";
  const [canRetry, setCanRetry] = useState(false);
  const dev = useDeviceCapture(meetingId, onTranscript);
  const [recording, setRecording] = useState(false);
  // Stop was pressed and the last captions are still being finished (can take a few seconds):
  // the button turns into a grey "Stopping…" so the click visibly registered.
  const [stopping, setStopping] = useState(false);
  // Stopped at least once for this meeting: the start button then reads "Continue recording".
  const [stoppedOnce, setStoppedOnce] = useState(false);
  useEffect(() => setStoppedOnce(false), [meetingId]);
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
  const loadDevices = useCallback(() => {
    capture
      .devices()
      .then((d) => {
        setDevices(d);
        setDeviceIndex((cur) =>
          cur != null && d.devices.some((x) => x.index === cur)
            ? cur
            : (d.devices.find((x) => x.default) ?? d.devices[0])?.index ?? null,
        );
        const inputs = d.inputs ?? [];
        setMicIndex((cur) =>
          cur != null && inputs.some((x) => x.index === cur)
            ? cur
            : (inputs.find((x) => x.default) ?? inputs[0])?.index ?? null,
        );
      })
      .catch((err) =>
        setDevices({ available: false, reason: `Could not ask the backend: ${errorMessage(err)}`, devices: [] }),
      );
  }, []);
  useEffect(loadDevices, [loadDevices]);
  // A meeting recorded from device audio opens in that mode.
  useEffect(() => {
    if (meeting?.audio_source === "device") setSource((cur) => (cur === "mic" ? "both" : cur));
  }, [meeting?.id, meeting?.audio_source]);
  // Without enrolled voices the microphone mode cannot start, so suggest the online-call mode.
  useEffect(() => {
    if (!ready && devices?.available && (devices.inputs ?? []).length > 0) {
      setSource((cur) => (cur === "mic" ? "both" : cur));
    }
  }, [meetingId, ready, devices]);
  useEffect(() => {
    if (dev.recording) setSource(dev.status?.mic ? "both" : "device");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dev.recording]);
  useEffect(() => {
    setCanRetry(false);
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

  // After a stop, or once the meeting has captions, recording again adds to the same meeting
  // (each recording is kept and they are joined in order when the meeting ends).
  const resumes = stoppedOnce || transcript.length > 0 || (dev.status?.saved_sec ?? 0) > 0;
  const startLabel = resumes ? "Continue recording" : "Start recording";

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
    setListening(false);
    if (!mic || !seg) {
      setRecording(false);
      return;
    }
    setStopping(true);
    try {
      await mic.stop();
      const rest = seg.flush();
      segRef.current = null;
      if (rest) sendFinal(rest);
      else {
        uttIdRef.current += 1;
        showInterim(null);
      }
      await queueRef.current;
      setStatus(info("Recording stopped. Press “End meeting and create notes” when you are done."));
    } finally {
      setRecording(false);
      setStopping(false);
      setStoppedOnce(true);
    }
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

  async function startDevice() {
    if (meetingId == null) return setStatus(fail("Choose a meeting first."));
    try {
      setResult(null);
      setCanRetry(false);
      await dev.start(deviceIndex, source === "both" ? micIndex : null);
      setStatus(
        info(
          source === "both"
            ? "Recording the call and your microphone. Captions appear as people talk; nothing is sent until you end the meeting."
            : "Recording this device's audio. Captions appear while it plays; nothing is sent until you end the meeting.",
        ),
      );
    } catch (err) {
      setStatus(fail(`Could not start recording: ${errorMessage(err)}`));
    }
  }

  async function stopDevice() {
    setStopping(true);
    setStatus(busy("Stopping… saving the audio and finishing the last captions."));
    try {
      const saved = await dev.stop();
      if (saved && !saved.saved) setStatus(fail(`Saving the recording failed: ${saved.error ?? ""}. What was saved is kept.`));
      else if (saved)
        setStatus(
          (saved.state === "disconnected" ? info : ok)(
            `Saved ${formatClock(saved.seconds)} of audio (${saved.segments} segments).` +
              (saved.state === "disconnected" ? ` The device disconnected at ${formatClock(saved.disconnected_at)}.` : ""),
          ),
        );
    } catch (err) {
      setStatus(fail(`Could not stop the recording: ${errorMessage(err)}`));
    } finally {
      setStopping(false);
      setStoppedOnce(true);
    }
  }

  async function finishDevice(retry: boolean) {
    if (meetingId == null) return;
    setStatus(null);
    setCanRetry(false);
    setProgress({ percent: 0, message: "Saving the last audio…", active: true });
    try {
      const { saved, meeting: done, alreadyFinished } = await capture.finish(meetingId, retry, (state) =>
        setProgress(fromJob(state)),
      );
      setResult(done);
      onTranscript(done.transcript ?? []);
      dev.setStatus(await capture.status(meetingId).catch(() => null));
      if (alreadyFinished) {
        setStatus(ok("This recording was already turned into meeting notes."));
      } else {
        const note = deviceFinishNote(done);
        const savedNote = saved ? `Saved ${formatClock(saved.seconds)} of audio. ` : "";
        setStatus((note.done ? ok : info)(savedNote + note.text));
        setCanRetry(!note.done && done.final_asr?.status === "failed");
      }
      onUpdated();
    } catch (err) {
      const msg = errorMessage(err);
      setStatus(fail(msg.startsWith("Saving") ? msg : `Could not create meeting notes: ${msg}`));
      setCanRetry(!msg.startsWith("Saving"));
    } finally {
      setProgress(null);
    }
  }

  async function finish() {
    if (meetingId == null) return setStatus(fail("Choose a meeting first."));
    if (isDevice || dev.recording || meeting?.audio_source === "device") return finishDevice(false);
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
          ("Done." + asrNote).trim(),
        ),
      );
      onUpdated();
    } catch (err) {
      setStatus(fail(`Could not create meeting notes: ${errorMessage(err)}`));
    } finally {
      setProgress(null);
    }
  }

  const deviceInterim = isDevice && dev.recording ? dev.status?.interim ?? null : null;
  const hasLive = transcript.length > 0 || pending.length > 0 || interim != null || deviceInterim != null;

  return (
    <Section title={"Record Live"}
      intro={
        <>
          <p className="muted">
              {"Pick where the voices come from. Online calls need no enrolled voices: speakers are numbered automatically and you can rename them afterwards."}
          </p>
        </>
      }
    >
      <p className="muted small">
        {meetingId == null
          ? "No meeting yet. Create it in Create Meeting above; recording goes into that new meeting."
          : meeting
            ? `Records into “${meeting.title}”`
            : "Loading the meeting…"}
      </p>
      <fieldset className="source-picker" disabled={recording || dev.recording || progress !== null}>
        <legend>{"Where are the voices?"}</legend>
        <div className="source-cards" role="radiogroup">
          {SOURCES.map((opt) => {
            const unavailable =
              opt.id !== "mic" &&
              (!devices?.available || (opt.id === "both" && (devices.inputs ?? []).length === 0));
            return (
              <label key={opt.id} className={`source-card ${source === opt.id ? "selected" : ""}`}>
                <input
                  type="radio"
                  name="source"
                  value={opt.id}
                  checked={source === opt.id}
                  disabled={unavailable}
                  onChange={() => setSource(opt.id)}
                />
                <span className="source-icon" aria-hidden="true">
                  <Icon name={opt.icon} />
                </span>
                <span className="source-title">{opt.title}</span>
                <span className="source-desc">{opt.desc}</span>
                {opt.recommended && <span className="badge">{"Online meetings"}</span>}
              </label>
            );
          })}
        </div>

        {source === "mic" &&
          (ready ? (
            <p className="source-note">
              {"Uses this browser's microphone. Everyone's voice is enrolled, so names are filled in as people talk."}
            </p>
          ) : (
            // Not ready: shown like an error (red ! icon), since Start stays off until everyone is enrolled.
            <Status
              msg={fail(
                "Uses this browser's microphone and needs every participant's voice enrolled (Enroll Voices). For an online call, pick one of the other options instead.",
              )}
            />
          ))}
        {isDevice && devices && !devices.available && (
          <p className="source-note">{`Device audio is not available: ${devices.reason ?? "unknown reason"}`}</p>
        )}
        {isDevice && devices?.available && (
          <div className="device-pick">
            <label>
              {"Call audio from"}
              <select value={deviceIndex ?? ""} onChange={(e) => setDeviceIndex(Number(e.target.value))}>
                {devices.devices.map((d) => (
                  <option key={d.index} value={d.index}>
                    {d.name + (d.default ? " (default)" : "")}
                  </option>
                ))}
              </select>
            </label>
            {source === "both" && (
              <label>
                {"Your microphone"}
                <select value={micIndex ?? ""} onChange={(e) => setMicIndex(Number(e.target.value))}>
                  {(devices.inputs ?? []).map((d) => (
                    <option key={d.index} value={d.index}>
                      {d.name + (d.default ? " (default)" : "")}
                    </option>
                  ))}
                </select>
              </label>
            )}
            <button type="button" className="ghost" onClick={loadDevices}>
              {"Refresh devices"}
            </button>
            <p className="source-note">
              {source === "both"
                ? "Wear headphones: with speakers, your microphone picks up the call again and voices echo. "
                : "Your microphone stays off, so only what plays on this PC is recorded. "}
              {"Other sounds on this PC (notifications, other apps) are recorded too."}
            </p>
          </div>
        )}
      </fieldset>
      <div className="row">
        {isDevice ? (
          stopping ? (
            <StoppingButton />
          ) : dev.recording ? (
            <button className="danger" onClick={stopDevice}>
              <Icon name="stop" /> {"Stop recording"}
            </button>
          ) : (
            <button
              className="secondary"
              onClick={startDevice}
              disabled={
                meetingId == null ||
                !devices?.available ||
                deviceIndex == null ||
                (source === "both" && micIndex == null) ||
                progress !== null
              }
            >
              <Icon name="mic" /> {startLabel}
            </button>
          )
        ) : stopping ? (
          <StoppingButton />
        ) : recording ? (
          <button className="danger" onClick={stop}>
            <Icon name="stop" /> {"Stop recording"}
          </button>
        ) : (
          <button className="secondary" onClick={start} disabled={meetingId == null || !ready}>
            <Icon name="mic" /> {startLabel}
          </button>
        )}
        {recording && !stopping && (
          <span className={`live-indicator ${listening ? "hearing" : ""}`}>
            {listening ? "Listening…" : "Waiting"}
          </span>
        )}
        <button onClick={finish} disabled={meetingId == null || progress !== null || stopping}>
          <Icon name="sparkle" />
          {"End meeting and create notes"}
        </button>
      </div>
      {canRetry && (
        <button className="secondary" onClick={() => finishDevice(true)} disabled={progress !== null}>
          {"Retry final transcript"}
        </button>
      )}
      {isDevice && dev.status?.state && (
        <div className={`capture-panel state-${dev.status.state}`} role="status">
          {dev.recording && <span className="rec-dot">{"REC"}</span>}
          <span className="capture-time">{formatClock(dev.status.elapsed_sec ?? dev.status.saved_sec)}</span>
          <span className="level-meter" aria-label={`Input level ${dev.status.level_db ?? -120} dB`}>
            <span style={{ width: `${dev.recording ? levelPercent(dev.status.level_db) : 0}%` }} />
          </span>
          <span className="capture-state">{deviceStateText(dev.status)}</span>
          <span className="muted small">
            {`${dev.status.device ?? ""}${dev.status.mic ? ` + ${dev.status.mic}` : ""} · saved ${formatClock(dev.status.saved_sec)}` +
              (dev.status.pending ? ` · ${dev.status.pending} waiting for captions` : "")}
          </span>
        </div>
      )}
      <ProgressBar progress={progress} />
      <Status msg={status} />
      {result && (
        <div className="notes-ready" role="status">
          <span className="notes-ready-icon" aria-hidden="true">
            <Icon name="check" />
          </span>
          <span className="notes-ready-text">
            <strong>{"Meeting notes are ready"}</strong>
            <span className="muted small">
              {"Review the summary, decisions and action items, rename speakers, and post to Slack."}
            </span>
          </span>
          <button onClick={() => onOpenSummary(result.id)}>
            {"View summary"}
            <Icon name="arrowRight" />
          </button>
        </div>
      )}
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
          {deviceInterim && (
            <li className="interim speaking">
              <strong>{deviceInterim.speaker ?? "…"}</strong>
              <span className="interim-text">{deviceInterim.text}</span>
            </li>
          )}
        </ol>
      ) : (
        <TranscriptList utterances={transcript} />
      )}
    </Section>
  );
}

/** Shown in place of "Stop recording" while stopping: grey, not clickable, with a spinning ring. */
function StoppingButton() {
  return (
    <button className="secondary stopping-btn" disabled aria-busy="true">
      <span className="btn-spinner" aria-hidden="true" />
      {"Stopping…"}
    </button>
  );
}
