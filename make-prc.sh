#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC_DIR="$ROOT_DIR/src"
BUILD_DIR="$ROOT_DIR/build"
RES_DIR="$BUILD_DIR/res"
OUTPUT_PRC="${1:-$ROOT_DIR/PilotMD.prc}"

compile_prc_tools() {
    echo "Compiling PilotMD.prc using local prc-tools..."
    rm -rf "$BUILD_DIR"
    mkdir -p "$RES_DIR"

    pilrc -q -I "$SRC_DIR" "$SRC_DIR/pilotmd.rcp" "$RES_DIR"
    m68k-palmos-gcc -O2 -Wall -I"$SRC_DIR" \
        -c "$SRC_DIR/pilotmd.c" -o "$BUILD_DIR/pilotmd.o"
    m68k-palmos-gcc -O2 "$BUILD_DIR/pilotmd.o" -o "$BUILD_DIR/pilotmd"
    build-prc -o "$OUTPUT_PRC" \
        "$SRC_DIR/pilotmd.def" \
        "$BUILD_DIR/pilotmd" \
        "$RES_DIR"/*.bin

    echo "Built: $OUTPUT_PRC ($(wc -c < "$OUTPUT_PRC" | tr -d ' ') bytes)"
}

compile_palm_docker_native() {
    local TOOLCHAIN="/palm/buildtools/toolchain/bin"
    local SDK="/palm/buildtools/palm-os-sdk-master/sdk-5r3/include"
    local PILRC="/palm/buildtools/pilrc3_2/bin/pilrc"
    local CC="$TOOLCHAIN/m68k-none-elf-gcc"
    local OBJCOPY="$TOOLCHAIN/m68k-none-elf-objcopy"
    local LKR="/palm/linker.lkr"

    echo "Compiling PilotMD.prc using m68k-none-elf-gcc + PilRC..."
    rm -rf "$BUILD_DIR"
    mkdir -p "$BUILD_DIR"

    "$CC" \
        -Os -m68000 -mno-align-int -mpcrel -fpic -fshort-enums -mshort \
        -ffunction-sections -fdata-sections \
        -Wall -Wextra -Wno-multichar -Wno-unused-parameter \
        -I"$SRC_DIR" \
        -isystem"$SDK" \
        -isystem"$SDK/Core" \
        -isystem"$SDK/Core/Hardware" \
        -isystem"$SDK/Core/System" \
        -isystem"$SDK/Core/UI" \
        -isystem"$SDK/Dynamic" \
        -isystem"$SDK/Libraries" \
        -isystem"$SDK/Libraries/PalmOSGlue" \
        -c "$SRC_DIR/pilotmd.c" -o "$BUILD_DIR/pilotmd.o"

    "$CC" \
        -Os -m68000 -mno-align-int -mpcrel -fpic -fshort-enums -mshort \
        -Wl,--gc-sections -Wl,-T "$LKR" \
        "$BUILD_DIR/pilotmd.o" -o "$BUILD_DIR/code0001.elf"

    "$OBJCOPY" -O binary "$BUILD_DIR/code0001.elf" "$BUILD_DIR/code0001.bin" \
        -j.vec -j.text -j.rodata

    # Standard Palm OS code 0 resource (aboveA5=0x28, belowA5=0, jtSize=8, jtOffset=0x20)
    printf '\x00\x00\x00\x28\x00\x00\x00\x00\x00\x00\x00\x08\x00\x00\x00\x20\x00\x00\x3f\x3c\x00\x01\xa9\xf0' \
        > "$BUILD_DIR/code0000.bin"

    # Standard Palm OS data 0 resource (empty RLE-compressed globals: required by SysAppStartup)
    printf '\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00' \
        > "$BUILD_DIR/data0000.bin"

    # Wrapper RCP to bundle code 0, code 1, data 0, and pref 0 into the final PRC
    cat > "$BUILD_DIR/pilotmd_ro.rcp" <<'EOF'
#include "pilotmd.rcp"
DATA "code" ID 0 "code0000.bin"
DATA "code" ID 1 "code0001.bin"
DATA "data" ID 0 "data0000.bin"
HEX "pref" ID 0 0x00 0x1e 0x00 0x00 0x10 0x00 0x00 0x00 0x10 0x00
EOF

    "$PILRC" -q -ro \
        -o "$OUTPUT_PRC" \
        -creator PlMD \
        -type appl \
        -name PilotMD \
        -I "$SRC_DIR" \
        -I "$BUILD_DIR" \
        "$BUILD_DIR/pilotmd_ro.rcp"

    echo "Built: $OUTPUT_PRC ($(wc -c < "$OUTPUT_PRC" | tr -d ' ') bytes)"
}

# 1. Classic prc-tools on PATH
if command -v m68k-palmos-gcc >/dev/null 2>&1 \
    && command -v pilrc >/dev/null 2>&1 \
    && command -v build-prc >/dev/null 2>&1; then
    compile_prc_tools
    exit 0
fi

# 2. Modern m68k-none-elf-gcc toolchain inside knickish/palm_docker
if [ -x /palm/buildtools/toolchain/bin/m68k-none-elf-gcc ] \
    && [ -x /palm/buildtools/pilrc3_2/bin/pilrc ]; then
    compile_palm_docker_native
    exit 0
fi

# 3. Fallback: invoke Docker container from host
DOCKER_IMAGE="${PILOTMD_DOCKER_IMAGE:-knickish/palm_docker:latest}"
DOCKER_PLATFORM="${PILOTMD_DOCKER_PLATFORM:-linux/amd64}"
if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
    echo "Local prc-tools not found; building with Docker ($DOCKER_IMAGE, $DOCKER_PLATFORM)..."
    docker run --rm \
        --platform "$DOCKER_PLATFORM" \
        -v "$ROOT_DIR:/workspace" \
        -w /workspace \
        --entrypoint /bin/bash \
        "$DOCKER_IMAGE" \
        -lc "./make-prc.sh"
    exit 0
fi

cat >&2 <<'EOF'
Error: Palm OS toolchain not found and Docker daemon is not running.

Start Docker Desktop and re-run ./make-prc.sh
(uses knickish/palm_docker:latest with --platform linux/amd64).
EOF
exit 1
