/**
 * Platform detection for the DIASTO² web application.
 *
 * The same TypeScript bundle runs in desktop Chrome and inside the Capacitor
 * WKWebView on iOS.  This module centralises the detection so the rest of the
 * application can branch on platform without duplicating fragile user-agent
 * parsing everywhere.
 */

export interface PlatformInfo {
  /** True when running inside a Capacitor native wrapper (iOS or Android). */
  readonly isCapacitor: boolean;
  /** True when running on iOS (WKWebView or Safari). */
  readonly isIOS: boolean;
  /** True when running in a native wrapper (not a plain browser tab). */
  readonly isNative: boolean;
  /** The Capacitor WebView channel, when available. */
  readonly webViewChannel: string | null;
}

/**
 * Resolve platform information from the host environment.  Safe to call
 * before the DOM is ready and safe to call multiple times.
 */
export function detectPlatform(): PlatformInfo {
  const isCapacitor = Boolean(
    (globalThis as unknown as { Capacitor?: unknown }).Capacitor,
  );
  const ua = typeof navigator !== "undefined" ? navigator.userAgent : "";
  const isIOS = /iPad|iPhone|iPod/.test(ua) || (
    typeof navigator !== "undefined" &&
    // iPadOS 13+ reports "Macintosh" but with touch support.
    ("standalone" in window.navigator) &&
    /Macintosh/.test(ua)
  );
  return {
    isCapacitor,
    isIOS,
    isNative: isCapacitor,
    webViewChannel: isCapacitor ? "capacitor" : null,
  };
}

/**
 * Promise that resolves when the native bridge is ready.
 *
 * In Capacitor this is the `deviceready` event.  In a plain browser it
 * resolves immediately so desktop behaviour is unchanged.
 */
export function whenReady(): Promise<void> {
  if (typeof window === "undefined") return Promise.resolve();
  if ((window as unknown as { Capacitor?: unknown }).Capacitor) {
    return new Promise((resolve) => {
      const handleReady = (): void => {
        resolve();
      };
      window.addEventListener("deviceready", handleReady, { once: true });
      // Capacitor fires deviceready soon after load; guard against a missed
      // event by also resolving once the Capacitor API is present.
      const check = setInterval(() => {
        if ((window as unknown as { Capacitor?: unknown }).Capacitor) {
          clearInterval(check);
          resolve();
        }
      }, 50);
      setTimeout(() => clearInterval(check), 5000);
    });
  }
  return Promise.resolve();
}

export const platform = detectPlatform();
