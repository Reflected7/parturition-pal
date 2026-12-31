#!/bin/bash
set -euo pipefail
PARENT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
source "$PARENT/Other Files/DeepSqueak_System/_Workflow/runtime.sh"
SYSTEM="$PARENT/Other Files/DeepSqueak_System"
HELPER="$SYSTEM/_Workflow/Finalization/usv_workflow.py"
COMPLETED="$PARENT/Completed_Analyses"
trap 'status=$?; if [ "$status" -ne 0 ]; then echo "Step stopped. See the error above."; fi; read -r -p "Press Return to close..." _ || true' EXIT
SELECTED_FOLDER="$(osascript - "$COMPLETED" <<'APPLESCRIPT'
on run argv
set chosenFolder to choose folder with prompt "Choose ONE recording analysis folder inside Completed_Analyses" default location POSIX file (item 1 of argv)
return POSIX path of chosenFolder
end run
APPLESCRIPT
)" || exit 0
SELECTED_FOLDER="${SELECTED_FOLDER%/}"
python3 "$HELPER" cleanup "$SELECTED_FOLDER"
open "$SELECTED_FOLDER"
