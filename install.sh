#!/usr/bin/env bash
set -euo pipefail
repo=$(cd -- "$(dirname -- "$0")" && pwd)
if (( EUID != 0 )); then
    printf '%s\n' "Run this installer with sudo on Raspberry Pi OS Desktop." >&2
    exit 1
fi
if [[ "$(dpkg --print-architecture)" != arm64 ]] || ! grep -q '^VERSION_CODENAME=trixie$' /etc/os-release; then
    printf '%s\n' "This candidate targets 64-bit Raspberry Pi OS Trixie with Desktop." >&2
    exit 1
fi
if ! command -v labwc >/dev/null || ! command -v pcmanfm >/dev/null; then
    printf '%s\n' "Install the Raspberry Pi OS with Desktop image first." >&2
    exit 1
fi
if [[ "${1:-}" == --offline-image ]]; then
    export DEBIAN_FRONTEND=noninteractive
fi
apt-get update
apt-get install -y --no-remove --no-install-recommends     alsa-utils ffmpeg findutils network-manager procps python3     python3-numpy python3-pil python3-pil.imagetk python3-tk rfkill udisks2     util-linux
install -d -m 0755 /opt/parturition-pal /etc/xdg/autostart /usr/share/applications
install -m 0644 "$repo"/recorder/*.py "$repo"/recorder/*.png /opt/parturition-pal/
for name in start_kiosk start_parturition_pal start_mic_test open_usv_drive; do
    install -m 0755 "$repo/recorder/$name.sh" /opt/parturition-pal/
done
install -m 0644 "$repo/recorder/session-env.sh" /opt/parturition-pal/
install -m 0644 "$repo/config/parturition-pal.desktop" /etc/xdg/autostart/
install -m 0644 "$repo/config/parturition-pal.desktop" /usr/share/applications/
printf '%s\n' "Parturition Pal installed. It launches when the desktop user signs in."
