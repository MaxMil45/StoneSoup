#!/usr/bin/env sh
# One-command launcher for macOS and Linux. Usage: ./start.sh [linear|radar] [tracks] [--live]
set -e
cd "$(dirname "$0")"
live=
if [ "${1:-}" = --live ]; then live=--live; shift; fi
if [ "${3:-}" = --live ]; then live=--live; fi
scenario="${1:-linear}"
if [ -n "$live" ]; then
  limit=32
  if [ "$scenario" = radar ]; then limit=25; fi
  if [ "${2:-25}" -gt "$limit" ]; then echo "Live $scenario allows up to $limit tracks." >&2; exit 1; fi
fi
py=backend/.venv/bin/python
[ -x "$py" ] || python3 -m venv backend/.venv
"$py" -c "import stonesoup, websockets, scipy" 2>/dev/null || "$py" -m pip install -r backend/requirements.txt
[ -d frontend/node_modules/vite ] || (cd frontend && npm ci)
"$py" backend/stream.py --scenario "$scenario" ${2:+--tracks "$2"} $live &
producer=$!
trap 'kill $producer 2>/dev/null' EXIT INT TERM
cd frontend && node node_modules/vite/bin/vite.js --host 127.0.0.1 --open
