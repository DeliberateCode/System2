---
name: system2-profile
description: Read-only listing and inspection of saved System2 overlay profiles without starting an engineering workflow.
---

# Read-only listing and inspection of saved System2 overlay profiles without starting an engineering workflow.

Run from the user's project root using Python 3.11+ and the compiler included in this installation. Resolve `../../compiler/run.py` relative to the directory of the installed `$system2:system2` skill (or this installed System2 command's skill directory). Substitute its absolute path for `$SYSTEM2_COMPILER` below; the user does not need to set an environment variable. If the bundled compiler is missing, stop and ask the user to update or repair the package. Do not download or run a compiler provided by an overlay or the target project.

This command is strictly read-only and does not start an engineering workflow. Run the following command with `list` or `inspect NAME` appended, and report the result (including stale entries):

```sh
python3 -ISB "$SYSTEM2_COMPILER" profile
```

Never write a profile, activate one, or compose project files here. Use the compose command for those operations.
