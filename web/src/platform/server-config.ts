/**
 * Centralised server configuration for the DIASTO² client.
 *
 * All API and real-time transport URLs are derived from a single configured
 * server origin.  Nothing in the UI or transport layer hardcodes a WebSocket
 * endpoint or assumes `localhost` refers to the development host.
 *
 * Resolution order (first wins):
 *   1. `window.__DIASTOLE_SERVER_URL__`  — runtime override (injectable at
 *      deployment time without rebuilding the bundle)
 *   2. `import.meta.env.DIASTOLE_SERVER_URL` — Vite build-time variable
 *   3. `http://0.0.0.0:8000` — local development fallback
 *
 * On iOS, `localhost` refers to the device itself, never the Mac running the
 * backend.  For local development configure the Mac's LAN address
 * (e.g. `http://192.168.1.42:8000`) or a Tailscale address.  Production
 * should use `https://` (and `wss://` for the socket).
 */

import { platform } from "./index";

export interface ServerConfig {
  /** Canonical server origin with scheme, e.g. https://diastole.example.com */
  readonly origin: string;
  /** True when the origin uses a secure scheme. */
  readonly isSecure: boolean;
  /** Base URL passed to the HTTP API client. */
  readonly baseUrl: string;
  /** Host:port portion, used to build WebSocket URLs. */
  readonly host: string;
  /** Protocol portion without trailing colon, e.g. http or https. */
  readonly protocol: string;
}

function parseOrigin(value: string): { origin: string; host: string; protocol: string; isSecure: boolean } {
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    // Treat a bare host:port as http://host:port.
    url = new URL(`http://${value}`);
  }
  // Normalise: strip trailing slash, keep scheme + host + port.
  const origin = `${url.origin}`;
  return {
    origin,
    host: url.host,
    protocol: url.protocol.replace(/:$/, ""),
    isSecure: url.protocol === "https:",
  };
}

function readRuntimeOverride(): string | undefined {
  if (typeof window === "undefined") return undefined;
  const candidate = (window as unknown as { __DIASTOLE_SERVER_URL__?: string }).__DIASTOLE_SERVER_URL__;
  return typeof candidate === "string" && candidate.trim() ? candidate.trim() : undefined;
}

function readEnvOrigin(): string | undefined {
  if (typeof import.meta === "undefined" || !import.meta.env) return undefined;
  const candidate = import.meta.env.DIASTOLE_SERVER_URL;
  return typeof candidate === "string" && candidate.trim() ? candidate.trim() : undefined;
}

const DEFAULT_ORIGIN = "http://0.0.0.0:8000";

function loadServerConfig(): ServerConfig {
  const raw =
    readRuntimeOverride() ??
    readEnvOrigin() ??
    DEFAULT_ORIGIN;
  const { origin, host, protocol, isSecure } = parseOrigin(raw);
  const config: ServerConfig = { origin, isSecure, baseUrl: origin, host, protocol };

  // On iOS, `0.0.0.0` refers to the device itself, never the Mac running the
  // backend.  If the operator has not configured an explicit server URL, the
  // app would silently attempt to connect to the iPhone's own port 8000 and
  // fail with a cryptic network error.  Make the misconfiguration obvious.
  if (
    platform.isIOS &&
    origin === DEFAULT_ORIGIN &&
    typeof window !== "undefined"
  ) {
    // eslint-disable-next-line no-console
    console.warn(
      "[diastole/server-config] No DIASTOLE_SERVER_URL configured for iOS. " +
        "Connecting to 0.0.0.0:8000 targets this device, not the Mac. " +
        "Set DIASTOLE_SERVER_URL to the Mac's LAN address (e.g. http://192.168.1.42:8000) " +
        "or a Tailscale address, or use https:// for production.",
    );
  }

  return config;
}

export const serverConfig = loadServerConfig();

/**
 * Build a WebSocket URL for the configured server origin.
 *
 * Centralised here so a future transport change (WebSocket → WebRTC, HTTP
 * streaming replacement, etc.) only touches this module and the transport
 * layer, not the UI components.
 */
export function buildWebSocketUrl(path = "/api/v1/ws", token?: string | null): string {
  const scheme = serverConfig.isSecure ? "wss" : "ws";
  let url = `${scheme}://${serverConfig.host}${path}`;
  if (token) {
    const separator = url.includes("?") ? "&" : "?";
    url += `${separator}token=${encodeURIComponent(token)}`;
  }
  return url;
}
