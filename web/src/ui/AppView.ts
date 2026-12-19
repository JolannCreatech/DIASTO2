/**
 * Root view.  Builds the device-like shell once, then updates it from store
 * snapshots via pure selectors.
 */

import { el } from "./dom";
import type { AnalyserLike } from "../audio/engine";
import type { AppState } from "../state/store";
import {
  selectAudioView,
  selectGarminView,
  selectTransportView,
} from "../state/selectors";
import { createBanner, type BannerActions } from "./components/banner";
import { createGarminPanel, type GarminActions } from "./components/garmin";
import { createHeader } from "./components/header";
import { createSessionStrip } from "./components/session";
import { createStylePads, type StyleActions } from "./components/styles";
import { createTransport, type TransportActions } from "./components/transport";
import { createWaveDock, type WaveActions } from "./components/wave";
import { createAudioDiagnostics } from "./components/audioDiagnostics";

export interface AppActions
  extends BannerActions,
    GarminActions,
    StyleActions,
    TransportActions,
    WaveActions {}

export interface AppViewOptions {
  actions: AppActions;
  wordmarkUrl: string;
  getAnalyser: () => AnalyserLike | null;
  getAudioMeasurements?: () => {
    read: { mean_ms: number; p95_ms: number; max_ms: number; count: number };
    decode: { mean_ms: number; p95_ms: number; max_ms: number; count: number };
    schedule: { mean_ms: number; p95_ms: number; max_ms: number; count: number };
    buffer: { mean_s: number; min_s: number; max_s: number; count: number };
    underruns: { events: number[]; count: number };
  };
}

export interface AppView {
  element: HTMLElement;
  update(state: AppState): void;
  destroy(): void;
}

export function createAppView(root: HTMLElement, options: AppViewOptions): AppView {
  const { actions } = options;
  const header = createHeader(options.wordmarkUrl);
  const banner = createBanner(actions);
  const garmin = createGarminPanel(actions);
  const styles = createStylePads(actions);
  const transport = createTransport(actions);
  const sessionStrip = createSessionStrip();
  const wave = createWaveDock(actions, options.getAnalyser);
  const diagnostics = createAudioDiagnostics(
    {
      ...actions,
      getAudioMeasurements: options.getAudioMeasurements,
    },
    options.getAnalyser,
  );

  const stylesPanel = el(
    "section",
    {
      class: "panel styles-panel",
      "aria-labelledby": "styles-heading",
      testid: "styles-panel",
    },
    [
      el("div", { class: "panel-head" }, [
        el("span", { class: "eyebrow", text: "02 / Style" }),
        el("h2", { id: "styles-heading", class: "panel-title", text: "Choose the sound" }),
      ]),
      styles.element,
    ],
  );

  const controlColumn = el("div", { class: "control-column" }, [
    stylesPanel,
    transport.element,
  ]);

  const stage = el("main", { class: "stage", id: "main" }, [
    garmin.element,
    controlColumn,
    sessionStrip.element,
  ]);

  const ambient = el("div", { class: "ambient", "aria-hidden": "true" }, [
    el("span", { class: "ambient-glow glow-cyan" }),
    el("span", { class: "ambient-glow glow-magenta" }),
    el("span", { class: "ambient-grid" }),
  ]);

  const element = el("div", { class: "app", testid: "app" }, [
    ambient,
    el("div", { class: "app-inner" }, [
      header.element,
      banner.element,
      stage,
      wave.element,
    ]),
    diagnostics.element,
  ]);

  root.replaceChildren(element);

  return {
    element,
    update(state) {
      const garminView = selectGarminView(state);
      const transportView = selectTransportView(state, garminView);
      const audioView = selectAudioView(state);
      element.dataset.connection = state.connection;
      element.dataset.garminState = garminView.state;
      element.dataset.sessionPhase = transportView.phase;
      element.dataset.audioTone = audioView.tone;
      header.update(state);
      banner.update(state);
      garmin.update(state, garminView);
      styles.update(state);
      transport.update(transportView);
      sessionStrip.update(transportView);
      wave.update(state, audioView, transportView);
      diagnostics.update({
        audible: state.audio.audible,
        bufferedSeconds: state.audio.bufferedSeconds,
        underruns: state.audio.underruns,
        reconnects: state.audio.reconnects,
        gapFrames: state.audio.gapFrames,
        phase: transportView.phase,
      });
    },
    destroy() {
      wave.destroy();
      diagnostics.destroy();
    },
  };
}
