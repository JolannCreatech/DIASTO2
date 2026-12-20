/**
 * Native platform bridge for DIASTO².
 *
 * Exposes the Capacitor plugin `PlatformPlugin` (native iOS) with a web
 * fallback for desktop browsers.  Both implementations share the same
 * TypeScript interface so the rest of the application never branches on
 * platform to read platform information.
 *
 * Usage:
 *   import { Platform } from "./platform/Platform";
 *   const info = await Platform.getPlatformInfo();
 */

import { registerPlugin, type PluginListenerHandle } from "@capacitor/core";

export interface PlatformInfo {
  /** "ios" on the native app, "web" on desktop browsers. */
  readonly platform: string;
  /** "WKWebView" on iOS, "browser" on desktop. */
  readonly webView: string;
  /** True when running inside the native Capacitor wrapper. */
  readonly isNative: boolean;
  /** Operating system version. */
  readonly version: string;
  /** Device model. */
  readonly model: string;
  /** Localized device model. */
  readonly localizedModel: string;
  /** User interface idiom (phone, pad, etc.). */
  readonly interfaceIdiom: string;
  /** App marketing version (native only). */
  readonly appVersion?: string;
  /** App build number (native only). */
  readonly build?: string;
}

export interface PlatformPlugin {
  getPlatformInfo(options?: { fail?: boolean }): Promise<PlatformInfo>;
}

/**
 * Register the native `PlatformPlugin` with a web fallback.
 *
 * On iOS the native Swift plugin is resolved by name ("PlatformPlugin") and
 * handles the call.  On desktop the `web` implementation below is used.
 */
const Platform = registerPlugin<PlatformPlugin>("PlatformPlugin", {
  web: () => import("./Platform.web").then((module) => module.PlatformWeb),
});

export { Platform };

// Re-export listener handle type for consumers that subscribe to native events.
export type { PluginListenerHandle };
