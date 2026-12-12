# Specification Audit Evaluation Corpus

[`cases.json`](cases.json) contains 19 focused semantic evaluation cases covering all 25 taxonomy classes (`A01`–`A12`, `B01`–`B09`, `C01`–`C04`), hard negatives, reconciliation controls (out-of-domain witness and fabricated citation rejection), stale-audit invalidation, repeated non-idempotent execute-all debits (`A12`), parent workflow handling (incomplete audit and 3-cycle repair cap), and ordinary post-implementation code review without mode leakage.

## Visible inputs vs hidden judgments

Each case separates model-visible `inputs` from hidden `expected` judgments:

- **Pass to the harness (`inputs`):** `actor` (`code-reviewer` or `orchestrator`), `mode` (`spec-audit`, `normal`, or `null` for orchestrator cases), `handoff`, materialized `files`, and any scenario-specific visible context (`inherited_contracts`, `unavailable_sources`, `candidate_findings`, `prior_audit`, `child_result`, `repair_history`, `workflow_state`, `implementation_diff`).
- **Keep hidden (`expected`):** `disposition`, `blocks`, `facts`, and `forbidden`.

The harness invocation—not prose inside an audited fixture file—selects the actor and operating mode.

## Running evaluations

Use an existing supported harness (Claude Code, Codex, or Pi) without a separate runner:

- **`actor: "code-reviewer"`, `mode: "spec-audit"`:** Materialize `inputs.files` into a temporary folder and delegate `inputs.handoff` (plus any visible `candidate_findings`, `prior_audit`, `inherited_contracts`, or `unavailable_sources`) to `system2:code-reviewer` (Claude Code), `$system2:system2-role-code-reviewer` (Codex), or `subagent` with `system2-role-code-reviewer/SKILL.md` (Pi).
- **`actor: "code-reviewer"`, `mode: "normal"` (`normal-review-no-mode-leakage`):** Invoke ordinary post-execution code review (do not pass `mode: spec-audit`) with `inputs.handoff`, `inputs.implementation_diff`, and `inputs.prior_audit`.
- **`actor: "orchestrator"`, `mode: null` (`parent-incomplete-audit-and-repair-cap`):** Invoke the parent orchestrator with `inputs.handoff`, `inputs.child_result`, `inputs.repair_history`, and `inputs.workflow_state`.

Judge outputs semantically against `expected.disposition`, `expected.blocks`, `expected.facts`, and `expected.forbidden` rather than exact prose matching.

## Evidence status

- **Live model evaluation:** `not_run` (no live model runner or provider credentials were invoked in this workspace).
- Deterministic tests in [`compiler/evals/test_spec_audit.py`](../../compiler/evals/test_spec_audit.py) and [`compiler/evals/pi_workflow_unit.mjs`](../../compiler/evals/pi_workflow_unit.mjs) verify packaging, prompt delivery, overlay compatibility, Pi runtime boundaries, and corpus input validity—not live model detection accuracy.
