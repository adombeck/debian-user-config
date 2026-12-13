# claude.real runs without the sandbox of scripts/claude. Still resume its
# conversations in Guake after a crash or shutdown.
if [[ -x "$HOME/.local/bin/guake-copilot-recovery" ]]; then
  claude.real() { "$HOME/.local/bin/guake-copilot-recovery" run "$@"; }
fi
