/**
 * Audio diagnostics panel.
 *
 * Displays real-time measurements from both the server-side audio chain and
 * the client-side playback engine.  Intended for development and debugging
 * of audio underruns, buffering issues, and network jitter.
 *
 * The panel is a collapsible overlay that can be toggled with a keyboard
 * shortcut (Shift+D) or a button in the UI.
 */

import { el } from "../dom";
import type { AppActions } from "../AppView";
import type { AnalyserLike } from "../../audio/engine";

export interface AudioDiagnosticsActions extends AppActions {
  getAudioMeasurements?: () => {
    read: { mean_ms: number; p95_ms: number; max_ms: number; count: number };
    decode: { mean_ms: number; p95_ms: number; max_ms: number; count: number };
    schedule: { mean_ms: number; p95_ms: number; max_ms: number; count: number };
    buffer: { mean_s: number; min_s: number; max_s: number; count: number };
    underruns: { events: number[]; count: number };
  };
}

export interface AudioDiagnosticsComponent {
  element: HTMLElement;
  update(audioStatus: { audible: boolean; bufferedSeconds: number; underruns: number; reconnects: number; gapFrames: number; phase: string } | null): void;
  destroy(): void;
}

const MAX_HISTORY = 200;
const BUFFER_CHART_HEIGHT = 80;

export function createAudioDiagnostics(
  actions: AudioDiagnosticsActions,
  getAnalyser: () => AnalyserLike | null,
): AudioDiagnosticsComponent {
  let visible = false;
  let rafId: number | null = null;

  const container = el(
    "div",
    {
      class: "audio-diagnostics",
      style: "display:none;",
      testid: "audio-diagnostics",
    },
    []
  );

  const header = el(
    "div",
    { class: "diag-header" },
    [
      el("span", { class: "diag-title", text: "Audio Diagnostics" }),
      el("button", {
        class: "diag-close",
        "aria-label": "Close diagnostics",
        onClick: () => toggle(),
      }, [el("span", { text: "✕" })]),
    ],
  );

  const serverSection = el(
    "section",
    { class: "diag-section" },
    [
      el("h3", { text: "Server Chain" }),
      el("div", { class: "diag-grid", testid: "diag-server" }, []),
    ],
  );

  const clientSection = el(
    "section",
    { class: "diag-section" },
    [
      el("h3", { text: "Client Playback" }),
      el("div", { class: "diag-grid", testid: "diag-client" }, []),
    ],
  );

  // Simple canvas buffer chart
  const chartWrap = el("div", { class: "diag-chart-wrap" }, [
    el("canvas", {
      width: "400",
      height: String(BUFFER_CHART_HEIGHT),
      class: "diag-buffer-chart",
      testid: "diag-buffer-chart",
    }),
  ]);

  const bufferHistory: number[] = [];

  container.append(header, serverSection, clientSection, chartWrap);

  const canvasEl = container.querySelector("canvas") as HTMLCanvasElement | null;
  const ctx = canvasEl?.getContext("2d");

  function toggle() {
    visible = !visible;
    container.style.display = visible ? "block" : "none";
    if (visible) {
      startLoop();
    } else {
      stopLoop();
    }
  }

  function startLoop() {
    stopLoop();
    rafId = requestAnimationFrame(tick);
  }

  function stopLoop() {
    if (rafId !== null) {
      cancelAnimationFrame(rafId);
      rafId = null;
    }
  }

  interface ClientMeasurements {
    read: { mean_ms: number; p95_ms: number; max_ms: number; count: number };
    decode: { mean_ms: number; p95_ms: number; max_ms: number; count: number };
    schedule: { mean_ms: number; p95_ms: number; max_ms: number; count: number };
    buffer: { mean_s: number; min_s: number; max_s: number; count: number };
    underruns: { events: number[]; count: number };
  }
  let lastMeasurements: ClientMeasurements | undefined;

  function tick(): void {
    const measurements = actions.getAudioMeasurements?.();
    if (measurements) {
      lastMeasurements = measurements;
      // Add current buffer level to history
      bufferHistory.push(measurements.buffer.mean_s);
      if (bufferHistory.length > MAX_HISTORY) bufferHistory.shift();
      drawChart();
    }
    rafId = requestAnimationFrame(tick);
  }

  function drawChart(): void {
    if (!ctx || !canvasEl) return;
    const w = canvasEl.width;
    const h = canvasEl.height;
    ctx.clearRect(0, 0, w, h);

    if (bufferHistory.length < 2) return;

    ctx.strokeStyle = "#00ff88";
    ctx.lineWidth = 1.5;
    ctx.beginPath();

    const maxBuffer = 2.0; // seconds
    const stepX = w / Math.max(1, bufferHistory.length - 1);

    bufferHistory.forEach((buf, i) => {
      const x = i * stepX;
      const y = h - (Math.min(buf, maxBuffer) / maxBuffer) * h;
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.stroke();

    // Draw threshold line at 0.3s (startLeadSeconds)
    const thresholdY = h - (0.3 / maxBuffer) * h;
    ctx.strokeStyle = "#ff4444";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(0, thresholdY);
    ctx.lineTo(w, thresholdY);
    ctx.stroke();
  }

  function fmt(v: number, dec = 2): string {
    return v.toFixed(dec);
  }

  function update(audioStatus: { audible: boolean; bufferedSeconds: number; underruns: number; reconnects: number; gapFrames: number; phase: string } | null): void {
    // Server section
    const serverGrid = serverSection.querySelector(".diag-grid") as HTMLElement;
    serverGrid.innerHTML = "";

    const serverRows: [string, string][] = [
      ["Phase", audioStatus?.phase ?? "—"],
      ["Audible", audioStatus?.audible ? "yes" : "no"],
      ["Buffered (s)", audioStatus?.bufferedSeconds?.toFixed(3) ?? "—"],
      ["Underruns", String(audioStatus?.underruns ?? 0)],
      ["Reconnects", String(audioStatus?.reconnects ?? 0)],
      ["Gap frames", String(audioStatus?.gapFrames ?? 0)],
    ];

    for (const [label, value] of serverRows) {
      serverGrid.append(el("div", { class: "diag-row" }, [
        el("span", { class: "diag-label", text: label }),
        el("span", { class: "diag-value", text: value }),
      ]));
    }

    // Client section
    const clientGrid = clientSection.querySelector(".diag-grid") as HTMLElement;
    clientGrid.innerHTML = "";

    const m = lastMeasurements;
    if (m) {
      const clientRows: [string, string][] = [
        ["Read mean (ms)", fmt(m.read.mean_ms)],
        ["Read p95 (ms)", fmt(m.read.p95_ms)],
        ["Decode mean (ms)", fmt(m.decode.mean_ms)],
        ["Schedule mean (ms)", fmt(m.schedule.mean_ms)],
        ["Buffer mean (s)", fmt(m.buffer.mean_s)],
        ["Buffer min (s)", fmt(m.buffer.min_s)],
        ["Buffer max (s)", fmt(m.buffer.max_s)],
        ["Underrun events", String(m.underruns.count)],
      ];

      for (const [label, value] of clientRows) {
        clientGrid.append(el("div", { class: "diag-row" }, [
          el("span", { class: "diag-label", text: label }),
          el("span", { class: "diag-value", text: value }),
        ]));
      }
    } else {
      clientGrid.append(el("div", { class: "diag-row" }, [
        el("span", { class: "diag-label", text: "Measurements" }),
        el("span", { class: "diag-value", text: "—" }),
      ]));
    }

    drawChart();
  }

  // Keyboard shortcut: Shift+D to toggle
  const handleKey = (event: KeyboardEvent) => {
    if (event.shiftKey && event.key.toLowerCase() === "d") {
      event.preventDefault();
      toggle();
    }
  };

  document.addEventListener("keydown", handleKey);

  return {
    element: container,
    update,
    destroy() {
      stopLoop();
      document.removeEventListener("keydown", handleKey);
    },
  };
}

export default createAudioDiagnostics;