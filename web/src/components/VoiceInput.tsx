import { useCallback, useEffect, useRef, useState } from "react";
import { errorMessage } from "../api";
import { openMicrophone, type MicStream } from "../audio/microphone";
import { chunksToWav } from "../audio/wav";
import { Icon } from "./Icon";
import { fail, info, type StatusMsg } from "./Status";

export interface VoiceClip {
  blob: Blob;
  url: string;
  /** Sent as the upload's filename so the backend picks the right decoder. */
  filename: string;
}

/** Record from the mic or pick an audio file. Used by meeting enrollment and Settings ▸ Speakers. */
export function useVoiceClip(setStatus: (s: StatusMsg | null) => void) {
  const [recording, setRecording] = useState(false);
  const [clip, setClip] = useState<VoiceClip | null>(null);
  const micRef = useRef<MicStream | null>(null);
  const chunksRef = useRef<Float32Array[]>([]);

  const clearClip = useCallback(() => {
    setClip((c) => {
      if (c) URL.revokeObjectURL(c.url);
      return null;
    });
  }, []);

  useEffect(() => () => void micRef.current?.stop(), []);

  async function start() {
    clearClip();
    chunksRef.current = [];
    try {
      micRef.current = await openMicrophone((b) => chunksRef.current.push(b));
      setRecording(true);
      setStatus(info("Recording. Read the whole sentence, then press Stop."));
    } catch (err) {
      setStatus(fail(`Could not open the microphone: ${errorMessage(err)}`));
    }
  }

  async function stop() {
    const mic = micRef.current;
    micRef.current = null;
    setRecording(false);
    if (!mic) return;
    await mic.stop();
    if (chunksRef.current.length === 0) {
      setStatus(fail("The recording is empty. Please record again."));
      return;
    }
    const blob = chunksToWav(chunksRef.current, mic.sampleRate);
    setClip({ blob, url: URL.createObjectURL(blob), filename: "voice.wav" });
    setStatus(info("Recorded. Listen to it, then save."));
  }

  function pickFile(file: File | null | undefined) {
    if (!file) return;
    clearClip();
    setClip({ blob: file, url: URL.createObjectURL(file), filename: file.name || "voice.wav" });
    setStatus(info(`Selected ${file.name}. Listen to it, then save.`));
  }

  return { recording, clip, start, stop, clearClip, pickFile };
}

type Voice = ReturnType<typeof useVoiceClip>;

/** Record / Stop button, optional file picker, and a player for the current clip. */
export function VoiceInput({ voice, allowFile = false }: { voice: Voice; allowFile?: boolean }) {
  const fileRef = useRef<HTMLInputElement | null>(null);
  return (
    <div className="row">
      {voice.recording ? (
        <button type="button" className="danger" onClick={voice.stop}>
          <Icon name="stop" /> Stop
        </button>
      ) : (
        <button type="button" className="secondary" onClick={voice.start}>
          <Icon name="mic" /> Record
        </button>
      )}
      {allowFile && (
        <>
          <button
            type="button"
            className="secondary"
            disabled={voice.recording}
            onClick={() => fileRef.current?.click()}
          >
            {"Choose audio file"}
          </button>
          <input
            ref={fileRef}
            type="file"
            accept="audio/*,.wav,.mp3,.m4a,.webm,.ogg,.flac"
            hidden
            onChange={(e) => {
              voice.pickFile(e.target.files?.[0]);
              e.target.value = "";
            }}
          />
        </>
      )}
      {voice.clip && <audio controls src={voice.clip.url} />}
    </div>
  );
}
