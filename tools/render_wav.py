#!/usr/bin/env python3
"""Acoustic software twin & 4ms-slice haptic synthesizer for trackpad-solo.

Pure Python 3.11+ standard-library implementation matching swift/DrumSynth.swift
and swift/HapticEngine.swift 1-to-1:
  - 12 percussion voices + 6 Blue Man Group pitched PVC tubes + 1 crystalline tubular bell (19 voices total)
  - 4.0 ms control slices (250 Hz), max 6 sine tones per slice, sum(weight) <= 1.0
  - Zero-mean bipolar Gaussian transient impulse for kick / sub_kick / snare / rimshot / PVC mallet
  - Rolling 5.0-second (1250-slice) Issue #15 Thermal / Duty-Cycle Governor
  - Glass resonance frequency-response EQ from glass_profile.json
  - 44.1 kHz 16-bit signed mono WAV export + structured telemetry JSON

CLI:
  python3 tools/render_wav.py <score.json> --out <out.wav> \
      [--glass <path>] [--max-amp 0.75] [--telemetry <out.json>]
"""

from __future__ import annotations

import argparse
import array
import json
import math
import sys
import wave
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Frozen Synthesis & Safety Constants (shared 1-to-1 with Swift engine)
# ---------------------------------------------------------------------------

SAMPLE_RATE = 44100
SLICE_MS = 4.0
SLICE_SEC = SLICE_MS / 1000.0
MAX_TONES_PER_SLICE = 6
THERMAL_WINDOW_SEC = 5.0
THERMAL_WINDOW_SLICES = int(round(THERMAL_WINDOW_SEC / SLICE_SEC))  # 1250
HARD_AMP_CEILING = 0.85
HARD_DUTY_CEILING = 0.60
THERMAL_WARN_THRESHOLD = 0.35
BUZZ_THROTTLE_THERMAL = 0.42
MIN_AUDIBLE_HZ = 98.0
MAX_AUDIBLE_HZ = 3951.0

DEFAULT_PVC_HZ = [293.66, 349.23, 392.00, 440.00, 523.25, 587.33]

PERCUSSION_VOICES = (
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
)

PVC_VOICES = (
    "pvc_1",
    "pvc_2",
    "pvc_3",
    "pvc_4",
    "pvc_5",
    "pvc_6",
)

BELL_VOICES = ("bell",)

VOICE_IDS = PERCUSSION_VOICES + PVC_VOICES + BELL_VOICES
VOICE_ID_SET = frozenset(VOICE_IDS)

VOICE_DEFAULT_DUR_S: dict[str, float] = {
    "kick": 0.140,
    "sub_kick": 0.220,
    "snare": 0.160,
    "rimshot": 0.065,
    "hat_closed": 0.048,
    "hat_open": 0.240,
    "crash": 0.480,
    "clap": 0.145,
    "tom_high": 0.175,
    "tom_mid": 0.200,
    "tom_floor": 0.235,
    "cowbell": 0.145,
    "pvc_1": 0.190,
    "pvc_2": 0.190,
    "pvc_3": 0.190,
    "pvc_4": 0.190,
    "pvc_5": 0.190,
    "pvc_6": 0.190,
    "bell": 0.320,
}

# Rudiment tap definitions: (offset_ms, velocity_multiplier, is_buzz_tail)
RUDIMENT_TAPS: dict[str, list[tuple[float, float, bool]]] = {
    "single": [(0.0, 1.0, False)],
    "flam": [(-18.0, 0.45, False), (0.0, 1.0, False)],
    "drag": [(-36.0, 0.35, False), (-18.0, 0.45, False), (0.0, 1.0, False)],
    "double": [(0.0, 1.0, False), (32.0, 0.72, False)],
    "buzz": [
        (0.0, 1.0, False),
        (20.0, 0.75, False),
        (40.0, 0.55, True),
        (60.0, 0.38, True),
    ],
}


# ---------------------------------------------------------------------------
# Deterministic Fast PRNG & Math Helpers
# ---------------------------------------------------------------------------


def _slice_rng(slice_idx: int, event_idx: int, channel: int) -> float:
    """Deterministic uniform [0.0, 1.0) hash for noise-based partials."""
    x = (
        (slice_idx * 0x9E3779B1)
        ^ (event_idx * 0x85EBCA77)
        ^ (channel * 0xC2B2AE3D)
        ^ 0x27D4EB2F
    ) & 0xFFFFFFFF
    x = ((x ^ (x >> 15)) * 0x85EBCA6B) & 0xFFFFFFFF
    x = ((x ^ (x >> 13)) * 0xC2B2AE35) & 0xFFFFFFFF
    x = (x ^ (x >> 16)) & 0xFFFFFFFF
    return x / 4294967296.0


def apply_swing(step: float, swing: float) -> float:
    """Apply continuous piecewise-linear 16th-note swing (0.0 .. 0.35)."""
    if swing <= 0.0:
        return step
    pair = math.floor(step / 2.0)
    rem = step - 2.0 * pair
    if rem <= 1.0:
        swung_rem = rem * (1.0 + swing)
    else:
        swung_rem = (1.0 + swing) + (rem - 1.0) * (1.0 - swing)
    return 2.0 * pair + swung_rem


def energy_scale(energy: int) -> float:
    """Board #8 energy velocity multiplier: 0.72 + 0.07 * energy."""
    return 0.72 + 0.07 * energy


# ---------------------------------------------------------------------------
# Glass Profile Retuning & Resonance EQ
# ---------------------------------------------------------------------------


def load_glass_profile(path: Path | None) -> dict[str, Any] | None:
    """Load glass_profile.json if provided or if default profile exists."""
    if path is not None:
        with path.open("r", encoding="utf-8") as fh:
            return json.load(fh)
    default_path = Path(__file__).resolve().parent.parent / "presets" / "default_glass_profile.json"
    if default_path.is_file():
        with default_path.open("r", encoding="utf-8") as fh:
            return json.load(fh)
    return None


def resolve_pvc_tubes(
    score: dict[str, Any], glass_profile: dict[str, Any] | None
) -> list[float]:
    """Resolve effective 6 PVC tube pitches, gently adapting to glass_profile peaks/dead spots."""
    pvc_cfg = score.get("pvc_tuning", {})
    scale_name = str(pvc_cfg.get("scale_name", "")).strip().lower()
    base_tubes = [float(x) for x in pvc_cfg.get("tubes_hz", DEFAULT_PVC_HZ)]
    if len(base_tubes) != 6:
        base_tubes = list(DEFAULT_PVC_HZ)

    if not glass_profile:
        return [round(f, 2) for f in base_tubes]

    rec = glass_profile.get("recommended_pvc_hz")
    if scale_name in ("glass_calibrated", "auto") and isinstance(rec, list) and len(rec) == 6:
        return [round(max(180.0, min(1800.0, float(f))), 2) for f in rec]

    peaks = [float(p) for p in glass_profile.get("peaks_hz", []) if isinstance(p, (int, float))]
    dead_spots = [
        float(d) for d in glass_profile.get("dead_spots_hz", []) if isinstance(d, (int, float))
    ]

    resolved: list[float] = []
    for f in base_tubes:
        tuned = f
        # First check if near a glass dead spot (+/- 4%)
        nearest_dead = min(dead_spots, key=lambda d: abs(f - d) / max(d, 1.0)) if dead_spots else None
        if nearest_dead is not None and abs(f - nearest_dead) / max(nearest_dead, 1.0) <= 0.04:
            direction = 1.0 if f >= nearest_dead else -1.0
            tuned = f * (1.0 + direction * 0.035)
        elif peaks:
            nearest_peak = min(peaks, key=lambda p: abs(f - p) / max(p, 1.0))
            rel = (nearest_peak - f) / max(f, 1.0)
            if abs(rel) <= 0.04:
                shift = max(-0.035, min(0.035, rel * 0.5))
                tuned = f * (1.0 + shift)
        tuned = max(180.0, min(1800.0, tuned))
        resolved.append(round(tuned, 2))
    return resolved


class GlassResponseEQ:
    """Log-frequency interpolated glass acoustic transfer gain from glass_profile.json."""

    def __init__(self, glass_profile: dict[str, Any] | None) -> None:
        self._points: list[tuple[float, float]] = []
        self._ref_db = 0.0
        if not glass_profile:
            return
        raw = glass_profile.get("response_db", [])
        pts: list[tuple[float, float]] = []
        for row in raw:
            if isinstance(row, dict) and "hz" in row and "db" in row:
                hz = float(row["hz"])
                db = float(row["db"])
                if hz > 0:
                    pts.append((math.log2(hz), db))
        if pts:
            pts.sort(key=lambda item: item[0])
            self._points = pts
            self._ref_db = max(db for _, db in pts)

    def gain(self, hz: float) -> float:
        """Return linear amplitude gain in [0.125, 1.0] for the given frequency."""
        if not self._points or hz <= 0:
            return 1.0
        x = math.log2(hz)
        if x <= self._points[0][0]:
            db = self._points[0][1]
        elif x >= self._points[-1][0]:
            db = self._points[-1][1]
        else:
            db = self._points[0][1]
            for i in range(len(self._points) - 1):
                x0, y0 = self._points[i]
                x1, y1 = self._points[i + 1]
                if x0 <= x <= x1:
                    frac = (x - x0) / max(x1 - x0, 1e-9)
                    db = y0 + frac * (y1 - y0)
                    break
        rel_db = max(-18.0, min(0.0, db - self._ref_db))
        return 10.0 ** (rel_db / 20.0)


# ---------------------------------------------------------------------------
# Event Expansion (Timing, Swing, Energy, Rudiments, Chokes)
# ---------------------------------------------------------------------------


@dataclass
class ExpandedEvent:
    event_idx: int
    t: float
    end_t: float
    voice: str
    vel: float
    hz: float | None
    bar: int  # 0 for count-in bars, 1..total_bars for score bars
    section_idx: int  # -1 for count-in
    is_buzz_tail: bool = False


def expand_score_events(
    score: dict[str, Any],
) -> tuple[list[ExpandedEvent], float, int]:
    """Expand score arrangement + patterns + count-in into time-ordered hit events.

    Returns (events, musical_duration_s, chokes_applied).
    """
    timing = score["timing"]
    bpm = float(timing["bpm"])
    swing = float(timing.get("swing", 0.0))
    count_in_bars = int(timing.get("count_in_bars", 0))
    total_bars = int(timing["total_bars"])

    s16 = 15.0 / bpm
    bar_sec = 16.0 * s16
    offset_sec = count_in_bars * bar_sec
    musical_duration = (count_in_bars + total_bars) * bar_sec

    # Map each 1-indexed bar -> (section_idx, section_energy)
    bar_section: dict[int, tuple[int, int]] = {}
    for sec_idx, sec in enumerate(score["structure"]):
        for b in range(int(sec["bar_start"]), int(sec["bar_end"])):
            bar_section[b] = (sec_idx, int(sec["energy"]))

    raw_events: list[ExpandedEvent] = []
    next_id = 0

    # Count-in bars: 4 crisp rimshot quarter-notes per count-in bar
    for cb in range(count_in_bars):
        cb_start = cb * bar_sec
        for beat in range(4):
            hit_t = cb_start + beat * 4.0 * s16
            base_vel = 0.78 if beat == 0 else 0.62
            v = min(1.0, base_vel * energy_scale(3))
            dur = VOICE_DEFAULT_DUR_S["rimshot"]
            raw_events.append(
                ExpandedEvent(
                    event_idx=next_id,
                    t=hit_t,
                    end_t=hit_t + dur,
                    voice="rimshot",
                    vel=v,
                    hz=None,
                    bar=0,
                    section_idx=-1,
                )
            )
            next_id += 1

    patterns = score["patterns"]
    for entry in sorted(score["arrangement"], key=lambda e: int(e["bar"])):
        start_bar = int(entry["bar"])
        pat = patterns[entry["pattern"]]
        energy_override = entry.get("energy_override")

        for hit in pat["hits"]:
            step = float(hit["step"])
            voice = str(hit["voice"])
            raw_vel = float(hit["vel"])
            rudiment = str(hit.get("rudiment", "single"))
            dur_ms = hit.get("dur_ms")
            hz = float(hit["hz"]) if hit.get("hz") is not None else None

            local_bar_offset = int(step // 16)
            abs_bar = start_bar + local_bar_offset
            sec_idx, sec_energy = bar_section.get(abs_bar, (0, 3))
            eff_energy = int(energy_override) if energy_override is not None else sec_energy
            scaled_vel = min(1.0, raw_vel * energy_scale(eff_energy))

            swung_step = apply_swing(step, swing)
            base_t = offset_sec + (start_bar - 1) * bar_sec + swung_step * s16
            dur_s = (float(dur_ms) / 1000.0) if dur_ms is not None else VOICE_DEFAULT_DUR_S[voice]

            taps = RUDIMENT_TAPS.get(rudiment, RUDIMENT_TAPS["single"])
            for tap_offset_ms, tap_mul, is_buzz_tail in taps:
                tap_t = max(0.0, base_t + tap_offset_ms / 1000.0)
                tap_vel = min(1.0, max(0.02, scaled_vel * tap_mul))
                raw_events.append(
                    ExpandedEvent(
                        event_idx=next_id,
                        t=tap_t,
                        end_t=tap_t + dur_s,
                        voice=voice,
                        vel=tap_vel,
                        hz=hz,
                        bar=abs_bar,
                        section_idx=sec_idx,
                        is_buzz_tail=is_buzz_tail,
                    )
                )
                next_id += 1

    # Sort chronologically (tie-break by event_idx)
    raw_events.sort(key=lambda e: (e.t, e.event_idx))

    # Apply choke rule: hat_closed immediately chokes any ringing hat_open
    chokes_applied = 0
    open_hats: list[ExpandedEvent] = []
    for ev in raw_events:
        if ev.voice == "hat_open":
            open_hats.append(ev)
        elif ev.voice == "hat_closed":
            still_ringing: list[ExpandedEvent] = []
            for oh in open_hats:
                if oh.end_t > ev.t:
                    oh.end_t = ev.t
                    chokes_applied += 1
                if oh.end_t > ev.t:
                    still_ringing.append(oh)
            open_hats = still_ringing

    # Remove any zero-duration choked hits cleanly
    events = [ev for ev in raw_events if ev.end_t > ev.t + 1e-6]
    return events, musical_duration, chokes_applied


# ---------------------------------------------------------------------------
# 19-Voice Synthesis Partial Generator (Matches Swift 1-to-1)
# ---------------------------------------------------------------------------


def synthesize_voice_slice(
    ev: ExpandedEvent,
    age: float,
    slice_idx: int,
    pvc_tubes: list[float],
) -> tuple[list[tuple[tuple[int, int], float, float]], float]:
    """Compute active sine partials ((event_idx, partial_idx), hz, amp) + gaussian_amp."""
    v = ev.vel
    voice = ev.voice
    eid = ev.event_idx
    tones: list[tuple[tuple[int, int], float, float]] = []
    gauss = 0.0

    if voice == "kick":
        f0 = ev.hz if ev.hz is not None else 118.0
        fb = f0 + 420.0 * math.exp(-age / 0.014)
        tones.append(((eid, 0), fb, v * 0.92 * math.exp(-age / 0.042)))
        tones.append(((eid, 1), min(MAX_AUDIBLE_HZ, 2.0 * fb), v * 0.30 * math.exp(-age / 0.028)))
        if age < 0.012:
            tones.append(((eid, 2), 1850.0, v * 0.58 * math.exp(-age / 0.004)))
        if age < 0.008:
            gauss = v * 0.65

    elif voice == "sub_kick":
        f0 = ev.hz if ev.hz is not None else 102.0
        fb = f0 + 180.0 * math.exp(-age / 0.026)
        tones.append(((eid, 0), fb, v * 0.90 * math.exp(-age / 0.075)))
        tones.append(((eid, 1), min(MAX_AUDIBLE_HZ, 2.0 * fb), v * 0.28 * math.exp(-age / 0.055)))
        if age < 0.008:
            gauss = v * 0.45

    elif voice == "snare":
        f0 = ev.hz if ev.hz is not None else 215.0
        if age < 0.095:
            fs = f0 + 120.0 * math.exp(-age / 0.010)
            tones.append(((eid, 0), fs, v * 0.68 * math.exp(-age / 0.028)))
        r1 = _slice_rng(slice_idx, eid, 1)
        r2 = _slice_rng(slice_idx, eid, 2)
        tones.append(((eid, 1), 1450.0 + 1150.0 * r1, v * 0.52 * math.exp(-age / 0.045)))
        tones.append(((eid, 2), 2400.0 + 1350.0 * r2, v * 0.44 * math.exp(-age / 0.040)))
        if age < 0.008:
            gauss = v * 0.35

    elif voice == "rimshot":
        f0 = ev.hz if ev.hz is not None else 940.0
        tones.append(((eid, 0), f0, v * 0.82 * math.exp(-age / 0.016)))
        tones.append(((eid, 1), min(MAX_AUDIBLE_HZ, 1.83 * f0), v * 0.58 * math.exp(-age / 0.012)))
        if age < 0.006:
            gauss = v * 0.55

    elif voice == "hat_closed":
        r1 = _slice_rng(slice_idx, eid, 1)
        r2 = _slice_rng(slice_idx, eid, 2)
        tones.append(((eid, 0), 3100.0 + 780.0 * r1, v * 0.52 * math.exp(-age / 0.011)))
        tones.append(((eid, 1), 3620.0 + 330.0 * r2, v * 0.44 * math.exp(-age / 0.009)))

    elif voice == "hat_open":
        r1 = _slice_rng(slice_idx, eid, 1)
        r2 = _slice_rng(slice_idx, eid, 2)
        r3 = _slice_rng(slice_idx, eid, 3)
        tones.append(((eid, 0), 2850.0 + 900.0 * r1, v * 0.46 * math.exp(-age / 0.085)))
        tones.append(((eid, 1), 3450.0 + 500.0 * r2, v * 0.40 * math.exp(-age / 0.075)))
        tones.append(((eid, 2), 2180.0 + 180.0 * r3, v * 0.22 * math.exp(-age / 0.060)))

    elif voice == "crash":
        r1 = _slice_rng(slice_idx, eid, 1)
        r2 = _slice_rng(slice_idx, eid, 2)
        r3 = _slice_rng(slice_idx, eid, 3)
        tones.append(((eid, 0), 1950.0 + 950.0 * r1, v * 0.42 * math.exp(-age / 0.165)))
        tones.append(((eid, 1), 2750.0 + 1100.0 * r2, v * 0.40 * math.exp(-age / 0.150)))
        tones.append(((eid, 2), 3350.0 + 600.0 * r3, v * 0.34 * math.exp(-age / 0.130)))
        if age < 0.016:
            tones.append(((eid, 3), 1180.0, v * 0.45 * math.exp(-age / 0.008)))

    elif voice == "clap":
        if age < 0.028:
            b_env = max(
                math.exp(-abs(age) / 0.004),
                0.90 * math.exp(-abs(age - 0.010) / 0.004),
                0.85 * math.exp(-abs(age - 0.021) / 0.004),
            )
        else:
            b_env = 0.78 * math.exp(-(age - 0.021) / 0.036)
        r1 = _slice_rng(slice_idx, eid, 1)
        r2 = _slice_rng(slice_idx, eid, 2)
        tones.append(((eid, 0), 1050.0 + 650.0 * r1, v * 0.58 * b_env))
        tones.append(((eid, 1), 1750.0 + 1100.0 * r2, v * 0.48 * b_env))

    elif voice == "tom_high":
        f0 = ev.hz if ev.hz is not None else 310.0
        fb = f0 + 125.0 * math.exp(-age / 0.018)
        tones.append(((eid, 0), fb, v * 0.82 * math.exp(-age / 0.052)))
        tones.append(((eid, 1), min(MAX_AUDIBLE_HZ, 1.59 * fb), v * 0.34 * math.exp(-age / 0.030)))

    elif voice == "tom_mid":
        f0 = ev.hz if ev.hz is not None else 230.0
        fb = f0 + 95.0 * math.exp(-age / 0.020)
        tones.append(((eid, 0), fb, v * 0.84 * math.exp(-age / 0.060)))
        tones.append(((eid, 1), min(MAX_AUDIBLE_HZ, 1.59 * fb), v * 0.34 * math.exp(-age / 0.034)))

    elif voice == "tom_floor":
        f0 = ev.hz if ev.hz is not None else 162.0
        fb = f0 + 70.0 * math.exp(-age / 0.024)
        tones.append(((eid, 0), fb, v * 0.86 * math.exp(-age / 0.072)))
        tones.append(((eid, 1), min(MAX_AUDIBLE_HZ, 1.59 * fb), v * 0.38 * math.exp(-age / 0.042)))

    elif voice == "cowbell":
        f0 = ev.hz if ev.hz is not None else 562.0
        tones.append(((eid, 0), f0, v * 0.72 * math.exp(-age / 0.042)))
        tones.append(((eid, 1), min(MAX_AUDIBLE_HZ, 1.5036 * f0), v * 0.64 * math.exp(-age / 0.036)))
        if age < 0.010:
            tones.append(((eid, 2), min(MAX_AUDIBLE_HZ, 3.12 * f0), v * 0.35 * math.exp(-age / 0.004)))

    elif voice.startswith("pvc_"):
        idx = int(voice.split("_", 1)[1]) - 1
        f0 = ev.hz if ev.hz is not None else pvc_tubes[idx]
        fp = f0 * (1.0 + 0.14 * math.exp(-age / 0.009))
        tones.append(((eid, 0), fp, v * 0.88 * math.exp(-age / 0.062)))
        tones.append(((eid, 1), min(3950.0, 3.0 * fp), v * 0.42 * math.exp(-age / 0.026)))
        if age < 0.014:
            tones.append(
                ((eid, 2), min(3950.0, 2.15 * f0 + 480.0), v * 0.45 * math.exp(-age / 0.005))
            )
        if age < 0.006:
            gauss = v * 0.30

    elif voice == "bell":
        f0 = ev.hz if ev.hz is not None else 880.0
        tones.append(((eid, 0), f0, v * 0.90 * math.exp(-age / 0.135)))
        tones.append(((eid, 1), min(3950.0, 2.0 * f0), v * 0.38 * math.exp(-age / 0.065)))
        tones.append(((eid, 2), min(3950.0, 2.756 * f0), v * 0.24 * math.exp(-age / 0.032)))
        if age < 0.010:
            tones.append(((eid, 3), min(3950.0, 4.0 * f0), v * 0.32 * math.exp(-age / 0.004)))
        if age < 0.004:
            gauss = v * 0.18

    return tones, gauss


# ---------------------------------------------------------------------------
# 4ms-Slice Simulation & Thermal Governor
# ---------------------------------------------------------------------------


@dataclass
class SliceFrame:
    slice_idx: int
    tones: list[tuple[tuple[int, int], float, float]]  # (key, hz, normalized_weight)
    level: float
    gaussian_amp: float


def simulate_score(
    score: dict[str, Any],
    glass_profile: dict[str, Any] | None = None,
    cli_max_amp: float = 0.75,
    collect_frames: bool = True,
) -> tuple[list[SliceFrame], dict[str, Any]]:
    """Run the 4ms-slice synthesis + Issue #15 thermal governor over a score."""
    safety = score.get("safety", {})
    score_max_amp = float(safety.get("max_amp", 0.75))
    master_amp = min(score_max_amp, float(cli_max_amp), HARD_AMP_CEILING)
    cap = min(max(float(safety.get("max_rolling_duty_5s", 0.55)), 0.10), HARD_DUTY_CEILING)
    soft_start = min(cap * 0.85, max(THERMAL_WARN_THRESHOLD, cap - 0.10))
    release_threshold = min(cap * 0.92, max(THERMAL_WARN_THRESHOLD + 0.03, cap - 0.05))

    pvc_tubes = resolve_pvc_tubes(score, glass_profile)
    events, musical_duration, chokes_applied = expand_score_events(score)

    last_end = max((ev.end_t for ev in events), default=musical_duration)
    render_duration = max(musical_duration, last_end + 0.06)
    num_slices = int(math.ceil(render_duration / SLICE_SEC))

    # Count voices
    voice_counts: dict[str, int] = {v: 0 for v in VOICE_IDS}
    for ev in events:
        voice_counts[ev.voice] = voice_counts.get(ev.voice, 0) + 1

    # Section telemetry accumulators
    sections = score["structure"]
    sec_stats: list[dict[str, Any]] = [
        {
            "label": sec["label"],
            "type": sec["type"],
            "energy": int(sec["energy"]),
            "bar_start": int(sec["bar_start"]),
            "bar_end": int(sec["bar_end"]),
            "peak_raw_thermal_5s": 0.0,
            "peak_governed_thermal_5s": 0.0,
            "sum_level": 0.0,
            "slice_count": 0,
            "hit_count": 0,
        }
        for sec in sections
    ]
    for ev in events:
        if 0 <= ev.section_idx < len(sec_stats):
            sec_stats[ev.section_idx]["hit_count"] += 1

    timing = score["timing"]
    bar_sec = 240.0 / float(timing["bpm"])
    count_in_sec = int(timing.get("count_in_bars", 0)) * bar_sec

    bar_to_sec: dict[int, int] = {}
    for s_idx, sec in enumerate(sections):
        for b in range(int(sec["bar_start"]), int(sec["bar_end"])):
            bar_to_sec[b] = s_idx

    # Rolling 5.0-second windows (zero-initialized: cold actuator at t=0)
    raw_win: deque[float] = deque([0.0] * THERMAL_WINDOW_SLICES, maxlen=THERMAL_WINDOW_SLICES)
    gov_win: deque[float] = deque([0.0] * THERMAL_WINDOW_SLICES, maxlen=THERMAL_WINDOW_SLICES)
    raw_sum_sq = 0.0
    gov_sum_sq = 0.0

    hard_clamped = False
    peak_raw_thermal = 0.0
    peak_gov_thermal = 0.0
    gov_thermal_samples: list[float] = []
    warn_slices = 0
    soft_duck_slices = 0
    hard_clamp_slices = 0
    buzz_throttled_taps = 0
    max_tones_observed = 0
    max_weight_sum_observed = 0.0

    frames: list[SliceFrame] = []
    active: list[ExpandedEvent] = []
    ev_cursor = 0
    n_events = len(events)

    for s_idx in range(num_slices):
        t = s_idx * SLICE_SEC

        # Current rolling thermal before emitting this slice
        cur_gov_thermal = gov_sum_sq / THERMAL_WINDOW_SLICES

        # Admit newly starting events
        while ev_cursor < n_events and events[ev_cursor].t <= t + 1e-6:
            ev = events[ev_cursor]
            ev_cursor += 1
            if ev.is_buzz_tail and cur_gov_thermal > BUZZ_THROTTLE_THERMAL:
                buzz_throttled_taps += 1
                continue
            active.append(ev)

        # Prune finished events
        if active:
            active = [ev for ev in active if t < ev.end_t]

        # Synthesize active voices
        raw_tones: list[tuple[tuple[int, int], float, float]] = []
        max_gauss = 0.0
        is_accent = False

        for ev in active:
            age = t - ev.t
            if age < 0.0:
                continue
            if age < 0.008 and ev.vel >= 0.85:
                is_accent = True
            v_tones, v_gauss = synthesize_voice_slice(ev, age, s_idx, pvc_tubes)
            raw_tones.extend(v_tones)
            if v_gauss > max_gauss:
                max_gauss = v_gauss

        # Cap at MAX_TONES_PER_SLICE = 6, sorted descending by amp
        if len(raw_tones) > MAX_TONES_PER_SLICE:
            raw_tones.sort(key=lambda item: item[2], reverse=True)
            raw_tones = raw_tones[:MAX_TONES_PER_SLICE]

        tone_count = len(raw_tones)
        if tone_count > max_tones_observed:
            max_tones_observed = tone_count

        raw_total = sum(amp for _, _, amp in raw_tones)
        if raw_total > 0.005:
            inv = 1.0 / raw_total
            norm_tones = [(key, hz, amp * inv) for key, hz, amp in raw_tones]
            w_sum = sum(w for _, _, w in norm_tones)
            if w_sum > max_weight_sum_observed:
                max_weight_sum_observed = w_sum
            pre_gov_level = min(1.0, raw_total) * master_amp
        else:
            norm_tones = []
            pre_gov_level = 0.0
            max_gauss = 0.0

        # Update raw (ungoverned) rolling 5s thermal metric
        old_raw = raw_win[0]
        new_raw_sq = pre_gov_level * pre_gov_level
        raw_win.append(new_raw_sq)
        raw_sum_sq = max(0.0, raw_sum_sq - old_raw + new_raw_sq)
        raw_thermal = raw_sum_sq / THERMAL_WINDOW_SLICES
        if raw_thermal > peak_raw_thermal:
            peak_raw_thermal = raw_thermal

        # Thermal Governor (soft ducking + hard cool-gap clamp hysteresis)
        if cur_gov_thermal >= THERMAL_WARN_THRESHOLD:
            warn_slices += 1

        if hard_clamped:
            if cur_gov_thermal < release_threshold:
                hard_clamped = False
        elif cur_gov_thermal > cap:
            hard_clamped = True

        if hard_clamped:
            hard_clamp_slices += 1
            if is_accent and pre_gov_level > 0.0:
                gov_level = pre_gov_level * 0.45
                gov_gauss = max_gauss * 0.45
            else:
                gov_level = 0.0
                gov_gauss = 0.0
                norm_tones = []
        elif cur_gov_thermal > soft_start and pre_gov_level > 0.0:
            soft_duck_slices += 1
            span = max(cap - soft_start, 1e-6)
            frac = min(1.0, (cur_gov_thermal - soft_start) / span)
            duck = 1.0 - 0.50 * frac  # linear 1.0 -> 0.50
            gov_level = pre_gov_level * duck
            gov_gauss = max_gauss * duck
        else:
            gov_level = pre_gov_level
            gov_gauss = max_gauss

        # Record governed thermal
        old_gov = gov_win[0]
        new_gov_sq = gov_level * gov_level
        gov_win.append(new_gov_sq)
        gov_sum_sq = max(0.0, gov_sum_sq - old_gov + new_gov_sq)
        gov_thermal = gov_sum_sq / THERMAL_WINDOW_SLICES
        if gov_thermal > peak_gov_thermal:
            peak_gov_thermal = gov_thermal
        gov_thermal_samples.append(gov_thermal)

        # Attribute slice telemetry to its section
        if t >= count_in_sec:
            cur_bar = int((t - count_in_sec) // bar_sec) + 1
            sec_i = bar_to_sec.get(cur_bar)
            if sec_i is not None:
                st = sec_stats[sec_i]
                st["slice_count"] += 1
                st["sum_level"] += gov_level
                if raw_thermal > st["peak_raw_thermal_5s"]:
                    st["peak_raw_thermal_5s"] = raw_thermal
                if gov_thermal > st["peak_governed_thermal_5s"]:
                    st["peak_governed_thermal_5s"] = gov_thermal

        if collect_frames:
            frames.append(
                SliceFrame(
                    slice_idx=s_idx,
                    tones=norm_tones,
                    level=gov_level,
                    gaussian_amp=gov_gauss,
                )
            )

    # Finalize section stats
    per_section_out: list[dict[str, Any]] = []
    for st in sec_stats:
        sc = max(st["slice_count"], 1)
        per_section_out.append(
            {
                "label": st["label"],
                "type": st["type"],
                "energy": st["energy"],
                "bar_start": st["bar_start"],
                "bar_end": st["bar_end"],
                "hit_count": st["hit_count"],
                "mean_level": round(st["sum_level"] / sc, 4),
                "peak_raw_thermal_5s": round(st["peak_raw_thermal_5s"], 4),
                "peak_governed_thermal_5s": round(st["peak_governed_thermal_5s"], 4),
            }
        )

    sorted_gov = sorted(gov_thermal_samples) if gov_thermal_samples else [0.0]
    p95_idx = min(len(sorted_gov) - 1, int(0.95 * len(sorted_gov)))
    mean_gov = sum(sorted_gov) / len(sorted_gov)

    voice_intro = score.get("voice_intro", {})
    voice_intro_est = 2.0 if voice_intro.get("enabled") else 0.0

    telemetry: dict[str, Any] = {
        "slug": score.get("meta", {}).get("slug", ""),
        "title": score.get("meta", {}).get("title", ""),
        "bpm": float(timing["bpm"]),
        "total_bars": int(timing["total_bars"]),
        "count_in_bars": int(timing.get("count_in_bars", 0)),
        "musical_duration_seconds": round(musical_duration, 3),
        "voice_intro_estimated_seconds": voice_intro_est,
        "total_estimated_seconds": round(musical_duration + voice_intro_est, 3),
        "render_duration_seconds": round(render_duration, 3),
        "slice_ms": SLICE_MS,
        "total_slices": num_slices,
        "effective_max_amp": round(master_amp, 4),
        "thermal_cap_5s": round(cap, 4),
        "effective_pvc_hz": pvc_tubes,
        "total_hits_expanded": len(events),
        "chokes_applied": chokes_applied,
        "buzz_throttled_taps": buzz_throttled_taps,
        "max_tones_observed": max_tones_observed,
        "max_weight_sum_observed": round(max_weight_sum_observed, 6),
        "peak_raw_thermal_5s": round(peak_raw_thermal, 4),
        "peak_governed_thermal_5s": round(peak_gov_thermal, 4),
        "mean_governed_thermal_5s": round(mean_gov, 4),
        "p95_governed_thermal_5s": round(sorted_gov[p95_idx], 4),
        "thermal_headroom": round(cap - peak_raw_thermal, 4),
        "warn_slices": warn_slices,
        "soft_duck_slices": soft_duck_slices,
        "hard_clamp_slices": hard_clamp_slices,
        "voice_counts": {k: v for k, v in voice_counts.items() if v > 0},
        "per_section": per_section_out,
    }
    return frames, telemetry


# ---------------------------------------------------------------------------
# Acoustic Twin WAV Synthesis (44.1 kHz, 16-bit signed mono PCM)
# ---------------------------------------------------------------------------


def _precompute_gaussian_pulse(n_max: int) -> list[float]:
    """Zero-mean bipolar Gaussian derivative transient centered at 1.2ms (sigma=0.45ms)."""
    out: list[float] = []
    t0 = 0.0012
    sigma = 0.00045
    inv_sigma = 1.0 / sigma
    # Peak of -u * exp(-0.5*u^2) is exp(-0.5) ~= 0.6065; scale by 1.6487 to normalize to [-1, 1]
    norm = 1.64872127
    for k in range(n_max):
        u = (k / SAMPLE_RATE - t0) * inv_sigma
        if abs(u) > 5.0:
            out.append(0.0)
        else:
            out.append(-u * math.exp(-0.5 * u * u) * norm)
    return out


def render_frames_to_wav(
    frames: list[SliceFrame],
    out_path: Path,
    glass_profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Render 4ms SliceFrames to 44.1 kHz 16-bit mono WAV with Glass Resonance EQ."""
    eq = GlassResponseEQ(glass_profile)
    num_frames = len(frames)
    total_samples = int(round(num_frames * SLICE_SEC * SAMPLE_RATE))

    pcm = array.array("h", [0]) * total_samples
    gauss_lut = _precompute_gaussian_pulse(200)
    phases: dict[tuple[int, int], float] = {}

    two_pi_over_sr = (2.0 * math.pi) / SAMPLE_RATE
    two_pi = 2.0 * math.pi
    cos_fn = math.cos
    sin_fn = math.sin
    tanh_fn = math.tanh

    # Overall acoustic twin output scale so 0.75 master_amp peaks cleanly around -1.5 dBFS
    out_gain = 0.92
    peak_abs = 0.0
    sum_sq = 0.0
    clipped = 0

    for idx, frame in enumerate(frames):
        s0 = int(round(idx * SLICE_SEC * SAMPLE_RATE))
        s1 = int(round((idx + 1) * SLICE_SEC * SAMPLE_RATE))
        if s1 > total_samples:
            s1 = total_samples
        n_samp = s1 - s0
        if n_samp <= 0:
            continue

        lvl = frame.level
        if lvl <= 1e-6 or not frame.tones:
            phases.clear()
            continue

        # Prepare active oscillators with phase continuity across slices
        active_keys: set[tuple[int, int]] = set()
        osc_params: list[tuple[float, float, float, float, float]] = []
        for key, hz, weight in frame.tones:
            active_keys.add(key)
            amp = lvl * weight * eq.gain(hz) * out_gain
            if amp <= 1e-6:
                continue
            w = hz * two_pi_over_sr
            ph0 = phases.get(key, 0.0)
            c0 = cos_fn(ph0)
            s0_v = sin_fn(ph0)
            dc = cos_fn(w)
            ds = sin_fn(w)
            osc_params.append((amp, c0, s0_v, dc, ds))
            phases[key] = (ph0 + w * n_samp) % two_pi

        # Drop stale phases from finished hits
        if len(phases) > len(active_keys):
            for dead_key in list(phases.keys()):
                if dead_key not in active_keys:
                    del phases[dead_key]

        # Mix slice into temporary float buffer
        buf = [0.0] * n_samp
        for amp, c, s, dc, ds in osc_params:
            for k in range(n_samp):
                buf[k] += amp * s
                c_next = c * dc - s * ds
                s = s * dc + c * ds
                c = c_next

        # Add zero-mean bipolar Gaussian transient pulse when active
        g_amp = frame.gaussian_amp * lvl * 0.42 * out_gain
        if g_amp > 1e-6:
            g_lim = min(n_samp, len(gauss_lut))
            for k in range(g_lim):
                buf[k] += g_amp * gauss_lut[k]

        # Transparent soft-ceiling safeguard + 16-bit PCM quantization
        for k in range(n_samp):
            val = buf[k]
            av = -val if val < 0.0 else val
            if av > 0.90:
                val = 0.90 * (1.0 if val >= 0.0 else -1.0) + 0.09 * tanh_fn(
                    (val - (0.90 if val >= 0.0 else -0.90)) / 0.09
                )
                av = -val if val < 0.0 else val
            if av > peak_abs:
                peak_abs = av
            sum_sq += val * val
            sample_i = int(round(val * 32767.0))
            if sample_i > 32767:
                sample_i = 32767
                clipped += 1
            elif sample_i < -32768:
                sample_i = -32768
                clipped += 1
            pcm[s0 + k] = sample_i

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(pcm.tobytes())

    rms = math.sqrt(sum_sq / max(total_samples, 1))
    peak_dbfs = 20.0 * math.log10(max(peak_abs, 1e-9))
    rms_dbfs = 20.0 * math.log10(max(rms, 1e-9))

    return {
        "wav_path": str(out_path),
        "sample_rate": SAMPLE_RATE,
        "channels": 1,
        "bit_depth": 16,
        "num_samples": total_samples,
        "wav_peak_abs": round(peak_abs, 5),
        "wav_peak_dbfs": round(peak_dbfs, 2),
        "wav_rms_dbfs": round(rms_dbfs, 2),
        "clipped_samples": clipped,
    }


def render_score_to_wav(
    score: dict[str, Any],
    out_path: Path,
    glass_profile: dict[str, Any] | None = None,
    cli_max_amp: float = 0.75,
) -> dict[str, Any]:
    """End-to-end score -> 4ms simulation -> 44.1 kHz WAV + combined telemetry."""
    frames, telemetry = simulate_score(
        score, glass_profile=glass_profile, cli_max_amp=cli_max_amp, collect_frames=True
    )
    audio_stats = render_frames_to_wav(frames, out_path, glass_profile=glass_profile)
    telemetry["audio"] = audio_stats
    return telemetry


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Render a trackpad-solo JSON score to an acoustic twin 44.1 kHz mono WAV."
    )
    parser.add_argument("score", type=Path, help="Path to score JSON file")
    parser.add_argument("--out", required=True, type=Path, help="Output WAV path")
    parser.add_argument(
        "--glass",
        type=Path,
        default=None,
        help="Optional glass_profile.json (falls back to presets/default_glass_profile.json)",
    )
    parser.add_argument(
        "--max-amp",
        type=float,
        default=0.75,
        help="Master amplitude cap (default 0.75, hard clamped <= 0.85)",
    )
    parser.add_argument(
        "--telemetry",
        type=Path,
        default=None,
        help="Optional path to write JSON telemetry summary",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if not args.score.is_file():
        print(f"ERROR: score file not found: {args.score}", file=sys.stderr)
        return 2

    with args.score.open("r", encoding="utf-8") as fh:
        score = json.load(fh)

    glass_profile = load_glass_profile(args.glass)
    telemetry = render_score_to_wav(
        score,
        out_path=args.out,
        glass_profile=glass_profile,
        cli_max_amp=args.max_amp,
    )

    if args.telemetry is not None:
        args.telemetry.parent.mkdir(parents=True, exist_ok=True)
        with args.telemetry.open("w", encoding="utf-8") as fh:
            json.dump(telemetry, fh, indent=2)
            fh.write("\n")

    audio = telemetry["audio"]
    print(
        f"Rendered {telemetry['slug']} ({telemetry['musical_duration_seconds']:.2f}s @ "
        f"{telemetry['bpm']:.0f} BPM) -> {args.out}\n"
        f"  Audio: peak={audio['wav_peak_dbfs']:.1f} dBFS, rms={audio['wav_rms_dbfs']:.1f} dBFS, "
        f"clipped={audio['clipped_samples']}\n"
        f"  Thermal 5s: raw_peak={telemetry['peak_raw_thermal_5s']:.3f}, "
        f"gov_peak={telemetry['peak_governed_thermal_5s']:.3f} / cap={telemetry['thermal_cap_5s']:.2f} "
        f"(headroom={telemetry['thermal_headroom']:.3f}, soft_ducks={telemetry['soft_duck_slices']}, "
        f"hard_clamps={telemetry['hard_clamp_slices']})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
