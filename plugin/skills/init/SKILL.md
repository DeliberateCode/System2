---
name: init
description: Retired compatibility command. System2 workflows are explicitly opt-in via /system2:run and do not create or modify CLAUDE.md or AGENTS.md.
disable-model-invocation: true
---

# /system2:init -- Retired

`/system2:init` has been retired and no longer writes, modifies, or overwrites `CLAUDE.md`, `AGENTS.md`, or any other repository file.

Do **not** create, edit, or overwrite any files when this command is invoked. Respond concisely with the guidance below and stop:

1. **Start a System2 workflow explicitly:** run `/system2:run <task>` in your project conversation. Ordinary conversations in the same repository stay outside System2.
2. **Optional project overlays:** run `/system2:compose <overlay_path>` (preview-first). Composed Claude Code workflows are written to passive System2-owned storage at `.system2/claude-code/orchestrator.md` instead of `CLAUDE.md`.
3. **Read-only status check:** run `/system2:doctor` to inspect overlay drift, bundle integrity, or any legacy System2 persona still present in `CLAUDE.md`.
4. **Migrating an older repository:** if `CLAUDE.md` already contains a legacy System2 persona from an earlier release, review it manually and remove only the legacy System2 sections while preserving your project-specific instructions.
