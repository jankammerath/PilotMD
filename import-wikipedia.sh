#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [ $# -lt 1 ]; then
    echo "Usage: $0 <wikipedia_url> [output_dir]" >&2
    echo "Example: $0 https://en.wikipedia.org/wiki/PalmPilot" >&2
    exit 1
fi

if ! command -v python3 >/dev/null 2>&1; then
    echo "Error: python3 is required." >&2
    exit 1
fi

URL="$1"
OUTPUT_DIR="${2:-$ROOT_DIR/markdown}"

python3 "$ROOT_DIR/cli/import_wikipedia.py" "$URL" --output-dir "$OUTPUT_DIR"
echo "Next: run ./make-pdb.sh to compile PilotMD-Docs.pdb"
