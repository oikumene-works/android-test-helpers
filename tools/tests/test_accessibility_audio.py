"""Offline checks with synthetic dumps, fake ADB and an in-memory audio stream."""

import contextlib
import datetime as dt
import fcntl
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import MagicMock, Mock, patch
import wave

SCRIPT = Path(__file__).resolve().parents[1] / "capture_accessibility_audio.py"
SPEC = importlib.util.spec_from_file_location("capture_accessibility_audio", SCRIPT)
audio = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(audio)

PACKAGE = "org.example.sample"
SERIAL = "test-device-1"
HEADSET = "Test headphones"
DUMP = """mBluetoothName=Test headphones
mAllSoundMute=0
- STREAM_MUSIC:
   Muted: false
   streamVolume:9
   Devices: bt_a2dp(80)
   Volume Group: AUDIO_STREAM_MUSIC
- STREAM_ACCESSIBILITY (aliased to: STREAM_MUSIC):
   Muted: false
   Current: 2 (speaker): 5, 80 (bt_a2dp): 6
   Devices: bt_a2dp(80)
   Volume Group: AUDIO_STREAM_ACCESSIBILITY
"""
POLICY = "".join(f"-STRATEGY_{s} (id: 3)\nSelected Device: {{AUDIO_DEVICE_OUT_BLUETOOTH_A2DP}}\nGroup: 3\n"
                 for s in ("MEDIA", "ACCESSIBILITY"))
STATUS = ("0\norg.example.reader/.TalkBackService\nmCurrentFocus=Window{f1 u0 " + PACKAGE +
          "/.Main}\n" + DUMP + "---POLICY---\n" + POLICY)
NOW = dt.datetime(2026, 12, 20, tzinfo=dt.timezone.utc)
FAKE_SERVER = b"synthetic server"
DIGEST = hashlib.sha256(FAKE_SERVER).hexdigest()


class RecordingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.adb = self.root / "fake adb"
        self.adb.write_text(f"""#!/usr/bin/env python3
import os, sys
assert sys.argv[1:7] == ['-H', '127.0.0.1', '-P', '41721', '-s', {SERIAL!r}]
for key in ('ADB_SERVER_SOCKET', 'ANDROID_SERIAL', 'ANDROID_ADB_SERVER_PORT', 'ANDROID_ADB_SERVER_ADDRESS'):
    assert key not in os.environ
if sys.argv[7:] == ['get-serialno']:
    print(os.environ.get('FAKE_SERIAL', {SERIAL!r}))
elif sys.argv[7:9] == ['shell', '-T'] and sys.argv[9].startswith('am get-current-user;'):
    print({STATUS.replace('.TalkBackService', '.OtherService')!r})
else:
    raise SystemExit(2)
""")
        self.adb.chmod(0o700)
        self.output = self.root / "test clips"
        self.output.mkdir(mode=0o700)
        self.server = self.root / "fake server"
        self.server.write_bytes(FAKE_SERVER)
        self.base = ["--adb", str(self.adb), "--server-port", "41721", "--serial", SERIAL]
        self.options = self.base + ["--headphones", HEADSET]
        self.record = self.options + ["--package", PACKAGE, "--scrcpy-server", str(self.server),
                                      "--output", str(self.output), "--seconds", "1"]
        self.args = audio.parse_args(self.record)
        self.log = io.StringIO()

    def cli(self, options, **env):
        return subprocess.run([sys.executable, "-B", str(SCRIPT), *options], env={**os.environ, **env},
                              capture_output=True, text=True, timeout=5)

    def test_check_only_with_talkback_off_and_stale_environment(self):
        result = self.cli(self.options + ["--check"], ANDROID_SERIAL="wrong", ADB_SERVER_SOCKET="wrong",
                          ANDROID_ADB_SERVER_ADDRESS="wrong", ANDROID_ADB_SERVER_PORT="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"event": "checked", "talkback": False,
                                                    "route": "BLUETOOTH_A2DP", "music": 9, "accessibility": 6})
        self.assertEqual(list(self.output.iterdir()), [])

    def test_wrong_device_fails_without_exposing_serial(self):
        result = self.cli(self.options + ["--check"], FAKE_SERIAL="different-serial")
        self.assertEqual(result.returncode, 2)
        self.assertIn("different device", result.stderr)
        for value in (SERIAL, "different-serial"):
            self.assertNotIn(value, result.stdout + result.stderr)

    def test_requires_explicit_target_route_and_bounded_input(self):
        for options in (self.base + ["--check"], self.options, self.options + ["--speaker", "--check"],
                        self.record + ["--package", "../test"], self.record + ["--serial", "bad\nserial"],
                        self.record + ["--server-port", "0"], self.record + ["--headphones", " "],
                        self.record + ["--seconds", "61"], self.record + ["--seconds", "0"]):
            with self.subTest(options=options), self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                audio.parse_args(options)

    def test_wrong_build_refused_before_adb(self):
        result = self.cli(self.record, FAKE_SERIAL="different-serial")
        self.assertEqual(result.returncode, 2)
        self.assertIn("pinned scrcpy server", result.stderr)

    def test_refuse_shared_symlinked_or_in_tree_output(self):
        link = self.root / "link"
        link.symlink_to(self.output)
        self.output.chmod(0o755)
        for path in (self.output, link, SCRIPT.parent, Path(".")):
            with self.subTest(path=path), patch.object(audio, "SERVER_SHA256", DIGEST), self.assertRaises(audio.Stop):
                self.args.output = path
                audio.check_files(self.args)

    def test_exclusive_output_lock(self):
        lock = os.open(self.output, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, lock)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with patch.object(audio, "SERVER_SHA256", DIGEST), self.assertRaisesRegex(audio.Stop, "already using"):
            audio.main(self.args)

    def test_foreground_service_and_profile(self):
        device = object.__new__(audio.Device)
        device.args = self.args
        device.shell = Mock(return_value=STATUS)
        self.assertEqual(device.guard()["accessibility"], 6)
        for reply in (STATUS.replace(PACKAGE, PACKAGE + "2"), STATUS.replace("u0", "u10"),
                      STATUS.replace("TalkBackService", "ScreenService"), "10" + STATUS,
                      STATUS.replace(DUMP, "mCurrentFocus=null\n" + DUMP), STATUS.replace("mCurrentFocus", "otherWindow")):
            device.shell.return_value = reply
            with self.assertRaises(audio.Stop):
                device.guard()

    def test_stale_mixed_ambiguous_muted_or_missing_output(self):
        for dump, policy in ((DUMP.replace(HEADSET, "Other"), POLICY),
                             (DUMP.replace("bt_a2dp(80)", "speaker(2)"), POLICY),
                             (DUMP.replace("bt_a2dp(80)", "bt_a2dp(80), speaker(2)"), POLICY),
                             (DUMP, POLICY.replace("BLUETOOTH_A2DP", "SPEAKER")),
                             (DUMP, POLICY + POLICY), (DUMP, ""), (DUMP.replace("Mute=0", "Mute=1"), POLICY),
                             (DUMP.replace("Muted: false", "Muted: true"), POLICY),
                             (DUMP.replace("): 6", "): 0"), POLICY), ("", POLICY)):
            with self.subTest(dump=dump, policy=policy), self.assertRaises(audio.Stop):
                audio.verify_route(dump, policy, self.args)

    def test_speaker_requires_matching_policy_and_streams(self):
        args = audio.parse_args(self.base + ["--check", "--speaker"])
        dump = DUMP.replace("bt_a2dp(80)", "speaker(2)")
        policy = POLICY.replace("BLUETOOTH_A2DP", "SPEAKER")
        self.assertEqual(audio.verify_route(dump, policy, args)["route"], "SPEAKER")
        with self.assertRaises(audio.Stop):
            audio.verify_route(dump, POLICY, args)

    def test_deadline_and_truncated_stream(self):
        sock = Mock()
        sock.recv.return_value = b""
        with self.assertRaisesRegex(audio.Stop, "incomplete"):
            audio.receive(sock, 2, time.monotonic() + 1)
        with self.assertRaisesRegex(audio.Stop, "stalled"):
            audio.receive(sock, 2, time.monotonic() - 1)

    def test_route_change_discards_clip(self):
        device = Mock(args=self.args)
        device.guard.side_effect = [{"music": 5}, {"music": 6}]
        sock = Mock()
        sock.recv.side_effect = lambda n: bytes(n)
        with patch.object(audio, "emit"), self.assertRaisesRegex(audio.Stop, "changed"):
            audio.collect(device, sock, {"music": 5})

    def test_silence_or_failed_receipt_leaves_no_files(self):
        with patch.object(audio, "emit"):
            self.assertEqual(audio.publish_clip(self.output, self.args, NOW, {}, bytes(audio.BYTES_SEC)), 3)
            with self.assertRaises(audio.Stop):
                audio.publish_clip(self.output, self.args, NOW, {}, b"B")
            with patch.object(Path, "write_text", side_effect=OSError), self.assertRaises(OSError):
                audio.publish_clip(self.output, self.args, NOW, {}, b"B" * audio.BYTES_SEC)
        self.assertEqual(list(self.output.iterdir()), [])

    @contextlib.contextmanager
    def simulated_run(self, *, mismatch=False, cleanup_error=False, server_output=b""):
        self.calls = []
        self.remote = None

        def run(command, **kwargs):
            self.assertEqual(command[:7], [str(self.adb), "-H", "127.0.0.1", "-P", "41721", "-s", SERIAL])
            self.calls.append(command[7:])
            cmd = command[-1]
            if cmd == "get-serialno":
                data = SERIAL
            elif cmd.startswith("am get-current-user;"):
                data = STATUS
            elif cmd.startswith("test ! -e "):
                self.remote = cmd.split()[-1]
                data = ""
            elif command[7:] == ["push", str(self.server), self.remote]:
                data = ""
            elif cmd == f"chmod 444 {self.remote} && sha256sum {self.remote}":
                data = ("bad" if mismatch else DIGEST) + "  " + self.remote
            elif cmd == f"rm -f {self.remote} && test ! -e {self.remote}":
                if cleanup_error:
                    raise OSError
                data = ""
            else:
                self.fail(command)
            return subprocess.CompletedProcess(command, 0, stdout=data.encode())

        self.pcm = b"\x01\x00\x02\x00" * audio.RATE
        source = io.BytesIO(b"OKAYOKAY" + bytes(audio.BYTES_SEC // 4) + self.pcm)
        sock = self.sock = MagicMock()
        sock.__enter__.return_value = sock
        sock.recv.side_effect = lambda n: source.read(min(1379, max(1, n // 2)))
        with (patch.object(audio, "SERVER_SHA256", DIGEST),
              patch.object(audio.subprocess, "run", side_effect=run),
              patch.object(audio.subprocess, "Popen") as start,
              patch.object(audio.socket, "create_connection", return_value=sock) as connect,
              contextlib.redirect_stdout(self.log)):
            self.start = start
            self.connect = connect
            self.proc = start.return_value.__enter__.return_value
            self.proc.poll.return_value = None
            self.proc.returncode = 0
            self.proc.communicate.return_value = (server_output, None)
            old = os.umask(0o077)
            try:
                yield
            finally:
                os.umask(old)

    def test_complete_run_selects_one_transport_and_writes_private_wav(self):
        with self.simulated_run():
            self.assertEqual(audio.main(self.args), 0)
        command = self.start.call_args.args[0]
        self.assertEqual(command[:7], [str(self.adb), "-H", "127.0.0.1", "-P", "41721", "-s", SERIAL])
        for option in ("audio_usage=accessibility", "audio_source=playback", "audio_dup=false",
                       "control=false", "video=false", "audio_codec=raw", "raw_stream=true"):
            self.assertIn(option, command[-1].split())
        self.connect.assert_called_once_with(("127.0.0.1", 41721), timeout=2)
        transport, service = (call.args[0] for call in self.sock.sendall.call_args_list)
        self.assertEqual(transport[4:], b"host:transport:" + SERIAL.encode())
        self.assertEqual(int(transport[:4], 16), len(transport) - 4)
        self.assertTrue(service[4:].startswith(b"localabstract:scrcpy_"))
        self.assertIn("scid=" + service[-8:].decode(), command[-1])
        self.assertIn("rm -f " + self.remote, self.calls[-1][-1])
        events = [json.loads(line) for line in self.log.getvalue().splitlines()]
        self.assertEqual([e["event"] for e in events], ["ready", "saved"])
        wav = Path(events[1]["path"])
        for f in (wav.parent, *wav.parent.iterdir()):
            self.assertEqual(f.stat().st_mode & 0o077, 0)
        with wave.open(str(wav)) as stream:
            self.assertEqual(stream.getparams()[:4], (2, 2, 48000, 48000))
            self.assertEqual(stream.readframes(audio.RATE), self.pcm)
        text = wav.with_suffix(".json").read_text()
        receipt = json.loads(text)
        self.assertTrue(receipt["temporary_server_removed"])
        self.assertEqual(receipt["wav_sha256"], hashlib.sha256(wav.read_bytes()).hexdigest())
        self.assertEqual(receipt["server_sha256"], DIGEST)
        self.assertFalse(receipt["duplicate"])
        for sensitive in (HEADSET, SERIAL, "mCurrentFocus", "TalkBackService"):
            self.assertNotIn(sensitive, text + self.log.getvalue())

    def test_mismatch_and_server_errors_never_save_audio(self):
        with self.simulated_run(mismatch=True), self.assertRaisesRegex(audio.Stop, "server check"):
            audio.main(self.args)
        self.start.assert_not_called()
        self.assertIn("rm -f " + self.remote, self.calls[-1][-1])
        with self.simulated_run(server_output=b"Unknown server option"), self.assertRaisesRegex(audio.Stop, "ignored"):
            audio.main(self.args)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_interruption_still_removes_server(self):
        with (self.simulated_run(), patch.object(audio, "collect", side_effect=KeyboardInterrupt),
              self.assertRaises(KeyboardInterrupt)):
            audio.main(self.args)
        self.assertIn("rm -f " + self.remote, self.calls[-1][-1])
        self.assertEqual(list(self.output.iterdir()), [])

    def test_cleanup_error_reports_only_the_temporary_path(self):
        with self.simulated_run(cleanup_error=True), self.assertRaises(audio.Stop) as error:
            audio.main(self.args)
        self.assertIn(self.remote, str(error.exception))
        self.assertNotIn(SERIAL, str(error.exception))
        self.assertEqual(list(self.output.iterdir()), [])

    def test_shutdown_timeout_stops_without_a_file(self):
        with self.simulated_run(), self.assertRaisesRegex(audio.Stop, "shutdown unconfirmed"):
            self.proc.communicate.side_effect = subprocess.TimeoutExpired("fake", 4)
            audio.main(self.args)
        self.proc.kill.assert_called_once()
        self.assertIn("rm -f " + self.remote, self.calls[-1][-1])
        self.assertEqual(list(self.output.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
