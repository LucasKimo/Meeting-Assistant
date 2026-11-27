// AudioWorklet that forwards raw mono Float32 frames to the main thread.
// Runs on the audio rendering thread; keep it tiny.
class CaptureProcessor extends AudioWorkletProcessor {
  process(inputs) {
    const input = inputs[0];
    if (input && input.length > 0) {
      const channels = input.length;
      const frames = input[0].length;
      const mono = new Float32Array(frames);
      for (let c = 0; c < channels; c++) {
        const data = input[c];
        for (let i = 0; i < frames; i++) mono[i] += data[i] / channels;
      }
      this.port.postMessage(mono, [mono.buffer]);
    }
    return true;
  }
}
registerProcessor("capture-processor", CaptureProcessor);
