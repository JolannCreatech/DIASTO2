/**
 * Browser playback for server-generated PCM.
 *
 * The server streams final processed audio as raw signed 16-bit little-endian
 * PCM (`application/x-diastole-pcm`, default 48 kHz stereo) from
 * `GET /api/v1/sessions/{id}/audio`.
 *
 * Design notes
 * ------------
 * - AudioContext is created/resumed inside a user gesture (`unlock()`), which
 *   Safari/iOS require.  While locked we do not pull bytes from the server.
 * - Chunks are decoded into AudioBuffers and scheduled back-to-back on the
 *   AudioContext clock with a small jitter lead, so playback duration is exact
 *   (no timer drift) and has no per-chunk JS callback on the audio thread.
 * - A network drop or clean server EOF (server ends the stream when a session
 *   finishes) reconnects with `since=<next expected frame>`.  The server
 *   replays from its bounded backlog; the response header
 *   `X-Diastole-Audio-Start-Frame` tells us where playback actually resumed,
 *   so any gap beyond the backlog is measured and reported, never hidden.
 * - If the AudioContext is suspended mid-stream (iOS interruption, tab
 *   backgrounding), the fetch is aborted and buffered future audio is dropped.
 *   After the next unlock playback resumes live (`since` omitted) instead of
 *   replaying stale frames.
 * - "audible" is only true when the AudioContext is actually running, PCM is
 *   streaming, and scheduled audio is still ahead of `currentTime`.
 */

import PcmRingBuffer from "./ring-buffer";

export type AudioPhase =
  | "idle"
  | "locked"
  | "buffering"
  | "streaming"
  | "reconnecting"
  | "ended"
  | "error";

export interface AudioStatus {
  phase: AudioPhase;
  sessionId: string | null;
  sampleRate: number | null;
  channels: number | null;
  /** True only while the context runs and scheduled audio is ahead of now. */
  audible: boolean;
  bufferedSeconds: number;
  underruns: number;
  reconnects: number;
  framesReceived: number;
  gapFrames: number;
  message: string | null;
  errorCode: string | null;
}

export interface AudioParamLike {
  value: number;
  setValueAtTime?(value: number, startTime: number): unknown;
  setTargetAtTime?(target: number, startTime: number, timeConstant: number): unknown;
}

export interface AudioNodeLike {
  connect(destination: never): unknown;
  disconnect(): void;
}

export interface GainNodeLike {
  readonly gain: AudioParamLike;
  connect(destination: unknown): unknown;
  disconnect(): void;
}

export interface AudioBufferLike {
  readonly duration: number;
  readonly numberOfChannels: number;
  readonly sampleRate: number;
  getChannelData(channel: number): Float32Array;
}

export interface AudioBufferSourceLike {
  buffer: AudioBufferLike | null;
  onended: ((event?: unknown) => void) | null;
  connect(destination: unknown): unknown;
  disconnect(): void;
  start(when?: number): void;
  stop(when?: number): void;
}

export interface AnalyserLike {
  fftSize: number;
  readonly frequencyBinCount: number;
  smoothingTimeConstant: number;
  minDecibels: number;
  maxDecibels: number;
  getByteFrequencyData(array: Uint8Array): void;
  connect(destination: unknown): unknown;
  disconnect(): void;
}

export interface AudioContextLike {
  readonly state: string;
  readonly currentTime: number;
  readonly sampleRate?: number;
  readonly destination: unknown;
  createGain(): GainNodeLike;
  createAnalyser(): AnalyserLike;
  createBuffer(numberOfChannels: number, length: number, sampleRate: number): AudioBufferLike;
  createBufferSource(): AudioBufferSourceLike;
  resume(): Promise<void>;
  close?(): Promise<void>;
  addEventListener?(type: string, listener: () => void): void;
  removeEventListener?(type: string, listener: () => void): void;
}

export interface AudioEngineOptions {
  openStream(
    sessionId: string,
    since: number | null,
    signal: AbortSignal,
  ): Promise<Response>;
  /** Injected in tests; defaults to the browser's AudioContext constructor. */
  createAudioContext?: () => AudioContextLike;
  onStatus: (status: AudioStatus) => void;
  /** Delay schedule for reconnects; index is the retry attempt. */
  retryDelaysMs?: number[];
  startLeadSeconds?: number;
  underrunLeadSeconds?: number;
  minLeadSeconds?: number;
  statusIntervalMs?: number;
}

const DEFAULT_RETRY_DELAYS = [400, 900, 1800, 3200, 5000];
const PCM_FORMAT = "s16le";
const MAX_CHANNELS = 8;

// Client-side PCM ring buffer capacity: 2 seconds of stereo 48 kHz audio.
// This decouples network arrival jitter from audio consumption.
const CLIENT_BUFFER_FRAMES = 96_000; // 2.0 s @ 48 kHz
// Scheduling block size: how many frames to schedule at once (20 ms @ 48 kHz).
const SCHEDULE_BLOCK_FRAMES = 960; // 0.02 s @ 48 kHz

function errorMessage(error: unknown): string {
  if (error instanceof Error && error.message) return error.message;
  return String(error);
}

function round3(v: number): number {
  return Math.round(v * 1000) / 1000;
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

export class PcmAudioEngine {
  private readonly openStream: AudioEngineOptions["openStream"];
  private readonly createAudioContext?: () => AudioContextLike;
  private readonly onStatus: (status: AudioStatus) => void;
  private readonly retryDelaysMs: number[];
  private readonly startLeadSeconds: number;
  private readonly underrunLeadSeconds: number;
  private readonly minLeadSeconds: number;
  private readonly statusIntervalMs: number;

  private ctx: AudioContextLike | null = null;
  private inputGain: GainNodeLike | null = null;
  private analyser: AnalyserLike | null = null;
  private destroyed = false;

  private sessionId: string | null = null;
  private generation = 0;
  private phase: AudioPhase = "idle";
  private abort: AbortController | null = null;
  private readonly sources = new Set<AudioBufferSourceLike>();
  private nextPlayTime = 0;
  private nextFrame: number | null = null;
  private frameBase = 0;
  private framesOnConnection = 0;

  private sampleRate: number | null = null;
  private channels: number | null = null;
  // Client-side PCM ring buffer: decouples network arrival from audio playback.
  private _pcmBuffer: PcmRingBuffer | null = null;
  // When true, enough audio has been pre-buffered to start playback.
  private _primed = false;
  private underruns = 0;
  private reconnects = 0;
  private framesReceived = 0;
  private gapFrames = 0;
  private message: string | null = null;
  private errorCode: string | null = null;

  private statusTimer: ReturnType<typeof setInterval> | null = null;
  private _schedulingTimer: ReturnType<typeof setInterval> | null = null;
  private lastFingerprint = "";
  private readonly stateListener = (): void => this.onContextStateChange();

  // -- client-side audio chain measurements ---
  private _readStart = 0;
  private _readDurations: number[] = [];
  private _decodeDurations: number[] = [];
  private _scheduleDurations: number[] = [];
  private _bufferLevels: number[] = [];
  private _underrunEvents: number[] = [];
  private _prevUnderruns = 0;
  private _maxBufferLevels = 50;

  constructor(options: AudioEngineOptions) {
    this.openStream = options.openStream;
    this.createAudioContext = options.createAudioContext;
    this.onStatus = options.onStatus;
    this.retryDelaysMs = options.retryDelaysMs ?? DEFAULT_RETRY_DELAYS;
this.startLeadSeconds = options.startLeadSeconds ?? 0.3;
    this.underrunLeadSeconds = options.underrunLeadSeconds ?? 0.3;
    this.minLeadSeconds = options.minLeadSeconds ?? 0.05;
    this.statusIntervalMs = options.statusIntervalMs ?? 200;
  }

  getAnalyser(): AnalyserLike | null {
    return this.analyser;
  }

  getActiveSessionId(): string | null {
    return this.sessionId;
  }

  getPhase(): AudioPhase {
    return this.phase;
  }

  getStatus(): AudioStatus {
    const { audible, buffered } = this.computeAudible();
    return {
      phase: this.phase,
      sessionId: this.sessionId,
      sampleRate: this.sampleRate,
      channels: this.channels,
      audible,
      bufferedSeconds: Math.round(buffered * 1000) / 1000,
      underruns: this.underruns,
      reconnects: this.reconnects,
      framesReceived: this.framesReceived,
      gapFrames: this.gapFrames,
      message: this.message,
      errorCode: this.errorCode,
    };
  }

  /** Client-side audio chain measurements for diagnostics. */
  getMeasurements(): {
    read: { mean_ms: number; p95_ms: number; max_ms: number; count: number };
    decode: { mean_ms: number; p95_ms: number; max_ms: number; count: number };
    schedule: { mean_ms: number; p95_ms: number; max_ms: number; count: number };
    buffer: { mean_s: number; min_s: number; max_s: number; count: number };
    underruns: { events: number[]; count: number };
  } {
    const mean = (arr: number[]): number =>
      arr.length === 0 ? 0 : arr.reduce((a, b) => a + b, 0) / arr.length;
    const p95 = (arr: number[]): number => {
      if (arr.length === 0) return 0;
      const s = [...arr].sort((a, b) => a - b);
      const idx = Math.min(Math.floor(s.length * 0.95), s.length - 1);
      return s[idx] ?? 0;
    };
    const max = (arr: number[]): number =>
      arr.length === 0 ? 0 : Math.max(...arr);
    const bufMean = mean(this._bufferLevels);
    const bufMin =
      this._bufferLevels.length === 0 ? 0 : Math.min(...this._bufferLevels);
    const bufMax = max(this._bufferLevels);

    return {
      read: {
        mean_ms: round3(mean(this._readDurations)),
        p95_ms: round3(p95(this._readDurations)),
        max_ms: round3(max(this._readDurations)),
        count: this._readDurations.length,
      },
      decode: {
        mean_ms: round3(mean(this._decodeDurations)),
        p95_ms: round3(p95(this._decodeDurations)),
        max_ms: round3(max(this._decodeDurations)),
        count: this._decodeDurations.length,
      },
      schedule: {
        mean_ms: round3(mean(this._scheduleDurations)),
        p95_ms: round3(p95(this._scheduleDurations)),
        max_ms: round3(max(this._scheduleDurations)),
        count: this._scheduleDurations.length,
      },
      buffer: {
        mean_s: round3(bufMean),
        min_s: round3(bufMin),
        max_s: round3(bufMax),
        count: this._bufferLevels.length,
      },
      underruns: {
        events: this._underrunEvents,
        count: this.underruns,
      },
    };
  }

  private _resetMeasurements(): void {
    this._readDurations = [];
    this._decodeDurations = [];
    this._scheduleDurations = [];
    this._bufferLevels = [];
    this._underrunEvents = [];
    this._prevUnderruns = 0;
  }

  /**
   * Create/resume the AudioContext.  Call synchronously from a click/tap
   * handler so Safari treats it as a user gesture.
   */
  async unlock(): Promise<boolean> {
    if (this.destroyed) return false;
    if (!this.ensureContext()) return false;
    const ctx = this.ctx!;
    if (ctx.state !== "running") {
      try {
        await ctx.resume();
      } catch {
        // Stay locked; the user can tap again.
      }
    }
    if (ctx.state === "running" && this.sessionId && this.phase === "locked") {
      this.beginStream(null);
    }
    this.emitStatus(true);
    return ctx.state === "running";
  }

  /** Begin streaming (or resume waiting) for a session. */
  start(sessionId: string): void {
    if (this.destroyed) return;
    this.generation += 1;
    this.abortCurrent();
    this.clearSources();
    this.stopStatusTicker();
    this.sessionId = sessionId;
    this.nextFrame = null;
    this.frameBase = 0;
    this.framesOnConnection = 0;
    this.sampleRate = null;
    this.channels = null;
    this.underruns = 0;
    this.reconnects = 0;
    this.framesReceived = 0;
    this.gapFrames = 0;
    this.message = null;
    this.errorCode = null;
    this.lastFingerprint = "";
    this._resetMeasurements();

    // Create the client-side PCM ring buffer to decouple network arrival
    // from audio playback.
    this._pcmBuffer = new PcmRingBuffer(CLIENT_BUFFER_FRAMES, 2);

    if (!this.ensureContext()) return;
    const ctx = this.ctx!;
    if (ctx.state === "running") {
      this.beginStream(null);
    } else {
      this.phase = "locked";
      this.message = "Tap to enable sound";
      this.emitStatus(true);
    }
  }

  /** Retry after a playback error or ended stream while the session is live. */
  retry(): void {
    if (this.destroyed || !this.sessionId) return;
    if (this.phase !== "error" && this.phase !== "ended") return;
    const hadContext = this.ctx !== null;
    this.message = null;
    this.errorCode = null;
    this.nextPlayTime = 0;
    const ready = hadContext ? this.ctx?.state === "running" : this.ensureContext() && this.ctx?.state === "running";
    if (ready && this.ctx) {
      this.beginStream(null);
    } else if (this.ctx) {
      this.phase = "locked";
      this.message = "Tap to enable sound";
      this.emitStatus(true);
    }
  }

  /**
   * Browser lost connectivity: stop pulling bytes and drop scheduled audio so
   * the UI reports reconnecting instead of claiming live sound.  Resuming is
   * driven by `handleBrowserOnline()` or by tapping the unlock button.
   */
  handleBrowserOffline(): void {
    if (this.destroyed || !this.sessionId) return;
    if (
      this.phase !== "streaming" &&
      this.phase !== "buffering" &&
      this.phase !== "reconnecting"
    ) {
      return;
    }
    this.generation += 1;
    this.abortCurrent();
    this.clearSources();
    this.stopStatusTicker();
    this.nextPlayTime = 0;
    this.phase = "reconnecting";
    this.message = "Waiting for the network…";
    this.emitStatus(true);
  }

  /** Browser regained connectivity: resume from the next expected frame. */
  handleBrowserOnline(): void {
    if (this.destroyed || !this.sessionId) return;
    if (this.phase !== "reconnecting") return;
    const ctx = this.ctx;
    if (!ctx || ctx.state !== "running") {
      if (ctx) this.lockAndAbort();
      return;
    }
    this.beginStream(this.nextFrame);
  }

  /** Stop streaming and silence scheduled audio; keeps the context unlocked. */
  stop(): void {
    this.generation += 1;
    this.sessionId = null;
    this.abortCurrent();
    this.clearSources();
    this.stopStatusTicker();
    this.stopSchedulingTimer();
    this.nextPlayTime = 0;
    this.nextFrame = null;
    this.frameBase = 0;
    this.framesOnConnection = 0;
    this.sampleRate = null;
    this.channels = null;
    this.underruns = 0;
    this.reconnects = 0;
    this.framesReceived = 0;
    this.gapFrames = 0;
    this.message = null;
    this.errorCode = null;
    this.phase = "idle";
    this.emitStatus(true);
  }

  destroy(): void {
    if (this.destroyed) return;
    this.stop();
    this.destroyed = true;
    if (this.ctx) {
      this.ctx.removeEventListener?.("statechange", this.stateListener);
      try {
        void this.ctx.close?.();
      } catch {
        // Ignore close failures.
      }
    }
    this.ctx = null;
    this.inputGain = null;
    this.analyser = null;
    this.lastFingerprint = "";
  }

  // -- internals ---------------------------------------------------------

  private ensureContext(): boolean {
    if (this.ctx) return true;
    if (!this.createAudioContext) {
      this.phase = "error";
      this.errorCode = "audio_unsupported";
      this.message = "Web Audio is not supported in this browser";
      this.emitStatus(true);
      return false;
    }
    try {
      const ctx = this.createAudioContext();
      const gain = ctx.createGain();
      try {
        gain.gain.value = 1;
      } catch {
        // Some minimal contexts keep gain.value read-only; unity is default.
      }
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 1024;
      analyser.smoothingTimeConstant = 0.78;
      analyser.minDecibels = -90;
      analyser.maxDecibels = -10;
      gain.connect(analyser);
      analyser.connect(ctx.destination);
      ctx.addEventListener?.("statechange", this.stateListener);
      this.ctx = ctx;
      this.inputGain = gain;
      this.analyser = analyser;
      return true;
    } catch (error) {
      this.phase = "error";
      this.errorCode = "audio_unsupported";
      this.message = `Audio output unavailable: ${errorMessage(error)}`;
      this.emitStatus(true);
      return false;
    }
  }

  private onContextStateChange(): void {
    const ctx = this.ctx;
    if (!ctx || !this.sessionId) return;
    if (ctx.state !== "running") {
      if (
        this.phase === "streaming" ||
        this.phase === "buffering" ||
        this.phase === "reconnecting"
      ) {
        this.lockAndAbort();
      }
    } else if (this.phase === "locked") {
      // Context came back without an explicit unlock (e.g. another gesture).
      this.beginStream(null);
    }
  }

  private lockAndAbort(): void {
    this.generation += 1;
    this.abortCurrent();
    this.clearSources();
    this.stopStatusTicker();
    this.stopSchedulingTimer();
    this.nextPlayTime = 0;
    this.nextFrame = null;
    this.frameBase = 0;
    this.framesOnConnection = 0;
    this.phase = "locked";
    this.message = "Tap to enable sound";
    this.errorCode = null;
    this.emitStatus(true);
  }

  private beginStream(since: number | null): void {
    if (!this.sessionId || !this.ctx || this.ctx.state !== "running") return;
    this.generation += 1;
    const generation = this.generation;
    this.abortCurrent();
    this.phase = "buffering";
    this.message = null;
    this.errorCode = null;
    this.emitStatus(true);
    this.ensureStatusTicker();
    this._ensureSchedulingTimer();
    void this.runLoop(generation, since);
  }

  private async runLoop(generation: number, initialSince: number | null): Promise<void> {
    let since = initialSince;
    let retryIndex = 0;
    const sessionId = this.sessionId;
    if (!sessionId) return;

    for (;;) {
      if (generation !== this.generation || !this.sessionId) return;
      const ctx = this.ctx;
      if (!ctx) return;
      if (ctx.state !== "running") {
        this.lockAndAbort();
        return;
      }

      const controller = new AbortController();
      this.abort = controller;

      let response: Response;
      try {
        response = await this.openStream(sessionId, since, controller.signal);
      } catch (error) {
        if (generation !== this.generation) return;
        if (this.phase === "locked") return;
        if (error instanceof DOMException && error.name === "AbortError" && generation !== this.generation) {
          return;
        }
        const code =
          error && typeof error === "object" && "code" in error && typeof error.code === "string"
            ? error.code
            : "network_error";
        const status =
          error && typeof error === "object" && "status" in error && typeof error.status === "number"
            ? error.status
            : 0;
        if (code === "unauthorized" || (status >= 400 && status < 500 && status !== 408 && status !== 429)) {
          this.fail(code, errorMessage(error));
          return;
        }
        retryIndex = await this.waitBeforeRetry(generation, retryIndex);
        if (retryIndex < 0) return;
        since = this.nextFrame;
        continue;
      }

      if (generation !== this.generation) {
        void response.body?.cancel?.().catch(() => undefined);
        return;
      }
      if (this.phase === "locked") {
        void response.body?.cancel?.().catch(() => undefined);
        return;
      }

      if (!response.ok) {
        const failure = await this.describeHttpFailure(response);
        if (failure.end) {
          this.finishEnded(failure.detail);
          return;
        }
        if (failure.fatal) {
          this.fail(failure.code, failure.detail);
          return;
        }
        retryIndex = await this.waitBeforeRetry(generation, retryIndex);
        if (retryIndex < 0) return;
        since = this.nextFrame;
        continue;
      }

      const format = response.headers.get("x-diastole-audio-format")?.trim().toLowerCase();
      const rateHeader = response.headers.get("x-diastole-audio-sample-rate");
      const channelsHeader = response.headers.get("x-diastole-audio-channels");
      const startHeader = response.headers.get("x-diastole-audio-start-frame");
      const sampleRate = Number(rateHeader);
      const channels = Number(channelsHeader);
      if (
        (format && format !== PCM_FORMAT) ||
        !Number.isFinite(sampleRate) ||
        sampleRate <= 0 ||
        !Number.isInteger(channels) ||
        channels <= 0 ||
        channels > MAX_CHANNELS
      ) {
        void response.body?.cancel?.().catch(() => undefined);
        this.fail("invalid_stream", "The audio stream sent an unsupported format");
        return;
      }
      let startFrame = Number(startHeader);
      if (!Number.isFinite(startFrame) || startFrame < 0) {
        startFrame = since ?? 0;
      }
      startFrame = Math.floor(startFrame);
      if (since !== null && startFrame > since) {
        this.gapFrames += startFrame - since;
      }

      retryIndex = 0;
      this.sampleRate = sampleRate;
      this.channels = channels;
      this.frameBase = startFrame;
      this.framesOnConnection = 0;
      this.nextFrame = startFrame;
      this.phase = "streaming";
      this.message = null;
      this.errorCode = null;
      this.emitStatus(true);

      let reader: ReadableStreamDefaultReader<Uint8Array>;
      try {
        const bodyReader = response.body?.getReader();
        if (!bodyReader) {
          this.fail("invalid_stream", "The audio stream ended without a body");
          return;
        }
        reader = bodyReader;
      } catch {
        void response.body?.cancel?.().catch(() => undefined);
        this.fail("invalid_stream", "The audio stream could not be read");
        return;
      }

      let carry: Uint8Array = new Uint8Array(0);
      try {
        for (;;) {
          if (generation !== this.generation || !this.sessionId) {
            void reader.cancel().catch(() => undefined);
            return;
          }
          if (!this.ctx || this.ctx.state !== "running") {
            void reader.cancel().catch(() => undefined);
            this.lockAndAbort();
            return;
          }
          this._readStart = performance.now();
          const { done, value } = await reader.read();
          const readDur = performance.now() - this._readStart;
          this._readDurations.push(readDur);
          if (this._readDurations.length > this._maxBufferLevels) {
            this._readDurations.shift();
          }
          if (generation !== this.generation) {
            void reader.cancel().catch(() => undefined);
            return;
          }
          if (done) break;
          if (value && value.length > 0) {
            carry = this.consume(value, carry, sampleRate, channels, generation);
          }
        }
      } catch {
        // Network drop or reader cancellation; handled below as a reconnect.
      }

      if (generation !== this.generation) return;
      if (this.getPhase() === "locked") return;
      // Either the network dropped or the server closed the body.  The stream
      // is resumable from the next frame; a finished session answers
      // 409 audio_stream_ended and we end cleanly on the next try.
      retryIndex = await this.waitBeforeRetry(generation, retryIndex);
      if (retryIndex < 0) return;
      since = this.nextFrame;
    }
  }

  private async waitBeforeRetry(generation: number, retryIndex: number): Promise<number> {
    if (generation !== this.generation) return -1;
    this.phase = "reconnecting";
    this.message = "Reconnecting audio…";
    this.emitStatus(true);
    this.reconnects += 1;
    const delay =
      this.retryDelaysMs[Math.min(retryIndex, this.retryDelaysMs.length - 1)] ?? 1000;
    retryIndex += 1;
    await sleep(delay);
    if (generation !== this.generation || !this.sessionId) return -1;
    if (!this.ctx || this.ctx.state !== "running") {
      this.lockAndAbort();
      return -1;
    }
    return retryIndex;
  }

  private async describeHttpFailure(response: Response): Promise<{
    end: boolean;
    fatal: boolean;
    code: string;
    detail: string;
  }> {
    let code = `http_${response.status}`;
    let detail = response.statusText || `HTTP ${response.status}`;
    try {
      const contentType = response.headers.get("content-type") ?? "";
      if (contentType.includes("json")) {
        const data = (await response.json()) as { code?: string; detail?: string; title?: string };
        if (typeof data.code === "string") code = data.code;
        detail = data.detail || data.title || detail;
      }
    } catch {
      // Keep the generic message.
    }
    if (
      response.status === 409 ||
      response.status === 404 ||
      code === "audio_stream_ended" ||
      code === "audio_stream_unavailable" ||
      code === "session_not_found"
    ) {
      return { end: true, fatal: false, code, detail: detail || "Session audio ended" };
    }
    if (response.status === 401 || response.status === 403 || code === "unauthorized") {
      return { end: false, fatal: true, code: "unauthorized", detail: "Audio access denied" };
    }
    if (response.status === 408 || response.status === 429 || response.status >= 500) {
      return { end: false, fatal: false, code, detail };
    }
    return { end: false, fatal: true, code, detail };
  }

  private consume(
    value: Uint8Array,
    carry: Uint8Array,
    sampleRate: number,
    channels: number,
    generation: number,
  ): Uint8Array {
    let combined: Uint8Array;
    if (carry.length === 0) {
      combined = value;
    } else {
      combined = new Uint8Array(carry.length + value.length);
      combined.set(carry, 0);
      combined.set(value, carry.length);
    }
    const frameBytes = channels * 2;
    const usable = Math.floor(combined.length / frameBytes) * frameBytes;
    const rest = new Uint8Array(combined.length - usable);
    rest.set(combined.subarray(usable));
    if (usable > 0) {
      this._writeToPcmBuffer(combined.subarray(0, usable), sampleRate, channels, generation);
      // Try to drain the ring buffer and schedule audio for playback.
      this._drainBuffer(generation);
    }
    return rest;
  }

  /**
   * Decode PCM bytes and write the interleaved samples into the client-side
   * ring buffer.  This decouples network arrival from audio scheduling.
   */
  private _writeToPcmBuffer(
    bytes: Uint8Array,
    sampleRate: number,
    channels: number,
    generation: number,
  ): void {
    if (generation !== this.generation) return;
    if (!this._pcmBuffer) return;

    const decodeT0 = performance.now();
    const frameBytes = channels * 2;
    const frames = Math.floor(bytes.length / frameBytes);
    if (frames <= 0) return;

    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    // Build an interleaved Float32Array (L, R, L, R, ...)
    const interleaved = new Float32Array(frames * channels);
    for (let frame = 0; frame < frames; frame += 1) {
      for (let channel = 0; channel < channels; channel += 1) {
        const offset = channel * 2 + frame * frameBytes;
        interleaved[frame * channels + channel] = view.getInt16(offset, true) / 32768;
      }
    }

    const decodeDur = performance.now() - decodeT0;
    this._decodeDurations.push(decodeDur);
    if (this._decodeDurations.length > this._maxBufferLevels) {
      this._decodeDurations.shift();
    }

    const written = this._pcmBuffer.write(interleaved);
    this.framesReceived += written;
  }

  /**
   * Read from the client-side PCM ring buffer and schedule audio for playback.
   * Called whenever new data arrives or on a timer tick.
   */
  private _drainBuffer(generation: number): void {
    if (generation !== this.generation) return;
    if (!this._pcmBuffer || !this.ctx || !this.inputGain || this.ctx.state !== "running") return;

    // Initialize nextPlayTime on first drain.
    if (this.nextPlayTime === 0) {
      const now = this.ctx.currentTime;
      this.nextPlayTime = now + this.startLeadSeconds;
      }


    // Drain as many full blocks as we can from the ring buffer.
    while (this._pcmBuffer.available >= SCHEDULE_BLOCK_FRAMES) {
      const block = this._pcmBuffer.read(SCHEDULE_BLOCK_FRAMES);
      if (block.underrun) break;

      this._scheduleBlock(block.samples, SCHEDULE_BLOCK_FRAMES, this._pcmBuffer.channels, generation);
    }

    // Schedule any remaining partial block.
    if (this._pcmBuffer.available > 0) {
      const remaining = this._pcmBuffer.available;
      const block = this._pcmBuffer.read(remaining);
      this._scheduleBlock(block.samples, remaining, this._pcmBuffer.channels, generation);
    }
  }

  /**
   * Schedule one block of interleaved PCM samples for playback.
   * Splits into per-channel Float32Arrays and creates an AudioBufferSourceNode.
   */
  private _scheduleBlock(
    interleaved: Float32Array,
    frames: number,
    channels: number,
    generation: number,
  ): void {
    if (generation !== this.generation) return;
    const ctx = this.ctx;
    if (!ctx || !this.inputGain || ctx.state !== "running") return;

    const scheduleT0 = performance.now();

    // Split interleaved into per-channel arrays.
    const channelData: Float32Array[] = [];
    for (let channel = 0; channel < channels; channel += 1) {
      const samples = new Float32Array(frames);
      for (let frame = 0; frame < frames; frame += 1) {
        samples[frame] = interleaved[frame * channels + channel] as number;
      }
      channelData.push(samples);
    }

    const bufferSampleRate = 48000;
    let buffer: AudioBufferLike;
    try {
      buffer = ctx.createBuffer(channelData.length, frames, bufferSampleRate);
      for (let channel = 0; channel < channelData.length; channel += 1) {
        buffer.getChannelData(channel).set(channelData[channel]!);
      }
    } catch (error) {
      this.fail("audio_error", `Could not create audio buffer: ${errorMessage(error)}`);
      return;
    }

    let now: number;
    try {
      now = ctx.currentTime;
    } catch (error) {
      this.fail("audio_error", `Audio clock unavailable: ${errorMessage(error)}`);
      return;
    }

    // Record buffer level BEFORE scheduling this chunk
    const bufferedBefore = Math.max(0, this.nextPlayTime - now);
    this._bufferLevels.push(bufferedBefore);
    if (this._bufferLevels.length > this._maxBufferLevels) {
      this._bufferLevels.shift();
    }

    if (this.nextPlayTime < now + this.minLeadSeconds) {
      if (this.nextPlayTime > 0 && now > this.nextPlayTime + 0.02) {
        this.underruns += 1;
        this._underrunEvents.push(now);
        if (this._underrunEvents.length > this._maxBufferLevels) {
          this._underrunEvents.shift();
        }
      }
      this.nextPlayTime =
        now + (this.nextPlayTime > 0 ? this.underrunLeadSeconds : this.startLeadSeconds);
    }

    let source: AudioBufferSourceLike;
    try {
      source = ctx.createBufferSource();
      source.buffer = buffer;
      source.connect(this.inputGain);
      source.onended = () => {
        this.sources.delete(source);
        this.emitStatus(false);
      };
      const startAt = this.nextPlayTime;
      source.start(startAt);
      this.sources.add(source);
    } catch (error) {
      this.fail("audio_error", `Could not start audio playback: ${errorMessage(error)}`);
      return;
    }

    this.nextPlayTime += frames / 48000.0;
    this.framesOnConnection += frames;
    this.nextFrame = this.frameBase + this.framesOnConnection;

    // Record schedule duration and buffer level AFTER scheduling
    const scheduleDur = performance.now() - scheduleT0;
    this._scheduleDurations.push(scheduleDur);
    if (this._scheduleDurations.length > this._maxBufferLevels) {
      this._scheduleDurations.shift();
    }

    this.emitStatus(false);
  }

  private finishEnded(message: string): void {
    this.abortCurrent();
    this.stopStatusTicker();
    this.phase = "ended";
    this.message = message;
    this.errorCode = null;
    this.emitStatus(true);
  }

  private fail(code: string, message: string): void {
    this.abortCurrent();
    this.clearSources();
    this.stopStatusTicker();
    this.nextPlayTime = 0;
    this.phase = "error";
    this.errorCode = code;
    this.message = message;
    this.emitStatus(true);
  }

  private abortCurrent(): void {
    const controller = this.abort;
    this.abort = null;
    if (controller) {
      try {
        controller.abort();
      } catch {
        // Ignore.
      }
    }
  }

  private clearSources(): void {
    for (const source of this.sources) {
      source.onended = null;
      try {
        source.stop();
      } catch {
        // Already stopped.
      }
      try {
        source.disconnect();
      } catch {
        // Ignore.
      }
    }
    this.sources.clear();
  }

  private computeAudible(): { audible: boolean; buffered: number } {
    const ctx = this.ctx;
    if (!ctx || ctx.state !== "running" || this.phase !== "streaming") {
      return { audible: false, buffered: 0 };
    }
    let ahead = 0;
    try {
      ahead = this.nextPlayTime - ctx.currentTime;
    } catch {
      ahead = 0;
    }
    const buffered = Math.max(0, ahead);
    return { audible: buffered > 0.002 && this.sources.size > 0, buffered };
  }

  private ensureStatusTicker(): void {
    if (this.statusTimer !== null) return;
    this.statusTimer = setInterval(() => {
      if (this.phase === "streaming" || this.phase === "reconnecting" || this.phase === "buffering") {
        this.emitStatus(false);
      }
    }, this.statusIntervalMs);
  }

  private stopStatusTicker(): void {
    if (this.statusTimer !== null) {
      clearInterval(this.statusTimer);
      this.statusTimer = null;
    }
  }

  private _ensureSchedulingTimer(): void {
    if (this._schedulingTimer !== null) return;
    // Schedule at the device block rate (20 ms @ 48 kHz) to keep the
    // AudioContext continuously fed, independent of network arrival.
    this._schedulingTimer = setInterval(() => {
      this._scheduleLoop();
    }, SCHEDULE_BLOCK_FRAMES / 48000.0 * 1000);
  }

  private stopSchedulingTimer(): void {
    if (this._schedulingTimer !== null) {
      clearInterval(this._schedulingTimer);
      this._schedulingTimer = null;
    }
  }

  /**
   * Independent scheduling loop: reads from the ring buffer and schedules
   * audio blocks at the device rate. Runs even when the network is stalled,
   * using whatever audio is already buffered.
   */
  private _scheduleLoop(): void {
    if (this.phase !== "streaming" && this.phase !== "buffering") return;
    if (!this._pcmBuffer || !this.ctx || !this.inputGain || this.ctx.state !== "running") return;
    if (this.generation !== this.generation) return;

    this._drainBuffer(this.generation);
  }

  private emitStatus(force: boolean): void {
    if (this.destroyed) return;
    const status = this.getStatus();
    const fingerprint = [
      status.phase,
      status.sessionId ?? "",
      status.sampleRate ?? "",
      status.channels ?? "",
      status.audible ? 1 : 0,
      Math.round(status.bufferedSeconds * 10),
      status.underruns,
      status.reconnects,
      status.gapFrames,
      status.message ?? "",
      status.errorCode ?? "",
    ].join("|");
    if (!force && fingerprint === this.lastFingerprint) return;
    this.lastFingerprint = fingerprint;
    this.onStatus(status);
  }
}
