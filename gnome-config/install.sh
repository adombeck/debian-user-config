#!/bin/bash

set -eu

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"

# Install gnome-shell extensions
# Fetch the release matching the running GNOME Shell, because old releases
# don't load on newer shells.
shell_version=$(gnome-shell --version | grep -oE '[0-9]+' | head -n1)
clipboard_zip=$(mktemp --suffix=.zip)
curl -fsSL -o "$clipboard_zip" \
    "https://extensions.gnome.org/download-extension/clipboard-history@alexsaveau.dev.shell-extension.zip?shell_version=${shell_version}"
gnome-extensions install --force "$clipboard_zip"
rm "$clipboard_zip"

(cd "${DIR}/extensions/activate-window-by-title" && zip -q /tmp/activate-window-by-title.zip extension.js metadata.json LICENSE)
gnome-extensions install --force /tmp/activate-window-by-title.zip
rm /tmp/activate-window-by-title.zip


(cd "${DIR}/extensions/pip-layout" && zip -q /tmp/pip-layout.zip extension.js metadata.json)
gnome-extensions install --force /tmp/pip-layout.zip
rm /tmp/pip-layout.zip

# Load the GNOME config
dconf load /org/gnome/ < "$DIR/gnome.dconf"

# The Dell monitor scripts control the monitor with ddcutil. Its udev rules give
# the logged in user access to the monitor.
sudo apt-get install -y ddcutil
sudo udevadm trigger

# Keyboard shortcuts for the Dell monitor scripts. This
# has to come after loading the GNOME config, which can replace the list of
# custom shortcuts.
"$DIR/set-gnome-keybinding.py" "Toggle PIP" "$HOME/.local/bin/toggle-pip" "<Super><Control>p"
"$DIR/set-gnome-keybinding.py" "USB to left laptop" "$HOME/.local/bin/switch-usb left" "<Control><Super>Left"
"$DIR/set-gnome-keybinding.py" "USB to right laptop" "$HOME/.local/bin/switch-usb right" "<Control><Super>Right"

# Other keyboard shortcuts
"$DIR/set-gnome-keybinding.py" "Magic Shortcut" "$HOME/.local/bin/magic-shortcut" "<Shift><Control>q"
"$DIR/set-gnome-keybinding.py" "Toggle Sound Output Device" "toggle-sound-output" "<Shift><Control>o"

# Put clipboard push and pull at the top of the GSConnect device menus.
# Device IDs differ between machines, so this can't be part of gnome.dconf.
# Rerun this script after pairing a new device.
gsconnect_devices=/org/gnome/shell/extensions/gsconnect/device/
for device in $(dconf list "$gsconnect_devices"); do
    dconf write "${gsconnect_devices}${device}menu-actions" \
        "['clipboardPush', 'clipboardPull', 'sms', 'ring', 'mount', 'commands', 'share', 'photo', 'keyboard']"
done

# With GJS 1.88, GSConnect can't read or set the clipboard: the last two
# arguments of its D-Bus handler arrive swapped, so every request fails.
# Log out and back in to load the patched file.
gsconnect_clipboard=/usr/share/gnome-shell/extensions/gsconnect@andyholmes.github.io/shell/clipboard.js
gjs_version=$(dpkg-query -W -f='${Version}' gjs 2>/dev/null || true)
if [[ $gjs_version == 1.88.* && -f $gsconnect_clipboard ]]; then
    sudo sed -i 's/_onHandleMethodCall(iface, name, parameters, invocation)/_onHandleMethodCall(iface, name, invocation, parameters)/' \
        "$gsconnect_clipboard"
fi

# Enable udisks TCRYPT support
sudo touch /etc/udisks2/tcrypt.conf

