#!/usr/bin/env bash
#
# run-via-agy.sh — turnkey Antigravity (`agy`) showcase for trackpad-solo.
#
# Drives `tools/agy_director.py` headlessly:
#   1. Checks for a calibrated `glass_profile.json` (or optionally runs calibration
#      on macOS, else falls back to `presets/default_glass_profile.json`).
#   2. Composes a Force Touch drum & PVC-pipe solo via `agy -p` (`gemini-4-neon-high`).
#   3. Verifies schema + 5-second rolling thermal safety via `tools/verify_score.py`.
#   4. Renders a 44.1 kHz acoustic twin WAV (`--render-wav` / `tools/render_wav.py`).
#   5. Runs multimodal audio critique via `agy -p` (`gemini-4-neon-medium`) and
#      iterates up to ROUNDS times until approved.
#   6. Prints the exact commands to audition over speakers or perform live muted.
#
# NOTE: The prompts and director are agent-agnostic — `agy` is one headless harness
# shown here; any multimodal agent that reads absolute paths can play the same role.
#
# Prerequisites:
#   - Python 3.11+ (stdlib only — no pip packages required)
#   - Antigravity CLI (`agy`) installed + signed in (skipped when --dry-run / DRY_RUN=1):
#       curl -fsSL https://antigravity.google/cli/install.sh | bash
#   - Optional (macOS live playback/calibration): `./build.sh` to build `./trackpad-solo`
#
# Usage:
#   ./examples/run-via-agy.sh                                  # default Blue Man PVC + funk brief
#   ./examples/run-via-agy.sh "45s Daft Punk meets PVC pipes"  # custom vibe prompt
#   ./examples/run-via-agy.sh --dry-run                        # test full pipeline, zero API calls
#   ./examples/run-via-agy.sh --calibrate "funky 128 BPM solo" # calibrate built-in glass first (macOS)
#   ./examples/run-via-agy.sh --calibrate --external "..."     # calibrate external Magic Trackpad first
#
# Optional env:
#   AG_BIN=/path/to/agy                    # override agy binary lookup
#   WORKDIR=/path/to/out                   # output directory (default: <repo>/renders)
#   GLASS_PROFILE=/path/to/glass.json      # calibrated glass profile path
#   OUT_NAME=trackpad-solo                 # output file prefix
#   ROUNDS=2                               # max compose -> render -> critique rounds
#   MAX_AMP=0.75                           # master amp cap (hard clamped <= 0.85)
#   COMPOSER_MODEL=gemini-4-neon-high      # named agy model ID (effort baked in)
#   CRITIC_MODEL=gemini-4-neon-medium      # named agy model ID for WAV critique
#   CALIBRATE=1                            # run 10s gentle calibration if glass profile missing
#   EXTERNAL=1                             # pass --external to calibrate & live play suggestions
#   DRY_RUN=1                              # run locally without live agy calls

set -uo pipefail
export PATH="$HOME/.local/bin:/usr/local/bin:$PATH"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

WORKDIR="${WORKDIR:-$REPO_ROOT/renders}"
OUT_NAME="${OUT_NAME:-trackpad-solo}"
ROUNDS="${ROUNDS:-2}"
MAX_AMP="${MAX_AMP:-0.75}"
COMPOSER_MODEL="${COMPOSER_MODEL:-gemini-4-neon-high}"
CRITIC_MODEL="${CRITIC_MODEL:-gemini-4-neon-medium}"
GLASS_PROFILE="${GLASS_PROFILE:-$REPO_ROOT/glass_profile.json}"
CALIBRATE="${CALIBRATE:-0}"
EXTERNAL="${EXTERNAL:-0}"
DRY_RUN="${DRY_RUN:-0}"
USER_PROMPT=""

usage() {
  cat <<'EOF'
Usage: ./examples/run-via-agy.sh [OPTIONS] [PROMPT]

Options:
  --dry-run             Exercise the entire pipeline without calling live `agy`
  --calibrate           Run `./trackpad-solo calibrate` first (macOS only)
  --external            Target external Magic Trackpad 2+ during calibration & next steps
  --glass <path>        Path to calibrated glass_profile.json
  --rounds <N>          Max compose -> verify -> render -> critique rounds (default: 2)
  --max-amp <float>     Master amplitude cap <= 0.85 (default: 0.75)
  --out-dir <dir>       Output directory (default: <repo>/renders)
  -h, --help            Show this help message
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    --calibrate)
      CALIBRATE=1
      shift
      ;;
    --external)
      EXTERNAL=1
      shift
      ;;
    --glass)
      [ $# -ge 2 ] || { echo "✗ --glass requires a path" >&2; exit 2; }
      GLASS_PROFILE="$2"
      shift 2
      ;;
    --rounds)
      [ $# -ge 2 ] || { echo "✗ --rounds requires an integer" >&2; exit 2; }
      ROUNDS="$2"
      shift 2
      ;;
    --max-amp)
      [ $# -ge 2 ] || { echo "✗ --max-amp requires a float" >&2; exit 2; }
      MAX_AMP="$2"
      shift 2
      ;;
    --out-dir)
      [ $# -ge 2 ] || { echo "✗ --out-dir requires a directory" >&2; exit 2; }
      WORKDIR="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    --)
      shift
      if [ $# -gt 0 ]; then
        USER_PROMPT="$*"
      fi
      break
      ;;
    -*)
      echo "✗ Unknown option: $1 (see --help)" >&2
      exit 2
      ;;
    *)
      if [ -z "$USER_PROMPT" ]; then
        USER_PROMPT="$1"
      else
        USER_PROMPT="$USER_PROMPT $1"
      fi
      shift
      ;;
  esac
done

DEFAULT_PROMPT="Compose a 45-second Blue Man Group-inspired PVC-pipe and linear funk drum solo at 124 BPM: start with a tight pipe-check intro, lock into a crisp ghost-note funk pocket, drop a catchy call-and-response PVC hook tuned to the calibrated glass peaks, pull back into a spacious 4-bar breakdown cooldown, build via linear tom and rudiment fills into a single energy=5 climax, and stick a crisp crash-choked finale."
PROMPT="${USER_PROMPT:-$DEFAULT_PROMPT}"

command -v python3 >/dev/null 2>&1 || { echo "✗ python3 (3.11+) is required." >&2; exit 1; }

# Resolve `agy` via AG_BIN -> PATH -> ~/.local/bin/agy -> /usr/local/bin/agy
AG="${AG_BIN:-$(command -v agy 2>/dev/null || \
  for p in "$HOME/.local/bin/agy" /usr/local/bin/agy; do
    [ -x "$p" ] && echo "$p" && break
  done)}"

if [ "$DRY_RUN" != "1" ]; then
  if [ -z "${AG:-}" ] || [ ! -x "$AG" ]; then
    echo "✗ agy not found on PATH, ~/.local/bin/agy, or /usr/local/bin/agy." >&2
    echo "  Install: curl -fsSL https://antigravity.google/cli/install.sh | bash" >&2
    echo "  Or run with --dry-run to test the full local pipeline without API calls." >&2
    exit 1
  fi

  # agy runs one headless session at a time; avoid stomping an active print run.
  if pgrep -f 'agy .*(^|[[:space:]])(-p|--print)([[:space:]]|$)' >/dev/null 2>&1; then
    echo "✗ An agy headless session is already running — let it finish before starting another." >&2
    exit 1
  fi
fi

# Optional Force Touch glass calibration check (built-in or --external Magic Trackpad)
SWIFT_BIN="$REPO_ROOT/trackpad-solo"
if [ "$CALIBRATE" = "1" ]; then
  if [ "$(uname -s)" != "Darwin" ]; then
    echo "⚠ --calibrate requires macOS with a Force Touch trackpad; falling back to existing glass profile."
  elif [ ! -x "$SWIFT_BIN" ]; then
    echo "✗ ./trackpad-solo not built yet. Run ./build.sh first, then re-run --calibrate." >&2
    exit 1
  else
    CAL_ARGS=(calibrate --out "$GLASS_PROFILE" --amp 0.35)
    [ "$EXTERNAL" = "1" ] && CAL_ARGS+=(--external)
    echo "▶ Calibrating Force Touch glass (10s gentle 0.35 amp sweep — hands off trackpad)..."
    "$SWIFT_BIN" "${CAL_ARGS[@]}" || {
      echo "✗ Calibration failed." >&2
      exit 1
    }
    echo
  fi
fi

if [ ! -f "$GLASS_PROFILE" ]; then
  DEFAULT_GLASS="$REPO_ROOT/presets/default_glass_profile.json"
  if [ -f "$DEFAULT_GLASS" ]; then
    echo "ℹ No calibrated glass_profile.json found at $GLASS_PROFILE"
    echo "  Using reference profile: $DEFAULT_GLASS"
    echo "  (On macOS, run: ./trackpad-solo calibrate --out glass_profile.json [--external])"
    echo
    GLASS_PROFILE="$DEFAULT_GLASS"
  fi
fi

mkdir -p "$WORKDIR"
RUNSTAMP="$(date +%Y%m%d-%H%M%S)"
RUN_DIR="$WORKDIR/agy-run-$RUNSTAMP"
OUT_SCORE="$WORKDIR/${OUT_NAME}-${RUNSTAMP}.json"
LOG="$WORKDIR/agy-run-${RUNSTAMP}.log"

echo "▶ trackpad-solo via agy (Antigravity)"
echo "  repo      : $REPO_ROOT"
echo "  mode      : $([ "$DRY_RUN" = "1" ] && echo "DRY-RUN (no live API calls)" || echo "LIVE ($AG)")"
echo "  glass     : $GLASS_PROFILE"
echo "  models    : composer=$COMPOSER_MODEL | critic=$CRITIC_MODEL"
echo "  rounds    : $ROUNDS | max-amp: $MAX_AMP"
echo "  out score : $OUT_SCORE"
echo "  log       : $LOG"
echo

DIRECTOR_ARGS=(
  "$REPO_ROOT/tools/agy_director.py"
  --prompt "$PROMPT"
  --out "$OUT_SCORE"
  --work-dir "$RUN_DIR"
  --rounds "$ROUNDS"
  --max-amp "$MAX_AMP"
  --composer-model "$COMPOSER_MODEL"
  --critic-model "$CRITIC_MODEL"
)

if [ -f "$GLASS_PROFILE" ]; then
  DIRECTOR_ARGS+=(--glass "$GLASS_PROFILE")
fi
if [ -n "${AG:-}" ]; then
  DIRECTOR_ARGS+=(--agy-bin "$AG")
fi
if [ "$DRY_RUN" = "1" ]; then
  DIRECTOR_ARGS+=(--dry-run)
fi

python3 "${DIRECTOR_ARGS[@]}" 2>&1 | tee "$LOG"
status=${PIPESTATUS[0]}

echo
echo "──────────────────────────────────────────────────────────────"
echo "director exit status: $status   |   log: $LOG"

if [ "$status" -ne 0 ] || [ ! -f "$OUT_SCORE" ]; then
  echo "✗ Director did not produce a verified score — inspect $LOG" >&2
  exit "${status:-1}"
fi

OUT_WAV="${OUT_SCORE%.json}.wav"
OUT_AUDIT="${OUT_SCORE%.json}.audit.md"

echo "✓ score : $OUT_SCORE"
[ -f "$OUT_WAV" ] && echo "✓ wav   : $OUT_WAV"
[ -f "$OUT_AUDIT" ] && echo "✓ audit : $OUT_AUDIT"
echo
echo "Ready to audition or record:"
if [ -f "$OUT_WAV" ]; then
  echo "  # Listen to the calibrated acoustic twin WAV (zero motor actuation)"
  echo "  afplay \"$OUT_WAV\"   # macOS (or open in any audio player)"
fi
echo "  # Live speaker/headphone preview through the Swift engine"
echo "  ./trackpad-solo play \"$OUT_SCORE\" --preview --glass \"$GLASS_PROFILE\""
echo "  # Live performance on an external Magic Trackpad 2+ (mute speakers first!)"
echo "  ./trackpad-solo play \"$OUT_SCORE\" --external --glass \"$GLASS_PROFILE\" --max-amp $MAX_AMP --slate 5 --sync-clap --require-muted"
echo "  # Or live performance on a MacBook's built-in Force Touch trackpad"
echo "  ./trackpad-solo play \"$OUT_SCORE\" --glass \"$GLASS_PROFILE\" --max-amp $MAX_AMP --slate 5 --sync-clap --require-muted"
echo "  # Post-produce your camera + close-mic recording"
echo "  ./scripts/mux_recording.sh --video take1.mov --audio mic.wav --detect-clap --out-dir \"$WORKDIR\""
