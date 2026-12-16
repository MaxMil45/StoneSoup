#!/usr/bin/env sh
# One-command launcher for macOS and Linux. Usage: ./start.sh [linear|radar] [tracks]
set -e
cd "$(dirname "$0")"
scenario="${1:-linear}"
py=backend/.venv/bin/python
[ -x "$py" ] || python3 -m venv backend/.venv
"$py" -c "import stonesoup, websockets, scipy" 2>/dev/null || "$py" -m pip install -r backend/requirements.txt
[ -d frontend/node_modules/vite ] || (cd frontend && npm ci)
"$py" backend/stream.py --scenario "$scenario" --tracks "${2:-25}" &
producer=$!
trap 'kill $producer 2>/dev/null' EXIT INT TERM
cd frontend && node node_modules/vite/bin/vite.js --host 127.0.0.1 --open
