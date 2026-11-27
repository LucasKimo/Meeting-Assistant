// Opens the microphone and streams mono Float32 blocks through an AudioWorklet
// (public/capture-worklet.js). Blocks are 128 frames; we batch them to ~100 ms
// so RMS endpointing sees stable windows.

export interface MicStream {
  sampleRate: number;
  stop: () => Promise<void>;
}

const BATCH_SEC = 0.1;

export async function openMicrophone(onBlock: (block: Float32Array) => void): Promise<MicStream> {
  if (!navigator.mediaDevices?.getUserMedia) {
    throw new Error("This browser cannot use the microphone here. (Open the app on localhost or https.)");
  }
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
  });
  const ctx = new AudioContext();
  try {
    await ctx.audioWorklet.addModule("/capture-worklet.js");
  } catch (err) {
    stream.getTracks().forEach((t) => t.stop());
    await ctx.close();
    throw err;
  }
  const source = ctx.createMediaStreamSource(stream);
  const node = new AudioWorkletNode(ctx, "capture-processor");

  const batchSize = Math.round(ctx.sampleRate * BATCH_SEC);
  let pending: Float32Array[] = [];
  let pendingLen = 0;
  const drain = () => {
    if (pendingLen === 0) return;
    const out = new Float32Array(pendingLen);
    let offset = 0;
    for (const p of pending) {
      out.set(p, offset);
      offset += p.length;
    }
    pending = [];
    pendingLen = 0;
    onBlock(out);
  };

  node.port.onmessage = (e: MessageEvent<Float32Array>) => {
    pending.push(e.data);
    pendingLen += e.data.length;
    if (pendingLen >= batchSize) drain();
  };
  source.connect(node);
  // Worklets only run when connected to the graph; a muted gain keeps it silent.
  const mute = ctx.createGain();
  mute.gain.value = 0;
  node.connect(mute).connect(ctx.destination);

  return {
    sampleRate: ctx.sampleRate,
    stop: async () => {
      node.port.onmessage = null;
      drain();
      source.disconnect();
      node.disconnect();
      stream.getTracks().forEach((t) => t.stop());
      await ctx.close();
    },
  };
}
