# Field Recording Runbook (External USB-C Magic Trackpad & MacBook Pro)

A practical checklist for building, tuning, performing, and filming a single-take Force Touch trackpad drum & glass-bell performance, with clear visual proof that speakers are muted and thermal caps intact.

> **Hardware note:** Live hardware testing so far was validated on an **Apple Silicon Mac with a USB-C connected external Magic Trackpad (`--external`)** sitting bare on a wooden desk. Built-in MacBook Pro Force Touch support (`4 ms` SPI) and `calibrate` compile into the same binary and are ready to run on any Force Touch MacBook.

---

## 1. Build & dry-run (zero motor wear)

Run on macOS (Swift 5.7+ / Xcode Command Line Tools):

```bash
./build.sh
./trackpad-drum-solo list
./trackpad-drum-solo voices
./trackpad-drum-solo play carol-of-the-bells --preview
```

`--preview` plays the exact 19-voice, 4 ms / 6-sine acoustic twin through your speakers or headphones without touching the Taptic Engine. Use it (or `--render-wav renders/preview.wav`) whenever you're auditioning presets or dialing in a Gemini 4 Neon (`gemini-4-neon-high` / `gemini-4-neon-medium`) score generated via `./examples/run-via-agy.sh`.

Optional: verify any custom JSON score before live hardware playback:

```bash
python3 tools/verify_score.py presets/carol-of-the-bells.json --json
```

---

## 2. Desk & room acoustics

Force Touch glass radiates roughly +16 to +34 dB above a quiet room floor. Small setup tweaks make a huge difference:

- **Bare wooden desk — no desk mat.** Remove neoprene/leather desk pads. Direct contact between the Magic Trackpad (or MacBook feet) and a hard, hollow wooden desk turns the tabletop into a soundboard and noticeably boosts low-mid body.
- **USB-C cable recommended for external Magic Trackpads.** Plugging an external Magic Trackpad in over USB-C gives a rock-solid `125 Hz` (`8 ms`) HID pipe (versus ~66–90 Hz over Bluetooth) and eliminates wireless jitter.
- **Quiet room.** Turn off desk fans, space heaters, and noisy monitors. Close the door.
- **Hands completely off the glass.** Resting even one finger or wrist on the trackpad (or palm rest) damps vibrations immediately. After hitting Enter, take both hands completely off the hardware before the countdown finishes.

---

## 3. Optional glass calibration (10 seconds, gentle `0.35` amp)

Every pane of Force Touch glass has its own resonant peaks and dead spots. If your recording Mac has an attached mic near the trackpad (built-in MacBook mic or close desk mic selected as macOS input), map your glass once on the bare desk in a quiet room:

```bash
# External USB-C Magic Trackpad (place desk mic 2–4" angled at glass first)
./trackpad-drum-solo calibrate --external --out glass_profile.json --amp 0.35

# Built-in MacBook Pro trackpad
./trackpad-drum-solo calibrate --out glass_profile.json
```

What it does:
- Plays a gentle (`0.35` amp) stepped sine sweep across 32 log-spaced frequencies (`120–3,600 Hz`, `140 ms` on / `120 ms` cool gap).
- Captures acoustic response via `AVAudioEngine`, runs Goertzel DFT per frequency, and writes `glass_profile.json` (`peaks_hz`, `dead_spots_hz`, `recommended_pvc_hz`, `response_db`).
- Save your top peaks and dead spots if you want to drop them into `docs/blog-draft.md`.

*(Skipping calibration is totally fine — `play` falls back cleanly to `presets/default_glass_profile.json`.)*

---

## 4. Mic placement & single-take camera framing

Anyone watching a video of a muted Apple trackpad playing *Carol of the Bells* or *Silver Bells* will reasonably assume you dubbed audio in post. Solve that in camera:

### Microphone placement
- Position a close external mic (cardioid condenser, dynamic, or a phone recorder on a mini tripod) **2–4 inches above the trackpad, angled down toward the glass**.
- Decouple the mic from the tabletop (boom arm, shock mount, or folded towel under a mini stand) if direct desk thump muddies crisp bell/rimshot transients; run a quick 5-second test take to check balance.
- Leave ~12 dB of headroom so the `--sync-clap` rimshot doesn't clip.

### Single-take camera shot
Shoot **one continuous uncut take** (4K 16:9 landscape with a little breathing room around the trackpad + screen center so `scripts/mux_recording.sh` can also crop a clean 9:16 vertical Short):

1. **Maximize your Terminal window** on the display behind/beside the trackpad and bump font size so the 24-bit ANSI drum pads, 6 PVC tubes, `★ BELL` chime indicator, thermal meter, and green **`SPEAKERS MUTED`** badge stay legible on mobile.
2. **Keep the trackpad clearly in frame** (with the USB-C cable visible if using `--external`) so viewers see both hands stay completely off the glass for the entire performance.
3. **Show mute proof on camera:** tap macOS Mute (or open the menu bar volume slider) at the start of the take so the muted speaker HUD appears right before the countdown hits zero.

### Recommended shot: The Uncut Bare-Wood Mute Test (~25s, `C + E` proof move)
For the strongest single-take proof that nothing is dubbed in post, combine a surface A/B reveal with a real-time finger choke in one completely uncut 9:16 take:

1. Start with the USB-C Magic Trackpad sitting on a **thick folded towel** (or neoprene desk mat) next to bare wood, with the muted Mac screen + green **`SPEAKERS MUTED`** badge visible behind it.
2. Run `./trackpad-drum-solo play carol-of-the-bells --external --no-voice --slate 5 --require-muted` (head-trim the 5-second countdown in post so the chimes start on frame 1).
3. **`0:06` — Towel to bare wood:** lift and slide the trackpad onto bare wood; viewers immediately hear the tabletop turn into a soundboard. Pull both hands completely away.
4. **`0:14` — Two-finger glass choke:** gently lay two fingertips flat on the center of the glass for ~1.5–2 seconds — the chimes instantly drop to a muffled whisper — then lift your hand away so they ring straight back out. Zero cuts, zero doubt.

---

## 5. Roll the live take (Holiday Bells & Drum Solo Commands)

1. Mute macOS speakers (press Mute, or run `osascript -e 'set volume with output muted'`).
2. Start camera + external audio recorder.
3. Run your chosen track with the 5-second slate, acoustic sync clap, and CoreAudio mute gate:

### Path A — External USB-C Magic Trackpad (`--external`, tested live)

```bash
# Public-domain Holiday Glass Bells takes (cleanest for public social videos)
./trackpad-drum-solo play carol-of-the-bells            --external --no-voice --slate 5 --require-muted
./trackpad-drum-solo play carol-of-the-bells            --external --max-amp 0.75 --slate 5 --sync-clap --require-muted
./trackpad-drum-solo play jingle-bells                  --external --max-amp 0.75 --slate 5 --sync-clap --require-muted
./trackpad-drum-solo play we-wish-you-a-merry-christmas --external --max-amp 0.75 --slate 5 --sync-clap --require-muted

# Optional alternate / local encore: Silver Bells
./trackpad-drum-solo play silver-bells       --external --no-voice --slate 5 --require-muted

# Blue Man Group PVC + linear funk percussion showcase
./trackpad-drum-solo play blue-man-glass     --external --max-amp 0.75 --slate 5 --sync-clap --require-muted
```

*(Shortcut: `./trackpad-drum-solo demo` defaults to `carol-of-the-bells`. Add `--glass glass_profile.json` if you calibrated, or `--no-voice` to skip the 2-second deadpan trackpad-voice cold open. Note: *Silver Bells* (1950) is still under copyright, so *Carol of the Bells* or *Jingle Bells* is the cleanest choice for a public video while *Silver Bells* makes a great local demo/encore and also loads locally in `docs/demo.html` via `Load .json`.)*

### Path B — Built-in MacBook Pro Trackpad (drop `--external`)

```bash
./trackpad-drum-solo demo                --glass glass_profile.json --max-amp 0.75 --slate 5 --sync-clap --require-muted
./trackpad-drum-solo play silver-bells   --glass glass_profile.json --max-amp 0.75 --slate 5 --sync-clap --require-muted
./trackpad-drum-solo play blue-man-glass --glass glass_profile.json --max-amp 0.75 --slate 5 --sync-clap --require-muted
```

### Tuning `--slice-ms` & checking HID latency telemetry

Live playback locks to `mach_absolute_time()` wall clock and adapts slice spacing automatically (`1.20×` EWMA measured HID latency):
- **Built-in MacBook Pro SPI:** defaults to `4.0 ms` (`250 Hz`).
- **External Magic Trackpad (`--external`):** defaults to `16.0 ms` so `125 Hz` USB-C and `66–90 Hz` Bluetooth HID pipes never back up and stretch tempo.
- Want tighter USB-C response or extra headroom over noisy Bluetooth? Override explicitly with `--slice-ms`:
  ```bash
  ./trackpad-drum-solo play carol-of-the-bells --external --slice-ms 12 --require-muted   # brisk USB-C
  ./trackpad-drum-solo play carol-of-the-bells --external --slice-ms 20 --require-muted   # conservative Bluetooth
  ```
- Check the summary printed after each run:
  `hid latency: avg X.X ms (max Y.Y ms) · slice Z.Z ms · actual A.As / score B.Bs`
  Confirm `actual` matches `score` within ~0.2s — and jot those real numbers down for `docs/blog-draft.md`!

### Thermal etiquette between takes
- **Wait 60–90 seconds between full live takes** so the Taptic Engine coil cools completely.
- **Do not loop live haptic runs back-to-back** (see `os6/nospeaker` Issue #15). The 5-second rolling thermal governor protects against intra-solo spikes, and a brief pause between takes protects against cumulative heat.
- Watch the live thermal bar in the TUI: all 5 curated presets stay green (`< 0.35`, well under the `0.55` cap) with zero hard clamping.

---

## 6. Post-production (`scripts/mux_recording.sh`)

Once you have your raw camera clip (and optional close-mic WAV), run `scripts/mux_recording.sh` to align audio on the `--sync-clap` spike, apply gentle high-pass + compression + loudness normalization tuned for quiet Force Touch glass, and export all three deliverables:

- **`<name>-16x9.mp4`** (1920×1080 landscape) — YouTube & `nicklosier.com/trackpad-drum-solo` embed
- **`<name>-9x16.mp4`** (1080×1920 vertical) — LinkedIn & YouTube Shorts
- **`<name>-readme.gif`** (palette-optimized loop) — copy to `assets/demo.gif` for `README.md`

```bash
# Camera video + external close-mic WAV, auto-aligned on the --sync-clap spike
./scripts/mux_recording.sh --video take1.mov --audio mic.wav --detect-clap --out-dir renders/

# Camera audio only, or inspect all flags (manual --audio-offset, --trim-start, --dry-run, etc.)
./scripts/mux_recording.sh take1.mov
./scripts/mux_recording.sh --help
```

*(Quick check before publishing: watch the exported 16:9 and 9:16 MP4s on headphones to confirm dead-on sync on the `--sync-clap` hit, zero clipping, and readable `SPEAKERS MUTED` text on mobile.)*

---

## 7. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `calibrate` records silence or fails with mic permission error | macOS blocked Terminal microphone access | **System Settings → Privacy & Security → Microphone** → toggle ON for your terminal app (Terminal / iTerm2 / Ghostty), quit and reopen the terminal, then re-run `calibrate`. |
| Gatekeeper or managed-Mac endpoint security restricts `./trackpad-drum-solo` | The binary dynamically loads private `MultitouchSupport.framework`; enterprise-managed Macs often restrict locally compiled or private-framework binaries. | **Do not try to bypass endpoint security.** Run live haptic builds on a personal Mac (with a built-in Force Touch trackpad or an external USB-C Magic Trackpad via `--external`). |
| `--require-muted` exits non-zero even though laptop speakers sound quiet | CoreAudio checks the *default* output device — a connected Bluetooth headset, monitor audio, or USB DAC may still be unmuted. | Switch macOS output to Internal Speakers and mute it (or mute the active default output), then retry. |
| External Magic Trackpad sounds choppy or drifts slightly over Bluetooth | Bluetooth HID polls slower (~66–90 Hz) and has higher jitter than USB-C (~125 Hz). | Connect the Magic Trackpad with a **USB-C cable**, or raise `--slice-ms 20`. Check `hid latency` in the run summary. |
| Trackpad sounds faint or thin | Desk mat damping, hand touching chassis, or wrong target device. | Set the trackpad bare on a hard wooden desk, keep hands off the glass, and confirm `--external` matches whether you're using an external Magic Trackpad or built-in trackpad. |
| Timing feels sluggish after a macOS beta update | `MultitouchSupport.framework` is a private Apple API and OS betas occasionally change HID actuator timing. | Run `--render-wav renders/check.wav` to isolate software vs. OS driver behavior. |
| Terminal cursor/colors look weird after an abnormal kill | Normal Ctrl-C (`SIGINT`) restores the terminal and calls `MTActuatorClose`, but `kill -9` skips teardown. | Run `tput cnorm && reset`. |

---

*Views are my own and do not represent any employer.*
