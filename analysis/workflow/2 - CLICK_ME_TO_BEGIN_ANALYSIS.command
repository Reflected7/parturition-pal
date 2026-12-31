#!/bin/bash
set -euo pipefail

PARENT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
source "$PARENT/Other Files/DeepSqueak_System/_Workflow/runtime.sh"
INPUT="$PARENT/1 - PUT_RAW_AUDIO_FILES_HERE"
COMPLETED="$PARENT/Completed_Analyses"

RUNNER="$PARENT/Other Files/DeepSqueak_System/_Workflow/Automated_Analysis/run_complete_analysis.sh"

if [ -t 1 ]; then clear; fi

echo "============================================================"
echo "        DEEPSQUEAK COMPLETE RECORDING ANALYSIS"
echo "============================================================"
echo
echo "Input:"
echo "  1 - PUT_RAW_AUDIO_FILES_HERE"
echo
echo "Completed recordings:"
echo "  Completed_Analyses"
echo

if [ ! -f "$RUNNER" ]; then
    echo "ERROR: Internal analysis runner is missing:"
    echo "$RUNNER"
    echo
    if [ -t 0 ]; then read -r -p "Press Return to close..." _ || true; fi
    exit 1
fi

bash "$RUNNER"

echo
if [ -t 0 ]; then read -r -p "Press Return to close..." _ || true; fi
