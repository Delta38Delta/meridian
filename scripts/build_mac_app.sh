#!/usr/bin/env bash
# Builds the double-clickable Mac app: dist/Meridian.app.
#
# Usage: ./scripts/build_mac_app.sh
#
# Needs the project's venv already created (see README "Setup"). Installs
# the desktop-only build dependencies (pywebview, pyinstaller) into it --
# these are not required for normal development or testing.
set -euo pipefail

cd "$(dirname "$0")/.."

if [ ! -d .venv ]; then
  echo "No .venv found -- create it first (see README Setup) before building the Mac app." >&2
  exit 1
fi

./.venv/bin/pip install -r requirements-desktop.txt
./.venv/bin/pyinstaller desktop/meridian.spec --noconfirm

echo
echo "Built: dist/Meridian.app"
echo "Drag it to /Applications. First launch: right-click -> Open (unsigned app, one-time Gatekeeper step)."
