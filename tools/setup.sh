#!/usr/bin/env bash
# Developer bootstrap for a fresh clone (offline; never contacts Maximo).
#   tools/setup.sh
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else "Python 3.10+ required")'
[ -d .venv ] || python3 -m venv .venv
. .venv/bin/activate
pip install -q -r requirements.txt
git config core.hooksPath .githooks
python -m unittest discover -s tests -q
python tools/migrate.py validate
cat <<'MSG'

Setup OK. Next:
  1. Read docs/RULES.md (the basics every migration must follow).
  2. Create your local DEV environment file from the example in environments/ (URL + API key; git-ignored).
  3. python tools/migrate.py bootstrap --env dev          # dry run: what the tenant still needs
     python tools/migrate.py preflight --env dev          # is every structure REST-usable?
MSG
