# 🥁 trackpad-drum-solo

> Turn an Apple Force Touch trackpad (built-in MacBook Pro or USB-C/Bluetooth Magic Trackpad) into a self-calibrating Blue Man Group PVC-pipe, drum, and holiday glass-bell kit — speakers muted, zero third-party Swift dependencies, directed in a closed audio loop by Gemini via Antigravity (`agy`).

<p align="center">
  <!-- Replace with assets/demo.gif once recorded via scripts/mux_recording.sh -->
  <img src="assets/demo.gif" alt="Apple Force Touch trackpad playing a drum and glass-bell solo with speakers muted and 24-bit ANSI TUI running" width="820">
</p>

<sub>*Speakers muted. Hands off the glass. Sound coming straight off the Force Touch actuator — [watch the full take on YouTube](https://youtube.com/) (placeholder until recorded) · [recording runbook](RECORDING.md) · [essay draft](docs/blog-draft.md).*</sub>

> **Hardware testing note:** Live haptic playback so far has been tested on an **Apple Silicon Mac with a USB-C connected external Magic Trackpad (`--external`)** sitting bare on a wooden desk. Built-in MacBook Pro Force Touch support (`4 ms` SPI) and `calibrate` compile cleanly into the same binary and are ready to run on any Force Touch MacBook.

> **Interactive browser demo (no Mac needed):** Open [`docs/demo.html`](docs/demo.html) locally (rebuilt via `python3 tools/build_web_demo.py`, embedded in [`docs/nicklosier-blog.html`](docs/nicklosier-blog.html), and live at [nicklosier.com/trackpad-drum-solo](https://nicklosier.com/trackpad-drum-solo) once published) for a zero-dependency Web Audio preview of `Carol of the Bells`, `Jingle Bells`, `We Wish You a Merry Christmas`, and `PVC on Glass` — including the bare-wood/towel/mid-air surface switch, hold-to-mute glass pad, live 5s thermal bar, and a local `Load .json` button for `presets/silver-bells.json` or custom AGY scores.

---

## Why

Because I'm a drummer (Roland TD-17 V-drums MIDI-modded into Rock Band at home) who saw Cody Collier's [`nospeaker`](https://github.com/os6/nospeaker) make a MacBook trackpad sing on LinkedIn, and my immediate thought was: *cool — now where's the pocket?*

The Force Touch Taptic Engine isn't a speaker. It's a linear resonant actuator bolted under a sheet of glass, and it has strong opinions about physics: barely audible below 150 Hz, loudest between 500 Hz and 2 kHz, quantized above ~1.6 kHz, and riddled with model-specific dead spots. Trying to fake a 50 Hz arena kick drum on that hardware mostly produces a faint buzz.

Lean into the 260 Hz–1.45 kHz sweet spot instead, tune six resonant overtone tubes to your own trackpad's measured acoustic peaks, and layer tight linear percussion on top — and you accidentally invent a **Blue Man Group PVC-pipe kit** inside your laptop.

No external speakers. No audio hijack tricks. No third-party Swift dependencies. Just `MultitouchSupport.framework`, a 5-second thermal governor, and a closed-loop AI drum director that listens to its own solo before the motor ever fires.

---

## How it works

```
  [ ./trackpad-drum-solo calibrate ]            10s low-amp mic sweep (120–3600 Hz)
                 │
                 ▼  glass_profile.json (peaks, dead spots, 6 tuned PVC notes)
  ┌─────────────────────────────────────────────────────────────────────────┐
  │  Closed-Loop AI Drum Director  (tools/agy_director.py via `agy -p`)     │
  │                                                                         │
  │   prompts/drum_director.md ──▶ Gemini composes 4-act JSON score         │
  │                                       │                                 │
  │                                       ▼                                 │
  │                    tools/verify_score.py (schema + 5s thermal sim)      │
  │                                       │                                 │
  │                                       ▼                                 │
  │                    tools/render_wav.py (4ms / 6-sine acoustic twin)     │
  │                                       │                                 │
  │                                       ▼                                 │
  │          prompts/audio_critic.md ──▶ Gemini listens & critiques WAV     │
  │                                       └── loops up to --rounds N        │
  └─────────────────────────────────────────────────────────────────────────┘
                 │
                 ▼  verified solo JSON (schema/solo.schema.json)
  [ ./trackpad-drum-solo play ]                 wall-clock adaptive HID mixer + 5s thermal governor
                 │                              + 24-bit ANSI drum kit, PVC pipe & ★ BELL TUI
                 ▼  MTActuationActuate (CoreAudio SPEAKERS MUTED verified)
  [ Force Touch Glass (Magic Trackpad / MBP) ] ──▶ bare wooden desk ──▶ room air
```

---

## The engineering problems worth knowing about

### 1. Force Touch acoustic physics — turning 200 Hz–2 kHz from a bug into the whole instrument

Apple's private `MultitouchSupport.framework` accepts a `CFDictionary` containing a `BaseWaveform` (Gaussian transient) plus up to **6 simultaneous sine tones** (`Tones`). Acoustic measurements from `os6/nospeaker` and community glass-mapping runs show what the hardware actually does:

- **Audible range:** ~98 Hz to 3,951 Hz (+16 to +34 dB above a quiet room floor).
- **Sweet spot:** ~500 Hz–2,000 Hz, peaking near 1 kHz, with sharp per-machine glass resonances and dead spots.
- **Upper-band quantization:** Above ~1.6 kHz on Apple Silicon trackpads, the actuator driver quantizes pitch to discrete steps around `24000 / n` Hz (~7 distinct pitches in the top octave) — useless for delicate melody, totally fine for noisy hi-hats, snares, and crash shimmer.

Instead of fighting that curve, `trackpad-drum-solo` builds a 19-voice kit *for* it:
- **6 pitched Blue Man Group PVC tubes (`pvc_1`..`pvc_6`)** synthesized as hollow cylindrical overtones (fundamental + `3×` odd harmonic + subtle mallet pitch drop and slap transient) right inside `260–1,450 Hz`. Run `calibrate` once (a 10-second, low-amp `0.35` stepped sweep across 32 frequencies captured via `AVAudioEngine` + Goertzel dB math) and the engine snaps your PVC scale toward your actual trackpad's resonant peaks and away from its dead spots.
- **1 crystalline tubular `bell`** (zero pitch-bend fundamental + `2×` octave + `2.756×` bell partial + crisp `4×` chime strike, `320 ms` default) so holiday melodies like *Carol of the Bells*, *Jingle Bells*, and *Silver Bells* ring dead-in-tune right in the glass's loudest `440–1,350 Hz` band.
- **12 crisp percussion voices** designed for glass: a click-forward `kick` using `BaseWaveform` Gaussian punch + `1,850 Hz` attack click + `538 → 118 Hz` pitch dive, `snare` (`215 Hz` shell body + randomized `1.45–3.75 kHz` wire burst), `rimshot`, `cowbell`, `clap`, three tuned toms, `crash`, and choked `hat_closed` / `hat_open`.

### 2. Actuator burnout (`nospeaker` Issue #15) — why the thermal governor comes first

When I built [`reachy-beat-robots`](https://huggingface.co/spaces/n0012/reachy-beat-robots) (a Reachy Mini robot dancing bar-locked to Kraftwerk and Daft Punk), an early over-aggressive outro literally walked the robot off the table. Every move pattern since then has lived inside hard per-axis physical caps.

MacBook trackpads have their own version of falling off the table: [`os6/nospeaker` Issue #15](https://github.com/os6/nospeaker/issues/15) documented an M1 MacBook Air hitting 6,303 kernel errors (`AppleActuatorHIDEventDriver::simpleSetReport returned 0xE00002BC` / `kIOReturnError`) after running full-amplitude shows back-to-back — permanently killing Force Touch haptics across reboots.

Short decaying drum transients have much lower duty cycle than continuous speech or sine sweeps, **if you engineer hard limits into the loop before playing a single note:**

| Guardrail | Value | What it prevents |
|---|---|---|
| Control slice rate | `4.0 ms` (250 Hz) built-in SPI; adaptive `16.0 ms`+ on external USB-C / Bluetooth Magic Trackpad (`--slice-ms 4..40`), max `6` tones/slice | Matches built-in driver floor (`>3.5 ms`), keeps USB-C/Bluetooth HID locked to wall-clock tempo, and prevents command queue backlog |
| Per-slice tone sum | `sum(amp_i) <= 1.0` | Exceeding `1.0` stalls `MTActuationActuate` |
| Master amplitude | Default `0.75`, hard clamp `<= 0.85` | Eliminates sustained `level = 1.0` coil saturation |
| Rolling 5s thermal load | `mean(slice_level^2)` over 1,250 slices: warn `>= 0.35`, linear duck `0.45..0.55`, hard cool-gap clamp `> 0.55` until `< 0.50` | Stops dense climax rolls from overheating the coil |
| Buzz-roll throttle | Automatic thinning above `0.42` rolling load | Prevents 32nd-note/buzz fills from spiking duty cycle |
| Score structure rules | Hard musical cap `<= 60s` (`75s` schema ceiling with voice intro), single `energy: 5` climax, mandatory `breakdown` cooldown (`energy <= 2`) on solos `>= 16` bars | Gives both the listener's ear and the Taptic Engine a breather |
| Clean teardown | `SIGINT` / `SIGTERM` handler calls `MTActuatorClose` + restores terminal | Never leaves the HID actuator stranded open |

> **Tip:** Prototype new scores with `--preview` (speakers), `--render-wav` (offline file), or `--external` (a replaceable Magic Trackpad 2+) before running hot takes on a laptop's built-in trackpad.

### 3. "DSP measures, Gemini interprets" + the `--render-wav` acoustic twin

The single biggest lesson from `reachy-beat-robots` was splitting measurement from musical direction. LLMs are great at phrasing, contrast, call-and-response, and pacing — and terrible at raw physics and timing (on Reachy, Gemini once guessed Daft Punk's *Robot Rock* at 104 BPM when librosa measured 112.35).

Here, deterministic code owns everything physical:
- `calibrate` measures the trackpad glass via Goertzel DFT.
- `tools/verify_score.py` validates the JSON schema, checks contiguous bar coverage, simulates every 4 ms slice, and rejects any score that violates thermal or duration budgets.
- `tools/render_wav.py` (and Swift's `--render-wav`) implements the **exact same** 19-voice, 4 ms-slice, 6-sine, Gaussian-base, glass-EQ synthesis model offline into a 44.1 kHz 16-bit mono WAV.

That acoustic twin enables a **closed multimodal loop** with Antigravity (`agy`) powered by **Gemini 4 Neon**: `gemini-4-neon-high` (deep `HIGH` thinking) composes a 4-act score → Python validates and renders it → a separate `gemini-4-neon-medium` (`MEDIUM` thinking) call listens directly to the rendered WAV + thermal telemetry via `prompts/audio_critic.md` and scores pocket, PVC/bell melodic hook, dynamic contrast, and thermal headroom → revises until approved. Zero trackpad wear while iterating.

> *[INSERT: live Gemini 4 Neon run timing, thermal peak, and critic score from `./examples/run-via-agy.sh`]*

### 4. Things that sound like they'd help and don't

- **Cranking `--max-amp` to `1.0`.** The engine deliberately hard-clamps at `0.85` (default `0.75`). Above `0.85`, perceived loudness barely increases while coil heat climbs as `amp^2` — and you inch straight toward Issue #15 territory.
- **Writing heavy 50–80 Hz sub-bass kicks.** The glass barely moves enough air down there to register on a mic. A punchy trackpad kick comes from a tight high-mid attack (`BaseWaveform` Gaussian + `1,850 Hz` beater click + rapid `538 → 118 Hz` pitch dive), not sub-bass.
- **Playing on a desk mat, soft wood pad, or your lap.** A neoprene desk pad eats half your volume and all your body resonance. Put the MacBook bare on a hard, hollow wooden desk and keep both hands completely off the chassis.
- **Stacking 6 loud drums on the exact same 16th-note.** Because `sum(amp_i)` must normalize to `<= 1.0`, hitting kick + snare + crash + three PVC tubes simultaneously makes *every single voice quieter*. Linear drumming (one or two crisp voices per 16th-note slice, real ghost notes at `0.22–0.35`, breathing room in breakdowns) hits way louder on Force Touch glass than dense rock chords.
- **Letting the LLM emit raw frequencies or millisecond timestamps.** It drifts, repeats stale rhythms, and ignores dead spots. Keep the score grid-locked in 16th-note steps with named voices and let the deterministic engine resolve swing, rudiments, glass retuning, and thermal ducking.
- **Blindly blasting 250 Hz packets over USB-C or Bluetooth HID.** A built-in MacBook trackpad sits on fast internal SPI (`4 ms` slices are trivial), but live testing on a USB-C external Magic Trackpad (`125 Hz` / `8 ms` HID poll — Bluetooth is ~`66–90 Hz`) showed synchronous `4 ms` packets saturate the pipe 2× and drag fast tracks into slow motion behind `--preview`. Locking live playback to `mach_absolute_time()` wall clock with adaptive `1.20×` EWMA HID pacing (`--slice-ms`, defaulting to `16 ms` on `--external`), transient-snapped wakes, and sustained PVC/bell stretching (`<= 26 ms`) keeps external trackpads dead on tempo without losing 4 ms-slot thermal accuracy.

---

## Stack

| Layer | Tech |
|---|---|
| Haptic engine, TUI & calibrator | Swift 5.7+ (`swift/*.swift`), zero third-party deps — `MultitouchSupport.framework`, `AVFoundation`, `CoreAudio`, `IOKit`, `Darwin` (`mach_absolute_time`) |
| Validator & acoustic twin | Python 3.11+ stdlib only (`tools/verify_score.py`, `tools/render_wav.py`) |
| Score contract | JSON Schema (`schema/solo.schema.json`) |
| AI Drum Director + Audio Critic | Antigravity CLI (`agy`) driving Gemini 4 Neon (`gemini-4-neon-high` / `gemini-4-neon-medium`, `tools/agy_director.py`, `prompts/drum_director.md`, `prompts/audio_critic.md`) |
| Interactive browser simulator | Self-contained Web Audio API page (`docs/demo.html`, embedded in `docs/nicklosier-blog.html`, built via `tools/build_web_demo.py`) |
| Recording post-production | `ffmpeg` (`scripts/mux_recording.sh`) → 16:9 MP4, 9:16 vertical Short, README GIF |

---

## Included presets & 19-voice kit

Five curated presets ship in `presets/` (indexed in `presets/_manifest.json`; run `./trackpad-drum-solo list` to browse them) — focused strictly on the sounds that shine on vibrating glass: four holiday glass-bell classics plus an original Blue Man Group PVC & linear funk showcase:

| Slug (`play <slug>`) | File | Tempo & Length | Vibe |
|---|---|---|---|
| `carol-of-the-bells` *(default / `demo`)* | `presets/carol-of-the-bells.json` | 120 BPM · ~42s | Blue Man Group × TSO glass bells (`Bb4–A4–Bb4–G4` ostinato) + descending PVC bass + pounding tom build (public domain) |
| `jingle-bells` | `presets/jingle-bells.json` | 132 BPM · ~38s | Crystalline `523–880 Hz` sleigh bells + Blue Man Group funky PVC bass & drum groove (public domain) |
| `we-wish-you-a-merry-christmas` | `presets/we-wish-you-a-merry-christmas.json` | 96 BPM (3/4 handbell waltz) · 35s | C-major handbell-choir arrangement (`392–1,046 Hz`, zero intro, 89 bells) opening on pure glass bells → *Good Tidings* music-box bridge → joyous PVC waltz finale (public domain) |
| `silver-bells` | `presets/silver-bells.json` | 90 BPM (3/4 waltz) · ~51s | 95 crystalline F-major glass-bell hits (`440–1,046 Hz`) singing the verse and echo-answer chorus over a warm Blue Man Group PVC waltz bass (`oom-pah-pah`) |
| `blue-man-glass` | `presets/blue-man-glass.json` | 124 BPM · ~48s | 4-act Blue Man Group PVC-pipe + linear funk solo: Pipe Check & Pocket → PVC Call & Response → Breakdown Cooldown → Linear Rudiment & Pipe Climax + sharp crash choke |

**The 19 voices (`./trackpad-drum-solo voices`):**
- **12 Percussion:** `kick`, `sub_kick`, `snare`, `rimshot`, `hat_closed`, `hat_open`, `crash`, `clap`, `tom_high`, `tom_mid`, `tom_floor`, `cowbell` (`hat_closed` immediately chokes ringing `hat_open`)
- **6 Pitched PVC Tubes:** `pvc_1`..`pvc_6` (default D-minor pentatonic `[293.66, 349.23, 392.00, 440.00, 523.25, 587.33]` Hz; auto-snapped to resonant peaks when `--glass` is passed)
- **1 Crystalline Tubular Bell:** `bell` (zero pitch-bend carillon chime — fundamental + `2×`, `2.756×`, and attack `4×` partials, `320 ms` default — built for dead-in-tune holiday & melodic leads across `260–1,568 Hz`)
- **5 Rudiments:** `single`, `flam` (`-18 ms`), `drag` (`-36/-18 ms`), `double` (`+32 ms`), `buzz` (4 decaying taps @ `20 ms`, thermally throttled)

---

## Quick start

### 1. Build (macOS with Force Touch trackpad, Swift 5.7+ / Xcode CLT)

```bash
./build.sh                 # native arm64/x86_64 binary (linker-signed automatically)
./build.sh --universal     # universal arm64 + x86_64 binary via lipo (ad-hoc signed)
./build.sh --sign          # explicitly run ad-hoc codesign (-s -) on native builds
./build.sh --check         # type-check Swift sources without linking a binary
```

Runs from Terminal without disabling SIP or adding special entitlements. (Cannot run inside the Mac App Sandbox because of `MultitouchSupport.framework`.)

### 2. Browse presets, inspect voices & preview over speakers first (zero motor wear)

```bash
./trackpad-drum-solo list
./trackpad-drum-solo voices
./trackpad-drum-solo demo --preview
./trackpad-drum-solo play silver-bells --preview
./trackpad-drum-solo play carol-of-the-bells --render-wav renders/carol-of-the-bells.wav
```

### 3. Calibrate your trackpad glass (10 seconds, gentle `0.35` amp)

Set your MacBook bare on a hard wooden desk, keep your hands off it, and run:

```bash
./trackpad-drum-solo calibrate --out glass_profile.json
# Optional: target an external Magic Trackpad 2+ or adjust sweep amplitude
./trackpad-drum-solo calibrate --out glass_profile.json --external --amp 0.35
```

### 4. Perform live (speakers muted!)

`play` accepts either a **short preset slug** (from `./trackpad-drum-solo list`) or any path to a `<score.json>` file; `demo` is a shortcut for `carol-of-the-bells`. Mute system volume, lift your hands off the trackpad, and play:

```bash
# Quick short-slug runs on an external Magic Trackpad 2+ (drop --external for built-in MBP trackpad)
./trackpad-drum-solo play carol-of-the-bells --external
./trackpad-drum-solo play jingle-bells --external
./trackpad-drum-solo play we-wish-you-a-merry-christmas --external
./trackpad-drum-solo play silver-bells --external
./trackpad-drum-solo play blue-man-glass --external

# Default demo (carol-of-the-bells) using your calibrated glass profile
./trackpad-drum-solo demo --glass glass_profile.json --require-muted

# Full single-take recording mode (5s camera slate + sync clap + muted gate)
./trackpad-drum-solo play carol-of-the-bells \
  --external \
  --max-amp 0.75 \
  --slate 5 \
  --sync-clap \
  --require-muted
```

**All `play <slug|score.json>` / `demo` flags:**

| Flag | Default | Purpose |
|---|---|---|
| `--glass <path>` | `presets/default_glass_profile.json` | Load your calibrated `glass_profile.json` to retune `pvc_1..pvc_6` toward resonant peaks |
| `--preview` | off | Play the CoreAudio speaker/headphone acoustic twin (zero haptic actuation) |
| `--render-wav <out.wav>` | off | Render offline 44.1 kHz 16-bit mono WAV (zero haptic actuation) |
| `--external` | off | Target an external Magic Trackpad 2+ instead of the built-in trackpad (auto-switches HID pacing to adaptive `16 ms`+ for USB-C & Bluetooth) |
| `--slice-ms <float>` | `4.0` built-in / `16.0` external | Override base HID slice floor (`4.0–40.0` ms); live playback adapts dynamically via `1.20×` EWMA HID latency and reports `hid latency` in the run summary |
| `--max-amp <float>` | `0.75` | Master amplitude ceiling (hard-clamped `<= 0.85`) |
| `--slate <seconds>` | `0` | Countdown timer before start (e.g. `--slate 5` to step back for camera) |
| `--sync-clap` | off | Crisp single rimshot + TUI flash at `t=0` post-slate for `ffmpeg` A/V alignment |
| `--no-voice` | off | Skip the 2-second deadpan trackpad-voice cold open |
| `--no-tui` | off | Plain stdout logs instead of the 24-bit ANSI drum-kit + PVC-pipe TUI |
| `--require-muted` | off | Refuse to start live haptic mode unless CoreAudio reports system speakers muted |

### 5. Python validator, WAV twin & tests (works on Linux or macOS)

```bash
python3 tools/verify_score.py presets/carol-of-the-bells.json --glass presets/default_glass_profile.json
python3 tools/render_wav.py presets/carol-of-the-bells.json --out renders/carol-of-the-bells.wav --telemetry renders/telemetry.json
python3 tools/build_web_demo.py --check
python3 -m unittest discover -s tests -v
```

---

## Driving it with Antigravity (`agy`)

Want Gemini to compose a new solo tuned to your glass, verify the thermal budget, listen to the WAV twin, and iterate on its own groove? Run the wrapper script:

```bash
# Default Blue Man Group PVC + linear funk prompt (2 critique rounds)
./examples/run-via-agy.sh

# Custom musical brief
./examples/run-via-agy.sh "45-second Daft Punk meets Blue Man Group breakdown with dramatic 2-bar silence before the pipe climax"

# Test the entire pipeline end-to-end without live API calls
python3 tools/agy_director.py --dry-run
```

Under the hood, `examples/run-via-agy.sh` checks for `glass_profile.json` (falling back to `presets/default_glass_profile.json`), invokes `tools/agy_director.py`, and drives **Gemini 4 Neon** via `agy -p` — using `gemini-4-neon-high` (`HIGH` thinking) with `prompts/drum_director.md` for composition and `gemini-4-neon-medium` (`MEDIUM` thinking) with `prompts/audio_critic.md` for fast multimodal WAV critique — looping until the validator and audio critic both pass, then printing the exact `./trackpad-drum-solo play ...` command to preview or perform live.

> **Headless `agy` note:** Ensure `agy` is installed (`~/.local/bin/agy` or on `PATH`) and configured to read your workspace directory before headless `-p` runs. Never pipe files over stdin — `agy_director.py` passes absolute paths directly.

---

## Recording your own take

Full desk setup, mic placement, single-take camera framing, and `scripts/mux_recording.sh` commands (producing 16:9 landscape MP4, 9:16 vertical Shorts/LinkedIn cut, and README GIF) live in **[`RECORDING.md`](RECORDING.md)**.

---

## Stands on other people's shoulders

- **[`os6/nospeaker`](https://github.com/os6/nospeaker)** by **Cody Collier** (MIT) — cracked open `MultitouchSupport.framework`'s multi-tone `MTActuationCreateFromDictionary` / `MTActuationActuate` path, CoreAudio mute check, formant speech synthesis, and the glass-acoustics / Issue #15 safety findings that made this whole project possible.
- **Sanyam Verma** — whose [LinkedIn demo of `nospeaker`](https://in.linkedin.com/in/sanyam-verma) triggered the *"trackpad drum solo up next on my mbp!"* dare in the first place.
- **[`reachy-beat-robots`](https://huggingface.co/spaces/n0012/reachy-beat-robots)** & **[Pollen Robotics](https://github.com/pollen-robotics/reachy_mini)** — where the *"DSP measures, Gemini interprets"* pattern, `drum_feel` / `energy` / `hook_bars` structure, and hardware-safety-first mindset were battle-tested first.

---

## License

MIT — see [`LICENSE`](LICENSE). Portions derived from `os6/nospeaker` (MIT, Cody Collier).

*Views are my own and do not represent any employer.*
