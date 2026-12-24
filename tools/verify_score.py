#!/usr/bin/env python3
"""Deterministic schema, dramaturgy, and Issue #15 thermal validator for trackpad-solo.

Pure Python 3.11+ standard-library validator. Enforces:
  - Strict JSON schema compliance (matching schema/solo.schema.json, 19 voices: 12 percussion + 6 PVC tubes + 1 crystalline bell)
  - Contiguous structure coverage over bars 1..(total_bars + 1)
  - Contiguous, non-overlapping arrangement coverage over bars 1..total_bars
  - Hard duration limit <= min(safety.max_duration_seconds, 60.0) seconds
  - Max 6 sine tones per 4ms slice & normalized tone-weight sum <= 1.0
  - Rolling 5.0-second thermal load <= safety.max_rolling_duty_5s (<= 0.60)
  - Single energy=5 climax section rule
  - Mandatory breakdown / low-energy (<= 2) cooldown section when total_bars >= 16

CLI:
  python3 tools/verify_score.py <score.json> [--glass <glass_profile.json>] [--json]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

# Allow running directly as `python3 tools/verify_score.py` or importing as `tools.verify_score`
_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

from render_wav import (  # noqa: E402
    HARD_AMP_CEILING,
    HARD_DUTY_CEILING,
    MAX_AUDIBLE_HZ,
    MAX_TONES_PER_SLICE,
    MIN_AUDIBLE_HZ,
    THERMAL_WARN_THRESHOLD,
    VOICE_ID_SET,
    load_glass_profile,
    simulate_score,
)

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")

SECTION_TYPES = frozenset(
    {"intro", "groove", "pvc_theme", "breakdown", "build", "climax", "outro"}
)
DRUM_FEELS = frozenset(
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
RUDIMENTS = frozenset({"single", "flam", "drag", "buzz", "double"})

MAX_SCORE_DURATION_HARD_S = 60.0


def _is_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _is_num(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def _check_keys(
    obj: Any,
    path: str,
    required: set[str],
    optional: set[str],
    errors: list[str],
) -> bool:
    if not isinstance(obj, dict):
        errors.append(f"{path}: expected object, got {type(obj).__name__}")
        return False
    allowed = required | optional
    missing = sorted(required - set(obj.keys()))
    extra = sorted(set(obj.keys()) - allowed)
    if missing:
        errors.append(f"{path}: missing required key(s): {', '.join(missing)}")
    if extra:
        errors.append(f"{path}: unexpected key(s): {', '.join(extra)}")
    return not missing


def validate_glass_profile(profile: Any) -> list[str]:
    """Validate optional glass_profile.json structure."""
    errors: list[str] = []
    req = {
        "schema_version",
        "device_model",
        "measured_at",
        "sweep_amp",
        "peaks_hz",
        "dead_spots_hz",
        "recommended_pvc_hz",
        "response_db",
    }
    if not _check_keys(profile, "glass_profile", req, set(), errors):
        return errors
    if profile["schema_version"] != "1.0":
        errors.append(f"glass_profile.schema_version: expected '1.0', got {profile['schema_version']!r}")
    if not isinstance(profile["device_model"], str) or not profile["device_model"].strip():
        errors.append("glass_profile.device_model: must be a non-empty string")
    if not isinstance(profile["measured_at"], str) or not profile["measured_at"].strip():
        errors.append("glass_profile.measured_at: must be a non-empty string")
    if not _is_num(profile["sweep_amp"]) or not (0.05 <= float(profile["sweep_amp"]) <= 0.85):
        errors.append("glass_profile.sweep_amp: must be a number in [0.05, 0.85]")
    rec = profile["recommended_pvc_hz"]
    if not isinstance(rec, list) or len(rec) != 6 or not all(_is_num(x) and 180.0 <= float(x) <= 1800.0 for x in rec):
        errors.append("glass_profile.recommended_pvc_hz: must be an array of 6 numbers in [180, 1800]")
    for list_key in ("peaks_hz", "dead_spots_hz"):
        vals = profile[list_key]
        if not isinstance(vals, list) or not all(_is_num(x) and 80.0 <= float(x) <= 5000.0 for x in vals):
            errors.append(f"glass_profile.{list_key}: must be an array of valid Hz numbers")
    resp = profile["response_db"]
    if not isinstance(resp, list) or len(resp) < 2:
        errors.append("glass_profile.response_db: must be an array of at least 2 {hz, db} entries")
    else:
        for i, row in enumerate(resp):
            if not isinstance(row, dict) or not _is_num(row.get("hz")) or not _is_num(row.get("db")):
                errors.append(f"glass_profile.response_db[{i}]: must have numeric 'hz' and 'db'")
    return errors


def verify_score(
    score: Any,
    glass_profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate score JSON against schema, dramaturgy rules, and 4ms thermal simulation."""
    errors: list[str] = []
    warnings: list[str] = []

    if glass_profile is not None:
        errors.extend(validate_glass_profile(glass_profile))

    top_required = {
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
    if not _check_keys(score, "root", top_required, set(), errors):
        return {"ok": False, "errors": errors, "warnings": warnings, "telemetry": None}

    # 1. schema_version
    if score["schema_version"] != "1.0":
        errors.append(f"schema_version: expected '1.0', got {score['schema_version']!r}")

    # 2. meta
    meta = score["meta"]
    if _check_keys(meta, "meta", {"slug", "title", "style", "description", "director_notes"}, set(), errors):
        if not isinstance(meta["slug"], str) or not SLUG_RE.match(meta["slug"]):
            errors.append("meta.slug: must match ^[a-z0-9][a-z0-9-]{1,63}$")
        for field, max_len in (("title", 120), ("style", 80), ("description", 400), ("director_notes", 600)):
            val = meta[field]
            if not isinstance(val, str) or not (1 <= len(val.strip()) <= max_len):
                errors.append(f"meta.{field}: must be non-empty string (<= {max_len} chars)")

    # 3. timing
    timing = score["timing"]
    total_bars: int | None = None
    bpm: float | None = None
    count_in_bars = 0
    if _check_keys(
        timing,
        "timing",
        {"bpm", "time_signature", "swing", "count_in_bars", "total_bars"},
        set(),
        errors,
    ):
        if not _is_num(timing["bpm"]) or not (80.0 <= float(timing["bpm"]) <= 180.0):
            errors.append("timing.bpm: must be a number in [80, 180]")
        else:
            bpm = float(timing["bpm"])
        if timing["time_signature"] != "4/4":
            errors.append(f"timing.time_signature: expected '4/4', got {timing['time_signature']!r}")
        if not _is_num(timing["swing"]) or not (0.0 <= float(timing["swing"]) <= 0.35):
            errors.append("timing.swing: must be a number in [0.0, 0.35]")
        if not _is_int(timing["count_in_bars"]) or not (0 <= timing["count_in_bars"] <= 2):
            errors.append("timing.count_in_bars: must be integer in [0, 2]")
        else:
            count_in_bars = int(timing["count_in_bars"])
        if not _is_int(timing["total_bars"]) or not (4 <= timing["total_bars"] <= 48):
            errors.append("timing.total_bars: must be integer in [4, 48]")
        else:
            total_bars = int(timing["total_bars"])

    # 4. safety
    safety = score["safety"]
    max_duration_s = MAX_SCORE_DURATION_HARD_S
    max_rolling_duty = 0.55
    if _check_keys(
        safety,
        "safety",
        {"max_amp", "max_duration_seconds", "max_rolling_duty_5s"},
        set(),
        errors,
    ):
        if not _is_num(safety["max_amp"]) or not (0.1 <= float(safety["max_amp"]) <= HARD_AMP_CEILING):
            errors.append(f"safety.max_amp: must be a number in [0.1, {HARD_AMP_CEILING}]")
        if not _is_num(safety["max_duration_seconds"]) or not (5.0 <= float(safety["max_duration_seconds"]) <= 75.0):
            errors.append("safety.max_duration_seconds: must be a number in [5.0, 75.0]")
        else:
            max_duration_s = float(safety["max_duration_seconds"])
        if not _is_num(safety["max_rolling_duty_5s"]) or not (0.1 <= float(safety["max_rolling_duty_5s"]) <= HARD_DUTY_CEILING):
            errors.append(f"safety.max_rolling_duty_5s: must be a number in [0.1, {HARD_DUTY_CEILING}]")
        else:
            max_rolling_duty = float(safety["max_rolling_duty_5s"])

    # 5. voice_intro
    vi = score["voice_intro"]
    voice_intro_enabled = False
    if _check_keys(vi, "voice_intro", {"enabled", "text", "voice", "amp"}, set(), errors):
        if not isinstance(vi["enabled"], bool):
            errors.append("voice_intro.enabled: must be boolean")
        else:
            voice_intro_enabled = vi["enabled"]
        if not isinstance(vi["text"], str) or len(vi["text"]) > 80:
            errors.append("voice_intro.text: must be string <= 80 chars")
        elif voice_intro_enabled and not vi["text"].strip():
            errors.append("voice_intro.text: must be non-empty when voice_intro.enabled is true")
        if not isinstance(vi["voice"], str) or not (1 <= len(vi["voice"].strip()) <= 40):
            errors.append("voice_intro.voice: must be non-empty string (<= 40 chars)")
        if not _is_num(vi["amp"]) or not (0.05 <= float(vi["amp"]) <= 0.70):
            errors.append("voice_intro.amp: must be a number in [0.05, 0.70]")

    # 6. pvc_tuning
    pvc = score["pvc_tuning"]
    if _check_keys(pvc, "pvc_tuning", {"scale_name", "tubes_hz"}, set(), errors):
        if not isinstance(pvc["scale_name"], str) or not (1 <= len(pvc["scale_name"].strip()) <= 80):
            errors.append("pvc_tuning.scale_name: must be non-empty string (<= 80 chars)")
        tubes = pvc["tubes_hz"]
        if not isinstance(tubes, list) or len(tubes) != 6:
            errors.append("pvc_tuning.tubes_hz: must be an array of exactly 6 frequencies")
        else:
            for idx, hz in enumerate(tubes):
                if not _is_num(hz) or not (180.0 <= float(hz) <= 1800.0):
                    errors.append(f"pvc_tuning.tubes_hz[{idx}]: must be a number in [180.0, 1800.0]")
                elif glass_profile:
                    for ds in glass_profile.get("dead_spots_hz", []):
                        if abs(float(hz) - float(ds)) / max(float(ds), 1.0) <= 0.03:
                            warnings.append(
                                f"pvc_tuning.tubes_hz[{idx}] ({hz} Hz) is within 3% of glass dead spot {ds} Hz (will auto-nudge with --glass)"
                            )

    # 7. structure (contiguous coverage + dramaturgy rules)
    structure = score["structure"]
    climax_bars: set[int] = set()
    if not isinstance(structure, list) or len(structure) == 0:
        errors.append("structure: must be a non-empty array of sections")
    else:
        sec_req = {"bar_start", "bar_end", "type", "label", "drum_feel", "energy", "director_notes"}
        valid_secs: list[dict[str, Any]] = []
        for i, sec in enumerate(structure):
            sp = f"structure[{i}]"
            if not _check_keys(sec, sp, sec_req, set(), errors):
                continue
            ok_sec = True
            if not _is_int(sec["bar_start"]) or sec["bar_start"] < 1:
                errors.append(f"{sp}.bar_start: must be integer >= 1")
                ok_sec = False
            if not _is_int(sec["bar_end"]) or sec["bar_end"] < 2:
                errors.append(f"{sp}.bar_end: must be integer >= 2")
                ok_sec = False
            if ok_sec and sec["bar_end"] <= sec["bar_start"]:
                errors.append(f"{sp}: bar_end ({sec['bar_end']}) must be > bar_start ({sec['bar_start']})")
                ok_sec = False
            if sec["type"] not in SECTION_TYPES:
                errors.append(f"{sp}.type: invalid value {sec['type']!r}")
                ok_sec = False
            if sec["drum_feel"] not in DRUM_FEELS:
                errors.append(f"{sp}.drum_feel: invalid value {sec['drum_feel']!r}")
                ok_sec = False
            if not _is_int(sec["energy"]) or not (1 <= sec["energy"] <= 5):
                errors.append(f"{sp}.energy: must be integer in [1, 5]")
                ok_sec = False
            if not isinstance(sec["label"], str) or not (1 <= len(sec["label"].strip()) <= 80):
                errors.append(f"{sp}.label: must be non-empty string (<= 80 chars)")
            if not isinstance(sec["director_notes"], str) or not (1 <= len(sec["director_notes"].strip()) <= 240):
                errors.append(f"{sp}.director_notes: must be non-empty string (<= 240 chars)")
            if ok_sec:
                valid_secs.append(sec)

        if valid_secs and len(valid_secs) == len(structure):
            ordered = sorted(valid_secs, key=lambda s: s["bar_start"])
            if ordered != valid_secs:
                errors.append("structure: sections must be listed in ascending bar_start order")
            if ordered[0]["bar_start"] != 1:
                errors.append(f"structure: first section must start at bar 1, got {ordered[0]['bar_start']}")
            for prev, cur in zip(ordered, ordered[1:]):
                if cur["bar_start"] != prev["bar_end"]:
                    errors.append(
                        f"structure: non-contiguous transition from bar_end={prev['bar_end']} to bar_start={cur['bar_start']}"
                    )
                if cur["drum_feel"] == prev["drum_feel"] and cur["energy"] == prev["energy"]:
                    warnings.append(
                        f"structure: adjacent sections '{prev['label']}' and '{cur['label']}' share both drum_feel and energy"
                    )
            if total_bars is not None and ordered[-1]["bar_end"] != total_bars + 1:
                errors.append(
                    f"structure: last section bar_end must equal total_bars + 1 ({total_bars + 1}), got {ordered[-1]['bar_end']}"
                )

            # Single energy=5 climax rule
            e5_secs = [s for s in ordered if s["energy"] == 5]
            if len(e5_secs) > 1:
                labels = ", ".join(s["label"] for s in e5_secs)
                errors.append(f"structure: energy=5 is reserved for a SINGLE climax section (found {len(e5_secs)}: {labels})")
            for s in e5_secs:
                if s["type"] != "climax":
                    errors.append(
                        f"structure: section '{s['label']}' has energy=5 but type='{s['type']}' (must be type='climax')"
                    )
                climax_bars.update(range(s["bar_start"], s["bar_end"]))

            # Mandatory breakdown / low-energy cooldown for >= 16 bars
            if total_bars is not None and total_bars >= 16:
                has_cooldown = any(
                    s["type"] == "breakdown" or s["energy"] <= 2 for s in ordered
                )
                if not has_cooldown:
                    errors.append(
                        f"structure: scores with total_bars >= 16 ({total_bars}) must include at least one 'breakdown' or low-energy (<= 2) cooldown section"
                    )

    # 8. hook_bars
    hook_bars = score["hook_bars"]
    if not isinstance(hook_bars, list) or not (2 <= len(hook_bars) <= 8):
        errors.append("hook_bars: must be an array of 2..8 unique 1-indexed bar integers")
    else:
        seen_hooks: set[int] = set()
        for i, hb in enumerate(hook_bars):
            if not _is_int(hb) or hb < 1 or (total_bars is not None and hb > total_bars):
                errors.append(f"hook_bars[{i}]: invalid bar number {hb!r} (expected 1..{total_bars})")
            elif hb in seen_hooks:
                errors.append(f"hook_bars[{i}]: duplicate bar number {hb}")
            else:
                seen_hooks.add(hb)

    # 9. patterns
    patterns = score["patterns"]
    valid_patterns: dict[str, int] = {}
    if not isinstance(patterns, dict) or len(patterns) == 0:
        errors.append("patterns: must be a non-empty object mapping pattern_name -> pattern")
    else:
        for pname, pat in patterns.items():
            pp = f"patterns.{pname}"
            if not _check_keys(pat, pp, {"bars", "hits"}, set(), errors):
                continue
            if not _is_int(pat["bars"]) or not (1 <= pat["bars"] <= 16):
                errors.append(f"{pp}.bars: must be integer in [1, 16]")
                continue
            p_bars = int(pat["bars"])
            max_step = 16.0 * p_bars
            hits = pat["hits"]
            if not isinstance(hits, list):
                errors.append(f"{pp}.hits: must be an array")
                continue
            for hi, hit in enumerate(hits):
                hp = f"{pp}.hits[{hi}]"
                if not _check_keys(
                    hit,
                    hp,
                    {"step", "voice", "vel"},
                    {"rudiment", "dur_ms", "hz"},
                    errors,
                ):
                    continue
                if not _is_num(hit["step"]) or not (0.0 <= float(hit["step"]) < max_step):
                    errors.append(f"{hp}.step: must be in [0.0, {max_step})")
                if hit["voice"] not in VOICE_ID_SET:
                    errors.append(f"{hp}.voice: unknown voice {hit['voice']!r}")
                if not _is_num(hit["vel"]) or not (0.05 <= float(hit["vel"]) <= 1.0):
                    errors.append(f"{hp}.vel: must be in [0.05, 1.0]")
                if "rudiment" in hit and hit["rudiment"] not in RUDIMENTS:
                    errors.append(f"{hp}.rudiment: invalid value {hit['rudiment']!r}")
                if "dur_ms" in hit and (
                    not _is_num(hit["dur_ms"]) or not (12.0 <= float(hit["dur_ms"]) <= 1200.0)
                ):
                    errors.append(f"{hp}.dur_ms: must be in [12.0, 1200.0]")
                if "hz" in hit and (
                    not _is_num(hit["hz"]) or not (MIN_AUDIBLE_HZ <= float(hit["hz"]) <= MAX_AUDIBLE_HZ)
                ):
                    errors.append(f"{hp}.hz: must be in [{MIN_AUDIBLE_HZ}, {MAX_AUDIBLE_HZ}]")
            valid_patterns[pname] = p_bars

    # 10. arrangement (contiguous bar coverage 1..total_bars with zero gaps/overlaps)
    arrangement = score["arrangement"]
    if not isinstance(arrangement, list) or len(arrangement) == 0:
        errors.append("arrangement: must be a non-empty array")
    else:
        covered: dict[int, str] = {}
        for i, entry in enumerate(arrangement):
            ap = f"arrangement[{i}]"
            if not _check_keys(entry, ap, {"bar", "pattern"}, {"energy_override"}, errors):
                continue
            bar = entry["bar"]
            pname = entry["pattern"]
            if not _is_int(bar) or bar < 1:
                errors.append(f"{ap}.bar: must be integer >= 1")
                continue
            if not isinstance(pname, str) or pname not in valid_patterns:
                errors.append(f"{ap}.pattern: unknown or invalid pattern {pname!r}")
                continue
            if "energy_override" in entry:
                eo = entry["energy_override"]
                if not _is_int(eo) or not (1 <= eo <= 5):
                    errors.append(f"{ap}.energy_override: must be integer in [1, 5]")
                elif eo == 5:
                    for b in range(bar, bar + valid_patterns[pname]):
                        if b not in climax_bars:
                            errors.append(
                                f"{ap}.energy_override: energy=5 override on bar {b} outside single climax section"
                            )
            p_bars = valid_patterns[pname]
            for b in range(bar, bar + p_bars):
                if total_bars is not None and b > total_bars:
                    errors.append(
                        f"{ap}: pattern '{pname}' ({p_bars} bars starting bar {bar}) overhangs total_bars ({total_bars})"
                    )
                elif b in covered:
                    errors.append(
                        f"{ap}: bar {b} overlapped by '{pname}' (already covered by '{covered[b]}')"
                    )
                else:
                    covered[b] = pname

        if total_bars is not None:
            missing_bars = [b for b in range(1, total_bars + 1) if b not in covered]
            if missing_bars:
                errors.append(f"arrangement: uncovered bar(s): {missing_bars}")

    # 11. Duration check
    if bpm is not None and total_bars is not None:
        musical_dur = (count_in_bars + total_bars) * (240.0 / bpm)
        est_total = musical_dur + (2.0 if voice_intro_enabled else 0.0)
        hard_limit = min(max_duration_s, MAX_SCORE_DURATION_HARD_S)
        if musical_dur > hard_limit + 1e-6:
            errors.append(
                f"duration: musical duration {musical_dur:.2f}s exceeds limit {hard_limit:.2f}s (hard max {MAX_SCORE_DURATION_HARD_S:.0f}s)"
            )
        if est_total > max_duration_s + 1e-6:
            errors.append(
                f"duration: estimated total with voice_intro ({est_total:.2f}s) exceeds safety.max_duration_seconds ({max_duration_s:.2f}s)"
            )

    # Stop before slice simulation if structural schema errors exist
    if errors:
        return {"ok": False, "errors": errors, "warnings": warnings, "telemetry": None}

    # 12. 4ms-slice synthesis & Issue #15 thermal/duty-cycle simulation
    _, telemetry = simulate_score(
        score,
        glass_profile=glass_profile,
        cli_max_amp=float(safety["max_amp"]),
        collect_frames=False,
    )

    if telemetry["max_tones_observed"] > MAX_TONES_PER_SLICE:
        errors.append(
            f"synthesis: max tones/slice {telemetry['max_tones_observed']} exceeds {MAX_TONES_PER_SLICE}"
        )
    if telemetry["max_weight_sum_observed"] > 1.0001:
        errors.append(
            f"synthesis: tone-weight sum {telemetry['max_weight_sum_observed']:.6f} exceeds 1.0"
        )
    if telemetry["peak_raw_thermal_5s"] > max_rolling_duty + 1e-6:
        errors.append(
            f"thermal: rolling 5s load {telemetry['peak_raw_thermal_5s']:.4f} exceeds safety.max_rolling_duty_5s ({max_rolling_duty:.4f})"
        )
    if telemetry["hard_clamp_slices"] > 0:
        errors.append(
            f"thermal: governor hard cool-gap clamp triggered for {telemetry['hard_clamp_slices']} slice(s)"
        )
    if telemetry["peak_raw_thermal_5s"] >= THERMAL_WARN_THRESHOLD:
        warnings.append(
            f"thermal: rolling 5s load peaked at {telemetry['peak_raw_thermal_5s']:.3f} (>= {THERMAL_WARN_THRESHOLD:.2f} yellow warning)"
        )

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "telemetry": telemetry,
    }


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Validate a trackpad-solo JSON score and simulate Issue #15 thermal load."
    )
    parser.add_argument("score", type=Path, help="Path to score JSON file")
    parser.add_argument(
        "--glass",
        type=Path,
        default=None,
        help="Optional glass_profile.json (falls back to presets/default_glass_profile.json)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON validation report",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if not args.score.is_file():
        msg = f"Score file not found: {args.score}"
        if args.as_json:
            print(json.dumps({"ok": False, "errors": [msg], "warnings": [], "telemetry": None}, indent=2))
        else:
            print(f"ERROR: {msg}", file=sys.stderr)
        return 2

    try:
        with args.score.open("r", encoding="utf-8") as fh:
            score = json.load(fh)
    except json.JSONDecodeError as exc:
        msg = f"Invalid JSON in {args.score}: {exc}"
        if args.as_json:
            print(json.dumps({"ok": False, "errors": [msg], "warnings": [], "telemetry": None}, indent=2))
        else:
            print(f"ERROR: {msg}", file=sys.stderr)
        return 2

    try:
        glass_profile = load_glass_profile(args.glass)
    except (OSError, json.JSONDecodeError) as exc:
        msg = f"Failed to load glass profile: {exc}"
        if args.as_json:
            print(json.dumps({"ok": False, "errors": [msg], "warnings": [], "telemetry": None}, indent=2))
        else:
            print(f"ERROR: {msg}", file=sys.stderr)
        return 2

    report = verify_score(score, glass_profile=glass_profile)

    if args.as_json:
        print(json.dumps(report, indent=2))
    else:
        status = "PASS" if report["ok"] else "FAIL"
        print(f"[{status}] {args.score}")
        if report["telemetry"]:
            t = report["telemetry"]
            print(
                f"  Score: {t['title']} ({t['slug']}) | {t['bpm']:.0f} BPM | "
                f"{t['total_bars']} bars (+{t['count_in_bars']} count-in) | "
                f"{t['musical_duration_seconds']:.2f}s musical / {t['total_estimated_seconds']:.2f}s est"
            )
            print(
                f"  Thermal 5s: raw_peak={t['peak_raw_thermal_5s']:.4f} / cap={t['thermal_cap_5s']:.2f} "
                f"(headroom={t['thermal_headroom']:.4f}, p95={t['p95_governed_thermal_5s']:.4f}, "
                f"soft_ducks={t['soft_duck_slices']}, hard_clamps={t['hard_clamp_slices']})"
            )
            print(
                f"  Hits: {t['total_hits_expanded']} expanded | max_tones={t['max_tones_observed']}/6 | "
                f"max_weight_sum={t['max_weight_sum_observed']:.4f} | chokes={t['chokes_applied']}"
            )
        for w in report["warnings"]:
            print(f"  WARN: {w}")
        for e in report["errors"]:
            print(f"  ERROR: {e}")

    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
