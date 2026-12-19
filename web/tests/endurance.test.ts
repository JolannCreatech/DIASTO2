import { afterEach, describe, expect, it } from "vitest";

import { PcmAudioEngine } from "../src/audio/engine";

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function waitFor(predicate: () => boolean, timeoutMs = 5000): Promise<void> {
  const started = Date.now();
  while (!predicate()) {
    if (Date.now() - started > timeoutMs) throw new Error("waitFor timed out");
    await sleep(2);
  }
}

function pcmBytes(frames: number, channels = 2, firstSample = 0): Uint8Array {
  const buffer = new ArrayBuffer(frames * channels * 2);
  const view = new DataView(buffer);
  let index = 0;
  for (let frame = 0; frame < frames; frame += 1) {
    for (let channel = 0; channel < channels; channel += 1) {
      view.setInt16(index * 2, firstSample + index, true);
      index += 1;
    }
  }
  return new Uint8Array(buffer);
}

function manualStream(startFrame = 0): {
  response: Response;
  push(bytes: Uint8Array): void;
  close(): void;
} {
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  const body = new ReadableStream<Uint8Array>({
    start(ctrl) {
      controller = ctrl;
    },
  });
  return {
    response: new Response(body, {
      status: 200,
      headers: {
        "x-diastole-audio-sample-rate": "48000",
        "x-diastole-audio-channels": "2",
        "x-diastole-audio-format": "s16le",
        "x-diastole-audio-start-frame": String(startFrame),
      },
    }),
    push: (bytes) => controller.enqueue(bytes),
    close: () => controller.close(),
  };
}

function buildEngine(options: {
  ctx?: any;
  openStream: (sessionId: string, since: number | null, signal: AbortSignal) => Promise<Response>;
  retryDelaysMs?: number[];
}) {
  const statuses: any[] = [];
  const testCtx = options.ctx ?? {
    state: "running",
    currentTime: 0,
    sampleRate: 48000,
    destination: {},
    gains: [],
    analysers: [],
    buffers: [],
    sources: [],
    listeners: new Map(),
    createGain: () => ({ gain: { value: 0 }, connect: () => {}, disconnect: () => {} }),
    createAnalyser: () => ({
      fftSize: 0,
      connect: () => {},
      disconnect: () => {},
      getByteFrequencyData: () => {},
    }),
    createBuffer: (ch: number, len: number, sr: number) => {
      const buf: any = {
        channels: [],
        duration: len / sr,
        length: len,
        numberOfChannels: ch,
        sampleRate: sr,
        _channelData: Array.from({ length: ch }, () => new Float32Array(len)),
      };
      buf.getChannelData = (c: number) => buf._channelData[c];
      testCtx.buffers.push(buf);
      return buf;
    },
    createBufferSource: () => {
      const src: any = {
        buffer: null,
        onended: null,
        connect: () => {},
        disconnect: () => {},
        start: () => {},
        stop: () => {},
      };
      testCtx.sources.push(src);
      return src;
    },
    resume: async () => {
      testCtx.state = "running";
    },
    close: async () => {
      testCtx.state = "closed";
    },
    addEventListener: () => {},
    removeEventListener: () => {},
  };
  const engine = new PcmAudioEngine({
    openStream: options.openStream,
    createAudioContext: () => testCtx,
    onStatus: (status) => statuses.push(status),
    retryDelaysMs: options.retryDelaysMs ?? [5, 10, 20],
    statusIntervalMs: 60_000,
  });
  return { engine, statuses, ctx: testCtx };
}

describe("Audio endurance tests", () => {
  const engines: PcmAudioEngine[] = [];

  afterEach(() => {
    for (const engine of engines.splice(0)) engine.destroy();
  });

  function track(engine: PcmAudioEngine): PcmAudioEngine {
    engines.push(engine);
    return engine;
  }

  it("sustains 5 seconds of continuous streaming with regular chunks", async () => {
    const stream = manualStream(0);
    const { engine } = buildEngine({
      openStream: async () => stream.response,
    });
    track(engine);

    engine.start("ses_1");
    await waitFor(() => engine.getPhase() === "streaming");

    // Send 5 seconds of audio in 10 chunks of 0.5s each
    const chunkFrames = 24_000; // 0.5s at 48kHz
    for (let i = 0; i < 10; i += 1) {
      stream.push(pcmBytes(chunkFrames, 2, i * chunkFrames));
      await sleep(50); // simulate network delay between chunks
    }

    await waitFor(() => engine.getStatus().framesReceived >= 240_000);
    expect(engine.getStatus().framesReceived).toBe(240_000);
    expect(engine.getStatus().audible).toBe(true);
    expect(engine.getStatus().underruns).toBe(0);
  });

  it("absorbs burst arrivals without underruns", async () => {
    const stream = manualStream(0);
    const { engine } = buildEngine({
      openStream: async () => stream.response,
    });
    track(engine);

    engine.start("ses_1");
    await waitFor(() => engine.getPhase() === "streaming");

    // Send 2 seconds of audio all at once (burst)
    stream.push(pcmBytes(96_000, 2, 0));
    await waitFor(() => engine.getStatus().framesReceived >= 96_000);
    expect(engine.getStatus().framesReceived).toBe(96_000);
    expect(engine.getStatus().audible).toBe(true);
    expect(engine.getStatus().underruns).toBe(0);
  });

  it("recovers from gap in data arrival", async () => {
    const stream = manualStream(0);
    const { engine } = buildEngine({
      openStream: async () => stream.response,
    });
    track(engine);

    engine.start("ses_1");
    await waitFor(() => engine.getPhase() === "streaming");

    // Send initial data
    stream.push(pcmBytes(48_000, 2, 0));
    await waitFor(() => engine.getStatus().framesReceived >= 48_000);

    // Simulate network gap (no data for 500ms)
    await sleep(500);

    // Send more data
    stream.push(pcmBytes(48_000, 2, 48_000));
    await waitFor(() => engine.getStatus().framesReceived >= 96_000);
    expect(engine.getStatus().framesReceived).toBe(96_000);
    expect(engine.getStatus().audible).toBe(true);
  });

  it("reports measurements correctly", async () => {
    const stream = manualStream(0);
    const { engine } = buildEngine({
      openStream: async () => stream.response,
    });
    track(engine);

    engine.start("ses_1");
    await waitFor(() => engine.getPhase() === "streaming");

    stream.push(pcmBytes(48_000, 2, 0));
    await waitFor(() => engine.getStatus().framesReceived >= 48_000);

    const m = engine.getMeasurements();
    expect(m.read.count).toBeGreaterThan(0);
    expect(m.decode.count).toBeGreaterThan(0);
    expect(m.schedule.count).toBeGreaterThan(0);
    expect(m.buffer.count).toBeGreaterThan(0);
    expect(m.read.mean_ms).toBeGreaterThanOrEqual(0);
    expect(m.decode.mean_ms).toBeGreaterThanOrEqual(0);
    expect(m.schedule.mean_ms).toBeGreaterThanOrEqual(0);
    expect(m.buffer.mean_s).toBeGreaterThanOrEqual(0);
  });
});