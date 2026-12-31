# @deliberatecode/system2

System2 provides a deliberate, outcome-driven engineering workflow for Pi.

## Install

Install directly from GitHub:

```sh
pi install git:github.com/DeliberateCode/System2
```

Use Pi 1.6.0 or newer for `/system2` (deliberate inquiry via `/skill:deliberate-inquiry` and `system2_inquiry` requires and is verified on Pi 1.10.0+). Restart Pi or run `/reload`; System2 sets up its specialist automatically without overwriting an existing definition. Start work with `/system2 <your task>`, or run `/skill:deliberate-inquiry <request>` to test assumptions with a zero-tool interviewer. Use `/system2-setup` only to check or retry specialist setup.

Use `/system2-doctor` for a read-only summary of the current workflow state. `/system2-compose` and `/system2-profile` use the bundled compiler and require Python 3.11 or newer. See [overlays and profiles](https://github.com/DeliberateCode/System2/blob/main/docs/overlays/codex-pi.md).

## Runtime boundary

System2 uses a configured `subagent` tool or loads the bundled official Pi example if none is registered. Before dispatching a reserved System2 specialist, it validates the specialist definition and refuses the call if the definition is missing or invalid; on return, System2's adapter marks truncated (`stopReason="length"`) or empty `system2-specialist` results incomplete even when the child exited zero while leaving unrelated subagent results untouched. Only an explicit `/system2 <task>` command activates the lead-only, bounded continuation check on Pi's `agent_before_settle` boundary using branch-scoped workflow state (`system2_workflow_state`), and System2 exposes read-only runtime diagnostics (`system2_runtime_diagnostics` / `/system2-doctor`). Neither the dispatch check nor the continuation guard grants permissions, sandboxes specialists, or proves engineering correctness. Each specialist runs in a separate Pi process and receives its role skill; the parent session retains approvals. The separate process isolates context, not permissions. Pi remains responsible for tools, trust, permissions, and sandboxing.

## Update or remove

If you previously ran `/system2-init`, follow the [preview migration steps](https://github.com/DeliberateCode/System2/blob/main/docs/installation/pi.md#migrating-projects-initialized-with-the-pi-preview) to retire the old project prompt and any legacy local System2 extension before updating. Restart Pi or run `/reload` after updating.

```sh
pi update git:github.com/DeliberateCode/System2
pi remove git:github.com/DeliberateCode/System2
```

## License

MIT — see `LICENSE`.
