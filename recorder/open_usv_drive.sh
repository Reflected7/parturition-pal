#!/usr/bin/env bash
set -euo pipefail
appdir=$(cd -- "$(dirname -- "$0")" && pwd)
source "$appdir/session-env.sh"
media_dir="/media/$(id -un)"
mkdir -p "$state_dir"
path="$media_dir/USV_FLASH"
if ! mountpoint -q -- "$path"; then
    path=$media_dir
fi
if [ ! -d "$path" ]; then
    path="$HOME"
fi
exec pcmanfm "$path"
