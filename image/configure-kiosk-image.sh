#!/usr/bin/env bash
set -euo pipefail

# Arguments are the mounted partitions of the disposable image under construction.
root=${1:?Pass the mounted Raspberry Pi OS root partition}
boot=${2:?Pass the mounted Raspberry Pi OS boot partition}
if [[ "$root" == / || "$boot" == / || "$root" == "$boot" ||
      ! -f "$root/etc/os-release" || ! -f "$boot/config.txt" ]]; then
    printf '%s\n' "Expected distinct staging directories for Raspberry Pi OS root and boot." >&2
    exit 1
fi

# Use Raspberry Pi OS's native first-boot user setup and desktop auto-login.
if [[ ! -x "$root/usr/lib/userconf-pi/userconf" ]] ||
   ! grep -Fq '/var/lib/userconf-pi/autologin' "$root/usr/bin/cancel-rename"; then
    printf '%s\n' "Raspberry Pi OS first-boot user and auto-login support is missing." >&2
    exit 1
fi
install -d -m 0755 "$root/var/lib/userconf-pi"
touch "$root/var/lib/userconf-pi/autologin"

# Clear any provisioning and connection state from these disposable partitions.
shopt -s nullglob dotglob
rm -f -- \
    "$boot"/{ssh,ssh.txt,userconf,userconf.txt,firstrun.sh,custom.toml,wpa_supplicant.conf,network-config,user-data} \
    "$root"/etc/NetworkManager/system-connections/* \
    "$root"/etc/wpa_supplicant/wpa_supplicant*.conf \
    "$root"/etc/systemd/network/*.{network,netdev,link} \
    "$root"/var/lib/NetworkManager/{secret_key,seen-bssids,timestamps,internal-*,*.lease} \
    "$root"/var/lib/dhcp/*.leases* \
    "$root"/etc/ssh/ssh_host_* \
    "$root"/home/*/.ssh/authorized_keys* \
    "$root"/root/.ssh/authorized_keys*

for ssh_unit in ssh.service ssh.socket; do
    if [[ -f "$root/usr/lib/systemd/system/$ssh_unit" || -f "$root/lib/systemd/system/$ssh_unit" ]]; then
        systemctl --root="$root" disable "$ssh_unit"
        if systemctl --root="$root" is-enabled --quiet "$ssh_unit"; then
            printf 'SSH is still enabled in the image: %s\n' "$ssh_unit" >&2
            exit 1
        fi
    fi
done

# The local kiosk password is deliberately the release's documented default.
password_hash=$(printf '%s\n' admin | openssl passwd -6 -stdin)
[[ "$password_hash" == '$6$'* ]]
printf 'admin:%s\n' "$password_hash" > "$boot/userconf.txt"
printf '%s\n' "Configured the admin kiosk account and scrubbed saved network and SSH configuration."
