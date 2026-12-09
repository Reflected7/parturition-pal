#!/usr/bin/env bash
set -euo pipefail
appdir=$(cd -- "$(dirname -- "$0")" && pwd)
source "$appdir/session-env.sh"

# Let the OS's first-run setup finish before covering the desktop.
for attempt in $(seq 1 300); do
    if ! pgrep -u "$(id -u)" -x piwiz >/dev/null; then
        cd "$appdir"
        exec /usr/bin/python3 "$appdir/kiosk_launcher.py" >>"$state_dir/kiosk.log" 2>&1
    fi
    sleep 1
done
printf '%s\n' "First-run setup is still open. Log in again to launch Parturition Pal." >>"$state_dir/kiosk.log"
