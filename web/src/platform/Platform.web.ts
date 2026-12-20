/**
 * Web (desktop) fallback for the native platform bridge.
 *
 * Used by `registerPlugin` when no native `PlatformPlugin` is available
 * (i.e. outside Capacitor on iOS/Android).  Returns the same `PlatformInfo`
 * shape as the Swift implementation so the application can rely on a single
 * interface everywhere.
 */

import type { PlatformInfo, PlatformPlugin } from "./Platform";

export const PlatformWeb: PlatformPlugin = {
  async getPlatformInfo(): Promise<PlatformInfo> {
    const ua = navigator.userAgent;
    let platform = "web";
    if (/iPad|iPhone|iPod/.test(ua)) platform = "ios";
    else if (/Android/.test(ua)) platform = "android";

    return {
      platform,
      webView: "browser",
      isNative: false,
      version: "",
      model: "",
      localizedModel: "",
      interfaceIdiom: "",
      appVersion: undefined,
      build: undefined,
    };
  },
};
