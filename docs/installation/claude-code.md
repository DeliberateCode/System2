# Installation and Updating (Claude Code)

System2 is available as a Claude Code plugin. It installs the explicit orchestrator command (`/system2:run`), `/system2:deliberate-inquiry`, 13 pipeline specialist roles plus a tool-free `deliberate-interviewer`, workflow skills, and supporting hooks without creating or modifying your repository's `CLAUDE.md` or `AGENTS.md`.

## Install

For optional [first-party monitoring](../monitoring.md), the plugin bundles session and tool hooks. Use `/system2:run --monitor pi Check the parser` after setup.

For the monitoring hooks, use `python3` 3.11+ on POSIX or Git Bash, Node and Python 3.11+ on Windows. Overlay commands also require Python. In Claude Code, run:

```text
/plugin marketplace add DeliberateCode/System2
/plugin install system2@system2-marketplace
```

Restart Claude Code. No per-project initialization command is required: System2 does not write `CLAUDE.md` or `AGENTS.md`.

## Run

Open your project and invoke System2 explicitly for the task you want orchestrated:

```text
/system2:run <your task>
```

- Ordinary conversations in the same repository remain outside System2 even when `spec/`, `spec/overlay-manifest.lock`, a saved profile, or earlier workflow evidence exists.
- Existing project instruction files (`CLAUDE.md`, `AGENTS.md`, `.claude/rules/`) remain readable under Claude Code's normal instruction hierarchy.
- `/system2:run` uses the verified project composition from `.system2/claude-code/orchestrator.md` when `spec/overlay-manifest.lock` exists. Without that lock it can inherit your shared default; otherwise it uses base. Unverifiable guidance blocks affected work.
- To continue an existing System2 project, run `/system2:run` and ask it to read the current `spec/` files and diff, then continue the next unfinished task.
- Directly requesting a System2 specialist performs only that bounded assignment without starting the full workflow.
- Use `/system2:deliberate-inquiry <request>` to test premises, assumptions, and alternatives with a dedicated zero-tool `system2:deliberate-interviewer` before committing. Inquiry imposes no minimum rounds, consensus requirement, mandatory brief artifact, or extra gate, and never authorizes implementation or replaces final review.
- Use `/system2:doctor` for a read-only summary of overlay drift, bundle integrity, and legacy `CLAUDE.md` checks. Doctor, profile, and compose commands do not start an engineering workflow.

### Ending a workflow

Completion (after Gate 5 approval or completion of bounded work), cancellation, or an explicit user exit stops System2 workflow obligations while preserving `spec/` artifacts, approvals, and verification evidence. Waiting at an approval gate (including Gate 5) is not completion.

Ending a workflow does not erase instructions already present in conversation history. Start a fresh conversation when you want clean context separation.

## Runtime boundary

Claude Code runs System2 specialist roles as native subagents. The plugin also supplies hooks and role-specific write restrictions, while Claude Code's permissions and user configuration remain authoritative. For `/system2:deliberate-inquiry`, `system2:deliberate-interviewer` is host-restricted to zero tools (`tools: [Read]` intersected with `disallowedTools: [Read, mcp__*]`, `permissionMode: dontAsk`, verified on Claude Code `2.1.358`). Continuing the same interviewer via `SendMessage` uses Claude Code's native session transcript (unavailable under `--no-session-persistence`). System2 does not routinely edit `.claude/settings.json` or `.claude/rules/`; any recommended host changes are reported for a separate user decision.

Pause any other agent before allowing Claude Code to edit the same checkout.

## Optional overlays and profiles

Claude Code exposes `/system2:compose` and `/system2:profile` for optional workflow extensions. Composed Claude workflows are written to passive System2-owned storage at `.system2/claude-code/orchestrator.md` rather than `CLAUDE.md`. See [Overlays and profiles](../overlays/claude-code.md).

With an existing profile named `design`, run these in Claude Code. The first command previews the shared change and waits for confirmation.

```text
/system2:compose --set-default design
/system2:profile --default
/system2:doctor --default
/system2:run Review the import queue
```

Profile shows your choice; doctor predicts a new start here. To skip inheritance once instead, use `/system2:run --no-default Review the import queue`. This does **not** bypass explicit composition. Quoted `"--no-default"` and later options are literal; use `--` to end option parsing. The remaining task keeps its quotes and newlines.

After an update, check `/system2:doctor --default`. Restore changed sources or review the same name again to renew trust. To stop inheriting, use `/system2:compose --clear-default`. See the [worked example and recovery guide](../overlays.md#choose-a-shared-default).

## Migrating from earlier releases that wrote `CLAUDE.md`

`/system2:init` (including `--force`) is retired and no longer writes or overwrites `CLAUDE.md`.

**Important limitation:** updating the System2 plugin does **not** neutralize a System2 persona that was already written into a repository's `CLAUDE.md` (or `AGENTS.md`) by an earlier release. Because Claude Code automatically loads `CLAUDE.md` at session start, a legacy System2 persona left there will continue to apply to every session until you remove it manually. System2 will not automatically edit, delete, move, or restore your `CLAUDE.md` or `AGENTS.md`.

To migrate an existing repository safely:

1. Run read-only `/system2:doctor` in the repository. It checks whether `CLAUDE.md` contains legacy System2 persona markers (`# Claude System2 Persona` or `<!-- COMPOSED: system2`) without modifying any files.
2. Open `CLAUDE.md` (and `AGENTS.md` if you synced it earlier) and review it manually:
   - Keep all project-specific build/test commands, architecture notes, conventions, and team rules.
   - Remove only the legacy System2 orchestrator persona sections (`# Claude System2 Persona`, `## Operating principles`, `## Session Bootstrap`, `## Delegation map`, `## Gate checklist`, `## Delegation contract`, `## Post-Execution Workflow`, `## Maintenance / Regression Loop`, `## Shared Quality Policy`, `## Specification Audit`, and any `<!-- COMPOSED: system2 ... -->` header or overlay-contributed sections).
   - If `CLAUDE.md` contained *only* the legacy System2 persona and no project-specific content, you may delete the file yourself.
3. If the repository uses overlays, refresh the composition into `.system2/claude-code/orchestrator.md` with:
   ```text
   /system2:compose --from-lock
   ```
   Review the dry-run preview before approving. Your `spec/` artifacts, approvals, and verification evidence are preserved for deliberate resumption via `/system2:run`.

## Update

Claude Code handles installed plugin updates. Check installation status with:

```text
/plugin list
```

After an update, use `/system2:doctor` if the project uses overlays or may still have a legacy System2 `CLAUDE.md`. If doctor reports drift, refresh the composition with:

```text
/system2:compose --from-lock
```

## Remove

Uninstall the plugin with Claude Code's plugin manager:

```text
/plugin uninstall system2@system2-marketplace
```

You may also remove the `system2-marketplace` marketplace after uninstalling the plugin. Existing project specs, `CLAUDE.md`, and `AGENTS.md` remain project files and are not deleted automatically.
