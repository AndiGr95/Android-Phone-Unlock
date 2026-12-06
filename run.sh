#!/bin/sh
# Start the pattern unlock helper. Close scrcpy first.
cd "$(dirname "$0")"
[ -x .venv/bin/python ] || { python3 -m venv .venv && .venv/bin/pip install -q pyusb; }
exec .venv/bin/python unlock_helper.py "$@"
