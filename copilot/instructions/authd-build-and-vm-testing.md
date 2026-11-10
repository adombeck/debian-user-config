---
description: "How to build and test authd and brokers in e2e VMs."
applyTo: "**"
---
# authd build and VM testing

To build and manually test changes to the authd source tree, run the build
scripts from the authd repository root. The scripts are in
`~/projects/authd-scripts`.

## Choose the smallest build

Use the full package build only when package, installation, or packaging
behavior is part of the change:

```bash
cd ~/projects/authd
~/projects/authd-scripts/build-authd-deb
~/projects/authd-scripts/build-broker-snap --broker <google|msentraid|oidc>
```

Both full builds take at least five minutes. If only the binaries need to be
rebuilt, use the faster binary builds instead:

```bash
cd ~/projects/authd
~/projects/authd-scripts/build-authd-binaries
~/projects/authd-scripts/build-broker-binary --broker <google|msentraid|oidc>
```

`build-broker-binary` replaces the broker in the extracted snap tree under
`../build/authd-<broker>-squashfs-root`. Build the snap once first if that
directory does not exist. Run these commands from the authd repository root so
their default `../build` paths are consistent.

## Install a binary build in an e2e VM

The available VMs are `e2e-runner-noble`, `e2e-runner-resolute`, and
`e2e-runner-stonking`. Before connecting, make the host directories
`~/projects/authd-scripts` and `~/projects/build` available in the guest with
virtiofs, mounted at `/home/user/projects/authd-scripts` and
`/home/user/projects/build`. Reuse existing virtiofs mounts when present; do
not copy the build tree into the VM. Verify the mounts expose
`/home/user/projects/authd-scripts/install-authd-binaries` and the relevant
build output before installing.

Open a root shell with the release name:

```bash
~/projects/authd/e2e-tests/vm/ssh.sh --release noble
```

Use `resolute` or `stonking` instead of `noble` for the other VMs. The SSH
helper uses root by default. In the VM, install rebuilt authd binaries with:

```bash
/home/user/projects/authd-scripts/install-authd-binaries --skip-pam
```

The manually built PAM modules are not reliable and can crash the system. Use
the full authd deb when PAM behavior is being tested. If installing the PAM
modules intentionally, omit `--skip-pam` and reboot the VM immediately.

Install a rebuilt broker from its extracted snap tree in the VM:

```bash
snap try /home/user/projects/build/authd-msentraid-squashfs-root
```

Replace `msentraid` with the broker being tested. This path is updated by
`build-broker-binary`.
