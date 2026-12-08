#!/bin/bash

set -eu

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"

# Install gnome-shell extensions
if [ ! -e "${DIR}/extensions/gnome-clipboard-history/bundle.zip" ]; then
    make -C "${DIR}/extensions/gnome-clipboard-history" bundle
fi
gnome-extensions install --force "${DIR}/extensions/gnome-clipboard-history/bundle.zip"

(cd "${DIR}/extensions/activate-window-by-title" && zip -q /tmp/activate-window-by-title.zip extension.js metadata.json LICENSE)
gnome-extensions install --force /tmp/activate-window-by-title.zip
rm /tmp/activate-window-by-title.zip


# Load the GNOME config
dconf load /org/gnome/ < "$DIR/gnome.dconf"

# Put clipboard push and pull at the top of the GSConnect device menus.
# Device IDs differ between machines, so this can't be part of gnome.dconf.
# Rerun this script after pairing a new device.
gsconnect_devices=/org/gnome/shell/extensions/gsconnect/device/
for device in $(dconf list "$gsconnect_devices"); do
    dconf write "${gsconnect_devices}${device}menu-actions" \
        "['clipboardPush', 'clipboardPull', 'sms', 'ring', 'mount', 'commands', 'share', 'photo', 'keyboard']"
done

# Enable udisks TCRYPT support
sudo touch /etc/udisks2/tcrypt.conf

