# Specification Auditing (`spec-audit`)

System2 provides specification auditing as an explicit, read-only operating mode of `code-reviewer`, paired with focused consistency checks in `requirements-engineer`, `design-architect`, and `task-planner`.

Its purpose is to answer whether declared requirements, design, task plan, and applicable governance/tool contracts can be satisfied together within their stated scope and assumptions—catching contradictions before implementation and tests reproduce them.

## Invoking `spec-audit`

- **Optional when warranted:** `spec-audit` is not a universal prerequisite for implementation. Run `mode: spec-audit` on `code-reviewer` when explicitly requested or when warranted by consequential cross-artifact complexity, binding contract risk, or assurance obligations. Performing an optional `spec-audit` does not independently require an intermediate approval gate or activate the remaining planning pipeline.
- **Direct folder audits:** Request a specification audit directly (for example, `Use code-reviewer in spec-audit mode to audit spec/`). No implementation diff or prior gate approval is required.
- **Targeted re-audits:** Re-audit affected clauses and dependent artifacts only when material specification changes invalidate prior coverage (not routine status updates).
- **Mode separation:** Normal code review remains the default; a normal review that includes Markdown changes never silently switches to `spec-audit`. Simplification mode retains its existing behavior.

## Interpreting results and routing fixes

`code-reviewer` runs sequentially through Inventory → Pass A (static logic, completeness, precedence; `A01`–`A12`) → Pass B (temporal, stateful, authority, observability, tool contracts; `B01`–`B09`) → Pass C (cross-artifact drift, equivocation, invariants, references; `C01`–`C04`) → reconciliation, using the full 25-class taxonomy defined in [`plugin/agents/code-reviewer.md`](../plugin/agents/code-reviewer.md).

- **Witnessed defects** require exact source citations, a violated declared constraint, and an admissible witness.
- **Quarantined ambiguities** flag material underspecification without inventing contradictions; a decision-blocking ambiguity can return `status: blockers`.
- **Nonblocking observations** (such as harmless `A12` redundancy or intentional stacking) do not block, whereas repeated non-idempotent actions in execute-all semantics that violate a declared invariant are reported as witnessed defects.
- **Incomplete or truncated audits** (critical missing inputs, truncated output, or skipped required passes) never return clean `status: success`.

Route audit findings and direct user corrections to the owner of the first mistake, draft or approved: `spec-coordinator` (`spec/context.md`, when present), `requirements-engineer` (`spec/requirements.md`, when present), `design-architect` (`spec/design.md` and affected `spec/interfaces.json` or `spec/module-boundaries.json`, when present), `task-planner` (`spec/tasks.md`, when present), `executor` (for code violating a correct approved contract or authorized outcome), `test-engineer` (incorrect tests), or the existing governance/security/MCP owner. Correct reply-only errors in the answer. For terminology alone, align just the glossary and affected references. Unnecessary self-generated commitments may be withdrawn when doing so preserves the authorized outcome and binding constraints.

A correction alone does not trigger an audit. Owners refresh affected dependents in order, even if marked complete. Preimplementation corrections use ordinary revision, not `spec/regression-ledger.md`. The 3-cycle audit repair cap applies per unresolved issue/artifact set while independent authorized work continues.

## Evidence limits and delivery

- **Evidence, not approval:** A clean `spec-audit` supplies review evidence without granting gate approval, completing tasks, marking verification passed, or replacing post-execution verification and final code review.
- **Not formal verification:** Zero witnessed defects means no contradiction was witnessed within the examined scope; it complements rather than alters `system2 quality`.
- **Cross-harness delivery:** Canonical instructions in `plugin/agents/code-reviewer.md` and `plugin/skills/run/SKILL.md` project across Claude Code, Codex, Pi, and Antigravity via `python3 compiler/tools/regen_all.py`, keeping `code-reviewer` strictly read-only with no mandatory `spec/audit.md`.
- **Evaluation corpus:** Focused semantic fixtures live in [`evals/audit/`](../evals/audit/README.md).
