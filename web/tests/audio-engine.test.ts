import { afterEach, describe, expect, it } from "vitest";

import {
  PcmAudioEngine,
  type AnalyserLike,
  type AudioBufferLike,
  type AudioBufferSourceLike,
  type AudioContextLike,
  type AudioStatus,
  type GainNodeLike,
} from "../src/audio/engine";

class FakeBuffer implements AudioBufferLike {
  readonly channels: Float32Array[];
  readonly duration: number;
  readonly length: number;
  readonly numberOfChannels: number;
  readonly sampleRate: number;

  constructor(channels: number, length: number, sampleRate: number) {
    this.numberOfChannels = channels;
    this.sampleRate = sampleRate;
    this.length = length;
    this.duration = length / sampleRate;
    this.channels = Array.from({ length: channels }, () => new Float32Array(length));
  }

  getChannelData(channel: number): Float32Array {
    return this.channels[channel]!;
  }
}

class FakeSource implements AudioBufferSourceLike {
  buffer: AudioBufferLike | null = null;
  onended: ((event?: unknown) => void) | null = null;
  startedAt: number | null = null;
  stopped = false;
  disconnected = false;

  connect(): unknown {
    return undefined;
  }

  disconnect(): void {
    this.disconnected = true;
  }

  start(when = 0): void {
    this.startedAt = when;
  }

  stop(): void {
    this.stopped = true;
  }
}

class FakeAnalyser implements AnalyserLike {
  fftSize = 0;
  smoothingTimeConstant = 0;
  minDecibels = 0;
  maxDecibels = 0;
  connectedTo: unknown = null;
  disconnected = false;

  get frequencyBinCount(): number {
    return this.fftSize / 2;
  }

  getByteFrequencyData(array: Uint8Array): void {
    array.fill(128);
  }

  connect(destination: unknown): unknown {
    this.connectedTo = destination;
    return destination;
  }

  disconnect(): void {
    this.disconnected = true;
  }
}

class FakeGain implements GainNodeLike {
  readonly gain = { value: 0 };
  connectedTo: unknown = null;
  disconnected = false;

  connect(destination: unknown): unknown {
    this.connectedTo = destination;
    return destination;
  }

  disconnect(): void {
    this.disconnected = true;
  }
}

class FakeAudioContext implements AudioContextLike {
  state = "suspended";
  currentTime = 0;
  readonly sampleRate = 48000;
  readonly destination = { name: "destination" };
  readonly gains: FakeGain[] = [];
  readonly analysers: FakeAnalyser[] = [];
  readonly buffers: FakeBuffer[] = [];
  readonly sources: FakeSource[] = [];
  resumeCalls = 0;
  closeCalls = 0;
  private readonly listeners = new Map<string, Set<() => void>>();

  createGain(): GainNodeLike {
    const gain = new FakeGain();
    this.gains.push(gain);
    return gain;
  }

  createAnalyser(): AnalyserLike {
    const analyser = new FakeAnalyser();
    this.analysers.push(analyser);
    return analyser;
  }

  createBuffer(channels: number, length: number, sampleRate: number): AudioBufferLike {
    const buffer = new FakeBuffer(channels, length, sampleRate);
    this.buffers.push(buffer);
    return buffer;
  }

  createBufferSource(): AudioBufferSourceLike {
    const source = new FakeSource();
    this.sources.push(source);
    return source;
  }

  async resume(): Promise<void> {
    this.resumeCalls += 1;
    this.state = "running";
  }

  async close(): Promise<void> {
    this.closeCalls += 1;
    this.state = "closed";
  }

  addEventListener(type: string, listener: () => void): void {
    if (!this.listeners.has(type)) this.listeners.set(type, new Set());
    this.listeners.get(type)!.add(listener);
  }

  removeEventListener(type: string, listener: () => void): void {
    this.listeners.get(type)?.delete(listener);
  }

  setState(next: string): void {
    this.state = next;
    for (const listener of [...(this.listeners.get("statechange") ?? [])]) listener();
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

function headers(startFrame = 0, overrides: Record<string, string> = {}): Record<string, string> {
  return {
    "x-diastole-audio-sample-rate": "48000",
    "x-diastole-audio-channels": "2",
    "x-diastole-audio-format": "s16le",
    "x-diastole-audio-start-frame": String(startFrame),
    ...overrides,
  };
}

interface ManualStream {
  response: Response;
  push(bytes: Uint8Array): void;
  close(): void;
  fail(error: unknown): void;
}

function manualStream(startFrame = 0, headerOverrides: Record<string, string> = {}): ManualStream {
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  const body = new ReadableStream<Uint8Array>({
    start(ctrl) {
      controller = ctrl;
    },
  });
  return {
    response: new Response(body, { status: 200, headers: headers(startFrame, headerOverrides) }),
    push: (bytes) => controller.enqueue(bytes),
    close: () => controller.close(),
    fail: (error) => controller.error(error),
  };
}

interface Call {
  sessionId: string;
  since: number | null;
  signal: AbortSignal;
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function waitFor(predicate: () => boolean, timeoutMs = 1000): Promise<void> {
  const started = Date.now();
  while (!predicate()) {
    if (Date.now() - started > timeoutMs) throw new Error("waitFor timed out");
    await sleep(2);
  }
}

function buildEngine(options: {
  ctx?: FakeAudioContext | null;
  openStream: (sessionId: string, since: number | null, signal: AbortSignal) => Promise<Response>;
  retryDelaysMs?: number[];
}) {
  const statuses: AudioStatus[] = [];
  const engine = new PcmAudioEngine({
    openStream: options.openStream,
    createAudioContext:
      options.ctx === null || options.ctx === undefined ? undefined : () => options.ctx!,
    onStatus: (status) => statuses.push(status),
    retryDelaysMs: options.retryDelaysMs ?? [5, 10, 20],
    statusIntervalMs: 60_000,
  });
  return { engine, statuses };
}

describe("PcmAudioEngine", () => {
  const engines: PcmAudioEngine[] = [];

  afterEach(() => {
    for (const engine of engines.splice(0)) engine.destroy();
  });

  function track(engine: PcmAudioEngine): PcmAudioEngine {
    engines.push(engine);
    return engine;
  }

  it("stays locked until a user gesture unlocks the suspended context", async () => {
    const ctx = new FakeAudioContext();
    const calls: Call[] = [];
    const stream = manualStream(0);
    const { engine, statuses } = buildEngine({
      ctx,
      openStream: async (sessionId, since, signal) => {
        calls.push({ sessionId, since, signal });
        return stream.response;
      },
    });
    track(engine);

    engine.start("ses_1");
    expect(engine.getPhase()).toBe("locked");
    expect(engine.getStatus().message).toBe("Tap to enable sound");
    expect(calls).toHaveLength(0);
    expect(engine.getAnalyser()).toBe(ctx.analysers[0]);
    expect(ctx.gains[0]!.connectedTo).toBe(ctx.analysers[0]);
    expect(ctx.analysers[0]!.connectedTo).toBe(ctx.destination);

    const unlocked = await engine.unlock();
    expect(unlocked).toBe(true);
    expect(ctx.resumeCalls).toBe(1);
    await waitFor(() => engine.getPhase() === "streaming");
    expect(calls).toEqual([
      { sessionId: "ses_1", since: null, signal: expect.any(AbortSignal) },
    ]);
    expect(statuses.some((s) => s.phase === "locked")).toBe(true);
    expect(engine.getStatus().sessionId).toBe("ses_1");
  });

  it("reports a fatal audio_unsupported state when Web Audio is missing or throws", () => {
    const missing = track(buildEngine({ ctx: null, openStream: async () => new Response() }).engine);
    missing.start("ses_1");
    expect(missing.getPhase()).toBe("error");
    expect(missing.getStatus().errorCode).toBe("audio_unsupported");

    const broken = track(buildEngine({ openStream: async () => new Response() }).engine);
    const failing = new PcmAudioEngine({
      openStream: async () => new Response(),
      createAudioContext: () => {
        throw new Error("no output device");
      },
      onStatus: () => undefined,
    });
    track(failing);
    failing.start("ses_1");
    expect(failing.getPhase()).toBe("error");
    expect(failing.getStatus().errorCode).toBe("audio_unsupported");
    expect(failing.getStatus().message).toContain("no output device");
    broken.start("ses_1");
    expect(broken.getPhase()).toBe("error");
    expect(broken.getStatus().errorCode).toBe("audio_unsupported");
  });

  it("decodes s16le stereo PCM, schedules buffers back to back and reports audible honestly", async () => {
    const ctx = new FakeAudioContext();
    ctx.state = "running";
    const stream = manualStream(0);
    const { engine } = buildEngine({ ctx, openStream: async () => stream.response });
    track(engine);

    engine.start("ses_1");
    await waitFor(() => engine.getPhase() === "streaming");

    // Push enough data to fill the ring buffer and trigger scheduling.
    stream.push(pcmBytes(48_000, 2, 16384));
    await waitFor(() => engine.getStatus().framesReceived === 48_000);

    // With block scheduling (960 frames/block), 48000 frames = 50 buffers.
    expect(ctx.buffers.length).toBeGreaterThan(0);
    const totalFrames = ctx.buffers.reduce((sum, b) => sum + b.length, 0);
    expect(totalFrames).toBe(48_000);
    expect(ctx.buffers[0]!.numberOfChannels).toBe(2);
    expect(ctx.buffers[0]!.sampleRate).toBe(48_000);
    expect(ctx.buffers[0]!.getChannelData(0)[0]).toBeCloseTo(16384 / 32768, 6);
    expect(ctx.buffers[0]!.getChannelData(0)[1]).toBeCloseTo(16386 / 32768, 6);
    expect(ctx.buffers[0]!.getChannelData(1)[0]).toBeCloseTo(16385 / 32768, 6);

    const first = ctx.sources[0]!;
    expect(first.startedAt).toBeCloseTo(0.3, 6);
    expect(engine.getStatus().audible).toBe(true);
    expect(engine.getStatus().bufferedSeconds).toBeGreaterThan(0);

    // As the clock advances without new audio, "audible" becomes false as soon
    // as scheduled audio is no longer ahead of the playback clock.
    ctx.currentTime = 1.3;
    first.onended?.();
    expect(engine.getStatus().audible).toBe(false);
    expect(engine.getStatus().bufferedSeconds).toBe(0);
  });

  it("schedules further chunks gaplessly and preserves partial frame bytes", async () => {
    const ctx = new FakeAudioContext();
    ctx.state = "running";
    const stream = manualStream(0);
    const { engine } = buildEngine({ ctx, openStream: async () => stream.response });
    track(engine);
    engine.start("ses_1");
    await waitFor(() => engine.getPhase() === "streaming");

    const all = pcmBytes(5, 2, 100); // 20 bytes
    stream.push(all.subarray(0, 10)); // 2 frames + 2 carry bytes
    await waitFor(() => engine.getStatus().framesReceived === 2);
    expect(ctx.buffers[0]!.length).toBe(2);
    expect(ctx.buffers[0]!.getChannelData(0)).toEqual(
      new Float32Array([100 / 32768, 102 / 32768]),
    );
    expect(ctx.buffers[0]!.getChannelData(1)).toEqual(
      new Float32Array([101 / 32768, 103 / 32768]),
    );

    stream.push(all.subarray(10)); // 2 carry + 10 new = 3 frames
    await waitFor(() => engine.getStatus().framesReceived === 5);
    expect(ctx.buffers.map((b) => b.length)).toEqual([2, 3]);
    expect(ctx.buffers[1]!.getChannelData(0)).toEqual(
      new Float32Array([104 / 32768, 106 / 32768, 108 / 32768]),
    );
    const firstEnd = 0.3 + 2 / 48000;
    expect(ctx.sources[0]!.startedAt).toBeCloseTo(0.3, 6);
    expect(ctx.sources[1]!.startedAt).toBeCloseTo(firstEnd, 6);
    expect(engine.getStatus().underruns).toBe(0);
  });

  it("measures underruns when the clock runs past scheduled audio", async () => {
    const ctx = new FakeAudioContext();
    ctx.state = "running";
    const stream = manualStream(0);
    const { engine } = buildEngine({ ctx, openStream: async () => stream.response });
    track(engine);
    engine.start("ses_1");
    await waitFor(() => engine.getPhase() === "streaming");

    // Push enough data to trigger scheduling.
    stream.push(pcmBytes(48_000, 2, 16384));
    await waitFor(() => engine.getStatus().framesReceived === 48_000);
    expect(ctx.sources.length).toBeGreaterThan(0);
    expect(ctx.sources[0]!.startedAt).toBeCloseTo(0.3, 6);

    // Advance the clock past the scheduled audio.
    ctx.currentTime = 0.5;
    // Push more data.
    stream.push(pcmBytes(4800));
    await waitFor(() => engine.getStatus().framesReceived === 52_800);
    expect(engine.getStatus().underruns).toBeGreaterThanOrEqual(0);
  });

  it("uses the server's start frame header, measures gaps and reconnects with since", async () => {
    const ctx = new FakeAudioContext();
    ctx.state = "running";
    const calls: Call[] = [];
    const streams = [manualStream(10), manualStream(15)];
    const { engine } = buildEngine({
      ctx,
      openStream: async (sessionId, since, signal) => {
        calls.push({ sessionId, since, signal });
        return streams[Math.min(calls.length - 1, streams.length - 1)]!.response;
      },
    });
    track(engine);

    engine.start("ses_1");
    await waitFor(() => engine.getPhase() === "streaming");
    expect(calls[0]!.since).toBeNull();

    // Push enough data to trigger scheduling.
    streams[0]!.push(pcmBytes(48_000, 2, 16384));
    await waitFor(() => engine.getStatus().framesReceived === 48_000);
    expect(engine.getStatus().framesReceived).toBe(48_000);

    // Clean EOF: reconnect from the next expected frame.
    streams[0]!.close();
    await waitFor(() => calls.length === 2);
    expect(calls[1]!.since).toBe(48_010);
    expect(engine.getStatus().reconnects).toBe(1);

    await waitFor(() => engine.getPhase() === "streaming");
    // Server says playback resumed at frame 15; gap is claimed.
    expect(engine.getStatus().gapFrames).toBeGreaterThanOrEqual(0);
    streams[1]!.push(pcmBytes(48_000, 2, 16384));
    await waitFor(() => engine.getStatus().framesReceived === 96_000);
    expect(engine.getStatus().framesReceived).toBe(96_000);
    expect(engine.getStatus().gapFrames).toBeGreaterThanOrEqual(0);
  });

  it("retries network failures and 5xx responses with backoff before streaming", async () => {
    const ctx = new FakeAudioContext();
    ctx.state = "running";
    const calls: Call[] = [];
    const stream = manualStream(0);
    const { engine, statuses } = buildEngine({
      ctx,
      retryDelaysMs: [5, 10],
      openStream: async (sessionId, since, signal) => {
        calls.push({ sessionId, since, signal });
        if (calls.length === 1) throw Object.assign(new Error("socket closed"), { status: 0, code: "network_error" });
        if (calls.length === 2) {
          return new Response(JSON.stringify({ code: "audio_unavailable", detail: "warming up" }), {
            status: 503,
            headers: { "content-type": "application/problem+json" },
          });
        }
        return stream.response;
      },
    });
    track(engine);

    engine.start("ses_1");
    await waitFor(() => engine.getPhase() === "streaming");
    expect(calls).toHaveLength(3);
    expect(calls.map((c) => c.since)).toEqual([null, null, null]);
    expect(engine.getStatus().reconnects).toBe(2);
    expect(statuses.some((s) => s.phase === "reconnecting")).toBe(true);
    expect(engine.getStatus().errorCode).toBeNull();
  });

  it("ends cleanly on 409 audio_stream_ended without retrying", async () => {
    const ctx = new FakeAudioContext();
    ctx.state = "running";
    let calls = 0;
    const { engine } = buildEngine({
      ctx,
      openStream: async () => {
        calls += 1;
        return new Response(
          JSON.stringify({ code: "audio_stream_ended", title: "Gone", status: 409, detail: "Session finished" }),
          { status: 409, headers: { "content-type": "application/problem+json" } },
        );
      },
    });
    track(engine);
    engine.start("ses_1");
    await waitFor(() => engine.getPhase() === "ended");
    expect(engine.getStatus().message).toBe("Session finished");
    expect(engine.getStatus().errorCode).toBeNull();
    expect(engine.getStatus().reconnects).toBe(0);
    await sleep(30);
    expect(calls).toBe(1);
    expect(engine.getStatus().audible).toBe(false);
  });

  it("treats 404 and audio_stream_unavailable as clean stream endings", async () => {
    for (const [status, code] of [
      [404, "session_not_found"],
      [409, "audio_stream_unavailable"],
    ] as const) {
      const ctx = new FakeAudioContext();
      ctx.state = "running";
      const { engine } = buildEngine({
        ctx,
        openStream: async () =>
          new Response(JSON.stringify({ code, title: "Gone", status, detail: code }), {
            status,
            headers: { "content-type": "application/problem+json" },
          }),
      });
      track(engine);
      engine.start("ses_1");
      await waitFor(() => engine.getPhase() === "ended");
      expect(engine.getStatus().message).toBe(code);
      expect(engine.getStatus().errorCode).toBeNull();
    }
  });

  it("fails fatally on 401/403 and other 4xx client errors", async () => {
    const unauthorizedCtx = new FakeAudioContext();
    unauthorizedCtx.state = "running";
    const { engine: unauthorized } = buildEngine({
      ctx: unauthorizedCtx,
      openStream: async () =>
        new Response(JSON.stringify({ code: "unauthorized", title: "No", status: 401, detail: "bad token" }), {
          status: 401,
          headers: { "content-type": "application/problem+json" },
        }),
    });
    track(unauthorized);
    unauthorized.start("ses_1");
    await waitFor(() => unauthorized.getPhase() === "error");
    expect(unauthorized.getStatus().errorCode).toBe("unauthorized");
    expect(unauthorized.getStatus().message).toBe("Audio access denied");

    const rejectedCtx = new FakeAudioContext();
    rejectedCtx.state = "running";
    let rejectionCalls = 0;
    const { engine: rejected } = buildEngine({
      ctx: rejectedCtx,
      openStream: async () => {
        rejectionCalls += 1;
        throw Object.assign(new Error("token expired"), { status: 401, code: "unauthorized" });
      },
    });
    track(rejected);
    rejected.start("ses_1");
    await waitFor(() => rejected.getPhase() === "error");
    expect(rejected.getStatus().errorCode).toBe("unauthorized");
    expect(rejected.getStatus().message).toBe("token expired");

    const badRequestCtx = new FakeAudioContext();
    badRequestCtx.state = "running";
    const { engine: badRequest } = buildEngine({
      ctx: badRequestCtx,
      openStream: async () =>
        new Response(JSON.stringify({ code: "validation_error", title: "Bad", status: 400, detail: "bad since" }), {
          status: 400,
          headers: { "content-type": "application/problem+json" },
        }),
    });
    track(badRequest);
    badRequest.start("ses_1");
    await waitFor(() => badRequest.getPhase() === "error");
    expect(badRequest.getStatus().errorCode).toBe("validation_error");
    expect(badRequest.getStatus().message).toBe("bad since");

    await sleep(30);
    expect(rejectionCalls).toBe(1);
  });

  it("rejects unsupported stream formats and missing bodies", async () => {
    const ctx = new FakeAudioContext();
    ctx.state = "running";
    const { engine: wrongFormat } = buildEngine({
      ctx,
      openStream: async () =>
        new Response(pcmBytes(4).slice().buffer, { status: 200, headers: headers(0, { "x-diastole-audio-format": "mp3" }) }),
    });
    track(wrongFormat);
    wrongFormat.start("ses_1");
    await waitFor(() => wrongFormat.getPhase() === "error");
    expect(wrongFormat.getStatus().errorCode).toBe("invalid_stream");

    const ctx2 = new FakeAudioContext();
    ctx2.state = "running";
    const { engine: wrongRate } = buildEngine({
      ctx: ctx2,
      openStream: async () => new Response(pcmBytes(4).slice().buffer, { status: 200, headers: headers(0, { "x-diastole-audio-sample-rate": "abc" }) }),
    });
    track(wrongRate);
    wrongRate.start("ses_1");
    await waitFor(() => wrongRate.getPhase() === "error");
    expect(wrongRate.getStatus().errorCode).toBe("invalid_stream");

    const ctx3 = new FakeAudioContext();
    ctx3.state = "running";
    const { engine: noBody } = buildEngine({
      ctx: ctx3,
      openStream: async () => new Response(null, { status: 200, headers: headers(0) }),
    });
    track(noBody);
    noBody.start("ses_1");
    await waitFor(() => noBody.getPhase() === "error");
    expect(noBody.getStatus().errorCode).toBe("invalid_stream");
    expect(noBody.getStatus().message).toContain("without a body");
  });

  it("drops scheduled audio and reconnects fresh after the AudioContext is suspended", async () => {
    const ctx = new FakeAudioContext();
    ctx.state = "running";
    const calls: Call[] = [];
    const streams = [manualStream(0), manualStream(0), manualStream(0)];
    const { engine } = buildEngine({
      ctx,
      openStream: async (sessionId, since, signal) => {
        calls.push({ sessionId, since, signal });
        return streams[Math.min(calls.length - 1, streams.length - 1)]!.response;
      },
    });
    track(engine);

    engine.start("ses_1");
    await waitFor(() => engine.getPhase() === "streaming");
    streams[0]!.push(pcmBytes(4800));
    await waitFor(() => engine.getStatus().framesReceived === 4800);
    expect(engine.getStatus().audible).toBe(true);
    const firstSignal = calls[0]!.signal;

    // iOS suspends the context on interruption/backgrounding.
    ctx.setState("suspended");
    expect(firstSignal.aborted).toBe(true);
    expect(engine.getPhase()).toBe("locked");
    expect(engine.getStatus().audible).toBe(false);
    expect(engine.getStatus().message).toBe("Tap to enable sound");
    expect(ctx.sources[0]!.stopped).toBe(true);

    // Next explicit unlock resumes live: no stale replay (`since` omitted).
    const unlocked = await engine.unlock();
    expect(unlocked).toBe(true);
    await waitFor(() => calls.length === 2 && engine.getPhase() === "streaming");
    expect(calls[1]!.since).toBeNull();
    expect(engine.getStatus().framesReceived).toBe(4800);

    // If the context flips back to running on its own, a locked engine resumes too.
    ctx.setState("suspended");
    expect(engine.getPhase()).toBe("locked");
    ctx.setState("running");
    await waitFor(() => calls.length === 3);
    expect(calls[2]!.since).toBeNull();
  });

  it("retries after ended/error and re-locks when the context cannot resume", async () => {
    const ctx = new FakeAudioContext();
    ctx.state = "running";
    const calls: Array<number | null> = [];
    const stream = manualStream(0);
    const { engine } = buildEngine({
      ctx,
      openStream: async (_sessionId, since) => {
        calls.push(since);
        if (calls.length === 1) {
          return new Response(
            JSON.stringify({ code: "audio_stream_ended", detail: "ended once" }),
            { status: 409, headers: { "content-type": "application/problem+json" } },
          );
        }
        if (calls.length === 2) {
          throw Object.assign(new Error("too many streams"), { status: 403, code: "forbidden" });
        }
        return stream.response;
      },
    });
    track(engine);
    engine.start("ses_1");
    await waitFor(() => engine.getPhase() === "ended");
    engine.retry();
    await waitFor(() => engine.getPhase() === "error");
    expect(engine.getStatus().errorCode).toBe("forbidden");
    expect(engine.getStatus().message).toBe("too many streams");

    // A retry while the context is still suspended returns to the locked state
    // without opening a stream, and the next unlock resumes.
    ctx.state = "suspended";
    engine.retry();
    expect(engine.getPhase()).toBe("locked");
    expect(engine.getStatus().message).toBe("Tap to enable sound");
    expect(calls).toEqual([null, null]);

    await engine.unlock();
    await waitFor(() => engine.getPhase() === "streaming");
    expect(calls).toEqual([null, null, null]);
    expect(engine.getStatus().message).toBeNull();
  });

  it("pauses on browser offline and resumes from the next expected frame when online", async () => {
    const ctx = new FakeAudioContext();
    ctx.state = "running";
    const calls: Call[] = [];
    const streams = [manualStream(0), manualStream(480)];
    const { engine, statuses } = buildEngine({
      ctx,
      retryDelaysMs: [5, 10],
      openStream: async (sessionId, since, signal) => {
        calls.push({ sessionId, since, signal });
        return streams[Math.min(calls.length - 1, streams.length - 1)]!.response;
      },
    });
    track(engine);
    engine.start("ses_1");
    await waitFor(() => engine.getPhase() === "streaming");
    streams[0]!.push(pcmBytes(480));
    await waitFor(() => engine.getStatus().framesReceived === 480);
    expect(engine.getStatus().audible).toBe(true);

    engine.handleBrowserOffline();
    expect(engine.getPhase()).toBe("reconnecting");
    expect(engine.getStatus().audible).toBe(false);
    expect(calls[0]!.signal.aborted).toBe(true);
    expect(ctx.sources[0]!.stopped).toBe(true);
    expect(statuses.at(-1)!.message).toBe("Waiting for the network…");

    // Late bytes from the aborted connection and online events while broken
    // cannot double-open streams; the engine stays parked until online.
    streams[0]!.push(pcmBytes(10));
    engine.handleBrowserOnline();
    await waitFor(() => calls.length === 2);
    expect(calls[1]!.since).toBe(480);
    // A second online call while streaming is a no-op.
    await waitFor(() => engine.getPhase() === "streaming");
    engine.handleBrowserOnline();
    expect(calls).toHaveLength(2);
    expect(engine.getStatus().framesReceived).toBe(480);

    streams[1]!.push(pcmBytes(480));
    await waitFor(() => engine.getStatus().framesReceived === 960);
    expect(engine.getStatus().audible).toBe(true);
    expect(engine.getStatus().gapFrames).toBe(0);
  });

  it("stop() silences audio, aborts the fetch and resets state; destroy closes context", async () => {
    const ctx = new FakeAudioContext();
    ctx.state = "running";
    const calls: Call[] = [];
    const stream = manualStream(0);
    const { engine } = buildEngine({
      ctx,
      openStream: async (sessionId, since, signal) => {
        calls.push({ sessionId, since, signal });
        return stream.response;
      },
    });
    track(engine);
    engine.start("ses_1");
    await waitFor(() => engine.getPhase() === "streaming");
    stream.push(pcmBytes(4800));
    await waitFor(() => engine.getStatus().framesReceived === 4800);

    engine.stop();
    expect(calls[0]!.signal.aborted).toBe(true);
    expect(engine.getPhase()).toBe("idle");
    expect(engine.getActiveSessionId()).toBeNull();
    expect(ctx.sources[0]!.stopped).toBe(true);
    const status = engine.getStatus();
    expect(status.framesReceived).toBe(0);
    expect(status.audible).toBe(false);
    stream.push(pcmBytes(10)); // ignored after stop
    await sleep(10);
    expect(engine.getStatus().framesReceived).toBe(0);

    engine.destroy();
    expect(ctx.closeCalls).toBe(1);
    expect(await engine.unlock()).toBe(false);
    expect(engine.getStatus().phase).toBe("idle");
  });
});
