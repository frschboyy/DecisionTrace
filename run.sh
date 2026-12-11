#!/usr/bin/env sh
# One-command setup and run for macOS/Linux: ./run.sh   (add --reset for a fresh demo store)
set -e
cd "$(dirname "$0")"
PORT="${PORT:-8000}"
PY=.venv/bin/python

if [ ! -x "$PY" ]; then
  echo "Creating Python 3.12 virtualenv..."
  if command -v uv >/dev/null 2>&1; then uv venv --seed --python 3.12 .venv
  elif command -v python3.12 >/dev/null 2>&1; then python3.12 -m venv .venv
  else echo "Python 3.12 not found. Install it, or install uv (https://docs.astral.sh/uv/)." >&2; exit 1
  fi
fi
"$PY" -m pip install -q -r requirements.txt

if [ ! -f frontend/dist/index.html ]; then
  command -v npm >/dev/null 2>&1 || { echo "Node.js 20+ is needed to build the frontend." >&2; exit 1; }
  echo "Building the frontend..."
  npm --prefix frontend ci
  npm --prefix frontend run build
fi

[ "$1" = "--reset" ] && "$PY" -m backend.seed.seed --reset

printf '\nDecisionTrace is starting at http://localhost:%s  (Ctrl+C to stop)\n\n' "$PORT"
exec "$PY" -m uvicorn backend.api.app:app --host 127.0.0.1 --port "$PORT"
