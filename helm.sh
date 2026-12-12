#!/bin/sh
# Helm, the ai-rules app. Run it (or double-click it); Ctrl+C or closing the window stops it.
cd "$(dirname "$0")/app" || exit 1
for py in python3 python; do
  if command -v "$py" >/dev/null 2>&1 && "$py" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)'; then
    exec "$py" scripts/orchestrate.py app
  fi
done
echo "Helm needs Python 3.8 or newer: https://www.python.org/downloads/"
