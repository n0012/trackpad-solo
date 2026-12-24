#!/usr/bin/env bash
# Builds ./trackpad-solo from swift/*.swift (zero third-party dependencies).
#
# Usage:
#   ./build.sh               Build native binary for this Mac (linker-signed automatically)
#   ./build.sh --universal   Build arm64 + x86_64 universal binary via lipo (ad-hoc signed)
#   ./build.sh --sign        Explicitly run ad-hoc codesign (-s -) on native builds
#   ./build.sh --check       Type-check Swift sources without linking a binary
set -euo pipefail

cd "$(dirname "$0")"

MODE="native"
SIGN=0
for arg in "$@"; do
    case "$arg" in
        --universal) MODE="universal" ;;
        --sign)      SIGN=1 ;;
        --check)     MODE="check" ;;
        -h|--help)
            sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'
            exit 0
            ;;
        *)
            printf '\n  trackpad-solo: unknown option "%s" (try --universal, --sign, --check, or --help)\n\n' "$arg" >&2
            exit 64
            ;;
    esac
done

fail() {
    printf '\n  trackpad-solo: %s\n\n' "$1" >&2
    exit 1
}

[ "$(uname -s)" = "Darwin" ] || fail "this builds on macOS only (drives the Force Touch trackpad + CoreAudio/AVFoundation)."

if ! xcode-select -p >/dev/null 2>&1 || ! command -v swiftc >/dev/null 2>&1; then
    fail "Swift compiler not found. Install Apple's Command Line Tools:

    xcode-select --install

  then re-run ./build.sh."
fi

version="$(swiftc --version 2>/dev/null | sed -n 's/.*Swift version \([0-9]*\)\.\([0-9]*\).*/\1 \2/p' | head -n 1)"
read -r maj min <<< "${version:-0 0}"
if [ "${maj:-0}" -lt 5 ] || { [ "${maj:-0}" -eq 5 ] && [ "${min:-0}" -lt 7 ]; }; then
    fail "Swift 5.7+ is required (found ${maj:-?}.${min:-?}). Update Xcode or Command Line Tools."
fi

SOURCES=(
    swift/Models.swift
    swift/HapticEngine.swift
    swift/DrumSynth.swift
    swift/Calibrator.swift
    swift/Tui.swift
    swift/main.swift
)

for src in "${SOURCES[@]}"; do
    [ -f "$src" ] || fail "missing source file: $src"
done

COMMON_FLAGS=(
    -O
    -swift-version 5
    -framework Foundation
    -framework AVFoundation
    -framework CoreAudio
    -framework IOKit
)

ARCH="$(uname -m)"
TARGET_MIN="12"
if [ "$ARCH" = "x86_64" ]; then
    TARGET_MIN="13"
fi

if [ "$MODE" = "check" ]; then
    echo "type-checking ${#SOURCES[@]} Swift files (${ARCH}-apple-macos${TARGET_MIN})..."
    swiftc -typecheck -swift-version 5 -target "${ARCH}-apple-macos${TARGET_MIN}" "${SOURCES[@]}"
    echo "ok: all Swift sources passed -typecheck."
    exit 0
fi

mkdir -p .build
OUT_BIN="trackpad-solo"

if [ "$MODE" = "universal" ]; then
    echo "building arm64 slice (macOS 12+)..."
    swiftc "${COMMON_FLAGS[@]}" -target arm64-apple-macos12 "${SOURCES[@]}" -o .build/trackpad-solo-arm64
    echo "building x86_64 slice..."
    if ! swiftc "${COMMON_FLAGS[@]}" -target x86_64-apple-macos12 "${SOURCES[@]}" -o .build/trackpad-solo-x86_64 2>/dev/null; then
        echo "  (macOS 12 Intel slice requires full Xcode; falling back to x86_64-apple-macos13)"
        swiftc "${COMMON_FLAGS[@]}" -target x86_64-apple-macos13 "${SOURCES[@]}" -o .build/trackpad-solo-x86_64
    fi
    lipo -create .build/trackpad-solo-arm64 .build/trackpad-solo-x86_64 -output ".build/${OUT_BIN}"
else
    echo "building native ${ARCH} binary (macOS ${TARGET_MIN}+)..."
    swiftc "${COMMON_FLAGS[@]}" -target "${ARCH}-apple-macos${TARGET_MIN}" "${SOURCES[@]}" -o ".build/${OUT_BIN}"
fi

if [ "$MODE" = "universal" ] || [ "$SIGN" -eq 1 ]; then
    codesign -s - -f ".build/${OUT_BIN}" >/dev/null 2>&1 || true
fi
mv -f ".build/${OUT_BIN}" "./${OUT_BIN}"
chmod +x "./${OUT_BIN}"

echo "built ./${OUT_BIN} ($(lipo -archs "./${OUT_BIN}" 2>/dev/null || uname -m))"
echo "try: ./${OUT_BIN} list"
echo "     ./${OUT_BIN} play carol-of-the-bells --external"
echo "     ./${OUT_BIN} play jingle-bells --external"
echo "     ./${OUT_BIN} play silver-bells --preview"
