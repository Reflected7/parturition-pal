#!/usr/bin/env bash
set -euo pipefail
repo=$(cd -- "$(dirname -- "$0")/.." && pwd)
source "$repo/image/raspios.env"

if (( EUID != 0 )) || [[ "$(uname -m)" != aarch64 ]]; then
    printf '%s\n' "Run with sudo on an ARM64 Linux builder with loop devices and mount access." >&2
    exit 1
fi
output_dir=${1:-"$repo/dist"}
mkdir -p -- "$output_dir"
output_dir=$(cd -- "$output_dir" && pwd -P)
image_name=Parturition-Pal-Raspberry-Pi-5-arm64.img.xz
if [[ -e "$output_dir/$image_name" || -e "$output_dir/$image_name.sha256" ]]; then
    printf '%s\n' "An image with this name already exists in $output_dir. Choose another output directory." >&2
    exit 1
fi

# Keep the build on the output filesystem so the completed image can be renamed into place.
work=$(mktemp -d -- "$output_dir/.ppal-build.XXXXXXXX")
root="$work/root"
boot="$work/boot"
loop=""
resolver_staged=0
policy_staged=0
mkdir -- "$root" "$boot"

restore_configuration() {
    if (( policy_staged )); then
        rm -f -- "$root/usr/sbin/policy-rc.d"
        if [[ -e "$work/policy-rc.d" || -L "$work/policy-rc.d" ]]; then
            mv -- "$work/policy-rc.d" "$root/usr/sbin/policy-rc.d"
        fi
        policy_staged=0
    fi
    if (( resolver_staged )); then
        rm -f -- "$root/etc/resolv.conf"
        if [[ -e "$work/resolv.conf" || -L "$work/resolv.conf" ]]; then
            mv -- "$work/resolv.conf" "$root/etc/resolv.conf"
        fi
        resolver_staged=0
    fi
}

unmount_root() {
    local path
    for path in "$root/proc" "$root/dev" "$boot" "$root"; do
        if mountpoint -q -- "$path"; then
            umount -- "$path" || return 1
        fi
    done
}

cleanup() {
    local rc=$?
    trap - EXIT
    if mountpoint -q -- "$root"; then
        restore_configuration
    fi
    if ! unmount_root; then
        printf 'Unmount failed. Inspect the build directory at %s\n' "$work" >&2
        exit 1
    fi
    if [[ -n "$loop" ]]; then
        losetup -d "$loop"
    fi
    rm -rf -- "$work"
    exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

curl --fail --location --retry 3 --silent --show-error "$BASE_IMAGE_URL" -o "$work/base.img.xz"
printf '%s  %s\n' "$BASE_IMAGE_SHA256" "$work/base.img.xz" | sha256sum --check -
xz -dc "$work/base.img.xz" > "$work/parturition-pal.img"
rm -- "$work/base.img.xz"

# The official Desktop image has its ext4 root partition last. Add space for dependencies.
parted -ms "$work/parturition-pal.img" print | awk -F: '
    $1 ~ /^[0-9]+$/ {last=$1; fs=$5}
    END {exit !(last == "2" && fs == "ext4")}
'
truncate -s +768M "$work/parturition-pal.img"
parted -s "$work/parturition-pal.img" resizepart 2 100%
loop=$(losetup --find --show --partscan -- "$work/parturition-pal.img")
root_device="${loop}p2"
boot_device="${loop}p1"
for attempt in $(seq 1 10); do
    [[ -b "$root_device" && -b "$boot_device" ]] && break
    sleep 1
done
[[ "$(blkid -p -s TYPE -o value "$root_device")" == ext4 ]]
[[ "$(blkid -p -s TYPE -o value "$boot_device")" == vfat ]]
fsck_status=0
e2fsck -pf "$root_device" || fsck_status=$?
(( fsck_status <= 1 ))
resize2fs "$root_device"
mount "$root_device" "$root"
mount "$boot_device" "$boot"

# Apply only this project's files and dependencies to the vendor image.
install -d "$root/tmp/parturition-pal-build"
cp -a -- "$repo/install.sh" "$repo/config" "$repo/recorder" "$root/tmp/parturition-pal-build/"
if [[ -e "$root/etc/resolv.conf" || -L "$root/etc/resolv.conf" ]]; then
    mv -- "$root/etc/resolv.conf" "$work/resolv.conf"
fi
resolver_staged=1
cp -L -- /etc/resolv.conf "$root/etc/resolv.conf"
if [[ -e "$root/usr/sbin/policy-rc.d" || -L "$root/usr/sbin/policy-rc.d" ]]; then
    mv -- "$root/usr/sbin/policy-rc.d" "$work/policy-rc.d"
fi
policy_staged=1
printf '#!/bin/sh\nexit 101\n' > "$root/usr/sbin/policy-rc.d"
chmod 0755 "$root/usr/sbin/policy-rc.d"
mount --bind /dev "$root/dev"
mount -t proc proc "$root/proc"
chroot "$root" /bin/bash /tmp/parturition-pal-build/install.sh --offline-image
chroot "$root" /usr/bin/apt-get clean
chroot "$root" /usr/bin/python3 -c 'import tkinter, numpy; from PIL import ImageTk'
rm -rf -- "$root/tmp/parturition-pal-build" "$root/var/lib/apt/lists/"*
restore_configuration
bash "$repo/image/configure-kiosk-image.sh" "$root" "$boot"
sync
unmount_root
losetup -d "$loop"
loop=""

# GitHub Releases require each attached file to be under 2 GiB.
xz -T2 -c -6 "$work/parturition-pal.img" > "$work/$image_name"
if (( $(stat -c %s "$work/$image_name") >= 2147483648 )); then
    printf '%s\n' "Image exceeds the GitHub Releases asset limit. Keep the build artifact and use another distribution host." >&2
fi
(
    cd -- "$work"
    sha256sum "$image_name" > "$image_name.sha256"
)
mv -- "$work/$image_name" "$work/$image_name.sha256" "$output_dir/"
printf 'Image and checksum written to %s\n' "$output_dir"
