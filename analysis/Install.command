#!/bin/bash
set -euo pipefail

package="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
destination="${1:-$HOME/Documents/DeepSqueak}"
reference_commit=465db149556eda6e57851a712696dadefabcf30f
model_hash=3fcaa81d5e877891907da4e1521796d5be9990ab06033760867834da0e052ebf
stage=
trap '
    result=$?
    if [ -n "$stage" ]; then rm -rf "$stage"; fi
    if [ -t 0 ]; then read -r -p "Press Return to close..." _ || true; fi
    exit "$result"
' EXIT

fail() { printf 'Installation stopped: %s\n' "$*" >&2; exit 1; }

[ "$(uname -s)" = Darwin ] && [ "$(uname -m)" = arm64 ] || fail "Run on an Apple silicon Mac."
export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"
case "$destination" in
    /*) ;;
    *) destination="$PWD/$destination" ;;
esac
[ ! -e "$destination" ] && [ ! -L "$destination" ] || fail "The folder already exists: $destination. Use another destination."

command -v python3 >/dev/null || fail "Install Python 3 first."
command -v ffmpeg >/dev/null || fail "Install FFmpeg first."
git --version >/dev/null || fail "Install the Xcode Command Line Tools first."

parent="$(dirname "$destination")"
mkdir -p "$parent"
stage="$(mktemp -d "$parent/.parturition-pal-install.XXXXXXXX")"
project="$stage/analysis"
deep_squeak="$project/Other Files/DeepSqueak_System"
mkdir -p "$deep_squeak" "$project/1 - PUT_RAW_AUDIO_FILES_HERE" "$project/Completed_Analyses"

printf 'Downloading DeepSqueak at %s...\n' "$reference_commit"
git -C "$deep_squeak" init -q
git -C "$deep_squeak" fetch --depth=1 https://github.com/DrCoffey/DeepSqueak.git "$reference_commit"
git -C "$deep_squeak" checkout -q --detach FETCH_HEAD
model="$deep_squeak/Networks/2025.02.18.Mouse.YoloR3.mat"
[ -f "$model" ] || fail "The pinned checkout did not supply the Mouse YOLO R3 model."
printf '%s  %s\n' "$model_hash" "$model" | shasum -a 256 -c -
rm -rf "$deep_squeak/.git"
cp -R "$package/workflow/." "$project/"
cp "$package/README.md" "$project/"
chmod +x "$project"/*.command

[ ! -e "$destination" ] && [ ! -L "$destination" ] || fail "The destination appeared during installation: $destination"
python3 - "$project" "$destination" <<'PYTHON'
import os
import sys
from pathlib import Path

source, destination = map(Path, sys.argv[1:])
if destination.exists() or destination.is_symlink():
    raise SystemExit(f"The destination already exists: {destination}")
os.rename(source, destination)
PYTHON
printf 'Installed in %s\nOpen the README and start with Step 2.\n' "$destination"
