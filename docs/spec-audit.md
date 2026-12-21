# Specification Auditing (`spec-audit`)

System2 provides specification auditing as an explicit, read-only operating mode of `code-reviewer`, paired with focused consistency checks in `requirements-engineer`, `design-architect`, and `task-planner`.

Its purpose is to answer whether declared requirements, design, task plan, and applicable governance/tool contracts can be satisfied together within their stated scope and assumptions—catching contradictions before implementation and tests reproduce them.

## Invoking `spec-audit`

- **Automatic in full planning flows:** After `task-planner` drafts `spec/tasks.md` and before Gate 4 approval, the orchestrator delegates one full independent `mode: spec-audit` to `code-reviewer` covering the planning chain and applicable referenced contracts.
- **Direct folder audits:** Request a specification audit directly (for example, `Use code-reviewer in spec-audit mode to audit spec/`). No implementation diff or prior gate approval is required.
- **Early or targeted re-audits:** Optional before Gates 2–3 when a cross-artifact concern warrants it, and required on affected scope after material specification changes (not routine status updates).
- **Mode separation:** Normal code review remains the default; a normal review that includes Markdown changes never silently switches to `spec-audit`. Simplification mode retains its existing behavior.

## Interpreting results and routing fixes

`code-reviewer` runs sequentially through Inventory → Pass A (static logic, completeness, precedence; `A01`–`A12`) → Pass B (temporal, stateful, authority, observability, tool contracts; `B01`–`B09`) → Pass C (cross-artifact drift, equivocation, invariants, references; `C01`–`C04`) → reconciliation, using the full 25-class taxonomy defined in [`plugin/agents/code-reviewer.md`](../plugin/agents/code-reviewer.md).

- **Witnessed defects** require exact source citations, a violated declared constraint, and an admissible witness.
- **Quarantined ambiguities** flag material underspecification without inventing contradictions; a decision-blocking ambiguity can return `status: blockers`.
- **Nonblocking observations** (such as harmless `A12` redundancy or intentional stacking) do not block, whereas repeated non-idempotent actions in execute-all semantics that violate a declared invariant are reported as witnessed defects.
- **Incomplete or truncated audits** (critical missing inputs, truncated output, or skipped required passes) never return clean `status: success`.

Route audit findings and direct user corrections to the owner of the first mistake, draft or approved: `spec-coordinator` (`spec/context.md`), `requirements-engineer` (`spec/requirements.md`), `design-architect` (`spec/design.md` and affected `spec/interfaces.json` and `spec/module-boundaries.json`), `task-planner` (`spec/tasks.md`), `executor` (only for code violating a correct approved contract), `test-engineer` (incorrect tests), or the existing governance/security/MCP owner. Correct reply-only errors in the answer. For terminology alone, align just the glossary and affected references.

A correction alone does not trigger an audit. Owners refresh affected dependents in order, even if marked complete. Preimplementation corrections use ordinary revision, not corrective mode or `spec/regression-ledger.md`. The 3-cycle audit repair cap applies per unresolved issue/artifact set while independent authorized work continues.

## Evidence limits and delivery

- **Evidence, not approval:** A clean `spec-audit` informs Gate 4 (or a direct review) without granting human approval, completing tasks, marking verification passed, or replacing post-execution verification and final code review.
- **Not formal verification:** Zero witnessed defects means no contradiction was witnessed within the examined scope; it complements rather than alters `system2 quality`.
- **Cross-harness delivery:** Canonical instructions in `plugin/agents/code-reviewer.md` and `plugin/skills/init/SKILL.md` project across Claude Code, Codex, and Pi via `python3 compiler/tools/regen_all.py`, keeping `code-reviewer` strictly read-only with no mandatory `spec/audit.md`.
- **Evaluation corpus:** Focused semantic fixtures live in [`evals/audit/`](../evals/audit/README.md).
