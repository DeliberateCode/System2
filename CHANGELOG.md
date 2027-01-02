# Changelog

All notable changes to System2 are documented in this file.

Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
Versioning follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.8.4] - 2027-01-02

### Added

- [Specialist routing](README.md#specialist-model-and-effort) in explicitly activated workflows. Specialists keep the lead model by default and request effort by role and assignment. Per-role user overrides take precedence. The lead's settings stay unchanged, and unsupported controls are reported rather than treated as applied.

## [1.8.3] - 2027-01-02

### Fixed

- Normal code review no longer requires defensive changes or tests for merely hypothetical failures. Reviewers can still block on a reachable failure path, a binding obligation, or a demonstrated need for correctness or safety without requiring a reproducer.

## [1.8.2] - 2027-01-01

### Fixed

- Pi: `/skill:deliberate-inquiry` now works when an RPC client appends a system prompt. The interviewer still receives no parent prompt or tools.
- Fixed missed assignment reviews when the lead waits for a series of short specialist handoffs. Lead reviews can send specialist summaries and delegation results to the selected provider and use more quota. Flags, specialist reviews and approval rules are unchanged.
- Relevant advice can wait for the lead to resume. `--monitor-timeout` limits the review call, not the lifetime of queued advice. New [review counters](docs/monitoring.md#review-counters) distinguish attempts, outcomes and delivery.

## [1.8.1] - 2026-12-31

### Fixed

- Native Windows monitoring for leads and specialists: discover Python 3.11+, restrict local pipes to the current user and stop review process trees with Windows jobs. Distinguish startup, communication, harness and review failures without displaying task data.

## [1.8.0] - 2026-12-31

### Added

- Optional first-party metacognitive monitoring on native System2 starts. Choose Claude Code, Pi, Codex or Antigravity independently with `--monitor`, and optionally set `--monitor-model`, `--interval` and `--monitor-timeout`. Reviews are advisory, never approvals. See [setup, data sharing and host limits](docs/monitoring.md). No overlay or separate launcher is required.

## [1.7.1] - 2026-12-31

### Added

- **Deliberate inquiry across all four harnesses**:
  - Added canonical `deliberate-inquiry` skill and dedicated non-pipeline `deliberate-interviewer` contract for testing premises, assumptions, and alternatives with a separate interviewer across rounds before committing, while keeping the 13 pipeline specialist roles and 22 overlay anchors unchanged.
  - **Pi**: Ported `system2_inquiry` (direct zero-tool `streamSimple` execution, memory-first with opt-in `persist: true`, same-branch continuity, verified on Pi `1.10.0`) into `@deliberatecode/system2` while keeping `/system2` compatible with Pi `1.6.0+` (returning a truthful version error below `1.10.0` without breaking load). Core registers `system2_inquiry` only if no other extension already provides it, so Pi still starts when `System2-Pi-Skills <= 0.1.0` is also installed; `system2_runtime_diagnostics` and `/system2-doctor` report which copy is in use. Update Core before moving to `System2-Pi-Skills` `0.2.0`, which retires its copy, to keep inquiry available throughout. Where POSIX file ownership checks are unavailable (Windows), disk-backed inquiry fails before the model is called and in-memory inquiry still works.
  - **Claude Code**: Added `/system2:deliberate-inquiry` and `system2:deliberate-interviewer` with host-enforced zero tools (`tools: [Read]` intersected with `disallowedTools: [Read, mcp__*]`, `permissionMode: dontAsk`, verified on Claude Code `2.1.358`) and same-interviewer continuation via `SendMessage` (noting that `--no-session-persistence` disables subagent transcript resumption).
  - **Antigravity**: Added `/deliberate-inquiry` and native plugin subagent `deliberate-interviewer` with host-enforced frontmatter (`subagent: true`, `mainAgent: false`, `inheritMcp: false`, `tools: [send_message]`, verified on Antigravity `1.6.4` to expose only `send_message` and `manage_task`), idle re-engagement via `send_message`, and cleanup via `manage_subagents`.
  - **Codex**: Added `$system2:deliberate-inquiry` using native `spawn_agent` (`fork_turns: "none"`) and `followup_task` / `send_input` + `wait_agent` continuity with an explicit **instructions-guided, advisory** boundary (honestly disclosing that Codex `0.179.0` cannot host-enforce tool removal on subagents or bundle agent TOMLs in plugins, and requiring fallback to disclosed grounded self-critique whenever host-locked tool isolation is needed).

### Changed

- **Proportionate ambiguity resolution**:
  - Added **Ambiguity resolution** to `## Shared Quality Policy` in `plugin/skills/run/SKILL.md` (and delegation handoff guidance), distinguishing outcome uncertainty from means uncertainty, resolving ordinary reversible engineering choices with the simplest reasonable interpretation, avoiding conversion of tentative assumptions into binding requirements or defensive verification obligations, and clarifying with the user only for material outcome, constraint, risk, or authority decisions.
  - Replaced `Assumptions-first protocol` in `plugin/agents/executor.md` with proportionate ambiguity resolution aligned with the Shared Quality Policy, and integrated optional `deliberate-inquiry` into orchestrator operating principles without adding a gate, minimum rounds, consensus requirement, or mandatory brief artifact.
- **Outcome-driven terminology**:
  - Replaced residual `"spec-driven"` descriptions across canonical skills, manifests, docs, compiler templates, and generated distributions with `"outcome-driven"`, leaving historical changelog entries unchanged.
- Regenerated all committed channel distributions (`distributions/antigravity/`, `distributions/codex/`, `distributions/pi/`), vendored Claude compiler bundle, provenance records, and compiler/CLI goldens for `1.7.1`.

## [1.7.0] - 2026-12-31

### Changed

- **Engineering decision rules**:
  - Strengthened **Requirement authority** in `## Shared Quality Policy` and specialist prompts so mandatory product behavior derives only from the requested outcome, binding existing obligations, or demonstrated necessity for correctness or safety. Agent assumptions, precautions, plausible failure modes, or coding-agent/development-environment restrictions do not independently establish product requirements or application-level restrictions; reversible implementation choices remain revisable.
  - Added **Withdrawal of unnecessary commitments** so agents may reconsider and remove unnecessary self-generated requirements, design choices, tasks, and verification obligations when doing so preserves the authorized outcome, explicit user decisions, binding contracts, permission boundaries, valid acceptance criteria, and adverse evidence.
  - Replaced automatic non-local escalation to corrective requirements engineering (`requirements-engineer` corrective mode and mandatory `spec/regression-ledger.md`) with **cause-based correction** routing failures to implementation, test, environment, design, or requirements according to their demonstrated cause while preserving bounded retry/corrective caps and escalation for genuine nonconvergence.
  - Updated `code-reviewer` (normal and `spec-audit` modes) to treat the original requested outcome and binding constraints as the primary reference, flagging material unnecessary behavior, infrastructure, abstractions, dependencies, verification machinery, or maintenance burden even when originating in an agent-generated specification.
- **Default implementation path and conditional planning**:
  - Removed universal planning prerequisites (`spec/context.md`, EARS `spec/requirements.md`, `spec/design.md`, `spec/interfaces.json`, `spec/module-boundaries.json`, `spec/tasks.md`, planning specialists, and preimplementation `spec-audit`) so authorized work can proceed directly from Gate 0 scope confirmation to `executor`, verification, independent final review, and Gate 5 ship approval.
  - Expanded `executor` discretion to own repository discovery, ordinary reversible design decisions, early working behavior on uncertain tasks, implementation, and verification from a complete delegation handoff without requiring `spec/tasks.md`, while preserving orchestrator/executor separation, runtime workflow-state bookkeeping, and mandatory independent final review.
  - Made intermediate planning gates (Gates 1–4) apply only when required by the user or a binding obligation; performing optional planning no longer automatically activates intermediate approval gates or the rest of the planning pipeline. Gate 0 and Gate 5 retain their existing authorization and waiver semantics, and formal planning artifacts and `spec-audit` remain supported when requested or warranted.
  - Made formal specification artifact template sections optional so irrelevant sections are omitted rather than filled with placeholder content unless an actual consumer requires them, and updated `plugin/schemas/anchor-map.json` section references accordingly while keeping all 13 roles and 22 overlay anchor names intact.
  - Updated compiler guidance projection (`_guidance.py`, `antigravity.py`, `pi.py`), maintenance-loop IR classification (`ir/build.py`), and regenerated all committed channel distributions (`distributions/antigravity/`, `distributions/codex/`, `distributions/pi/`), vendored Claude compiler bundle, release manifests, and compiler/CLI goldens for `1.7.0`.

## [1.6.3] - 2026-12-26

### Changed

- Requirements engineers give independent obligations separate IDs, group scenarios that test the same obligation and cite IDs instead of repeating requirements across sections. They favor invariants over exhaustive case lists and spell out material exceptions.

## [1.6.2] - 2026-12-26

### Changed

- Architects simplify the design before detailing contracts. Designs and tasks reference authoritative definitions instead of repeating them.
- Orchestrators challenge unnecessary scope and detail at each planning gate, consolidate corrections with artifact owners and reserve discretionary reviews for material questions. Required checks, independent reviews and approvals still apply.

## [1.6.1] - 2026-12-26

### Changed

- Split bulky reference policies out of the generated Antigravity orchestrator skill (`skills/system2/SKILL.md`) into progressive-disclosure files under `skills/system2/references/` (`human-communication.md`, `quality-and-spec-audit.md`, `post-execution.md`) so the `SKILL.md` body stays under Antigravity's 24,000-byte load cap without losing any canonical guidance.
- Bundled `assets/logo.svg` (referenced via `plugin.json` `logo`) and a plugin `README.md` in `distributions/antigravity/` so the Antigravity distribution passes `agy plugin validate --strict` with zero warnings and is ready for Antigravity Marketplace submission.
- Updated Antigravity installation docs to lead with the single-command `agy plugin install https://github.com/DeliberateCode/System2/tree/main/distributions/antigravity` workflow.

## [1.6.0] - 2026-12-26

### Added

- Antigravity compiler backend (`compiler/system2_compiler/backends/antigravity.py`) and generated native Antigravity plugin distribution (`distributions/antigravity/`). The plugin extends Antigravity's base orchestrator with opt-in skills (`/system2`, `/system2-doctor`, `/system2-compose`, `/system2-profile`), registers all 13 specialist roles as native plugin subagents (`agents/<role>.md` with least-privilege native tool mappings), and bundles the compiler for overlays, profiles, and `system2 quality`.
- Antigravity installation and usage documentation in `docs/installation/antigravity.md` and top-level docs.

### Changed

- Extended shared default overlay profiles (`~/.system2/default-profile.json`) to cover all four supported harnesses (`claude-code`, `codex`, `pi`, `antigravity`). Active default verification requires all four targets while `--set-default` and `--clear-default` recover cleanly from valid legacy three-target records.
- Updated shared overlay and documentation wording from "all three harnesses" to "all supported harnesses", and regenerated all committed channel distributions, vendored compiler bundle, and release manifests for `1.6.0`.

## [1.5.5] - 2026-12-25

### Changed

- Strengthened specialist guidance for controlled behavioral comparisons, durable structural defect prevention, and valid comparative performance evidence without adding routine evaluation, benchmarking, or review obligations.

## [1.5.4] - 2026-12-24

### Changed

- System2 now defaults to bounded plans when they support independent delivery and review. It expands only the parts that need more detail to address a specific decision, risk, or obligation. Planning budgets are guides, not targets or caps.
- Specialists stop research and design once the consequential questions are settled, group related scenarios, and split tasks by outcome rather than by file or test.
- Reviewers check for over-specification as well as omissions. Excess detail blocks approval only when it causes a concrete problem, such as expanding scope or creating substantial avoidable work.

## [1.5.3] - 2026-12-23

### Fixed

- On Windows, Pi, Claude Code, and Codex can now compose and load project-local overlays in a fresh project and remove the last overlay after review. System2 refuses removal before making any changes if it would require a new suppression marker or an unsafe file replacement. Support for changing defaults, profiles, and suppression markers is unchanged.

## [1.5.2] - 2026-12-23

### Changed

- System2 now scales planning, delegation, verification, and review to the requested deliverable, actual risk, and available evidence. Analyses, roadmaps, and specifications can conclude without implying implementation authority, while authorized implementation retains its approval boundaries and mandatory final review.
- Reviewers judge blockers against the current deliverable and distinguish defects that must be corrected now from downstream prerequisites that can be recorded for later work.

### Fixed

- Python quality discovery now preserves `unittest` suites declared in package initializers through `TestCase`, `IsolatedAsyncioTestCase`, or `load_tests` without importing repository code, while package-only initializers remain ignored. Unittest result parsing also prefers the runner's final stderr summary over misleading test output.
- Executors using bounded plans now consult `spec/tasks.md` and applicable existing design artifacts without requiring an omitted `spec/design.md`.

## [1.5.1] - 2026-12-21

### Changed

- System2 now routes corrections to the specialist responsible for the earliest affected part of the specification, whether drafted or approved.
- Valid approvals stand, and independent authorized work continues while affected work pauses. A correction alone does not approve changes or authorize execution.

## [1.5.0] - 2026-12-20

### Added

- [Default overlay profiles](docs/overlays.md#choose-a-shared-default) shared across Claude Code, Codex, and Pi. Use the compose command with `--set-default NAME` to review and select a saved profile once. New workflows can then use its guidance without writing a project composition. This is opt-in and requires no migration.
- Add `--default` to your harness’s profile command to inspect the configured choice, or to its doctor command to see what a new workflow would use and why. Explicit project compositions take precedence. Skip the default for one run with `--no-default` or for a project with `--opt-out-default`.
- System2 verifies the approved overlay content before use. Changed guidance requires a fresh review. Use `--clear-default` to stop inheriting a profile without deleting it.

### Changed

- Switch or clear the default before editing or deleting the selected profile.
- When a default is configured, removing the last explicit overlay now keeps that harness on base System2 in the project. Use the compose command with `--enable-default here` to remove that opt-out.

## [1.4.2] - 2026-12-17

### Changed

- Projected `## Shared Quality Policy` into generated Codex and Pi specialist skills via `render_role_guidance()` in `compiler/system2_compiler/backends/_guidance.py`, added an explicit handoff reminder to `## Delegation contract` in `plugin/skills/run/SKILL.md`, retained concise standalone and gate/workflow boundaries across specialist prompts without duplicating role-contract rules, and kept local truthful-verification-state fallbacks only in the native Claude Code specialists that execute checks or scanners (`executor`, `test-engineer`, `eval-engineer`, `security-sentinel`).
- Clarified executor escalation and scope discretion in `plugin/agents/executor.md` (distinguishing implementation means from approved outcomes, interfaces, permissions, and required verification routed to the parent) and renamed `## TDD Verification Loop` to `## Implementation and Verification Loop`.
- Preserved the boundary-artifact obligation in `plugin/agents/design-architect.md` (`spec/interfaces.json` and `spec/module-boundaries.json` must exist, remain accurate, and match the approved design, while allowing existing accurate files to remain untouched when unchanged) and replaced its stale schema section reference.
- Made numerical `change_budget` fields (`max_files`, `max_new_symbols`) optional and grounded in `plugin/agents/task-planner.md` while keeping `interface_policy` required and aligning orchestrator budget logging in `compiler/system2_compiler/backends/_guidance.py`.
- Made `plugin/agents/mcp-toolsmith.md` outputs and guardrails proportional to actual tool-contract changes and concrete failure modes, updated `plugin/agents/postmortem-scribe.md` to cap action items at up to 5 supported items and preserve root-cause uncertainty with incident-appropriate remedies, and removed the fixed 1–5 corrective requirement default in `plugin/agents/requirements-engineer.md`.
- Separated write-lease vs. budget setup failures in `plugin/skills/run/SKILL.md` so failing to write a required `.task-lease.regex` blocks only the affected task while failing to write advisory `.task-budget.json` is logged without halting authorized work.
- Clarified blocking `PreToolUse` enforcement vs. informational/advisory `PostToolUse` and `SubagentStop` hooks in `compiler/system2_compiler/backends/capabilities/claude_code.json`, `compiler/system2_compiler/ir/capabilities.py`, and `plugin/skills/run/SKILL.md` so configured hooks are never treated as passing acceptance evidence.
- Fixed operand routing and CLI-contract alignment in `plugin/skills/compose/SKILL.md` (inspecting all operations/flags before positional paths, preserving conflicting operations and extra flags for `composer.py`, rejecting `--from-lock` combined with explicit overlay paths, forwarding explicit `--dry-run` on profile mutations rather than discarding it and executing a mutation, matching the active-profile text signal, and preserving preview/warning approval semantics) and added truthful error/unrun reporting guidance to `plugin/skills/doctor/SKILL.md`.
- Fixed the fragmented `spec/post-execution-log.md` substitution in `compiler/system2_compiler/backends/_guidance.py`, replaced stale `attempt_completion` references with neutral completion-response wording, clarified `CLAUDE.md`/`AGENTS.md` ownership in `plugin/agents/docs-release.md`, and broadened authoritative command sources across verification/release specialists.
- Regenerated committed Codex/Pi distributions, vendored Claude compiler bundle, release manifests, compiler goldens, and CLI contract snapshots for `1.4.2`.

**Verification limits:** Deterministic checks (`regen_all.py --check`, `_freshness.py`, `check_no_old_repo_refs.py`, `evals/run_evals.py` 60/60, top-level `evals` unit suite 253/253, compiler golden driver 6/6, and compiler unit/integration suite 360 tests on Python 3.12 with 3 local optional-toolchain skips for `cmake/ctest`, `gradle`/Java, and `mvn`/Java) passed. Live model execution, CI `channel-smoke`, and `gitleaks` were not run locally.

## [1.4.1] - 2026-12-12

### Added

- Persistent Pi workflow status indicator via `ctx.ui.setStatus("system2", ...)` showing the active objective, runtime state (`awaiting approval`, `executing`, `waiting for input`, `paused`, `ready for Gate 5`, `stalled`), and task progress, synchronized across activation, waiting, resumption, completion, exit, reload, compaction, and `/tree` branch navigation.
- Lead-only `system2_request_user_input` tool in the Pi adapter (`compiler/tools/templates/pi_subagents/index.ts`, `workflow.ts`) supporting selectable choices (`ctx.ui.select` with an `"Other (provide a different answer)..."` free-text path by default), factual free-text input (`ctx.ui.input`), and external human-action requests. Blocking dialogs are deferred while independent authorized runnable work remains unless `immediateConsultation: true` is set; UI answers persist directly on the active branch as `recorded_decision` provenance (`system2-decision:<id>`) without fabricating user chat messages, leaving the lead to apply the actual scoped disposition via `system2_workflow_state` (continuing automatically once a valid answer resolves the dependency rather than treating refusals or deferrals as approval); cancellation/Escape/timeout grants no approval, preserves the unanswered request across compaction/reload, and blocks immediate re-prompt loops; non-interactive modes (`print`, `json`, or hosts without dialog UI) return a clear, answerable textual fallback without hanging or implying a dialog was shown and keep affected tasks and their dependents blocked while unanswered.
- Rust, Java (Maven/Gradle), and C++ (CMake/Clang) language adapters for shared quality checks (#20).

### Changed

- Hardened Pi workflow stopping-state consistency checks in `applyWorkflowPatch` and `evaluateContinuationBoundary` so model-written status labels (`awaiting_decision`, `awaiting_approval`, `ready_for_gate5`, `completed`, `paused`, `inactive`, or `active: false`) cannot hide known unfinished authorized runnable work or unverified tasks, while genuine user pauses, explicit exits, cancellations, `stopAfterTasks` boundaries, scope reductions, provider errors/length stops, and legitimate pre-authorization gates still settle promptly.
- Added bounded bookkeeping-repair continuation (`missing_task_bookkeeping` / `missing_workflow_bookkeeping`) when an active implementation workflow lacks recorded task state, avoiding false `ready_for_gate5` settlement or redundant approval prompts.
- Clarified inactive workflow queries in `system2_workflow_state` (`action: "get"`) and `system2_runtime_diagnostics` (`/system2-doctor`) so they state explicitly that specialist tools are available while workflow continuation remains inactive until `/system2 <task>` is invoked, without producing repeated warnings during unrelated conversations.
- Updated canonical workflow and communication guidance in `plugin/skills/run/SKILL.md` (distinguishing bare activation from work authorization, reusing valid existing approvals, and clarifying human-facing waiting/progress/stall communication) and Pi-specific tool/UI guidance in `compiler/system2_compiler/backends/pi.py` and `docs/installation/pi.md` while keeping Claude Code and Codex guidance free of Pi-only tools.
- Extended `compiler/evals/pi_workflow_unit.mjs` (25 scenarios), `compiler/evals/pi_continuation_sdk_smoke.mjs`, and `compiler/evals/test_pi_continuation_guard.py`, aligned `compiler/evals/pi_live_continuation_eval.mjs` with real `/system2 <task>` prompt expansion, and regenerated all committed distributions, compiler bundle, release manifests, goldens, and CLI contract snapshots for `1.4.1`.

**Verification limits:** Deterministic runtime and compiler checks (`pi_workflow_unit.mjs`, `channel_upgrade_smoke.sh` against Pi 1.8.0 SDK, `evals/run_evals.py` 60/60, compiler unit/integration suite 360 tests with 3 optional-toolchain skips, compiler golden driver, `regen_all.py --check`, and `check_no_old_repo_refs.py`) passed. Live Pi 1.10.0 (`openai-codex/gpt-5.6-sol`) single-trial smoke checks verified real `/system2` activation, continuation/stop-boundary handling (`pi_live_continuation_eval.mjs --trials 1`), `setStatus` transitions, and one `system2_request_user_input` RPC `extension_ui_request`/`extension_ui_response` round trip; interactive TUI keyboard rendering and RPC clients that do not implement Pi's extension UI round trip were not exercised directly.

## [1.4.0] - 2026-12-12

### Added

- Explicit Claude Code workflow entry point `/system2:run <task>` backed by `plugin/skills/run/SKILL.md` (`disable-model-invocation: true`) as the single canonical workflow body consumed by the compiler and all generated distributions.
- Explicit Codex opt-in skill policies (`agents/openai.yaml` with `policy.allow_implicit_invocation: false`) across the Codex orchestrator, utility skills (`system2-doctor`, `system2-compose`, `system2-profile`), and all 13 role skills.
- Explicit workflow exit directives (`exit system2` / `leave system2` / `end system2 workflow`) and read-only legacy `CLAUDE.md` detection advisories in `doctor`.

### Changed

- Made System2 strictly opt-in across Claude Code, Codex, and Pi so ordinary sessions remain outside System2 and consumer `CLAUDE.md` and `AGENTS.md` files are never created or modified by installation, composition, dry-run preview, refresh (`--from-lock`), profile activation, repository governance, or overlay removal.
- Moved Claude Code's composed orchestrator output from `CLAUDE.md` to passive System2-owned storage at `.system2/claude-code/orchestrator.md`; `/system2:run` checks `spec/overlay-manifest.lock` via read-only `doctor` to load the validated composition or fall back to the base workflow when uncomposed, and removing the final overlay deletes only System2-owned composition artifacts.
- Replaced root `CLAUDE.md` with contributor guidance (removing the duplicate orchestration persona and the compiler's fallback to root `CLAUDE.md`), and updated bootstrap timing from every new session to explicit workflow invocation.
- Revised `plugin/agents/repo-governor.md` and `plugin/allowlists/repo-governor.regex` (`^spec/INDEX\.md$`) to discover existing project instructions and report findings without creating or synchronizing `CLAUDE.md`, `AGENTS.md`, `.claude/settings.json`, or `.claude/rules/`.
- Scoped built-in specialists, overlay-deployed Claude auxiliary agents, and generated Codex/Pi roles to active System2 workflows or explicit specialist requests (with direct requests performing only their bounded assignment).
- Tightened the Pi runtime adapter (`compiler/tools/templates/pi_subagents/index.ts` and `workflow.ts`) to activate only via raw `/system2` user commands (not heading text in ordinary prompts), reject `system2_workflow_state` updates on inactive or completed branches, restrict subagent result rewriting to `system2-specialist`, suppress compaction reminders and continuation checks after completion/cancellation/explicit exit while preserving approval waits (including Gate 5), and require explicit resume directives rather than incidental words like `"continue"` or `"resume"`.
- Updated installation, overlay, and manual migration documentation (`README.md`, `docs/installation*.md`, `docs/overlays*.md`) explaining how to manually review and remove legacy System2 content from consumer instruction files and recommending a fresh conversation for clean context separation after ending a workflow.
- Rebaselined compiler goldens and CLI contract snapshots for `.system2/claude-code/orchestrator.md`, extended lifecycle preservation coverage in `compiler/evals/test_workspace_overlays.py`, and regenerated committed distributions, compiler bundle, and release manifests for `1.4.0`.

### Removed

- Retired `/system2:init` file writing and `--force` overwrite behavior (`plugin/skills/init/SKILL.md` is retained only as a small read-only redirect to `/system2:run`).
- Closed legacy `CLAUDE.md`-writing routes in `plugin/scripts/composer.py` (removed the `SYSTEM2_USE_BUNDLE=0` bypass and moved the unmodified historical oracle `composer.py.preflip` out of `plugin/scripts/` into `compiler/evals/historical_oracle/`).

**Verification limits:** Deterministic checks (core evals, plugin unit tests, compiler unit/integration tests, quality policy and consumer checks, compiler golden driver, Pi workflow unit suite, `regen_all.py --check`, and `check_no_old_repo_refs.py`) passed on Python 3.13 and Node 24. Live native host smoke checks (`claude`, `codex`, `pi`), CI `channel-smoke` (`@earendil-works/pi-coding-agent@1.6.0`), and `gitleaks` were not run inside the offline sandbox.

## [1.3.3] - 2026-12-12

### Changed

- Refined `## Human communication policy` in `plugin/skills/init/SKILL.md` and `CLAUDE.md` (projected into Codex and Pi orchestrators and role skills) to consolidate overlapping bullets into concrete guidance on answering early, matching depth to the request, explaining mechanisms through actors/actions/conditions/consequences, connecting recommendations and findings to what they solve or risk, avoiding compressed jargon and mechanical status language, reframing on clarification, preserving precision and uncertainty, and synthesizing specialist reports rather than reproducing report fields or checklists.
- Added three clearly labeled, scenario-scoped conversational examples under a subordinate `### Illustrative examples` heading inside `## Human communication policy` so all supported channels project them without adding workflow requirements or overlapping `evals/communication/cases.json`.
- Tightened normal-review reporting in `plugin/agents/code-reviewer.md` (`Output:`, `Surface-area delta:`, `Future-change probe:`) to require supporting evidence and an explanation of why material findings matter, permit clean bounded reviews to conclude briefly, include surface-area counts when they aid scope/complexity/maintainability judgment, and discuss future adaptability when a concrete aspect of the change warrants it, while preserving overlay anchors and simplification/`spec-audit` mode boundaries.
- Clarified `plugin/agents/spec-coordinator.md` so one necessary question is sufficient for ambiguity that materially affects scope, behavior, constraints, or commitments, consequential ambiguity is never resolved silently, and explicit reasonable assumptions remain permitted for immaterial choices.
- Clarified `compiler/system2_compiler/backends/_guidance.py` so routine scope and budget comparisons (observed file counts, new symbols, interface changes, and verification limits) are recorded in `spec/post-execution-log.md`, material deviations and limits are explained to the user when they affect decisions, and routine counts appear in conversation when requested or helpful.
- Added a delivery check for `### Illustrative examples` in `compiler/evals/test_human_communication.py` and regenerated committed distributions, compiler bundle, release manifests, CLI contract snapshots, and goldens.

**Verification limits:** Deterministic checks (core evals, compiler unit/integration tests on Python 3.12, compiler and oracle golden drivers, and `regen_all.py --check`) passed. No live-model writing comparison was run; passing delivery and contract tests confirm guidance reaches each channel, not measured prose-quality improvement.

## [1.3.2] - 2026-12-11

### Changed

- Added **Minimum sufficient change** to `## Shared Quality Policy` in `plugin/skills/init/SKILL.md` and `CLAUDE.md` (projected into Codex and Pi orchestrators) so additional code, abstractions, dependencies, validation, tests, documentation, and workflow steps must serve the requested behavior, an applicable existing contract, or a concrete relevant failure mode, while preserving binding required checks, truthful verification states, freshness, and useful helpers/boundaries.
- Updated parent post-execution trigger, simplification, and blocker rules in `plugin/skills/init/SKILL.md`, `CLAUDE.md`, and `compiler/system2_compiler/ir/build.py` so keyword/path matches act as relevance cues rather than automatic triggers, specialist invocations do not mandate new artifacts, simplification is proportional to hand-authored complexity and advisory by default, valid current evidence can be reused under freshness rules, and post-fix verification revisits only affected checks.
- Removed fixed quotas and default artifact/scaffolding mandates across `spec-coordinator`, `requirements-engineer`, `design-architect`, `executor`, `test-engineer`, `eval-engineer`, `security-sentinel`, and `code-reviewer` (including the 3–7 question quota, mandatory two design alternatives / numeric simplicity budgets / rejected abstractions, automatic full-suite runs and per-symbol defenses, unsafe test-only removal passes, mandatory `spec/evals.md` / `evals/` creation and test/case quotas, minimum-5 abuse cases, surface-count inventories, and invented future requirements) while preserving overlay anchors, required artifact headings, boundary schemas, `spec-audit` mode, and existing safeguards.
- Synchronized affected contract assertions in `compiler/evals/test_role_contracts.py` and regenerated committed distributions, compiler bundle, release manifests, and goldens.

**Verification limits:** Deterministic checks (core evals, compiler unit/integration tests, compiler and oracle golden drivers, `regen_all.py --check`, and `check_no_old_repo_refs.py`) passed on Python 3.12. Live model execution of the updated prompts, CI `channel-smoke` (npm install), and `gitleaks` were not run offline.

## [1.3.1] - 2026-12-11

### Added

- Explicit read-only `spec-audit` mode in `plugin/agents/code-reviewer.md`, with the 25-class audit taxonomy (`A01`–`A12`, `B01`–`B09`, `C01`–`C04`), sequential procedure (`Inventory -> Pass A -> Pass B -> Pass C -> Reconcile`), source-grounded evidence discipline, status semantics (`success`/`blockers`/`failure`), and a compact reporting contract.
- Canonical `## Specification Audit` workflow guidance in `plugin/skills/init/SKILL.md` and `CLAUDE.md` (projected into Codex and Pi orchestrators via `compiler/system2_compiler/backends/_guidance.py` with harness-adapted role references) covering pre-Gate-4 auditing, direct bounded folder audits, stage maturity, owner-based correction routing, approval/freshness boundaries, and 3-cycle repair escalation.
- Focused consistency checks during drafting and revision in `requirements-engineer`, `design-architect`, and `task-planner` without altering required artifact headings or write allowlists.
- Focused integration tests (`compiler/evals/test_spec_audit.py`), Gate 4 specialist-progress coverage in `compiler/evals/pi_workflow_unit.mjs`, user documentation (`docs/spec-audit.md` and `README.md`), and a 19-case semantic evaluation corpus (`evals/audit/cases.json` + `evals/audit/README.md`) separating model-visible `inputs` from hidden `expected` judgments.

### Changed

- Clarified explicit operating-mode boundaries (`Normal review`, `Simplification mode`, `spec-audit`) in `code-reviewer` while keeping its read-only toolset (`Read`, `Grep`, `Glob`, `Bash`) and existing overlay anchors (`Review checklist:`, `Surface-area delta:`, `Simplification mode:`) intact.
- Updated `compiler/system2_compiler/backends/pi.py` workflow-state guidance to note that preimplementation `spec-audit` results are planning evidence only and never substitute for Gate 4 approval, task verification, or post-execution final review.

**Verification limits:** Deterministic checks (core evals, root evals, compiler tests, golden drivers, `regen_all.py --check`, `check_no_old_repo_refs.py`, and Pi workflow unit tests) verify packaging, prompt delivery, overlay anchor compatibility, Pi runtime boundaries, and corpus input validity. Live model semantic evaluation of `evals/audit/cases.json` remains `not_run`.

## [1.3.0] - 2026-12-09

### Added

- Shared cross-language quality policy contract (`.system2/quality.json` + JSON schema at `compiler/system2_compiler/quality/schemas/quality-policy.schema.json`) that references authoritative native repository configs without duplicating thresholds or rule lists.
- Stdlib-only, Python `>=3.8`-compatible `system2 quality` CLI (`discover`, `check`, `fix`, `baseline`, `verify-freshness`) packaged into `system2-compiler`, the Claude Code plugin (`plugin/scripts/quality.py` + vendored `_system2_compiler`), and the Codex and Pi distributions (`distributions/{codex,pi}/compiler/run.py quality`).
- Extensible `LanguageAdapter` registry with working **Python** (`ruff`, `black`, `mypy`, `pyright`, `pytest`, `unittest`, `coverage.py`, `mutmut`) and **TypeScript** (`package.json` scripts, monorepo `workspaces`, lockfile package-manager preservation, project-context `tsc --noEmit -p tsconfig.json`, `eslint`, `biome`, `prettier`, `node --test`, `StrykerJS`) adapters.
- Explicit check-only vs sequential `fix` execution (non-format fixers ordered before formatters per `write_conflict_group`, capturing modified files and re-running check-only verification), tiered scopes (`fast`, `task`, `deep`), and independent optional profile disabling (`--disable-profile` / `disabled_profiles`).
- Thin `ast-grep` integration (`structural:ast-grep`) and packaged cross-language advisory rule pack (`S2Q001` empty error handlers, `S2Q002` vacuous literal assertions, `S2Q003` thin forwarding helpers across Python and TypeScript) plus thin report normalizers for `StrykerJS` and `mutmut` and a temp-file `coverage.py` helper preserving statement vs branch metrics.
- Strict 6-state check normalization (`passed`, `failed`, `errored`, `not_run`, `unavailable`, `not_applicable`), working-tree-aware evidence freshness (`git_head`, `git_dirty`, `tracked_diff_sha256`, `untracked_files_sha256`, `watched_files_sha256`, `policy_sha256`), identity-aware multiset baseline comparison (detecting same-count finding swaps while keeping pre-existing failed checks visibly `failed`), and explicit waivers.
- Representative Python and TypeScript consuming fixtures (`compiler/evals/fixtures/quality_consumers/`), behavioral and packaging test suites (`compiler/evals/test_quality_core.py`, `compiler/evals/test_quality_consumers.py`), quality-workflow lifecycle scenarios in `compiler/evals/pi_workflow_unit.mjs`, documentation (`docs/quality.md`), and CI coverage in `.github/workflows/ci.yml`.

### Changed

- Added a canonical **Shared Quality Policy** section to `CLAUDE.md` and `plugin/skills/init/SKILL.md` (projected into Codex and Pi orchestrators) and integrated role-specific quality responsibilities into `repo-governor`, `executor`, `test-engineer`, `code-reviewer`, `task-planner`, `design-architect`, and `eval-engineer` without adding new roles or relaxing existing allowlists.
- Updated Claude Code's `plugin/hooks/type-checker.py` PostToolUse hook to resolve the nearest `tsconfig.json` and local `node_modules/.bin/tsc` (`tsc --noEmit -p <tsconfig.json>`) instead of passing isolated `.ts` filenames.

### Fixed

- Tightened Pi workflow task-graph dependency evaluation (`compiler/tools/templates/pi_subagents/workflow.ts`) so a `done` prerequisite with `verificationStatus` `"pending"` or `"failed"` does not unlock downstream dependent tasks until verification passes.

**Verification limits:** Core evals (`60/60`), root evals (`257/257`), compiler unit/integration tests (`337/337` on Python 3.12, plus `22/22` quality tests on Python 3.9.6), golden drivers, and artifact freshness guards passed. Live tool execution was exercised with `ruff 0.15.21`, `tsc 5.9.3`, `node v24.11.1 --test`, and `unittest` against the Python and TypeScript fixtures (including packaged Claude, Codex, and Pi runners outside the source checkout). Optional external binaries not installed offline in this environment (`mypy`, `pyright`, `eslint`, `biome`, `prettier`, `coverage.py` CLI, `ast-grep`, `mutmut`, `stryker`) were validated via discovery, parser, and `unavailable`/`not_applicable` tests; live LLM agent runs (`pi_live_continuation_eval.mjs`) were not executed offline.

## [1.2.2] - 2026-12-09

### Fixed

- Added an explicit parent **Authorized Execution Loop** between Gate 4 authorization and Gate 5 ship approval across Claude Code, Codex, and Pi so completed child tasks, batches, and review cycles act as internal checkpoints rather than stop boundaries.
- Removed the redundant per-batch approval pause (`Wait for user approval or override`) before routine post-execution verification and triggered reviews; routine tests, reviews, and bounded in-scope fixes now proceed under the existing implementation mandate while keeping human authority decisions distinct.
- Separated user authorization (grounded in actual user messages or recorded decisions) from lead scheduling/batching and bounded child assignments, and distinguished routine task-status/evidence updates from substantive plan changes so progress updates do not invalidate approval of unchanged scope.
- Scoped blockers strictly to the affected task and its dependencies so independent authorized runnable tasks continue, and required recovering missing specialist evidence from specialists or repository artifacts before asking the user.
- Added Pi subagent result validation in System2's adapter (without mutating the vendored Pi v1.6.0 upstream example) so truncated (`stopReason="length"`), empty, failed, or aborted specialist outputs are marked incomplete (`isError: true`) even when the child process exits `0`.

### Added

- Lead-only, bounded Pi continuation guard on `agent_before_settle` with branch-scoped workflow state (`system2_workflow_state`), structural authorization provenance recording (verifying `user_message` entry IDs on the active branch and guarding scope narrowing/widening and stall resets), finite no-progress/intervention stall caps, `message_end` terminal `stopReason` tracking, handler deduplication, cancellation handling, and compaction/reload/`/tree` lifecycle persistence.
- Read-only Pi runtime diagnostics (`system2_runtime_diagnostics`, surfaced via `/system2-doctor` and `/system2-setup`) exposing installed System2 source/version/revision, active `subagent` implementation, workflow/continuation guard status, legacy or shadowing `.pi/` files, and last settlement telemetry (`stopReason`, `rawStopReason`, `endTurn`, tool call count, and OpenAI Responses text phases).
- Deterministic behavioral unit tests (`compiler/evals/pi_workflow_unit.mjs`, `compiler/evals/test_pi_continuation_guard.py`), real Pi SDK integration tests (`compiler/evals/pi_continuation_sdk_smoke.mjs`, wired into `channel_upgrade_smoke.sh`), and an opt-in live Pi/GPT evaluation script (`compiler/evals/pi_live_continuation_eval.mjs`).

**Verification limits:** Core evals, compiler unit/golden tests, freshness guards, and real Pi SDK lifecycle integration tests passed on Pi `1.6.1` and `1.8.0`. Live Pi/GPT testing on `openai-codex` / `gpt-5.6-sol` covered 2 short open-task trials and 1 stop-boundary control at `thinkingLevel: "low"`; upstream Pi still does not treat provider `endTurn=false` as a generic continuation trigger outside active System2 workflows.

## [1.2.1] - 2026-12-06

### Changed

- Use the repository-root `VERSION` as the sole editable release version for Claude Code, Pi, and Codex. Installed compose and doctor commands read the version from packaged base metadata without needing a source checkout. Install and update routes, commands, and lock schemas are unchanged.

### Fixed

- The standalone write-path checker keeps `CLAUDE.md` and `AGENTS.md` out of docs-release scope and the generated `system2.pi.lock.json` and `system2.codex.lock.json` files out of executor scope at any depth. It denies a write path if a protected filename or directory rule applies to the submitted, normalized, or resolved form, even with a task lease. For path forms inside the workspace, protected-directory rules apply below the workspace root, not to directories enclosing it.

**Verification limits:** Standalone policy checks passed in CI on macOS and Ubuntu. Claude Code hook wiring and input/output handling are unchanged, and deployed hook integration was not verified. Pi and Codex role guidance is advisory only; host permissions are unchanged.

## [1.2.0] - 2026-12-01

### Changed

- Consolidated the compiler subtree into this repository under `compiler/`.
- Moved the plugin version from 1.1.1 to 1.2.0.
- Updated copyright notices to Deliberate Code.
- Added Codex plugin support with an orchestrator, workflow doctor, and 13 role skills delegated through native Codex subagent threads. Retired the preview hook installer.
- Added a Pi package with `/system2`, `/system2-doctor`, and 13 role skills. The package provisions its specialist on first launch and reuses a configured subagent extension or loads Pi's official example.
- Added a shared human communication policy for natural explanations without weakening structured evidence, verification, approvals, or permission boundaries. Claude retains it in project instructions; Codex and Pi include it in their orchestrator guidance and role skills.
- Replaced mandatory visible thinking blocks and conversational status templates with decision-relevant explanations and auditable decision summaries. Added communication scenarios, manual-review guidance, and prompt-assembly/runtime regression coverage.
- Kept workflow decisions and approvals in the parent session across all channels. Codex and Pi delegate specialist work without a custom System2 enforcement runtime.
- Added Codex and Pi compose and profile commands using the compiler included in the normal install: preview and approve project overlays, activate shared profiles, and load the applied guidance from the normal workflow command.
- Reframed the main documentation around one shared workflow with Claude Code, Codex, and Pi presented as equally viable harnesses; harness-specific mechanics now live in parallel installation guides.

## [1.1.1] - 2026-06-26

### Changed

- **Vendored compiler bundle restructured to the `system2_compiler/` namespace.** The product modules in `plugin/scripts/_system2_compiler/` now live under a nested `system2_compiler/` package (previously top-level `ir/`, `backends/`, `cli.py`, `plugin_adapter.py`), tracking the upstream compiler's pre-publish namespace refactor. The `composer.py` shim's bundle entry was updated to `from system2_compiler import plugin_adapter`. **Composer output is byte-identical** — proven by the bundle-equivalence gate and the plugin's own 55-test suite, which pass against both the bundle and the frozen `composer.py.preflip` baseline. The one-commit backout (`cp composer.py.preflip composer.py && rm -rf _system2_compiler/`) is unchanged.

### Fixed

- **Bundle regeneration can no longer silently drop the tamper check.** `_freshness.py` (the plugin-side bundle integrity check surfaced via `system2:doctor`) is now a re-emitted bundle *companion* with a canonical source in the compiler, so regenerating the vendored bundle always restores it instead of leaving it behind.

## [1.1.0] - 2026-06-20

### Added

- **Overlay Profiles**: named, reusable, user-level sets of overlays. A domain-specific set of overlays can now be activated by name instead of by remembering and retyping overlay paths. Profiles are stored at `~/.system2/profiles.json` (user-level, shared across projects) and are independent of the per-project `.system2/overlays.json`.
- `/system2:compose --profile <name>` activates a profile, composing its overlay set through the existing composition engine. Includes the standard dry-run preview then approval flow, and produces artifacts byte-identical to composing those overlay paths directly.
- `/system2:compose --save-profile <name>` captures a project's currently composed overlay set as a profile, with no paths typed.
- `/system2:compose create <name> <pathA> <pathB> …` defines a profile explicitly from overlay paths.
- `/system2:compose edit <name> --add <path> --remove <OverlayName>` incrementally adds or removes overlays; flags are repeatable and combinable in a single call.
- `/system2:compose delete <name>` removes a profile.
- `/system2:profile list` (and `/system2:profile list --profile <name>`) read-only inspection namespace for listing and examining profiles. It is strictly read-only and never mutates a profile or composes a project.
- Hard-fail-on-stale activation: activating a profile whose overlay path is missing or invalid refuses the entire activation, names the offending path, and writes nothing.
- When a mutation targets the profile currently active in a project, the compose skill prompts whether to recompose now; recomposition is never automatic.
- New `profiles.py` module (stdlib-only) implementing the profile store, path resolution, read-only CLI, and importable mutation API; new read-only `profile` `SKILL.md`; new profile flags in `composer.py` (`--profile`, `--save-profile`, `--profile-op`, `--profile-name`, `--profile-paths`, `--profile-add`, `--profile-remove`, `--force`); and additive profile sections in the compose `SKILL.md`. Existing compose, `--from-lock`, `--uninstall`, and `.system2/overlays.json` behavior is unchanged.
- New unit suite `evals/test_profiles.py` and integration suite `evals/test_profile_activation.py` covering profile storage, resolution, mutation, activation byte-identity, hard-fail-on-stale, and read-only/independence guarantees.

## [1.0.2] - 2026-06-12

### Added

- `/system2:compose --uninstall <name>` for removing a single named overlay from a composed project. Recomposes with remaining overlays (multi-overlay case) or reverts to base System2 (last-overlay case). Includes dry-run preview, atomic rollback on failure, and stale artifact cleanup.
- Four new internal functions in `composer.py`: `_read_base_template`, `_compute_stale_artifacts`, `_uninstall_last_overlay`, `_uninstall`.
- Uninstall argument handling and UX flow section in compose `SKILL.md`.
- 38 tests in `evals/test_uninstall.py` covering argument validation, multi-overlay uninstall, last-overlay uninstall, rollback, security (path traversal rejection), and output format compliance.

## [1.0.1] - 2026-06-07

### Changed

- `executor`: added explicit prohibition against embedding spec artifact IDs (REQ-xxx, TASK-xxx, DES-xxx) in production code comments or docstrings. Traceability belongs in spec/ artifacts and git history, not in code annotations that go stale on first refactor.
- `code-reviewer`: minimality checklist now flags spec artifact IDs leaking into code comments. Simplification mode's "removable comments" category expanded to include spec ID annotations.

## [1.0.0] - 2026-06-05

### Added

- `/system2:compose` skill for opt-in overlay composition. The command validates overlay manifests, previews applied/deferred contributions, detects structural conflicts and semantic tensions, asks for approval, and writes composed project-local artifacts.
- `/system2:compose --from-lock` mode for recomposing using overlay source paths recorded in `spec/overlay-manifest.lock`, enabling graceful updates after plugin or overlay changes without requiring users to remember overlay paths.
- `/system2:doctor` skill for read-only drift and status checking of composed projects. Reports whether base plugin and overlay compositions are current, stale, or broken relative to the lock file. Detects version drift, manifest changes, source content changes, local copy mutations, and missing files.
- Overlay manifest schema at `plugin/schemas/overlay.schema.json` and anchor map at `plugin/schemas/anchor-map.json`.
- Overlay composition engine at `plugin/scripts/composer.py` with stdlib-only manifest validation, deterministic additive ordering, conflict detection, prompt-injection warnings, content copying, lock generation, and atomic write/rollback behavior.
- Shared hook security helper at `plugin/scripts/hook_security.py`, reused by evals and overlay hook validation.
- Overlay eval coverage for schema presence, anchor-map integrity, dry-run composition, composed `CLAUDE.md` preservation, skipped unknown anchors, conflict detection, deterministic ordering, semantic tensions, hook security, rollback cleanup, and drift checking.
- Test overlay fixtures and unit tests for lock generation, content copying, output writing, idempotency, CLI behavior, and doctor drift detection.

### Changed

- Plugin version is now `1.0.0`.
- Installed command surface now includes `/system2:compose`, `/system2:doctor`, and `/system2:compose --from-lock` in addition to `/system2:init`.
- Base System2 behavior remains unchanged unless `/system2:compose` is explicitly invoked. `/system2:init` remains base-only and the 13 pipeline agents, hooks, allowlists, and orchestrator template are preserved.

## [0.4.1] - 2026-04-11

### Fixed

- `repo-governor` agent template for `.claude/settings.json` now uses correct `Read(pattern)`/`Edit(pattern)` syntax for `permissions.deny` rules. Bare glob patterns were silently ignored or produced warnings at startup.

## [0.4.0] - 2026-04-11

Anti-additive bias and simplification pass across agents, hooks, and evals to reduce generated slop.

### Added

- Simplification step in post-execution workflow: `code-reviewer` runs in a new simplification mode when diffs exceed 50 lines or touch more than 2 files, identifying removable abstractions, wrappers, comments, and dead code.
- Slop catalog integration: `code-reviewer` reads `.claude/slop-catalog.md` for project-specific anti-patterns and suggests new entries; `executor` treats catalog entries as local convention.
- Write-lease lifecycle in orchestrator: per-task file path constraints written to `.task-lease.regex` before execution, enforced by `validate-file-paths.py`, cleaned up after completion.
- Change budget reporting: `change-budget-reporter.py` SubagentStop hook reads `.task-budget.json` and reports surface-area metrics (files changed, symbols added, lines delta).
- Module boundary enforcement: `boundary-check.py` PreToolUse hook validates imports against `spec/module-boundaries.json`.
- Boundary artifact outputs for `design-architect`: emits `spec/interfaces.json` (public exports per module) and `spec/module-boundaries.json` (allowed/forbidden import paths) alongside `spec/design.md`.
- Anti-slop sequence eval suite (`evals/fixtures/anti-slop-sequence/`): 4-task progressive coding sequence with golden files testing whether the executor avoids unnecessary abstractions across sequential changes.
- `EVAL-SEC-004` eval validating all allowlist `.regex` files contain compilable patterns.
- Stale task-lease/budget file cleanup during session bootstrap.

### Changed

- `executor`: added anti-additive bias rules (prefer deletion over addition, justify every new symbol, removal pass after green tests), assumptions-first protocol for non-trivial tasks.
- `code-reviewer`: expanded review checklist with minimality and adaptation cost criteria; surface-area delta reporting; future-change probe now covers two requirements instead of one.
- `design-architect`: new required sections in `spec/design.md` — "Simplicity Budget" (caps on new modules/interfaces, mandatory do-nothing alternative) and "Rejected Abstractions".
- `spec-coordinator`: new required section "Minimal Change Intent" in `spec/context.md`.
- `task-planner`: tasks now include `change_budget` (max files, max new symbols, interface policy) and `write_lease` (file path regex patterns) fields.
- Delegation contract in orchestrator CLAUDE.md: added "Non-goals" and "Change shape" fields.
- Hook utilities (`_hook_utils.py`): trimmed verbose docstrings, removed unused `check_command_exists`, `get_tool_input()` now returns None on parse failure.
- `dangerous-command-blocker.py`, `sensitive-file-protector.py`, `auto-formatter.py`, `type-checker.py`, `tts-notify.py`, `validate-file-paths.py`: reduced to minimal implementations, removed narrative docstrings and dead code.

### Removed

- `dangerous-commands-allowlist.regex` and `sensitive-patterns.regex` — patterns now embedded directly in their respective hooks.
- `example-hooks-config.md` — removed in favor of `HOOKS.md`.
- Unused helper functions and verbose docstring boilerplate across all hooks.

## [0.3.0] - 2026-03-15

Add a bounded corrective path for non-local regressions while preserving the existing fast path for routine implementation.

### Added

- Maintenance / Regression Loop in `CLAUDE.md` with local-vs-non-local failure classification, regression ledger recording, amendment-vs-invalidation routing, and a 3-cycle corrective iteration cap.
- Corrective mode for `requirements-engineer` — bimodal operation (baseline for initial spec work, corrective for post-verification failure analysis) producing bounded requirement deltas with design-impact classification.
- Maintenance execution rules and citation authority for `executor` — scope discipline during corrective cycles, with temporary REQ ID citation from corrective packets.
- Structured verification summary for `test-engineer` — baseline/regressed/flaky/changed-file breakdown required in completion output, plus a test mutation policy with edit classification and assertion-weakening guards.
- Future-change probe for `code-reviewer` — assesses whether each diff makes plausible next changes easier, neutral, or harder, and identifies new rigidities.
- Maintenance evals for `eval-engineer` — sequential change-sequence authoring with metrics for regression-free completion, diff size growth, interface churn, and corrective cycle count.
- `spec/regression-ledger.md` as a formal artifact with `allowlists/regression-ledger.regex` and tracked in `agent_allowlist_bindings.json` as an unbound allowlist.
- `spec/regression-ledger.md` listed in `design-architect` inputs for context when refreshing design after corrective requirements.
- `EVAL-SEC-004` — validates all allowlist `.regex` files contain compilable regex patterns.
- `Maintenance / Regression Loop` added to `template_sections.json` required headings.

### Changed

- `requirements-engineer` description and inputs updated to reflect bimodal operation.
- `test-engineer` completion summary now requires the structured verification summary.
- `allowlist_inventory.json` expected count updated from 12 to 13.
- `skills/init/SKILL.md` template synced with updated `CLAUDE.md`.

## [0.2.0] - 2026-02-16

Remove Roo Code support and convert to Claude Code plugin with marketplace distribution.

### Added

- Plugin manifest (`.claude-plugin/plugin.json`) declaring name, version, author, and description.
- Marketplace manifest (`.claude-plugin/marketplace.json`) for distribution via `/plugin marketplace`.
- `/system2:init` skill that writes the orchestrator CLAUDE.md into the consuming project.

### Changed

- All System2 files relocated from `.claude/` to plugin-standard directories (`agents/`, `hooks/`, `allowlists/`, `skills/`).
- Agent frontmatter hook paths migrated from `$CLAUDE_PROJECT_DIR/.claude/hooks/` to `${CLAUDE_PLUGIN_ROOT}/hooks/` (and likewise for allowlists).
- `README.md` rewritten for plugin installation workflow; manual copy instructions removed.
- `CLAUDE.md` updated to remove `.claude/agents/` path references.
- Consolidated `README.md` and `README-CLAUDE.md` into a single README.

### Removed (BREAKING)

- **Installation method changed from manual file copy to the Claude Code plugin system.** Users must reinstall via `/plugin marketplace add` and `/plugin install`.
- **Roo Code platform support has been fully removed.** Roo Code users should pin to the `v0.1.0` tag for continued support, or maintain a fork.
- 14 Roo Code mode definition files (`roo/01-orchestrator-system2.yml` through `roo/14-code-reviewer.yml`).
- `roo/system2-pack.yml` -- combined Roo Code mode pack.
- `.roo/commands/update-system2.md` -- Roo Code slash command.
- `README-ROO.md` -- Roo Code documentation.
- `README-CLAUDE.md` -- consolidated into `README.md`.
- `manifest.json` -- declarative file list for the update script.
- `.system2/` directory -- update infrastructure (backup, lock, log, version cache).
- `scripts/` directory -- `update-system2.sh`, `generate-manifest.py`, `update-system2-yaml.py`, and Claude hook scripts (moved to `hooks/`).
- `tests/` directory -- shell and Python test suites for removed infrastructure.
- `/update-system2` slash command (replaced by native plugin update mechanism).

## [0.1.0] - 2026-02-01

### Added

- `/update-system2` slash command for both Claude Code and Roo Code platforms.
- `scripts/update-system2.sh` -- manifest-driven update script with backup, validation, lock file, and self-update detection.
  - Flags: `--dry-run`, `--force`, `--scope project|global|both`, `--repo-url <url>`, `--branch <branch>`.
  - Exit codes: 0 (success/up-to-date), 1 (general error), 2 (network failure), 3 (validation failure), 4 (missing dependency).
- `scripts/update-system2-yaml.py` -- YAML merge helper for Roo Code mode updates. Preserves non-System2 custom modes during merge.
- `manifest.json` -- declarative file list with platform, scope, and validation metadata consumed by the update script.
- `VERSION` file (0.1.0) used for upstream version comparison.
- Timestamped backups in `.system2-backup/` before any file overwrites.
- Update audit log written to `.system2/update.log`.
- Safety and quality hooks in `scripts/claude-hooks/`: dangerous-command-blocker, sensitive-file-protector, auto-formatter, type-checker, tts-notify, validate-file-paths.
- 13 Claude Code subagent definitions in `.claude/agents/` with file-access allowlists.
- 14 Roo Code mode definitions in `roo/system2-pack.yml`.
- Orchestrator instructions in `CLAUDE.md` with session bootstrap, gate workflow, and post-execution agent chaining.
- Platform-specific documentation: `README-CLAUDE.md`, `README-ROO.md`.
