---
name: compose
description: Compose overlay contributions onto the project into passive System2-owned storage (.system2/claude-code/orchestrator.md) without modifying CLAUDE.md or AGENTS.md. Configuring overlays or profiles does not start a System2 engineering workflow.
argument-hint: "<overlay_path> [overlay_path...] [--dry-run] [--from-lock] [--uninstall <name>] | [--profile <name>] [--save-profile <name>] | create <name> <paths...> | edit <name> --add <path> --remove <OverlayName> | delete <name>"
disable-model-invocation: true
---

# /system2:compose -- Compose Overlay Contributions

You are executing the `/system2:compose` skill. Delegate all validation, mutual-exclusion checks, conflict detection, composition, and profile management to `composer.py`; do not reimplement its parser or validation rules.

Set `PROJECT_ROOT` to the current project root directory and `PLUGIN_ROOT` to `${CLAUDE_PLUGIN_ROOT}`.

## 1. Identify the operation

Inspect **all** requested operations and flags **before** interpreting positional operands (track `--dry-run`, `--allow-injection`, `--allow-newer-schema`, `--force`, and any `--add`/`--remove` flags):

1. **Profile mutation** (go to **Section 3: Profile mutations**):
   - `--save-profile <name>` (captures current lock composition as a profile)
   - Leading verb `create <name> <path> [<path>...]`
   - Leading verb `edit <name>` with repeatable `--add <path>` and/or `--remove <OverlayName>`
   - Leading verb `delete <name>`
2. **Profile activation** (go to **Section 2: Preview, approve, then apply**):
   - `--profile <name>`
3. **Uninstall** (go to **Section 2: Preview, approve, then apply**):
   - `--uninstall <overlay-name>` (if `<overlay-name>` is missing, show `Usage: /system2:compose --uninstall <overlay-name> [--dry-run]` and stop)
4. **Lock recomposition** (go to **Section 2: Preview, approve, then apply**):
   - `--from-lock`
5. **Overlay composition** (go to **Section 2: Preview, approve, then apply**):
   - Remaining positional arguments are space-separated overlay directory paths (absolute or relative).
   - If none are given, check `.system2/overlays.json` for an `"overlays"` array of path strings. If still none, tell the user:
     `Usage: /system2:compose <overlay_path> [overlay_path...] [--dry-run]` (or `/system2:compose --from-lock`, or list overlay paths in `.system2/overlays.json`) and stop.

If the user mixes mutually exclusive operations or passes extra/inapplicable flags, **preserve every supplied operation and flag** (passing any extra positional overlay paths via `--overlays`, `--add` via `--profile-add`, `--remove` via `--profile-remove`, and forwarding `--force`/`--dry-run`) when invoking `composer.py`, and relay its error verbatim rather than silently dropping conflicting arguments. If `--from-lock` is combined with explicit overlay paths, tell the user they are mutually exclusive and stop without running `composer.py`.

## 2. Preview, approve, then apply (compose, `--from-lock`, `--profile`, `--uninstall`)

### Step 2a: Run dry-run preview first (always)

Always run `composer.py` with `--dry-run` first, regardless of whether the user passed `--dry-run`. Select the matching operation flags:

- Overlay paths: `--overlays "<comma_separated_overlay_paths>"`
- Lock refresh: `--from-lock`
- Profile activation: `--profile "<name>"`
- Uninstall: `--uninstall "<overlay-name>"`

```sh
python3 "${PLUGIN_ROOT}/scripts/composer.py" \
  --base "${PLUGIN_ROOT}" \
  --project "${PROJECT_ROOT}" \
  <operation_flags> \
  --dry-run \
  [--allow-newer-schema] \
  --format text
```

Include `--allow-newer-schema` only if the user requested degraded composition (and forward any conflicting/extra flags from Section 1 so `composer.py` rejects invalid combinations). Do not pass `--allow-injection` during preview. Capture stdout, stderr, and exit code. If exit code is non-zero, handle per **Section 4** and stop.

### Step 2b: Present preview and warnings

Show the report from stdout (overlays composed/removed, remaining overlays on uninstall, contributions applied, composed `.system2/claude-code/orchestrator.md` line count or removal summary, files to be written or removed). Highlight any warnings clearly:

- **Deferred contributions** (hooks/tools declared by overlays but not applied in this phase): list scope and count.
- **Semantic tension warnings** (stderr `Semantic tensions (warnings):`): list each warning for review.
- **Size warning** (stderr warning about `.system2/claude-code/orchestrator.md` exceeding 500 lines) and any other stderr `WARNING:` lines: relay to the user.
- **Prompt injection warnings** (stderr lines mentioning `prompt injection`): present with high visibility and name the flagged overlay content files. This is a security gate requiring explicit user acknowledgment before write mode.

### Step 2c: Require explicit approval

- If the user passed `--dry-run`, tell them the dry run is complete, no files were written, and how to apply without `--dry-run`, then stop.
- Otherwise, ask for explicit approval before writing (naming the profile on `--profile <name>` or removal on `--uninstall <overlay-name>`). If prompt injection warnings appeared, explicitly ask the user to confirm they trust the flagged overlay content before proceeding (even if `--allow-injection` was supplied on the initial command).
- Wait for approval. If declined, stop without writing.

### Step 2d: Execute in write mode

After approval, re-run the exact command from Step 2a **without `--dry-run`**, forwarding `--allow-injection` (only when prompt injection warnings appeared and were explicitly approved) and `--allow-newer-schema` (only when opted in):

```sh
python3 "${PLUGIN_ROOT}/scripts/composer.py" \
  --base "${PLUGIN_ROOT}" \
  --project "${PROJECT_ROOT}" \
  <operation_flags> \
  [--allow-injection] \
  [--allow-newer-schema] \
  --format text
```

If exit code is 0, report completion (and for `--profile`, surface the activation note naming the activated profile). Otherwise handle per **Section 4**.

## 3. Profile mutations (`--save-profile`, `create`, `edit`, `delete`)

Profile mutations update only the stored profile definition (`~/.system2/profiles.json`) and never write project artifacts or recompose on their own. Do **not** run a dry-run preview step for profile mutations. However, if the user explicitly passed `--dry-run`, **never discard `--dry-run` and execute the mutation** — forward `--dry-run` to `composer.py` (which exits 1 without modifying the profile store) and relay its error verbatim, then stop.

Run the matching command (forward `--force` only when passed by the user, and preserve any conflicting/extra flags such as `--dry-run` so `composer.py` rejects invalid combinations):

- Save current lock composition:
  `python3 "${PLUGIN_ROOT}/scripts/composer.py" --base "${PLUGIN_ROOT}" --project "${PROJECT_ROOT}" --save-profile "<name>" [--force] --format text`
- Create from explicit paths:
  `python3 "${PLUGIN_ROOT}/scripts/composer.py" --base "${PLUGIN_ROOT}" --project "${PROJECT_ROOT}" --profile-op create --profile-name "<name>" --profile-paths "<path1,path2,...>" [--force] --format text`
- Edit (repeatable add/remove):
  `python3 "${PLUGIN_ROOT}/scripts/composer.py" --base "${PLUGIN_ROOT}" --project "${PROJECT_ROOT}" --profile-op edit --profile-name "<name>" [--profile-add "<path>" ...] [--profile-remove "<OverlayName>" ...] --format text`
- Delete:
  `python3 "${PLUGIN_ROOT}/scripts/composer.py" --base "${PLUGIN_ROOT}" --project "${PROJECT_ROOT}" --profile-op delete --profile-name "<name>" --format text`

If exit code is non-zero, present the composer's error (exit 1: validation error; exit 3: I/O error) and stop.

On success, present the mutation summary (profile name, store location, resulting overlay set or deletion confirmation). Then check the output for the active-profile signal (`Profile <name> is currently active in this project.` in text mode, or `active_in_project` in JSON):

- If **not** active in this project, stop — only the stored profile changed.
- If **active** in this project, ask: `Profile <name> is active in this project. Recompose now?`
  - On approval: run **Section 2** for `--profile <name>` (full dry-run preview, approval gate, then write).
  - On decline: tell the user `No changes were made to this project's composed artifacts.` and stop.
- Never recompose automatically.

## 4. Error handling

Relay the composer's stderr output accurately by exit code:

- **Exit 1 (Validation error):** invalid arguments, mutually exclusive flags, missing/invalid overlay manifest or path, unknown profile, or unsupported newer `schema_version` (if newer schema, ask whether to retry from the dry-run preview in Step 2a with `--allow-newer-schema`).
- **Exit 2 (Structural conflict):** auxiliary agent collision, `known_conflicts`, or `after` ordering cycle.
- **Exit 3 (I/O error):** check directory permissions and disk space.
- **Exit 4 (Prompt injection blocked):** occurs in write mode without `--allow-injection`; show flagged content and require explicit approval before retrying with `--allow-injection`.
- **Other exit code:** report unexpected code `N` and the captured output.

## Examples

```
/system2:compose /path/to/overlay-a /path/to/overlay-b [--dry-run]
/system2:compose --from-lock [--dry-run]
/system2:compose --uninstall overlay-a [--dry-run]
/system2:compose --profile backend-stack [--dry-run]
/system2:compose --save-profile backend-stack
/system2:compose create backend-stack /path/to/overlay-a /path/to/overlay-b
/system2:compose edit backend-stack --add /path/to/overlay-c --remove overlay-a
/system2:compose delete backend-stack
```

## Notes

- Configuring overlays or profiles never starts a System2 engineering workflow; invoke `/system2:run <task>` explicitly when you want one.
- Composed output is written to `.system2/claude-code/orchestrator.md`, cached overlay content to `.system2/overlays/<overlay-name>/`, lock state to `spec/overlay-manifest.lock`, and auxiliary agents to `.claude/agents/`. Consumer `CLAUDE.md` and `AGENTS.md` files are never created or modified.
- Uninstalling the last overlay removes `.system2/claude-code/orchestrator.md`, `spec/overlay-manifest.lock`, cached overlay files, and auxiliary agents, returning to the base workflow.
- Use `/system2:profile` for read-only listing and inspection of saved profiles.
