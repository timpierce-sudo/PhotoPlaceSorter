#!/bin/bash
# Builds "Photo Place Sorter" as a standalone desktop app with PyInstaller.
# Run on your Mac from Terminal:
#   cd ~/Desktop/PythonProject/PhotoPlaceSorter
#   ./build_app.sh
# (On Windows, run the same pyinstaller command from a terminal; see README.)
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -x .venv/bin/python ]; then
  echo "Creating .venv ..."
  python3 -m venv .venv
fi
.venv/bin/python -c "import tkinter" || {
  echo "This Python has no Tkinter. Install Python from python.org, or: brew install python-tk"; exit 1; }

echo "Installing dependencies ..."
.venv/bin/pip install --upgrade pip --quiet
.venv/bin/pip install --quiet -r requirements.txt pyinstaller pyinstaller-hooks-contrib

echo "Running tests ..."
.venv/bin/pip install --quiet pytest
.venv/bin/python -m pytest -q tests

echo "Building ..."
rm -rf build dist "Photo Place Sorter.spec"
.venv/bin/pyinstaller \
  --noconfirm \
  --windowed \
  --name "Photo Place Sorter" \
  --osx-bundle-identifier com.timpierce.photoplacesorter \
  --collect-all pillow_heif \
  --collect-all av \
  --collect-all holidays \
  run.py

echo
echo "Done: $(pwd)/dist/Photo Place Sorter.app"
echo "First launch: right-click the app, choose Open, then confirm (it isn't notarized by Apple)."
