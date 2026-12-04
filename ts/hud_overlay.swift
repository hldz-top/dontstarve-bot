#!/usr/bin/env swift
// 宿主机透明置顶鼠标穿透 HUD（macOS 原生，零第三方依赖）。
//
// 只显示本地只读页面，不注入游戏、不装 APK、不碰 adb。
// 免权限跟随模拟器窗口：CGWindowList 只读窗口列表，不申请辅助功能权限。
// 模拟器后台化/最小化/隐藏/切桌面时 HUD 自动收起，不长期悬浮压住别的应用。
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
    private var workspaceObservers: [NSObjectProtocol] = []
    /// HUD 当前是否已经 orderOut 收起，避免每个 tick 重复调用窗口 API。
    private var hudHidden = true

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
        let center = NSWorkspace.shared.notificationCenter
        for observer in workspaceObservers {
            center.removeObserver(observer)
        }
        workspaceObservers.removeAll()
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
        win.level = .normal
        // 只留在当前 Space，绝不跨桌面跟随；随模拟器可见性由 updateFrame 决定显隐。
        win.collectionBehavior = [.stationary]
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
            hudHidden = false
        } else if !options.follow {
            // 显式 --no-follow 的独立预览：照旧直接显示。
            win.orderFrontRegardless()
            hudHidden = false
        }
        // 跟随模式先不抢着显示，交给 updateFrame 按模拟器当前可见性决定。
        self.window = win
        self.webView = web
    }

    private func startFollowing() {
        updateFrame()
        // NSWorkspace 通知比 250ms 轮询更跟手：切应用、隐藏/恢复、切 Space 立刻重算。
        let center = NSWorkspace.shared.notificationCenter
        let names: [NSNotification.Name] = [
            NSWorkspace.didActivateApplicationNotification,
            NSWorkspace.didHideApplicationNotification,
            NSWorkspace.didUnhideApplicationNotification,
            NSWorkspace.activeSpaceDidChangeNotification,
        ]
        for name in names {
            let observer = center.addObserver(
                forName: name,
                object: nil,
                queue: .main
            ) { [weak self] _ in
                self?.updateFrame()
            }
            workspaceObservers.append(observer)
        }
        let tick = Timer(timeInterval: 0.25, repeats: true) { [weak self] _ in
            self?.updateFrame()
        }
        RunLoop.main.add(tick, forMode: .common)
        timer = tick
    }

    private func hideHud(_ win: NSWindow) {
        // 只在可见时收起，避免每 250ms 重复 orderOut 触发无谓的窗口重建。
        if !hudHidden {
            win.orderOut(nil)
            hudHidden = true
        }
    }

    private func updateFrame() {
        guard let win = window else {
            return
        }
        let visible = (NSScreen.main ?? NSScreen.screens.first)?.visibleFrame
            ?? CGRect(x: 0, y: 0, width: 1440, height: 900)
        let mainHeight = NSScreen.screens.first?.frame.height ?? 1080

        // 显式 --no-follow：独立预览，保持原有显示行为。
        guard options.follow else {
            let previewWidth = min(options.width, max(240, visible.width))
            let previewHeight = min(options.height, max(120, visible.height))
            let preview = CGRect(
                x: visible.midX - previewWidth / 2,
                y: visible.minY + 12,
                width: previewWidth,
                height: previewHeight
            )
            let fitted = HudAppDelegate.clamp(preview, to: visible)
            let current = win.frame
            let moved = abs(current.origin.x - fitted.origin.x) > 2
                || abs(current.origin.y - fitted.origin.y) > 2
                || abs(current.width - fitted.width) > 2
                || abs(current.height - fitted.height) > 2
            if moved {
                win.setFrame(fitted, display: true)
            }
            if hudHidden {
                win.orderFrontRegardless()
                hudHidden = false
            }
            return
        }

        // 跟随模式：找不到模拟器（关闭、最小化、Cmd+H、或在别的 Space）就收起，
        // 不再停在右下角一直悬浮压着其它窗口。
        guard let emu = HudAppDelegate.findEmulatorWindow() else {
            hideHud(win)
            return
        }

        let target = HudAppDelegate.dockFrame(
            emulator: emu.rect,
            anchor: options.anchor,
            hudSize: CGSize(width: options.width, height: options.height),
            mainHeight: mainHeight,
            visible: visible
        )
        let fitted = HudAppDelegate.clamp(target, to: visible)
        // 停靠后的 HUD 在 CGWindowList 的顶左坐标，用于和前置窗口判交。
        let hudCGRect = CGRect(
            x: fitted.origin.x,
            y: mainHeight - fitted.origin.y - fitted.height,
            width: fitted.width,
            height: fitted.height
        )

        let isFront = NSWorkspace.shared.frontmostApplication?.processIdentifier == emu.pid
        if !isFront {
            // 模拟器不在前台：只要有别的前台窗口压住它 >=15%，或压住 HUD 目标区域，
            // 就判定为后台化/被遮挡，立刻收起。
            let emuArea = max(1, emu.rect.width * emu.rect.height)
            for above in emu.aboveRects {
                let overlap = above.intersection(emu.rect)
                let covered = overlap.isNull ? 0 : overlap.width * overlap.height
                if covered >= emuArea * 0.15 || above.intersects(hudCGRect) {
                    hideHud(win)
                    return
                }
            }
        }

        let current = win.frame
        let moved = abs(current.origin.x - fitted.origin.x) > 2
            || abs(current.origin.y - fitted.origin.y) > 2
            || abs(current.width - fitted.width) > 2
            || abs(current.height - fitted.height) > 2
        if moved {
            win.setFrame(fitted, display: true)
        }
        if isFront {
            // 模拟器在前台：不抢焦点地紧贴它显示。
            win.orderFrontRegardless()
        } else {
            // 并排可见态：先脱离 orderOut，再以 .normal 层级紧贴模拟器正上方，
            // 绝不盖住其它前台应用。
            if hudHidden {
                win.orderFrontRegardless()
            }
            win.order(.above, relativeTo: emu.windowID)
        }
        hudHidden = false
    }

    // MARK: - 免权限窗口跟随

    /// 一次 CGWindowList 扫描的结果：模拟器矩形 + 它前方遮挡的窗口矩形。
    struct EmulatorMatch {
        var rect: CGRect      // CG 顶左坐标（Y 向下）
        var windowID: Int     // kCGWindowNumber
        var pid: pid_t        // kCGWindowOwnerPID
        var aboveRects: [CGRect]
    }

    static func findEmulatorWindow() -> EmulatorMatch? {
        guard let raw = CGWindowListCopyWindowInfo(
            [.optionOnScreenOnly, .excludeDesktopElements],
            kCGNullWindowID
        ) as? [[String: Any]] else {
            return nil
        }
        // 该列表严格按从前到后的 Z 序排列，索引越小越靠前。
        var bestIndex = -1
        var best: EmulatorMatch?
        var bestArea: CGFloat = 0
        for (index, info) in raw.enumerated() {
            let owner = (info[kCGWindowOwnerName as String] as? String ?? "").lowercased()
            let title = (info[kCGWindowName as String] as? String ?? "").lowercased()
            let ownerHit = owner.contains("qemu") || owner.contains("emulator")
            let titleHit = title.contains("android emulator") || title.contains("base-arm64")
            guard ownerHit || titleHit else {
                continue
            }
            guard let rect = windowRect(info) else {
                continue
            }
            // 过滤掉窄工具条/标题条，只认真正的模拟器画面。
            guard rect.width >= 240, rect.height >= 180 else {
                continue
            }
            let area = rect.width * rect.height
            guard area > bestArea else {
                continue
            }
            bestArea = area
            bestIndex = index
            best = EmulatorMatch(
                rect: rect,
                windowID: (info[kCGWindowNumber as String] as? NSNumber)?.intValue ?? 0,
                pid: pid_t((info[kCGWindowOwnerPID as String] as? NSNumber)?.int32Value ?? 0),
                aboveRects: []
            )
        }
        guard var match = best, bestIndex > 0 else {
            return best
        }

        // 再收集 Z 序在模拟器之前的「真实前置普通窗口」。
        let myPid = ProcessInfo.processInfo.processIdentifier
        var above: [CGRect] = []
        for info in raw[0..<bestIndex] {
            let layer = (info[kCGWindowLayer as String] as? NSNumber)?.intValue ?? 0
            let ownerPid = pid_t((info[kCGWindowOwnerPID as String] as? NSNumber)?.int32Value ?? 0)
            let alpha = (info[kCGWindowAlpha as String] as? NSNumber)?.doubleValue ?? 1.0
            guard layer == 0, ownerPid != myPid, ownerPid != match.pid, alpha > 0.05 else {
                continue
            }
            guard let rect = windowRect(info) else {
                continue
            }
            guard rect.width >= 60, rect.height >= 60 else {
                continue
            }
            above.append(rect)
        }
        match.aboveRects = above
        return match
    }

    static func windowRect(_ info: [String: Any]) -> CGRect? {
        guard let bounds = info[kCGWindowBounds as String] else {
            return nil
        }
        if let table = bounds as? [String: Any],
           let x = number(table["X"]),
           let y = number(table["Y"]),
           let width = number(table["Width"]),
           let height = number(table["Height"]) {
            return CGRect(x: x, y: y, width: width, height: height)
        }
        if let dictionary = bounds as? NSDictionary,
           let rect = CGRect(dictionaryRepresentation: dictionary as CFDictionary) {
            return rect
        }
        return nil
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
