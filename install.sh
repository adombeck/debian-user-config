#!/bin/bash

set -eu

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"

# Install dotfiles
"$DIR/dotfiles/install.sh"

# Configure GNOME
"$DIR/gnome-config/install.sh"

# Configure guake terminal
"$DIR/guake/install.sh"

# Install Copilot CLI instructions and extensions
"$DIR/copilot/install.sh"

# Install user scripts
"$DIR/scripts/install.sh"

