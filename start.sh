#!/bin/sh
cd "$(dirname "$0")" || exit 1
if [ ! -x .venv/bin/python ]; then
  echo "Setting up. This happens once and takes a few minutes."
  python3 -m venv .venv || exit 1
fi
if ! cmp -s requirements.txt .venv/ready; then
  echo "Installing what the app needs. This takes a few minutes."
  .venv/bin/python -m pip install -q -r requirements.txt && cp requirements.txt .venv/ready || exit 1
fi
exec .venv/bin/python app.py
