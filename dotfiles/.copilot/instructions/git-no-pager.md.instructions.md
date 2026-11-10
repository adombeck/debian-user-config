---
description: "Use when running git commands in the terminal. Prevents interactive pagers from hanging automated workflows."
applyTo: "**"
---
# Git: Always use --no-pager

When running git commands that may invoke a pager (e.g. `diff`, `show`, `log`, `branch`, `tag`, `stash list`, `shortlog`, `grep`), always pass `--no-pager` to prevent them from hanging:

```bash
git --no-pager diff
git --no-pager log
git --no-pager show
git --no-pager branch
```

The `--no-pager` flag must come **before** the subcommand, not after.
