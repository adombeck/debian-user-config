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

5. Register `~/.ssh/id_ecdsa_p384.pub` with GitHub, Launchpad and servers, as
   an authentication and/or signing key. Add it to your allowed signers file.
   Keep the old entries there, so that old commits still verify.
6. Point SSH and git at the new key. In `~/.ssh/config`, at the top:

       IdentityAgent ${XDG_RUNTIME_DIR}/ssh-tpm-agent.sock
       IdentityFile ~/.ssh/id_ecdsa_p384.pub

   In your shell profile (used by commit signing):

       export SSH_AUTH_SOCK="$XDG_RUNTIME_DIR/ssh-tpm-agent.sock"

   And in git:

       git config --global user.signingkey ~/.ssh/id_ecdsa_p384.pub

7. Once `ssh -T git@github.com` and a signed commit work, remove the old keys from
   GitHub, Launchpad and servers' `authorized_keys`, then delete them locally.

### Sandboxed Claude and Copilot

Both wrappers in `scripts/` can sign commits with your key. They get your SSH
agent and the public key named by `user.signingkey`, which also lets them log in
over SSH as you.

The `copilot` wrapper does this by default. For the `claude` wrapper, enable it
on each machine where you want it:

    mkdir -p ~/.config/claude-sandbox
    touch ~/.config/claude-sandbox/use-host-ssh-agent

Without that file, `claude` uses separate keys from `~/.config/claude-ssh`. See
the comments in `scripts/claude`.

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

## Launchpad uploads with a YubiKey (touch required)

Launchpad does not authenticate package uploads (`dput`) with SSH keys: it only
checks the OpenPGP signature on the `.changes`/`.dsc` files. The signing key
therefore lives on the YubiKey's OpenPGP applet, with a touch required for every
signature. This is separate from the TPM key above, which is used without any
confirmation for frequent operations such as git signing.

1. `sudo apt install gnupg scdaemon yubikey-manager devscripts dput-ng`
   (Ubuntu ships `dput-ng`; installing the classic `dput` would remove it and `ubuntu-dev-tools`.)
2. Check that GnuPG sees the YubiKey: `gpg --card-status`
3. Make gpg-agent use the GNOME PIN dialog (a TTY pinentry can't prompt when
   gpg is started from scripts or tools), in `~/.gnupg/gpg-agent.conf`:

       pinentry-program /usr/bin/pinentry-gnome3

   then `gpgconf --reload gpg-agent`.
4. Generate the signing key on the card, so that it can't be copied off it.
   There is no backup: if the YubiKey is lost, register a new key with Launchpad.
   Do this while the PINs are still the defaults (user `123456`, admin
   `12345678`), and change them afterwards:

       gpg --card-edit
       gpg/card> admin
       gpg/card> key-attr      # RSA 4096 for each of the three keys is safe for Launchpad
       gpg/card> generate      # say "n" to an off-card backup of the encryption key
       gpg/card> passwd        # change the user PIN (1) and the admin PIN (3), one at a time

   Answer the name, email and comment prompts one at a time; the email must be
   verified on your Launchpad account. Each PIN dialog says which PIN it wants.
   A wrong entry costs one of three tries, and the admin PIN can unblock the
   user PIN (`passwd`, option 2). If both are blocked, `ykman openpgp reset`
   wipes the OpenPGP applet (not PIV or FIDO2) and restores the defaults.
5. Require a touch for each signature. Either of these works; the first needs no
   TTY:

       gpg --card-edit      # admin, then: uif 1 on
       ykman openpgp keys set-touch sig on

   `gpg --card-status` should then show `UIF setting ... Sign=on`.
6. Register the key with Launchpad: take the fingerprint from
   `gpg --list-secret-keys --keyid-format long`, then

       gpg --keyserver keyserver.ubuntu.com --send-keys <FINGERPRINT>
       gpg --fingerprint <FINGERPRINT>

   Paste the fingerprint at https://launchpad.net/~/+editpgpkeys. Launchpad
   emails an encrypted message; decrypt it with `gpg -d` (touch the key if it
   asks) and open the link in it.
7. Tell devscripts which key to sign with, in `~/.devscripts`:

       DEBSIGN_KEYID=<FINGERPRINT>

   Then `debsign` and `dpkg-buildpackage -S` ask for the PIN and blink the
   YubiKey: touch it to sign. Upload with `dput ppa:<user>/<ppa> <package>_source.changes`.

To check the policy: `gpg --card-status` shows `UIF setting`, or `ykman openpgp info` shows "Touch policy".
