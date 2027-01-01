# Optional monitoring in System2 1.8

Start a monitored assignment from the **worker's normal UI**. For example, in Pi:

```text
/system2 --monitor claude Check why the parser drops the last record. No edits.
```

Pi does the work. Every 15 minutes, if there’s new evidence, Core asks a fresh Claude Code process whether the work still serves the assignment. The lead’s clock keeps running across handoffs, even when each specialist finishes before its own first check. Omit `--monitor` to run normally: no review process or extra model calls. No overlay, separate launcher or change to approval gates is involved.

## What the monitor checks

The reviewer compares recent tool evidence with the original assignment and binding constraints, not just the current handoff. Even an approach that could succeed may add unnecessary work. The monitor looks for invented requirements, speculative frameworks or dependencies, excessive planning, delegation, documentation or retesting, and a plan that delays useful behavior when a simpler adequate approach is visible.

Complexity alone is not a problem. An agent can withdraw its own unnecessary commitments, not drop requested features, repository obligations, safeguards or required checks. If the user asked for four harnesses, a one-harness pilot isn't a substitute. A useful finding names the observed work, explains the problem and proposes one concrete correction. Insufficient evidence calls for `no_intervention`. Each review includes up to eight recent tool observations and three prior recommendations for that worker.

**Lead reviews** also include assignment totals and summaries of up to eight recently active specialists with known tasks. Each summary shows the task excerpt, state, tool count and latest observed tool input and result, when available. `completed` means the specialist stopped, not that its work passed verification. `repeated` counts observations matching another specialist’s tool, input excerpt and result among the last 64 specialist observations. A match can be a necessary recheck. **Specialist reviews** still focus on the individual handoff; they don’t receive the other specialists’ summaries.

## Who receives advice

- **Worker:** the reviewed agent can make the correction within its assignment and authority.
- **Orchestrator:** the lead needs to change the overall approach, handoff, duplicate assignments, sequencing or a commitment the specialist cannot withdraw. Core sends the lead the specialist ID, a task excerpt and the finding. It does not ask the specialist to relay it. A lead's own finding goes to the lead once.

Delivery waits for a supported boundary, not an interruption. After delegation this can be Claude Code's `PostToolBatch`, Pi's next `context`, Codex's `PostToolUse` on a wait tool, or Antigravity's next lead `PreInvocation`. Observed input and approval waits still block delivery. Codex's `PreModelRequest` alone cannot inject advice.

Core keeps the first still-relevant finding for each worker. The lead can also receive up to eight queued findings from specialists, one per specialist, dropping the oldest on overflow. **`--monitor-timeout` limits the review call, not the wait for delivery.** Unrelated work and normal specialist completion don’t clear advice queued for the lead. Core can discard it if the lead or a specialist gets a different result for the same operation or completes a recommended read, or if the relevant task is cancelled or replaced. Core also suppresses recent duplicate actions.

If the run ends without another delivery opportunity, pending advice is lost. Check that advice still applies. It never authorizes work or changes a gate.

## Before enabling

Use Core 1.8.2 with Python 3.11+ and a configured, authenticated monitor CLI on the worker's trusted `PATH`. Pi probes `python`, `py -3`, then `python3` on Windows, or `python3` then `python` on macOS and Linux. It validates each candidate in isolation and runs the selected interpreter directly. Windows needs neither a Python alias nor WSL. The monitor can be the same CLI as the worker. Check which executable and account will run.

**Reviews use the monitor’s provider and quota.** Lead checks during delegation can mean more calls and larger prompts than in 1.8. Only enable monitoring if that provider may receive the assignment, specialist tasks and summaries, prior advice, and tool input and output excerpts. These can include Pi `subagent` arguments and returned text or Claude Code `Agent`/`Task` prompts and results, even for short handoffs. Core doesn’t request private reasoning or attach conversation histories, but excerpts can contain code, file contents, errors or secrets. There is no secret filter.

| Worker | Native start | Setup and delivery |
|---|---|---|
| [Claude Code](installation/claude-code.md) | `/system2:run --monitor pi TASK` | Enable the System2 plugin. Tool hooks return additional context to the calling session or subagent. |
| [Pi](installation/pi.md) | `/system2 --monitor codex TASK` | Use the installed Core extension in both processes. The bundled subagent launches Pi directly; a lead-only `-e` doesn't install Core in children. Advice enters the next model request through `context`. |
| [Codex](installation/codex.md) | `$system2:system2 --monitor agy TASK` | Review and trust the exact bundled hooks in `/hooks` before use. Both lead and child use native tool-hook context, not app-server steering. |
| [Antigravity CLI](installation/antigravity.md) | `/system2 --monitor claude TASK` | Verify the enabled plugin's `system2-monitor` entry in `/hooks`. `PreInvocation` supplies a system reminder in the active conversation. |

On Windows the three plugin hosts use `node.exe` on PATH for Python selection. Claude Code's hooks use Git Bash; Codex needs support for `commandWindows`. On POSIX keep `python3` 3.11+ on PATH. Claude Code and Codex invoke it directly there; Antigravity uses the Node launcher with a Python fallback for hosts without Node. Hook changes may need fresh review. On Windows use native monitor executables (`agy.exe`, `claude.exe`, `codex.exe`, `pi.exe`); an npm Pi installation with its standard Node entry point also works without executing a batch shim.

The three plugin hosts run small synchronous hook handlers to detect activation and route events. They don't install global or workspace settings. Review host trust prompts yourself. If you used the separate prototype, remove its project overlay and any corresponding `pi.js` or `hook.py` registrations after review; don't run both. Core does not import the prototype.

### Codex specialist scope

Codex can deliver a specialist's initial message without a child prompt hook. On monitored runs Core asks the lead to start each handoff with a shareable line such as `System2 scope: Review the parser diff; do not edit files.` and give the task a unique, descriptive name such as `s2_review_parser_diff__no_edits`. The name declares the same objective and limits when the message is opaque. Do not put secrets in either field. These summaries do not replace the actual handoff or change what the specialist may do.

For native V2 spawns Core matches the returned canonical task path to the child's own session metadata, checking both session and thread IDs. It reads only the first metadata record at the hook-provided path, not conversation messages. Only the scope line or the explicitly formatted task name goes to the reviewer, never the spawn body. A direct child prompt takes precedence. Without a reliable match (for example, missing session metadata in an ephemeral run), specialist reviews stay paused rather than using the lead's objective. The specialist itself continues.

## Options and lifecycle

- Use one of `claude`, `pi`, `codex`, `agy` after `--monitor`. Optionally add `--monitor-model ID` (exact `provider/id` for Pi), `--interval SECONDS` (default 900, or 15 minutes) and `--monitor-timeout SECONDS` (default 45). Times must be positive and finite. Omit the model for the CLI default outside the project. No fallback to another harness.
- Put `--no-default` first if needed. It controls overlay inheritance, not monitoring. Use `--` to end options: `/system2 -- --monitor pi` is a literal task. Flags later in task text don't activate monitoring. Plain chat and starting a specialist are not activation commands.
- Check for the `System2 monitoring active` notice. Missing hook trust, disabled extensions or an incompatible CLI can prevent monitoring. Don't assume it is active just because a prompt mentions it. Reviews are inspection-only and advisory; errors and timeouts do not stop authorized work. A notice can arrive at the next hook. No intervention, no remaining delivery boundary and failure are not approvals.
- Each worker has its own timer and at most one review in flight. Core skips checks with no new observations or specialist activity and doesn’t make catch-up calls after a slow review. Specialist starts, tool observations and stops can trigger a lead review at the next check. A confirmed delegation wait delays lead advice delivery, not the lead’s review timer.
- An observed input or approval wait on the lead or a specialist pauses new lead reviews and lead advice delivery. A waiting specialist also pauses its own reviews and delivery.
- **Antigravity as worker:** There’s no separate permission event, so Core treats tool calls as possible approval waits. For a foreground `invoke_subagent`, lead reviews pause at `PreToolUse`. If the call has a nonblank `Prompt` and its successful `PostToolUse` result identifies the child by `conversationId`, Core clears only that call’s wait. Reviews can resume while the lead waits for the child. Core delivers advice at the lead’s next eligible `PreInvocation`. Ordinary tools and unconfirmed spawns still pause reviews, even in the same batch. The lead’s spawn evidence includes a `Prompt` excerpt and `spawned`, not other arguments or the raw result.
- The opt-in is for this invocation, not future conversation turns. A worker’s final stop or settlement ends its reviews. Start a fresh monitored command to resume after a turn has ended. To stop the current bridge, use the activation notice's `kill -USR1 PID` on POSIX or `taskkill /F /PID PID` on Windows only while that bridge is running. This cancels reviews, not the worker. Antigravity can repeat a monitored prompt after a forced Windows stop. Windows uses local-only, current-user named pipes and kill-on-close jobs. Its Pi bridge watches the original lead process handle; other Windows hooks expire after 30 minutes without events. For crash recovery on POSIX, the bridge checks for its launching process after 30 minutes without events. A short-lived hook launcher may make a long idle session appear closed. No scheduler is installed persistently.
- An Antigravity [`Stop` with `fullyIdle: false`](https://antigravity.google/docs/hooks/#stop) can leave the lead monitoring background work or waiting to deliver advice. With only the background lead left, the bridge waits up to 30 minutes for a pending child or the lead to resume. A fully idle lead stop, cancellation or error ends that wait. On POSIX, disabling an active Antigravity run retains a dormant listener until stop so a repeated prompt cannot reactivate it.

## Review counters

Look for `System2 monitor reviews:` on the next lead event after counts change (Antigravity: the next lead `PreInvocation`; Pi: UI notice or stderr). Counts are cumulative for this run and contain no task or advice text. Notices combine changes and omit zero counts. A quiet lead can delay updates, and the host may never show a final count.

- `lead` and `specialist` count review attempts started, including any still running. They don’t count workers or billed calls.
- `no_intervention` means the reviewer returned no advice. `failed` counts review errors, including timeouts; `cancelled` counts interrupted reviews.
- `queued` counts findings accepted for later delivery, not current queue depth. `discarded` counts dropped findings, including stale or duplicate advice. `delivered` means the bridge returned advice at a supported boundary, not that a model saw or followed it. The same finding can count as queued and later delivered or discarded.

## Verification boundary

**1.8.2 assignment monitoring fix:** A simulated hour with ten six-minute Pi specialists and a 15-minute interval produced four lead reviews and no specialist reviews. The first finding reached the lead after a three-minute wait despite a 45-second review timeout. This tests scheduling, not live throughput.

Synthetic Antigravity worker events cover foreground delegation, mixed waits and delivery at the next eligible lead `PreInvocation`. This was not a live Antigravity worker run.

With native Pi 1.10.0 and a scripted local Pi provider, the original Core 1.8.1 build missed the eight-second check during the third delegation. With the fix, Antigravity 1.6.7 reviewed three handoffs and two passing catalog results at that point. It advised the lead to stop repeating the catalog check and cover invoices and ledger. Only the first lead request after delegation received the advice. A distinct-check control returned `no_intervention`. These were live monitor judgments on fixtures, not a benchmark or evidence of autonomous Pi compliance.

### Earlier verification

On native Windows 11 with Python 3.13.17 and a WindowsApps `python3` alias, Pi 1.10.0 activated the candidate, delegated to a separate Pi specialist, and delivered a real Antigravity 1.6.4 recommendation in the child's next context. A scripted local Pi provider deliberately repeated a wrong read, then requested both expected files after receiving advice. This proves native activation, review and routing, not Pi model judgment. The disposable smoke in `compiler/evals/pi_monitor_smoke.py` requires explicit `--live-agy` and uses monitor quota. Separate kernel tests cover concurrent sessions, owner exit and review-tree cleanup. The other Windows worker integrations and monitor choices have not been qualified end to end.

A native Pi 1.10.0 → Pi 1.10.0 routing smoke used the bundled extension, a 0.2-second interval and scripted local providers for both CLIs. The tool-free monitor reviewed a specialist's read while the lead waited on `subagent`. The first lead request after the child finished contained the tool result and the advice with that child's ID and task. Neither child request contained the advice. The bridge exited and its socket was removed. Routing on the other three workers was checked with adapter events, not new live runs.

Separately, three Antigravity 1.6.7 default-provider reviews used synthetic evidence for a missing-file warning on four hosts. With an existing four-host warning function and evidence of a new registry and signoffs solely for hypothetical hosts, it advised the orchestrator to remove those prerequisites, reuse the function and test all four routes. It returned `no_intervention` both for the required four-route work and for a lone registry class excerpt. These are individual observations, not a quality benchmark.

The packaged adapter suite uses native event fixtures and simulated monitor CLIs for all 16 pairs. In development, Claude Code 2.1.358 → Claude Code and Pi 1.10.0 → Pi ran the actual native commands, delegated specialists and tool-free monitor CLIs with local scripted providers. The next specialist requests contained the advice. These tests check delivery, not model judgment.

Antigravity 1.6.7 → Codex 0.179.0 used disposable project hooks calling the packaged bridge, with slash expansion off, not an installed Core upgrade. A native research child quoted and applied scripted Codex advice before stopping. A separate run with the normal Codex provider returned no intervention. Antigravity's monitor CLI also produced a recommendation from synthetic observations.

Codex 0.179.0 → Antigravity 1.6.7 passed on commit `4cf9a944f51f99d89d0433656765e17efedac97c`. A disposable Codex home used the packaged commands with the plugin path resolved and all ten hooks personally reviewed and trusted. The native Codex CLI used a scripted local provider; the `agy` CLI used its normal provider. The explicit `$system2:system2 --monitor agy --interval 2 --monitor-timeout 35` invocation started monitoring and Codex spawned a V2 specialist. Its thread metadata matched the declared task path. After two failed reads, the child model request at 14.15 seconds contained advice naming `actual.txt` and `expected.txt`, specified only in the child scope. The scripted child then read both files and a receipt, confirming 14 vs 41 before finishing. The bridge, reviewer and socket were gone after exit.

This checks routing and action on advice, not independent Codex model judgment, plugin installation, every live pairing or other CLI versions.
