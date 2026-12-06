#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC_DIR="$ROOT_DIR/src"
BUILD_DIR="$ROOT_DIR/build"
RES_DIR="$BUILD_DIR/res"
OUTPUT_PRC="${1:-$ROOT_DIR/PilotMD.prc}"

compile_native() {
    echo "Compiling PilotMD.prc using local prc-tools..."
    rm -rf "$BUILD_DIR"
    mkdir -p "$RES_DIR"

    # 1. Compile PilRC resources (.rcp -> *.bin)
    pilrc -q -I "$SRC_DIR" "$SRC_DIR/pilotmd.rcp" "$RES_DIR"

    # 2. Compile C source targeting m68k Palm OS 2.0+
    m68k-palmos-gcc -O2 -Wall -I"$SRC_DIR" \
        -c "$SRC_DIR/pilotmd.c" -o "$BUILD_DIR/pilotmd.o"

    # 3. Link 68k executable
    m68k-palmos-gcc -O2 "$BUILD_DIR/pilotmd.o" -o "$BUILD_DIR/pilotmd"

    # 4. Package code + resources into .prc
    build-prc -o "$OUTPUT_PRC" \
        "$SRC_DIR/pilotmd.def" \
        "$BUILD_DIR/pilotmd" \
        "$RES_DIR"/*.bin

    echo "Built: $OUTPUT_PRC ($(wc -c < "$OUTPUT_PRC" | tr -d ' ') bytes)"
}

if command -v m68k-palmos-gcc >/dev/null 2>&1 \
    && command -v pilrc >/dev/null 2>&1 \
    && command -v build-prc >/dev/null 2>&1; then
    compile_native
    exit 0
fi

# Fallback: try Docker if available and running
DOCKER_IMAGE="${PILOTMD_DOCKER_IMAGE:-knickish/palm_docker:latest}"
if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
    echo "Local prc-tools not found; building with Docker ($DOCKER_IMAGE)..."
    docker run --rm \
        -v "$ROOT_DIR:/workspace" \
        -w /workspace \
        --entrypoint /bin/bash \
        "$DOCKER_IMAGE" \
        -lc "./make-prc.sh"
    exit 0
fi

cat >&2 <<'EOF'
Error: Palm OS toolchain (m68k-palmos-gcc, pilrc, build-prc) not found.

Install natively on macOS via Homebrew:
  brew tap jichu4n/palm-os
  brew install prc-tools pilrc palm-os-sdk

Or start Docker Desktop and re-run ./make-prc.sh (uses knickish/palm_docker).
EOF
exit 1
