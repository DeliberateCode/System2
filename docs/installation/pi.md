# Installation and Updating (Pi)

System2 is available as a Pi package. It installs the workflow, `/skill:deliberate-inquiry` (`system2_inquiry`), overlay and profile commands, and 13 specialist role skills. Use Pi `1.6.0` or newer for `/system2` (deliberate inquiry via `system2_inquiry` requires and is verified on Pi `1.10.0+`). Overlay and profile commands also need Python 3.11 or newer on your `PATH`.

## Install

Check your Pi version before installing System2.

```sh
pi --version
```

If you have a version below 1.6.0, use `pi update --self` for a self-managed Pi install or upgrade Pi through the package manager you used to install it. Run `pi --version` again before continuing.

Install System2 from your terminal.

```sh
pi install git:github.com/DeliberateCode/System2
```

Restart Pi or run `/reload`. The package sets up its specialist automatically. It creates `agents/system2-specialist.md` under your Pi agent directory (`~/.pi/agent` by default) and preserves existing files. It reuses a compatible `subagent` tool or loads the bundled [official Pi example](https://github.com/earendil-works/pi/tree/v1.6.0/packages/coding-agent/examples/extensions/subagent).

`/system2-setup` is only for checking or retrying setup. If setup reports a conflicting specialist definition, review and back up the file it names, move it outside Pi's agent directory, then retry to recreate the packaged definition.

Verify the installation with:

```sh
pi list
```

## Run

Open your project and start the workflow explicitly with:

```text
/system2 <your task>
```

- Only an actual `/system2` command activates System2 on the current session branch. Ordinary conversations—even when `spec/`, a composition lock, a saved profile, or quoted orchestrator headings appear—stay outside System2. When active, System2 displays a concise status indicator in Pi's footer/status bar (`System2 [<state>] <objective>`) that updates on waiting, resumption, completion, exit, reload, compaction, and `/tree` navigation. Querying an inactive workflow state or `/system2-doctor` states explicitly that specialist tools are available while workflow continuation remains inactive until `/system2 <task>` is invoked.
- System2 never creates or modifies your repository's `CLAUDE.md` or `AGENTS.md`.
- For an existing System2 project, invoke `/system2` and ask it to read the current `spec/` files and diff, then continue the next unfinished task.
- Directly requesting a System2 role skill completes only that bounded assignment without activating the full workflow.
- Use `/skill:deliberate-inquiry <request>` to test premises, assumptions, and alternatives with a dedicated zero-tool interviewer via `system2_inquiry` (direct `streamSimple` without tool declarations, memory-first with opt-in `persist: true` for authorized native disk storage across reload on the original continuing branch; verified on Pi `1.10.0`, returning a truthful version error on Pi `< 1.10.0` without breaking `/system2`). Disk storage needs POSIX file ownership checks, so on Windows a `persist: true` request that needs it fails before the model is called; in-memory inquiry works there.
- If `System2-Pi-Skills <= 0.1.0` is also installed, it already provides `system2_inquiry`, so Core uses that tool instead of registering its own. Pi loads whichever `deliberate-inquiry` skill comes first; both work with that tool. `/system2-doctor` / `system2_runtime_diagnostics` reports which copy is in use. To use Core's copy, update `System2-Pi-Skills` to `0.2.0`, which retires its inquiry copy (`consult` and `stateless-loop` remain untouched), and run `/reload`. Update Core to `1.7.1` first: with Core `1.7.0` or older, `System2-Pi-Skills` `0.2.0` leaves you without inquiry.
- Use `/system2-doctor` for a read-only summary of the current workflow state and runtime diagnostics (installed System2 revision/source, active `subagent` implementation, `inquiry` status and collision checks, workflow and continuation guard status, legacy or shadowing `.pi/` files, and the most recent settlement metadata). `/system2-compose` and `/system2-profile` work with the bundled compiler. None of these commands start an engineering workflow. See [examples for overlays and profiles](../overlays/codex-pi.md).

### Optional monitoring

Use `/system2 --monitor claude Check the parser` to start [advisory monitoring](../monitoring.md). Use the normal installed Core extension in both lead and child processes; no additional extension or overlay is needed.

### Optional shared default

With an existing profile named `design`, run these in Pi:

```text
/system2-compose --set-default design
/system2-profile --default
/system2-doctor --default
/system2 Review the import queue
```

Review and confirm the shared choice. Profile shows what you chose; doctor predicts a new start here. Use a leading `--no-default` to skip inheritance once, not this project's Pi composition.

**Pi 1.10.0 parses the prompt before System2 sees it.** It removes grouping quotes and collapses unquoted whitespace, including newlines. System2 preserves the remaining expanded text exactly, not the original input.

- `/system2 "--no-default" review` requests bypass with task `review`.
- `/system2 -- --no-default review` passes `--no-default review` literally without bypass.
- `/system2 --no-default -- review --no-default` requests bypass with task `review --no-default`. Once the task begins, later options are literal.

After an update or reload, check `/system2-doctor --default`. If inherited guidance changed, repair the sources and review the same name again, or use `/system2-compose --clear-default`. For a stale explicit lock, preview `/system2-compose --from-lock`. See the [worked example and recovery guide](../overlays.md#choose-a-shared-default).

## Runtime boundary and continuation guard

The parent session keeps user approvals and dispatches each specialist through the `subagent` tool. System2 checks its specialist definition before dispatch and blocks the call if the definition is missing or conflicting. The official extension starts a separate Pi process with the task and role skill. For an inherited auxiliary it uses the same specialist with a private reader and the verified contract, not a new role or per-call tool filter. The child runs with Pi's normal subprocess configuration and permissions. If delegation is unavailable, the workflow pauses.

System2's Pi adapter also validates `system2-specialist` results without modifying the vendored Pi v1.6.0 upstream example: if a System2 specialist child stops with `stopReason="length"`, `error`, `aborted`, or empty evidence (even with process exit code `0`), System2 marks the result incomplete (`isError: true`) so truncated output is never accepted as proof of task completion. Unrelated `subagent` calls that do not target `system2-specialist` are left untouched.

When a System2 workflow is explicitly activated via `/system2` in the parent session, System2 runs a lead-only, bounded continuation check on Pi's `agent_before_settle` boundary:

- The lead records active scope, user authorization provenance (grounded in an actual user message or recorded decision), explicit exclusions or `stopAfterTasks` boundaries, task status/verification state, and scoped blockers via `system2_workflow_state`. Generic `system2_workflow_state` updates cannot activate an inactive or completed conversation, and inconsistent status labels (`awaiting_decision`, `awaiting_approval`, `ready_for_gate5`, `completed`, `paused`, `inactive`, or `active: false`) cannot hide known unfinished authorized runnable work. Missing task/workflow bookkeeping in an active implementation workflow triggers bounded state-repair feedback rather than a redundant approval request.
- When human participation is genuinely required (a real choice, missing factual information, or an external human action), the lead calls `system2_request_user_input`. Blocking dialogs are deferred while independent authorized runnable work remains unless the user explicitly requested immediate consultation. In Pi TUI mode, choices use `ctx.ui.select` (with an `Other...` free-text option) and factual prompts use `ctx.ui.input`. In Pi RPC mode (`ctx.hasUI` is `true`), System2 emits Pi's standard `extension_ui_request` dialogs and relies on the RPC client implementing the `extension_ui_request`/`extension_ui_response` round trip. In non-interactive modes (`print`, `json`, or hosts without dialog UI), the tool returns a clear, answerable textual fallback without hanging or implying that a dialog was shown. Answered UI prompts are persisted on the session branch as `recorded_decision` provenance (`system2-decision:<id>`) without fabricating a user chat message; the lead then applies the user's actual disposition to the affected scope via `system2_workflow_state` (clearing blockers and resuming automatically only when the answer resolves the dependency, or keeping blocked/deferring when it does not). Cancellation, Escape, or timeout grants no approval, preserves the unanswered request across reload/compaction, and prevents immediate re-prompt loops.
- If the model stops normally (`stopReason="stop"`) while authorized runnable work or routine verification remains, and no cancellation, explicit stop boundary, queued user message, or other boundary continuation applies, System2 appends a hidden `custom_message` and requests one further run.
- Interventions are bounded by a finite no-progress limit (default `2` consecutive stops without material task or action-tool progress) and an overall intervention budget (default `8`). Rewritten summaries, timestamps, or log entries alone do not count as material progress. Exhausting the budget reports a **stalled** outcome with the last attempted action and remaining work rather than claiming success or missing user approval.
- Ordinary conversations, specialist subprocess runs, unrelated backlog (`authorized: false`), and abandoned session branches never activate the guard.
- State is persisted on the active Pi session branch (`ctx.sessionManager.getBranch()`) so compaction, `/tree` navigation, `/reload`, and `/resume` preserve active workflows, approval waits (including Gate 5 / `ready_for_gate5`), pause state, blockers, and stalled budgets without resetting a stalled budget or overriding a recorded pause.
- Completion (`completed`), cancellation, or explicit workflow exit (`inactive`) stops continuation checks and compaction reminders while preserving `spec/` evidence. Paused or stalled work resumes only on an actual resume directive, never merely because an unrelated message contains words like "continue" or "resume". Ending a workflow does not erase instructions already present in chat history; start a fresh conversation for clean context separation.
- This continuation check is a bounded scheduling safeguard, not a permission sandbox and not proof of engineering correctness.

### Provider-specific settlement diagnostics (`endTurn` and text phases)

Each active-workflow settlement records terminal metadata inspectable via `system2_runtime_diagnostics` and `/system2-doctor`: Pi and System2 versions, provider/API/model, `stopReason`, `rawStopReason`, optional `endTurn`, structured tool-call count, OpenAI Responses text-phase metadata (`commentary` vs. `final_answer`), workflow disposition, and continuation decision.

In verified Pi 1.6.1 and 1.8.0 runtimes, `@earendil-works/pi-ai`'s `openai-codex-responses` adapter preserves `endTurn` on assistant messages, while Pi's core agent loop does not treat `endTurn=false` as a default continuation trigger. System2 captures `endTurn=false` as diagnostic evidence rather than unrestricted permission to retry; continuation always remains governed by active workflow authorization, runnable scope, stop boundaries, and the finite progress budget.

Pause any other agent before allowing Pi to edit the same checkout.

## Migrating projects initialized with the Pi preview

If you previously ran `/system2-init` or emitted a project with the old extension-based compiler, update alone is not enough. Pi can still load the old `.pi/SYSTEM.md` as a system prompt even though the updated package no longer provides tools such as `system2_delegate`. The new package uses the official `subagent` tool instead, and its `/system2` prompt does not replace a project system prompt.

In each affected project, close Pi and review the following paths before updating:

- `.pi/SYSTEM.md`: archive it if it is the old System2 prompt (look for references to `system2_delegate` and `system2_request_gate_approval`). If it contains your own instructions, keep them separately and restore only the project-specific guidance, without the retired tool requirements. Leave unrelated system prompts alone.
- `system2.pi.lock.json`: archive the old preview lock with the generated prompt. The new installed package does not need a project lock. If you previously compiled a project locally, the old lock's ownership inventory can help identify other generated artifacts, including obsolete prompts and skills that can shadow the new package. Inspect each file before moving it; not every listed file was necessarily installed.
- `.pi/extensions/system2.ts`: archive this file if it is the legacy System2 project extension. Do not remove other extensions or caller-owned settings.

Move only the reviewed legacy files to a backup **outside Pi's discovery paths**, preserving local edits. Do not delete `.pi/`, `AGENTS.md`, or `spec/`. If the old preview was installed separately from the new package source, remove its entry with `pi remove <old-source>` using the exact source shown by `pi list`. After updating, restart Pi or run `/reload` to set up the new specialist automatically. Use `/system2-doctor` to check the existing workflow state before resuming.

## Update

```sh
pi update git:github.com/DeliberateCode/System2
```

Restart Pi or run `/reload` to pick up the updated package. You can also update all installed Pi packages with:

```sh
pi update --extensions
```

## Remove

```sh
pi remove git:github.com/DeliberateCode/System2
```

The package's extension is removed with the package. If you no longer need the setup-created `agents/system2-specialist.md` in your Pi agent directory, review it and remove or archive it separately. Existing extensions and project specs are not changed.
