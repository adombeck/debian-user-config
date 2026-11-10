# Guake session stash

In Copilot, `/stash` saves the current session and working directory, exits
Copilot, and closes its Guake tab. `/stash label` supplies an optional label;
otherwise the session name is used.

From a host shell:

```sh
copilot-pop          # Resume the most recently stashed session in a new tab
copilot-pop --list   # Search and select a stash with fzf (numbered fallback)
```

The new tab changes to the saved working directory before starting Copilot,
and keeps that directory after Copilot exits. A stash is removed only after
the resumed session registers successfully; failed launches remain stashed.
Stashes are not reopened by automatic Guake startup recovery.

Install with `./scripts/install.sh` and `./copilot/install.sh`, then restart
Copilot or reload extensions. State is stored under
`${COPILOT_HOME:-~/.copilot}/guake-recovery/sessions.json`, alongside recovery
records, and uses the same locking and atomic writes.

The host launcher closes only its own terminal shell, after resource cleanup.
The extension does not need access to the host D-Bus or other Guake tabs.
After saving, it sends SIGTERM to its parent CLI process to request graceful
shutdown, rather than enqueueing `/exit`, which can remain stuck in the queue.
