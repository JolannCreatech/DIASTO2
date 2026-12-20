import type { CapacitorConfig } from "@capacitor/cli";

/**
 * DIASTO² Capacitor configuration.
 *
 * The web application (built by Vite into `dist`) is bundled inside the
 * native iOS application, so the app loads locally without a remote web
 * server.  The `server` section is only used for local development against
 * a running Vite dev server on the host machine.
 *
 * Environment variables:
 *   DIASTOLE_APP_ID            Bundle identifier (default: app.diastole.ios)
 *   DIASTOLE_APP_NAME          Display name (default: DIASTO²)
 *   DIASTOLE_CAPACITOR_SERVER_URL  Dev server URL, e.g. http://192.168.1.42:5173
 *   DIASTOLE_CAPACITOR_CLEARTEXT   "1" to allow cleartext HTTP (dev only)
 */

const appId = process.env.DIASTOLE_APP_ID ?? "app.diastole.ios";
const appName = process.env.DIASTOLE_APP_NAME ?? "DIASTO²";
const serverUrl = process.env.DIASTOLE_CAPACITOR_SERVER_URL ?? undefined;
const cleartext = process.env.DIASTOLE_CAPACITOR_CLEARTEXT === "1";

const config: CapacitorConfig = {
  appId,
  appName,
  webDir: "dist",
  bundledWebAssets: true,
  // `server.url` is intentionally left unset for production builds so the
  // WKWebView loads the bundled local assets.  Set it for development to
  // point at the Vite dev server running on the Mac (LAN address, never
  // localhost — localhost inside the simulator/device is the device itself).
  server: serverUrl
    ? {
        url: serverUrl,
        cleartext: cleartext === true,
      }
    : undefined,
  plugins: {
    SplashScreen: {
      launchShowDuration: 0,
      launchAutoHide: true,
    },
  },
};

export default config;
