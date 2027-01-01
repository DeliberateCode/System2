# Installation and Updating (Codex)

System2 is available as a Codex plugin. It installs the workflow, `$system2:deliberate-inquiry`, overlay and profile commands, and 13 specialist role skills inside the `system2` plugin namespace. Overlay and profile commands need Python 3.11 or newer on your `PATH`.

## Install

In your terminal:

```sh
codex plugin marketplace add DeliberateCode/System2
codex plugin add system2@system2-marketplace
```

Restart Codex. System2 uses [native Codex subagents](https://learn.chatgpt.com/docs/agent-configuration/subagents), enabled by default in current releases. If you disabled them, re-enable `[agents]` → `enabled` in Codex settings and start a new session. No separate System2 configuration or custom agent installation is required.

Verify the installation with:

```sh
codex plugin list --json
```

## Run

Open your project and invoke `$system2:system2 <your task>` explicitly. System2's Codex skills set `policy.allow_implicit_invocation: false` in `agents/openai.yaml`, so ordinary conversations stay outside System2 unless you explicitly invoke `$system2:system2` or a specific role skill.

- Installing or running System2 never creates or modifies your repository's `CLAUDE.md` or `AGENTS.md`.
- For an existing System2 project, invoke `$system2:system2` and ask it to read the current `spec/` files and diff, then continue the next unfinished task.
- Directly requesting a specialist role skill completes only that bounded assignment without starting the full workflow.
- Use `$system2:deliberate-inquiry <request>` to test premises, assumptions, and alternatives across rounds with one fresh subagent thread (`spawn_agent` with `fork_turns: "none"`, continued via `followup_task` / `send_input` + `wait_agent`, verified on Codex `0.179.0`).
- Use `$system2:system2-doctor` for a read-only summary of the current workflow state. `$system2:system2-compose` and `$system2:system2-profile` work with the bundled compiler and do not start an engineering workflow. See [examples for overlays and profiles](../overlays/codex-pi.md).
- Completion (after Gate 5 approval or bounded completion), cancellation, or explicit user exit ends System2 workflow obligations while preserving `spec/` evidence; waiting at an approval gate (including Gate 5) is not completion. Ending a workflow does not erase instructions already present in chat history; start a fresh conversation for clean context separation.

### Optional shared default

With an existing profile named `design`, run these in Codex, not your shell:

```text
$system2:system2-compose --set-default design
$system2:system2-profile --default
$system2:system2-doctor --default
$system2:system2 Review the import queue
```

Review and confirm the shared choice. Profile shows what you chose; doctor predicts a new start here. To skip inheritance once instead, use `$system2:system2 --no-default Review the import queue`. This does not bypass a Codex composition. Quoted `"--no-default"` and later options are literal; `--` ends option parsing. The remaining task keeps its quotes and newlines.

After updating, check `$system2:system2-doctor --default`. If inherited guidance changed, repair the sources and review the same name again, or use `$system2:system2-compose --clear-default`. For a stale explicit lock, preview `$system2:system2-compose --from-lock`. See the [worked example and recovery guide](../overlays.md#choose-a-shared-default).

## Runtime boundary

The orchestrator delegates each pipeline step to a fresh Codex subagent thread with the corresponding System2 role skill. Inherited auxiliary assignments carry the verified contract as text. Use `/subagents` in Codex to inspect the threads. The parent handles approvals and waits for the required evidence. Separate threads are not separate permission sandboxes: System2 bundles opt-in monitoring hooks without modifying Codex configuration. To use [monitoring](../monitoring.md), review the bundled commands in `/hooks`, then invoke `$system2:system2 --monitor pi <task>`.

For `$system2:deliberate-inquiry`, interviewer isolation on Codex is **instructions-guided / advisory**, not host-locked: Codex `0.179.0` plugins cannot bundle custom agent TOMLs and Codex does not host-enforce full tool removal on subagents (non-questioning tools can remain declared even under read-only role configs). When caller limits require strict host-enforced tool isolation, do not spawn an unrestricted Codex interviewer; fall back to disclosed grounded self-critique instead. Continuity across reload/unavailable thread IDs is not guaranteed—disclose lost continuity honestly rather than replacing the interviewer silently.

Pause any other agent before allowing Codex to edit the same checkout.

## Migrating from the hook-based preview

If you previously ran `system2 codex init`, remove those global hooks before updating or removing the native plugin. A native plugin operation does not touch the old hooks. The preview install record is `system2/system2-install.json` under `$CODEX_HOME` (default: `~/.codex`). Skip this section if you only installed the native plugin.

Close Codex and open a terminal in your System2 source checkout. Run the previous revision's ownership-checking uninstaller in a separate worktree. If the pinned commit is missing, the block below fetches it from `main` and verifies it before creating the worktree.

```sh
revision=cd009dd4f6506eae45767a1becf49a444dddd09f
if ! git rev-parse --verify --quiet "$revision^{commit}" >/dev/null; then
  if [ "$(git rev-parse --is-shallow-repository)" = true ]; then
    git fetch --unshallow origin main
  else
    git fetch origin main
  fi
fi

codex_home="${CODEX_HOME:-$HOME/.codex}" # Use the original --codex-home if different.
git rev-parse --verify "$revision^{commit}" &&
  scratch=$(mktemp -d) &&
  legacy="$scratch/System2" &&
  git worktree add --detach "$legacy" "$revision" &&
  (cd "$legacy/compiler" && python3 -m system2_compiler.cli codex uninstall --codex-home "$codex_home" --dry-run)
```

After reviewing the dry run, run the same command without `--dry-run`:

```sh
(cd "$legacy/compiler" && python3 -m system2_compiler.cli codex uninstall --codex-home "$codex_home")
git worktree remove "$legacy"
rmdir "$scratch"
```

The uninstaller verifies installed files and restores the original `hooks.json` from its verified backup if one existed. If it refuses (for example, if you edited the hooks or the backup is missing), stop and reconcile the files manually, preserving your changes. Do not delete `hooks.json`, the backup, or the install record to bypass a refusal.

## Update

```sh
codex plugin marketplace upgrade system2-marketplace
codex plugin remove system2@system2-marketplace
codex plugin add system2@system2-marketplace
```

## Remove

```sh
codex plugin remove system2@system2-marketplace
```

To remove the marketplace as well:

```sh
codex plugin marketplace remove system2-marketplace
```

Existing project specs remain project files and are not deleted automatically.
