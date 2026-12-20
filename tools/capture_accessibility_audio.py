#!/usr/bin/env python3
"""Record a short Android accessibility audio clip with the experimental scrcpy server."""

import argparse
import contextlib
import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import wave

# An ordinary server may ignore audio_usage and capture other sounds.
# Pin the complete manual build from the commit in docs/accessibility-audio.md.
SERVER_SHA256 = "7b5a8c4713558f51ffc5be680bfb18f8276109f89863502d0b9bd1c2bbd3f440"
HOST = "127.0.0.1"
RATE = 48000
BYTES_SEC = RATE * 2 * 2


class Stop(Exception):
    """A safe, operator-facing diagnostic with no device identifiers."""


def require(condition, reason):
    if not condition:
        raise Stop(reason)


def parse_args(argv):
    p = argparse.ArgumentParser(
        description=__doc__, allow_abbrev=False,
        epilog="Use a controlled test screen. Other accessibility audio may be included. "
               "Speech may stop on the device while recording. Wait for ready before acting.")
    p.add_argument("--adb", type=Path, default=shutil.which("adb"), help="absolute path (default: adb on PATH)")
    p.add_argument("--server-port", type=int, default=5037, help="local ADB server port (default: 5037)")
    p.add_argument("--serial", required=True, help="exact device serial from adb devices")
    p.add_argument("--check", action="store_true", help="check the route without uploading or recording")
    p.add_argument("--package", help="expected foreground package ID (required to record)")
    p.add_argument("--scrcpy-server", type=Path, help="path to the pinned server build (required to record)")
    p.add_argument("--output", type=Path, help="existing private directory outside the checkout")
    p.add_argument("--seconds", type=int, default=10, help="clip length in seconds, 1 to 60 (default: 10)")
    routes = p.add_mutually_exclusive_group(required=True)
    routes.add_argument("--headphones", metavar="NAME", help="require this Bluetooth A2DP headset")
    routes.add_argument("--speaker", action="store_true", help="require speaker output")
    args = p.parse_args(argv)
    if not args.adb or not args.adb.is_absolute() or not args.adb.is_file() or not os.access(args.adb, os.X_OK):
        p.error("provide an absolute path to the adb executable with --adb")
    if not 1 <= args.server_port <= 65535:
        p.error("choose a local ADB port from 1 to 65535")
    if not re.fullmatch(r"[a-zA-Z0-9_\[\].:%-]{1,255}", args.serial) or args.serial.startswith("-"):
        p.error("provide an exact ADB serial")
    if not args.check and not (args.package and args.scrcpy_server and args.output):
        p.error("recording requires --package, --scrcpy-server and --output")
    if args.package is not None and not re.fullmatch(r"[A-Za-z]\w*(?:\.[A-Za-z]\w*)+", args.package, re.ASCII):
        p.error("invalid package name")
    if not 1 <= args.seconds <= 60:
        p.error("choose 1 to 60 seconds")
    if args.headphones is not None and not args.headphones.strip():
        p.error("headphone name is empty")
    return args


def verify_route(audio, policy, args):
    if args.speaker:
        device, output = "speaker(2)", "SPEAKER"
    else:
        device, output = "bt_a2dp(80)", "BLUETOOTH_A2DP"
        names = [line.strip().partition("=")[2] for line in audio.splitlines()
                 if line.strip().startswith("mBluetoothName=")]
        require(names == [args.headphones], "expected Bluetooth headphones not found or ambiguous")
    require("mAllSoundMute=1" not in audio, "all sounds are muted")
    levels = {}
    for stream, strategy in (("MUSIC", "MEDIA"), ("ACCESSIBILITY", "ACCESSIBILITY")):
        part = audio.partition("- STREAM_" + stream + ":")[2]
        if not part:
            part = audio.partition("- STREAM_" + stream + " (aliased to:")[2]
        part = part.partition("- STREAM_")[0].partition("Volume Group:")[0]
        lines = [line.strip() for line in part.splitlines()[:14]]
        devices = [line for line in lines if line.startswith("Devices:")]
        require(devices == ["Devices: " + device], stream + " route missing, mixed or changed")
        marker = "-STRATEGY_" + strategy + " ("
        require(policy.count(marker) == 1, strategy + " strategy missing or ambiguous")
        block = policy.partition(marker)[2].partition("-STRATEGY_")[0].partition("Group:")[0]
        require(re.findall(r"AUDIO_DEVICE_OUT_(\w+)", block) == [output],
                strategy + " policy route missing, mixed or changed")
        match = re.search(r"streamVolume:\s*(\d+)", part)
        if not match:
            name = device.split("(")[0]
            match = re.search(r"\(" + name + r"\): (\d+)", part)
        mute = [line for line in lines if line.startswith("Muted:")]
        require(match and mute == ["Muted: false"] and "Muted Internally: true" not in lines,
                stream + " volume unknown or muted")
        levels[stream.lower()] = int(match[1])
    require(levels["accessibility"] > 0, "accessibility volume is zero")
    return {"route": output, **levels}


class Device:
    def __init__(self, args):
        self.args = args
        self.base = [str(args.adb), "-H", HOST, "-P", str(args.server_port), "-s", args.serial]
        self.env = os.environ.copy()
        for name in ("ADB_SERVER_SOCKET", "ANDROID_ADB_SERVER_ADDRESS", "ANDROID_ADB_SERVER_PORT", "ANDROID_SERIAL"):
            self.env.pop(name, None)
        require(self.run("get-serialno") == args.serial, "ADB returned a different device")

    def run(self, *args):
        process = subprocess.run(self.base + list(args), env=self.env, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, timeout=10)
        require(process.returncode == 0, "ADB " + args[0] + " failed")
        return process.stdout.decode(errors="replace").strip()

    def shell(self, command):
        return self.run("shell", "-T", command)

    def guard(self):
        # Keep raw window, service and audio data in memory only.
        info = self.shell("am get-current-user; settings get secure enabled_accessibility_services; "
                          "dumpsys window | grep mCurrentFocus=; dumpsys audio; "
                          "echo ---POLICY---; dumpsys media.audio_policy | grep -A2 -E 'STRATEGY_(MEDIA|ACCESSIBILITY)'")
        status, _, policy = info.partition("---POLICY---")
        lines = status.splitlines()
        require(len(lines) > 3 and lines[0] == "0", "expected the Owner profile")
        if self.args.package:
            require(sum("mCurrentFocus=" in line for line in lines) == 1 and
                    re.search(r"mCurrentFocus=Window\{\S+ u0 " + re.escape(self.args.package) + r"/", lines[2]),
                    "expected app is not in the foreground")
        active = any(service.endswith(".TalkBackService") for service in lines[1].split(":"))
        require(self.args.check or active, "TalkBack is not enabled")
        route = verify_route(status, policy, self.args)
        return {"talkback": active, **route}


def service(sock, request):
    data = request.encode()
    sock.sendall(f"{len(data):04x}".encode() + data)
    require(receive(sock, 4, time.monotonic() + 2) == b"OKAY", "ADB audio socket not ready")


def connect(process, scid, args):
    # The same explicit transport is used for shell commands and the audio stream.
    # No forward/reverse mapping or listening TCP port is created.
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline:
        require(process.poll() is None, "scrcpy exited before capture")
        sock = socket.create_connection((HOST, args.server_port), timeout=2)
        try:
            service(sock, "host:transport:" + args.serial)
            service(sock, "localabstract:scrcpy_" + scid)
            return sock
        except (OSError, Stop):
            sock.close()
            time.sleep(.12)
        except BaseException:
            sock.close()
            raise
    raise Stop("could not connect to the temporary scrcpy server")


@contextlib.contextmanager
def temporary_server(device):
    args = device.args
    scid = f"{secrets.randbelow(0x7fffffff):08x}"
    remote = "/data/local/tmp/accessibility-audio-" + secrets.token_hex(10) + ".jar"
    device.shell("test ! -e " + remote)
    try:
        device.run("push", str(args.scrcpy_server.resolve()), remote)
        digest = device.shell(f"chmod 444 {remote} && sha256sum {remote}")
        require(digest.split() == [SERVER_SHA256, remote], "server check on device failed")
        device.guard()
        # The device-side deadline also applies if the transport dies before connect().
        command = (f"CLASSPATH={remote} timeout {args.seconds + 18} app_process / "
                   f"com.genymobile.scrcpy.Server 5.1 scid={scid} tunnel_forward=true "
                   "video=false control=false cleanup=false power_on=false raw_stream=true "
                   "audio=true audio_codec=raw audio_source=playback audio_usage=accessibility audio_dup=false")
        with subprocess.Popen(device.base + ["shell", "-T", command], env=device.env,
                              stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc:
            try:
                with connect(proc, scid, args) as audio:
                    try:
                        yield audio
                    finally:
                        with contextlib.suppress(OSError):
                            audio.shutdown(socket.SHUT_RDWR)
            finally:
                try:
                    output = proc.communicate(timeout=4)[0]
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                    raise Stop("scrcpy shutdown unconfirmed, check the device after its timeout")
            require(proc.returncode == 0 and not any(b in output for b in
                    (b"Unknown server option", b"Exception", b"ERROR:")), "server failed or ignored an option")
    finally:
        try:
            device.shell(f"rm -f {remote} && test ! -e {remote}")
        except (Stop, OSError, subprocess.SubprocessError) as error:
            raise Stop("verify removal of the temporary server on the selected device: " + remote) from error


def receive(sock, amount, deadline):
    data = bytearray()
    while len(data) < amount:
        remaining = deadline - time.monotonic()
        require(remaining > 0, "audio stream stalled")
        sock.settimeout(min(2, remaining))
        part = sock.recv(min(65536, amount - len(data)))
        require(part, "incomplete audio stream")
        data.extend(part)
    return data


def emit(**values):
    print(json.dumps(values), flush=True)


def collect(device, sock, initial):
    # Discard startup packets and signal the caller before they move focus.
    receive(sock, BYTES_SEC // 4, time.monotonic() + 4)
    require(device.guard() == initial, "audio settings changed during startup")
    start = dt.datetime.now(dt.timezone.utc)
    deadline = time.monotonic() + device.args.seconds + 4
    emit(event="ready", seconds=device.args.seconds)
    pcm = bytearray()
    for _ in range(device.args.seconds):
        pcm.extend(receive(sock, BYTES_SEC, deadline))
        require(device.guard() == initial, "audio settings changed during capture")
        require(time.monotonic() < deadline, "audio stream stalled")
    return start, pcm


def publish_clip(directory, args, start, route, pcm):
    # Create output only after the foreground and route checks and remote cleanup.
    require(len(pcm) == args.seconds * BYTES_SEC, "incomplete clip")
    if not any(pcm):
        emit(event="silence", seconds=args.seconds, saved=False)
        return 3
    folder = Path(tempfile.mkdtemp(prefix=start.strftime("%Y%m%d-%H%M%SZ-"), dir=directory))
    wav = folder / "clip.wav"
    receipt = folder / "clip.json"
    try:
        with wave.open(str(wav), "wb") as stream:
            stream.setparams((2, 2, RATE, 0, "NONE", "not compressed"))
            stream.writeframes(pcm)
        record = dict(start=start.isoformat(), package=args.package, seconds=args.seconds,
                      initial=route, usage="accessibility", duplicate=False,
                      server_sha256=SERVER_SHA256, temporary_server_removed=True,
                      wav_sha256=hashlib.sha256(wav.read_bytes()).hexdigest())
        receipt.write_text(json.dumps(record, indent=2) + "\n")
    except BaseException:
        for path in (wav, receipt):
            path.unlink(missing_ok=True)
        folder.rmdir()
        raise
    emit(event="saved", path=str(wav), seconds=args.seconds)
    return 0


def check_files(args):
    directory = args.output
    require(directory.is_absolute() and directory.is_dir() and not directory.is_symlink(),
            "--output must be an absolute path to an existing private directory")
    info = directory.stat()
    require(info.st_uid == os.getuid() and not info.st_mode & 0o077,
            "--output must be owned by you and private (mode 0700)")
    require(not directory.resolve().is_relative_to(Path(__file__).resolve().parents[1]),
            "keep private recordings outside the helper checkout")
    server = args.scrcpy_server
    require(server.is_file() and server.stat().st_size < 1024 * 1024
            and hashlib.sha256(server.read_bytes()).hexdigest() == SERVER_SHA256,
            "expected the pinned scrcpy server build described in docs/accessibility-audio.md")


def main(args):
    if args.check:
        emit(event="checked", **Device(args).guard())
        return 0
    check_files(args)
    lock = os.open(args.output, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise Stop("a recording is already using this output directory") from error
        device = Device(args)
        initial = device.guard()
        with temporary_server(device) as sock:
            start, pcm = collect(device, sock, initial)
        return publish_clip(args.output, args, start, initial, pcm)
    finally:
        os.close(lock)


def interrupt(*_):
    raise KeyboardInterrupt


if __name__ == "__main__":
    os.umask(0o077)
    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGHUP, interrupt)
    try:
        sys.exit(main(parse_args(sys.argv[1:])))
    except KeyboardInterrupt:
        print("Recording cancelled.", file=sys.stderr)
        sys.exit(130)
    except (Stop, OSError, subprocess.SubprocessError) as e:
        print("STOP:", str(e) if isinstance(e, Stop) else type(e).__name__, file=sys.stderr)
        sys.exit(2)
