#!/usr/bin/env bash
# Refresh the vendored maxdev engine from a TMG_Max_Dev checkout at a chosen ref.
#   tools/sync_engine.sh /path/to/TMG_Max_Dev [ref]
# Commit the result on its own branch; CI runs the full suite against the new engine.
set -euo pipefail
SRC=${1:?path to TMG_Max_Dev checkout}; REF=${2:-HEAD}
ROOT=$(cd "$(dirname "$0")/.." && pwd)
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
git -C "$SRC" archive "$REF" maxdev catalog/templates tests/fake_maximo.py tests/license_fixture.py | tar -x -C "$TMP"
rsync -a --delete --exclude ENGINE_VERSION "$TMP/maxdev/" "$ROOT/maxdev/"
rsync -a --delete "$TMP/catalog/templates/" "$ROOT/catalog/templates/"
cp "$TMP/tests/fake_maximo.py" "$TMP/tests/license_fixture.py" "$ROOT/tests/"
SHA=$(git -C "$SRC" rev-parse --short "$REF")
VER=$(grep '^version' "$SRC/pyproject.toml" | cut -d'"' -f2)
echo "source: github.com/themaximoguys/TMG_Max_Dev@$SHA (maxdev $VER)" > "$ROOT/maxdev/ENGINE_VERSION"
echo "engine synced to TMG_Max_Dev@$SHA — run: python3 -m unittest discover -s tests"
