#!/usr/bin/env python3
"""宿主机透明置顶鼠标穿透 HUD 的统一 CLI。

零 ACE：不注入游戏进程、不装 APK、不碰 adb。只读订阅
config/hud_state.json 与 config/hud_events.jsonl，绝不写回，也绝不写密钥。

后端：
  macos  .cache/hud_overlay_macos（swiftc 按需编译）原生浮窗
  tk     Windows/Linux 的 tkinter 无边框浮窗（Windows 走 Win32 穿透 + 跟随）
  web    只起本地只读 HTTP 服务，浏览器预览

    python3 ts/hud_overlay.py --web
    python3 ts/hud_overlay.py --anchor bottom --opacity 0.84
"""
import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    # 作为 ts.hud_overlay 导入时也能找到同目录的 hud_model。
    sys.path.insert(0, _HERE)

import hud_model


_ROOT = os.path.dirname(_HERE)
_CACHE_DIR = os.path.join(_ROOT, ".cache")
_TEMPLATE = os.path.join(_HERE, "hud_template.html")
_SWIFT_SRC = os.path.join(_HERE, "hud_overlay.swift")
_SWIFT_BIN = os.path.join(_CACHE_DIR, "hud_overlay_macos")
_DEFAULT_STATE = os.path.join(_ROOT, "config", "hud_state.json")
_DEFAULT_EVENTS = os.path.join(_ROOT, "config", "hud_events.jsonl")

ANCHORS = ("bottom", "top", "overlay", "right")
BACKENDS = ("auto", "macos", "tk", "web")


# ---------------------------------------------------------------------------
# 停靠几何（统一用屏幕左上原点、Y 向下，和 CGWindowList / Tk / Win32 一致）
# ---------------------------------------------------------------------------

def _as_rect(rect):
    try:
        x, y, w, h = rect
        return float(x), float(y), float(w), float(h)
    except (TypeError, ValueError):
        return None


def _as_size(size):
    try:
        w, h = size
        return float(w), float(h)
    except (TypeError, ValueError):
        return None


def compute_dock_rect(emu_rect, hud_size, screen_rect, anchor="bottom", margin=6):
    """按模拟器矩形算出 HUD 停靠矩形 (x, y, w, h)，左上原点。

    bottom  默认：贴模拟器正下方；下方放不下自动翻到正上方。
    top     贴模拟器正上方；上方放不下自动翻到正下方。
    overlay 浮在模拟器画面内部上方居中。
    right   贴模拟器右侧，顶边对齐。
    所有结果都夹紧在 screen_rect（可见工作区）内，绝不掉出屏幕。
    """
    emu = _as_rect(emu_rect)
    hud = _as_size(hud_size)
    screen = _as_rect(screen_rect)
    if emu is None or hud is None:
        return (0, 0, 0, 0)
    if screen is None:
        screen = (0.0, 0.0, max(1.0, hud[0]), max(1.0, hud[1]))
    try:
        gap = max(0.0, float(margin))
    except (TypeError, ValueError):
        gap = 6.0

    ex, ey, ew, eh = emu
    hw, hh = hud
    sx, sy, sw, sh = screen
    sw = max(1.0, sw)
    sh = max(1.0, sh)
    # HUD 自身不能比可见区还大。
    width = max(1.0, min(max(1.0, hw), sw))
    height = max(1.0, min(max(1.0, hh), sh))

    anchor = str(anchor or "bottom").lower()
    if anchor not in ANCHORS:
        anchor = "bottom"

    if anchor == "top":
        x = ex
        y = ey - height - gap
        if y < sy:
            y = ey + eh + gap
    elif anchor == "overlay":
        x = ex + (ew - width) / 2.0
        y = ey + gap
    elif anchor == "right":
        x = ex + ew + gap
        y = ey
    else:  # bottom
        x = ex
        y = ey + eh + gap
        if y + height > sy + sh:
            y = ey - height - gap

    # 屏幕可见区夹紧：先夹左上，再确保右下不出界。
    if x < sx:
        x = sx
    if y < sy:
        y = sy
    if x + width > sx + sw:
        x = sx + sw - width
    if y + height > sy + sh:
        y = sy + sh - height
    if x < sx:
        x = sx
    if y < sy:
        y = sy
    return (int(round(x)), int(round(y)), int(round(width)), int(round(height)))


# ---------------------------------------------------------------------------
# 只读 HTTP 服务
# ---------------------------------------------------------------------------

class HudRequestHandler(BaseHTTPRequestHandler):
    server_version = "HostHud/1.0"

    def do_GET(self):
        path = urlsplit(self.path).path
        if path in ("/", "/index.html"):
            self._send_template()
        elif path == "/api/hud":
            self._send_view_model()
        else:
            self._send(404, "text/plain; charset=utf-8", b"not found")

    def _send(self, status, content_type, body):
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def _send_template(self):
        try:
            with open(_TEMPLATE, "rb") as handle:
                body = handle.read()
        except OSError as exc:
            self._send(
                500, "text/plain; charset=utf-8",
                ("HUD template missing: %s" % exc).encode("utf-8", "replace"),
            )
            return
        self._send(200, "text/html; charset=utf-8", body)

    def _send_view_model(self):
        state_path = getattr(self.server, "state_path", None)
        events_path = getattr(self.server, "events_path", None)
        try:
            state = hud_model.load_hud_state(state_path)
            events = hud_model.tail_hud_events(events_path)
            view = hud_model.build_view_model(state, events)
            body = json.dumps(view, ensure_ascii=False).encode("utf-8")
        except Exception:
            # 只读页永远给合法 JSON，前端不用处理半截 payload。
            self._send(500, "application/json; charset=utf-8", b'{"error":"hud_unavailable"}')
            return
        self._send(200, "application/json; charset=utf-8", body)

    def log_message(self, fmt, *args):
        # 400ms 一次的轮询不刷屏。
        return


class HudHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, handler, state_path=None, events_path=None):
        self.state_path = state_path
        self.events_path = events_path
        ThreadingHTTPServer.__init__(self, address, handler)


def make_server(state_path, events_path, host="127.0.0.1", port=0):
    """测试与 CLI 共用。只绑 127.0.0.1，端口 0 自动分配。"""
    return HudHTTPServer((host, int(port)), HudRequestHandler, state_path, events_path)


# ---------------------------------------------------------------------------
# 信号 / 子进程
# ---------------------------------------------------------------------------

def _raise_interrupt(_signum, _frame):
    raise KeyboardInterrupt


def install_signal_handlers():
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _raise_interrupt)
        except (ValueError, OSError, AttributeError):
            pass


def _stop_process(proc):
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=3)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def _wait_forever():
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass


# ---------------------------------------------------------------------------
# macOS 原生后端
# ---------------------------------------------------------------------------

def ensure_swift_binary():
    """源码比二进制新就编译。失败返回 None，由调用方降级到 web。"""
    if not os.path.isfile(_SWIFT_SRC):
        return None
    try:
        if os.path.isfile(_SWIFT_BIN) and os.path.getmtime(_SWIFT_BIN) >= os.path.getmtime(_SWIFT_SRC):
            return _SWIFT_BIN
    except OSError:
        pass
    os.makedirs(_CACHE_DIR, exist_ok=True)
    swiftc = shutil.which("swiftc") or "/usr/bin/swiftc"
    if not os.path.isfile(swiftc):
        print("[hud] 找不到 swiftc，无法编译原生浮窗", file=sys.stderr)
        return None
    module_cache = os.path.join(_CACHE_DIR, "swift-module-cache")
    try:
        os.makedirs(module_cache, exist_ok=True)
    except OSError:
        module_cache = None
    try:
        if os.path.isfile(_SWIFT_BIN):
            os.unlink(_SWIFT_BIN)
    except OSError:
        pass
    base = [swiftc, "-O", _SWIFT_SRC, "-o", _SWIFT_BIN]
    attempts = [base]
    if module_cache:
        # 先按标准命令编。受限环境默认 clang module cache 不可写时，
        # 再显式把 module cache 指到仓内 .cache 重试一次。
        attempts.append(base + ["-module-cache-path", module_cache])
    last_error = None
    last_output = ""
    for cmd in attempts:
        print("[hud] 编译 macOS 浮窗：%s" % " ".join(cmd), flush=True)
        try:
            got = subprocess.run(
                cmd, check=True, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True,
            )
            last_output = got.stdout or ""
        except (OSError, subprocess.CalledProcessError) as exc:
            last_error = exc
            last_output = getattr(exc, "stdout", "") or ""
            continue
        if os.path.isfile(_SWIFT_BIN):
            return _SWIFT_BIN
    if last_output:
        print(last_output, file=sys.stderr, end="")
    print("[hud] Swift 编译失败：%s" % last_error, file=sys.stderr)
    return None


def run_macos_backend(url, args):
    binary = ensure_swift_binary()
    if not binary:
        print("[hud] 原生浮窗不可用，改用浏览器预览。", file=sys.stderr)
        return False
    cmd = [binary, "--url", url, "--anchor", args.anchor]
    if args.no_follow:
        cmd.append("--no-follow")
    if args.interactive:
        cmd.append("--interactive")
    print("[hud] 启动原生浮窗：%s" % " ".join(cmd), flush=True)
    proc = None
    try:
        proc = subprocess.Popen(cmd)
    except OSError as exc:
        print("[hud] 启动原生浮窗失败：%s" % exc, file=sys.stderr)
        return False
    try:
        proc.wait()
    except KeyboardInterrupt:
        print("[hud] 收到退出信号，清理原生浮窗…", flush=True)
    finally:
        _stop_process(proc)
    return True


# ---------------------------------------------------------------------------
# Windows：免权限找模拟器 + 工作区
# ---------------------------------------------------------------------------

def windows_work_area():
    if sys.platform != "win32":
        return (0, 0, 1280, 720)
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    rect = wintypes.RECT()
    try:
        SPI_GETWORKAREA = 0x0030
        if user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
            return (
                int(rect.left), int(rect.top),
                int(rect.right - rect.left), int(rect.bottom - rect.top),
            )
    except Exception:
        pass
    try:
        return (0, 0, int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1)))
    except Exception:
        return (0, 0, 1280, 720)


def find_windows_emulator():
    """EnumWindows 找面积最大的模拟器窗口。返回 (x, y, w, h) 或 None。"""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    tokens = ("android emulator", "qemu", "base-arm64")
    best = {"area": 0, "rect": None}

    try:
        enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    except AttributeError:
        return None

    # 显式指明 64 位句柄类型，避免 ctypes 默认按 c_int 截断。
    try:
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.restype = wintypes.BOOL
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        user32.GetWindowRect.restype = wintypes.BOOL
        user32.EnumWindows.argtypes = [enum_proc, wintypes.LPARAM]
        user32.EnumWindows.restype = wintypes.BOOL
    except Exception:
        pass

    def _callback(hwnd, _lparam):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            length = int(user32.GetWindowTextLengthW(hwnd))
            title = ""
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                title = buf.value or ""
            if not any(token in title.lower() for token in tokens):
                return True
            rect = wintypes.RECT()
            if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return True
            width = int(rect.right - rect.left)
            height = int(rect.bottom - rect.top)
            if width < 240 or height < 180:
                return True
            area = width * height
            if area > best["area"]:
                best["area"] = area
                best["rect"] = (int(rect.left), int(rect.top), width, height)
        except Exception:
            pass
        return True

    try:
        user32.EnumWindows(enum_proc(_callback), 0)
    except Exception:
        return None
    return best["rect"]


def apply_windows_click_through(root, enabled):
    """WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST 实现真穿透。"""
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    try:
        user32.GetParent.argtypes = [wintypes.HWND]
        user32.GetParent.restype = wintypes.HWND
        user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.GetWindowLongW.restype = ctypes.c_long
        user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
        user32.SetWindowLongW.restype = ctypes.c_long
        user32.SetWindowPos.argtypes = [
            wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, ctypes.c_int, ctypes.c_uint,
        ]
        user32.SetWindowPos.restype = wintypes.BOOL
    except Exception:
        pass
    try:
        hwnd = root.winfo_id()
        parent = user32.GetParent(hwnd)
        if parent:
            hwnd = parent
        GWL_EXSTYLE = -20
        WS_EX_TRANSPARENT = 0x00000020
        WS_EX_TOPMOST = 0x00000008
        WS_EX_LAYERED = 0x00080000
        WS_EX_TOOLWINDOW = 0x00000080
        WS_EX_NOACTIVATE = 0x08000000
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        style |= WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_TOOLWINDOW
        if enabled:
            style |= WS_EX_TRANSPARENT | WS_EX_NOACTIVATE
        else:
            style &= ~(WS_EX_TRANSPARENT | WS_EX_NOACTIVATE)
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
        SWP_NOSIZE = 0x0001
        SWP_NOMOVE = 0x0002
        SWP_NOACTIVATE = 0x0010
        user32.SetWindowPos(hwnd, wintypes.HWND(-1), 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Windows / Linux：Tkinter 浮窗
# ---------------------------------------------------------------------------

class TkHud(object):
    WIDTH = 780
    HEIGHT = 228
    BG = "#101318"
    GOLD = "#d4af6a"
    GOLD_BRIGHT = "#f3d493"
    TEXT = "#e7e2d6"
    MUTED = "#a8a294"
    GREEN = "#7ee2a4"
    BLUE = "#8fd0ff"
    RED = "#ff9a8c"

    def __init__(self, args, opacity):
        import tkinter as tk
        self.tk = tk
        self.args = args
        self.opacity = opacity
        self.width = self.WIDTH
        self.height = self.HEIGHT
        self.dock = sys.platform == "win32" and not args.no_follow
        self.click_through = not args.interactive
        self._geometry = None

        self.root = tk.Tk()
        self.root.title("DS HUD")
        try:
            self.root.overrideredirect(True)
        except tk.TclError:
            pass
        try:
            self.root.attributes("-topmost", True)
        except tk.TclError:
            pass
        try:
            self.root.attributes("-alpha", opacity)
        except tk.TclError:
            pass
        self.root.configure(bg=self.BG)
        self.canvas = tk.Canvas(
            self.root, width=self.width, height=self.height,
            bg=self.BG, highlightthickness=0, bd=0,
        )
        self.canvas.pack(fill="both", expand=True)
        family = "Microsoft YaHei" if sys.platform == "win32" else "PingFang SC"
        self.font_title = (family, 13, "bold")
        self.font_body = (family, 10)
        self.font_small = (family, 9)
        self.font_tiny = (family, 8)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        try:
            self.root.bind("<Control-c>", lambda _event: self.close())
        except self.tk.TclError:
            pass
        self.root.update_idletasks()
        self._place_initial()
        if self.click_through:
            apply_windows_click_through(self.root, True)
        self.root.after(400, self._tick)

    def _place_initial(self):
        if self.dock:
            screen = windows_work_area()
        else:
            screen = (0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight())
        sx, sy, sw, sh = screen
        x = sx + max(0, (sw - self.width) // 2)
        y = sy + max(0, sh - self.height - 44)
        self._set_geometry(x, y)

    def _set_geometry(self, x, y):
        key = (int(x), int(y))
        if key == self._geometry:
            return
        self._geometry = key
        try:
            self.root.geometry("%dx%d+%d+%d" % (self.width, self.height, key[0], key[1]))
        except self.tk.TclError:
            pass

    def _follow(self):
        if not self.dock:
            return
        screen = windows_work_area()
        emulator = find_windows_emulator()
        if emulator:
            x, y, _w, _h = compute_dock_rect(
                emulator, (self.width, self.height), screen, self.args.anchor,
            )
        else:
            sx, sy, sw, sh = screen
            x = sx + max(0, sw - self.width - 12)
            y = sy + max(0, sh - self.height - 12)
        self._set_geometry(x, y)

    def _tick(self):
        try:
            state = hud_model.load_hud_state(self.args.state)
            events = hud_model.tail_hud_events(self.args.events)
            view = hud_model.build_view_model(state, events)
            self._render(view)
            self._follow()
        except Exception:
            # 单帧异常不能把浮窗带崩。
            pass
        try:
            self.root.after(400, self._tick)
        except self.tk.TclError:
            pass

    @staticmethod
    def _clip(text, limit):
        text = str(text or "")
        return text if len(text) <= limit else text[: max(1, limit - 1)] + "…"

    def _text(self, x, y, value, fill, font, anchor="w"):
        try:
            self.canvas.create_text(x, y, text=value, fill=fill, font=font, anchor=anchor)
        except self.tk.TclError:
            pass

    def _render(self, view):
        goal = view.get("goal") or {}
        scene = view.get("scene") or {}
        vitals = view.get("vitals") or {}
        brain = view.get("brain") or {}
        stats = view.get("stats") or {}
        plan = view.get("plan") or []
        events = view.get("events") or []
        width = self.width

        self.canvas.delete("all")
        self.canvas.create_rectangle(
            0, 0, width - 1, self.height - 1,
            fill=self.BG, outline="#4a3d24", width=1,
        )
        # 顶栏
        self._text(14, 15, self._clip(goal.get("title_cn") or "待命", 18), "#f0dcae", self.font_title)
        self._text(
            190, 16,
            "%s / %s" % (goal.get("deposited", 0), goal.get("target", 0)),
            "#d8d2c4", self.font_body,
        )
        self._text(300, 16, "+%s 背包" % goal.get("bag_logs", 0), self.GREEN, self.font_small)
        pct = goal.get("pct")
        try:
            pct = max(0.0, min(100.0, float(pct)))
        except (TypeError, ValueError):
            pct = 0.0
        self.canvas.create_rectangle(14, 27, width - 14, 37, fill="#1c2026", outline="#3a3428")
        fill_w = int((width - 28) * pct / 100.0)
        if fill_w > 0:
            self.canvas.create_rectangle(14, 27, 14 + fill_w, 37, fill=self.GOLD, outline="")
        self._text(width - 20, 32, "%d%%" % int(round(pct)), "#1a1408", self.font_tiny, anchor="e")

        phase_cn = self._clip(scene.get("phase_cn") or "未知", 6)
        scene_cn = self._clip(scene.get("label") or "未知", 6)
        self._text(width - 210, 16, "%s · %s" % (scene_cn, phase_cn), self.GOLD, self.font_body)
        est = scene.get("est_secs_to_night")
        if scene.get("kind") == "home":
            night = "家园"
        elif est is None:
            night = "距夜 --"
        else:
            night = "距夜 %ds" % int(round(float(est)))
        self._text(width - 108, 16, night, "#d8cfae", self.font_small)
        status_label = self._clip(view.get("status_label") or "引擎待命中", 10)
        status_color = self.GREEN if view.get("active") else self.MUTED
        self._text(width - 14, 32, status_label, status_color, self.font_small, anchor="e")

        # 指标条
        hp = vitals.get("hp")
        hunger = vitals.get("hunger")
        sanity = vitals.get("sanity")
        self._text(14, 56, "HP %s" % ("--" if hp is None else int(round(float(hp)))), self.RED if vitals.get("hp_warn") else self.TEXT, self.font_body)
        self._text(84, 56, "饱食 %s" % ("--" if hunger is None else int(round(float(hunger)))), self.RED if vitals.get("hunger_warn") else self.TEXT, self.font_body)
        self._text(164, 56, "理智 %s" % ("--" if sanity is None else int(round(float(sanity)))), self.RED if vitals.get("sanity_warn") else self.TEXT, self.font_body)
        speed = vitals.get("speed_ups")
        self._text(244, 56, "移速 %s u/s" % ("--" if speed is None else speed), self.MUTED, self.font_small)
        free = vitals.get("free_slots")
        self._text(340, 56, "空位 %s" % ("--" if free is None else free), self.MUTED, self.font_small)

        x = 440
        for row in (view.get("waterlines") or [])[:3]:
            status = str(row.get("status") or "").upper()
            color = self.GREEN if status == "FULL" else (self.BLUE if status == "SWEEP" else self.RED)
            label = "%s%s·%s" % (row.get("cn", ""), row.get("have", 0), row.get("mark", "?"))
            self._text(x, 56, label, color, self.font_small)
            x += 74
        self._text(width - 150, 56, "砍%s 挖%s 脑%s" % (
            stats.get("trees_chopped", 0),
            stats.get("stumps_dug", 0),
            stats.get("cortex_calls", 0),
        ), self.MUTED, self.font_small)

        # 大脑
        source_cn = brain.get("source_cn") or "本地兜底"
        badge = "大脑" if source_cn == "大脑 OpenCode Go" else ("脊髓" if source_cn == "脊髓反射" else "兜底")
        badge_color = self.GOLD_BRIGHT if badge == "大脑" else (self.RED if badge == "脊髓" else self.MUTED)
        self._text(14, 79, "[%s]" % badge, badge_color, self.font_small)
        self._text(58, 79, self._clip(brain.get("thought") or "等待引擎输出…", 82), "#ded7c6", self.font_body)

        # 计划面包屑
        if plan:
            pieces = []
            for row in plan[:6]:
                status = str(row.get("status") or "pending")
                mark = {"done": "✓", "active": "▶", "failed": "✕"}.get(status, "○")
                pieces.append("%s %s" % (mark, row.get("label") or row.get("tool") or "步骤"))
            plan_text = "  ›  ".join(pieces)
        else:
            plan_text = "○ 暂无任务"
        self._text(14, 101, self._clip(plan_text, 96), self.MUTED, self.font_small)

        # 事件流水（最新 5 条）
        tone_color = {
            "ok": self.GREEN, "warn": self.GOLD, "reflex": self.RED,
            "done": self.BLUE, "err": self.RED,
        }
        y = 121
        for row in events[:5]:
            self._text(14, y, str(row.get("time") or "--:--:--"), "#777264", self.font_small)
            self._text(84, y, "[%s]" % self._clip(row.get("badge") or "事件", 5),
                       tone_color.get(row.get("tone"), self.GREEN), self.font_small)
            self._text(138, y, self._clip(row.get("text") or "", 66), "#c9c2b2", self.font_small)
            y += 17
        if not events:
            self._text(14, 121, "等待第一条事件…", self.MUTED, self.font_small)

    def run(self):
        self.root.mainloop()

    def close(self):
        try:
            self.root.destroy()
        except Exception:
            pass


def run_tk_backend(args, opacity):
    try:
        app = TkHud(args, opacity)
    except Exception as exc:
        print("[hud] Tk 浮窗启动失败：%s" % exc, file=sys.stderr)
        return False
    try:
        app.run()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            app.close()
        except Exception:
            pass
    return True


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser():
    parser = argparse.ArgumentParser(
        description="宿主机透明置顶只读 HUD（不注入游戏、不碰 adb）",
    )
    parser.add_argument("--state", default=_DEFAULT_STATE, help="hud_state.json 路径")
    parser.add_argument("--events", default=_DEFAULT_EVENTS, help="hud_events.jsonl 路径")
    parser.add_argument("--anchor", choices=list(ANCHORS), default="bottom", help="停靠位置")
    parser.add_argument("--opacity", type=float, default=0.84, help="0.3~1.0")
    parser.add_argument("--port", type=int, default=None, help="0=自动分配；--web 默认 8765")
    parser.add_argument("--web", action="store_true", help="只起浏览器预览服务")
    parser.add_argument("--no-follow", action="store_true", help="不跟随模拟器")
    parser.add_argument("--interactive", action="store_true", help="允许鼠标交互（默认穿透）")
    parser.add_argument("--backend", choices=list(BACKENDS), default="auto")
    return parser


def resolve_backend(args):
    if args.web:
        return "web"
    if args.backend != "auto":
        return args.backend
    if sys.platform == "darwin":
        return "macos"
    if sys.platform == "win32":
        return "tk"
    # 无 DISPLAY 的 Linux 直接给浏览器地址，别去碰 Tk。
    if sys.platform.startswith("linux") and not (
        os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
    ):
        return "web"
    return "tk"


def _alpha_text(opacity):
    return ("%.2f" % opacity).rstrip("0").rstrip(".") or "0"


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        opacity = float(args.opacity)
    except (TypeError, ValueError):
        opacity = 0.84
    opacity = max(0.3, min(1.0, opacity))
    if args.port is None:
        port = 8765 if args.web else 0
    else:
        port = max(0, min(65535, int(args.port)))
    backend = resolve_backend(args)

    try:
        server = make_server(args.state, args.events, port=port)
    except OSError as exc:
        print("[hud] 无法绑定 127.0.0.1:%s：%s" % (port, exc), file=sys.stderr)
        return 1
    actual_port = int(server.server_address[1])
    web_url = "http://127.0.0.1:%d/?mode=web" % actual_port
    hud_url = "http://127.0.0.1:%d/?alpha=%s" % (actual_port, _alpha_text(opacity))

    install_signal_handlers()
    worker = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True,
    )
    worker.start()
    print("[hud] 只读服务 %s（state=%s）" % (hud_url, args.state), flush=True)

    try:
        if backend == "web":
            print(web_url, flush=True)
            _wait_forever()
        elif backend == "macos":
            if not run_macos_backend(hud_url, args):
                print(web_url, flush=True)
                _wait_forever()
        else:
            if not run_tk_backend(args, opacity):
                print(web_url, flush=True)
                _wait_forever()
    except KeyboardInterrupt:
        print("[hud] 退出。", flush=True)
    finally:
        try:
            server.shutdown()
        except Exception:
            pass
        try:
            server.server_close()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
