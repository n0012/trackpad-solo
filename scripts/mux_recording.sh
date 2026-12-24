#!/usr/bin/env bash
#
# mux_recording.sh — ffmpeg post-production helper for single-take Force Touch
# trackpad-solo recordings.
#
# Force Touch trackpad acoustics are quiet (+16 to +34 dB above a quiet room)
# with energy concentrated in 100 Hz–4 kHz (sweet spot 200 Hz–2 kHz). This script:
#   1. Optionally replaces camera audio with a close-mic external recording,
#      with manual `--audio-offset` or automatic `--detect-clap` alignment off
#      the `--sync-clap` rimshot impulse.
#   2. Applies an audio DSP chain tuned for quiet glass percussion:
#      85 Hz highpass (desk rumble cut) -> 5.5 kHz lowpass (preamp hiss cut) ->
#      gentle PVC/rimshot clarity EQ -> fast percussive compression ->
#      EBU R128 loudnorm (-14 LUFS default) -> safety limiter.
#   3. Renders three deliverables ready to publish:
#      - <name>-16x9.mp4   (1920x1080 landscape for YouTube & blog embeds)
#      - <name>-9x16.mp4   (1080x1920 vertical for LinkedIn & YouTube Shorts)
#      - <name>-readme.gif (crisp 2-pass palette-optimized looping README hero GIF)
#
# Usage:
#   ./scripts/mux_recording.sh --video take1.mov --audio mic.wav --detect-clap --out-dir renders/
#   ./scripts/mux_recording.sh --video take1.mov --audio mic.wav --audio-offset -0.145 --trim-start 5.4
#   ./scripts/mux_recording.sh take1.mov                      # camera audio only, positional shorthand
#   ./scripts/mux_recording.sh --dry-run --video take1.mov    # print ffmpeg commands without executing

set -euo pipefail

VIDEO_IN=""
AUDIO_IN=""
AUDIO_OFFSET="0"
DETECT_CLAP=0
CLAP_WINDOW="12"
TRIM_START=""
TRIM_END=""
OUT_DIR="./renders"
NAME=""
TARGET_LUFS="-14"
CROP_X="(iw-ow)/2"
GIF_START="0"
GIF_DURATION="6"
GIF_FPS="15"
GIF_WIDTH="720"
SKIP_VERTICAL=0
SKIP_GIF=0
DRY_RUN=0

TMP_DIR=""
cleanup() {
  if [ -n "${TMP_DIR:-}" ] && [ -d "$TMP_DIR" ]; then
    rm -rf "$TMP_DIR"
  fi
}
trap cleanup EXIT

usage() {
  cat <<'EOF'
Usage: ./scripts/mux_recording.sh [OPTIONS] [VIDEO] [AUDIO]

Required:
  -v, --video <path>          Raw single-take camera recording (.mov / .mp4)

Audio & Sync:
  -a, --audio <path>          Optional external close-mic audio (.wav / .m4a / .aiff)
  --audio-offset <sec>        Shift external audio (+ delays audio, - advances audio; default: 0)
  --offset <sec>              Alias for --audio-offset
  --detect-clap               Auto-estimate --audio-offset from the `--sync-clap` rimshot impulse
  --clap-window <sec>         Seconds from start to search for sync clap (default: 12)
  --target-lufs <float>       Integrated loudness target in LUFS (default: -14)

Trim & Framing:
  --trim-start <sec>          Start timestamp in output timeline (e.g. right after sync clap)
  --trim-end <sec>            End timestamp in output timeline
  --crop-x <expr>             Horizontal crop expression for 9:16 vertical (default: (iw-ow)/2)

GIF & Outputs:
  -o, --out-dir <dir>         Output directory (default: ./renders)
  --name <stem>               Output filename prefix (default: video basename)
  --gif-start <sec>           Start offset inside trimmed 16:9 video for README GIF (default: 0)
  --gif-duration <sec>        README GIF loop length in seconds (default: 6)
  --gif-fps <int>             README GIF frame rate (default: 15)
  --gif-width <int>           README GIF pixel width (default: 720)
  --skip-vertical             Skip 9:16 vertical MP4 render
  --skip-gif                  Skip README GIF render
  --dry-run                   Print exact ffmpeg commands without executing
  -h, --help                  Show this help message
EOF
}

POSITIONAL=()
while [ $# -gt 0 ]; do
  case "$1" in
    -v|--video)
      [ $# -ge 2 ] || { echo "✗ $1 requires a file path" >&2; exit 2; }
      VIDEO_IN="$2"; shift 2 ;;
    -a|--audio)
      [ $# -ge 2 ] || { echo "✗ $1 requires a file path" >&2; exit 2; }
      AUDIO_IN="$2"; shift 2 ;;
    --audio-offset|--offset)
      [ $# -ge 2 ] || { echo "✗ $1 requires seconds" >&2; exit 2; }
      AUDIO_OFFSET="$2"; shift 2 ;;
    --detect-clap)
      DETECT_CLAP=1; shift ;;
    --clap-window)
      [ $# -ge 2 ] || { echo "✗ $1 requires seconds" >&2; exit 2; }
      CLAP_WINDOW="$2"; shift 2 ;;
    --trim-start)
      [ $# -ge 2 ] || { echo "✗ $1 requires seconds" >&2; exit 2; }
      TRIM_START="$2"; shift 2 ;;
    --trim-end)
      [ $# -ge 2 ] || { echo "✗ $1 requires seconds" >&2; exit 2; }
      TRIM_END="$2"; shift 2 ;;
    -o|--out-dir)
      [ $# -ge 2 ] || { echo "✗ $1 requires a directory" >&2; exit 2; }
      OUT_DIR="$2"; shift 2 ;;
    --name)
      [ $# -ge 2 ] || { echo "✗ $1 requires a name" >&2; exit 2; }
      NAME="$2"; shift 2 ;;
    --target-lufs)
      [ $# -ge 2 ] || { echo "✗ $1 requires a number" >&2; exit 2; }
      TARGET_LUFS="$2"; shift 2 ;;
    --crop-x)
      [ $# -ge 2 ] || { echo "✗ $1 requires an ffmpeg expression" >&2; exit 2; }
      CROP_X="$2"; shift 2 ;;
    --gif-start)
      [ $# -ge 2 ] || { echo "✗ $1 requires seconds" >&2; exit 2; }
      GIF_START="$2"; shift 2 ;;
    --gif-duration)
      [ $# -ge 2 ] || { echo "✗ $1 requires seconds" >&2; exit 2; }
      GIF_DURATION="$2"; shift 2 ;;
    --gif-fps)
      [ $# -ge 2 ] || { echo "✗ $1 requires an integer" >&2; exit 2; }
      GIF_FPS="$2"; shift 2 ;;
    --gif-width)
      [ $# -ge 2 ] || { echo "✗ $1 requires pixels" >&2; exit 2; }
      GIF_WIDTH="$2"; shift 2 ;;
    --skip-vertical)
      SKIP_VERTICAL=1; shift ;;
    --skip-gif)
      SKIP_GIF=1; shift ;;
    --dry-run)
      DRY_RUN=1; shift ;;
    -h|--help)
      usage; exit 0 ;;
    -*)
      echo "✗ Unknown option: $1 (see --help)" >&2; exit 2 ;;
    *)
      POSITIONAL+=("$1"); shift ;;
  esac
done

if [ -z "$VIDEO_IN" ] && [ "${#POSITIONAL[@]}" -ge 1 ]; then
  VIDEO_IN="${POSITIONAL[0]}"
fi
if [ -z "$AUDIO_IN" ] && [ "${#POSITIONAL[@]}" -ge 2 ]; then
  AUDIO_IN="${POSITIONAL[1]}"
fi

if [ -z "$VIDEO_IN" ]; then
  echo "✗ Missing required --video <path>." >&2
  usage >&2
  exit 2
fi

if [ -z "$NAME" ]; then
  base="$(basename "$VIDEO_IN")"
  NAME="${base%.*}"
fi

if [ "$DRY_RUN" != "1" ]; then
  command -v ffmpeg >/dev/null 2>&1 || { echo "✗ ffmpeg is required (macOS: brew install ffmpeg)." >&2; exit 1; }
  [ -f "$VIDEO_IN" ] || { echo "✗ Video input not found: $VIDEO_IN" >&2; exit 1; }
  if [ -n "$AUDIO_IN" ] && [ ! -f "$AUDIO_IN" ]; then
    echo "✗ External audio input not found: $AUDIO_IN" >&2
    exit 1
  fi
fi

# Auto-detect `--sync-clap` rimshot peak alignment between camera audio and external mic
detect_sync_clap_offset() {
  local vid="$1"
  local aud="$2"
  local win="$3"
  local v_pcm="$TMP_DIR/cam_clap.s16"
  local a_pcm="$TMP_DIR/mic_clap.s16"

  # Band-pass around the 940 Hz rimshot fundamental + 1720 Hz overtone so room talk doesn't fool detection
  ffmpeg -v error -y -t "$win" -i "$vid" -vn -ac 1 -ar 16000 \
    -af "highpass=f=600,lowpass=f=2200" -f s16le "$v_pcm"
  ffmpeg -v error -y -t "$win" -i "$aud" -vn -ac 1 -ar 16000 \
    -af "highpass=f=600,lowpass=f=2200" -f s16le "$a_pcm"

  python3 - "$v_pcm" "$a_pcm" <<'PY'
import struct, sys

def find_clap_sec(path: str, sr: int = 16000) -> float:
    raw = open(path, "rb").read()
    n = len(raw) // 2
    if n == 0:
        return 0.0
    samples = struct.unpack(f"<{n}h", raw)
    # 10 ms hop RMS envelope; find sharpest transient spike over local background
    hop = sr // 100
    best_idx = 0
    best_val = -1.0
    for i in range(0, n - hop, hop):
        chunk = samples[i : i + hop]
        peak = max(abs(x) for x in chunk)
        if peak > best_val:
            best_val = peak
            best_idx = i
    # Refine within +/- 20 ms around the peak window to the exact first steep attack sample
    start = max(0, best_idx - hop)
    end = min(n, best_idx + hop * 2)
    thresh = best_val * 0.45
    for idx in range(start, end):
        if abs(samples[idx]) >= thresh:
            return idx / sr
    return best_idx / sr

t_vid = find_clap_sec(sys.argv[1])
t_aud = find_clap_sec(sys.argv[2])
# Positive offset delays external audio so mic clap lands on camera clap
offset = t_vid - t_aud
print(f"{offset:.4f} {t_vid:.3f} {t_aud:.3f}")
PY
}

TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/trackpad-mux-XXXXXX")"

if [ "$DETECT_CLAP" = "1" ]; then
  if [ -z "$AUDIO_IN" ]; then
    echo "ℹ --detect-clap ignored (no external --audio provided; using camera audio)."
  elif [ "$DRY_RUN" = "1" ]; then
    echo "[dry-run] would band-pass (600–2200 Hz) first ${CLAP_WINDOW}s of video + mic to compute --audio-offset"
  else
    command -v python3 >/dev/null 2>&1 || { echo "✗ python3 is required for --detect-clap." >&2; exit 1; }
    read -r detected_offset vid_clap mic_clap < <(detect_sync_clap_offset "$VIDEO_IN" "$AUDIO_IN" "$CLAP_WINDOW")
    AUDIO_OFFSET="$detected_offset"
    echo "✓ Sync clap detected: camera=${vid_clap}s | mic=${mic_clap}s -> audio_offset=${AUDIO_OFFSET}s"
  fi
fi

# Audio DSP chain tuned specifically for quiet Force Touch glass recordings
AUDIO_FILTER="highpass=f=85:poles=2,lowpass=f=5500:poles=2,equalizer=f=320:t=q:w=1.2:g=2,equalizer=f=1100:t=q:w=1.4:g=2.5,acompressor=threshold=-26dB:ratio=3.5:attack=4:release=90:makeup=6:knee=3,loudnorm=I=${TARGET_LUFS}:TP=-1.5:LRA=9,alimiter=limit=0.95:attack=3:release=40"

OUT_16X9="${OUT_DIR}/${NAME}-16x9.mp4"
OUT_9X16="${OUT_DIR}/${NAME}-9x16.mp4"
OUT_GIF="${OUT_DIR}/${NAME}-readme.gif"
PALETTE_PNG="${TMP_DIR}/palette.png"

run_cmd() {
  if [ "$DRY_RUN" = "1" ]; then
    printf '[dry-run] '
    printf '%q ' "$@"
    printf '\n'
  else
    "$@"
  fi
}

[ "$DRY_RUN" = "1" ] || mkdir -p "$OUT_DIR"

echo "▶ trackpad-solo · Recording Post-Production"
echo "  video      : $VIDEO_IN"
echo "  audio      : ${AUDIO_IN:-<camera embedded audio>} (offset: ${AUDIO_OFFSET}s)"
echo "  trim       : start=${TRIM_START:-0}s | end=${TRIM_END:-full}"
echo "  loudness   : ${TARGET_LUFS} LUFS (85 Hz HPF, 5.5 kHz LPF, glass presence EQ, percussive comp)"
echo "  out dir    : $OUT_DIR"
echo

# 1. Master 16:9 landscape MP4 (1920x1080, web-ready H.264 + AAC)
INPUT_ARGS=(-i "$VIDEO_IN")
MAP_ARGS=(-map 0:v:0)
if [ -n "$AUDIO_IN" ]; then
  if [ "$AUDIO_OFFSET" != "0" ] && [ "$AUDIO_OFFSET" != "0.0" ] && [ "$AUDIO_OFFSET" != "0.0000" ]; then
    INPUT_ARGS+=(-itsoffset "$AUDIO_OFFSET")
  fi
  INPUT_ARGS+=(-i "$AUDIO_IN")
  MAP_ARGS+=(-map 1:a:0)
else
  MAP_ARGS+=(-map 0:a:0?)
fi

TRIM_ARGS=()
if [ -n "$TRIM_START" ]; then
  TRIM_ARGS+=(-ss "$TRIM_START")
fi
if [ -n "$TRIM_END" ]; then
  TRIM_ARGS+=(-to "$TRIM_END")
fi

VF_16X9="scale=1920:1080:force_original_aspect_ratio=decrease:flags=lanczos,pad=1920:1080:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1"

echo "── 1/3 Rendering 16:9 landscape master ($OUT_16X9)..."
run_cmd ffmpeg -v warning -stats -y \
  "${INPUT_ARGS[@]}" \
  "${MAP_ARGS[@]}" \
  "${TRIM_ARGS[@]}" \
  -vf "$VF_16X9" \
  -af "$AUDIO_FILTER" \
  -c:v libx264 -preset medium -crf 18 -pix_fmt yuv420p \
  -c:a aac -b:a 192k -ar 48000 -ac 2 \
  -movflags +faststart \
  -shortest \
  "$OUT_16X9"

# 2. 9:16 vertical MP4 (1080x1920) for LinkedIn & YouTube Shorts
#    Built directly from the synced/trimmed/audio-processed 16:9 master so A/V sync & loudness match 1-to-1.
if [ "$SKIP_VERTICAL" != "1" ]; then
  VF_9X16="crop='min(iw,ih*9/16)':'min(ih,iw*16/9)':'${CROP_X}':'(ih-oh)/2',scale=1080:1920:flags=lanczos,setsar=1"
  echo "── 2/3 Rendering 9:16 vertical cut ($OUT_9X16)..."
  run_cmd ffmpeg -v warning -stats -y \
    -i "$OUT_16X9" \
    -vf "$VF_9X16" \
    -c:v libx264 -preset medium -crf 18 -pix_fmt yuv420p \
    -c:a copy \
    -movflags +faststart \
    "$OUT_9X16"
else
  echo "── 2/3 Skipping 9:16 vertical render (--skip-vertical)"
fi

# 3. Crisp 2-pass palette-optimized looping README GIF
if [ "$SKIP_GIF" != "1" ]; then
  GIF_FILTER_BASE="fps=${GIF_FPS},scale=${GIF_WIDTH}:-1:flags=lanczos"
  echo "── 3/3 Rendering looping README GIF ($OUT_GIF, ${GIF_DURATION}s @ ${GIF_FPS}fps, ${GIF_WIDTH}px wide)..."
  run_cmd ffmpeg -v warning -y \
    -ss "$GIF_START" -t "$GIF_DURATION" -i "$OUT_16X9" \
    -vf "${GIF_FILTER_BASE},palettegen=stats_mode=diff:max_colors=256" \
    -frames:v 1 -update 1 \
    "$PALETTE_PNG"

  run_cmd ffmpeg -v warning -y \
    -ss "$GIF_START" -t "$GIF_DURATION" -i "$OUT_16X9" -i "$PALETTE_PNG" \
    -lavfi "${GIF_FILTER_BASE} [x]; [x][1:v] paletteuse=dither=bayer:bayer_scale=3:diff_mode=rectangle" \
    -loop 0 \
    "$OUT_GIF"
else
  echo "── 3/3 Skipping README GIF render (--skip-gif)"
fi

echo
echo "──────────────────────────────────────────────────────────────"
if [ "$DRY_RUN" = "1" ]; then
  echo "✓ Dry-run complete (no files written)."
else
  echo "✓ Post-production exports ready:"
  for f in "$OUT_16X9" "$OUT_9X16" "$OUT_GIF"; do
    if [ -f "$f" ]; then
      size_h="$(du -h "$f" | cut -f1)"
      printf '  %-8s %s\n' "$size_h" "$f"
    fi
  done
fi
