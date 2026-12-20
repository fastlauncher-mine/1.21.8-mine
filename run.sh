#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"
PYTHON=python3
if ! command -v "$PYTHON" >/dev/null 2>&1; then
  echo "Python 3.11 or newer was not found."
  exit 1
fi
if [ ! -x ".venv/bin/python" ]; then
  "$PYTHON" -m venv .venv
fi
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt
exec .venv/bin/python launcher.py
