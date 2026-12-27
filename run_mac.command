#!/bin/bash
cd "$(dirname "$0")" || exit 1
if [ ! -x .venv/bin/python ]; then
  echo "First run: setting up. This takes a few minutes."
  python3 -m venv .venv || { echo "Python 3 was not found. Install it from https://www.python.org/downloads/"; exit 1; }
  .venv/bin/python -m pip install -q -r requirements.txt || { rm -rf .venv; echo "Setup failed. Check your internet connection and try again."; exit 1; }
fi
.venv/bin/python -m nba today
