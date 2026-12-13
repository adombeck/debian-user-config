#!/bin/bash

set -eu

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"

sudo apt-get install -y guake

echo "Loading guake config"
dconf load /org/guake/ < "$DIR/guake.dconf"

echo "Installing Copilot and Claude session recovery at Guake startup"
mkdir -p "$HOME/.local/bin" "$HOME/.copilot/extensions"
for target in "$HOME/.local/bin/guake-copilot-recovery" "$HOME/.copilot/extensions/guake-recovery"; do
    if [[ -e "$target" && ! -L "$target" ]]; then
        echo "Refusing to overwrite $target" >&2
        exit 1
    fi
done
ln -sfn "$DIR/../scripts/guake-copilot-recovery" "$HOME/.local/bin/guake-copilot-recovery"
ln -sfn "$DIR/../copilot/extensions/guake-recovery" "$HOME/.copilot/extensions/guake-recovery"
gsettings set guake.general startup-script "$HOME/.local/bin/guake-copilot-recovery"

# claude.real is started without the wrapper which registers a session.
ZSH_FUNCTION="source '$(realpath "$DIR/claude-recovery.zsh")'"
if ! grep -qxF "$ZSH_FUNCTION" "$HOME/.zshrc" 2>/dev/null; then
    printf '\n%s\n' "$ZSH_FUNCTION" >>"$HOME/.zshrc"
fi

echo "Adding keybinding to toggle Guake via F10"
"$DIR/../gnome-config/set-gnome-keybinding.py" "Toggle Guake" "guake --toggle" "F10"
