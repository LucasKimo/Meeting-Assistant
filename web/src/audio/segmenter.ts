// Energy-based endpointing (originally ported from the removed Gradio UI's UtteranceBuffer).
//
// Each incoming block's RMS decides speech vs. silence. Once speech has started,
// SILENCE_SEC of quiet (or MAX_SPEECH_SEC of speech) closes one utterance.
// Utterances shorter than MIN_SPEECH_SEC are dropped as breaths/clicks.
// This is not a neural VAD: loud fans or keyboards can be mistaken for speech.
//
// The browser gives us only new samples, so the "resent whole
// recording" workaround the old Python UI needed is not needed here.

export const SPEECH_RMS = 0.008;
export const MIN_SPEECH_SEC = 0.7;
export const SILENCE_SEC = 0.7;
export const MAX_SPEECH_SEC = 12.0;

export class UtteranceSegmenter {
  private chunks: Float32Array[] = [];
  private speechSec = 0;
  private silenceSec = 0;
  private sampleRate: number;
  heardSpeech = false;

  constructor(sampleRate: number) {
    this.sampleRate = sampleRate;
  }

  reset(): void {
    this.chunks = [];
    this.speechSec = 0;
    this.silenceSec = 0;
    this.heardSpeech = false;
  }

  /** Feed a block; returns a finished utterance's sample chunks, or null. */
  push(samples: Float32Array): Float32Array[] | null {
    if (samples.length === 0) return null;
    let sum = 0;
    for (let i = 0; i < samples.length; i++) sum += samples[i] * samples[i];
    const rms = Math.sqrt(sum / samples.length + 1e-12);
    const duration = samples.length / this.sampleRate;

    if (rms >= SPEECH_RMS) {
      if (!this.heardSpeech) this.chunks = [];
      this.chunks.push(samples);
      this.heardSpeech = true;
      this.speechSec += duration;
      this.silenceSec = 0;
    } else if (this.heardSpeech) {
      this.chunks.push(samples);
      this.silenceSec += duration;
    }

    const ready =
      this.heardSpeech && (this.silenceSec >= SILENCE_SEC || this.speechSec >= MAX_SPEECH_SEC);
    if (!ready) return null;
    const utterance = this.chunks;
    const speechSec = this.speechSec;
    this.reset();
    return speechSec >= MIN_SPEECH_SEC ? utterance : null;
  }

  /** Seconds of speech in the utterance currently being collected. */
  get currentSpeechSec(): number {
    return this.heardSpeech ? this.speechSec : 0;
  }

  /** Copy of the in-progress utterance, for interim (partial) recognition. */
  snapshot(): Float32Array[] {
    return this.heardSpeech ? this.chunks.slice() : [];
  }

  /** Return whatever speech is buffered (e.g. on Stop), or null if too short. */
  flush(): Float32Array[] | null {
    const ok = this.heardSpeech && this.speechSec >= MIN_SPEECH_SEC;
    const utterance = this.chunks;
    this.reset();
    return ok ? utterance : null;
  }
}
