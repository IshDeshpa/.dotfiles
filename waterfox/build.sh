#!/usr/bin/env bash
# Package tab-clusterer into tab-clusterer.xpi (next to this script).
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
out="$here/tab-clusterer.xpi"
rm -f "$out"
cd "$here/tab-clusterer"
zip -qr "$out" . -x README.md
echo "Built $out"
