# System2 — Deliberate Engineering Workflows

System2 is an **outcome-driven, verification-first** workflow for software engineering with AI assistance. It is available for **Claude Code**, **Codex**, **Pi**, and **Antigravity**; all four support the same gates, roles, and project artifacts.

## What is System2?

System2 replaces ad-hoc prompting with a deliberate, verification-first engineering workflow:

```text
Scope → (Optional Context / Requirements / Design / Tasks) → Implementation → Verification & Final Review → Ship
```

The name comes from Daniel Kahneman's dual-process theory: System 1 is fast and intuitive, while System 2 is slow and deliberate. This workflow emphasizes clear scope, working software early, verification, independent final review, and risk awareness—commissioning formal planning artifacts only when explicitly requested or warranted by consequential risk or coordination needs.

An orchestrator drives the workflow and delegates specialist work to subagents. The harnesses share the workflow and role contracts, but differ in how they launch subagents and enforce constraints.

## Core workflow

### Specialist roles

| Role | Responsibility |
|------|----------------|
| `repo-governor` | Discover and report repository commands, topology, conventions, and host-configuration recommendations (read-only on host instruction and settings files) |
| `spec-coordinator` | Draft `spec/context.md` |
| `requirements-engineer` | Write testable requirements in `spec/requirements.md` |
| `design-architect` | Produce `spec/design.md` |
| `task-planner` | Create an ordered plan in `spec/tasks.md` |
| `executor` | Implement authorized work with small, reviewable changes |
| `test-engineer` | Run verification and improve tests |
| `security-sentinel` | Review security-sensitive changes and threat models |
| `eval-engineer` | Evaluate agentic or model-dependent behavior |
| `docs-release` | Update documentation, changelogs, and release notes |
| `code-reviewer` | Review correctness, scope, and maintainability; run simplification and `spec-audit` modes |
| `postmortem-scribe` | Produce incident postmortems |
| `mcp-toolsmith` | Design and review MCP tools |

The active harness controls which tools are available to these roles.

### Specialist model and effort

Only an explicit workflow routes pipeline specialists. The lead keeps your model and effort. Specialists inherit its model. Ordinary effort is low for repository discovery and release documentation, high for security review, and medium otherwise. The lead requests high for complex design or evaluation judgments, consequential independent final review, and other assignments where uncertainty, correctness or risk warrants it.

To override one role for this run, start the task after any options with `@route(role model=ID effort=LEVEL)`. Omit either field to keep its default. Use `inherit` to follow the lead instead of the role policy. Repeat for distinct roles. For example, in Pi:

```text
/system2 @route(executor effort=high) @route(code-reviewer effort=inherit) Fix the export bug
```

Use an exact available model on the same provider (Pi: `provider/id` within the session's model scope). Effort choices are `low`, `medium`, `high` and `inherit`. These directives do not configure ordinary sessions, direct role requests, monitors or the interviewer.

Claude Code and Codex use per-call fields on `Agent` and `spawn_agent` when enabled. Pi's bundled single-agent tool passes `--model` and `--thinking` to the child; a separately configured tool is not replaced. Antigravity uses the model options exposed by `invoke_subagent`; a model tier is not an effort control. Unsupported settings are reported, not approximated by switching models. Handoff evidence distinguishes the request from settings confirmed by the host.

### Quality gates

Work uses explicit approval checkpoints where they add real control:

- **Gate 0 — Scope (default):** confirm the goal, constraints, definition of done, and whether direct implementation or specific optional planning is warranted
- **Gate 1 — Context (conditional):** approve `spec/context.md` only when required by the user or a binding obligation
- **Gate 2 — Requirements (conditional):** approve `spec/requirements.md` only when required by the user or a binding obligation
- **Gate 3 — Design (conditional):** approve `spec/design.md` only when required by the user or a binding obligation
- **Gate 4 — Tasks (conditional):** approve `spec/tasks.md` only when required by the user or a binding obligation
- **Gate 5 — Ship (default):** approve the final diff, verification evidence, and risk checklist after independent final review

Gate 0 and Gate 5 apply by default unless waived. Intermediate planning gates (Gates 1–4) apply only when required by the user or a binding obligation; performing optional planning does not automatically activate an approval gate or the rest of the planning chain.

### Deliberate inquiry

When consequential ambiguity, risk, or a questionable premise remains after reasonable investigation, you (or the orchestrator) can run **deliberate inquiry** before committing:

- **Claude Code:** `/system2:deliberate-inquiry <request>` — host-enforced zero-tool `system2:deliberate-interviewer` (verified on `2.1.358`; `SendMessage` resumption requires session persistence)
- **Pi:** `/skill:deliberate-inquiry <request>` — host-enforced zero-tool `system2_inquiry` via direct model streaming, memory-first with opt-in `persist: true` (verified on Pi `1.10.0`; `/system2` remains compatible with Pi `1.6.0+`)
- **Antigravity:** `/deliberate-inquiry <request>` — host-restricted `deliberate-interviewer` (`tools: [send_message]`, `inheritMcp: false`, verified on `1.6.4`) with idle re-engagement via `send_message`
- **Codex:** `$system2:deliberate-inquiry <request>` — native subagent thread (`spawn_agent` with `fork_turns: "none"`, continued via `followup_task` / `send_input`, verified on `0.179.0`), **instructions-guided / advisory** (not host-locked; falls back to disclosed grounded self-critique when host-enforced tool isolation is required)

Deliberate inquiry is not an extra gate, requires no minimum rounds, consensus, or mandatory brief artifact, and never authorizes implementation or replaces independent final review. Ordinary reversible choices proceed without inquiry.

### Optional monitoring

Use `/system2 --monitor claude Review the parser` in Pi or Antigravity, or the same options after `/system2:run` in Claude Code or `$system2:system2` in Codex. A separate CLI reviews new evidence every 15 minutes by default. It can advise the lead across short handoffs and still review longer-running specialists individually. No overlay, launcher or new approval gate. Omit `--monitor` to run normally.

Lead reviews can now include specialist activity and delegation results, increasing provider usage. Check [what gets shared, review counts and delivery limits](docs/monitoring.md) before enabling monitoring.

### Project artifacts

Optional planning and verification artifacts live under `spec/` when warranted:

```text
spec/
├── context.md       # Problem, goals, constraints, and success criteria (optional)
├── requirements.md  # Testable requirements (optional)
├── design.md        # Architecture, interfaces, and failure modes (optional)
├── tasks.md         # Ordered implementation tasks (optional)
└── security.md      # Threat model when applicable
```

Straightforward implementation can proceed directly from Gate 0 scope confirmation using a complete delegation handoff without creating planning files under `spec/`.

## Choose a harness

All four harnesses are supported ways to run System2. System2 is explicitly opt-in on every harness: installing it makes its commands available without creating or modifying your repository's `CLAUDE.md` or `AGENTS.md`, and ordinary conversations in the same repository stay outside System2.

| Harness | Start command | Role execution | Host authority |
|---------|---------------|----------------|----------------|
| **Claude Code** | `/system2:run <task>` | Native subagents | Claude Code permissions and plugin hooks |
| **Codex** | `$system2:system2 <task>` | Native subagent threads | Codex sandbox, approvals, and tools |
| **Pi** | `/system2 <task>` | Separate Pi processes via the official subagent extension | Pi tools, project trust, and configuration |
| **Antigravity** | `/system2 <task>` | Native plugin subagents via `invoke_subagent` | Antigravity sandbox, approvals, and tool permissions |

Codex, Pi, and Antigravity give specialists separate context, but System2's workflow and approval rules are instructions, not programmatic checks.

### Claude Code

In Claude Code, install the plugin:

```text
/plugin marketplace add DeliberateCode/System2
/plugin install system2@system2-marketplace
```

Restart Claude Code, open your project, and start a workflow explicitly with `/system2:run <your task>`. Installing System2 does not write `CLAUDE.md` or `AGENTS.md` (`/system2:init` is retired). Have `python3` available for hooks and overlay commands. See [Claude Code installation](docs/installation/claude-code.md) for setup and migration from earlier releases that wrote `CLAUDE.md`.

### Codex

```sh
codex plugin marketplace add DeliberateCode/System2
codex plugin add system2@system2-marketplace
```

Restart Codex, then invoke `$system2:system2` with your task. Ordinary workflows need no separate setup. For monitoring, review Core’s bundled hooks in `/hooks`. The plugin includes the compiler for overlays and profiles. See [Codex installation](docs/installation/codex.md).

### Pi

Use Pi 1.6.0 or newer. Check with `pi --version` and see the [Pi installation guide](docs/installation/pi.md) if you need to upgrade.

```sh
pi install git:github.com/DeliberateCode/System2
```

Restart Pi or run `/reload`, then invoke `/system2 <your task>`. The package sets up its specialist automatically and includes the compiler for overlays and profiles.

### Antigravity

In your terminal (syncs with both Antigravity App and `agy` CLI):

```sh
agy plugin install https://github.com/DeliberateCode/System2/tree/main/distributions/antigravity
```

Invoke `/system2 <your task>` explicitly in your project conversation. The plugin extends Antigravity's base orchestrator with workflow skills, registers all 13 specialist roles as native subagents, and bundles the compiler for overlays and profiles. See [Antigravity installation](docs/installation/antigravity.md) for manual installation without the CLI.

If you used the earlier branch previews, follow the migration steps for [Codex hooks](docs/installation/codex.md#migrating-from-the-hook-based-preview) or [Pi project files](docs/installation/pi.md#migrating-projects-initialized-with-the-pi-preview) before updating.

## Using System2

Invoke System2 explicitly with a concrete engineering request (for example `/system2:run ...` in Claude Code, `$system2:system2 ...` in Codex, or `/system2 ...` in Pi):

```text
/system2:run Build email-and-password authentication with account lockout and audit logging.
```

Ordinary conversations in the same repository remain outside System2 even when `spec/`, a composition lock, a saved profile, or prior workflow evidence exists. Doctor, profile, and compose commands inspect or configure System2 without starting an engineering workflow.

The orchestrator checks any existing `spec/` artifacts when invoked, clarifies scope at Gate 0, and either delegates directly to `executor` or commissions specific optional planning when requested or warranted by consequential risk. When authorized implementation finishes, required checks and an independent final `code-reviewer` review run before Gate 5 ship approval.

When a workflow completes (after Gate 5 approval or completion of bounded work), is cancelled, or you explicitly exit it, System2 stops workflow-specific obligations and runtime intervention while preserving `spec/` artifacts, approvals, and verification evidence. Waiting at an approval gate (including Gate 5) is not completion. Ending a workflow does not erase instructions already present in chat history; start a fresh conversation when you want clean context separation.

To continue an existing System2 project, including when switching harnesses, use the same checkout. Explicitly invoke that harness's orchestrator and ask it to resume from the current specs (if any), recorded approvals, and diff. If approval for the current version of an artifact can't be established, confirm it again. The post-execution log carries verification evidence across sessions.

You can also request a specialist role directly to perform a bounded assignment without starting the full System2 workflow:

```text
Use the spec-coordinator to draft the context for a caching feature.
Use the code-reviewer in spec-audit mode to audit spec/.
Use the test-engineer to verify the current implementation.
Use the security-sentinel to review the authentication changes.
```

The default implementation flow is:

1. Confirm scope, constraints, and acceptance criteria (Gate 0).
2. Commission optional planning (`spec/context.md`, `spec/requirements.md`, `spec/design.md`, `spec/tasks.md`, or `spec-audit`) only when explicitly requested or warranted by consequential risk or coordination needs.
3. Implement the smallest useful working behavior and verify it against the actual objective, continuing through the complete authorized scope.
4. Run targeted tests, relevant quality checks, and any warranted specialist reviews.
5. Run an independent final code review covering the complete implementation and resolve material findings.
6. Approve the final diff and risks (Gate 5).

Use the harness-specific doctor command for a read-only status summary:

| Harness | Doctor |
|---------|--------|
| Claude Code | `/system2:doctor` |
| Codex | `$system2:system2-doctor` |
| Pi | `/system2-doctor` |
| Antigravity | `/system2-doctor` |

## Harness boundaries

System2 supplies workflow and role guidance. The active harness remains authoritative for models, tools, filesystem access, command execution, sandboxing, trust, and approvals.

- Claude Code can execute roles as isolated subagents and supports plugin hooks.
- Codex, Pi, and Antigravity delegate roles in separate contexts. This does not add a permission sandbox.
- Role instructions do not override host permissions or configuration.
- Do not allow multiple agents to edit the same checkout concurrently.

Use the harness's normal settings for permissions and trust. Workflow instructions do not add enforcement that the host does not provide.

## Optional overlays and profiles

All supported harnesses can preview and apply extra project rules (overlays) and switch between saved sets (profiles). Codex, Pi, and Antigravity include the compiler in the normal install; overlay and profile commands need Python 3.11 or newer.

### Default overlay profiles

You can [choose a saved profile as your default](docs/overlays.md#choose-a-shared-default) across Claude Code, Codex, Pi, and Antigravity. New System2 workflows then use its guidance without creating project-level overlay files. Saving a profile alone does not make it the default.

For example, if you have a profile named `design`, run **one** of these commands and confirm the preview. All supported harnesses share the choice under the same home directory.

| Harness | Set or replace the default |
|---------|----------------------------|
| Claude Code | `/system2:compose --set-default design` |
| Codex | `$system2:system2-compose --set-default design` |
| Pi | `/system2-compose --set-default design` |
| Antigravity | `/system2-compose --set-default design` |

Explicit project compositions take precedence. Use your harness's doctor command with `--default` to see what a new workflow would use, or put `--no-default` before the task to skip the default once. Resuming a workflow keeps its original selection.

## Shared cross-language quality checks

System2 ships a shared quality policy and execution CLI (`system2 quality`) supporting Python and TypeScript repositories out of the box, with extensible language adapters, tiered verification (`fast`, `task`, `deep`), advisory cross-language `ast-grep` structural rules, identity-aware baselines, evidence freshness checks, and optional mutation-testing integrations (`StrykerJS`, `mutmut`).

See [Shared Cross-Language Quality Checks](docs/quality.md).

## Specification auditing

When explicitly requested or warranted by consequential cross-artifact complexity, binding contract risk, or assurance obligations, System2 can run `code-reviewer` in read-only `spec-audit` mode across existing planning artifacts (`spec/context.md`, `spec/requirements.md`, `spec/design.md`, `spec/tasks.md`, and referenced contracts), complemented by focused drafting checks in `requirements-engineer`, `design-architect`, and `task-planner`.

Specification auditing checks for witnessed logical, temporal, authority, observability, tool-contract, and cross-artifact contradictions—as well as unnecessary self-generated commitments—without requiring an implementation diff. It is optional rather than a universal prerequisite for implementation, and it produces evidence for review—not formal verification, not gate approval, and not a replacement for post-execution verification or final code review.

See [Specification Auditing](docs/spec-audit.md).

## Engineering behavior

### Clear communication

System2 explains mechanisms, decisions, risks, and tradeoffs without narrating routine tool calls or exposing private reasoning. Structured requirements, evidence, approvals, and completion records remain precise.

See [Clear communication, rigorous execution](docs/communication.md).

### Verification loop

The executor follows a compact test-driven loop:

1. **Read and locate:** confirm the authorized outcome, constraints, and actual entry points.
2. **Red:** write or identify a test that fails for the intended reason.
3. **Green:** make the smallest change that passes.
4. **Refactor:** clean up and run relevant formatters or type checks.
5. **Verify:** run the appropriate test suite and report observed results.

If a failure persists after two correction attempts, the executor stops and reports a minimal reproduction instead of continuing indefinitely.

## Development

Run the repository suite from the root with Python 3.11:

```sh
python3 -m pip install -r requirements-dev.txt
python3 -m pytest -q
```

Regenerate committed channel artifacts with:

```sh
python3 compiler/tools/regen_all.py
```

See the [compiler README](compiler/README.md) for compiler usage and focused verification commands.

## Troubleshooting

| Harness | Verify installation | Reload |
|---------|---------------------|--------|
| Claude Code | `/plugin list` | Restart Claude Code |
| Codex | `codex plugin list --json` | Restart Codex |
| Pi | `pi list` | Run `/reload` or restart Pi |
| Antigravity | Open `system2` in Customizations / Plugins | Discovered automatically (refresh UI if needed) |

If a System2 command is missing, verify installation and reload the harness. If Pi reports a specialist setup problem, use `/system2-setup` to check or retry; it is not an installation step. For channel-specific update and removal commands, see [Installation and Updating](docs/installation.md).

## Principles

- **Deliberate before editing:** establish scope and important assumptions first.
- **Specs are contracts:** implementation follows approved requirements, design, and tasks.
- **Verification before claims:** report only checks that actually ran.
- **Small changes:** prefer focused diffs and existing abstractions.
- **Host authority:** respect the active harness's permissions and safety controls.
- **Honest completion:** state unresolved risks, failures, and unfinished work.

## License

See [LICENSE](LICENSE).
