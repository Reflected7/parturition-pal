#!/usr/bin/env bash
set -eu
appdir=$(cd -- "$(dirname -- "$0")" && pwd)
source "$appdir/session-env.sh"
exec 9>"$state_dir/recorder.lock"
flock -n 9 || exit 0
/usr/bin/python3 "$appdir/parturition_pal_splash_launcher.py" >>"$state_dir/recorder.log" 2>&1 || true
/usr/bin/python3 "$appdir/usv_status_app.py" >>"$state_dir/recorder.log" 2>&1 ||
    printf 'Recorder exited with status %s\n' "$?" >>"$state_dir/recorder.log"
flock -u 9
exec 9>&-
exec "$appdir/start_kiosk.sh"
