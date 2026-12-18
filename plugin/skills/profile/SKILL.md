---
name: profile
description: STRICTLY READ-ONLY listing and inspection of saved overlay profiles. Lists every profile by name, or inspects one profile to show its ordered overlay set with resolved names/versions and stale annotations. Makes no changes and does not start an engineering workflow.
argument-hint: "list [--profile <name>]"
disable-model-invocation: true
---

# /system2:profile -- Inspect Overlay Profiles (read-only)

You are executing the `/system2:profile` skill. This namespace is **strictly read-only**: it performs no writes and never starts a System2 engineering workflow.

Set `PLUGIN_ROOT` to `${CLAUDE_PLUGIN_ROOT}`.

## 1. Parse arguments and run `profiles.py`

- If `--profile <name>` is present, inspect that single profile:
  ```sh
  python3 "${PLUGIN_ROOT}/scripts/profiles.py" --inspect "<name>" --format text
  ```
- Otherwise (including bare `list`), list all saved profiles:
  ```sh
  python3 "${PLUGIN_ROOT}/scripts/profiles.py" --list --format text
  ```

Capture stdout, stderr, and the exit code.

## 2. Present the result

Relay the command output verbatim, preserving stale annotations (for example, `unresolvable (path missing / no valid manifest)`) without summarizing them away:

- **Exit 0**: present the listed profile names (or `No profiles are defined yet.`) or the inspected profile's ordered overlay set as printed.
- **Exit 1**: unknown profile or corrupt store; relay the single-line error verbatim and stop.
- **Other exit code**: report `The profile reader exited with unexpected code N. Check the output above for details.` and stop.

## Usage Examples

```
/system2:profile list
/system2:profile list --profile backend-stack
```

## Notes

- Profiles are stored at `~/.system2/profiles.json` across projects; stale overlay entries are annotated without aborting inspection.
- To save, update, remove, or activate profiles, use `/system2:compose`.
