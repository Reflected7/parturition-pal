#!/bin/bash
set -euo pipefail

PARENT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../.." && pwd -P)"
source "$PARENT/Other Files/DeepSqueak_System/_Workflow/runtime.sh"
SYSTEM="$PARENT/Other Files/DeepSqueak_System"
INPUT="$PARENT/1 - PUT_RAW_AUDIO_FILES_HERE"
COMPLETED="$PARENT/Completed_Analyses"
MATLAB_SCRIPT="$SYSTEM/_Workflow/Automated_Analysis/analyze_single_yolo3.m"
NETWORK="$SYSTEM/Networks/2025.02.18.Mouse.YoloR3.mat"

fail() {
    echo
    echo "ERROR: $*"
    exit 1
}

[ -d "$INPUT" ] || fail "Input folder not found: $INPUT"
[ -f "$MATLAB_SCRIPT" ] || fail "MATLAB analysis script missing: $MATLAB_SCRIPT"
[ -f "$NETWORK" ] || fail "Mouse YOLO R3 network missing: $NETWORK"
command -v python3 >/dev/null 2>&1 || fail "python3 was not found."
command -v ffmpeg >/dev/null 2>&1 || fail "ffmpeg was not found. Install it with: brew install ffmpeg"

matlab="$(parturition_matlab)"

mkdir -p "$COMPLETED"
WORK="$(mktemp -d /tmp/deepsqueak_concat.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT
SORTED_LIST="$WORK/sorted_files.txt"
CONCAT_LIST="$WORK/ffmpeg_concat.txt"
MANIFEST="$WORK/recording_manifest.json"
HELPER="$SYSTEM/_Workflow/Finalization/usv_workflow.py"
[ -f "$HELPER" ] || fail "Workflow helper missing: $HELPER"

# Validate samples, preserve the exact source-to-concatenation map and clock times.
# One recording/microphone per run; no audio is deleted here.
python3 "$HELPER" prepare "$INPUT" "$SORTED_LIST" "$CONCAT_LIST" "$MANIFEST"

COUNT="$(wc -l < "$SORTED_LIST" | tr -d ' ')"
FIRST_FILE="$(head -n 1 "$SORTED_LIST")"
FIRST_NAME="$(basename "$FIRST_FILE")"
SESSION_BASE="$(printf '%s' "$FIRST_NAME" | sed -E 's/_[0-9]+\.wav$//I')"
[ -n "$SESSION_BASE" ] || SESSION_BASE="USV_recording"

RUN_FOLDER="$COMPLETED/${SESSION_BASE}_analysis"
NUMBER=2
while [ -e "$RUN_FOLDER" ] || [ -e "${RUN_FOLDER}_ANALYSIS_FAILED" ]; do
    RUN_FOLDER="$COMPLETED/${SESSION_BASE}_analysis_$NUMBER"
    NUMBER=$((NUMBER + 1))
done

OUTPUT="$RUN_FOLDER/Candidate_Review/Analysis_Output"
RAW="$RUN_FOLDER/Raw_Audio_Files"
LOGS="$RUN_FOLDER/Logs"
mkdir -p "$OUTPUT" "$RAW" "$LOGS"
cp "$MANIFEST" "$LOGS/recording_manifest.json"
cp "$CONCAT_LIST" "$LOGS/ffmpeg_concat_list.txt"

ANALYSIS_WAV="$OUTPUT/${SESSION_BASE}_concatenated.wav"

echo "============================================================"
echo "DEEPSQUEAK COMPLETE RECORDING ANALYSIS"
echo "============================================================"
echo
echo "Validated raw segments: $COUNT"
echo "Original sequence and clock times are preserved in Logs/recording_manifest.json."
echo "Concatenated RF64 WAV:"
echo "$ANALYSIS_WAV"
echo
echo "Detector:"
echo "$NETWORK"
echo

# RF64 avoids the standard 4 GB WAV limit. Stream copy preserves the original samples.
set +e
ffmpeg -hide_banner -loglevel info -f concat -safe 0 -i "$CONCAT_LIST" \
    -map 0:a:0 -c:a copy -rf64 always -y "$ANALYSIS_WAV" \
    2>&1 | tee "$LOGS/concatenation_log.txt"
FFMPEG_STATUS=${PIPESTATUS[0]}
set -e

if [ "$FFMPEG_STATUS" -ne 0 ] || [ ! -s "$ANALYSIS_WAV" ]; then
    mv "$RUN_FOLDER" "${RUN_FOLDER}_ANALYSIS_FAILED"
    fail "Concatenation failed. Raw files remain in the input folder. Details: ${RUN_FOLDER}_ANALYSIS_FAILED/Logs/concatenation_log.txt"
fi

export DEEPSQUEAK_HELPER="$HELPER"
export DEEPSQUEAK_PYTHON="$(command -v python3)"
export DEEPSQUEAK_ANALYSIS_FOLDER="$RUN_FOLDER"
export DEEPSQUEAK_ROOT="$SYSTEM"
export DEEPSQUEAK_INPUT_WAV="$ANALYSIS_WAV"
export DEEPSQUEAK_OUTPUT_DIR="$OUTPUT"
export DEEPSQUEAK_NETWORK="$NETWORK"

set +e
export PARTURITION_DETECTOR_SCRIPT="$MATLAB_SCRIPT"
"$matlab" -batch "run(getenv('PARTURITION_DETECTOR_SCRIPT'))" \
    2>&1 | tee "$LOGS/analysis_log.txt"
MATLAB_STATUS=${PIPESTATUS[0]}
set -e

if [ "$MATLAB_STATUS" -ne 0 ]; then
    mv "$RUN_FOLDER" "${RUN_FOLDER}_ANALYSIS_FAILED"
    fail "MATLAB analysis failed. Raw files remain in the input folder. Details: ${RUN_FOLDER}_ANALYSIS_FAILED/Logs/analysis_log.txt"
fi

# Archive the exact validated segments only after concatenation and MATLAB analysis both succeed.
while IFS= read -r source; do
    mv "$source" "$RAW/"
done < "$SORTED_LIST"

cat > "$RUN_FOLDER/README_ANALYSIS.txt" <<EOF
DeepSqueak complete recording analysis

Session base: $SESSION_BASE
Raw segment count: $COUNT
Segment order, duration, and clock mapping: Logs/recording_manifest.json
Concatenated audio: Candidate_Review/Analysis_Output/$(basename "$ANALYSIS_WAV")
Detector: 2025.02.18.Mouse.YoloR3
Raw segments: Raw_Audio_Files
Logs and segment manifest: Logs

The raw segments were sorted by their final numeric suffix. Clock timestamps are derived from source filenames or a user-supplied start time, not assumed to be embedded in the concatenated WAV.
Step 2 keeps ALL original segments, moving them to Raw_Audio_Files only after analysis succeeds.
Step 3 reviews candidates and resumes saved decisions.
Step 4 exports accepted calls with original source names, clock times, and MATLAB spectrogram PNGs.
Step 5 requests explicit confirmation before permanently deleting unneeded audio.
Do not delete the concatenated recording manually before Step 4 completes.
EOF

echo
echo "============================================================"
echo "ANALYSIS COMPLETE"
echo "============================================================"
echo "Completed folder:"
echo "$RUN_FOLDER"
echo
echo "Raw input folder is now clear of the analyzed WAV segments."
open "$RUN_FOLDER"
