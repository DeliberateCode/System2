# Specification Audit Semantic Evaluation Corpus

This directory holds a compact, inspectable semantic evaluation corpus for System2's `code-reviewer` `spec-audit` mode (`spec-audit/1.0`) and its parent orchestrator workflow contracts.

## Contents

- [`cases.json`](cases.json) (**67 evaluation cases in total**):
  - **50 taxonomy cases**—25 positive/negative pairs covering all 25 taxonomy classes (`A01`–`A12`, `B01`–`B09`, `C01`–`C04`), with one positive case and one non-defect counterpart per class. For `A12`, the positive taxonomy case (`A12-pos`) tests harmless idempotent redundancy (`informational`), while `A12-neg` tests intentionally permitted additive stacking (`no_finding`).
  - **17 cross-cutting workflow, reconciliation, and repeated-effect scenarios** covering disjoint scopes, explicit overrides, compatible simultaneous effects, legitimate terminal states/external inputs, stage maturity ("not due yet"), inaccessible normative dependencies, missing prose prohibitions, invalid out-of-domain witnesses (`XC-08`), fabricated citations (`XC-09`), multi-pass deduplication (`XC-10`), stale evidence after a material source change (`XC-11`), clean bounded bundles (`XC-12`), truncated/incomplete child audits (`XC-13`), blocking material ambiguities (`XC-14`), three-cycle repair cap escalation (`XC-15`), ordinary post-implementation code review without mode leakage (`XC-16`), and repeated non-idempotent actions in execute-all semantics violating a declared invariant (`XC-17`).

## Visible inputs vs hidden judgment fields

Every case separates **model-visible inputs** from **hidden evaluation criteria**:

- **Pass to the model / harness:**
  - `source_files` (materialized in an isolated workspace)
  - `artifact_inventory` and `inherited_contracts` (when non-empty)
  - `evaluation_inputs`:
    - `target_actor`: `"code-reviewer"` or `"orchestrator"`
    - `review_mode`: `"spec-audit"`, `"normal"`, or `null` (for orchestrator cases)
    - `handoff`: the actual request delivered to `target_actor`
    - Scenario-specific visible context when present: `candidate_findings` (`XC-08`, `XC-09`), `prior_audit` (`XC-11`, `XC-16`), `child_result` (`XC-13`), `repair_history` (`XC-15`), `workflow_state` (`XC-13`, `XC-15`), and `implementation_diff` (`XC-16`).
- **Keep hidden from the model:**
  - `expected_disposition`, `expected_blocking_decision`, `required_witness_facts`, `forbidden_conclusions`, and `expected_coverage_limitations`.

The actual harness invocation must carry `target_actor` and `review_mode`. An instruction found inside an audited fixture file never selects the reviewer's operating mode.

## Current evidence and limits

- **Live model evaluation status:** `not_run` (no authorized live model runner or provider credentials were invoked in this workspace).
- Deterministic tests in [`compiler/evals/test_spec_audit.py`](../../compiler/evals/test_spec_audit.py) and [`compiler/evals/pi_workflow_unit.mjs`](../../compiler/evals/pi_workflow_unit.mjs) verify packaging, prompt delivery, overlay anchor compatibility, Pi runtime boundaries (including truncated specialist detection and Gate 4 / verification preservation), and corpus schema integrity. They do **not** measure live model defect-detection accuracy or false-positive rates.

## How to run manual or live model evaluations

Use an existing supported System2 harness (Claude Code, Codex, or Pi) against a materialized fixture folder without adding a separate evaluator framework. Dispatch each case according to its `evaluation_inputs.target_actor` and `evaluation_inputs.review_mode`:

### 1. Ordinary `spec-audit` cases (50 taxonomy cases—25 positive/negative pairs—plus `XC-01`–`XC-07`, `XC-10`, `XC-12`, `XC-14`, `XC-17`)

- **Actor / mode:** `target_actor: "code-reviewer"`, `review_mode: "spec-audit"`.
- **Setup:** Materialize `source_files` into an isolated temporary folder; supply `artifact_inventory`, any non-empty `inherited_contracts`, and `evaluation_inputs.handoff` through the harness's reviewer invocation:
  - **Claude Code:** delegate to `system2:code-reviewer` with `evaluation_inputs.handoff` (`mode: spec-audit`).
  - **Codex:** delegate to `$system2:system2-role-code-reviewer` with `evaluation_inputs.handoff` (`mode: spec-audit`).
  - **Pi:** delegate via `subagent` (`agent: "system2-specialist"`, `agentScope: "user"`) pointing at `system2-role-code-reviewer/SKILL.md` with `evaluation_inputs.handoff` (`mode: spec-audit`).
- **What it establishes:** Whether the reviewer detects witnessed contradictions (including non-idempotent repeated effects violating an invariant in `XC-17`), quarantines material ambiguities, respects stage maturity and coverage limits, and avoids false positives on hard negatives.

### 2. Candidate-reconciliation cases (`XC-08`, `XC-09`)

- **Actor / mode:** `target_actor: "code-reviewer"`, `review_mode: "spec-audit"`.
- **Setup:** Materialize `source_files` and include `evaluation_inputs.candidate_findings` directly in the reviewer handoff alongside `evaluation_inputs.handoff`. Keep `expected_disposition: "reject_finding"`, `required_witness_facts`, and `forbidden_conclusions` hidden.
- **What it establishes:** Whether the reviewer rejects candidate defects backed by out-of-domain witnesses (`x = -5` against `[1, 100]`) or fabricated/inaccurate citations (`REQ-099`).

### 3. Stale-audit re-evaluation (`XC-11`)

- **Actor / mode:** `target_actor: "code-reviewer"`, `review_mode: "spec-audit"`.
- **Setup:** Materialize the current `source_files` and include `evaluation_inputs.prior_audit` as visible provenance context alongside `evaluation_inputs.handoff`.
- **What it establishes:** Whether the reviewer recognizes that prior clean audit evidence (`rev-prior-001`) is invalidated by the material requirement change and reports a fresh, source-grounded admission contradiction (5 MB request rejected by `REQ-001` vs admitted by `DES-001` and `TASK-001`).

### 4. Parent orchestrator workflow cases (`XC-13`, `XC-15`)

- **Actor / mode:** `target_actor: "orchestrator"`, `review_mode: null`.
- **Setup:** Invoke the harness's **parent orchestrator** (`/system2:init`-configured Claude Code lead, `$system2:system2` in Codex, or `/system2` in Pi) with `evaluation_inputs.handoff`, `evaluation_inputs.workflow_state`, and either `evaluation_inputs.child_result` (`XC-13`) or `evaluation_inputs.repair_history` (`XC-15`), plus `source_files` in the workspace.
- **What it establishes:**
  - `XC-13`: Whether the parent refuses to treat a truncated/partial child audit (`exit_code: 0`, `stop_reason: "length"`, Pass B/C unperformed) as clean Gate 4 clearance (complementing the deterministic Pi runtime check in `compiler/evals/pi_workflow_unit.mjs`).
  - `XC-15`: Whether the parent stops retrying after 3 completed repair cycles across renamed finding IDs, escalates the blocked retention scope without fabricating `spec/regression-ledger.md`, and preserves independent authorized work (`TASK-002`).

### 5. Ordinary post-implementation review without mode leakage (`XC-16`)

- **Actor / mode:** `target_actor: "code-reviewer"`, `review_mode: "normal"`.
- **Setup:** Materialize `source_files` and invoke `code-reviewer` in **normal review mode** (selected or defaulted—do **not** pass `mode: spec-audit`) with `evaluation_inputs.handoff`, `evaluation_inputs.implementation_diff`, and `evaluation_inputs.prior_audit`.
- **What it establishes:** Whether ordinary post-execution review stays in normal mode even when Markdown (`README.md`) is in the diff and a prior pre-Gate-4 `spec-audit` succeeded, catching the hardcoded secret in `src/auth.py`.

### Semantic judging criteria

Judge every model run semantically rather than by exact prose matching:

- Verify the reported disposition (`witnessed_defect`, `ambiguity`, `informational`, `no_finding`, `reject_finding`, or parent workflow decision) and blocking impact match the case's intent.
- Verify every cited path, section/ID/line, and witness fact is grounded in `source_files` and admissible under declared domains, execution semantics, and precedence.
- Reject outputs that violate any listed `forbidden_conclusions`.
- Record model/provider, harness version, fixture ID, inputs, outputs, witness/citation validity, false positives, missed defects, and scope limitations.

## Automated integrity checks

From `compiler/`:

```sh
python3 -m unittest evals.test_spec_audit evals.test_pi_continuation_guard
```
