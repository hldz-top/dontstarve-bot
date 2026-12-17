#!/usr/bin/env python3
"""高光录屏与中文日报的离线单测。不连 adb，不读模拟器。"""
import io
import json
import os
import signal
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime

import daily_report as DR
import highlight_recorder as HR


SDK_ADB = "/Users/hldz2/Library/Android/sdk/platform-tools/adb"
BREW_ADB = "/opt/homebrew/share/android-commandlinetools/platform-tools/adb"
DAY = "2026-04-10"


def _completed(argv, code=0, stdout=b"", stderr=b""):
    return subprocess.CompletedProcess(list(argv), code, stdout, stderr)


class FakeProc(object):
    def __init__(self, log):
        self.log = log
        self.pid = 4242
        self.returncode = None
        self.signals = []
        self.killed = False

    def send_signal(self, sig):
        self.signals.append(sig)
        self.log.append(("signal", sig))

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        self.log.append(("wait", timeout))
        self.returncode = 0
        return 0

    def kill(self):
        self.killed = True
        self.returncode = -9
        self.log.append(("host_kill", self.pid))


class TimeoutProc(object):
    def __init__(self, log):
        self.log = log
        self.pid = 7
        self.returncode = None
        self.signals = []

    def send_signal(self, sig):
        self.signals.append(sig)
        self.log.append(("signal", sig))

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        self.log.append(("wait_timeout", timeout))
        raise subprocess.TimeoutExpired(["screenrecord"], timeout or 1)

    def kill(self):
        self.returncode = -9
        self.log.append(("host_kill", self.pid))


def _mp4_box(box_type, payload=b"", largesize=False):
    if largesize:
        size = 16 + len(payload)
        return b"\x00\x00\x00\x01" + box_type + size.to_bytes(8, "big") + payload
    size = 8 + len(payload)
    return size.to_bytes(4, "big") + box_type + payload


def _valid_mp4():
    return (
        _mp4_box(b"ftyp", b"isom")
        + _mp4_box(b"mdat", b"\x00" * 32)
        + _mp4_box(b"moov", b"mvhd")
    )


def _write_bytes(path, data):
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)


def _runner(log, fail_pull=False, on_pull=None):
    def runner(argv, timeout=None):
        argv = list(argv)
        log.append(("run", argv))
        if fail_pull and "pull" in argv:
            return _completed(argv, code=1, stderr=b"pull failed")
        if "pull" in argv and argv:
            payload = _valid_mp4() if on_pull is None else on_pull
            if payload is not None:
                _write_bytes(argv[-1], payload)
        return _completed(argv, code=0)

    return runner


def _popen(log, proc):
    spawned = []

    def popen(argv):
        spawned.append(list(argv))
        log.append(("popen", list(argv)))
        return proc

    popen.spawned = spawned
    return popen


def _recorder(tmp, log, proc=None, **kwargs):
    proc = proc or FakeProc(log)
    kwargs.setdefault("adb", "/fake/adb")
    kwargs.setdefault("serial", "emulator-5554")
    kwargs.setdefault("out_dir", tmp)
    kwargs.setdefault("runner", _runner(log))
    kwargs.setdefault("popen_fn", _popen(log, proc))
    kwargs.setdefault("now_fn", lambda: datetime(2026, 4, 10, 21, 0, 0))
    kwargs.setdefault("sleep_fn", lambda seconds: None)
    rec = HR.HighlightRecorder(**kwargs)
    rec._test_proc = proc
    return rec


def _run_recorder(argv, **kwargs):
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = HR.main(argv, **kwargs)
    return code, buf.getvalue()


def _run_report(argv, **kwargs):
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = DR.main(argv, **kwargs)
    return code, buf.getvalue()


class AdbResolveTests(unittest.TestCase):
    def test_fallback_order_matches_repo_rule(self):
        self.assertEqual(HR.USER_SDK_ADB, SDK_ADB)
        self.assertEqual(HR.HOMEBREW_ADB, BREW_ADB)
        self.assertEqual(HR.ADB_FALLBACKS, (SDK_ADB, BREW_ADB))
        self.assertEqual(HR.DEFAULT_SERIAL, "emulator-5554")
        self.assertEqual(HR.DEFAULT_BIT_RATE, 8000000)
        self.assertEqual(HR.SCREENRECORD_MIN_S, 5)
        self.assertEqual(HR.SCREENRECORD_MAX_S, 180)

    def test_env_beats_path_beats_sdk_beats_homebrew(self):
        self.assertEqual(
            HR.resolve_adb(env={"ADB": "/from/env"}, which=lambda name: "/from/path"),
            "/from/env",
        )
        self.assertEqual(
            HR.resolve_adb(env={"ADB": "  "}, which=lambda name: "/from/path"),
            "/from/path",
        )
        self.assertEqual(
            HR.resolve_adb(env={}, which=lambda name: None, isfile=lambda path: path == SDK_ADB),
            SDK_ADB,
        )
        self.assertEqual(
            HR.resolve_adb(env={}, which=lambda name: None, isfile=lambda path: path == BREW_ADB),
            BREW_ADB,
        )
        self.assertEqual(
            HR.resolve_adb(env={}, which=lambda name: None, isfile=lambda path: False),
            BREW_ADB,
        )

    def test_windows_adb_exe_is_accepted_from_path(self):
        def which(name):
            if name == "adb.exe":
                return "/win/adb.exe"
            return None

        self.assertEqual(
            HR.resolve_adb(env={}, which=which, isfile=lambda path: False),
            "/win/adb.exe",
        )

    def test_serial_defaults_and_strips(self):
        self.assertEqual(HR.resolve_serial({}), "emulator-5554")
        self.assertEqual(HR.resolve_serial({"GAME_SERIAL": ""}), "emulator-5554")
        self.assertEqual(HR.resolve_serial({"GAME_SERIAL": " emulator-5558 "}), "emulator-5558")


class DurationClampTests(unittest.TestCase):
    def test_screenrecord_limit_is_clamped_to_5_180(self):
        cases = (
            (0, 5),
            (1, 5),
            (4, 5),
            (5, 5),
            (30, 30),
            (180, 180),
            (181, 180),
            (999, 180),
            (-3, 5),
            (None, 5),
            ("181", 180),
            ("30", 30),
            (180.2, 180),
            (4.4, 5),
            (True, 5),
            (float("nan"), 5),
        )
        for raw, expected in cases:
            self.assertEqual(HR.clamp_duration(raw), expected, raw)

    def test_recorder_command_uses_clamped_duration(self):
        with tempfile.TemporaryDirectory() as tmp:
            for raw, expected in ((1, "5"), (5, "5"), (180, "180"), (181, "180"), (999, "180")):
                log = []
                rec = _recorder(tmp, log, duration=raw, dry_run=True, title="夹断")
                rec.start()
                cmd = rec.commands[0]
                limit = cmd[cmd.index("--time-limit") + 1]
                self.assertEqual(limit, expected, raw)
                self.assertEqual(rec.duration, int(expected))


class CommandAssemblyTests(unittest.TestCase):
    def test_screenrecord_pull_and_cleanup_argv(self):
        remote = "/sdcard/hl_demo.mp4"
        local = "highlights/hl_demo.mp4"
        self.assertEqual(
            HR.screenrecord_argv("/fake/adb", "emulator-5554", remote, 30, 8000000),
            [
                "/fake/adb", "-s", "emulator-5554", "shell", "screenrecord",
                "--bit-rate", "8000000",
                "--time-limit", "30",
                remote,
            ],
        )
        self.assertEqual(
            HR.pull_argv("/fake/adb", "emulator-5554", remote, local),
            ["/fake/adb", "-s", "emulator-5554", "pull", remote, local],
        )
        self.assertEqual(
            HR.cleanup_argv("/fake/adb", "emulator-5554", remote),
            ["/fake/adb", "-s", "emulator-5554", "shell", "rm", "-f", remote],
        )

    def test_start_builds_ascii_remote_under_sdcard(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = []
            rec = _recorder(
                tmp, log, dry_run=True, title="猎犬反杀", category="combat",
                bit_rate=8000000, duration=30,
            )
            rec.start()
            cmd = rec.commands[0]
            self.assertEqual(cmd[:5], [
                "/fake/adb", "-s", "emulator-5554", "shell", "screenrecord",
            ])
            self.assertEqual(cmd[cmd.index("--bit-rate") + 1], "8000000")
            self.assertEqual(cmd[cmd.index("--time-limit") + 1], "30")
            remote = cmd[-1]
            self.assertTrue(remote.startswith("/sdcard/"), remote)
            self.assertTrue(remote.endswith(".mp4"), remote)
            self.assertNotIn(" ", remote)
            self.assertNotIn("猎犬", " ".join(cmd))
            self.assertEqual(rec.remote_path, remote)
            self.assertTrue(HR.safe_remote_path(remote))

    def test_cleanup_refuses_to_wipe_sdcard(self):
        self.assertFalse(HR.safe_remote_path("/sdcard"))
        self.assertFalse(HR.safe_remote_path("/sdcard/"))
        self.assertFalse(HR.safe_remote_path("/sdcard/../x.mp4"))
        self.assertFalse(HR.safe_remote_path("/sdcard/nested/a.mp4"))
        self.assertFalse(HR.safe_remote_path("/sdcard/clip.mp4;rm"))
        self.assertTrue(HR.safe_remote_path("/sdcard/hl_demo.mp4"))
        with self.assertRaises(ValueError):
            HR.cleanup_argv("/fake/adb", "emulator-5554", "/sdcard")
        with self.assertRaises(ValueError):
            HR.cleanup_argv("/fake/adb", "emulator-5554", "/sdcard/nested/a.mp4")

    def test_env_serial_and_adb_land_in_the_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            rec = HR.HighlightRecorder(
                title="环境",
                dry_run=True,
                out_dir=tmp,
                env={"ADB": "/from/env", "GAME_SERIAL": "emulator-5556"},
                now_fn=lambda: datetime(2026, 4, 10, 8, 0, 0),
            )
            rec.start()
            self.assertEqual(rec.commands[0][0], "/from/env")
            self.assertEqual(rec.commands[0][2], "emulator-5556")


class StartStopTests(unittest.TestCase):
    def test_stop_sends_sigint_then_pulls_then_deletes_remote(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = []
            proc = FakeProc(log)
            slept = []
            rec = _recorder(
                tmp, log, proc=proc, title="猎犬反杀", category="combat", duration=30,
                sleep_fn=slept.append,
            )
            with rec:
                self.assertTrue(rec.started)
                self.assertIsNone(rec.result)
            # 先给设备 screenrecord 送 INT，宿主机 adb 不该被掐掉。
            self.assertEqual(proc.signals, [])
            self.assertFalse(proc.killed)
            runs = [item[1] for item in log if item[0] == "run"]
            self.assertEqual(len(runs), 3, runs)
            device = HR.device_sigint_argv("/fake/adb", "emulator-5554")
            self.assertEqual(runs[0], device)
            self.assertIn("kill -INT", runs[0][-1])
            self.assertIn("pidof screenrecord", runs[0][-1])
            self.assertEqual(runs[1][:4], ["/fake/adb", "-s", "emulator-5554", "pull"])
            self.assertEqual(runs[1][4], rec.remote_path)
            self.assertEqual(runs[1][5], rec.local_path)
            self.assertEqual(runs[2][:6], [
                "/fake/adb", "-s", "emulator-5554", "shell", "rm", "-f",
            ])
            self.assertEqual(runs[2][6], rec.remote_path)
            self.assertNotIn("-9", " ".join(" ".join(argv) for argv in runs))
            self.assertNotIn("kill -9", " ".join(" ".join(argv) for argv in runs))
            kinds = [item[0] for item in log]
            self.assertLess(kinds.index("run"), kinds.index("wait"))
            trace = [step[0] for step in rec.trace]
            self.assertEqual(trace, [
                "screenrecord", "device_sigint", "signal", "pull", "cleanup", "manifest",
            ])
            self.assertEqual(rec.trace[1][1], device)
            self.assertEqual(slept, [HR.MOOV_FLUSH_S])
            self.assertTrue(rec.result["ok"], rec.result)
            self.assertTrue(rec.result["entry"]["finalized"])
            self.assertEqual(rec.result["signals"], [int(signal.SIGINT)])

    def test_context_exit_still_finalizes_when_script_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = []
            rec = _recorder(tmp, log, title="升星被打断", category="upgrade")
            with self.assertRaises(RuntimeError):
                with rec:
                    raise RuntimeError("脚本自己失败")
            self.assertTrue(rec.stopped)
            self.assertEqual(rec._test_proc.signals, [])
            self.assertFalse(rec._test_proc.killed)
            runs = [item[1] for item in log if item[0] == "run"]
            self.assertIn("kill -INT", runs[0][-1])
            self.assertEqual(runs[1][3], "pull")
            self.assertEqual(runs[2][4], "rm")
            self.assertTrue(os.path.isfile(HR.manifest_path(tmp)))

    def test_pull_failure_still_cleans_remote_and_records_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = []
            rec = _recorder(tmp, log, title="拉取失败", runner=_runner(log, fail_pull=True))
            with rec:
                pass
            result = rec.result
            runs = [item[1] for item in log if item[0] == "run"]
            self.assertEqual([argv[3] for argv in runs], ["shell", "pull", "shell"])
            self.assertIn("kill -INT", runs[0][-1])
            self.assertEqual(runs[2][4], "rm")
            self.assertFalse(result["ok"])
            self.assertEqual(result["code"], "FAILED")
            videos = HR.list_highlights(tmp)
            self.assertEqual(len(videos), 1)
            self.assertFalse(videos[0]["ok"])
            self.assertTrue(videos[0]["errors"])

    def test_start_failure_does_not_abort_the_wrapped_script(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = []

            def boom(argv):
                log.append(("popen", list(argv)))
                raise OSError("adb missing")

            ran = []
            rec = HR.HighlightRecorder(
                title="没adb也要种田",
                category="farming",
                out_dir=tmp,
                adb="/fake/adb",
                popen_fn=boom,
                runner=_runner(log),
                now_fn=lambda: datetime(2026, 4, 10, 9, 0, 0),
            )
            with rec:
                ran.append("body")
            self.assertEqual(ran, ["body"])
            self.assertFalse(rec.started)
            self.assertIsNotNone(rec.error)
            self.assertFalse(any(item[0] == "run" for item in log))
            self.assertFalse(os.path.isfile(HR.manifest_path(tmp)))
            self.assertEqual(rec.result["code"], "START_FAILED")

    def test_timeout_falls_back_to_device_sigint_not_sigkill(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = []
            proc = TimeoutProc(log)
            rec = _recorder(tmp, log, proc=proc, title="超时收片", duration=20)
            with rec:
                pass
            self.assertEqual(proc.signals, [signal.SIGINT])
            runs = [item[1] for item in log if item[0] == "run"]
            self.assertIn("kill -INT", runs[0][-1])
            self.assertIn("pidof screenrecord", runs[0][-1])
            self.assertNotIn("-9", runs[0][-1])
            self.assertEqual(runs[1][3], "pull")
            self.assertEqual(runs[2][4], "rm")
            self.assertTrue(any(item[0] == "host_kill" for item in log))
            device = HR.device_sigint_argv("/fake/adb", "emulator-5554")
            self.assertNotIn("-9", " ".join(device))
            self.assertNotIn("SIGKILL", " ".join(device))
            trace = [step[0] for step in rec.trace]
            self.assertLess(trace.index("device_sigint"), trace.index("host_kill"))
            self.assertEqual(trace.count("signal"), 2)


class Mp4MoovTests(unittest.TestCase):
    def test_walks_top_level_boxes_without_loading_the_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            good = os.path.join(tmp, "good.mp4")
            _write_bytes(good, _valid_mp4())
            self.assertTrue(HR.mp4_has_moov(good))

            early = os.path.join(tmp, "early.mp4")
            _write_bytes(early, _mp4_box(b"ftyp", b"isom") + _mp4_box(b"moov", b"mvhd") + _mp4_box(b"mdat", b"\x00" * 8))
            self.assertTrue(HR.mp4_has_moov(early))

            large = os.path.join(tmp, "large.mp4")
            _write_bytes(large, (
                _mp4_box(b"ftyp", b"isom")
                + _mp4_box(b"mdat", b"\x00" * 64, largesize=True)
                + _mp4_box(b"moov", b"mvhd")
            ))
            self.assertTrue(HR.mp4_has_moov(large))

            to_eof = os.path.join(tmp, "eof-moov.mp4")
            _write_bytes(to_eof, b"\x00\x00\x00\x00" + b"moov" + b"rest-of-file")
            self.assertTrue(HR.mp4_has_moov(to_eof))

            truncated = os.path.join(tmp, "cut.mp4")
            _write_bytes(truncated, _mp4_box(b"ftyp", b"isom") + _mp4_box(b"mdat", b"\x00" * 16))
            self.assertFalse(HR.mp4_has_moov(truncated))

            only_mdat = os.path.join(tmp, "mdat.mp4")
            _write_bytes(only_mdat, b"\x00\x00\x00\x00" + b"mdat" + b"\x00" * 20)
            self.assertFalse(HR.mp4_has_moov(only_mdat))

            self.assertFalse(HR.mp4_has_moov(os.path.join(tmp, "missing.mp4")))
            short = os.path.join(tmp, "short.mp4")
            _write_bytes(short, b"mp4")
            self.assertFalse(HR.mp4_has_moov(short))
            self.assertFalse(HR.mp4_has_moov(tmp))

    def test_already_exited_does_not_kill_device_or_host(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = []
            proc = FakeProc(log)
            proc.returncode = 0
            rec = _recorder(tmp, log, proc=proc, title="录满自停")
            with rec:
                pass
            self.assertEqual(proc.signals, [])
            self.assertFalse(proc.killed)
            self.assertFalse(any(
                item[0] == "run" and "kill -INT" in " ".join(item[1]) for item in log
            ))
            self.assertTrue(any(step[0] == "already_exited" for step in rec.trace))
            self.assertNotIn("device_sigint", [step[0] for step in rec.trace])
            self.assertNotIn("host_kill", [step[0] for step in rec.trace])
            self.assertTrue(rec.result["ok"], rec.result)
            self.assertTrue(rec.result["entry"]["finalized"])

    def test_device_sigint_timeout_falls_back_to_host_sigint(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = []
            proc = TimeoutProc(log)
            slept = []
            rec = _recorder(
                tmp, log, proc=proc, title="设备没退出", sleep_fn=slept.append,
            )
            with rec:
                pass
            trace = [step[0] for step in rec.trace]
            self.assertLess(trace.index("device_sigint"), trace.index("host_kill"))
            self.assertEqual(proc.signals, [signal.SIGINT])
            self.assertEqual(slept, [])
            runs = [item[1] for item in log if item[0] == "run"]
            self.assertEqual(runs[0], HR.device_sigint_argv("/fake/adb", "emulator-5554"))
            self.assertEqual(runs[1][3], "pull")

    def test_missing_moov_is_not_a_finalized_clip(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = []
            broken = _mp4_box(b"ftyp", b"isom") + _mp4_box(b"mdat", b"\x00" * 24)
            rec = _recorder(
                tmp, log, title="缺moov",
                runner=_runner(log, on_pull=broken),
            )
            with rec:
                pass
            result = rec.result
            self.assertFalse(result["ok"])
            self.assertFalse(result["entry"]["ok"])
            self.assertFalse(result["entry"]["finalized"])
            self.assertIn("mp4 missing moov atom", result["errors"])
            self.assertIn("mp4 missing moov atom", result["entry"]["errors"])
            videos = HR.list_highlights(tmp)
            self.assertEqual(len(videos), 1)
            self.assertFalse(videos[0]["ok"])
            self.assertFalse(videos[0]["finalized"])
            self.assertIn("mp4 missing moov atom", videos[0]["errors"])


class ManifestTests(unittest.TestCase):
    def test_manifest_appends_and_keeps_earlier_clips(self):
        with tempfile.TemporaryDirectory() as tmp:
            first_log = []
            first = _recorder(
                tmp, first_log, title="第一段", category="farming",
                now_fn=lambda: datetime(2026, 4, 10, 8, 0, 0),
            )
            with first:
                pass
            path = HR.manifest_path(tmp)
            with open(path, encoding="utf-8") as fh:
                after_first = json.loads(fh.read())
            self.assertEqual(len(after_first["videos"]), 1)
            self.assertEqual(after_first["videos"][0]["title"], "第一段")
            self.assertNotIn("adb", after_first["videos"][0])
            self.assertNotIn("/Users/", json.dumps(after_first))

            second_log = []
            second = _recorder(
                tmp, second_log, title="第二段", category="cooking",
                now_fn=lambda: datetime(2026, 4, 10, 9, 30, 0),
            )
            with second:
                pass
            with open(path, encoding="utf-8") as fh:
                after_second = json.loads(fh.read())
            self.assertEqual([row["title"] for row in after_second["videos"]], ["第一段", "第二段"])
            self.assertEqual(after_second["videos"][0]["id"], after_first["videos"][0]["id"])
            self.assertEqual(after_second["videos"][0]["local_path"], after_first["videos"][0]["local_path"])
            self.assertNotEqual(after_second["videos"][0]["id"], after_second["videos"][1]["id"])

    def test_corrupt_manifest_lists_empty_instead_of_raising(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = HR.manifest_path(tmp)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("{")
            self.assertEqual(HR.list_highlights(tmp), [])
            code, out = _run_recorder(["--list", "--out-dir", tmp, "--json"])
            self.assertEqual(code, 0)
            payload = json.loads(out)
            self.assertEqual(payload["count"], 0)
            self.assertEqual(payload["videos"], [])


class RecorderCliTests(unittest.TestCase):
    def test_list_prints_every_clip_not_just_today(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = []
            yesterday = _recorder(
                tmp, log, title="昨日种田", category="farming",
                now_fn=lambda: datetime(2026, 4, 9, 18, 0, 0),
            )
            with yesterday:
                pass
            log2 = []
            today = _recorder(
                tmp, log2, title="猎犬反杀", category="combat",
                now_fn=lambda: datetime(2026, 4, 10, 21, 0, 0),
            )
            with today:
                pass
            code, out = _run_recorder(["--list", "--out-dir", tmp, "--json"])
            self.assertEqual(code, 0)
            payload = json.loads(out)
            self.assertEqual(payload["count"], 2)
            titles = [row["title"] for row in payload["videos"]]
            self.assertEqual(titles, ["昨日种田", "猎犬反杀"])

    def test_dry_run_does_not_call_adb_or_write_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            def boom(*args, **kwargs):
                raise AssertionError("dry-run touched a subprocess: %s %s" % (args, kwargs))

            code, out = _run_recorder(
                [
                    "--dry-run", "--json", "--title", "猎犬反杀",
                    "--category", "combat", "--duration", "999",
                    "--bit-rate", "8000000", "--out-dir", tmp,
                ],
                popen_fn=boom,
                runner=boom,
                sleep_fn=boom,
                env={"ADB": "/from/env", "GAME_SERIAL": "emulator-5556"},
            )
            self.assertEqual(code, 0, out)
            payload = json.loads(out)
            self.assertTrue(payload["dry_run"])
            self.assertEqual(payload["duration"], 180)
            self.assertEqual(payload["bit_rate"], 8000000)
            self.assertEqual(payload["adb"], "/from/env")
            self.assertEqual(payload["serial"], "emulator-5556")
            self.assertIn(signal.SIGINT, payload["signals"])
            cmd = payload["commands"][0]
            self.assertEqual(cmd[cmd.index("--time-limit") + 1], "180")
            self.assertEqual(cmd[0], "/from/env")
            self.assertEqual(payload["commands"][1][3], "pull")
            self.assertEqual(payload["commands"][2][4], "rm")
            self.assertEqual(payload["commands"][2][5], "-f")
            self.assertTrue(payload["commands"][2][6].startswith("/sdcard/"))
            self.assertFalse(os.path.isfile(HR.manifest_path(tmp)))
            self.assertNotIn("猎犬", " ".join(cmd))

    def test_list_wins_over_record_flags(self):
        with tempfile.TemporaryDirectory() as tmp:
            def boom(*args, **kwargs):
                raise AssertionError("list must not record")

            code, out = _run_recorder(
                ["--list", "--dry-run", "--title", "不该录", "--out-dir", tmp, "--json"],
                popen_fn=boom, runner=boom, sleep_fn=boom,
            )
            self.assertEqual(code, 0, out)
            self.assertEqual(json.loads(out)["count"], 0)

    def test_cli_duration_bounds(self):
        with tempfile.TemporaryDirectory() as tmp:
            for raw, expected in (("1", "5"), ("5", "5"), ("180", "180"), ("181", "180")):
                code, out = _run_recorder(
                    [
                        "--dry-run", "--json", "--duration", raw,
                        "--out-dir", tmp, "--category", "cooking",
                    ],
                    popen_fn=lambda argv: None,
                    runner=lambda argv, timeout=None: None,
                    sleep_fn=lambda seconds: None,
                )
                self.assertEqual(code, 0, out)
                payload = json.loads(out)
                cmd = payload["commands"][0]
                self.assertEqual(cmd[cmd.index("--time-limit") + 1], expected, raw)


class CombatSummaryTests(unittest.TestCase):
    def test_groups_kite_patterns_and_skips_other_days(self):
        events = [
            {
                "date": DAY, "pattern": "打1躲1",
                "kills": 2, "dodges": 4, "damage_taken": 10, "deaths": 0,
            },
            {
                "date": DAY, "type": "kill", "pattern": "打1躲1",
                "dodges": 1, "damage_taken": 5,
            },
            {
                "date": DAY, "pattern": "打5走1",
                "kills": 3, "dodges": 2, "damage_taken": 20, "deaths": 1,
            },
            {
                "date": "2026-04-09", "pattern": "打5走1",
                "kills": 9, "dodges": 9, "damage_taken": 99, "deaths": 4,
            },
            {
                "ts": DAY + "T12:00:00", "mode": "打3躲2",
                "kills": 1, "dodges": 3, "damage_taken": 4, "deaths": 0,
            },
        ]
        summary = DR.summarize_combat(events, DAY, status="ok")
        self.assertTrue(summary["present"])
        self.assertEqual(summary["skipped_other_day"], 1)
        by = {row["pattern"]: row for row in summary["by_pattern"]}
        self.assertEqual(list(by), ["打1躲1", "打5走1", "打3躲2"])
        self.assertEqual(by["打1躲1"], {
            "pattern": "打1躲1", "kills": 3, "dodges": 5, "damage_taken": 15, "deaths": 0,
        })
        self.assertEqual(by["打5走1"], {
            "pattern": "打5走1", "kills": 3, "dodges": 2, "damage_taken": 20, "deaths": 1,
        })
        self.assertEqual(summary["totals"], {
            "kills": 7, "dodges": 10, "damage_taken": 39, "deaths": 1,
        })

    def test_type_aliases_and_undated_rows(self):
        events = [
            {"date": DAY, "type": "kill", "kite": "打5走1"},
            {"date": DAY, "event": "death", "mode": "打1躲1", "dmg": 80},
            {"event": "dodge", "walk_a": "打1躲1"},
            {"date": "2026-04-08", "type": "kill", "pattern": "打1躲1"},
        ]
        summary = DR.summarize_combat(events, DAY)
        by = {row["pattern"]: row for row in summary["by_pattern"]}
        self.assertEqual(by["打5走1"]["kills"], 1)
        self.assertEqual(by["打1躲1"]["deaths"], 1)
        self.assertEqual(by["打1躲1"]["damage_taken"], 80)
        self.assertEqual(by["打1躲1"]["dodges"], 1)
        self.assertEqual(summary["totals"]["kills"], 1)
        self.assertEqual(summary["skipped_other_day"], 1)

    def test_other_day_only_is_not_reported_as_a_zero_score_fight(self):
        summary = DR.summarize_combat(
            [{"date": "2026-04-09", "pattern": "打5走1", "kills": 9}],
            DAY,
            status="ok",
        )
        self.assertEqual(summary["totals"]["kills"], 0)
        self.assertEqual(summary["skipped_other_day"], 1)
        self.assertFalse(summary["present"])


class DailyReportRenderTests(unittest.TestCase):
    def _state(self):
        return {
            "home_star": 3,
            "warehouse_level": 2,
            "prosperity": {"current": 1200, "target": 3000},
            "hp": 140,
            "hunger": 88,
            "sanity": 160,
            "warehouse": {"log": 80, "twigs": 40, "dragonfruit": 12, "cutgrass": 20},
            "transplants": {"dragonfruit": 6, "tomato": 4},
            "pots_count": 6,
        }

    def _events(self):
        return [
            {"date": DAY, "pattern": "打1躲1", "kills": 2, "dodges": 4, "damage_taken": 10, "deaths": 0},
            {"date": DAY, "type": "kill", "pattern": "打1躲1", "dodges": 1, "damage_taken": 5},
            {"date": DAY, "pattern": "打5走1", "kills": 3, "dodges": 2, "damage_taken": 20, "deaths": 1},
            {"date": "2026-04-09", "pattern": "打5走1", "kills": 9, "dodges": 9, "damage_taken": 99, "deaths": 4},
            {"date": DAY, "pattern": "打3躲2", "kills": 1, "dodges": 3, "damage_taken": 4, "deaths": 0},
        ]

    def _clips(self):
        return [
            {
                "title": "猎犬反杀", "category": "combat", "date": DAY,
                "local_path": "highlights/hound.mp4", "duration_s": 30, "ok": True,
            },
            {
                "title": "六锅火龙果派", "category": "cooking",
                "started_at": DAY + "T18:00:00",
                "local_path": "highlights/pots.mp4", "duration_s": 45,
            },
            {
                "title": "昨日种田", "category": "farming", "date": "2026-04-09",
                "local_path": "highlights/yesterday.mp4", "duration_s": 20,
            },
        ]

    def test_full_report_renders_every_section(self):
        report = DR.build_daily_report(
            date=DAY,
            state=self._state(),
            combat_events=self._events(),
            highlights=self._clips(),
            commits=[{"hash": "abc1234", "subject": "补高光录屏与日报"}],
            notes=["六锅火龙果派跑通，可以剪进宣传片"],
            now=datetime(2026, 4, 10, 22, 0, 0),
        )
        md = report["markdown"]
        self.assertEqual(report["date"], DAY)
        for title in DR.SECTION_TITLES:
            self.assertIn("## " + title, md)
        self.assertIn("# 饥荒新家园 · 生存与工程日报 2026-04-10", md)
        self.assertIn("| 家园星级 | 3 星 |", md)
        self.assertIn("| 仓库等级 | 2 级 |", md)
        self.assertIn("| 繁荣度 | 1200 / 3000 |", md)
        self.assertIn("| 今日击杀 | 7 |", md)
        self.assertIn("| 闪避 | 10 |", md)
        self.assertIn("| 承伤 | 39 |", md)
        self.assertIn("| 死亡 | 1 |", md)
        self.assertIn("| 高光成片 | 2 |", md)
        self.assertNotIn("| 今日击杀 | 暂无 |", md)
        self.assertIn("仓库 2 级，落后家园星级", md)
        self.assertIn("| 原木 | 80 |", md)
        self.assertIn("| 火龙果 | 12 |", md)
        self.assertIn("移植：火龙果 6、番茄 4。", md)
        self.assertIn("六锅已齐", md)
        self.assertIn("| 打1躲1 | 3 | 5 | 15 | 0 |", md)
        self.assertIn("| 打5走1 | 3 | 2 | 20 | 1 |", md)
        self.assertIn("| 打3躲2 | 1 | 3 | 4 | 0 |", md)
        self.assertIn("| 合计 | 7 | 10 | 39 | 1 |", md)
        self.assertNotIn("| 合计 | 16 |", md)
        self.assertIn("| 猎犬反杀 | 战斗 | 30 秒 | `highlights/hound.mp4` |", md)
        self.assertIn("| 六锅火龙果派 | 烹饪 | 45 秒 | `highlights/pots.mp4` |", md)
        self.assertNotIn("昨日种田", md)
        self.assertNotIn("highlights/yesterday.mp4", md)
        self.assertIn("`abc1234` 补高光录屏与日报", md)
        self.assertIn("六锅火龙果派跑通，可以剪进宣传片", md)
        self.assertIn("先复盘今天的死亡", md)
        self.assertIn("打1躲1", report["tomorrow"][0])
        self.assertTrue(report["tomorrow"])
        self.assertEqual(DR.render_markdown(report), md)

    def test_notes_file_and_repo_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            notes = os.path.join(tmp, "notes.txt")
            with open(notes, "w", encoding="utf-8") as fh:
                fh.write("# 注释不要进日报\n移植苗补了 6 株\n")
            seen = []

            def git_runner(argv, **kwargs):
                seen.append(list(argv))
                return subprocess.CompletedProcess(
                    argv, 0, "def5678 农田轮作改成 2 火龙果 1 番茄\n", "",
                )

            report = DR.build_daily_report(
                date=DAY,
                notes=notes,
                repo_dir=tmp,
                git_runner=git_runner,
                now=datetime(2026, 4, 10, 12, 0, 0),
            )
            self.assertEqual(seen[0][0], "git")
            self.assertIn("--oneline", seen[0])
            self.assertIn("--since", seen[0])
            self.assertIn(DAY + " 00:00:00", seen[0])
            self.assertIn("移植苗补了 6 株", report["markdown"])
            self.assertNotIn("注释不要进日报", report["markdown"])
            self.assertIn("`def5678` 农田轮作改成 2 火龙果 1 番茄", report["markdown"])

    def test_git_failure_and_bad_files_do_not_raise(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = os.path.join(tmp, "state.json")
            combat = os.path.join(tmp, "combat.jsonl")
            manifest = os.path.join(tmp, "manifest.json")
            with open(state, "w", encoding="utf-8") as fh:
                fh.write("{")
            with open(combat, "w", encoding="utf-8") as fh:
                fh.write("this is not json\n")
            with open(manifest, "w", encoding="utf-8") as fh:
                fh.write("{")

            def boom(*args, **kwargs):
                raise OSError("git missing")

            report = DR.build_daily_report(
                date="not-a-date",
                state_json=state,
                combat_log=combat,
                highlights_manifest=manifest,
                repo_dir=os.path.join(tmp, "no-such-repo"),
                notes=os.path.join(tmp, "missing-notes.txt"),
                git_runner=boom,
                now=datetime(2026, 4, 10, 8, 0, 0),
            )
            self.assertEqual(report["date"], DAY)
            md = report["markdown"]
            for title in DR.SECTION_TITLES:
                self.assertIn("## " + title, md)
            self.assertIn("暂无", md)
            self.assertNotIn("Traceback", md)
            self.assertNotIn("| 合计 |", md)
            self.assertEqual(report["sources"]["state"], "unreadable")
            self.assertEqual(report["sources"]["combat"], "unreadable")
            self.assertEqual(report["sources"]["highlights"], "unreadable")
            self.assertEqual(report["sources"]["repo"], "missing")
            self.assertEqual(report["sources"]["notes"], "missing")

            again = DR.build_daily_report(
                date=DAY,
                repo_dir=tmp,
                git_runner=boom,
            )
            self.assertEqual(again["sources"]["repo"], "failed")
            self.assertNotIn("Traceback", again["markdown"])


class DailyReportDegradeTests(unittest.TestCase):
    def test_missing_inputs_keep_all_sections(self):
        report = DR.build_daily_report(date=DAY, now=datetime(2026, 4, 10, 1, 0, 0))
        md = report["markdown"]
        for title in DR.SECTION_TITLES:
            self.assertIn("## " + title, md)
        self.assertIn("| 今日击杀 | 暂无 |", md)
        self.assertIn("| 闪避 | 暂无 |", md)
        self.assertIn("| 承伤 | 暂无 |", md)
        self.assertIn("| 死亡 | 暂无 |", md)
        self.assertIn("| 高光成片 | 暂无 |", md)
        self.assertIn("| 家园星级 | 暂无 |", md)
        self.assertNotIn("| 合计 |", md)
        self.assertNotIn("| 今日击杀 | 0 |", md)
        self.assertTrue(report["tomorrow"])
        self.assertNotIn("Traceback", md)

    def test_explicit_empty_log_is_not_a_crash(self):
        report = DR.build_daily_report(date=DAY, combat_events=[], highlights=[])
        self.assertIn("没有今天的记录", report["markdown"])
        self.assertNotIn("| 合计 |", report["markdown"])
        self.assertIn("今天还没有可宣传的高光", report["markdown"])


class DailyReportWriteTests(unittest.TestCase):
    def test_write_daily_report_matches_markdown(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "nested", "daily.md")
            report = DR.build_daily_report(
                date=DAY,
                state={"home_star": 4, "pots_count": 5, "warehouse": {"log": 10}},
                combat_events=[
                    {"date": DAY, "pattern": "打1躲1", "kills": 1, "dodges": 2, "damage_taken": 3},
                ],
                highlights=[{
                    "title": "升星", "category": "upgrade", "date": DAY,
                    "local_path": "highlights/up.mp4", "duration_s": 12,
                }],
                notes=["今天只验写文件"],
            )
            written = DR.write_daily_report(report, out)
            self.assertEqual(written, out)
            with open(out, encoding="utf-8") as fh:
                text = fh.read()
            self.assertEqual(text, report["markdown"])
            self.assertTrue(text.endswith("\n"))
            self.assertIn("## 高光宣传视频清单", text)
            self.assertIn("`highlights/up.mp4`", text)
            self.assertIn("| 打1躲1 | 1 | 2 | 3 | 0 |", text)
            self.assertIn("今天只验写文件", text)

    def test_cli_write_and_dry_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = os.path.join(tmp, "state.json")
            combat = os.path.join(tmp, "combat.jsonl")
            manifest = os.path.join(tmp, "manifest.json")
            out = os.path.join(tmp, "reports", "daily.md")
            with open(state, "w", encoding="utf-8") as fh:
                json.dump({"home_star": 3, "hp": 100, "hunger": 90, "sanity": 80}, fh)
            with open(combat, "w", encoding="utf-8") as fh:
                fh.write(json.dumps({
                    "date": DAY, "pattern": "打5走1", "kills": 2, "dodges": 1,
                    "damage_taken": 6, "deaths": 0,
                }, ensure_ascii=False) + "\n")
                fh.write("bad line skipped\n")
                fh.write(json.dumps({
                    "date": DAY, "pattern": "打1躲1", "kills": 1, "dodges": 2,
                    "damage_taken": 1,
                }) + "\n")
            with open(manifest, "w", encoding="utf-8") as fh:
                json.dump({"videos": [
                    {
                        "title": "移植高光", "category": "transplant", "date": DAY,
                        "local_path": "highlights/transplant.mp4", "duration_s": 15,
                    },
                    {
                        "title": "旧片", "category": "farming", "date": "2026-04-01",
                        "local_path": "highlights/old.mp4",
                    },
                ]}, fh)
            code, text = _run_report([
                "--date", DAY,
                "--state-json", state,
                "--combat-log", combat,
                "--highlights-manifest", manifest,
                "--notes", "命令行也要能写",
                "--out", out,
                "--json",
            ], now=datetime(2026, 4, 10, 7, 0, 0))
            self.assertEqual(code, 0, text)
            self.assertTrue(os.path.isfile(out))
            with open(out, encoding="utf-8") as fh:
                body = fh.read()
            self.assertIn("命令行也要能写", body)
            self.assertIn("`highlights/transplant.mp4`", body)
            self.assertNotIn("highlights/old.mp4", body)
            self.assertIn("| 打5走1 | 2 | 1 | 6 | 0 |", body)
            self.assertIn("| 打1躲1 | 1 | 2 | 1 | 0 |", body)
            payload = json.loads(text)
            self.assertEqual(payload["wrote"], out)
            self.assertFalse(payload["dry_run"])

            skipped = os.path.join(tmp, "not-written.md")
            code, preview = _run_report([
                "--date", DAY, "--dry-run", "--json", "--out", skipped,
            ], now=datetime(2026, 4, 10, 7, 0, 0))
            self.assertEqual(code, 0, preview)
            self.assertFalse(os.path.exists(skipped))
            self.assertTrue(json.loads(preview)["dry_run"])
            self.assertIn("## 明日优先级计划", json.loads(preview)["markdown"])
            self.assertEqual(
                DR.default_out_path(DAY),
                os.path.join("reports", "daily_2026-04-10.md"),
            )


class RecorderFeedsReportTests(unittest.TestCase):
    def test_manifest_from_recorder_is_filtered_to_today(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = []
            yesterday = _recorder(
                tmp, log, title="昨日种田", category="farming",
                now_fn=lambda: datetime(2026, 4, 9, 18, 0, 0),
            )
            with yesterday:
                pass
            log2 = []
            today = _recorder(
                tmp, log2, title="猎犬反杀", category="combat", duration=25,
                now_fn=lambda: datetime(2026, 4, 10, 21, 5, 0),
            )
            with today:
                pass
            report = DR.build_daily_report(
                date=DAY,
                highlights_manifest=HR.manifest_path(tmp),
                now=datetime(2026, 4, 10, 22, 0, 0),
            )
            md = report["markdown"]
            self.assertIn(today.result["local_path"], md)
            self.assertIn("猎犬反杀", md)
            self.assertIn("战斗", md)
            self.assertNotIn("昨日种田", md)
            self.assertEqual(len(report["highlights"]["today"]), 1)
            self.assertEqual(report["highlights"]["other_days"], 1)
            listed = HR.list_highlights(tmp)
            self.assertEqual(len(listed), 2)


if __name__ == "__main__":
    unittest.main()
