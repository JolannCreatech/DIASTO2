import "./styles/tokens.css";
import "./styles/base.css";
import "./styles/app.css";

import wordmarkUrl from "./assets/wordmark.png";
import { createApi } from "./api/client";
import { TOKEN_STORAGE_KEY, WebController } from "./controller";
import { createAppView } from "./ui/AppView";
import { whenReady } from "./platform";
import { Platform } from "./platform/Platform";
import { serverConfig } from "./platform/server-config";

/**
 * Token handling:
 *  - `?token=<value>` on the app URL is moved into sessionStorage and removed
 *    from the address bar so it does not linger in history/screenshots.
 *  - Subsequent requests use Authorization: Bearer, WS uses ?token=.
 */
function readToken(): string | null {
  try {
    const url = new URL(window.location.href);
    const fromUrl = url.searchParams.get("token");
    if (fromUrl !== null) {
      const token = fromUrl.trim();
      url.searchParams.delete("token");
      const cleaned = `${url.pathname}${url.search}${url.hash}`;
      window.history.replaceState(window.history.state, "", cleaned);
      if (token) {
        try {
          window.sessionStorage.setItem(TOKEN_STORAGE_KEY, token);
        } catch {
          // sessionStorage can be unavailable; keep the in-memory token.
        }
        return token;
      }
    }
  } catch {
    // Fall back to sessionStorage below.
  }
  try {
    const saved = window.sessionStorage.getItem(TOKEN_STORAGE_KEY);
    return saved && saved.trim() ? saved.trim() : null;
  } catch {
    return null;
  }
}

function mount(): void {
  const root = document.getElementById("app");
  if (!root) throw new Error("Missing #app root element");

  const token = readToken();
  const api = createApi({ token, baseUrl: serverConfig.baseUrl });
  let storage: Storage | null = null;
  let clientStorage: Storage | null = null;
  try {
    storage = window.localStorage;
  } catch {
    storage = null;
  }
  try {
    clientStorage = window.sessionStorage;
  } catch {
    clientStorage = null;
  }

  const controller = new WebController({
    api,
    storage,
    clientStorage,
    location: { protocol: serverConfig.protocol, host: serverConfig.host },
  });
  const view = createAppView(root, {
    actions: controller.actions,
    wordmarkUrl,
    getAnalyser: () => controller.getAnalyser(),
    getAudioMeasurements: () => controller.getAudioMeasurements(),
  });

  const unsubscribe = controller.store.subscribe((state) => view.update(state));
  view.update(controller.store.getState());
  controller.start();

  window.addEventListener("pagehide", (event) => {
    // Entering the back/forward cache keeps the page alive: don't tear down.
    if (event.persisted) return;
    unsubscribe();
    controller.destroy();
    view.destroy();
  });

  if (import.meta.env.PROD && "serviceWorker" in navigator) {
    window.addEventListener("load", () => {
      const base = import.meta.env.BASE_URL || "/";
      const swUrl = new URL("sw.js", new URL(base, window.location.origin)).toString();
      navigator.serviceWorker
        .register(swUrl, { scope: base })
        .catch(() => {
          // Offline shell is a progressive enhancement only.
        });
    });
  }
}

function boot(): void {
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", mount, { once: true });
  } else {
    mount();
  }

  // Demonstrate the native bridge: read platform info once the app is up.
  // Best-effort only — it never blocks or breaks boot.
  void Platform.getPlatformInfo().then((info) => {
    // eslint-disable-next-line no-console
    console.log("[diastole/platform]", info);
  }).catch((error) => {
    // eslint-disable-next-line no-console
    console.warn("[diastole/platform] bridge unavailable", error);
  });
}

// Wait for the Capacitor native bridge on iOS before mounting, so plugins
// are available.  On desktop browsers this resolves immediately and boot
// behaviour is unchanged.
void whenReady().then(boot);
