#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INPUT_DIR="${1:-$ROOT_DIR/markdown}"
OUTPUT_PDB="${2:-$ROOT_DIR/PilotMD-Docs.pdb}"
DB_NAME="${3:-PilotMD-Docs}"

if ! command -v python3 >/dev/null 2>&1; then
    echo "Error: python3 is required to build the PDB." >&2
    exit 1
fi

echo "Building PilotMD PDB from: $INPUT_DIR"
python3 "$ROOT_DIR/cli/pilotmd.py" \
    --input "$INPUT_DIR" \
    --output "$OUTPUT_PDB" \
    --name "$DB_NAME"
