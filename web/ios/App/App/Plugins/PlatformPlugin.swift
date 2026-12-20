//
//  PlatformPlugin.swift
//  DIASTO² — native platform bridge for Capacitor
//
//  Minimal example of an app-bundled Capacitor plugin written in Swift.
//  Consumed from TypeScript via `registerPlugin("PlatformPlugin", ...)`.
//  Demonstrates:
//    - native plugin registration (@objc + CAPBridgedPlugin)
//    - calling a Swift method from TypeScript
//    - returning structured data (call.resolve)
//    - error handling (call.reject)
//

import Foundation
import Capacitor

@objc(PlatformPlugin)
public class PlatformPlugin: CAPPlugin, CAPBridgedPlugin {
    public let identifier = "PlatformPlugin"
    public let jsName = "PlatformPlugin"
    public let pluginMethods: [CAPPluginMethod] = [
        CAPPluginMethod(name: "getPlatformInfo", returnType: CAPPluginReturnPromise),
    ]

    /**
     Returns structured information about the native platform and web view.
     
     This is the single bridge method implemented for the initial release.
     It exists to prove the TypeScript <-> Swift bridge works and to give
     future native features (Bluetooth, audio session, notifications) a
     place to live without a large abstraction framework.
     */
    @objc public func getPlatformInfo(_ call: CAPPluginCall) {
        do {
            let device = UIDevice.current
            let bundle = Bundle.main

            var info: [String: Any] = [
                "platform": "ios",
                "webView": "WKWebView",
                "isNative": true,
                "version": device.systemVersion,
                "model": device.model,
                "localizedModel": device.localizedModel,
                "interfaceIdiom": String(describing: device.userInterfaceIdiom),
            ]

            if let appVersion = bundle.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String {
                info["appVersion"] = appVersion
            }
            if let build = bundle.object(forInfoDictionaryKey: "CFBundleVersion") as? String {
                info["build"] = build
            }

            call.resolve(info)
        } catch {
            call.reject(
                "PLATFORM_INFO_ERROR",
                "Unable to read platform information",
                error
            )
        }
    }
}
