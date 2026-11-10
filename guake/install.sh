#!/bin/bash

set -eu

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"

sudo apt-get install -y guake

echo "Installing Guake launcher with persistent tab labels"
mkdir -p "$HOME/.local/bin"
launcher="$HOME/.local/bin/guake"
if [[ -e "$launcher" && ! -L "$launcher" ]]; then
    echo "Refusing to overwrite $launcher" >&2
    exit 1
fi
ln -sfn "$DIR/guake" "$launcher"

echo "Loading guake config"
dconf load /org/guake/ < "$DIR/guake.dconf"

echo "Adding keybinding to toggle Guake via F10"
set-gnome-keybinding.py "Toggle Guake" "guake --toggle" "F10"
