#!/bin/bash

set -eu

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"

mkdir -p "$HOME/.copilot/extensions" "$HOME/.copilot/instructions"

install_symlink() {
    local source="$1"
    local target="$2"

    if [ -L "$target" ]; then
        rm -- "$target"
    elif [ -e "$target" ]; then
        if [ -e "$target.orig" ] || [ -L "$target.orig" ]; then
            echo >&2 "Refusing to overwrite existing backup: $target.orig"
            return 1
        fi
        echo >&2 "Moving existing $target to $target.orig"
        mv -- "$target" "$target.orig"
    fi

    ln -s -- "$source" "$target"
    echo >&2 "Installed Copilot configuration: $target"
}

install_symlink "$DIR/copilot-instructions.md" "$HOME/.copilot/copilot-instructions.md"

for instruction in "$DIR/instructions"/*.md; do
    install_symlink "$instruction" "$HOME/.copilot/instructions/$(basename "$instruction")"
done

for ext_dir in "$DIR/extensions"/*/; do
    install_symlink "$ext_dir" "$HOME/.copilot/extensions/$(basename "$ext_dir")"
done
