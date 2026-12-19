/**
 * Application controller — wires the typed API client, central WebSocket,
 * PCM audio engine and observable store together.
 *
 * All browser/server events enter here; all user actions leave here.  Nothing
 * in the UI invents state: the server snapshots and events are the source of
 * truth, and audio status comes straight from the playback engine.
 */

import { ApiError, type ApiClient } from "./api/client";
import {
  WebBluetoothHeartRateService,
  type BluetoothStatus,
  type BluetoothEnvironment,
  type HeartRateMeasurement,
  type HeartRateBluetoothTransport,
} from "./bluetooth/heart-rate";
import {
  DiastoleSocket,
  type SocketLike,
  type SocketStatus,
} from "./api/ws";
import {
  PcmAudioEngine,
  type AudioContextLike,
  type AudioEngineOptions,
  type AudioStatus,
} from "./audio/engine";
import {
  ACTIVE_SESSION_STATES,
  isActiveSessionState,
  isTerminalSessionState,
  type ErrorControlPayload,
  type GarminState,
  type HeartRateAckPayload,
  type HeartRateClientFrame,
  type HeartRateSampleEvent,
  type HelloPayload,
  type ServerMessage,
  type SessionInfo,
  type SessionProgressEvent,
  type StyleOption,
} from "./api/types";
import {
  AppStore,
  audioStatusEquals,
  initialAppState,
  reduceGarmin,
  reduceHeartRateSample,
  reduceHeartRateAck,
  reduceHeartRateSent,
  reduceHello,
  reduceSessionInfo,
  reduceSessionProgress,
  type AppState,
  type FaultState,
  type SessionOutcome,
} from "./state/store";
import { selectGarminView, startDisabledReason } from "./state/selectors";
import type { AppActions } from "./ui/AppView";

export const STYLE_STORAGE_KEY = "diastole.web.style";
export const TOKEN_STORAGE_KEY = "diastole.token";
export const CLIENT_ID_STORAGE_KEY = "diastole.web.client_id";
export const SESSION_ID_STORAGE_KEY = "diastole.web.session_id";
export const HEART_RATE_SEQUENCE_STORAGE_KEY = "diastole.web.hr_sequence";

export interface StorageLike {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem?(key: string): void;
}

export interface ControllerOptions {
  api: ApiClient;
  store?: AppStore;
  storage?: StorageLike | null;
  clientStorage?: StorageLike | null;
  socketFactory?: (url: string) => SocketLike;
  createAudioContext?: () => AudioContextLike;
  openStream?: AudioEngineOptions["openStream"];
  location?: { protocol: string; host: string };
  isOnline?: () => boolean;
  now?: () => number;
  random?: () => number;
  win?: Window | null;
  doc?: Document | null;
  bluetoothService?: HeartRateBluetoothTransport;
}

function isAuthError(error: unknown): boolean {
  if (!error || typeof error !== "object") return false;
  if (error instanceof ApiError) {
    return error.status === 401 || error.status === 403 || error.code === "unauthorized";
  }
  const candidate = error as { status?: unknown; code?: unknown };
  return (
    candidate.status === 401 ||
    candidate.status === 403 ||
    candidate.code === "unauthorized"
  );
}

function apiMessage(error: unknown): string {
  if (error && typeof error === "object") {
    const candidate = error as { title?: unknown; detail?: unknown; message?: unknown };
    if (
      typeof candidate.title === "string" &&
      candidate.title.trim() &&
      candidate.title !== "Request failed"
    ) {
      return candidate.title.trim();
    }
    if (typeof candidate.detail === "string" && candidate.detail.trim()) {
      return candidate.detail.trim();
    }
    if (typeof candidate.message === "string" && candidate.message.trim()) {
      return candidate.message.trim();
    }
  }
  return "Request failed";
}

function defaultAudioContextFactory(): () => AudioContextLike {
  return () => {
    const scope = globalThis as unknown as {
      AudioContext?: new () => AudioContextLike;
      webkitAudioContext?: new () => AudioContextLike;
    };
    const Ctor = scope.AudioContext ?? scope.webkitAudioContext;
    if (!Ctor) throw new Error("Web Audio is not supported in this browser");
    return new Ctor();
  };
}

function safeStorage(win: Window | null): StorageLike | null {
  if (!win) return null;
  try {
    return win.localStorage;
  } catch {
    return null;
  }
}

function isHeartRateSample(value: unknown): value is HeartRateSampleEvent {
  if (!value || typeof value !== "object") return false;
  const candidate = value as Partial<HeartRateSampleEvent>;
  return (
    typeof candidate.source === "string" &&
    typeof candidate.bpm === "number" &&
    Number.isFinite(candidate.bpm) &&
    candidate.bpm > 0 &&
    candidate.bpm < 300
  );
}

function isHeartRateAck(value: unknown): value is HeartRateAckPayload {
  if (!value || typeof value !== "object") return false;
  const candidate = value as Partial<HeartRateAckPayload>;
  return (
    typeof candidate.session_id === "string" &&
    typeof candidate.sequence === "number" &&
    typeof candidate.accepted === "boolean" &&
    typeof candidate.missing_sequences === "number"
  );
}

function isSessionInfo(value: unknown): value is SessionInfo {
  if (!value || typeof value !== "object") return false;
  const candidate = value as Partial<SessionInfo>;
  return typeof candidate.id === "string" && typeof candidate.state === "string";
}

function isStyleOption(value: unknown): value is StyleOption {
  if (!value || typeof value !== "object") return false;
  const candidate = value as Partial<StyleOption>;
  return (
    typeof candidate.key === "string" &&
    candidate.key.length > 0 &&
    typeof candidate.label === "string" &&
    candidate.label.length > 0
  );
}

function elapsedFromInfo(info: SessionInfo): number {
  if (info.started_at && info.ended_at) {
    const start = Date.parse(info.started_at);
    const end = Date.parse(info.ended_at);
    if (Number.isFinite(start) && Number.isFinite(end) && end >= start) {
      return (end - start) / 1000;
    }
  }
  if (typeof info.duration_s === "number" && Number.isFinite(info.duration_s)) {
    return info.duration_s;
  }
  return 0;
}

function outcomeFor(info: SessionInfo): SessionOutcome["kind"] {
  if (info.state === "COMPLETED") return "completed";
  if (info.state === "FAILED") return "failed";
  return "cancelled";
}

export class WebController {
  readonly store: AppStore;
  readonly api: ApiClient;
  readonly actions: AppActions;

  readonly #audio: PcmAudioEngine;
  readonly #socket: DiastoleSocket;
  readonly #storage: StorageLike | null;
  readonly #clientStorage: StorageLike | null;
  readonly #now: () => number;
  readonly #win: Window | null;
  readonly #doc: Document | null;
  readonly #bluetooth: HeartRateBluetoothTransport;
  readonly #clientId: string;
  readonly #pendingHeartRate: HeartRateClientFrame[] = [];
  readonly #sequences = new Map<string, number>();
  #lastMeasurement: HeartRateMeasurement | null = null;
  #primedSessionId: string | null = null;
  #ownedSessionId: string | null = null;
  #unsubscribeBluetooth: (() => void) | null = null;
  readonly #terminalIds = new Set<string>();
  #clockTimer: ReturnType<typeof setInterval> | null = null;
  #started = false;
  #booting = false;
  #lastReconcileMs = 0;

  constructor(options: ControllerOptions) {
    this.api = options.api;
    this.store = options.store ?? new AppStore(initialAppState({ nowMs: (options.now ?? (() => Date.now()))() }));
    this.#now = options.now ?? (() => Date.now());
    this.#win =
      options.win !== undefined
        ? options.win
        : typeof window !== "undefined"
          ? window
          : null;
    this.#doc =
      options.doc !== undefined
        ? options.doc
        : typeof document !== "undefined"
          ? document
          : null;
    this.#storage =
      options.storage !== undefined ? options.storage : safeStorage(this.#win);
    this.#clientStorage = options.clientStorage ?? this.#storage;
    this.#clientId = this.loadOrCreateClientId();
    const bluetoothEnvironment = this.#win
      ? {
          isSecureContext: this.#win.isSecureContext,
          bluetooth: (
            this.#win.navigator as
              | (Navigator & { bluetooth?: BluetoothEnvironment["bluetooth"] })
              | undefined
          )?.bluetooth,
        }
      : (globalThis as unknown as BluetoothEnvironment);
    this.#bluetooth = options.bluetoothService ?? new WebBluetoothHeartRateService({ environment: bluetoothEnvironment, now: this.#now });
    const initialBluetooth = this.#bluetooth.getState();
    this.store.update((state) => reduceGarmin(
      state,
      this.localGarminState(initialBluetooth.status, initialBluetooth.device, initialBluetooth.error),
      this.#now(),
    ));
    this.#unsubscribeBluetooth = this.#bluetooth.subscribe({
      onState: (status, device, error) => this.handleBluetoothState(status, device, error),
      onMeasurement: (measurement) => this.handleBluetoothMeasurement(measurement),
    });

    this.#audio = new PcmAudioEngine({
      openStream:
        options.openStream ??
        ((sessionId, since, signal) => this.api.openAudioStream(sessionId, { since, signal })),
      createAudioContext: options.createAudioContext ?? defaultAudioContextFactory(),
      onStatus: (status) => this.handleAudioStatus(status),
    });

    const location = options.location ?? this.#win?.location ?? { protocol: "http:", host: "0.0.0.0:8000" };
    this.#socket = new DiastoleSocket({
      url: this.api.wsUrl(location),
      onMessage: (message) => this.handleMessage(message),
      onStatus: (status) => this.handleSocketStatus(status),
      socketFactory: options.socketFactory,
      isBrowserOnline:
        options.isOnline ??
        (() => {
          if (typeof navigator === "undefined") return true;
          return navigator.onLine !== false;
        }),
      random: options.random,
      now: options.now,
    });

    this.actions = {
      onFaultRetry: () => {
        const fault = this.store.getState().fault;
        if (fault?.kind === "boot") this.store.patch({ fault: null });
        void this.boot();
      },
      onConnect: () => {
        void this.connectGarmin();
      },
      onDisconnect: () => {
        void this.disconnectGarmin();
      },
      onSelectStyle: (key) => this.selectStyle(key),
      onStart: () => {
        void this.startSession();
      },
      onPause: () => {
        void this.pauseSession();
      },
      onResume: () => {
        void this.resumeSession();
      },
      onStop: () => {
        void this.stopSession();
      },
      onUnlock: () => {
        void this.unlockAudio();
      },
      onRetry: () => this.retryAudio(),
    };
  }

  start(): void {
    if (this.#started) return;
    this.#started = true;
    this.attachBrowserListeners();
    this.#clockTimer = setInterval(() => this.onClock(), 250);
    this.#socket.connect();
    void this.boot();
  }

  destroy(): void {
    if (!this.#started) {
      this.#unsubscribeBluetooth?.();
      this.#unsubscribeBluetooth = null;
      void this.#bluetooth.disconnect();
      this.#socket.close();
      this.#audio.destroy();
      return;
    }
    this.#started = false;
    if (this.#clockTimer !== null) {
      clearInterval(this.#clockTimer);
      this.#clockTimer = null;
    }
    this.detachBrowserListeners();
    this.#unsubscribeBluetooth?.();
    this.#unsubscribeBluetooth = null;
    void this.#bluetooth.disconnect();
    this.#socket.close();
    this.#audio.destroy();
  }

  getAnalyser() {
    return this.#audio.getAnalyser();
  }

  getAudioMeasurements() {
    return this.#audio.getMeasurements();
  }

  private tick(): void {
    this.store.tick(this.#now());
  }

  private loadOrCreateClientId(): string {
    try {
      const current = this.#clientStorage?.getItem(CLIENT_ID_STORAGE_KEY);
      if (current && /^[A-Za-z0-9._:-]{8,128}$/.test(current)) return current;
    } catch {
      // Use an in-memory identifier when storage is disabled.
    }
    const cryptoLike = globalThis.crypto as Crypto | undefined;
    const id = `web:${cryptoLike?.randomUUID?.() ?? `${this.#now().toString(36)}-${Math.random().toString(36).slice(2)}`}`;
    try {
      this.#clientStorage?.setItem(CLIENT_ID_STORAGE_KEY, id);
    } catch {
      // A fresh in-memory ID still works for this page lifetime.
    }
    return id;
  }

  private localGarminState(
    status: BluetoothStatus,
    device: { id: string; name: string | null } | null,
    error: string | null,
  ): GarminState {
    const previous = this.store.getState().garmin;
    const sampleAt = this.store.getState().heartRate.receivedAtMs;
    return {
      supported: this.#bluetooth.supported,
      status,
      connected: status === "connected",
      address: device?.id ?? null,
      name: device?.name ?? null,
      error,
      detail: error,
      samples: this.store.getState().heartRate.samples,
      last_bpm: this.store.getState().heartRate.bpm,
      last_sample_at: sampleAt === null ? null : new Date(sampleAt).toISOString(),
      connected_at: status === "connected"
        ? previous?.status === "connected" ? previous.connected_at : new Date(this.#now()).toISOString()
        : null,
      updated_at: new Date(this.#now()).toISOString(),
    };
  }

  private handleBluetoothState(
    status: BluetoothStatus,
    _device: { id: string; name: string | null } | null,
    error: string | null,
  ): void {
    const now = this.#now();
    this.store.update((state) => reduceGarmin({
      ...state,
      nowMs: now,
      garminUi: {
        ...state.garminUi,
        disconnectPending: false,
        actionError: error,
      },
    }, this.localGarminState(status, _device, error), now));
  }

  private handleBluetoothMeasurement(measurement: HeartRateMeasurement): void {
    this.#lastMeasurement = measurement;
    const sample: HeartRateSampleEvent = {
      schema_version: 1,
      device_id: measurement.device_id,
      timestamp: measurement.timestamp,
      monotonic_ms: null,
      bpm: measurement.bpm,
      rr_intervals_ms: measurement.rr_intervals_ms,
      contact: measurement.contact,
      source: "web-bluetooth",
      quality: "good",
      energy_expended_kj: measurement.energy_expended_kj,
    };
    const now = this.#now();
    this.store.update((state) => reduceHeartRateSample({ ...state, nowMs: now }, sample, now));
    const session = this.store.getState().session;
    if (session?.source === "external" && isActiveSessionState(session.state) && session.state !== "QUEUED") {
      this.#primedSessionId = session.id;
      this.queueHeartRateMeasurement(session.id, measurement);
    }
  }

  private queueHeartRateMeasurement(sessionId: string, measurement: HeartRateMeasurement): void {
    const ageMs = this.#now() - Date.parse(measurement.timestamp);
    if (!Number.isFinite(ageMs) || ageMs < -5000 || ageMs > this.store.getState().maxAgeMs) return;
    const sequence = this.nextSequence(sessionId);
    const frame: HeartRateClientFrame = {
      type: "heart_rate",
      session_id: sessionId,
      client_id: this.#clientId,
      device_id: measurement.device_id,
      sequence,
      timestamp: measurement.timestamp,
      bpm: measurement.bpm,
      rr_intervals_ms: measurement.rr_intervals_ms,
      contact: measurement.contact,
      energy_expended_kj: measurement.energy_expended_kj,
    };
    if (this.store.getState().connection === "online" && this.#socket.send(frame)) {
      this.noteHeartRateSent(sequence);
      return;
    }
    this.#pendingHeartRate.push(frame);
    if (this.#pendingHeartRate.length > 32) this.#pendingHeartRate.shift();
  }

  private nextSequence(sessionId: string): number {
    const key = `${HEART_RATE_SEQUENCE_STORAGE_KEY}.${sessionId}`;
    let current = this.#sequences.get(sessionId);
    if (current === undefined) {
      try {
        const saved = Number(this.#storage?.getItem(key) ?? 0);
        current = Number.isSafeInteger(saved) && saved > 0 ? saved : 0;
      } catch {
        current = 0;
      }
    }
    const next = current + 1;
    this.#sequences.set(sessionId, next);
    try {
      this.#storage?.setItem(key, String(next));
    } catch {
      // Continue with the in-memory sequence for this page lifetime.
    }
    return next;
  }

  private noteHeartRateSent(sequence: number): void {
    this.store.update((state) => reduceHeartRateSent(state, sequence, this.#now()));
  }

  private flushHeartRateQueue(): void {
    const session = this.store.getState().session;
    if (!session || session.source !== "external" || session.state === "QUEUED") return;
    const now = this.#now();
    while (this.#pendingHeartRate.length > 0) {
      const frame = this.#pendingHeartRate[0];
      if (!frame) return;
      const age = now - Date.parse(frame.timestamp);
      if (frame.session_id !== session.id || !Number.isFinite(age) || age < -5000 || age > this.store.getState().maxAgeMs) {
        this.#pendingHeartRate.shift();
        continue;
      }
      if (!this.#socket.send(frame)) return;
      this.#pendingHeartRate.shift();
      this.noteHeartRateSent(frame.sequence);
    }
  }

  private onClock(): void {
    const state = this.store.getState();
    // Freshness matters only while a strap is connected (live ↔ stale).
    if (state.garmin?.status === "connected") {
      this.tick();
    }
  }

  // -- browser listeners ----------------------------------------------------

  private readonly onBrowserOnline = (): void => {
    this.#socket.reconnectNow();
    this.#audio.handleBrowserOnline();
    const state = this.store.getState();
    if (!state.stylesLoaded || state.fault?.kind === "boot") {
      if (!this.#booting) void this.boot();
    } else if (state.fault?.kind !== "auth") {
      void this.reconcileActiveSessions();
    }
  };

  private readonly onBrowserOffline = (): void => {
    this.#socket.handleBrowserOffline();
    this.#audio.handleBrowserOffline();
    this.tick();
  };

  private readonly onPageShow = (): void => {
    this.tick();
    this.#socket.nudge();
  };

  private readonly onVisibilityChange = (): void => {
    if (!this.#doc || this.#doc.visibilityState === "hidden") return;
    this.tick();
    this.#socket.nudge();
    const state = this.store.getState();
    if (state.connection === "online" && state.fault?.kind !== "auth") {
      const now = this.#now();
      if (now - this.#lastReconcileMs > 3000) {
        void this.reconcileActiveSessions();
      }
    }
  };

  private attachBrowserListeners(): void {
    if (this.#win) {
      this.#win.addEventListener("online", this.onBrowserOnline);
      this.#win.addEventListener("offline", this.onBrowserOffline);
      this.#win.addEventListener("pageshow", this.onPageShow);
    }
    if (this.#doc) {
      this.#doc.addEventListener("visibilitychange", this.onVisibilityChange);
    }
  }

  private detachBrowserListeners(): void {
    if (this.#win) {
      this.#win.removeEventListener("online", this.onBrowserOnline);
      this.#win.removeEventListener("offline", this.onBrowserOffline);
      this.#win.removeEventListener("pageshow", this.onPageShow);
    }
    if (this.#doc) {
      this.#doc.removeEventListener("visibilitychange", this.onVisibilityChange);
    }
  }

  // -- boot & capabilities --------------------------------------------------

  private async boot(): Promise<void> {
    if (this.#booting) return;
    this.#booting = true;
    try {
      const [capsResult, sessionsResult] = await Promise.allSettled([
        this.api.getCapabilities(),
        this.api.listSessions({ states: Array.from(ACTIVE_SESSION_STATES), limit: 20 }),
      ]);

      let authError: unknown = null;
      let firstError: unknown = null;
      const note = (reason: unknown): void => {
        if (firstError === null) firstError = reason;
        if (isAuthError(reason)) authError = reason;
      };

      if (capsResult.status === "fulfilled") {
        this.applyCapabilities(capsResult.value.styles, capsResult.value.limits);
      } else {
        note(capsResult.reason);
      }

      if (sessionsResult.status === "fulfilled") {
        this.reconcileFromList(sessionsResult.value.sessions);
      } else {
        note(sessionsResult.reason);
      }

      if (authError !== null) {
        this.setAuthFault(authError);
      } else if (firstError !== null) {
        const fault: FaultState = {
          kind: "boot",
          message: `Server unavailable — ${apiMessage(firstError)}. Check that DIASTO² is running, then retry.`,
        };
        this.store.patch({ fault });
      } else if (this.store.getState().fault !== null) {
        this.store.patch({ fault: null });
      }
    } finally {
      this.#booting = false;
    }
  }

  private applyCapabilities(
    rawStyles: StyleOption[] | undefined,
    limits: { heart_rate_max_age_s?: number; websocket_heartbeat_s?: number } | undefined,
  ): void {
    const styles = Array.isArray(rawStyles) ? rawStyles.filter(isStyleOption) : [];
    const saved = this.readSavedStyle();
    const age = limits?.heart_rate_max_age_s;
    const maxAgeMs = typeof age === "number" && Number.isFinite(age) && age > 0 ? age * 1000 : null;
    const heartbeat = limits?.websocket_heartbeat_s;
    const wsHeartbeatMs =
      typeof heartbeat === "number" && Number.isFinite(heartbeat) && heartbeat > 0
        ? heartbeat * 1000
        : null;

    this.store.update((state) => {
      let selected = state.selectedStyle;
      if (!selected || !styles.some((style) => style.key === selected)) {
        selected =
          styles.find((style) => style.key === saved)?.key ?? styles[0]?.key ?? null;
      }
      return {
        ...state,
        styles,
        stylesLoaded: true,
        selectedStyle: selected,
        maxAgeMs: maxAgeMs ?? state.maxAgeMs,
        wsHeartbeatMs: wsHeartbeatMs ?? state.wsHeartbeatMs,
      };
    });
  }

  private readSavedStyle(): string | null {
    try {
      return this.#storage?.getItem(STYLE_STORAGE_KEY) ?? null;
    } catch {
      return null;
    }
  }

  private writeSavedStyle(key: string): void {
    try {
      this.#storage?.setItem(STYLE_STORAGE_KEY, key);
    } catch {
      // Storage may be disabled (private mode); selection still works in memory.
    }
  }

  private readSavedSessionId(): string | null {
    try {
      const saved = this.#storage?.getItem(SESSION_ID_STORAGE_KEY)?.trim();
      return saved || this.#ownedSessionId;
    } catch {
      return this.#ownedSessionId;
    }
  }

  private saveSessionId(sessionId: string | null): void {
    this.#ownedSessionId = sessionId;
    try {
      if (sessionId) this.#storage?.setItem(SESSION_ID_STORAGE_KEY, sessionId);
      else if (this.#storage?.removeItem) this.#storage.removeItem(SESSION_ID_STORAGE_KEY);
      else this.#storage?.setItem(SESSION_ID_STORAGE_KEY, "");
    } catch {
      // Session resume is a convenience; the live page still owns its state.
    }
  }

  private clearSessionInput(sessionId: string): void {
    this.saveSessionId(null);
    this.#pendingHeartRate.splice(0, this.#pendingHeartRate.length);
    if (this.#primedSessionId === sessionId) this.#primedSessionId = null;
  }

  // -- socket ---------------------------------------------------------------

  private handleSocketStatus(status: SocketStatus): void {
    this.store.patch({ connection: status });
    if (status !== "online") return;
    this.flushHeartRateQueue();
    const state = this.store.getState();
    if (!state.stylesLoaded || state.fault?.kind === "boot") {
      if (!this.#booting) void this.boot();
      return;
    }
    if (state.fault?.kind !== "auth") {
      void this.reconcileActiveSessions();
    }
  }

  private handleMessage(message: ServerMessage): void {
    if (message.type === "hello") {
      const payload = message.payload as unknown as HelloPayload;
      if (
        !payload ||
        typeof payload !== "object" ||
        typeof payload.server !== "object" ||
        payload.server === null ||
        typeof payload.heart_rate !== "object" ||
        payload.heart_rate === null
      ) {
        return;
      }
      const now = this.#now();
      this.store.update((state) => reduceHello({ ...state, nowMs: now }, payload, now));
      return;
    }

    if (message.type === "error") {
      const payload = message.payload as unknown as ErrorControlPayload;
      if (payload && payload.code === "unauthorized") {
        this.setAuthFault(new Error("unauthorized"));
      }
      return;
    }

    if (message.type === "heart_rate_ack") {
      const payload = message.payload as unknown as HeartRateAckPayload;
      if (!isHeartRateAck(payload)) return;
      const now = this.#now();
      this.store.update((state) => reduceHeartRateAck(state, payload, now));
      return;
    }

    if (message.type !== "event") return;
    const payload: unknown = message.payload;

    switch (message.event) {
      case "heart_rate.sample": {
        // Local Bluetooth measurements are shown immediately; this broadcast
        // is not used as a substitute for the per-sample server acknowledgement.
        if (!isHeartRateSample(payload)) return;
        return;
      }
      case "session.created":
      case "session.updated": {
        if (!isSessionInfo(payload)) return;
        this.absorbSession(payload);
        return;
      }
      case "session.progress": {
        if (!payload || typeof payload !== "object") return;
        const progress = payload as SessionProgressEvent;
        if (typeof progress.session_id !== "string") return;
        this.store.update((state) => reduceSessionProgress(state, progress));
        return;
      }
      default:
        return;
    }
  }

  private setAuthFault(error: unknown): void {
    const detail = apiMessage(error);
    const suffix = detail && detail !== "Authentication required" ? ` (${detail})` : "";
    this.store.patch({
      fault: {
        kind: "auth",
        message:
          `Server access denied${suffix}. Open the app from the DIASTO² server link that includes ?token=…, ` +
          "or configure a matching token for this browser.",
      },
    });
  }

  // -- Browser Bluetooth actions -----------------------------------------

  async connectGarmin(): Promise<void> {
    this.store.patch({
      garminUi: { ...this.store.getState().garminUi, actionError: null },
    });
    await this.#bluetooth.connect();
  }

  async disconnectGarmin(): Promise<void> {
    if (this.store.getState().garminUi.disconnectPending) return;
    this.store.patch({
      garminUi: { ...this.store.getState().garminUi, disconnectPending: true, actionError: null },
    });
    await this.#bluetooth.disconnect();
    this.store.update((state) => ({
      ...state,
      garminUi: { ...state.garminUi, disconnectPending: false },
    }));
  }

  // -- style selection ------------------------------------------------------

  selectStyle(key: string): void {
    const state = this.store.getState();
    if (state.session || state.transport.starting) return;
    if (!state.styles.some((style) => style.key === key)) return;
    if (state.selectedStyle === key) return;
    this.store.patch({ selectedStyle: key });
    this.writeSavedStyle(key);
  }

  // -- session lifecycle ----------------------------------------------------

  private reconcileFromList(sessions: SessionInfo[]): void {
    const active = sessions.filter(
      (info) => info.client_id === this.#clientId && isActiveSessionState(info.state) && !this.#terminalIds.has(info.id),
    );
    const savedSessionId = this.readSavedSessionId();
    const preferred =
      active.find((info) => info.id === savedSessionId && info.source === "external") ??
      active.find((info) => info.source === "external" && info.state !== "QUEUED") ??
      active.find((info) => info.source === "external") ??
      null;
    const state = this.store.getState();

    if (state.session) {
      const match = active.find((info) => info.id === state.session?.id);
      if (match) {
        const currentMs = Date.parse(state.session.updated_at);
        const incomingMs = Date.parse(match.updated_at);
        const newer = Number.isFinite(incomingMs) && (!Number.isFinite(currentMs) || incomingMs > currentMs);
        const cancelledElsewhere = Boolean(match.cancel_requested) && !state.session.cancel_requested;
        if (newer || cancelledElsewhere) this.absorbSession(match);
      } else {
        void this.fetchTerminalFor(state.session.id);
      }
    } else if (preferred) {
      this.absorbSession(preferred);
    } else if (savedSessionId) {
      this.saveSessionId(null);
    }
  }

  private async reconcileActiveSessions(): Promise<void> {
    this.#lastReconcileMs = this.#now();
    try {
      const list = await this.api.listSessions({
        states: Array.from(ACTIVE_SESSION_STATES),
        limit: 20,
      });
      this.reconcileFromList(list.sessions);
    } catch (error) {
      if (isAuthError(error)) this.setAuthFault(error);
    }
  }

  private async fetchTerminalFor(sessionId: string): Promise<void> {
    try {
      const info = await this.api.getSession(sessionId);
      this.absorbSession(info);
    } catch (error) {
      if (isAuthError(error)) {
        this.setAuthFault(error);
        return;
      }
      const status =
        error && typeof error === "object" && "status" in error && typeof error.status === "number"
          ? error.status
          : 0;
      if (status === 404 || (error instanceof ApiError && error.code === "session_not_found")) {
        const state = this.store.getState();
        if (state.session?.id === sessionId) {
          this.#terminalIds.add(sessionId);
          const synthetic: SessionInfo = {
            ...state.session,
            state: "CANCELLED",
            cancel_requested: true,
            error: null,
          };
          this.finishSession(synthetic, state);
        }
      }
    }
  }

  private rememberTerminal(sessionId: string): void {
    this.#terminalIds.add(sessionId);
    if (this.#terminalIds.size > 200) {
      const oldest = this.#terminalIds.values().next().value;
      if (typeof oldest === "string") this.#terminalIds.delete(oldest);
    }
  }

  /** Apply any non-terminal SessionInfo for the session this UI follows. */
  absorbSession(info: SessionInfo): void {
    const state = this.store.getState();
    if (isTerminalSessionState(info.state)) {
      this.rememberTerminal(info.id);
      if (state.session?.id === info.id) this.finishSession(info, state);
      else if (this.readSavedSessionId() === info.id) this.clearSessionInput(info.id);
      return;
    }
    if (this.#terminalIds.has(info.id)) return;
    if (!isActiveSessionState(info.state)) return;
    if (state.session && state.session.id !== info.id) return;
    if (info.source === "external" && info.client_id !== this.#clientId) return;
    if (!state.session && info.client_id !== this.#clientId) return;

    const attached = !state.session;
    if (attached) this.saveSessionId(info.id);
    this.store.update((s) => reduceSessionInfo(s, info));
    if (attached) this.ensureAudioFor(info.id);
    if (info.state !== "QUEUED" && this.#lastMeasurement && this.#primedSessionId !== info.id) {
      this.#primedSessionId = info.id;
      this.queueHeartRateMeasurement(info.id, this.#lastMeasurement);
    }
  }

  private ensureAudioFor(sessionId: string): void {
    if (this.#audio.getActiveSessionId() === sessionId) {
      const phase = this.#audio.getPhase();
      if (phase !== "error" && phase !== "ended") return;
    }
    this.#audio.start(sessionId);
  }

  private finishSession(info: SessionInfo, state: AppState): void {
    const elapsed =
      state.progress.audioSeconds !== null && state.progress.audioSeconds > 0
        ? state.progress.audioSeconds
        : elapsedFromInfo(info);
    const outcome: SessionOutcome = {
      kind: outcomeFor(info),
      message: info.error ?? null,
      elapsedSeconds: Math.max(0, Math.round(elapsed * 10) / 10),
    };
    this.store.update((s) => {
      if (!s.session || s.session.id !== info.id) return s;
      return {
        ...s,
        session: null,
        progress: { audioSeconds: null, tempoBpm: null, phaseMessage: null },
        transport: {
          ...s.transport,
          starting: false,
          pausing: false,
          resuming: false,
          stopping: false,
          error: null,
          lastOutcome: outcome,
        },
      };
    });
    this.#audio.stop();
    this.clearSessionInput(info.id);
  }

  private finishNewSession(info: SessionInfo): void {
    const outcome: SessionOutcome = {
      kind: outcomeFor(info),
      message: info.error ?? null,
      elapsedSeconds: Math.max(0, Math.round(elapsedFromInfo(info) * 10) / 10),
    };
    this.store.update((s) => ({
      ...s,
      session: null,
      progress: { audioSeconds: null, tempoBpm: null, phaseMessage: null },
      transport: {
        ...s.transport,
        starting: false,
        pausing: false,
        resuming: false,
        stopping: false,
        error: null,
        lastOutcome: outcome,
      },
    }));
    this.#audio.stop();
    this.clearSessionInput(info.id);
  }

  async startSession(): Promise<void> {
    const state = this.store.getState();
    const garminView = selectGarminView(state);
    if (startDisabledReason(state, garminView) !== null) return;
    const style = state.selectedStyle;
    if (!style) return;

    // Must happen synchronously inside the user's click/tap for iOS Safari.
    void this.#audio.unlock();

    this.store.update((s) => ({
      ...s,
      transport: { ...s.transport, starting: true, error: null, lastOutcome: null },
    }));

    try {
      const created = await this.api.createSession({
        source: "external",
        client_id: this.#clientId,
        audio_device: false,
        generation: { style },
      });
      const info = created.session;
      this.saveSessionId(info.id);
      this.#primedSessionId = null;
      const alreadyTerminal = this.#terminalIds.has(info.id);
      this.store.update((s) => ({
        ...s,
        transport: { ...s.transport, starting: false, error: null },
      }));
      if (alreadyTerminal) return;
      if (isTerminalSessionState(info.state)) {
        this.rememberTerminal(info.id);
        this.finishNewSession(info);
        return;
      }
      const current = this.store.getState().session;
      if (current && current.id !== info.id) return;
      this.absorbSession(info);
    } catch (error) {
      if (isAuthError(error)) this.setAuthFault(error);
      this.store.update((s) => ({
        ...s,
        transport: {
          ...s.transport,
          starting: false,
          error: apiMessage(error),
        },
      }));
    }
  }

  private async refreshCurrentSession(sessionId: string): Promise<void> {
    try {
      const info = await this.api.getSession(sessionId);
      this.absorbSession(info);
    } catch (error) {
      if (isAuthError(error)) this.setAuthFault(error);
    }
  }

  async pauseSession(): Promise<void> {
    const state = this.store.getState();
    const session = state.session;
    if (!session || state.transport.pausing) return;
    const id = session.id;
    this.store.update((s) => ({
      ...s,
      transport: { ...s.transport, pausing: true, error: null },
    }));
    try {
      const info = await this.api.pauseSession(id, this.#clientId);
      this.store.update((s) => ({
        ...s,
        transport: { ...s.transport, pausing: false },
      }));
      this.absorbSession(info);
    } catch (error) {
      const message = apiMessage(error);
      if (isAuthError(error)) this.setAuthFault(error);
      await this.refreshCurrentSession(id);
      const stillCurrent = this.store.getState().session?.id === id;
      this.store.update((s) => ({
        ...s,
        transport: {
          ...s.transport,
          pausing: false,
          error: stillCurrent ? message : null,
        },
      }));
    }
  }

  async resumeSession(): Promise<void> {
    const state = this.store.getState();
    const session = state.session;
    if (!session || state.transport.resuming) return;
    const id = session.id;
    this.store.update((s) => ({
      ...s,
      transport: { ...s.transport, resuming: true, error: null },
    }));
    try {
      const info = await this.api.resumeSession(id, this.#clientId);
      this.store.update((s) => ({
        ...s,
        transport: { ...s.transport, resuming: false },
      }));
      this.absorbSession(info);
    } catch (error) {
      const message = apiMessage(error);
      if (isAuthError(error)) this.setAuthFault(error);
      await this.refreshCurrentSession(id);
      const stillCurrent = this.store.getState().session?.id === id;
      this.store.update((s) => ({
        ...s,
        transport: {
          ...s.transport,
          resuming: false,
          error: stillCurrent ? message : null,
        },
      }));
    }
  }

  async stopSession(): Promise<void> {
    const state = this.store.getState();
    const session = state.session;
    if (!session || state.transport.stopping) return;
    const id = session.id;
    this.store.update((s) => ({
      ...s,
      transport: { ...s.transport, stopping: true, error: null },
    }));
    try {
      const info = await this.api.cancelSession(id, this.#clientId);
      this.store.update((s) => ({
        ...s,
        transport: { ...s.transport, stopping: false },
      }));
      this.absorbSession(info);
      // Active cancel is asynchronous on the server (cancel_requested); stop
      // local playback immediately so STOP feels immediate and honest.
      if (this.store.getState().session?.id === id) {
        this.#audio.stop();
      }
    } catch (error) {
      const message = apiMessage(error);
      if (isAuthError(error)) this.setAuthFault(error);
      await this.refreshCurrentSession(id);
      const stillCurrent = this.store.getState().session?.id === id;
      this.store.update((s) => ({
        ...s,
        transport: {
          ...s.transport,
          stopping: false,
          error: stillCurrent ? message : null,
        },
      }));
    }
  }

  // -- audio dock actions ---------------------------------------------------

  async unlockAudio(): Promise<boolean> {
    return this.#audio.unlock();
  }

  retryAudio(): void {
    this.#audio.retry();
  }

  private handleAudioStatus(status: AudioStatus): void {
    this.store.update((state) =>
      audioStatusEquals(state.audio, status) ? state : { ...state, audio: status },
    );
  }
}

export type { SocketStatus };
