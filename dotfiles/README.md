dotfiles
========

Collection of various config files

## Vim

run ```git submodule init && git submodule update``` before starting vim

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
