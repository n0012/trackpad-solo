#!/usr/bin/env python3
"""Unit & integration test suite for the trackpad-drum-solo Python engine.

Validates:
  - schema/solo.schema.json (19 voices: 12 percussion + 6 PVC tubes + 1 crystalline bell) & presets/_manifest.json
  - All 5 built-in musical presets (schema, dramaturgy, thermal headroom, musicality)
  - Schema & dramaturgy rejection rules in tools/verify_score.py
  - Issue #15 thermal governor edge cases (soft ducking, hard cool-gap clamp, buzz throttling, 6-tone cap)
  - hat_closed -> hat_open choke physics & zero-bend crystalline bell synthesis
  - Rudiment expansion (single, flam, drag, double, buzz) & swing
  - Glass profile retuning (--glass dead-spot dodge, peak pull, glass_calibrated mode)
  - Non-silent, non-clipping 44.1 kHz 16-bit mono WAV synthesis for all 5 presets
"""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
PRESETS_DIR = REPO_ROOT / "presets"
SCHEMA_PATH = REPO_ROOT / "schema" / "solo.schema.json"
DEFAULT_GLASS_PATH = PRESETS_DIR / "default_glass_profile.json"
MANIFEST_PATH = PRESETS_DIR / "_manifest.json"

if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import render_wav  # noqa: E402
import verify_score  # noqa: E402


def _make_minimal_score(
    *,
    bpm: float = 120.0,
    total_bars: int = 4,
    count_in_bars: int = 0,
    hits: list[dict[str, Any]] | None = None,
    max_amp: float = 0.75,
    max_rolling_duty_5s: float = 0.55,
    swing: float = 0.0,
) -> dict[str, Any]:
    """Create a valid minimal 4-bar score fixture for targeted unit tests."""
    if hits is None:
        hits = [
            {"step": 0, "voice": "kick", "vel": 0.9},
            {"step": 4, "voice": "snare", "vel": 0.85},
            {"step": 8, "voice": "kick", "vel": 0.88},
            {"step": 12, "voice": "snare", "vel": 0.85},
        ]
    return {
        "schema_version": "1.0",
        "meta": {
            "slug": "unit-test-fixture",
            "title": "Unit Test Fixture",
            "style": "Test Groove",
            "description": "Minimal valid test fixture for engine verification.",
            "director_notes": "Keep steady time.",
        },
        "timing": {
            "bpm": bpm,
            "time_signature": "4/4",
            "swing": swing,
            "count_in_bars": count_in_bars,
            "total_bars": total_bars,
        },
        "safety": {
            "max_amp": max_amp,
            "max_duration_seconds": 60.0,
            "max_rolling_duty_5s": max_rolling_duty_5s,
        },
        "voice_intro": {
            "enabled": False,
            "text": "",
            "voice": "Daniel",
            "amp": 0.60,
        },
        "pvc_tuning": {
            "scale_name": "D Minor Pentatonic",
            "tubes_hz": [293.66, 349.23, 392.0, 440.0, 523.25, 587.33],
        },
        "structure": [
            {
                "bar_start": 1,
                "bar_end": total_bars + 1,
                "type": "groove",
                "label": "Test Groove",
                "drum_feel": "backbeat",
                "energy": 3,
                "director_notes": "Fixture groove section.",
            }
        ],
        "hook_bars": [1, min(total_bars, 4)],
        "patterns": {
            "bar_pat": {
                "bars": 1,
                "hits": hits,
            }
        },
        "arrangement": [{"bar": b, "pattern": "bar_pat"} for b in range(1, total_bars + 1)],
    }


class TestSchemaAndManifest(unittest.TestCase):
    def test_schema_file_contract(self) -> None:
        self.assertTrue(SCHEMA_PATH.is_file())
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        self.assertEqual(schema["properties"]["schema_version"]["const"], "1.0")
        voice_enum = (
            schema["properties"]["patterns"]["additionalProperties"]["properties"]["hits"]["items"]
            ["properties"]["voice"]["enum"]
        )
        self.assertEqual(len(voice_enum), 19)
        self.assertIn("bell", voice_enum)
        self.assertEqual(set(voice_enum), set(render_wav.VOICE_IDS))
        self.assertEqual(
            schema["properties"]["safety"]["properties"]["max_amp"]["maximum"], 0.85
        )
        self.assertEqual(
            schema["properties"]["safety"]["properties"]["max_rolling_duty_5s"]["maximum"], 0.60
        )

    def test_default_glass_profile_valid(self) -> None:
        self.assertTrue(DEFAULT_GLASS_PATH.is_file())
        profile = json.loads(DEFAULT_GLASS_PATH.read_text(encoding="utf-8"))
        errors = verify_score.validate_glass_profile(profile)
        self.assertEqual(errors, [])
        self.assertEqual(len(profile["response_db"]), 32)
        self.assertEqual(len(profile["recommended_pvc_hz"]), 6)

    def test_manifest_lists_all_five_presets(self) -> None:
        self.assertTrue(MANIFEST_PATH.is_file())
        manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        self.assertEqual(manifest["default_demo_slug"], "carol-of-the-bells")
        slugs = [p["slug"] for p in manifest["presets"]]
        self.assertEqual(
            slugs,
            [
                "carol-of-the-bells",
                "jingle-bells",
                "we-wish-you-a-merry-christmas",
                "silver-bells",
                "blue-man-glass",
            ],
        )
        for entry in manifest["presets"]:
            preset_path = PRESETS_DIR / entry["file"]
            self.assertTrue(preset_path.is_file(), f"Missing preset file: {preset_path}")
            score = json.loads(preset_path.read_text(encoding="utf-8"))
            self.assertEqual(score["meta"]["slug"], entry["slug"])
            self.assertEqual(score["meta"]["title"], entry["title"])
            self.assertEqual(score["meta"]["style"], entry["style"])
            self.assertEqual(score["timing"]["bpm"], entry["bpm"])
            self.assertEqual(score["timing"]["total_bars"], entry["total_bars"])


class TestPresetsVerificationAndMusicality(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.glass = render_wav.load_glass_profile(DEFAULT_GLASS_PATH)
        cls.manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))

    def _assert_preset_healthy(
        self,
        filename: str,
        expected_bpm: float,
        *,
        require_choke: bool | None = None,
        max_breakdown_ratio: float = 0.70,
    ) -> dict[str, Any]:
        path = PRESETS_DIR / filename
        score = json.loads(path.read_text(encoding="utf-8"))
        report = verify_score.verify_score(score, glass_profile=self.glass)
        self.assertTrue(report["ok"], f"{filename} failed verification: {report['errors']}")
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["warnings"], [], f"Unexpected warnings in {filename}: {report['warnings']}")

        telem = report["telemetry"]
        self.assertEqual(telem["bpm"], expected_bpm)
        self.assertLessEqual(telem["musical_duration_seconds"], 60.0)
        self.assertLessEqual(telem["total_estimated_seconds"], 60.0)
        self.assertLessEqual(telem["max_tones_observed"], 6)
        self.assertLessEqual(telem["max_weight_sum_observed"], 1.0001)
        self.assertLess(telem["peak_raw_thermal_5s"], 0.35, "Expected green thermal zone")
        self.assertGreaterEqual(telem["thermal_headroom"], 0.20)
        self.assertEqual(telem["soft_duck_slices"], 0)
        self.assertEqual(telem["hard_clamp_slices"], 0)

        voices_used = set(telem["voice_counts"].keys())
        should_choke = (
            require_choke
            if require_choke is not None
            else ("hat_open" in voices_used and "hat_closed" in voices_used)
        )
        if should_choke:
            self.assertGreaterEqual(telem["chokes_applied"], 1, f"{filename} should demonstrate hat choke")

        # Confirm dramatic breakdown cooldown contrast vs climax
        breakdowns = [s for s in telem["per_section"] if s["type"] == "breakdown"]
        climaxes = [s for s in telem["per_section"] if s["type"] == "climax"]
        self.assertEqual(len(climaxes), 1)
        self.assertGreaterEqual(len(breakdowns), 1)
        self.assertLess(
            breakdowns[0]["mean_level"],
            climaxes[0]["mean_level"] * max_breakdown_ratio,
            f"{filename} breakdown should drop clearly below climax level",
        )
        return score

    def test_all_manifest_presets_verify_and_healthy(self) -> None:
        for entry in self.manifest["presets"]:
            with self.subTest(slug=entry["slug"]):
                self._assert_preset_healthy(entry["file"], float(entry["bpm"]))

    def test_carol_of_the_bells_preset(self) -> None:
        score = self._assert_preset_healthy(
            "carol-of-the-bells.json", 120.0, require_choke=True, max_breakdown_ratio=0.50
        )
        self.assertEqual(score["timing"]["swing"], 0.0)
        all_hits = [h for p in score["patterns"].values() for h in p["hits"]]
        bell_hits = [h for h in all_hits if h["voice"] == "bell"]
        self.assertGreaterEqual(len(bell_hits), 100)
        steps_mod8 = {round(h["step"] % 8.0, 2) for h in bell_hits}
        self.assertTrue({0.0, 2.67, 4.0, 5.33}.issubset(steps_mod8))
        self.assertTrue(any(h.get("hz") == 783.99 for h in bell_hits))

    def test_jingle_bells_preset(self) -> None:
        score = self._assert_preset_healthy(
            "jingle-bells.json", 132.0, require_choke=True, max_breakdown_ratio=0.50
        )
        all_hits = [h for p in score["patterns"].values() for h in p["hits"]]
        bell_hits = [h for h in all_hits if h["voice"] == "bell"]
        self.assertGreaterEqual(len(bell_hits), 45)
        bell_hz = {round(float(h["hz"]), 2) for h in bell_hits if "hz" in h}
        self.assertTrue({523.25, 587.33, 659.25, 698.46, 783.99}.issubset(bell_hz))

    def test_we_wish_you_a_merry_christmas_preset(self) -> None:
        score = self._assert_preset_healthy(
            "we-wish-you-a-merry-christmas.json", 96.0, require_choke=True, max_breakdown_ratio=0.65
        )
        self.assertEqual(score["timing"]["swing"], 0.0)
        self.assertEqual(score["timing"]["count_in_bars"], 0)
        self.assertFalse(score["voice_intro"]["enabled"])

        # Act 1 opening chorus MUST be 100% pure crystalline bell choir
        intro_pat = score["patterns"][score["arrangement"][0]["pattern"]]
        self.assertGreaterEqual(len(intro_pat["hits"]), 30)
        self.assertEqual({h["voice"] for h in intro_pat["hits"]}, {"bell"})

        all_hits = [h for p in score["patterns"].values() for h in p["hits"]]
        bell_hits = [h for h in all_hits if h["voice"] == "bell"]
        self.assertGreaterEqual(len(bell_hits), 80)
        bell_hz = [round(float(h["hz"]), 2) for h in bell_hits if "hz" in h]
        self.assertTrue(all(392.0 <= hz <= 1046.5 for hz in bell_hz))
        self.assertTrue(
            {392.0, 440.0, 493.88, 523.25, 587.33, 659.25, 698.46, 783.99, 1046.5}.issubset(set(bell_hz))
        )

    def test_silver_bells_preset(self) -> None:
        score = self._assert_preset_healthy(
            "silver-bells.json", 90.0, require_choke=True, max_breakdown_ratio=0.50
        )
        self.assertEqual(score["timing"]["swing"], 0.0)
        all_hits = [h for p in score["patterns"].values() for h in p["hits"]]
        bell_hits = [h for h in all_hits if h["voice"] == "bell"]
        self.assertGreaterEqual(len(bell_hits), 80)
        bell_hz = [round(float(h["hz"]), 2) for h in bell_hits if "hz" in h]
        self.assertTrue(all(392.0 <= hz <= 1046.5 for hz in bell_hz))
        self.assertTrue(
            {440.0, 466.16, 523.25, 587.33, 659.25, 698.46, 783.99, 880.0, 1046.5}.issubset(set(bell_hz))
        )
        steps_mod8 = {round(h["step"] % 8.0, 2) for h in bell_hits}
        self.assertTrue({0.0, 2.67, 5.33}.issubset(steps_mod8))

    def test_blue_man_glass_preset(self) -> None:
        score = self._assert_preset_healthy("blue-man-glass.json", 124.0, require_choke=True, max_breakdown_ratio=0.50)
        # Confirm ghost notes, all 6 PVC tubes, and multiple rudiments exist
        all_hits = [h for p in score["patterns"].values() for h in p["hits"]]
        voices_used = {h["voice"] for h in all_hits}
        for i in range(1, 7):
            self.assertIn(f"pvc_{i}", voices_used)
        ghosts = [h for h in all_hits if h["voice"] == "snare" and h["vel"] <= 0.35]
        self.assertGreaterEqual(len(ghosts), 6)
        rudiments_used = {h.get("rudiment", "single") for h in all_hits}
        self.assertTrue({"flam", "drag", "double", "buzz"}.issubset(rudiments_used))

    def test_verify_cli_json_output(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                str(TOOLS_DIR / "verify_score.py"),
                str(PRESETS_DIR / "carol-of-the-bells.json"),
                "--glass",
                str(DEFAULT_GLASS_PATH),
                "--json",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["telemetry"]["slug"], "carol-of-the-bells")


class TestValidationRejections(unittest.TestCase):
    def test_rejects_unknown_voice(self) -> None:
        score = _make_minimal_score(hits=[{"step": 0, "voice": "marimba", "vel": 0.8}])
        rep = verify_score.verify_score(score)
        self.assertFalse(rep["ok"])
        self.assertTrue(any("unknown voice" in e for e in rep["errors"]))

    def test_rejects_arrangement_gap_and_overlap(self) -> None:
        score = _make_minimal_score(total_bars=4)
        score["arrangement"] = [
            {"bar": 1, "pattern": "bar_pat"},
            {"bar": 1, "pattern": "bar_pat"},
            {"bar": 3, "pattern": "bar_pat"},
            {"bar": 4, "pattern": "bar_pat"},
        ]
        rep = verify_score.verify_score(score)
        self.assertFalse(rep["ok"])
        self.assertTrue(any("overlapped" in e for e in rep["errors"]))
        self.assertTrue(any("uncovered" in e for e in rep["errors"]))

    def test_rejects_non_contiguous_structure(self) -> None:
        score = _make_minimal_score(total_bars=4)
        score["structure"] = [
            {
                "bar_start": 1,
                "bar_end": 3,
                "type": "intro",
                "label": "Intro",
                "drum_feel": "kick_only",
                "energy": 2,
                "director_notes": "Part 1",
            },
            {
                "bar_start": 4,
                "bar_end": 5,
                "type": "outro",
                "label": "Outro",
                "drum_feel": "breakdown",
                "energy": 2,
                "director_notes": "Part 2",
            },
        ]
        rep = verify_score.verify_score(score)
        self.assertFalse(rep["ok"])
        self.assertTrue(any("non-contiguous" in e for e in rep["errors"]))

    def test_rejects_duration_over_60s(self) -> None:
        # 32 bars at 96 BPM = 32 * 2.5s = 80s > 60s
        score = _make_minimal_score(bpm=96.0, total_bars=32)
        score["structure"] = [
            {
                "bar_start": 1,
                "bar_end": 17,
                "type": "groove",
                "label": "Long Groove",
                "drum_feel": "backbeat",
                "energy": 3,
                "director_notes": "Too long",
            },
            {
                "bar_start": 17,
                "bar_end": 33,
                "type": "breakdown",
                "label": "Cooldown",
                "drum_feel": "breakdown",
                "energy": 1,
                "director_notes": "Cool",
            },
        ]
        rep = verify_score.verify_score(score)
        self.assertFalse(rep["ok"])
        self.assertTrue(any("duration:" in e for e in rep["errors"]))

    def test_rejects_multiple_energy_5_climaxes(self) -> None:
        score = _make_minimal_score(total_bars=4)
        score["structure"] = [
            {
                "bar_start": 1,
                "bar_end": 3,
                "type": "climax",
                "label": "Climax 1",
                "drum_feel": "rudiment_roll",
                "energy": 5,
                "director_notes": "First peak",
            },
            {
                "bar_start": 3,
                "bar_end": 5,
                "type": "climax",
                "label": "Climax 2",
                "drum_feel": "four_on_floor",
                "energy": 5,
                "director_notes": "Second peak",
            },
        ]
        rep = verify_score.verify_score(score)
        self.assertFalse(rep["ok"])
        self.assertTrue(any("SINGLE climax" in e for e in rep["errors"]))

    def test_rejects_16_bars_without_breakdown_cooldown(self) -> None:
        score = _make_minimal_score(bpm=140.0, total_bars=16)
        score["structure"] = [
            {
                "bar_start": 1,
                "bar_end": 9,
                "type": "groove",
                "label": "Groove",
                "drum_feel": "backbeat",
                "energy": 3,
                "director_notes": "No rest",
            },
            {
                "bar_start": 9,
                "bar_end": 17,
                "type": "build",
                "label": "Build",
                "drum_feel": "four_on_floor",
                "energy": 4,
                "director_notes": "Still no rest",
            },
        ]
        rep = verify_score.verify_score(score)
        self.assertFalse(rep["ok"])
        self.assertTrue(any("cooldown section" in e for e in rep["errors"]))

    def test_rejects_amp_above_hard_ceiling(self) -> None:
        score = _make_minimal_score(max_amp=0.95)
        rep = verify_score.verify_score(score)
        self.assertFalse(rep["ok"])
        self.assertTrue(any("safety.max_amp" in e for e in rep["errors"]))


class TestThermalGovernorChokeRudimentsAndGlass(unittest.TestCase):
    def test_thermal_governor_torture_ducks_and_clamps(self) -> None:
        # Deliberately dense continuous wall of overlapping voices at max allowed 0.85 amp
        wall_hits: list[dict[str, Any]] = []
        for step in range(16):
            wall_hits.append({"step": step, "voice": "crash", "vel": 1.0, "dur_ms": 500})
            wall_hits.append({"step": step, "voice": "sub_kick", "vel": 1.0, "dur_ms": 300})
            wall_hits.append({"step": step, "voice": "pvc_6", "vel": 1.0, "dur_ms": 300})
            if step % 2 == 0:
                wall_hits.append({"step": step, "voice": "snare", "vel": 0.9, "rudiment": "buzz"})

        score = _make_minimal_score(
            bpm=120.0,
            total_bars=8,
            hits=wall_hits,
            max_amp=0.85,
            max_rolling_duty_5s=0.55,
        )
        # verify_score MUST reject it for exceeding the 5s rolling thermal cap
        rep = verify_score.verify_score(score)
        self.assertFalse(rep["ok"])
        self.assertTrue(any("thermal:" in e for e in rep["errors"]))

        # Runtime governor MUST actively engage soft ducking, hard clamp, buzz throttling, and 6-tone cap
        _, telem = render_wav.simulate_score(score, cli_max_amp=0.85, collect_frames=False)
        self.assertEqual(telem["max_tones_observed"], 6)
        self.assertLessEqual(telem["max_weight_sum_observed"], 1.0001)
        self.assertGreater(telem["peak_raw_thermal_5s"], 0.60)
        self.assertGreater(telem["soft_duck_slices"], 0)
        self.assertGreater(telem["hard_clamp_slices"], 0)
        self.assertGreater(telem["buzz_throttled_taps"], 0)
        self.assertLess(telem["peak_governed_thermal_5s"], telem["peak_raw_thermal_5s"])

    def test_thermal_governor_strict_low_cap_no_inversion(self) -> None:
        # Strict cap < 0.43 (0.20) must keep soft_start (0.17) < release (0.184) < cap (0.20)
        # even when raw thermal stays well below 0.35 (normal warn threshold).
        hits: list[dict[str, Any]] = []
        for s in range(0, 16, 2):
            hits.append({"step": s, "voice": "crash", "vel": 0.9, "dur_ms": 380})
            hits.append({"step": s, "voice": "sub_kick", "vel": 0.9, "dur_ms": 260})
        score = _make_minimal_score(
            bpm=120.0,
            total_bars=8,
            hits=hits,
            max_amp=0.75,
            max_rolling_duty_5s=0.20,
        )
        _, telem = render_wav.simulate_score(score, cli_max_amp=0.75, collect_frames=False)
        self.assertGreater(telem["peak_raw_thermal_5s"], 0.22)
        self.assertLess(telem["peak_raw_thermal_5s"], 0.45)
        self.assertGreater(telem["soft_duck_slices"], 0)
        self.assertGreater(telem["hard_clamp_slices"], 0)
        self.assertLess(telem["peak_governed_thermal_5s"], telem["peak_raw_thermal_5s"])

    def test_hat_closed_chokes_hat_open(self) -> None:
        # Unchoked: hat_open at step 0 (t=0.0s) ringing for 320ms
        unchoked = _make_minimal_score(
            bpm=120.0,
            total_bars=4,
            hits=[{"step": 0, "voice": "hat_open", "vel": 0.9, "dur_ms": 320}],
        )
        # Keep only bar 1 active
        unchoked["patterns"]["empty"] = {"bars": 1, "hits": []}
        unchoked["arrangement"] = [
            {"bar": 1, "pattern": "bar_pat"},
            {"bar": 2, "pattern": "empty"},
            {"bar": 3, "pattern": "empty"},
            {"bar": 4, "pattern": "empty"},
        ]

        choked = copy.deepcopy(unchoked)
        # Add hat_closed at step 1 (t=0.125s = 125ms, dur=48ms -> done by 173ms)
        choked["patterns"]["bar_pat"]["hits"].append(
            {"step": 1, "voice": "hat_closed", "vel": 0.8}
        )

        frames_u, telem_u = render_wav.simulate_score(unchoked, collect_frames=True)
        frames_c, telem_c = render_wav.simulate_score(choked, collect_frames=True)

        self.assertEqual(telem_u["chokes_applied"], 0)
        self.assertEqual(telem_c["chokes_applied"], 1)

        # Check slices between t=0.200s (slice 50) and t=0.300s (slice 75):
        # Unchoked hat_open is still ringing; choked hat_open + hat_closed are completely silent!
        unchoked_tail = sum(f.level for f in frames_u[50:75])
        choked_tail = sum(f.level for f in frames_c[50:75])
        self.assertGreater(unchoked_tail, 0.5)
        self.assertAlmostEqual(choked_tail, 0.0, places=6)

    def test_rudiment_expansion_timings_and_velocities(self) -> None:
        # Place each rudiment on a distinct beat at 120 BPM (1 beat = 0.5s)
        hits = [
            {"step": 0, "voice": "snare", "vel": 0.8, "rudiment": "flam"},  # t=0 -> grace clamped >= 0
            {"step": 4, "voice": "snare", "vel": 0.8, "rudiment": "flam"},  # t=0.500 -> 0.482, 0.500
            {"step": 8, "voice": "snare", "vel": 0.8, "rudiment": "drag"},  # t=1.000 -> 0.964, 0.982, 1.000
            {"step": 12, "voice": "snare", "vel": 0.8, "rudiment": "double"},  # t=1.500 -> 1.500, 1.532
            {"step": 16, "voice": "snare", "vel": 0.8, "rudiment": "buzz"},  # t=2.000 -> 2.000, 2.020, 2.040, 2.060
        ]
        score = _make_minimal_score(bpm=120.0, total_bars=4, hits=[])
        score["patterns"] = {
            "two_bar": {"bars": 2, "hits": hits},
            "empty": {"bars": 2, "hits": []},
        }
        score["arrangement"] = [
            {"bar": 1, "pattern": "two_bar"},
            {"bar": 3, "pattern": "empty"},
        ]
        events, _, _ = render_wav.expand_score_events(score)
        # 2 + 2 + 3 + 2 + 4 = 13 expanded taps
        self.assertEqual(len(events), 13)
        self.assertGreaterEqual(min(ev.t for ev in events), 0.0)

        # Verify flam at t=0.500s
        flam_taps = [ev for ev in events if 0.45 <= ev.t <= 0.52]
        self.assertEqual(len(flam_taps), 2)
        self.assertAlmostEqual(flam_taps[0].t, 0.482, places=4)
        self.assertAlmostEqual(flam_taps[1].t, 0.500, places=4)
        self.assertAlmostEqual(flam_taps[0].vel / flam_taps[1].vel, 0.45, places=3)

        # Verify drag at t=1.000s
        drag_taps = [ev for ev in events if 0.95 <= ev.t <= 1.02]
        self.assertEqual(len(drag_taps), 3)
        self.assertAlmostEqual(drag_taps[0].t, 0.964, places=4)
        self.assertAlmostEqual(drag_taps[1].t, 0.982, places=4)
        self.assertAlmostEqual(drag_taps[2].t, 1.000, places=4)

        # Verify double at t=1.500s
        dbl_taps = [ev for ev in events if 1.49 <= ev.t <= 1.56]
        self.assertEqual(len(dbl_taps), 2)
        self.assertAlmostEqual(dbl_taps[1].t - dbl_taps[0].t, 0.032, places=4)

        # Verify buzz at t=2.000s (last 2 taps flagged is_buzz_tail=True)
        buzz_taps = [ev for ev in events if 1.99 <= ev.t <= 2.10]
        self.assertEqual(len(buzz_taps), 4)
        self.assertEqual([ev.is_buzz_tail for ev in buzz_taps], [False, False, True, True])
        self.assertAlmostEqual(buzz_taps[3].t - buzz_taps[0].t, 0.060, places=4)

    def test_glass_profile_retuning(self) -> None:
        glass = render_wav.load_glass_profile(DEFAULT_GLASS_PATH)
        assert glass is not None

        # Tube 0 placed right on dead spot 196.0 Hz -> must dodge away
        score = _make_minimal_score()
        score["pvc_tuning"]["tubes_hz"] = [196.0, 345.0, 392.0, 440.0, 523.25, 587.33]
        tuned = render_wav.resolve_pvc_tubes(score, glass)
        self.assertNotAlmostEqual(tuned[0], 196.0, delta=3.0)
        # Tube 1 (345.0 Hz) is within 4% of peak 349.23 Hz -> pulled gently upward
        self.assertGreater(tuned[1], 345.0)
        self.assertLessEqual(tuned[1], 349.23)

        # Direct glass_calibrated mode uses recommended_pvc_hz directly
        score["pvc_tuning"]["scale_name"] = "glass_calibrated"
        calibrated = render_wav.resolve_pvc_tubes(score, glass)
        self.assertEqual(calibrated, [round(x, 2) for x in glass["recommended_pvc_hz"]])

    def test_bell_voice_synthesis_zero_pitch_bend(self) -> None:
        # Verify exact zero-bend bell harmonics, attack shimmer (<10ms), Gaussian tap (<4ms), and 3950 Hz cap
        ev = render_wav.ExpandedEvent(0, 0.0, 0.32, "bell", 0.85, 659.25, 1, 0)
        t_attack, g_attack = render_wav.synthesize_voice_slice(ev, 0.002, 0, render_wav.DEFAULT_PVC_HZ)
        t_sustain, g_sustain = render_wav.synthesize_voice_slice(ev, 0.080, 20, render_wav.DEFAULT_PVC_HZ)

        self.assertEqual(len(t_attack), 4)
        self.assertAlmostEqual(g_attack, 0.18 * 0.85, places=6)
        self.assertEqual(len(t_sustain), 3)
        self.assertEqual(g_sustain, 0.0)

        # Fundamental and overtones MUST NOT pitch-bend between attack and sustain
        self.assertAlmostEqual(t_attack[0][1], 659.25, places=4)
        self.assertAlmostEqual(t_sustain[0][1], 659.25, places=4)
        self.assertAlmostEqual(t_attack[1][1], 1318.50, places=4)
        self.assertAlmostEqual(t_attack[2][1], 659.25 * 2.756, places=2)
        self.assertAlmostEqual(t_attack[3][1], 2637.00, places=4)

        # High bell (C6 = 1046.50 Hz) clamps 4x shimmer cleanly at 3950.0 Hz
        ev_high = render_wav.ExpandedEvent(1, 0.0, 0.32, "bell", 0.90, 1046.50, 1, 0)
        t_high, _ = render_wav.synthesize_voice_slice(ev_high, 0.0, 0, render_wav.DEFAULT_PVC_HZ)
        self.assertLessEqual(max(hz for _, hz, _ in t_high), 3950.0)


class TestWavSynthesisEndToEnd(unittest.TestCase):
    def test_render_all_manifest_presets_to_wav(self) -> None:
        manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        entries = manifest["presets"]
        self.assertEqual(len(entries), 5)

        env_dir = os.environ.get("TDS_RENDER_OUT_DIR")
        tmp_ctx = None if env_dir else tempfile.TemporaryDirectory(prefix="tds_renders_")
        out_dir = Path(env_dir) if env_dir else Path(tmp_ctx.name)  # type: ignore[union-attr]
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            for entry in entries:
                slug = entry["slug"]
                score_path = PRESETS_DIR / entry["file"]
                wav_path = out_dir / f"{slug}.wav"
                telem_path = out_dir / f"{slug}.telemetry.json"

                proc = subprocess.run(
                    [
                        sys.executable,
                        str(TOOLS_DIR / "render_wav.py"),
                        str(score_path),
                        "--glass",
                        str(DEFAULT_GLASS_PATH),
                        "--out",
                        str(wav_path),
                        "--max-amp",
                        "0.75",
                        "--telemetry",
                        str(telem_path),
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, f"render_wav failed for {slug}: {proc.stderr}")
                self.assertTrue(wav_path.is_file())
                self.assertTrue(telem_path.is_file())

                with wave.open(str(wav_path), "rb") as wf:
                    self.assertEqual(wf.getnchannels(), 1)
                    self.assertEqual(wf.getsampwidth(), 2)
                    self.assertEqual(wf.getframerate(), 44100)
                    duration_s = wf.getnframes() / float(wf.getframerate())
                    self.assertGreaterEqual(duration_s, 28.0)
                    self.assertLess(duration_s, 60.0)

                telem = json.loads(telem_path.read_text(encoding="utf-8"))
                audio = telem["audio"]
                self.assertEqual(audio["clipped_samples"], 0)
                self.assertGreater(audio["wav_peak_abs"], 0.25, f"{slug} WAV is too quiet/silent")
                self.assertLess(audio["wav_peak_abs"], 0.999, f"{slug} WAV clipped")
                self.assertGreater(audio["wav_rms_dbfs"], -32.0, f"{slug} WAV RMS too low")
        finally:
            if tmp_ctx is not None:
                tmp_ctx.cleanup()


if __name__ == "__main__":
    unittest.main(verbosity=2)
