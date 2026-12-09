#!/usr/bin/env bash
set -euo pipefail
appdir=$(cd -- "$(dirname -- "$0")" && pwd)
source "$appdir/session-env.sh"
exec /usr/bin/python3 "$appdir/microphone_test.py" >>"$state_dir/mic_test.log" 2>&1
