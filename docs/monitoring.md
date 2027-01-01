# Optional monitoring in System2 1.8

Start a monitored assignment from the **worker's normal UI**. For example, in Pi:

```text
/system2 --monitor claude Check why the parser drops the last record. No edits.
```

Pi does the work. Every 15 minutes, if there is new tool evidence, Core asks a fresh Claude Code process whether the approach still serves the assignment. An active specialist can receive advice directly. Omit `--monitor` to run normally: no review process or extra model calls. No overlay, separate launcher or change to approval gates is involved.

## Before enabling

Use Core 1.8 on a POSIX host with `python3` 3.11+ on the worker's `PATH` and a configured, authenticated monitor CLI on that same path. The monitor can be the same CLI as the worker. Check which executable and account will run. **Reviews use the monitor's provider and quota.** Only enable them when that provider may receive the assignment, available specialist task, tool inputs and output excerpts (which may include code, errors, file contents or secrets). There is no secret filter. Core doesn't request private reasoning or send a transcript as evidence.

| Worker | Native start | Setup and delivery |
|---|---|---|
| [Claude Code](installation/claude-code.md) | `/system2:run --monitor pi TASK` | Enable the System2 plugin. Tool hooks return additional context to the calling session or subagent. |
| [Pi](installation/pi.md) | `/system2 --monitor codex TASK` | Use the installed Core extension in both processes. The bundled subagent launches Pi directly; a lead-only `-e` doesn't install Core in children. Advice enters the next model request through `context`. |
| [Codex](installation/codex.md) | `$system2:system2 --monitor agy TASK` | Review and trust the exact bundled hooks in `/hooks` before use. Both lead and child use native tool-hook context, not app-server steering. |
| [Antigravity CLI](installation/antigravity.md) | `/system2 --monitor claude TASK` | Verify the enabled plugin's `system2-monitor` entry in `/hooks`. `PreInvocation` supplies a system reminder in the active conversation. |

The three plugin hosts run small synchronous hook handlers to detect activation and route events. They don't install global or workspace settings. Review host trust prompts yourself. If you used the separate prototype, remove its project overlay and any corresponding `pi.js` or `hook.py` registrations after review; don't run both. Core does not import the prototype.

### Codex specialist scope

Codex can deliver a specialist's initial message without a child prompt hook. On monitored runs Core asks the lead to start each handoff with a shareable line such as `System2 scope: Review the parser diff; do not edit files.` and give the task a unique, descriptive name such as `s2_review_parser_diff__no_edits`. The name declares the same objective and limits when the message is opaque. Do not put secrets in either field. These summaries do not replace the actual handoff or change what the specialist may do.

For native V2 spawns Core matches the returned canonical task path to the child's own session metadata, checking both session and thread IDs. It reads only the first metadata record at the hook-provided path, not conversation messages. Only the scope line or the explicitly formatted task name goes to the reviewer, never the spawn body. A direct child prompt takes precedence. Without a reliable match (for example, missing session metadata in an ephemeral run), specialist reviews stay paused rather than using the lead's objective. The specialist itself continues.

## Options and lifecycle

- Use one of `claude`, `pi`, `codex`, `agy` after `--monitor`. Optionally add `--monitor-model ID` (exact `provider/id` for Pi), `--interval SECONDS` (default 900, or 15 minutes) and `--monitor-timeout SECONDS` (default 45). Times must be positive and finite. Omit the model for the CLI default outside the project. No fallback to another harness.
- Put `--no-default` first if needed. It controls overlay inheritance, not monitoring. Use `--` to end options: `/system2 -- --monitor pi` is a literal task. Flags later in task text don't activate monitoring. Plain chat and starting a specialist are not activation commands.
- Check for the `System2 monitoring active` notice. Missing hook trust, disabled extensions or an incompatible CLI can prevent monitoring. Don't assume it is active just because a prompt mentions it. Reviews are inspection-only and advisory; errors and timeouts do not stop authorized work. A notice can arrive at the next hook. No intervention, no remaining delivery boundary and failure are not approvals.
- One review per worker at a time. The interval is the delay between checks, not an interrupt deadline. Core uses up to eight recent observations and three prior recommendations. It skips new checks during observed input/approval waits (Antigravity conservatively pauses throughout tools). Delivery may miss a short task. Pending advice expires after the configured timeout. Workers must check whether suggestions still apply.
- The opt-in is for this invocation, not future conversation turns. A worker's stop or settlement ends its reviews. Start a fresh monitored command to resume after a turn has ended. To disable during work, use the current activation notice's `kill -USR1 PID` from another terminal while the run is active. This cancels reviews, not the worker. For crash recovery, the bridge checks for its launching process after 30 minutes without events. A short-lived hook launcher may make a long idle session appear closed. Antigravity retains a dormant listener after disablement until stop, so a repeated prompt cannot reactivate it. No scheduler is installed persistently.

## Verification boundary

The packaged adapter suite uses native event fixtures and simulated monitor CLIs for all 16 pairs. In development, Claude Code 2.1.358 → Claude Code and Pi 1.10.0 → Pi ran the actual native commands, delegated specialists and tool-free monitor CLIs with local scripted providers. The next specialist requests contained the advice. These tests check delivery, not model judgment.

Antigravity 1.6.7 → Codex 0.179.0 used disposable project hooks calling the packaged bridge, with slash expansion off, not an installed Core upgrade. A native research child quoted and applied scripted Codex advice before stopping. A separate run with the normal Codex provider returned no intervention. Antigravity's monitor CLI also produced a recommendation from synthetic observations.

For Codex 0.179.0 as worker, a local scripted provider exercised a real V2 spawn and the child metadata lookup. Hook contracts were checked against the matching release. End-to-end Codex worker delivery still requires reviewed and trusted hooks; it has not been verified. These checks are not a live-provider matrix or validation of other versions.
