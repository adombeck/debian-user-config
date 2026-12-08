dotfiles
========

Collection of various config files

## Vim

run ```git submodule init && git submodule update``` before starting vim

## SSH with the TPM

SSH authentication and commit signing use ECDSA P-384 keys that are bound to
this machine's TPM. P-384 is an interim choice until post-quantum SSH keys are
usable here (https://words.filippo.io/nsa-advisory/). Setup on a new machine:

1. Install the agent and get access to the TPM, then reboot so that the systemd
   user manager picks up the new group:

       sudo apt install ssh-tpm-agent
       sudo usermod -aG tss "$USER"

2. Check that the TPM can do P-384. Stop here if `ecdsa 384` is not listed:

       ssh-tpm-keygen --supported

3. Run `dotfiles/install.sh` and `scripts/install.sh`
4. Create your key. It has no PIN: it can't be copied off this machine, but any
   process running as you can use it:

       ssh-tpm-keygen -t ecdsa -b 384 -N "" -C "$USER@$(hostname) tpm" -f ~/.ssh/id_ecdsa_p384

5. Create separate keys for the Claude sandbox, so that it can't use your key and
   its keys can be revoked on their own:

       mkdir -p -m 700 ~/.config/claude-ssh
       for use in signing auth; do
           ssh-tpm-keygen -t ecdsa -b 384 -N "" -C "claude $use $(hostname)" \
               -f ~/.config/claude-ssh/id_ecdsa_claude_$use
       done

   `scripts/claude` only signs in repositories whose `user.email` matches the one
   in `~/.config/claude-ssh/identity`:

       git config -f ~/.config/claude-ssh/identity user.email you@example.com

6. Register the public keys (`~/.ssh/id_ecdsa_p384.pub` and the Claude ones) with
   GitHub, Launchpad and servers, as authentication and/or signing keys. Add the
   signing keys to your allowed signers file. Keep the old entries there, so that
   old commits still verify.
7. Point SSH and git at the new key. In `~/.ssh/config`, at the top:

       IdentityAgent ${XDG_RUNTIME_DIR}/ssh-tpm-agent.sock
       IdentityFile ~/.ssh/id_ecdsa_p384.pub

   In your shell profile (used by commit signing):

       export SSH_AUTH_SOCK="$XDG_RUNTIME_DIR/ssh-tpm-agent.sock"

   And in git:

       git config --global user.signingkey ~/.ssh/id_ecdsa_p384.pub

8. Once `ssh -T git@github.com` and a signed commit work, remove the old keys from
   GitHub, Launchpad and servers' `authorized_keys`, then delete them locally.

## SSH with a YubiKey

The PIV key in slot 9A is loaded into OpenSSH's agent on first use, with a
GNOME PIN dialog. Setup on a new machine:

1. `sudo apt install yubikey-manager ykcs11 pinentry-gnome3 usbutils`
2. Run `scripts/install.sh`
3. `systemctl --user enable --now ssh-agent.socket`
4. Add this to `~/.ssh/config`, above any `Host *` block:

       Match originalhost github.com exec "~/.local/bin/yk-load"
           IdentityAgent ${XDG_RUNTIME_DIR}/openssh_agent
           IdentityFile ~/.ssh/id_yubikey_p384.pub
           IdentitiesOnly yes

5. If the YubiKey has no key in slot 9A yet (this overwrites the slot):

       ykman piv keys generate --algorithm ECCP384 --pin-policy ONCE --touch-policy NEVER 9a /tmp/piv.pem
       ykman piv certificates generate --subject "CN=ssh-p384" 9a /tmp/piv.pem

6. Save the public key, then add it to GitHub:

       ssh-keygen -D /usr/lib/x86_64-linux-gnu/libykcs11.so | grep 'PIV Authentication' > ~/.ssh/id_yubikey_p384.pub
