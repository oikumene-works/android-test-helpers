# Record Android accessibility audio (experimental)

Use [capture_accessibility_audio.py](../tools/capture_accessibility_audio.py)
to hear what TalkBack announced after one action. For example, record a
button activation and listen for a repeated heading. Check actual accessibility
focus separately. Codex wrote this guide and tested the public command
offline and on a [Samsung Galaxy A36](validation.md#public-command-on-a-galaxy-a36).
The earlier three-device comparison used the server prototype.

**Use a controlled test phone with synthetic content and permission to record.**
The filter selects the Android audio usage `USAGE_ASSISTANCE_ACCESSIBILITY`
across the device. It can include other services, focus cues and notifications
read aloud. Checking the foreground package cannot isolate its audio.
Do not rely on speech reaching the phone or headphones while recording.
Keep another way to operate the device available and stop recording before
a separate live listening check.

## Build the matching server

Use Linux, Python 3.10 or later, Git, Bash, ADB, a JDK and the Android SDK.
Use one [fixed helper revision](versions.md) for a test. Run the following
commands in Bash from that checkout. Python uses the standard library only.
The server is required for recording. Its source and license are listed in
[provenance](provenance.md#external-references-and-dependencies).

Set `ANDROID_HOME` to an SDK containing platform `android-37.0` and build-tools
`37.0.0`. Codex used OpenJDK 21.0.13.1 on Linux x86-64. Review the
[pinned source](https://github.com/oikumene-works/scrcpy/commit/5d68ffb5d9ad312863e1ebb2c4266b956bb1fff4)
and [build script](https://github.com/oikumene-works/scrcpy/blob/5d68ffb5d9ad312863e1ebb2c4266b956bb1fff4/server/build_without_gradle.sh)
before running them. Build in a fresh directory. The script cleans its build
paths and a local `classes.dex`.

```bash
work=$(mktemp -d /tmp/accessibility-build.XXXXXXXX) || exit 1
server="$work/build/scrcpy-server"
(
  set -eu
  cd "$work"
  rev=5d68ffb5d9ad312863e1ebb2c4266b956bb1fff4
  git init -q source
  git -C source fetch --no-tags --depth=1 https://github.com/oikumene-works/scrcpy.git "$rev"
  git -C source checkout --quiet --detach FETCH_HEAD
  test "$(git -C source rev-parse HEAD)" = "$rev"
  ANDROID_PLATFORM=37.0 ANDROID_BUILD_TOOLS=37.0.0 BUILD_DIR="$work/build" \
    ./source/server/build_without_gradle.sh
  expected=7b5a8c4713558f51ffc5be680bfb18f8276109f89863502d0b9bd1c2bbd3f440
  printf '%s  %s\n' "$expected" "$server" | sha256sum --check
)
```

Continue only after the checksum passes. Different toolchains can produce
different bytes. Check the source pin and build versions on a mismatch.
The helper checks the file both locally and on the device. It refuses other
builds because a stock server may ignore `audio_usage=accessibility` and
capture unrelated sounds. No desktop scrcpy installation is needed.

## Check the test setup

The [server requires Android 13 or later for playback](https://github.com/oikumene-works/scrcpy/blob/5d68ffb5d9ad312863e1ebb2c4266b956bb1fff4/server/src/main/java/com/genymobile/scrcpy/audio/AudioPlaybackCapture.java#L148-L153).
The earlier device checks covered Android 16 and 17. Start with an unlocked,
authorized device in Android user 0 and a matching local ADB client and
server. An incompatible ADB client can disrupt a shared server.

Check the actual output route and volume before enabling speech. Keep the
device in use by one tester. Replace the three example values below with
the exact serial from your local ADB server, the foreground app ID and the
Bluetooth A2DP headset name. To require speaker output, use
`route=(--speaker)` instead. Observe local playback rules. No route is
selected by default.

```bash
adb -H 127.0.0.1 -P 5037 devices
serial='YOUR_SERIAL'
package='org.example.app'
route=(--headphones 'YOUR_HEADSET_NAME')
capture=(python3 -B tools/capture_accessibility_audio.py --serial "$serial" "${route[@]}")
"${capture[@]}" --check
```

The check reports the route, media and accessibility levels and whether a
service named `TalkBackService` is enabled. It can run with TalkBack off.
Add `--package "$package"` to check the foreground too. It uploads nothing.
The command uses `adb` on PATH and the local ADB server at `127.0.0.1:5037`.
Use `--adb /absolute/path/to/adb` and `--server-port PORT` for another local
setup. Both the commands and the audio stream use the same serial and port.

The route check needs recognizable `dumpsys audio` and `media.audio_policy`
output for both streams. Unknown, mixed, muted or mismatched routes and
zero accessibility volume stop the check. Device and OS formats vary.
A Bluetooth name alone cannot establish where sound is going.

## Record one action

Open the test screen, enable TalkBack and let startup speech finish. Choose a
duration long enough for the speech and any delayed hints. The default is
10 seconds and the allowed range is 1–60 whole seconds.

```bash
clips=$(mktemp -d "$HOME/accessibility-clips.XXXXXXXX") || exit 1
"${capture[@]}" --package "$package" --scrcpy-server "$server" \
  --output "$clips" --seconds 10
```

1. Wait for the JSON event `ready`, then perform one action promptly.
   The helper does not interact with the UI. Avoid running UI dump tools
   that could interrupt accessibility services.
2. Wait for the command to exit. On success, `saved` gives the absolute
   path to `clip.wav`. Listen through the end before interpreting a missing
   word or a repeated announcement. A nonzero file can contain a cue alone.
3. For another action, reuse the private output directory. Each saved clip
   gets a new subdirectory. Avoid simultaneous recordings on the same
   device. The directory lock only covers callers using that directory.

Keep the absolute output directory private (mode 0700) and outside source
checkouts. The helper uses no microphone, video, host playback or ADB port
mapping. It runs the server with raw playback audio, the accessibility
filter and duplication off. It checks foreground, service and route before
recording and after each second of audio. Brief changes can escape sampling.

A successful run writes stereo 48 kHz, 16-bit PCM and a `clip.json` receipt
with the UTC start time, requested package, duration, initial route and levels,
server and WAV hashes, and server removal status. Buffering limits timing
precision. The receipt excludes the serial, headset name and raw device dumps.
Keep both files private. Command lines and paths can also identify a device
or user. Review any material before sharing it.

## Interpret the exit status and clean up

| Exit | Meaning and response |
| --- | --- |
| 0 | Check passed or a complete nonzero clip was saved. Read the event to distinguish the two. |
| 3 | All samples were zero. No clip was saved. Check the route and try a known spoken label before drawing a conclusion. |
| 2 | Invalid input, a failed check, a transport error or unconfirmed cleanup. Resolve the reported error before retrying. |
| 130 | Interrupted. Check cleanup before resuming. |

The helper removes its temporary server and checks its absence before saving
the clip. If the device disconnects, allow the device-side timeout (requested
seconds plus 18) to expire and reconnect the same device. Check the reported
`/data/local/tmp/accessibility-audio-…jar` path and its SHA-256 against the
build above. Remove only the verified leftover and confirm its absence.
If the file or process cannot be identified, stop and inspect before deleting
anything. A hard kill or power loss can interrupt cleanup.

Restore the test settings and TalkBack state yourself. The helper does not
change them. Keep only the evidence needed for your test. Remove the temporary
build directory after use. No automatic cleanup runs later.
