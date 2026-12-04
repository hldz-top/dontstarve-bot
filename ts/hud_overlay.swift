#!/usr/bin/env swift
// 宿主机透明置顶鼠标穿透 HUD（macOS 原生，零第三方依赖）。
//
// 只显示本地只读页面，不注入游戏、不装 APK、不碰 adb。
// 免权限跟随模拟器窗口：CGWindowList 只读窗口列表，不申请辅助功能权限。
//
// 编译：swiftc -O ts/hud_overlay.swift -o .cache/hud_overlay_macos
// 运行：.cache/hud_overlay_macos --url "http://127.0.0.1:8765/?alpha=0.84"

import AppKit
import CoreGraphics
import WebKit

struct HudOptions {
    var url: URL
    var anchor: String
    var width: CGFloat
    var height: CGFloat
    var follow: Bool
    var interactive: Bool
}

func hudFail(_ message: String) -> Never {
    let text = "[hud] " + message + "\n"
    if let data = text.data(using: .utf8) {
        FileHandle.standardError.write(data)
    }
    exit(2)
}

func parseHudOptions() -> HudOptions {
    var url: URL?
    var anchor = "bottom"
    var width: CGFloat = 780
    var height: CGFloat = 228
    var follow = true
    var interactive = false
    let args = Array(CommandLine.arguments.dropFirst())
    var index = 0
    while index < args.count {
        let arg = args[index]
        switch arg {
        case "--url":
            index += 1
            if index < args.count {
                url = URL(string: args[index])
            }
        case "--anchor":
            index += 1
            if index < args.count {
                anchor = args[index].lowercased()
            }
        case "--width":
            index += 1
            if index < args.count, let value = Double(args[index]) {
                width = CGFloat(value)
            }
        case "--height":
            index += 1
            if index < args.count, let value = Double(args[index]) {
                height = CGFloat(value)
            }
        case "--no-follow":
            follow = false
        case "--interactive":
            interactive = true
        default:
            break
        }
        index += 1
    }
    guard let target = url else {
        hudFail("--url <http://127.0.0.1:PORT/?alpha=0.84> is required")
    }
    if !["bottom", "top", "overlay", "right"].contains(anchor) {
        anchor = "bottom"
    }
    width = max(320, min(1600, width))
    height = max(120, min(600, height))
    return HudOptions(
        url: target,
        anchor: anchor,
        width: width,
        height: height,
        follow: follow,
        interactive: interactive
    )
}

final class HudAppDelegate: NSObject, NSApplicationDelegate {
    private let options: HudOptions
    private var window: NSWindow?
    private var webView: WKWebView?
    private var timer: Timer?
    private var signalSources: [DispatchSourceSignal] = []

    init(options: HudOptions) {
        self.options = options
        super.init()
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        installSignalHandlers()
        buildWindow()
        startFollowing()
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        return false
    }

    func applicationWillTerminate(_ notification: Notification) {
        timer?.invalidate()
        timer = nil
    }

    private func installSignalHandlers() {
        for sig in [SIGINT, SIGTERM] {
            signal(sig, SIG_IGN)
            let source = DispatchSource.makeSignalSource(signal: sig, queue: .main)
            source.setEventHandler {
                NSApp.terminate(nil)
            }
            source.resume()
            signalSources.append(source)
        }
    }

    private func buildWindow() {
        let screen = NSScreen.main ?? NSScreen.screens.first
        let visible = screen?.visibleFrame ?? CGRect(x: 0, y: 0, width: 1440, height: 900)
        let width = min(options.width, max(240, visible.width))
        let height = min(options.height, max(120, visible.height))
        let initial = CGRect(
            x: visible.midX - width / 2,
            y: visible.minY + 12,
            width: width,
            height: height
        )

        let win = NSWindow(
            contentRect: initial,
            styleMask: [.borderless],
            backing: .buffered,
            defer: false
        )
        win.isOpaque = false
        win.backgroundColor = .clear
        win.hasShadow = false
        win.level = .floating
        win.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]
        win.ignoresMouseEvents = !options.interactive
        win.isMovableByWindowBackground = options.interactive
        win.isReleasedWhenClosed = false
        win.title = "DS HUD"

        let configuration = WKWebViewConfiguration()
        // 只读 HUD 不落任何网站数据，也就不会去写 ~/Library/WebKit。
        configuration.websiteDataStore = .nonPersistent()
        let web = WKWebView(
            frame: CGRect(x: 0, y: 0, width: width, height: height),
            configuration: configuration
        )
        web.autoresizingMask = [.width, .height]
        // WKWebView 默认白底；KVC 关掉才是真透明。页面本身也不铺底色。
        web.setValue(false, forKey: "drawsBackground")
        web.wantsLayer = true
        web.layer?.backgroundColor = NSColor.clear.cgColor
        if #available(macOS 12.0, *) {
            web.underPageBackgroundColor = .clear
        }
        web.load(URLRequest(url: options.url))
        win.contentView = web

        if options.interactive {
            win.makeKeyAndOrderFront(nil)
            NSApp.activate(ignoringOtherApps: true)
        } else {
            win.orderFrontRegardless()
        }
        self.window = win
        self.webView = web
    }

    private func startFollowing() {
        updateFrame()
        let tick = Timer(timeInterval: 0.25, repeats: true) { [weak self] _ in
            self?.updateFrame()
        }
        RunLoop.main.add(tick, forMode: .common)
        timer = tick
    }

    private func updateFrame() {
        guard let win = window else {
            return
        }
        let visible = (NSScreen.main ?? NSScreen.screens.first)?.visibleFrame
            ?? CGRect(x: 0, y: 0, width: 1440, height: 900)
        let mainHeight = NSScreen.screens.first?.frame.height ?? 1080
        let target: CGRect
        if options.follow, let emulator = HudAppDelegate.findEmulatorWindow() {
            target = HudAppDelegate.dockFrame(
                emulator: emulator,
                anchor: options.anchor,
                hudSize: CGSize(width: options.width, height: options.height),
                mainHeight: mainHeight,
                visible: visible
            )
            win.orderFrontRegardless()
        } else if options.follow {
            // 没找到模拟器：停在主屏右下角，别让主人以为 HUD 挂了。
            let width = min(options.width, max(240, visible.width))
            let height = min(options.height, max(120, visible.height))
            target = CGRect(
                x: visible.maxX - width - 12,
                y: visible.minY + 12,
                width: width,
                height: height
            )
        } else {
            let width = min(options.width, max(240, visible.width))
            let height = min(options.height, max(120, visible.height))
            target = CGRect(
                x: visible.midX - width / 2,
                y: visible.minY + 12,
                width: width,
                height: height
            )
        }

        let fitted = HudAppDelegate.clamp(target, to: visible)
        let current = win.frame
        let moved = abs(current.origin.x - fitted.origin.x) > 2
            || abs(current.origin.y - fitted.origin.y) > 2
            || abs(current.width - fitted.width) > 2
            || abs(current.height - fitted.height) > 2
        if moved {
            win.setFrame(fitted, display: true)
        }
    }

    // MARK: - 免权限窗口跟随

    static func findEmulatorWindow() -> CGRect? {
        guard let raw = CGWindowListCopyWindowInfo(
            [.optionOnScreenOnly, .excludeDesktopElements],
            kCGNullWindowID
        ) as? [[String: Any]] else {
            return nil
        }
        var best: CGRect?
        var bestArea: CGFloat = 0
        for info in raw {
            let owner = (info[kCGWindowOwnerName as String] as? String ?? "").lowercased()
            let title = (info[kCGWindowName as String] as? String ?? "").lowercased()
            let ownerHit = owner.contains("qemu") || owner.contains("emulator")
            let titleHit = title.contains("android emulator") || title.contains("base-arm64")
            guard ownerHit || titleHit else {
                continue
            }
            guard let bounds = info[kCGWindowBounds as String] else {
                continue
            }
            var cgRect: CGRect?
            if let table = bounds as? [String: Any],
               let x = HudAppDelegate.number(table["X"]),
               let y = HudAppDelegate.number(table["Y"]),
               let width = HudAppDelegate.number(table["Width"]),
               let height = HudAppDelegate.number(table["Height"]) {
                cgRect = CGRect(x: x, y: y, width: width, height: height)
            } else if let dictionary = bounds as? NSDictionary,
                      let rect = CGRect(dictionaryRepresentation: dictionary as CFDictionary) {
                cgRect = rect
            }
            guard let rect = cgRect else {
                continue
            }
            // 过滤掉窄工具条/标题条，只认真正的模拟器画面。
            guard rect.width >= 240, rect.height >= 180 else {
                continue
            }
            let area = rect.width * rect.height
            if area > bestArea {
                bestArea = area
                best = rect
            }
        }
        return best
    }

    static func number(_ value: Any?) -> CGFloat? {
        if let num = value as? NSNumber {
            return CGFloat(num.doubleValue)
        }
        if let num = value as? Double {
            return CGFloat(num)
        }
        if let num = value as? Int {
            return CGFloat(num)
        }
        return nil
    }

    // MARK: - 停靠计算

    /// emulator 用 CGWindowList 坐标（主屏左上原点，Y 向下），返回 NSWindow 坐标（左下原点，Y 向上）。
    static func dockFrame(
        emulator cg: CGRect,
        anchor: String,
        hudSize: CGSize,
        mainHeight: CGFloat,
        visible: CGRect
    ) -> CGRect {
        let cgX = cg.origin.x
        let cgY = cg.origin.y
        let cgW = max(1, cg.width)
        let cgH = max(1, cg.height)
        // 坐标系换算：CG 的顶边 y 换成 NS 的顶边高度。
        let nsBottomY = mainHeight - (cgY + cgH)
        let nsTopY = mainHeight - cgY
        var width = max(560, min(920, cgW))
        width = min(width, max(240, visible.width))
        let height = min(hudSize.height, max(120, visible.height))
        var x = cgX
        var y = nsBottomY - height - 6

        switch anchor {
        case "top":
            x = cgX
            y = nsTopY + 6
            if y + height > visible.maxY {
                y = nsBottomY - height - 6
            }
        case "overlay":
            x = cgX + (cgW - width) / 2
            y = nsTopY - height - 8
        case "right":
            x = cgX + cgW + 8
            y = nsTopY - height
        default: // bottom
            x = cgX
            y = nsBottomY - height - 6
            // 模拟器下方放不下就翻到正上方，绝不掉出屏幕。
            if y < visible.minY {
                y = nsTopY + 6
            }
        }
        return clamp(CGRect(x: x, y: y, width: width, height: height), to: visible)
    }

    static func clamp(_ rect: CGRect, to visible: CGRect) -> CGRect {
        var width = max(1, min(rect.width, visible.width))
        var height = max(1, min(rect.height, visible.height))
        width = width.rounded()
        height = height.rounded()
        var x = rect.origin.x
        var y = rect.origin.y
        if x < visible.minX {
            x = visible.minX
        }
        if y < visible.minY {
            y = visible.minY
        }
        if x + width > visible.maxX {
            x = visible.maxX - width
        }
        if y + height > visible.maxY {
            y = visible.maxY - height
        }
        if x < visible.minX {
            x = visible.minX
        }
        if y < visible.minY {
            y = visible.minY
        }
        return CGRect(x: x.rounded(), y: y.rounded(), width: width, height: height)
    }
}

let hudOptions = parseHudOptions()
let hudApp = NSApplication.shared
hudApp.setActivationPolicy(.accessory)
let hudDelegate = HudAppDelegate(options: hudOptions)
hudApp.delegate = hudDelegate
hudApp.run()
