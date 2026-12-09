#!/usr/bin/env bash
set -euo pipefail

if [[ "$(id -u)" != 0 || "$(awk '/^NoNewPrivs:/ {print $2}' /proc/self/status)" == 1 ]]; then
    echo "error: run sudo $0 from a normal host shell" >&2
    exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
for policy in debian-user-config-copilot-lxd debian-user-config-copilot-lxd-namespace; do
    install -o root -g root -m 644 "$SCRIPT_DIR/$policy" "/etc/apparmor.d/$policy"
    apparmor_parser -r "/etc/apparmor.d/$policy"
done
echo "Installed the AppArmor policy for Copilot's rootless private LXD."
