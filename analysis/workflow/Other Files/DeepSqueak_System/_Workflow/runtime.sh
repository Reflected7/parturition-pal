# Shared environment for the macOS launchers.
export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"

parturition_matlab() {
    local executable="${PARTURITION_MATLAB:-/Applications/MATLAB_R2026a.app/bin/matlab}"
    if [ ! -x "$executable" ]; then
        printf 'MATLAB executable not found at %s. Install R2026a or set PARTURITION_MATLAB to its executable path.\n' "$executable" >&2
        return 1
    fi
    printf '%s\n' "$executable"
}
