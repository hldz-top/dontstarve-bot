#!/usr/bin/env python3
"""宿主机高光录屏。给人宣传插件用，不注入游戏、不在模拟器里画窗。

流水线固定为：

    adb shell screenrecord  →  设备端 SIGINT（写完 MP4 moov）  →  等 adb 退出
    →  adb pull  →  删除本次 /sdcard/ 临时文件  →  增量更新 manifest.json

宿主机直接 SIGINT 会让 adb 立刻退出，设备上的 screenrecord 收不到信号，
拉回来的 MP4 没有 moov，播不了。提前收片必须先给设备送 INT。

``HighlightRecorder`` 可以包在战斗、种田、六锅烹饪、家园升星脚本外面。
``with`` 退出时一定会收片，就算脚本自己抛了错。录屏启动失败不会把脚本掐掉。

离线单测注入 ``runner`` / ``popen_fn``，不要连真机。没有人点头，不要自己跑 adb。
"""
import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime


SCREENRECORD_MIN_S = 5
SCREENRECORD_MAX_S = 180
DEFAULT_DURATION = 30
DEFAULT_BIT_RATE = 8000000
DEFAULT_OUT_DIR = "highlights"
DEFAULT_SERIAL = "emulator-5554"
MANIFEST_NAME = "manifest.json"
REMOTE_DIR = "/sdcard"
# 设备 screenrecord 收到 INT 后还要把 moov 刷到 /sdcard，再 pull。
MOOV_FLUSH_S = 0.35

# ADB 环境变量 → PATH 里的 adb → 本机 SDK → Homebrew。后两个只在文件存在时采用。
USER_SDK_ADB = "/Users/hldz2/Library/Android/sdk/platform-tools/adb"
HOMEBREW_ADB = "/opt/homebrew/share/android-commandlinetools/platform-tools/adb"
ADB_FALLBACKS = (USER_SDK_ADB, HOMEBREW_ADB)

CATEGORIES = ("combat", "cooking", "farming", "transplant", "upgrade")
CATEGORY_LABELS = {
    "combat": "战斗",
    "cooking": "烹饪",
    "farming": "种田",
    "transplant": "移植",
    "upgrade": "升级",
}
CATEGORY_ALIASES = {
    "combat": "combat",
    "战斗": "combat",
    "cooking": "cooking",
    "cook": "cooking",
    "烹饪": "cooking",
    "farming": "farming",
    "farm": "farming",
    "种田": "farming",
    "transplant": "transplant",
    "移植": "transplant",
    "upgrade": "upgrade",
    "升级": "upgrade",
}


def resolve_adb(env=None, which=None, isfile=None):
    """按仓库约定解析 adb。空环境变量不当成路径。"""
    env = os.environ if env is None else env
    which = shutil.which if which is None else which
    isfile = os.path.isfile if isfile is None else isfile
    explicit = str(env.get("ADB") or "").strip()
    if explicit:
        return explicit
    for name in ("adb", "adb.exe"):
        found = which(name)
        if found:
            return found
    for path in ADB_FALLBACKS:
        try:
            if isfile(path):
                return path
        except OSError:
            continue
    return ADB_FALLBACKS[-1]


def resolve_serial(env=None):
    env = os.environ if env is None else env
    serial = str(env.get("GAME_SERIAL") or "").strip()
    return serial or DEFAULT_SERIAL


def clamp_duration(seconds, lo=SCREENRECORD_MIN_S, hi=SCREENRECORD_MAX_S):
    """screenrecord 单段最长 180 秒。太短的成片没宣传价值，下限 5 秒。"""
    if isinstance(seconds, bool):
        return lo
    try:
        number = float(seconds)
    except (TypeError, ValueError):
        return lo
    if number != number or number in (float("inf"), float("-inf")):
        return lo
    try:
        value = int(number + 0.5) if number >= 0 else int(number)
    except OverflowError:
        return lo
    if value < lo:
        return lo
    if value > hi:
        return hi
    return value


def clamp_bit_rate(bit_rate, default=DEFAULT_BIT_RATE):
    if isinstance(bit_rate, bool):
        return default
    try:
        value = int(bit_rate)
    except (TypeError, ValueError):
        return default
    if value <= 0:
        return default
    if value > 100000000:
        return 100000000
    return value


def normalize_category(category):
    text = str(category or "").strip().lower()
    if text in CATEGORY_ALIASES:
        return CATEGORY_ALIASES[text]
    # 中文别名大小写折叠用不上，再按原文对一次。
    raw = str(category or "").strip()
    if raw in CATEGORY_ALIASES:
        return CATEGORY_ALIASES[raw]
    safe = re.sub(r"[^a-z0-9_\-]+", "", text)
    return safe or "combat"


def default_title(category):
    return "%s高光" % CATEGORY_LABELS.get(category, category or "高光")


def interrupt_pause(duration):
    """CLI 略早于 time-limit 醒来，让退出时的 SIGINT 负责封 moov。"""
    duration = float(duration)
    if duration <= 1:
        return duration
    return max(0.0, duration - 0.5)


def screenrecord_argv(adb, serial, remote_path, duration, bit_rate):
    return [
        str(adb), "-s", str(serial), "shell", "screenrecord",
        "--bit-rate", str(int(bit_rate)),
        "--time-limit", str(int(duration)),
        remote_path,
    ]


def pull_argv(adb, serial, remote_path, local_path):
    return [str(adb), "-s", str(serial), "pull", remote_path, local_path]


def cleanup_argv(adb, serial, remote_path):
    if not safe_remote_path(remote_path):
        raise ValueError("refuse to delete unsafe remote path")
    return [str(adb), "-s", str(serial), "shell", "rm", "-f", remote_path]


def device_sigint_argv(adb, serial):
    """给设备上的 screenrecord 送 INT，让它自己写完 moov 再退出。

    只用 INT。SIGKILL 会留下没有 moov 的废片。宿主机 adb 的 SIGINT 不能当
    第一刀：adb 会马上死掉，INT 传不进设备。
    """
    return [
        str(adb), "-s", str(serial), "shell",
        "kill -INT $(pidof screenrecord)",
    ]


def mp4_has_moov(path):
    """按 MP4 顶层 box 走一遍，看到 moov 才算能播。

    只读 8/16 字节盒头，用 seek 跳过载荷，不把几十 MB 成片读进内存。
    size==1 是 64-bit largesize；size==0 表示这个盒一直延伸到文件尾。
    文件不存在、太短或结构坏了都返回 False。
    """
    try:
        file_size = os.path.getsize(path)
    except OSError:
        return False
    if file_size < 8:
        return False
    try:
        with open(path, "rb") as fh:
            offset = 0
            while offset + 8 <= file_size:
                fh.seek(offset)
                header = fh.read(8)
                if len(header) < 8:
                    return False
                size = int.from_bytes(header[:4], "big")
                box_type = header[4:8]
                header_len = 8
                if size == 1:
                    ext = fh.read(8)
                    if len(ext) < 8:
                        return False
                    size = int.from_bytes(ext, "big")
                    header_len = 16
                elif size == 0:
                    size = file_size - offset
                if size < header_len or offset + size > file_size:
                    return False
                if box_type == b"moov":
                    return True
                next_offset = offset + size
                if next_offset <= offset:
                    return False
                offset = next_offset
    except (OSError, ValueError, OverflowError):
        return False
    return False


def safe_remote_path(path):
    """只允许删我们自己放到 /sdcard/ 根上的单个 mp4，不许扫目录。"""
    if not isinstance(path, str):
        return False
    if not path.startswith(REMOTE_DIR + "/"):
        return False
    name = path[len(REMOTE_DIR) + 1:]
    if not name or "/" in name or "\\" in name or ".." in name:
        return False
    if not name.endswith(".mp4"):
        return False
    if not re.match(r"^[A-Za-z0-9_.\-]+\.mp4$", name):
        return False
    return True


def manifest_path(out_dir):
    return os.path.join(out_dir or DEFAULT_OUT_DIR, MANIFEST_NAME)


def load_manifest(path):
    if not path or not os.path.isfile(path):
        return {"version": 1, "videos": []}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {"version": 1, "videos": []}
    if isinstance(data, list):
        videos = [row for row in data if isinstance(row, dict)]
        return {"version": 1, "videos": videos}
    if isinstance(data, dict):
        videos = data.get("videos")
        if not isinstance(videos, list):
            videos = data.get("clips") or data.get("highlights") or []
        if not isinstance(videos, list):
            videos = []
        out = dict(data)
        out["videos"] = [row for row in videos if isinstance(row, dict)]
        out.setdefault("version", 1)
        return out
    return {"version": 1, "videos": []}


def save_manifest(path, manifest):
    folder = os.path.dirname(os.path.abspath(path))
    if folder:
        os.makedirs(folder, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


def append_video(path, entry):
    manifest = load_manifest(path)
    videos = list(manifest.get("videos") or [])
    videos.append(entry)
    manifest["videos"] = videos
    manifest["version"] = 1
    if entry.get("stopped_at"):
        manifest["updated_at"] = entry["stopped_at"]
    save_manifest(path, manifest)
    return manifest


def list_highlights(out_dir=DEFAULT_OUT_DIR, manifest=None):
    path = manifest or manifest_path(out_dir)
    return list(load_manifest(path).get("videos") or [])


def _iso(when):
    if isinstance(when, datetime):
        return when.strftime("%Y-%m-%dT%H:%M:%S")
    return str(when)


def _call_runner(runner, argv, timeout):
    try:
        return runner(list(argv), timeout=timeout)
    except TypeError:
        return runner(list(argv))


def _returncode(got):
    if got is None:
        return 0
    if isinstance(got, int):
        return got
    code = getattr(got, "returncode", None)
    if code is None:
        return 0
    return int(code)


class HighlightRecorder(object):
    """可复用的录屏上下文。``start`` / ``stop`` 或 ``with`` 都行。

    ``runner`` 跑 pull / rm 这类短命令，``popen_fn`` 拉起长时间的 screenrecord。
    两者都可以换成假的，单测不碰 adb。
    """

    def __init__(
        self,
        title="",
        category="combat",
        duration=DEFAULT_DURATION,
        bit_rate=DEFAULT_BIT_RATE,
        out_dir=DEFAULT_OUT_DIR,
        serial=None,
        adb=None,
        runner=None,
        popen_fn=None,
        dry_run=False,
        now_fn=None,
        env=None,
        stop_timeout=15,
        sleep_fn=None,
    ):
        self.env = os.environ if env is None else env
        self.category = normalize_category(category)
        self.title = str(title or "").strip() or default_title(self.category)
        self.requested_duration = duration
        self.duration = clamp_duration(duration)
        self.bit_rate = clamp_bit_rate(bit_rate)
        self.out_dir = out_dir or DEFAULT_OUT_DIR
        self.serial = serial or resolve_serial(self.env)
        self.adb = adb or resolve_adb(self.env)
        self.runner = runner if runner is not None else _default_runner
        self.popen_fn = popen_fn if popen_fn is not None else _default_popen
        self.dry_run = bool(dry_run)
        self.now_fn = now_fn or datetime.now
        self.stop_timeout = stop_timeout
        self.sleep_fn = time.sleep if sleep_fn is None else sleep_fn
        self.proc = None
        self.started = False
        self.stopped = False
        self.error = None
        self.commands = []
        self.signals = []
        self.trace = []
        self.result = None
        self.entry = None
        self.remote_path = None
        self.local_path = None
        self.clip_id = None
        self.started_at = None
        self.stopped_at = None
        self._seq = 0

    def start(self):
        if self.started or self.error:
            return self
        now = self._now()
        self._seq += 1
        stamp = now.strftime("%Y%m%d_%H%M%S")
        self.clip_id = "hl_%s_%s_%02d" % (stamp, self.category, self._seq)
        remote_name = self.clip_id + ".mp4"
        self.remote_path = REMOTE_DIR + "/" + remote_name
        if not safe_remote_path(self.remote_path):
            self.error = ValueError("unsafe remote path")
            return self
        self.local_path = os.path.join(self.out_dir, remote_name)
        self.started_at = _iso(now)
        cmd = screenrecord_argv(
            self.adb, self.serial, self.remote_path, self.duration, self.bit_rate,
        )
        self.commands.append(list(cmd))
        self.trace.append(("screenrecord", list(cmd)))
        if self.dry_run:
            self.started = True
            return self
        try:
            os.makedirs(self.out_dir, exist_ok=True)
        except OSError as exc:
            self.error = exc
            self.trace.append(("popen_error", str(exc)))
            return self
        try:
            self.proc = self.popen_fn(list(cmd))
        except Exception as exc:
            self.error = exc
            self.trace.append(("popen_error", str(exc)))
            return self
        self.started = True
        return self

    def stop(self):
        if self.stopped and self.result is not None:
            return self.result
        self.stopped = True
        if not self.started:
            return self._finish_not_started()
        errors = []
        finalized = True
        if self.dry_run:
            self._note_signal(signal.SIGINT)
            self._plan_pull()
            self._plan_cleanup()
        else:
            # 顺序不能换：先让设备 screenrecord 写完 moov，等 adb 退出，再 pull。
            try:
                finalized = self._interrupt()
            except Exception as exc:
                finalized = False
                errors.append("signal: %s" % exc)
            if self._pull(errors) and not mp4_has_moov(self.local_path):
                errors.append("mp4 missing moov atom")
                finalized = False
            self._cleanup_remote(errors)
        return self._finish(errors, finalized=finalized, write=not self.dry_run)

    def __enter__(self):
        try:
            self.start()
        except Exception as exc:
            # 包在种田/战斗脚本外时，录屏挂了也不能把正事掐掉。
            self.error = exc
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            self.stop()
        except Exception as stop_exc:
            self.error = self.error or stop_exc
        return False

    def _now(self):
        value = self.now_fn()
        if not isinstance(value, datetime):
            raise TypeError("now_fn must return datetime")
        return value

    def _note_signal(self, sig):
        self.signals.append(sig)
        self.trace.append(("signal", int(sig)))

    def _plan_pull(self):
        cmd = pull_argv(self.adb, self.serial, self.remote_path, self.local_path)
        self.commands.append(list(cmd))
        self.trace.append(("pull", list(cmd)))
        return cmd

    def _plan_cleanup(self):
        cmd = cleanup_argv(self.adb, self.serial, self.remote_path)
        self.commands.append(list(cmd))
        self.trace.append(("cleanup", list(cmd)))
        return cmd

    def _send_sigint(self, proc):
        send = getattr(proc, "send_signal", None)
        if callable(send):
            send(signal.SIGINT)
            self._note_signal(signal.SIGINT)
            return
        pid = getattr(proc, "pid", None)
        if not pid:
            raise RuntimeError("screenrecord process has no pid")
        os.kill(pid, signal.SIGINT)
        self._note_signal(signal.SIGINT)

    def _wait_proc(self, proc):
        wait = getattr(proc, "wait", None)
        if not callable(wait):
            return True
        try:
            wait(timeout=self.stop_timeout)
        except TypeError:
            wait()
        except subprocess.TimeoutExpired:
            return False
        poll = getattr(proc, "poll", None)
        if callable(poll):
            try:
                if poll() is None and getattr(proc, "returncode", None) is None:
                    return False
            except Exception:
                pass
        return True

    def _proc_already_exited(self, proc):
        poll = getattr(proc, "poll", None)
        if not callable(poll):
            return None
        try:
            return poll()
        except Exception:
            return None

    def _interrupt(self):
        proc = self.proc
        if proc is None:
            self._note_signal(signal.SIGINT)
            return True
        # 录满 --time-limit 时 adb 已经自己退出。再 kill 设备进程只会打到下一轮。
        code = self._proc_already_exited(proc)
        if code is not None:
            self.trace.append(("already_exited", code))
            return True
        # 先给设备 screenrecord 送 INT，等它写完 moov、adb 自然退出，再 pull。
        cmd = device_sigint_argv(self.adb, self.serial)
        self.commands.append(list(cmd))
        self.trace.append(("device_sigint", list(cmd)))
        self._note_signal(signal.SIGINT)
        try:
            _call_runner(self.runner, cmd, timeout=self.stop_timeout)
        except Exception as exc:
            self.trace.append(("device_sigint_error", str(exc)))
        if self._wait_proc(proc):
            try:
                self.sleep_fn(MOOV_FLUSH_S)
            except Exception:
                pass
            return True
        # 设备 INT 之后 adb 还活着，才兜底宿主机 SIGINT。这刀经常封不上 moov。
        try:
            self._send_sigint(proc)
        except Exception as exc:
            self.trace.append(("host_sigint_error", str(exc)))
        if self._wait_proc(proc):
            return True
        kill = getattr(proc, "kill", None)
        if callable(kill):
            try:
                kill()
                self.trace.append(("host_kill", getattr(proc, "pid", None)))
            except Exception as exc:
                self.trace.append(("host_kill_error", str(exc)))
        return False

    def _pull(self, errors):
        cmd = self._plan_pull()
        try:
            folder = os.path.dirname(os.path.abspath(self.local_path))
            if folder:
                os.makedirs(folder, exist_ok=True)
            got = _call_runner(self.runner, cmd, timeout=120)
        except Exception as exc:
            errors.append("pull: %s" % exc)
            return False
        if _returncode(got) != 0:
            errors.append("pull: exit %s" % _returncode(got))
            return False
        return True

    def _cleanup_remote(self, errors):
        try:
            cmd = self._plan_cleanup()
        except ValueError as exc:
            errors.append("cleanup: %s" % exc)
            return False
        try:
            got = _call_runner(self.runner, cmd, timeout=30)
        except Exception as exc:
            errors.append("cleanup: %s" % exc)
            return False
        if _returncode(got) != 0:
            errors.append("cleanup: exit %s" % _returncode(got))
            return False
        return True

    def _file_size(self):
        try:
            return os.path.getsize(self.local_path)
        except OSError:
            return None

    def _build_entry(self, errors, finalized):
        stopped = self.stopped_at or self.started_at
        return {
            "id": self.clip_id,
            "title": self.title,
            "category": self.category,
            "category_label": CATEGORY_LABELS.get(self.category, self.category),
            "duration_s": self.duration,
            "bit_rate": self.bit_rate,
            "serial": self.serial,
            "remote_path": self.remote_path,
            "local_path": self.local_path,
            "started_at": self.started_at,
            "stopped_at": stopped,
            "date": (self.started_at or "")[:10],
            "bytes": None if self.dry_run else self._file_size(),
            "dry_run": self.dry_run,
            "ok": not errors,
            "finalized": bool(finalized) and not errors,
            "errors": list(errors),
        }

    def _finish(self, errors, finalized, write):
        try:
            self.stopped_at = _iso(self._now())
        except Exception:
            self.stopped_at = self.started_at
        entry = self._build_entry(errors, finalized)
        self.entry = entry
        manifest = manifest_path(self.out_dir)
        if write:
            try:
                append_video(manifest, entry)
                self.trace.append(("manifest", manifest))
            except Exception as exc:
                errors.append("manifest: %s" % exc)
                entry["errors"] = list(errors)
                entry["ok"] = False
        code = "DRY_RUN" if self.dry_run else ("OK" if entry.get("ok") else "FAILED")
        self.result = {
            "ok": bool(entry.get("ok")),
            "code": code,
            "dry_run": self.dry_run,
            "title": self.title,
            "category": self.category,
            "duration": self.duration,
            "requested_duration": self.requested_duration,
            "bit_rate": self.bit_rate,
            "serial": self.serial,
            "adb": self.adb,
            "remote_path": self.remote_path,
            "local_path": self.local_path,
            "manifest": manifest,
            "commands": self.commands,
            "signals": [int(sig) for sig in self.signals],
            "entry": entry,
            "errors": list(entry.get("errors") or []),
        }
        return self.result

    def _finish_not_started(self):
        reason = "NOT_STARTED" if self.error is None else "START_FAILED"
        self.result = {
            "ok": False,
            "code": reason,
            "dry_run": self.dry_run,
            "title": self.title,
            "category": self.category,
            "duration": self.duration,
            "requested_duration": self.requested_duration,
            "bit_rate": self.bit_rate,
            "serial": self.serial,
            "adb": self.adb,
            "remote_path": self.remote_path,
            "local_path": self.local_path,
            "manifest": manifest_path(self.out_dir),
            "commands": self.commands,
            "signals": [int(sig) for sig in self.signals],
            "entry": None,
            "errors": [str(self.error)] if self.error else ["not started"],
        }
        return self.result


def _default_runner(argv, timeout=120):
    return subprocess.run(list(argv), capture_output=True, timeout=timeout)


def _default_popen(argv):
    return subprocess.Popen(list(argv), stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def record_clip(
    title="",
    category="combat",
    duration=DEFAULT_DURATION,
    bit_rate=DEFAULT_BIT_RATE,
    out_dir=DEFAULT_OUT_DIR,
    serial=None,
    adb=None,
    runner=None,
    popen_fn=None,
    dry_run=False,
    now_fn=None,
    env=None,
    sleep_fn=None,
    stop_timeout=15,
):
    """阻塞录一段。上下文管理器才是包脚本的用法；CLI 走这里。"""
    rec = HighlightRecorder(
        title=title,
        category=category,
        duration=duration,
        bit_rate=bit_rate,
        out_dir=out_dir,
        serial=serial,
        adb=adb,
        runner=runner,
        popen_fn=popen_fn,
        dry_run=dry_run,
        now_fn=now_fn,
        env=env,
        stop_timeout=stop_timeout,
        sleep_fn=sleep_fn,
    )
    with rec:
        if rec.started and not rec.dry_run:
            pause = interrupt_pause(rec.duration)
            (sleep_fn or time.sleep)(pause)
    if rec.result is None:
        rec.stop()
    return rec.result


def format_video_line(index, video):
    title = video.get("title") or "(无标题)"
    category = video.get("category") or "-"
    duration = video.get("duration_s", video.get("duration", "-"))
    path = video.get("local_path") or video.get("remote_path") or "-"
    return "%d. [%s] %s  %ss  %s" % (index, category, title, duration, path)


def format_plan(result):
    lines = [
        "dry-run：不会调用 adb，也不会写 manifest",
        "标题: %s" % result.get("title"),
        "分类: %s" % result.get("category"),
        "时长: %ss（限制在 %s..%s）" % (
            result.get("duration"), SCREENRECORD_MIN_S, SCREENRECORD_MAX_S,
        ),
        "码率: %s" % result.get("bit_rate"),
        "设备: %s" % result.get("serial"),
        "远端: %s" % result.get("remote_path"),
        "本地: %s" % result.get("local_path"),
        "退出: 设备 SIGINT → 等 moov → pull → rm -f 远端临时文件 → manifest.json",
    ]
    for cmd in result.get("commands") or []:
        lines.append("  " + " ".join(str(part) for part in cmd))
    return "\n".join(lines)


def build_parser():
    parser = argparse.ArgumentParser(
        description="宿主机高光录屏（screenrecord → pull → 清理 /sdcard 临时文件）",
    )
    parser.add_argument("--title", default="", help="成片标题，写入 manifest")
    parser.add_argument(
        "--category", default="combat",
        help="分类，如 combat/cooking/farming/transplant/upgrade",
    )
    parser.add_argument(
        "--duration", type=float, default=DEFAULT_DURATION,
        help="秒。screenrecord 单段上限 180，自动夹到 5..180",
    )
    parser.add_argument(
        "--bit-rate", type=int, default=DEFAULT_BIT_RATE, dest="bit_rate",
        help="默认 8000000",
    )
    parser.add_argument(
        "--out-dir", default=DEFAULT_OUT_DIR,
        help="本地目录，默认 highlights，manifest.json 也写在这里",
    )
    parser.add_argument(
        "--list", action="store_true", dest="list_clips",
        help="列出 manifest.json 里的全部高光，不录新片",
    )
    parser.add_argument("--dry-run", action="store_true", help="只打印计划，不调用 adb")
    parser.add_argument("--json", action="store_true", dest="as_json", help="机器可读输出")
    return parser


def _emit(payload, as_json, text=None):
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return
    if text is not None:
        print(text)
        return
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def main(argv=None, runner=None, popen_fn=None, env=None, sleep_fn=None, now_fn=None):
    args = build_parser().parse_args(argv)
    if args.list_clips:
        videos = list_highlights(args.out_dir)
        payload = {
            "count": len(videos),
            "manifest": manifest_path(args.out_dir),
            "videos": videos,
        }
        if args.as_json:
            _emit(payload, True)
        elif not videos:
            print("manifest 里还没有高光（%s）" % payload["manifest"])
        else:
            print("高光 %d 条（%s）" % (len(videos), payload["manifest"]))
            for index, video in enumerate(videos, 1):
                print(format_video_line(index, video))
        return 0
    try:
        result = record_clip(
            title=args.title,
            category=args.category,
            duration=args.duration,
            bit_rate=args.bit_rate,
            out_dir=args.out_dir,
            runner=runner,
            popen_fn=popen_fn,
            dry_run=args.dry_run,
            now_fn=now_fn,
            env=env,
            sleep_fn=sleep_fn,
        )
    except Exception as exc:
        print("录屏没有启动：%s" % exc, file=sys.stderr)
        return 1
    if args.as_json:
        _emit(result, True)
    elif args.dry_run:
        print(format_plan(result))
    elif result.get("ok"):
        print(result.get("local_path") or "")
    else:
        print(result.get("code") or "FAILED", file=sys.stderr)
        if result.get("local_path"):
            print(result["local_path"], file=sys.stderr)
    if args.dry_run:
        return 0
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
