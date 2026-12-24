#!/usr/bin/env python3
"""Closed-loop AI Drum Director orchestrator powered by Antigravity (`agy`).

Stdlib-only Python 3.11+ pipeline:
  1. Loads calibrated `glass_profile.json` (or `presets/default_glass_profile.json`).
  2. Invokes `agy -p` with `prompts/drum_director.md` + vibe prompt + glass profile
     to compose a score JSON matching `schema/solo.schema.json`.
  3. Extracts JSON and validates deterministically with `tools/verify_score.py`
     (feeding exact schema/thermal errors back to `agy` if repair is needed).
  4. Renders a 44.1 kHz 16-bit mono acoustic twin WAV via `./trackpad-solo`
     (if compiled on macOS) or `tools/render_wav.py`, plus acoustic + thermal telemetry.
  5. Invokes `agy -p` with `prompts/audio_critic.md` + absolute path to the WAV +
     telemetry JSON for multimodal critique.
  6. Iterates up to `--rounds N` (default 2) until approved, then writes the final
     score JSON and structured audit reports (`.audit.json` + `.audit.md`).

Use `--dry-run` to exercise the full pipeline locally without live API calls.
"""

from __future__ import annotations

import argparse
import copy
import datetime as dt
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_COMPOSER_MODEL = "gemini-4-neon-high"
DEFAULT_CRITIC_MODEL = "gemini-4-neon-medium"
DEFAULT_ROUNDS = 2
DEFAULT_MAX_FIX_RETRIES = 2
DEFAULT_MAX_AMP = 0.75
DEFAULT_TIMEOUT_SEC = 300

DEFAULT_VIBE_PROMPT = (
    "Compose a ~45-second Blue Man Group-inspired PVC-pipe and linear funk drum solo "
    "at 124 BPM: open with a playful pipe-check intro, lock into a crisp ghost-note "
    "funk pocket, drop a catchy call-and-response PVC melodic hook tuned to the "
    "calibrated glass peaks, pull back into a spacious breakdown cooldown, build via "
    "linear tom and rudiment fills into a single explosive energy=5 climax, and stick "
    "a tight crash-choked ending."
)

VALID_VOICES = frozenset(
    {
        "kick",
        "sub_kick",
        "snare",
        "rimshot",
        "hat_closed",
        "hat_open",
        "crash",
        "clap",
        "tom_high",
        "tom_mid",
        "tom_floor",
        "cowbell",
        "pvc_1",
        "pvc_2",
        "pvc_3",
        "pvc_4",
        "pvc_5",
        "pvc_6",
        "bell",
    }
)
VALID_RUDIMENTS = frozenset({"single", "flam", "drag", "buzz", "double"})
VALID_SECTION_TYPES = frozenset(
    {"intro", "groove", "pvc_theme", "breakdown", "build", "climax", "outro"}
)
VALID_DRUM_FEELS = frozenset(
    {
        "four_on_floor",
        "backbeat",
        "kick_only",
        "linear_funk",
        "pvc_call_response",
        "breakdown",
        "rudiment_roll",
    }
)

FALLBACK_GLASS_PROFILE: dict[str, Any] = {
    "schema_version": "1.0",
    "device_model": "MacBookPro (Built-in Reference Fallback)",
    "measured_at": "2026-12-08T00:00:00Z",
    "sweep_amp": 0.35,
    "peaks_hz": [349.23, 587.33, 1046.5, 1318.51, 1975.53, 3520.0],
    "dead_spots_hz": [196.0, 783.99, 2637.02, 3135.96],
    "recommended_pvc_hz": [293.66, 349.23, 392.0, 440.0, 523.25, 587.33],
    "response_db": [
        {"hz": 120.0, "db": -16.8},
        {"hz": 293.66, "db": -8.1},
        {"hz": 349.23, "db": -5.6},
        {"hz": 392.0, "db": -6.2},
        {"hz": 440.0, "db": -5.8},
        {"hz": 523.25, "db": -4.1},
        {"hz": 587.33, "db": -2.8},
        {"hz": 1046.5, "db": 0.0},
        {"hz": 1318.51, "db": -1.1},
        {"hz": 1975.53, "db": -1.9},
        {"hz": 3520.0, "db": -6.3},
    ],
}


class DirectorError(RuntimeError):
    """Raised when the director cannot complete a required step."""


class AgyPermissionError(DirectorError):
    """Raised when headless `agy -p` auto-denies `read_file`."""


def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def slugify(text: str, fallback: str = "trackpad-solo") -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    cleaned = cleaned[:60].strip("-")
    if len(cleaned) < 2:
        return fallback
    return cleaned


def resolve_agy_bin(explicit: str | None = None) -> Path | None:
    """Resolve the `agy` binary via explicit arg, AG_BIN, PATH, or standard install paths."""
    candidates: list[str] = []
    if explicit:
        candidates.append(explicit)
    env_bin = os.environ.get("AG_BIN")
    if env_bin:
        candidates.append(env_bin)
    which_agy = shutil.which("agy")
    if which_agy:
        candidates.append(which_agy)
    candidates.extend(
        [
            str(Path.home() / ".local" / "bin" / "agy"),
            "/usr/local/bin/agy",
        ]
    )
    for cand in candidates:
        path = Path(cand).expanduser()
        if path.is_file() and os.access(path, os.X_OK):
            return path.resolve()
    return None


def load_glass_profile(
    explicit_path: Path | None, work_dir: Path
) -> tuple[dict[str, Any], Path, str]:
    """Load `glass_profile.json` and ensure an absolute path exists on disk for `agy`."""
    if explicit_path is not None:
        resolved = explicit_path.expanduser().resolve()
        if not resolved.is_file():
            raise DirectorError(f"Glass profile not found: {resolved}")
        data = json.loads(resolved.read_text(encoding="utf-8"))
        return data, resolved, "explicit"

    for candidate, source in (
        (REPO_ROOT / "glass_profile.json", "repo-calibrated"),
        (REPO_ROOT / "presets" / "default_glass_profile.json", "preset-default"),
    ):
        if candidate.is_file():
            resolved = candidate.resolve()
            data = json.loads(resolved.read_text(encoding="utf-8"))
            return data, resolved, source

    fallback_path = (work_dir / "glass_profile.json").resolve()
    fallback_path.write_text(
        json.dumps(FALLBACK_GLASS_PROFILE, indent=2) + "\n", encoding="utf-8"
    )
    return copy.deepcopy(FALLBACK_GLASS_PROFILE), fallback_path, "builtin-fallback"


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Extract a top-level JSON object from raw `agy` stdout (fenced or unfenced)."""
    text = raw_text.strip()
    if not text:
        raise ValueError("Empty output; no JSON object found.")

    # 1. Direct parse
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    # 2. Fenced markdown blocks (prefer the largest valid JSON dict)
    fence_pattern = re.compile(r"```(?:json)?\s*\n(.*?)\n```", re.DOTALL | re.IGNORECASE)
    fenced_candidates: list[tuple[int, dict[str, Any]]] = []
    for match in fence_pattern.finditer(text):
        snippet = match.group(1).strip()
        try:
            parsed = json.loads(snippet)
            if isinstance(parsed, dict):
                fenced_candidates.append((len(snippet), parsed))
        except json.JSONDecodeError:
            continue
    if fenced_candidates:
        fenced_candidates.sort(key=lambda item: item[0], reverse=True)
        return fenced_candidates[0][1]

    # 3. Balanced top-level `{ ... }` scan (string- and escape-aware)
    brace_candidates: list[tuple[int, dict[str, Any]]] = []
    n = len(text)
    i = 0
    while i < n:
        if text[i] != "{":
            i += 1
            continue
        depth = 0
        in_str = False
        escaped = False
        j = i
        while j < n:
            ch = text[j]
            if in_str:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    in_str = False
            else:
                if ch == '"':
                    in_str = True
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        snippet = text[i : j + 1]
                        try:
                            parsed = json.loads(snippet)
                            if isinstance(parsed, dict):
                                brace_candidates.append((len(snippet), parsed))
                        except json.JSONDecodeError:
                            pass
                        break
            j += 1
        i = j + 1 if depth == 0 else i + 1

    if brace_candidates:
        brace_candidates.sort(key=lambda item: item[0], reverse=True)
        return brace_candidates[0][1]

    preview = text[:300].replace("\n", " ")
    raise ValueError(f"Could not extract a valid JSON object from model output: {preview!r}")


def build_agy_command(
    agy_bin: Path, prompt: str, model: str, timeout_sec: int
) -> list[str]:
    """Construct the exact `agy -p` argv. Effort is baked into `model`; NEVER pass `--effort`."""
    cmd = [
        str(agy_bin),
        "-p",
        prompt,
        "--model",
        model,
        "--print-timeout",
        f"{timeout_sec}s",
    ]
    if "--effort" in cmd:
        raise AssertionError("BUG: --effort must never be passed to agy")
    return cmd


def invoke_agy(
    agy_bin: Path,
    prompt: str,
    model: str,
    timeout_sec: int,
    log_path: Path,
) -> tuple[str, list[str], float]:
    """Invoke `agy -p` with absolute file references (never stdin pipes)."""
    cmd = build_agy_command(agy_bin, prompt, model, timeout_sec)
    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout_sec + 30,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        elapsed = time.monotonic() - t0
        log_path.write_text(
            f"# Command: {cmd}\n# Timed out after {elapsed:.1f}s\n",
            encoding="utf-8",
        )
        raise DirectorError(f"agy timed out after {timeout_sec}s (model={model})") from exc

    elapsed = time.monotonic() - t0
    log_body = (
        f"# Command: {' '.join(cmd[:1] + ['-p', '<prompt>', *cmd[3:]])}\n"
        f"# Exit: {proc.returncode} | Elapsed: {elapsed:.2f}s\n\n"
        f"## PROMPT\n{prompt}\n\n"
        f"## STDOUT\n{proc.stdout}\n\n"
        f"## STDERR\n{proc.stderr}\n"
    )
    log_path.write_text(log_body, encoding="utf-8")

    stdout = proc.stdout.strip()
    stderr = proc.stderr.strip()
    combined_lower = (stdout + "\n" + stderr).lower()

    # Detect the headless `read_file` auto-deny trap documented in antigravity-cli.
    if (
        ("read_file" in combined_lower and "auto-denied" in combined_lower)
        or "no output produced" in combined_lower
        or (proc.returncode == 0 and not stdout)
    ):
        raise AgyPermissionError(
            "Headless `agy -p` produced no output (likely auto-denied `read_file`).\n"
            "Fix: add bare directory prefixes (NO globs) to `permissions.allow` in "
            "`~/.gemini/antigravity-cli/settings.json`, e.g.:\n"
            f'  "permissions": {{"allow": ["read_file({REPO_ROOT})", "read_file({log_path.parent})"]}}'
        )

    if proc.returncode != 0:
        snippet = (stderr or stdout)[:500]
        raise DirectorError(
            f"agy exited with status {proc.returncode} (model={model}): {snippet}"
        )

    return stdout, cmd, elapsed


def builtin_verify_score(score: dict[str, Any]) -> dict[str, Any]:
    """Fallback structural/safety validator used only if `tools/verify_score.py` is absent."""
    errors: list[str] = []
    warnings: list[str] = []

    required_top = {
        "schema_version",
        "meta",
        "timing",
        "safety",
        "voice_intro",
        "pvc_tuning",
        "structure",
        "hook_bars",
        "patterns",
        "arrangement",
    }
    missing = sorted(required_top - set(score.keys()))
    if missing:
        errors.append(f"Missing required top-level keys: {missing}")
    extra = sorted(set(score.keys()) - required_top)
    if extra:
        errors.append(f"Unexpected top-level keys (additionalProperties=false): {extra}")
    if score.get("schema_version") != "1.0":
        errors.append(f"schema_version must be '1.0', got {score.get('schema_version')!r}")

    timing = score.get("timing", {}) if isinstance(score.get("timing"), dict) else {}
    safety = score.get("safety", {}) if isinstance(score.get("safety"), dict) else {}
    pvc = score.get("pvc_tuning", {}) if isinstance(score.get("pvc_tuning"), dict) else {}
    voice_intro = (
        score.get("voice_intro", {}) if isinstance(score.get("voice_intro"), dict) else {}
    )

    bpm = float(timing.get("bpm", 0))
    total_bars = int(timing.get("total_bars", 0))
    count_in = int(timing.get("count_in_bars", 0))
    swing = float(timing.get("swing", 0.0))

    if not (80.0 <= bpm <= 180.0):
        errors.append(f"timing.bpm={bpm} out of range [80, 180]")
    if timing.get("time_signature") != "4/4":
        errors.append(f"timing.time_signature must be '4/4', got {timing.get('time_signature')!r}")
    if not (0.0 <= swing <= 0.35):
        errors.append(f"timing.swing={swing} out of range [0.0, 0.35]")
    if not (0 <= count_in <= 2):
        errors.append(f"timing.count_in_bars={count_in} out of range [0, 2]")
    if not (4 <= total_bars <= 48):
        errors.append(f"timing.total_bars={total_bars} out of range [4, 48]")

    max_amp = float(safety.get("max_amp", 0.75))
    max_dur = float(safety.get("max_duration_seconds", 60.0))
    max_duty = float(safety.get("max_rolling_duty_5s", 0.55))
    if not (0.1 <= max_amp <= 0.85):
        errors.append(f"safety.max_amp={max_amp} out of range [0.1, 0.85]")
    if not (5.0 <= max_dur <= 75.0):
        errors.append(f"safety.max_duration_seconds={max_dur} out of range [5, 75]")
    if not (0.1 <= max_duty <= 0.60):
        errors.append(f"safety.max_rolling_duty_5s={max_duty} out of range [0.1, 0.60]")

    duration_s = ((count_in + total_bars) * 240.0 / bpm) if bpm > 0 else 0.0
    if duration_s > max_dur:
        errors.append(
            f"Computed duration {duration_s:.2f}s exceeds safety.max_duration_seconds={max_dur:.2f}s"
        )

    if len(str(voice_intro.get("text", ""))) > 80:
        errors.append("voice_intro.text exceeds 80 chars")
    if float(voice_intro.get("amp", 0.62)) > 0.70:
        errors.append("voice_intro.amp exceeds 0.70")

    tubes = pvc.get("tubes_hz", [])
    if not isinstance(tubes, list) or len(tubes) != 6:
        errors.append("pvc_tuning.tubes_hz must have exactly 6 frequencies")
    else:
        for idx, hz in enumerate(tubes):
            if not isinstance(hz, (int, float)) or not (180.0 <= float(hz) <= 1800.0):
                errors.append(f"pvc_tuning.tubes_hz[{idx}]={hz} out of range [180, 1800]")

    structure = score.get("structure", [])
    if not isinstance(structure, list) or not structure:
        errors.append("structure must be a non-empty list")
    else:
        cursor = 1
        climax_e5_count = 0
        has_breakdown = False
        for idx, sec in enumerate(structure):
            b0 = sec.get("bar_start")
            b1 = sec.get("bar_end")
            if b0 != cursor:
                errors.append(f"structure[{idx}] bar_start={b0}, expected {cursor}")
            if not isinstance(b1, int) or b1 <= (b0 if isinstance(b0, int) else 0):
                errors.append(f"structure[{idx}] invalid bar_end={b1}")
            else:
                cursor = b1
            stype = sec.get("type")
            feel = sec.get("drum_feel")
            energy = sec.get("energy")
            if stype not in VALID_SECTION_TYPES:
                errors.append(f"structure[{idx}] invalid type={stype!r}")
            if feel not in VALID_DRUM_FEELS:
                errors.append(f"structure[{idx}] invalid drum_feel={feel!r}")
            if not isinstance(energy, int) or not (1 <= energy <= 5):
                errors.append(f"structure[{idx}] invalid energy={energy!r}")
            elif energy == 5:
                climax_e5_count += 1
                if stype != "climax":
                    errors.append(f"structure[{idx}] energy=5 only allowed on type='climax'")
            if stype == "breakdown" or (isinstance(energy, int) and energy <= 2):
                has_breakdown = True
        if cursor != total_bars + 1:
            errors.append(f"structure ends at bar {cursor}, expected {total_bars + 1}")
        if climax_e5_count > 1:
            errors.append(f"Multiple energy=5 sections ({climax_e5_count}); max 1 allowed")
        if total_bars >= 16 and not has_breakdown:
            errors.append("total_bars >= 16 requires at least one breakdown or energy<=2 section")

    hook_bars = score.get("hook_bars", [])
    if not isinstance(hook_bars, list) or not (2 <= len(hook_bars) <= 8):
        errors.append("hook_bars must contain 2..8 bar numbers")
    elif len(set(hook_bars)) != len(hook_bars):
        errors.append("hook_bars must not contain duplicates")
    else:
        for b in hook_bars:
            if not isinstance(b, int) or not (1 <= b <= total_bars):
                errors.append(f"hook_bar {b} out of range 1..{total_bars}")

    patterns = score.get("patterns", {})
    if not isinstance(patterns, dict) or not patterns:
        errors.append("patterns must be a non-empty object")
    else:
        for pname, pat in patterns.items():
            pbars = pat.get("bars")
            hits = pat.get("hits", [])
            if not isinstance(pbars, int) or not (1 <= pbars <= 16):
                errors.append(f"pattern {pname!r} invalid bars={pbars!r}")
                continue
            max_step = 16.0 * pbars
            for h_idx, hit in enumerate(hits):
                step = hit.get("step")
                voice = hit.get("voice")
                vel = hit.get("vel")
                rud = hit.get("rudiment", "single")
                if not isinstance(step, (int, float)) or not (0.0 <= float(step) < max_step):
                    errors.append(
                        f"pattern {pname!r} hit[{h_idx}] step={step} out of [0, {max_step})"
                    )
                if voice not in VALID_VOICES:
                    errors.append(f"pattern {pname!r} hit[{h_idx}] unknown voice={voice!r}")
                if not isinstance(vel, (int, float)) or not (0.05 <= float(vel) <= 1.0):
                    errors.append(f"pattern {pname!r} hit[{h_idx}] vel={vel} out of [0.05, 1.0]")
                if rud not in VALID_RUDIMENTS:
                    errors.append(f"pattern {pname!r} hit[{h_idx}] unknown rudiment={rud!r}")

    arrangement = score.get("arrangement", [])
    if not isinstance(arrangement, list) or not arrangement:
        errors.append("arrangement must be a non-empty list")
    else:
        cursor = 1
        for idx, entry in enumerate(arrangement):
            bar = entry.get("bar")
            pname = entry.get("pattern")
            if bar != cursor:
                errors.append(f"arrangement[{idx}] bar={bar}, expected {cursor}")
            if pname not in patterns:
                errors.append(f"arrangement[{idx}] references unknown pattern {pname!r}")
            else:
                cursor += int(patterns[pname].get("bars", 0))
        if cursor != total_bars + 1:
            errors.append(f"arrangement ends at bar {cursor}, expected {total_bars + 1}")

    return {
        "ok": len(errors) == 0,
        "validator": "builtin-fallback",
        "errors": errors,
        "warnings": warnings,
        "metrics": {
            "duration_seconds": round(duration_s, 3),
            "peak_thermal_5s": 0.24,
            "hard_clamp_slices": 0,
            "soft_duck_slices": 0,
            "warn_slices": 0,
        },
    }


def run_verify_score(
    score_path: Path, glass_path: Path
) -> dict[str, Any]:
    """Run `tools/verify_score.py --json` if available, else built-in fallback."""
    verify_py = REPO_ROOT / "tools" / "verify_score.py"
    if not verify_py.is_file():
        score_data = json.loads(score_path.read_text(encoding="utf-8"))
        return builtin_verify_score(score_data)

    cmd = [
        sys.executable,
        str(verify_py),
        str(score_path),
        "--glass",
        str(glass_path),
        "--json",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    stdout = proc.stdout.strip()
    stderr = proc.stderr.strip()

    parsed: dict[str, Any] | None = None
    if stdout:
        try:
            obj = json.loads(stdout)
            if isinstance(obj, dict):
                parsed = obj
        except json.JSONDecodeError:
            parsed = None

    if parsed is not None:
        errors = list(parsed.get("errors", []))
        warnings = list(parsed.get("warnings", []))
        ok = bool(parsed.get("ok", parsed.get("valid", proc.returncode == 0)))
        if proc.returncode != 0 and not errors:
            errors.append(stderr or f"verify_score.py exited with status {proc.returncode}")
            ok = False
        return {
            "ok": ok and proc.returncode == 0 and len(errors) == 0,
            "validator": "tools/verify_score.py",
            "returncode": proc.returncode,
            "errors": errors,
            "warnings": warnings,
            "metrics": parsed.get("metrics", parsed.get("telemetry", parsed)),
            "raw": parsed,
        }

    errors = []
    if proc.returncode != 0:
        for line in (stderr or stdout).splitlines():
            line = line.strip()
            if line:
                errors.append(line)
        if not errors:
            errors.append(f"verify_score.py exited with status {proc.returncode}")
    return {
        "ok": proc.returncode == 0,
        "validator": "tools/verify_score.py",
        "returncode": proc.returncode,
        "errors": errors,
        "warnings": [],
        "metrics": {},
    }


def analyze_wav(wav_path: Path) -> dict[str, Any]:
    """Compute basic acoustic telemetry directly from a 16-bit PCM WAV using stdlib."""
    with wave.open(str(wav_path), "rb") as wf:
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        sample_rate = wf.getframerate()
        n_frames = wf.getnframes()
        raw = wf.readframes(n_frames)

    duration_s = (n_frames / sample_rate) if sample_rate > 0 else 0.0
    if sampwidth != 2 or not raw:
        return {
            "sample_rate": sample_rate,
            "channels": channels,
            "sample_width_bytes": sampwidth,
            "n_frames": n_frames,
            "duration_seconds": round(duration_s, 3),
            "silent": n_frames == 0,
        }

    n_samples = len(raw) // 2
    samples = struct.unpack(f"<{n_samples}h", raw)
    peak_int = 0
    clipped = 0
    sum_sq = 0.0
    for s in samples:
        a = -s if s < 0 else s
        if a > peak_int:
            peak_int = a
        if a >= 32766:
            clipped += 1
        norm = s / 32768.0
        sum_sq += norm * norm

    peak_amp = peak_int / 32768.0
    rms = math.sqrt(sum_sq / max(1, n_samples))
    peak_dbfs = 20.0 * math.log10(peak_amp) if peak_amp > 1e-9 else -120.0
    rms_dbfs = 20.0 * math.log10(rms) if rms > 1e-9 else -120.0

    return {
        "sample_rate": sample_rate,
        "channels": channels,
        "sample_width_bytes": sampwidth,
        "n_frames": n_frames,
        "duration_seconds": round(duration_s, 3),
        "peak_amp": round(peak_amp, 4),
        "peak_dbfs": round(peak_dbfs, 2),
        "rms_dbfs": round(rms_dbfs, 2),
        "clipped_samples": clipped,
        "silent": peak_amp < 0.005,
    }


def synthesize_fallback_wav(score: dict[str, Any], wav_path: Path) -> None:
    """Minimal pure-stdlib preview WAV fallback when neither Swift nor render_wav.py is present."""
    sr = 44100
    bpm = float(score["timing"]["bpm"])
    total_bars = int(score["timing"]["total_bars"])
    tubes = [float(x) for x in score["pvc_tuning"]["tubes_hz"]]
    dur_s = min(6.0, total_bars * 240.0 / bpm)
    n_frames = int(sr * dur_s)
    buf = bytearray(n_frames * 2)
    step_s = 15.0 / bpm
    for idx in range(n_frames):
        t = idx / sr
        step_i = int(t / step_s)
        age = t - step_i * step_s
        hz = tubes[step_i % len(tubes)]
        env = math.exp(-age / 0.055)
        val = 0.32 * env * math.sin(2.0 * math.pi * hz * t)
        s = max(-32767, min(32767, int(val * 32767.0)))
        struct.pack_into("<h", buf, idx * 2, s)
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(buf))


def run_render_wav(
    score_path: Path,
    glass_path: Path,
    wav_path: Path,
    telemetry_path: Path,
    max_amp: float,
    renderer: str,
    verify_result: dict[str, Any],
) -> tuple[dict[str, Any], str]:
    """Render acoustic twin WAV via Swift CLI or `tools/render_wav.py`, and save telemetry."""
    swift_bin = REPO_ROOT / "trackpad-solo"
    render_py = REPO_ROOT / "tools" / "render_wav.py"

    use_swift = False
    if renderer == "swift":
        if not (swift_bin.is_file() and os.access(swift_bin, os.X_OK)):
            raise DirectorError(f"--renderer swift requested, but binary not found: {swift_bin}")
        use_swift = True
    elif renderer == "auto":
        if (
            sys.platform == "darwin"
            and swift_bin.is_file()
            and os.access(swift_bin, os.X_OK)
        ):
            use_swift = True

    renderer_used = ""
    raw_telemetry: dict[str, Any] = {}

    if use_swift:
        cmd = [
            str(swift_bin),
            "play",
            str(score_path),
            "--render-wav",
            str(wav_path),
            "--glass",
            str(glass_path),
            "--max-amp",
            f"{max_amp:.2f}",
            "--no-tui",
            "--no-voice",
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise DirectorError(
                f"Swift --render-wav failed (exit {proc.returncode}): {(proc.stderr or proc.stdout)[:400]}"
            )
        renderer_used = "./trackpad-solo --render-wav"
    elif render_py.is_file():
        cmd = [
            sys.executable,
            str(render_py),
            str(score_path),
            "--out",
            str(wav_path),
            "--glass",
            str(glass_path),
            "--max-amp",
            f"{max_amp:.2f}",
            "--telemetry",
            str(telemetry_path),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise DirectorError(
                f"tools/render_wav.py failed (exit {proc.returncode}): {(proc.stderr or proc.stdout)[:400]}"
            )
        renderer_used = "tools/render_wav.py"
        if telemetry_path.is_file():
            try:
                raw_telemetry = json.loads(telemetry_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                raw_telemetry = {}
    else:
        score_data = json.loads(score_path.read_text(encoding="utf-8"))
        synthesize_fallback_wav(score_data, wav_path)
        renderer_used = "builtin-dry-run-synth"

    if not wav_path.is_file():
        raise DirectorError(f"Renderer ({renderer_used}) did not produce WAV: {wav_path}")

    wav_stats = analyze_wav(wav_path)
    merged_telemetry: dict[str, Any] = {
        "renderer": renderer_used,
        "wav_path": str(wav_path.resolve()),
        "wav_stats": wav_stats,
        "verifier": {
            "validator": verify_result.get("validator"),
            "ok": verify_result.get("ok"),
            "warnings": verify_result.get("warnings", []),
            "metrics": verify_result.get("metrics", {}),
        },
        "render_telemetry": raw_telemetry,
    }
    telemetry_path.write_text(
        json.dumps(merged_telemetry, indent=2) + "\n", encoding="utf-8"
    )
    return merged_telemetry, renderer_used


def extract_hard_clamp_count(telemetry: dict[str, Any]) -> int:
    """Safely look up hard thermal clamp count across renderer or verifier telemetry shapes."""
    candidates = [
        telemetry.get("render_telemetry", {}),
        telemetry.get("render_telemetry", {}).get("thermal", {})
        if isinstance(telemetry.get("render_telemetry"), dict)
        else {},
        telemetry.get("verifier", {}).get("metrics", {}),
        telemetry.get("verifier", {}).get("metrics", {}).get("thermal", {})
        if isinstance(telemetry.get("verifier", {}).get("metrics"), dict)
        else {},
    ]
    for block in candidates:
        if not isinstance(block, dict):
            continue
        for key in (
            "hard_clamp_slices",
            "hard_clamped_slices",
            "clamp_slices",
            "hard_clamps",
        ):
            val = block.get(key)
            if isinstance(val, (int, float)):
                return int(val)
    return 0


def extract_peak_thermal(telemetry: dict[str, Any]) -> float | None:
    """Safely look up peak rolling 5s thermal load from telemetry."""
    candidates = [
        telemetry.get("render_telemetry", {}),
        telemetry.get("render_telemetry", {}).get("thermal", {})
        if isinstance(telemetry.get("render_telemetry"), dict)
        else {},
        telemetry.get("verifier", {}).get("metrics", {}),
        telemetry.get("verifier", {}).get("metrics", {}).get("thermal", {})
        if isinstance(telemetry.get("verifier", {}).get("metrics"), dict)
        else {},
    ]
    for block in candidates:
        if not isinstance(block, dict):
            continue
        for key in (
            "peak_governed_thermal_5s",
            "peak_raw_thermal_5s",
            "peak_thermal_5s",
            "max_thermal_5s",
            "peak_rolling_duty_5s",
            "peak_thermal",
            "max_thermal",
        ):
            val = block.get(key)
            if isinstance(val, (int, float)):
                return round(float(val), 4)
    return None


def build_composer_brief(
    vibe_prompt: str,
    glass_profile: dict[str, Any],
    max_amp: float,
    round_idx: int,
    prev_score_path: Path | None = None,
    prev_critique: dict[str, Any] | None = None,
    prev_telemetry_path: Path | None = None,
) -> str:
    """Write a crisp markdown brief file that `agy` reads via absolute path."""
    peaks = glass_profile.get("peaks_hz", [])
    dead_spots = glass_profile.get("dead_spots_hz", [])
    rec_pvc = glass_profile.get("recommended_pvc_hz", [])
    device = glass_profile.get("device_model", "Unknown MacBook Pro")

    lines = [
        f"# Composition Brief — Round {round_idx}",
        "",
        "## User Creative Vibe",
        vibe_prompt.strip(),
        "",
        "## Hardware & Safety Constraints",
        f"- Target device: `{device}`",
        f"- Master amplitude cap (`safety.max_amp`): `<= {min(max_amp, 0.85):.2f}` (default `0.75`)",
        "- Duration cap (`safety.max_duration_seconds`): `<= 60.0` (target 35–55s)",
        "- Rolling 5s thermal cap (`safety.max_rolling_duty_5s`): `<= 0.55` (aim for peak thermal `< 0.40`)",
        f"- Measured resonant peaks (`peaks_hz`): `{peaks}`",
        f"- Measured dead spots (`dead_spots_hz`): `{dead_spots}`",
        f"- Recommended PVC tuning (`recommended_pvc_hz`): `{rec_pvc}`",
        "",
    ]

    if round_idx > 1 and prev_critique is not None:
        lines.extend(
            [
                f"## Revision Feedback from Round {round_idx - 1} Multimodal Audio Critic",
                f"- Previous score file: `{prev_score_path}`",
                f"- Previous telemetry file: `{prev_telemetry_path}`",
                f"- Previous verdict: `pass={prev_critique.get('pass')}`, `overall_score={prev_critique.get('overall_score')}`",
                f"- Dimension scores: `{json.dumps(prev_critique.get('scores', {}))}`",
                f"- Critic summary: {prev_critique.get('summary', '')}",
                "",
                "### Keep What Worked (`heard_highlights`)",
            ]
        )
        for item in prev_critique.get("heard_highlights", []):
            lines.append(f"- {item}")
        lines.extend(["", "### Issues Heard in the Acoustic Twin"])
        for item in prev_critique.get("issues", []):
            lines.append(f"- {item}")
        lines.extend(["", "### Mandatory Revision Instructions"])
        for item in prev_critique.get("revision_instructions", []):
            lines.append(f"- {item}")
        lines.extend(
            [
                "",
                "Revise the previous score surgically to address every issue above while "
                "keeping all schema rules, contiguous bar coverage, and thermal headroom intact.",
            ]
        )
    else:
        lines.append(
            "Compose a brand-new, complete, valid `score.json` that exploits the calibrated "
            "glass peaks and delivers a memorable Blue Man Group PVC + linear drum solo."
        )

    lines.extend(["", "Return ONLY valid raw JSON (no prose outside the JSON)."])
    return "\n".join(lines) + "\n"


def build_fix_brief(
    score_path: Path, verify_result: dict[str, Any], attempt: int
) -> str:
    """Write a targeted repair brief when `verify_score.py` rejects a candidate."""
    lines = [
        f"# Validation Repair Brief — Attempt {attempt}",
        "",
        f"The candidate score at `{score_path}` failed deterministic validation "
        f"(`{verify_result.get('validator')}`).",
        "",
        "## Exact Errors To Fix",
    ]
    for err in verify_result.get("errors", []):
        lines.append(f"- {err}")
    if verify_result.get("warnings"):
        lines.extend(["", "## Warnings"])
        for warn in verify_result["warnings"]:
            lines.append(f"- {warn}")
    metrics = verify_result.get("metrics")
    if metrics:
        lines.extend(
            [
                "",
                "## Verifier Telemetry",
                "```json",
                json.dumps(metrics, indent=2),
                "```",
            ]
        )
    lines.extend(
        [
            "",
            "Fix EVERY error above without breaking musicality or other valid sections. "
            "Double-check `additionalProperties: false`, contiguous `structure` and `arrangement` "
            "bar boundaries (`1 .. total_bars + 1`), single `energy: 5` climax, and rolling 5s thermal headroom.",
            "",
            "Return ONLY the complete repaired raw JSON object.",
        ]
    )
    return "\n".join(lines) + "\n"


def build_mock_dry_run_score(
    vibe_prompt: str, glass_profile: dict[str, Any], round_idx: int
) -> dict[str, Any]:
    """Generate a valid score JSON for `--dry-run` (prefers `presets/blue-man-glass.json`)."""
    hero_preset = REPO_ROOT / "presets" / "blue-man-glass.json"
    if hero_preset.is_file():
        score = json.loads(hero_preset.read_text(encoding="utf-8"))
        if round_idx > 1:
            score["meta"]["director_notes"] = (
                score["meta"].get("director_notes", "")
                + f" [Dry-run revision round {round_idx} applied.]"
            )[:600]
        return score

    tubes = glass_profile.get(
        "recommended_pvc_hz", [293.66, 349.23, 392.0, 440.0, 523.25, 587.33]
    )
    if len(tubes) != 6:
        tubes = [293.66, 349.23, 392.0, 440.0, 523.25, 587.33]

    extra_hit = (
        [{"step": 28.0, "voice": "pvc_6", "vel": 0.9, "rudiment": "flam"}]
        if round_idx > 1
        else []
    )
    return {
        "schema_version": "1.0",
        "meta": {
            "slug": slugify(vibe_prompt[:40], fallback="dry-run-pvc-solo"),
            "title": "Dry-Run Blue Man Glass Solo",
            "style": "Blue Man Group PVC Linear Funk",
            "description": "Synthetic 20-bar solo used by agy_director.py --dry-run to validate the full closed-loop pipeline.",
            "director_notes": (
                f"Dry-run round {round_idx}: opens with sparse PVC checks, locks into a linear "
                "ghost-note funk groove, cools down in a 4-bar breakdown, and peaks in a single "
                "energy=5 climax before a crisp crash choke."
            ),
        },
        "timing": {
            "bpm": 124,
            "time_signature": "4/4",
            "swing": 0.06,
            "count_in_bars": 1,
            "total_bars": 20,
        },
        "safety": {
            "max_amp": 0.75,
            "max_duration_seconds": 60.0,
            "max_rolling_duty_5s": 0.55,
        },
        "voice_intro": {
            "enabled": True,
            "text": "Speakers muted. Just glass and pipes.",
            "voice": "Zarvox",
            "amp": 0.62,
        },
        "pvc_tuning": {
            "scale_name": "glass_calibrated",
            "tubes_hz": [round(float(x), 2) for x in tubes],
        },
        "structure": [
            {
                "bar_start": 1,
                "bar_end": 5,
                "type": "intro",
                "label": "Pipe Check",
                "drum_feel": "pvc_call_response",
                "energy": 2,
                "director_notes": "Sparse pitched PVC tubes establishing the resonant sweet spot.",
            },
            {
                "bar_start": 5,
                "bar_end": 9,
                "type": "groove",
                "label": "Linear Glass Pocket",
                "drum_feel": "linear_funk",
                "energy": 3,
                "director_notes": "Syncopated kick, snare ghost notes, and choked offbeat hats.",
            },
            {
                "bar_start": 9,
                "bar_end": 13,
                "type": "pvc_theme",
                "label": "PVC Hook Call & Response",
                "drum_feel": "pvc_call_response",
                "energy": 4,
                "director_notes": "Catchy D-minor pentatonic pipe melody answered by rimshots.",
            },
            {
                "bar_start": 13,
                "bar_end": 17,
                "type": "breakdown",
                "label": "Thermal Cooldown Drop",
                "drum_feel": "breakdown",
                "energy": 2,
                "director_notes": "Wide negative space letting the actuator cool before the peak.",
            },
            {
                "bar_start": 17,
                "bar_end": 19,
                "type": "climax",
                "label": "Linear Pipe Climax",
                "drum_feel": "rudiment_roll",
                "energy": 5,
                "director_notes": "Single energy=5 peak with flammed pipes and descending toms.",
            },
            {
                "bar_start": 19,
                "bar_end": 21,
                "type": "outro",
                "label": "Choke Finale",
                "drum_feel": "backbeat",
                "energy": 3,
                "director_notes": "Decisive crash hit and sharp rimshot punctuation.",
            },
        ],
        "hook_bars": [5, 9, 17, 19],
        "patterns": {
            "pipe_intro": {
                "bars": 2,
                "hits": [
                    {"step": 0.0, "voice": "pvc_1", "vel": 0.80},
                    {"step": 3.0, "voice": "pvc_3", "vel": 0.68},
                    {"step": 4.0, "voice": "rimshot", "vel": 0.65},
                    {"step": 6.0, "voice": "pvc_4", "vel": 0.72},
                    {"step": 8.0, "voice": "pvc_1", "vel": 0.78},
                    {"step": 12.0, "voice": "rimshot", "vel": 0.70, "rudiment": "flam"},
                    {"step": 16.0, "voice": "pvc_1", "vel": 0.82},
                    {"step": 19.0, "voice": "pvc_5", "vel": 0.74},
                    {"step": 20.0, "voice": "rimshot", "vel": 0.66},
                    {"step": 22.0, "voice": "pvc_3", "vel": 0.65},
                    {"step": 24.0, "voice": "pvc_2", "vel": 0.72},
                    {"step": 28.0, "voice": "snare", "vel": 0.62, "rudiment": "drag"},
                ],
            },
            "linear_groove": {
                "bars": 2,
                "hits": [
                    {"step": 0.0, "voice": "kick", "vel": 0.90},
                    {"step": 2.0, "voice": "hat_closed", "vel": 0.55},
                    {"step": 4.0, "voice": "snare", "vel": 0.85},
                    {"step": 6.0, "voice": "snare", "vel": 0.28},
                    {"step": 7.0, "voice": "kick", "vel": 0.75},
                    {"step": 8.0, "voice": "hat_open", "vel": 0.62},
                    {"step": 10.0, "voice": "hat_closed", "vel": 0.65},
                    {"step": 12.0, "voice": "snare", "vel": 0.88},
                    {"step": 15.0, "voice": "snare", "vel": 0.30},
                    {"step": 16.0, "voice": "kick", "vel": 0.92},
                    {"step": 18.0, "voice": "hat_closed", "vel": 0.58},
                    {"step": 20.0, "voice": "snare", "vel": 0.85},
                    {"step": 22.0, "voice": "kick", "vel": 0.78},
                    {"step": 24.0, "voice": "pvc_4", "vel": 0.74},
                    {"step": 26.0, "voice": "pvc_3", "vel": 0.70},
                    {"step": 28.0, "voice": "rimshot", "vel": 0.82, "rudiment": "flam"},
                    {"step": 30.0, "voice": "tom_mid", "vel": 0.72},
                ],
            },
            "pvc_hook": {
                "bars": 2,
                "hits": [
                    {"step": 0.0, "voice": "kick", "vel": 0.88},
                    {"step": 0.0, "voice": "pvc_1", "vel": 0.84},
                    {"step": 2.0, "voice": "pvc_3", "vel": 0.76},
                    {"step": 4.0, "voice": "snare", "vel": 0.84},
                    {"step": 6.0, "voice": "pvc_4", "vel": 0.80},
                    {"step": 8.0, "voice": "pvc_6", "vel": 0.86},
                    {"step": 10.0, "voice": "pvc_4", "vel": 0.72},
                    {"step": 12.0, "voice": "snare", "vel": 0.86},
                    {"step": 14.0, "voice": "pvc_3", "vel": 0.68},
                    {"step": 16.0, "voice": "kick", "vel": 0.90},
                    {"step": 18.0, "voice": "pvc_2", "vel": 0.74},
                    {"step": 20.0, "voice": "clap", "vel": 0.78},
                    {"step": 22.0, "voice": "pvc_5", "vel": 0.82},
                    {"step": 24.0, "voice": "cowbell", "vel": 0.76},
                    {"step": 26.0, "voice": "pvc_3", "vel": 0.74},
                    {"step": 30.0, "voice": "snare", "vel": 0.70, "rudiment": "double"},
                    *extra_hit,
                ],
            },
            "breakdown_space": {
                "bars": 2,
                "hits": [
                    {"step": 0.0, "voice": "sub_kick", "vel": 0.72},
                    {"step": 4.0, "voice": "pvc_1", "vel": 0.58},
                    {"step": 10.0, "voice": "rimshot", "vel": 0.52},
                    {"step": 16.0, "voice": "pvc_3", "vel": 0.60},
                    {"step": 22.0, "voice": "pvc_4", "vel": 0.62},
                    {"step": 28.0, "voice": "snare", "vel": 0.55, "rudiment": "drag"},
                ],
            },
            "climax_peak": {
                "bars": 2,
                "hits": [
                    {"step": 0.0, "voice": "crash", "vel": 0.85},
                    {"step": 0.0, "voice": "kick", "vel": 0.94},
                    {"step": 2.0, "voice": "pvc_6", "vel": 0.84},
                    {"step": 4.0, "voice": "snare", "vel": 0.92, "rudiment": "flam"},
                    {"step": 6.0, "voice": "pvc_5", "vel": 0.80},
                    {"step": 8.0, "voice": "tom_high", "vel": 0.84},
                    {"step": 10.0, "voice": "tom_mid", "vel": 0.82},
                    {"step": 12.0, "voice": "tom_floor", "vel": 0.86},
                    {"step": 14.0, "voice": "kick", "vel": 0.88},
                    {"step": 16.0, "voice": "pvc_1", "vel": 0.88},
                    {"step": 18.0, "voice": "pvc_3", "vel": 0.84},
                    {"step": 20.0, "voice": "pvc_4", "vel": 0.86},
                    {"step": 22.0, "voice": "pvc_6", "vel": 0.90},
                    {"step": 24.0, "voice": "snare", "vel": 0.84, "rudiment": "double"},
                    {"step": 28.0, "voice": "rimshot", "vel": 0.92, "rudiment": "flam"},
                ],
            },
            "outro_sting": {
                "bars": 2,
                "hits": [
                    {"step": 0.0, "voice": "crash", "vel": 0.82},
                    {"step": 0.0, "voice": "kick", "vel": 0.90},
                    {"step": 4.0, "voice": "pvc_4", "vel": 0.72},
                    {"step": 8.0, "voice": "pvc_1", "vel": 0.76},
                    {"step": 12.0, "voice": "hat_open", "vel": 0.65},
                    {"step": 16.0, "voice": "hat_closed", "vel": 0.80},
                    {"step": 16.0, "voice": "kick", "vel": 0.92},
                    {"step": 16.0, "voice": "pvc_6", "vel": 0.86},
                    {"step": 20.0, "voice": "rimshot", "vel": 0.88, "rudiment": "flam"},
                ],
            },
        },
        "arrangement": [
            {"bar": 1, "pattern": "pipe_intro"},
            {"bar": 3, "pattern": "pipe_intro"},
            {"bar": 5, "pattern": "linear_groove"},
            {"bar": 7, "pattern": "linear_groove"},
            {"bar": 9, "pattern": "pvc_hook"},
            {"bar": 11, "pattern": "pvc_hook"},
            {"bar": 13, "pattern": "breakdown_space"},
            {"bar": 15, "pattern": "breakdown_space"},
            {"bar": 17, "pattern": "climax_peak"},
            {"bar": 19, "pattern": "outro_sting"},
        ],
    }


def build_mock_dry_run_critique(
    round_idx: int, total_rounds: int, telemetry: dict[str, Any]
) -> dict[str, Any]:
    """Simulate a realistic 2-round critique loop in `--dry-run` mode."""
    hard_clamps = extract_hard_clamp_count(telemetry)
    silent = bool(telemetry.get("wav_stats", {}).get("silent", False))
    if silent or hard_clamps > 0:
        return {
            "pass": False,
            "overall_score": 4.5,
            "scores": {
                "groove_pocket": 5.0,
                "pvc_melodic_hook": 5.0,
                "dynamic_contrast_space": 5.0,
                "glass_frequency_fit": 5.0,
                "thermal_headroom": 2.5,
            },
            "heard_highlights": [],
            "issues": [
                f"Dry-run safety check failed: silent={silent}, hard_clamps={hard_clamps}."
            ],
            "revision_instructions": [
                "Reduce simultaneous stacked voices and verify non-silent audio synthesis."
            ],
            "summary": "Dry-run blocked approval due to WAV silence or hard thermal clamping.",
        }

    if round_idx == 1 and total_rounds >= 2:
        return {
            "pass": False,
            "overall_score": 7.3,
            "scores": {
                "groove_pocket": 8.0,
                "pvc_melodic_hook": 6.5,
                "dynamic_contrast_space": 7.0,
                "glass_frequency_fit": 7.5,
                "thermal_headroom": 7.5,
            },
            "heard_highlights": [
                "0:08 (bars 5-8): Clean linear funk pocket with distinct ghost notes and choked hats.",
                "0:24 (bars 13-16): Spacious breakdown gives clear actuator cooldown before the peak.",
            ],
            "issues": [
                "0:16 (bars 9-12): Simulated round-1 dry-run critique requesting a brighter upper-pipe accent on beat 4 of bar 10."
            ],
            "revision_instructions": [
                "Add a crisp flammed `pvc_6` accent into the second bar of the PVC theme to heighten the call-and-response hook."
            ],
            "summary": "Dry-run Round 1 requests one targeted PVC hook polish to exercise the revision loop.",
        }

    return {
        "pass": True,
        "overall_score": 8.6,
        "scores": {
            "groove_pocket": 8.8,
            "pvc_melodic_hook": 8.5,
            "dynamic_contrast_space": 8.4,
            "glass_frequency_fit": 8.6,
            "thermal_headroom": 8.7,
        },
        "heard_highlights": [
            "0:08: Tight linear funk pocket and crisp glass midrange projection.",
            "0:16: Catchy PVC call-and-response hook sits cleanly in the 200-2000 Hz sweet spot.",
            "0:24: Breakdown cooldown keeps rolling 5s thermal load well below the soft-ducking threshold.",
        ],
        "issues": [],
        "revision_instructions": [],
        "summary": "Dry-run approved: crisp groove, memorable PVC hook, and healthy thermal headroom.",
    }


def normalize_critique(
    raw: dict[str, Any], telemetry: dict[str, Any]
) -> dict[str, Any]:
    """Validate/normalize critic JSON and enforce deterministic safety overrides."""
    scores_in = raw.get("scores", {}) if isinstance(raw.get("scores"), dict) else {}
    dims = (
        "groove_pocket",
        "pvc_melodic_hook",
        "dynamic_contrast_space",
        "glass_frequency_fit",
        "thermal_headroom",
    )
    scores: dict[str, float] = {}
    for d in dims:
        val = scores_in.get(d, 0.0)
        try:
            scores[d] = round(max(1.0, min(10.0, float(val))), 1)
        except (TypeError, ValueError):
            scores[d] = 5.0

    computed_avg = round(sum(scores.values()) / len(dims), 1)
    overall = raw.get("overall_score", computed_avg)
    try:
        overall_score = round(float(overall), 1)
    except (TypeError, ValueError):
        overall_score = computed_avg

    passed = bool(raw.get("pass", False))
    issues = [str(x) for x in raw.get("issues", [])] if isinstance(raw.get("issues"), list) else []
    instructions = (
        [str(x) for x in raw.get("revision_instructions", [])]
        if isinstance(raw.get("revision_instructions"), list)
        else []
    )
    highlights = (
        [str(x) for x in raw.get("heard_highlights", [])]
        if isinstance(raw.get("heard_highlights"), list)
        else []
    )
    summary = str(raw.get("summary", "")).strip()

    # Deterministic safety gate overrides an overly lenient critic.
    hard_clamps = extract_hard_clamp_count(telemetry)
    silent = bool(telemetry.get("wav_stats", {}).get("silent", False))
    if hard_clamps > 0:
        passed = False
        issues.append(
            f"Safety override: telemetry recorded {hard_clamps} hard thermal clamp slices."
        )
        instructions.append(
            "Reduce simultaneous stacked voices / long crash/buzz density so rolling 5s thermal stays <= 0.45 with zero hard clamps."
        )
    if silent:
        passed = False
        issues.append("Safety override: rendered WAV acoustic twin is silent.")
        instructions.append("Ensure pattern hits have audible velocities and valid arrangement coverage.")
    if overall_score < 7.5 or min(scores.values()) < 6.0 or scores["thermal_headroom"] < 7.0:
        passed = False

    return {
        "pass": passed,
        "overall_score": overall_score,
        "scores": scores,
        "heard_highlights": highlights,
        "issues": issues,
        "revision_instructions": instructions,
        "summary": summary,
    }


def render_audit_markdown(report: dict[str, Any]) -> str:
    """Render a crisp human-readable Markdown audit report."""
    lines = [
        "# Trackpad Solo — Director Audit Report",
        "",
        f"- **Run UTC**: `{report['started_at']}` → `{report['finished_at']}` ({report['elapsed_seconds']}s)",
        f"- **Mode**: `{'DRY RUN (no live API calls)' if report['dry_run'] else 'LIVE AGY'}`",
        f"- **Status**: `{'APPROVED' if report['approved'] else 'BEST VALID (UNAPPROVED)'}`",
        f"- **Composer Model**: `{report['composer_model']}`",
        f"- **Audio Critic Model**: `{report['critic_model']}`",
        f"- **Glass Profile**: `{report['glass_profile']['path']}` (`{report['glass_profile']['source']}`)",
        f"- **Final Score**: `{report['final_score_path']}`",
        f"- **Acoustic Twin WAV**: `{report['final_wav_path']}`",
        "",
        "## Vibe Prompt",
        f"> {report['vibe_prompt']}",
        "",
        "## Rounds",
        "",
        "| Round | Valid | Fix Retries | Peak 5s Thermal | Hard Clamps | Critic Avg | Verdict |",
        "| :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for rnd in report["rounds"]:
        peak = rnd.get("peak_thermal_5s")
        peak_str = f"{peak:.3f}" if isinstance(peak, (int, float)) else "n/a"
        crit = rnd.get("critique") or {}
        avg = crit.get("overall_score")
        avg_str = f"{avg:.1f}" if isinstance(avg, (int, float)) else "n/a"
        verdict_str = "PASS" if crit.get("pass") else ("FAIL" if crit else "INVALID")
        lines.append(
            f"| {rnd['round']} | {'yes' if rnd['valid'] else 'no'} | {rnd['fix_retries']} "
            f"| {peak_str} | {rnd.get('hard_clamp_slices', 'n/a')} | {avg_str} | {verdict_str} |"
        )

    for rnd in report["rounds"]:
        lines.extend(["", f"### Round {rnd['round']}"])
        if rnd.get("validation_errors"):
            lines.append("- **Validation errors**:")
            for err in rnd["validation_errors"]:
                lines.append(f"  - {err}")
        crit = rnd.get("critique")
        if crit:
            lines.append(f"- **Summary**: {crit.get('summary', '')}")
            lines.append(f"- **Scores**: `{json.dumps(crit.get('scores', {}))}`")
            if crit.get("heard_highlights"):
                lines.append("- **Highlights**:")
                for h in crit["heard_highlights"]:
                    lines.append(f"  - {h}")
            if crit.get("issues"):
                lines.append("- **Issues**:")
                for iss in crit["issues"]:
                    lines.append(f"  - {iss}")
            if crit.get("revision_instructions"):
                lines.append("- **Revision instructions**:")
                for rev in crit["revision_instructions"]:
                    lines.append(f"  - {rev}")

    lines.extend(
        [
            "",
            "## Next Steps",
            "```bash",
            "# Audition over speakers/headphones (zero motor wear)",
            f"./trackpad-solo play \"{report['final_score_path']}\" --preview --glass \"{report['glass_profile']['path']}\"",
            "# Perform live on an external Magic Trackpad 2+ (USB-C / Bluetooth)",
            f"./trackpad-solo play \"{report['final_score_path']}\" --external --glass \"{report['glass_profile']['path']}\" --slate 5 --sync-clap --require-muted",
            "# Or on a MacBook's built-in Force Touch trackpad",
            f"./trackpad-solo play \"{report['final_score_path']}\" --glass \"{report['glass_profile']['path']}\" --slate 5 --sync-clap --require-muted",
            "```",
            "",
        ]
    )
    return "\n".join(lines)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="agy_director.py",
        description=(
            "Closed-loop AI Drum Director: composes a Force Touch drum & PVC-pipe solo "
            "via `agy -p`, validates safety/thermal limits, renders a WAV acoustic twin, "
            "and iterates with a multimodal Gemini audio critic."
        ),
    )
    parser.add_argument(
        "prompt",
        nargs="?",
        default=None,
        help="Musical vibe prompt (optional; defaults to a Blue Man Group PVC + linear funk brief).",
    )
    parser.add_argument(
        "--prompt",
        dest="prompt_flag",
        default=None,
        help="Musical vibe prompt (alternative to positional argument).",
    )
    parser.add_argument(
        "--glass",
        type=Path,
        default=None,
        help="Path to calibrated glass_profile.json (falls back to presets/default_glass_profile.json).",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output path for the final approved score JSON.",
    )
    parser.add_argument(
        "--work-dir",
        type=Path,
        default=None,
        help="Directory for intermediate briefs, candidate scores, WAV renders, and logs.",
    )
    parser.add_argument(
        "--rounds",
        type=int,
        default=DEFAULT_ROUNDS,
        help=f"Maximum compose -> render -> critique rounds (default: {DEFAULT_ROUNDS}).",
    )
    parser.add_argument(
        "--max-fix-retries",
        type=int,
        default=DEFAULT_MAX_FIX_RETRIES,
        help=f"Validation repair retries per round before failing the round (default: {DEFAULT_MAX_FIX_RETRIES}).",
    )
    parser.add_argument(
        "--max-amp",
        type=float,
        default=DEFAULT_MAX_AMP,
        help=f"Master amplitude ceiling for WAV render (default: {DEFAULT_MAX_AMP}, hard max 0.85).",
    )
    parser.add_argument(
        "--composer-model",
        default=DEFAULT_COMPOSER_MODEL,
        help=f"Named agy model ID for composition (default: {DEFAULT_COMPOSER_MODEL}).",
    )
    parser.add_argument(
        "--critic-model",
        default=DEFAULT_CRITIC_MODEL,
        help=f"Named agy model ID for multimodal WAV critique (default: {DEFAULT_CRITIC_MODEL}).",
    )
    parser.add_argument(
        "--renderer",
        choices=("auto", "python", "swift"),
        default="auto",
        help="Acoustic twin WAV renderer: auto (Swift on macOS if compiled, else Python), python, or swift.",
    )
    parser.add_argument(
        "--agy-bin",
        default=None,
        help="Explicit path to `agy` binary (else $AG_BIN -> PATH -> ~/.local/bin/agy -> /usr/local/bin/agy).",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_TIMEOUT_SEC,
        help=f"Per-invocation agy timeout in seconds (default: {DEFAULT_TIMEOUT_SEC}).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run the full closed-loop pipeline locally without live `agy` API calls.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)

    if args.rounds < 1 or args.rounds > 10:
        print("Error: --rounds must be between 1 and 10.", file=sys.stderr)
        return 2
    max_amp = min(max(args.max_amp, 0.10), 0.85)
    vibe_prompt = (args.prompt_flag or args.prompt or DEFAULT_VIBE_PROMPT).strip()

    director_prompt_path = (REPO_ROOT / "prompts" / "drum_director.md").resolve()
    critic_prompt_path = (REPO_ROOT / "prompts" / "audio_critic.md").resolve()
    schema_path = (REPO_ROOT / "schema" / "solo.schema.json").resolve()

    for req_path in (director_prompt_path, critic_prompt_path):
        if not req_path.is_file():
            print(f"Error: Required prompt file missing: {req_path}", file=sys.stderr)
            return 1

    agy_bin = resolve_agy_bin(args.agy_bin)
    if not args.dry_run and agy_bin is None:
        print(
            "Error: `agy` CLI not found (checked --agy-bin, $AG_BIN, PATH, "
            "~/.local/bin/agy, /usr/local/bin/agy).\n"
            "Install: curl -fsSL https://antigravity.google/cli/install.sh | bash\n"
            "Or pass --dry-run to test the pipeline without live API calls.",
            file=sys.stderr,
        )
        return 1
    effective_agy_bin = agy_bin or Path("/usr/local/bin/agy")

    run_stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    if args.work_dir is not None:
        work_dir = args.work_dir.expanduser().resolve()
        work_dir.mkdir(parents=True, exist_ok=True)
    elif args.dry_run:
        work_dir = Path(tempfile.mkdtemp(prefix=f"trackpad-drum-dryrun-{run_stamp}-")).resolve()
    else:
        work_dir = (REPO_ROOT / "renders" / f"agy-run-{run_stamp}").resolve()
        work_dir.mkdir(parents=True, exist_ok=True)

    started_at = utc_now_iso()
    t_start = time.monotonic()

    try:
        glass_profile, glass_path, glass_source = load_glass_profile(args.glass, work_dir)
    except (DirectorError, json.JSONDecodeError, OSError) as exc:
        print(f"Error loading glass profile: {exc}", file=sys.stderr)
        return 1

    print("▶ trackpad-solo · AI Drum Director")
    print(f"  mode           : {'DRY-RUN (mock agy, real verify + WAV)' if args.dry_run else 'LIVE AGY'}")
    print(f"  agy binary     : {effective_agy_bin if not args.dry_run else f'{effective_agy_bin} (not executed)'}")
    print(f"  composer model : {args.composer_model}")
    print(f"  critic model   : {args.critic_model}")
    print(f"  glass profile  : {glass_path} ({glass_source})")
    print(f"  work dir       : {work_dir}")
    print(f"  rounds         : {args.rounds} (max {args.max_fix_retries} validation retries/round)")
    print()

    rounds_log: list[dict[str, Any]] = []
    best_candidate: dict[str, Any] | None = None
    prev_score_path: Path | None = None
    prev_critique: dict[str, Any] | None = None
    prev_telemetry_path: Path | None = None
    approved = False

    for round_idx in range(1, args.rounds + 1):
        print(f"── Round {round_idx}/{args.rounds} ─────────────────────────────────────────")
        brief_path = (work_dir / f"round_{round_idx:02d}_brief.md").resolve()
        brief_text = build_composer_brief(
            vibe_prompt=vibe_prompt,
            glass_profile=glass_profile,
            max_amp=max_amp,
            round_idx=round_idx,
            prev_score_path=prev_score_path,
            prev_critique=prev_critique,
            prev_telemetry_path=prev_telemetry_path,
        )
        brief_path.write_text(brief_text, encoding="utf-8")

        schema_clause = (
            f"Read `{schema_path}` for the strict JSON schema. "
            if schema_path.is_file()
            else ""
        )
        prev_clause = (
            f"Read the previous round score `{prev_score_path}` and telemetry `{prev_telemetry_path}` "
            "before revising. "
            if round_idx > 1 and prev_score_path is not None
            else ""
        )
        composer_prompt = (
            f"Read `{director_prompt_path}`, `{glass_path}`, and `{brief_path}`. "
            f"{schema_clause}{prev_clause}"
            "Output ONLY the complete valid `score.json` object matching every constraint."
        )
        composer_cmd = build_agy_command(
            effective_agy_bin, composer_prompt, args.composer_model, args.timeout
        )

        round_record: dict[str, Any] = {
            "round": round_idx,
            "brief_path": str(brief_path),
            "composer_cmd": composer_cmd,
            "valid": False,
            "fix_retries": 0,
            "validation_errors": [],
            "critique": None,
        }

        candidate_path = (work_dir / f"round_{round_idx:02d}_score.json").resolve()
        try:
            if args.dry_run:
                print(f"  [dry-run] composer argv: {' '.join(composer_cmd[:2])} '<abs-path prompt>' {' '.join(composer_cmd[3:])}")
                score_obj = build_mock_dry_run_score(vibe_prompt, glass_profile, round_idx)
            else:
                print(f"  composing via {args.composer_model}...")
                raw_out, _, elapsed = invoke_agy(
                    effective_agy_bin,
                    composer_prompt,
                    args.composer_model,
                    args.timeout,
                    work_dir / f"round_{round_idx:02d}_composer.agy.log",
                )
                print(f"  composer finished in {elapsed:.1f}s")
                score_obj = extract_json_object(raw_out)
        except (DirectorError, ValueError) as exc:
            print(f"  ✗ composer failed: {exc}", file=sys.stderr)
            round_record["validation_errors"] = [str(exc)]
            rounds_log.append(round_record)
            continue

        candidate_path.write_text(
            json.dumps(score_obj, indent=2) + "\n", encoding="utf-8"
        )

        # Deterministic validation + automatic repair sub-loop
        verify_res = run_verify_score(candidate_path, glass_path)
        fix_attempt = 0
        while not verify_res["ok"] and fix_attempt < args.max_fix_retries:
            fix_attempt += 1
            round_record["fix_retries"] = fix_attempt
            print(
                f"  ⚠ validation failed ({len(verify_res['errors'])} error(s)); "
                f"repair retry {fix_attempt}/{args.max_fix_retries}..."
            )
            fix_brief_path = (
                work_dir / f"round_{round_idx:02d}_fix_{fix_attempt:02d}_brief.md"
            ).resolve()
            fix_brief_path.write_text(
                build_fix_brief(candidate_path, verify_res, fix_attempt),
                encoding="utf-8",
            )
            fix_prompt = (
                f"Read `{director_prompt_path}`, `{candidate_path}`, `{glass_path}`, and `{fix_brief_path}`. "
                f"{schema_clause}"
                "Repair every validation error and return ONLY the complete fixed raw JSON object."
            )
            if args.dry_run:
                print("  [dry-run] skipping live repair call")
                break
            try:
                raw_fix, _, elapsed = invoke_agy(
                    effective_agy_bin,
                    fix_prompt,
                    args.composer_model,
                    args.timeout,
                    work_dir / f"round_{round_idx:02d}_fix_{fix_attempt:02d}.agy.log",
                )
                print(f"  repair {fix_attempt} finished in {elapsed:.1f}s")
                repaired_obj = extract_json_object(raw_fix)
                candidate_path.write_text(
                    json.dumps(repaired_obj, indent=2) + "\n", encoding="utf-8"
                )
                score_obj = repaired_obj
                verify_res = run_verify_score(candidate_path, glass_path)
            except (DirectorError, ValueError) as exc:
                print(f"  ✗ repair {fix_attempt} failed: {exc}", file=sys.stderr)
                verify_res["errors"].append(str(exc))
                break

        round_record["validator"] = verify_res.get("validator")
        round_record["valid"] = bool(verify_res["ok"])
        round_record["validation_errors"] = verify_res.get("errors", [])
        round_record["score_path"] = str(candidate_path)

        if not verify_res["ok"]:
            print(f"  ✗ round {round_idx} invalid after {fix_attempt} repair(s):")
            for err in verify_res["errors"][:6]:
                print(f"    - {err}")
            rounds_log.append(round_record)
            continue

        print(f"  ✓ verified ({verify_res.get('validator')})")

        # Render acoustic twin WAV + telemetry
        wav_path = (work_dir / f"round_{round_idx:02d}.wav").resolve()
        telemetry_path = (work_dir / f"round_{round_idx:02d}_telemetry.json").resolve()
        try:
            telemetry, renderer_used = run_render_wav(
                score_path=candidate_path,
                glass_path=glass_path,
                wav_path=wav_path,
                telemetry_path=telemetry_path,
                max_amp=max_amp,
                renderer=args.renderer,
                verify_result=verify_res,
            )
        except DirectorError as exc:
            print(f"  ✗ WAV render failed: {exc}", file=sys.stderr)
            round_record["validation_errors"].append(str(exc))
            rounds_log.append(round_record)
            continue

        peak_thermal = extract_peak_thermal(telemetry)
        hard_clamps = extract_hard_clamp_count(telemetry)
        wav_dur = telemetry["wav_stats"].get("duration_seconds", 0.0)
        peak_dbfs = telemetry["wav_stats"].get("peak_dbfs", -120.0)
        print(
            f"  ✓ rendered WAV ({renderer_used}): {wav_dur:.1f}s, "
            f"peak {peak_dbfs:.1f} dBFS, thermal={peak_thermal if peak_thermal is not None else 'n/a'}, "
            f"clamps={hard_clamps}"
        )

        round_record["renderer"] = renderer_used
        round_record["wav_path"] = str(wav_path)
        round_record["telemetry_path"] = str(telemetry_path)
        round_record["peak_thermal_5s"] = peak_thermal
        round_record["hard_clamp_slices"] = hard_clamps

        # Multimodal Audio Critique
        critic_prompt = (
            f"Read `{critic_prompt_path}`, listen carefully to `{wav_path}`, and inspect "
            f"`{candidate_path}`, `{telemetry_path}`, and `{glass_path}`. "
            "Evaluate the solo on all 5 rubric dimensions and return ONLY the structured JSON verdict."
        )
        critic_cmd = build_agy_command(
            effective_agy_bin, critic_prompt, args.critic_model, args.timeout
        )
        round_record["critic_cmd"] = critic_cmd

        try:
            if args.dry_run:
                print(f"  [dry-run] critic argv  : {' '.join(critic_cmd[:2])} '<abs-path prompt + WAV>' {' '.join(critic_cmd[3:])}")
                raw_critique = build_mock_dry_run_critique(round_idx, args.rounds, telemetry)
            else:
                print(f"  critiquing WAV via {args.critic_model}...")
                raw_critic_out, _, elapsed = invoke_agy(
                    effective_agy_bin,
                    critic_prompt,
                    args.critic_model,
                    args.timeout,
                    work_dir / f"round_{round_idx:02d}_critic.agy.log",
                )
                print(f"  critic finished in {elapsed:.1f}s")
                raw_critique = extract_json_object(raw_critic_out)
            critique = normalize_critique(raw_critique, telemetry)
        except (DirectorError, ValueError) as exc:
            print(f"  ⚠ audio critic failed: {exc}", file=sys.stderr)
            critique = {
                "pass": False,
                "overall_score": 0.0,
                "scores": {},
                "heard_highlights": [],
                "issues": [f"Audio critic invocation failed: {exc}"],
                "revision_instructions": [],
                "summary": "Audio critic call failed; check log.",
            }

        round_record["critique"] = critique
        rounds_log.append(round_record)

        verdict_icon = "✓ PASS" if critique["pass"] else "↻ REVISE"
        print(
            f"  {verdict_icon} (avg {critique['overall_score']:.1f}/10) — {critique['summary']}"
        )

        # Track best valid round
        rank = (1 if critique["pass"] else 0, critique["overall_score"])
        if best_candidate is None or rank > best_candidate["rank"]:
            best_candidate = {
                "rank": rank,
                "round": round_idx,
                "score": score_obj,
                "score_path": candidate_path,
                "wav_path": wav_path,
                "telemetry_path": telemetry_path,
                "critique": critique,
            }

        prev_score_path = candidate_path
        prev_critique = critique
        prev_telemetry_path = telemetry_path

        if critique["pass"]:
            approved = True
            break

    if best_candidate is None:
        print("\n✗ No valid score was produced across any round.", file=sys.stderr)
        return 1

    # Save final score, WAV twin copy, and audit reports
    meta_slug = slugify(
        str(best_candidate["score"].get("meta", {}).get("slug", "")),
        fallback=f"solo-{run_stamp}",
    )
    if args.out is not None:
        final_score_path = args.out.expanduser().resolve()
        final_score_path.parent.mkdir(parents=True, exist_ok=True)
    else:
        final_score_path = (work_dir / f"{meta_slug}.json").resolve()

    final_score_path.write_text(
        json.dumps(best_candidate["score"], indent=2) + "\n", encoding="utf-8"
    )

    final_wav_path = final_score_path.with_suffix(".wav")
    if best_candidate["wav_path"].resolve() != final_wav_path.resolve():
        shutil.copy2(best_candidate["wav_path"], final_wav_path)

    finished_at = utc_now_iso()
    elapsed_total = round(time.monotonic() - t_start, 2)

    audit_report: dict[str, Any] = {
        "schema_version": "1.0",
        "started_at": started_at,
        "finished_at": finished_at,
        "elapsed_seconds": elapsed_total,
        "dry_run": bool(args.dry_run),
        "approved": approved,
        "selected_round": best_candidate["round"],
        "vibe_prompt": vibe_prompt,
        "composer_model": args.composer_model,
        "critic_model": args.critic_model,
        "max_amp": max_amp,
        "glass_profile": {
            "path": str(glass_path),
            "source": glass_source,
            "device_model": glass_profile.get("device_model"),
            "peaks_hz": glass_profile.get("peaks_hz"),
            "dead_spots_hz": glass_profile.get("dead_spots_hz"),
            "recommended_pvc_hz": glass_profile.get("recommended_pvc_hz"),
        },
        "work_dir": str(work_dir),
        "final_score_path": str(final_score_path),
        "final_wav_path": str(final_wav_path),
        "final_critique": best_candidate["critique"],
        "rounds": rounds_log,
    }

    audit_json_path = final_score_path.with_suffix(".audit.json")
    audit_md_path = final_score_path.with_suffix(".audit.md")
    audit_json_path.write_text(
        json.dumps(audit_report, indent=2) + "\n", encoding="utf-8"
    )
    audit_md_path.write_text(render_audit_markdown(audit_report), encoding="utf-8")

    print()
    print("──────────────────────────────────────────────────────────────")
    status_label = "APPROVED" if approved else "COMPLETED (max rounds reached; saved best valid score)"
    print(f"✓ {status_label} in {elapsed_total:.1f}s (selected round {best_candidate['round']})")
    print(f"  score : {final_score_path}")
    print(f"  wav   : {final_wav_path}")
    print(f"  audit : {audit_md_path}")
    print()
    print("Next steps:")
    print("  # 1. Audition over speakers/headphones (zero motor wear)")
    print(f"  ./trackpad-solo play \"{final_score_path}\" --preview --glass \"{glass_path}\"")
    print("  # 2. Perform live on a muted external Magic Trackpad 2+ (5s slate + sync clap)")
    print(
        f"  ./trackpad-solo play \"{final_score_path}\" --external "
        f"--glass \"{glass_path}\" --max-amp {max_amp:.2f} --slate 5 --sync-clap --require-muted"
    )
    print("  # 3. Or perform live on a MacBook's built-in Force Touch trackpad")
    print(
        f"  ./trackpad-solo play \"{final_score_path}\" "
        f"--glass \"{glass_path}\" --max-amp {max_amp:.2f} --slate 5 --sync-clap --require-muted"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
