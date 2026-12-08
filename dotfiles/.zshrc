
# Use the TPM-bound SSH key (commit signing), but keep a forwarded agent.
if [ -z "${SSH_CONNECTION:-}" ] && [ -S "${XDG_RUNTIME_DIR:-}/ssh-tpm-agent.sock" ]; then
    export SSH_AUTH_SOCK="$XDG_RUNTIME_DIR/ssh-tpm-agent.sock"
fi
