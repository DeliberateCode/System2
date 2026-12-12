# Specification Auditing (`spec-audit`)

System2 includes specification auditing as an explicit operating mode of the read-only `code-reviewer` role, paired with focused consistency checks inside `requirements-engineer`, `design-architect`, and `task-planner`.

Its purpose is to answer:

> Can the declared requirements, design, task plan, and applicable governance/tool contracts be satisfied together, within their stated scope and assumptions?

Catching contradictions, impossible timing or authority budgets, missing declared failure paths, and cross-artifact drift before implementation prevents code and tests from faithfully reproducing specification errors.

## Modes of `code-reviewer`

`code-reviewer` supports three explicit, non-overlapping modes:

| Mode | Purpose | When used |
|------|---------|-----------|
| **Normal review** (default) | Review an implementation diff against specs and engineering expectations | Post-execution final review or direct diff review |
| **Simplification** | Identify behavior-preserving removable code | Post-execution simplification step or direct request |
| **`spec-audit`** | Audit a bounded set of specification/governance artifacts for witnessed inconsistencies or unfulfillable obligations | Before Gate 4 in full planning flows, on direct request, or on targeted re-audit |

`spec-audit` is always explicitly selected (for example, `mode: spec-audit` in a parent handoff or a direct user request to audit a spec folder). Normal code reviews that happen to include Markdown changes never silently switch into `spec-audit`.

## When specification audits run

- **Requirements drafting (before Gate 2):** `requirements-engineer` performs focused static/domain/obligation checks during drafting. An independent `spec-audit` is optional on request or for material cross-artifact concerns.
- **Design drafting (before Gate 3):** `design-architect` performs focused state, timing, authority, observability, tool-contract, and requirements-refinement checks. An independent `spec-audit` is optional on request.
- **Tasks drafted (before Gate 4):** In System2's full planning flow, the parent orchestrator delegates one full independent `spec-audit` to `code-reviewer` covering the planning chain and applicable referenced contracts, then inspects the report and its coverage before requesting Gate 4 approval.
- **Direct folder or bundle audit:** You can ask directly to audit any bounded specification folder (for example, `Audit spec/ in spec-audit mode`). No implementation diff or prior gate approval is required merely to run the audit.
- **Material specification revisions:** When requirements, domains, precedence, tool contracts, or dependent artifacts change materially, re-audit the changed clauses and dependent artifacts (or the bounded bundle) before relying on them for approval or implementation. Routine task-status and evidence updates do not trigger a full re-audit or reopen approval of unchanged scope.
- **Abbreviated workflows:** For a user-authorized abbreviated workflow, audit only the artifacts that exist and obligations due at that stage.

## Audit procedure and taxonomy

Full audits run sequentially across four stages:

1. **Step 0 — Inventory and boundary:** Record examined files, maturity, source identities, expected later artifacts, exclusions, unavailable sources, and declared domains/invariants/precedence.
2. **Pass A (`A01`–`A12`):** Static logic, domain coverage, failure paths, negative boundaries, and precedence (conflicts, dead triggers, parameter/unit mismatches, conservation limits, coverage gaps, missing failure handlers, boundary bypasses, priority cycles, co-fire ambiguity, shadowing, redundancy).
3. **Pass B (`B01`–`B09`):** Temporal ordering cycles, SLA/timing infeasibility, livelock/progress violations, non-confluence, deadlocks/orphans, conflicting normative directives, authority/separation-of-duties contradictions, information availability failures, and tool/interface contract mismatches.
4. **Pass C (`C01`–`C04`):** Cross-artifact vertical refinement drift, vocabulary equivocation, global invariant/monotonicity violations, and dangling references or incompatible versions.
5. **Reconcile and report:** Validate exact citations and witness admissibility, remove conflicts resolved by scope or precedence, deduplicate overlapping discoveries, assign consequence-based severity and blocking impact, and route correction ownership.

## Findings, correction ownership, and workflow impact

- **Witnessed defects** require exact source citations, a taxonomy class, a violated declared obligation/invariant, an admissible witness, and concrete consequence.
- **Quarantined ambiguities** capture material underspecification or unresolvable assumptions without fabricating a contradiction. A material unresolved ambiguity can block a decision (`status: blockers`) until the owner chooses among alternatives.
- **Informational observations** (including typical `A12` redundancy findings) do not block unless a declared uniqueness or behavioral constraint is violated.
- **Incomplete or truncated audits** (`partial` coverage on required scope, missing critical inputs, or interrupted output) never count as clean `status: success`.

Corrections return to the artifact owner rather than defaulting to `executor`:

| Finding concerns | Owner |
|------------------|-------|
| Scope, glossary, context invariants | `spec-coordinator` (`spec/context.md`) |
| Required behavior or requirement conflicts | `requirements-engineer` (`spec/requirements.md`) |
| Architecture, interfaces, state model, boundary JSON | `design-architect` (`spec/design.md`, `spec/interfaces.json`, `spec/module-boundaries.json`) |
| Task dependencies, role coverage, verification planning | `task-planner` (`spec/tasks.md`) |
| Implementation inconsistent with an already resolved contract | `executor` |
| Tests encoding wrong behavior | `test-engineer` |
| Governance, security, or MCP/tool specs | Existing owning role (or surfaced ownership gap) |

Preimplementation draft contradictions are resolved through ordinary artifact revision, not by creating `spec/regression-ledger.md` entries or invoking software-regression corrective mode. Unresolved audit defects share System2's three-cycle repair cap (each cycle is an author fix plus re-review; the initial audit does not count) before escalating for that blocked scope while preserving independent authorized work.

## Evidence limits and harness delivery

- **Evidence, not approval:** A clean `spec-audit` informs Gate 4 (or a direct review) but never grants human approval, completes implementation tasks, marks verification passed, or replaces the post-execution `code-reviewer` final review.
- **Not formal verification:** Zero witnessed defects means no contradiction was witnessed within the examined scope; it is not a proof of formal consistency, completeness, or implementation correctness. Specification auditing complements, and does not alter, the executable `system2 quality` CLI checks.
- **Read-only persistence:** `code-reviewer` remains strictly read-only across Claude Code, Codex, and Pi and returns its report through the existing specialist completion channel. No mandatory `spec/audit.md` file is required.
- **Cross-harness delivery:** The canonical procedure lives in `plugin/agents/code-reviewer.md`, and canonical routing lives in `plugin/skills/init/SKILL.md`. `python3 compiler/tools/regen_all.py` projects both into the Claude Code plugin/bundle, Codex plugin (`$system2:system2` and `$system2:system2-role-code-reviewer`), and Pi package (`/system2` and `system2-role-code-reviewer`).
- **Evaluation corpus:** The semantic evaluation corpus contains 50 taxonomy cases—25 positive/negative pairs covering all 25 taxonomy classes—and 17 cross-cutting scenarios, for 67 cases in total, in [`evals/audit/`](../evals/audit/README.md).
