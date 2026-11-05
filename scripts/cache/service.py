"""Keep one set of persistent cache overlay mounts for all sandbox clients."""

import argparse
import fcntl
import json
import os
import select
import signal
import subprocess
import time
from pathlib import Path


def stop_worker(worker):
    if worker is not None and worker.poll() is None:
        worker.terminate()
        try:
            worker.wait(timeout=10)
        except subprocess.TimeoutExpired:
            worker.kill()
            worker.wait(timeout=10)


def run(runtime, bwrap, overlay_args):
    namespace_pid = runtime / "namespace.pid"
    mounted = runtime / "mounted"
    version = runtime / "version"
    namespace_pid.unlink(missing_ok=True)
    mounted.unlink(missing_ok=True)
    version.unlink(missing_ok=True)
    info_read, info_write = os.pipe()
    worker = None
    # The manager holds lock until namespace.pid is published. On shutdown we
    # hold it until the mounts are gone, so a new keeper cannot race teardown.
    with (runtime / "lock").open("a") as lock, (runtime / "leases").open("a") as leases:
        try:
            worker = subprocess.Popen(
                [
                    "/usr/bin/unshare",
                    "--user",
                    "--map-root-user",
                    "--map-users=auto",
                    "--map-groups=auto",
                    "--",
                    str(bwrap),
                    "--unshare-ipc",
                    "--unshare-uts",
                    "--die-with-parent",
                    "--new-session",
                    "--info-fd",
                    str(info_write),
                    "--clearenv",
                    # nsenter clients need the host bind sources and devices
                    # until their own bwrap installs the restricted root.
                    "--dev-bind",
                    "/",
                    "/",
                    *overlay_args,
                    "--chdir",
                    "/",
                    "/usr/bin/bash",
                    "-euc",
                    ': > "$1/mounted"; exec /usr/bin/sleep infinity',
                    "--",
                    str(runtime),
                ],
                pass_fds=(info_write,),
            )
            os.close(info_write)
            info_write = None
            if not select.select([info_read], [], [], 30)[0]:
                raise RuntimeError("Shared cache namespace launcher did not start")
            with os.fdopen(info_read) as stream:
                info_read = None
                child_pid = json.load(stream)["child-pid"]
            deadline = time.monotonic() + 30
            while not mounted.exists():
                if worker.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError("Shared cache overlays did not mount")
                time.sleep(0.05)
            version.write_text("2")
            namespace_pid.write_text(str(child_pid))

            while worker.poll() is None:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    pass
                else:
                    try:
                        fcntl.flock(leases, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        fcntl.flock(lock, fcntl.LOCK_UN)
                    else:
                        return 0
                time.sleep(0.2)
            raise RuntimeError(f"Shared cache keeper exited with {worker.returncode}")
        finally:
            namespace_pid.unlink(missing_ok=True)
            stop_worker(worker)
            mounted.unlink(missing_ok=True)
            version.unlink(missing_ok=True)
            for fd in (info_read, info_write):
                if fd is not None:
                    os.close(fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runtime", type=Path)
    parser.add_argument("bwrap", type=Path)
    parser.add_argument("overlay_args", nargs=argparse.REMAINDER)
    args = parser.parse_args()

    def stop(_signum, _frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, stop)
    return run(args.runtime, args.bwrap, args.overlay_args)


if __name__ == "__main__":
    raise SystemExit(main())
