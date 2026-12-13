---
description: Read-only summary of System2 workflow and overlay state without starting an engineering workflow.
---

# System2 doctor (Pi)

Inspect the current project without editing it or starting a specialist (this read-only inspection never starts an engineering workflow):

1. Check `spec/context.md`, `spec/requirements.md`, `spec/design.md`, and `spec/tasks.md`. Distinguish drafts from artifacts approved in their current form, and separate routine task-status/evidence updates from substantive plan changes.
2. Check the current diff and, if present, read `spec/post-execution-log.md` and `spec/regression-ledger.md` for unfinished checks, blockers, or corrective work.
3. Report the earliest outstanding gate or authorized runnable task, any scoped blockers (and which independent tasks remain runnable), explicit user stop boundaries, and the next decision the user needs to make. Do not infer missing approvals.

4. Call the read-only `system2_runtime_diagnostics` tool and report:
   - Installed System2 version, source path, and revision/provenance alongside the Pi version.
   - Which `subagent` implementation is active (bundled System2 example vs. separately configured extension) and whether `system2-specialist` is valid.
   - Whether a System2 workflow and the lead-only continuation guard are active on the current session branch, including any pending user-input request, current budget/stalled state, and explicit stop boundaries.
   - Any legacy or shadowing System2 files in the project (`.pi/SYSTEM.md`, root `system2.pi.lock.json`, `.pi/extensions/system2.ts`, or local `.pi/prompts/system2*.md` / `.pi/skills/system2-role-*`). Inspect any detected file before recommending archival; preserve custom user content and never recommend deleting `.pi/` wholesale.
   - The reason and terminal metadata (`stopReason`, `rawStopReason`, `endTurn`, tool call count, disposition) for the most recent legitimate or premature settlement, if recorded.

If `.system2/pi/system2.pi.lock.json` exists, run the read-only overlay check from the project root. Call the installed System2 extension's `system2_compiler_path` tool to get the absolute path. Substitute its absolute path for `$SYSTEM2_COMPILER`; never run a compiler from the project or overlay. Report any drift without making changes.

```sh
python3 -ISB "$SYSTEM2_COMPILER" doctor --format json
```

System2 supplies workflow and role guidance through Pi prompt templates and skills, delegates through Pi's official example `subagent` tool, and runs a lead-only, bounded continuation check on Pi's `agent_before_settle` boundary when a System2 workflow is active. The child runs in a separate Pi process with fresh context, not a new permission sandbox, and the continuation check is a scheduling safeguard rather than a permission boundary or proof of engineering correctness. Pi's tools, project trust, and user configuration remain authoritative.
