# System2 — Deliberate Engineering Workflows

System2 is a **spec-driven, verification-first** workflow for software engineering with AI assistance. It is available for **Claude Code**, **Codex**, **Pi**, and **Antigravity**; all four support the same gates, roles, and project artifacts.

## What is System2?

System2 replaces ad-hoc prompting with a deliberate engineering sequence:

```text
Scope → Context → Requirements → Design → Tasks → Implementation → Verification → Ship
```

The name comes from Daniel Kahneman's dual-process theory: System 1 is fast and intuitive, while System 2 is slow and deliberate. This workflow emphasizes analysis, explicit decisions, verification, and risk awareness.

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
| `executor` | Implement approved tasks with small, reviewable changes |
| `test-engineer` | Run verification and improve tests |
| `security-sentinel` | Review security-sensitive changes and threat models |
| `eval-engineer` | Evaluate agentic or model-dependent behavior |
| `docs-release` | Update documentation, changelogs, and release notes |
| `code-reviewer` | Review correctness, scope, and maintainability; run simplification and `spec-audit` modes |
| `postmortem-scribe` | Produce incident postmortems |
| `mcp-toolsmith` | Design and review MCP tools |

The active harness controls which tools are available to these roles.

### Quality gates

Work progresses through explicit approval checkpoints:

- **Gate 0 — Scope:** confirm the goal, constraints, and definition of done
- **Gate 1 — Context:** approve `spec/context.md`
- **Gate 2 — Requirements:** approve `spec/requirements.md`
- **Gate 3 — Design:** approve `spec/design.md`
- **Gate 4 — Tasks:** approve `spec/tasks.md`
- **Gate 5 — Ship:** approve the final diff and risk checklist

You can ask to skip gates for lower-risk work. System2 otherwise pauses at each checkpoint.

### Project artifacts

Planning produces versioned Markdown files under `spec/`:

```text
spec/
├── context.md       # Problem, goals, constraints, and success criteria
├── requirements.md  # Testable requirements
├── design.md        # Architecture, interfaces, and failure modes
├── tasks.md         # Ordered implementation tasks
└── security.md      # Threat model when applicable
```

These files form the contract between planning, implementation, and verification.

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

Restart Codex, then invoke `$system2:system2` with your task. No separate System2 setup is required. The plugin includes the compiler for overlays and profiles. See [Codex installation](docs/installation/codex.md).

### Pi

Use Pi 1.6.0 or newer. Check with `pi --version` and see the [Pi installation guide](docs/installation/pi.md) if you need to upgrade.

```sh
pi install git:github.com/DeliberateCode/System2
```

Restart Pi or run `/reload`, then invoke `/system2 <your task>`. The package sets up its specialist automatically and includes the compiler for overlays and profiles.

### Antigravity

Copy `distributions/antigravity` into your global Antigravity plugins directory:

```sh
git clone https://github.com/DeliberateCode/System2.git
mkdir -p ~/.gemini/config/plugins
cp -R System2/distributions/antigravity ~/.gemini/config/plugins/system2
```

Invoke `/system2 <your task>` explicitly in your project conversation. The plugin extends Antigravity's base orchestrator with workflow skills, registers all 13 specialist roles as native subagents, and bundles the compiler for overlays and profiles. See [Antigravity installation](docs/installation/antigravity.md).

If you used the earlier branch previews, follow the migration steps for [Codex hooks](docs/installation/codex.md#migrating-from-the-hook-based-preview) or [Pi project files](docs/installation/pi.md#migrating-projects-initialized-with-the-pi-preview) before updating.

## Using System2

Invoke System2 explicitly with a concrete engineering request (for example `/system2:run ...` in Claude Code, `$system2:system2 ...` in Codex, or `/system2 ...` in Pi):

```text
/system2:run Build email-and-password authentication with account lockout and audit logging.
```

Ordinary conversations in the same repository remain outside System2 even when `spec/`, a composition lock, a saved profile, or prior workflow evidence exists. Doctor, profile, and compose commands inspect or configure System2 without starting an engineering workflow.

The orchestrator checks existing `spec/` artifacts when invoked, clarifies scope, and proposes the next gate. The parent reviews each specialist's output and asks for approval before advancing; the executor starts only after the task plan is approved (or you explicitly waive that gate).

When a workflow completes (after Gate 5 approval or completion of bounded work), is cancelled, or you explicitly exit it, System2 stops workflow-specific obligations and runtime intervention while preserving `spec/` artifacts, approvals, and verification evidence. Waiting at an approval gate (including Gate 5) is not completion. Ending a workflow does not erase instructions already present in chat history; start a fresh conversation when you want clean context separation.

To continue an existing System2 project, including when switching harnesses, use the same checkout. Explicitly invoke that harness's orchestrator and ask it to resume from the current specs, recorded approvals, and diff. If approval for the current version of an artifact can't be established, confirm it again. The post-execution log and regression ledger carry verification and corrective-work evidence across sessions.

You can also request a specialist role directly to perform a bounded assignment without starting the full System2 workflow:

```text
Use the spec-coordinator to draft the context for a caching feature.
Use the code-reviewer in spec-audit mode to audit spec/ before Gate 4.
Use the test-engineer to verify the current implementation.
Use the security-sentinel to review the authentication changes.
```

A typical feature flow is:

1. Clarify scope.
2. Draft and approve context.
3. Write and approve requirements.
4. Produce and approve the design.
5. Create and approve the task plan.
6. Implement tasks with focused changes.
7. Run tests and relevant quality checks.
8. Perform security, documentation, and final code review as needed.
9. Approve the final diff and risks.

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

Before Gate 4 approval in the full planning flow (or whenever you ask directly to audit a specification folder), System2 can run `code-reviewer` in read-only `spec-audit` mode across the planning chain (`spec/context.md`, `spec/requirements.md`, `spec/design.md`, `spec/tasks.md`, and referenced contracts), complemented by focused drafting checks in `requirements-engineer`, `design-architect`, and `task-planner`.

Specification auditing checks for witnessed logical, temporal, authority, observability, tool-contract, and cross-artifact contradictions without requiring an implementation diff. It produces evidence for human review—not formal verification, not gate approval, and not a replacement for post-execution verification or final code review.

See [Specification Auditing](docs/spec-audit.md).

## Engineering behavior

### Clear communication

System2 explains mechanisms, decisions, risks, and tradeoffs without narrating routine tool calls or exposing private reasoning. Structured requirements, evidence, approvals, and completion records remain precise.

See [Clear communication, rigorous execution](docs/communication.md).

### Verification loop

The executor follows a compact test-driven loop:

1. **Read and locate:** confirm the approved task and actual entry points.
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
