# Validation and its limits

Codex performed the checks and experiments summarized below and wrote this
summary from the retained local records. The operator directed and bounded
the work; where recorded, the operator viewed the stopped emulator and
released cleanup, and enabled the phone's synthetic accessibility service
manually. These actions are not independent verification of the results.

## Reproducible checks included here

```sh
python3 -B -m unittest discover -s tools/tests -p 'test_*.py' -v
```

The imported suite has 41 capture tests and 16 network tests. Capture tests
invoke the real CLI with a local fake ADB. They cover explicit connection
selection, preserved older evidence, malformed PNG/XML, missing context,
locale fallback, method selection, helper identity, locking, timeouts,
interruption and uncertain cleanup. Network tests cover all three outcomes,
independent receipt mismatches, corruption, timing, wrong connections and
unsupported formats. A further public-example test covers all seven example
outcomes, synthetic labels, temporary fake-device cleanup, repeatable network
bytes and refusal to replace existing output.

The 57 imported tests passed in the new checkout on Linux with Python 3.14.7
on 19 October 2026. The added example test also passed. These checks do not
launch an emulator or contact a phone or network. They do not establish
Android runtime behavior, other host compatibility or a Python-version matrix.

On 20 October 2026, Codex corrected the interpretation of an unset clock
preference. The CLI regression checks cover a successful `null` response,
explicit `12`/`24` preferences, empty and unexpected output, and a failed read
that nevertheless prints `null`. Only the valid default/explicit cases may
complete. An unrelated missing setting remains partial. Codex also replayed
the retained clock command's successful `null` response locally; the original
capture was not changed. This is interpretation and synthetic CLI validation,
not a new phone or emulator run. All 62 local tests passed on Linux with
Python 3.14.7 after this change.

## Accessibility audio

On 20 December 2026 Codex generalized an earlier local TalkBack recorder
and tested the [public helper](accessibility-audio.md) on Linux x86-64.
The 17 offline tests cover target and route checks, startup, fragmented
audio reads, stream limits, private output, digital silence, failure to
write a receipt, interruption, server hash mismatch and cleanup failures.
The full suite passed with Python 3.14.10.

Codex also fetched the [published server commit](https://github.com/oikumene-works/scrcpy/commit/5d68ffb5d9ad312863e1ebb2c4266b956bb1fff4)
without authentication. The manual build matched the server used on the
devices byte for byte. In a separate CLI rehearsal with fake ADB and a
local loopback socket, all 480,000 synthetic stereo frames, the receipt,
output permissions and simulated cleanup matched expectations.

### Public command on a Galaxy A36

On 20 December 2026 Codex ran the [published Python command](https://github.com/oikumene-works/android-test-helpers/blob/68c3d6b877ed4e8cea093b94fe3e5a2760f6cae8/tools/capture_accessibility_audio.py)
from a fresh checkout with the server rebuilt from the public source.
The Galaxy A36 ran Android 17 and TalkBack 17.2 in Finnish. Both media
and accessibility audio were routed to Bluetooth A2DP headphones.
The command rejected a different foreground package and refused to
record with TalkBack disabled. Neither attempt saved a clip.

Codex recorded two clips with TalkBack enabled, using the same test app
and synthetic data as in the local launcher trial. On replay, Codex heard
the focus cue, button label and activation hint in the 10-second clip.
The 11-second clip contained one announcement of the new heading after
activation. A separate accessibility probe confirmed focus on that
heading. Both WAV files matched their recorded hashes and expected
frame counts.

Codex verified removal of the temporary server and test packages and
restoration of the initial settings. This run checked recorded speech.
There was no separate live listening assessment.

### Earlier device observations

Codex ran these controlled experiments, listened to the files and checked
the PCM samples. The operator supplied the devices and reported what was
audible during the listening comparisons.

| Device | Observation with the server prototype |
| --- | --- |
| Samsung SM-X210, Android 16 | Filtered playback without duplication retained TalkBack and focus cues. Separate media and notification tone controls produced silent files. |
| Samsung Galaxy A36, Android 17 | With duplication off, the operator heard the melody on Bluetooth headphones. Codex heard the focus cue and speech without the melody in the overlapping recording. |
| Pixel 9a, GrapheneOS on Android 17 | The same separation held. With an unfiltered server and duplication off, the recording included both sounds and the listener heard neither. |

With duplication enabled, the filtered recordings were silent on all three
devices. On both phones the operator heard speech and the melody together.
A silent file cannot establish that TalkBack was silent on the device.

In a separate A36 check using the local launcher, Codex replayed a button
label and activation hint, then a single heading announcement after activation.
A separate focus check confirmed the heading. The operator connected the
headphones. Codex made the listening judgments for that check. These
observations do not establish compatibility with other devices, Android
versions or speech services. Private recordings remain outside this repository.

## Previously recorded device evidence

The initial publication preserves the helper source bytes from the local
experiments. Private raw device records remain with the maintainer; this
summary does not make them independently reproducible public evidence.

| Date / experiment | What Codex observed | Boundary |
| --- | --- | --- |
| 12 October 2026, stock capture | AOSP Android 16 / API 36 settings capture; explicit 24-hour format produced complete output, default `null` format stayed partial. Artifacts, locale/focus and cleanup checked. | Earlier capture version; not a claim about all Android releases. |
| 17 October 2026, no-idle extension | AOSP API 36 stock dump worked on a stopped synthetic screen; on a continuously updating screen, stock failed and the no-idle fallback returned a usable tree. | No-idle helper source is unchanged; this was not a physical-phone test. |
| 19 October 2026, preserving prototype | AOSP API 36 and Samsung Galaxy A36 / Android 16: stock capture restarted the synthetic service; preserving capture retained the same service instance, fresh trees and received events during an open connection. | Prototype evidence on one synthetic service; not the later Python integration on that phone. |
| 19 October 2026, preserving integration | AOSP API 36: three complete captures and an intentionally timed-out partial capture; all four cleaned up. Same service instance, 36 received events, maximum observed interval 267 ms. | Full CLI integration on emulator only. Event delivery was not proved lossless. |
| 15 October 2026, network checker | One direct HTTP connection over the emulator's Wi-Fi route was observed in a server-side capture. Separate server receipt and Android raw response agreed. An earlier failed stdin attempt was inconclusive. | No real verified gap was produced. No HTTPS, proxy, VPN, IPv6 or whole-app coverage claim. |

The prototype and integration environments and temporary installations were
cleaned up in their original runs. Publication preparation did not reopen
them. It added device-free examples and reran appropriate local checks.

The preserving method on GrapheneOS, arbitrary accessibility services and broad
device/version coverage are unverified. No new AutoScroller test was performed
with the preserving method. A declared minSdk is not a passed compatibility
range. Screenshot, tree and context times differ because capture is sequential.
Report these limits alongside any use of the results.
