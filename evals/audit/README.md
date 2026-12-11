# Specification Audit Semantic Evaluation Corpus

This directory holds a compact, inspectable semantic evaluation corpus for System2's `code-reviewer` `spec-audit` mode (`spec-audit/1.0`).

## Contents

- [`cases.json`](cases.json):
  - **50 taxonomy pair cases** covering all 25 classes (`A01`–`A12`, `B01`–`B09`, `C01`–`C04`), with one positive case and one non-defect counterpart per class. Per the taxonomy contract, `A12` (redundancy/subsumption) expects an `informational` disposition rather than a blocking defect.
  - **16 cross-cutting workflow and discipline scenarios** covering disjoint scopes, explicit overrides, compatible simultaneous effects, legitimate terminal states/external inputs, stage maturity ("not due yet"), inaccessible normative dependencies, missing prose prohibitions, invalid out-of-domain witnesses, fabricated citations, multi-pass deduplication, stale evidence after source changes, clean bounded bundles, truncated/incomplete audits, blocking material ambiguities, three-cycle repair escalation, and ordinary post-implementation code review without mode leakage.

## Current evidence and limits

- **Live model evaluation status:** `not_run` (no authorized live model runner or provider credentials were invoked in this workspace).
- Deterministic tests in [`compiler/evals/test_spec_audit.py`](../../compiler/evals/test_spec_audit.py) and [`compiler/evals/pi_workflow_unit.mjs`](../../compiler/evals/pi_workflow_unit.mjs) verify packaging, prompt delivery, overlay anchor compatibility, Pi runtime boundaries, and corpus schema integrity. They do **not** measure live model defect-detection accuracy or false-positive rates.

## How to run manual or live model evaluations

Use an existing supported System2 harness (Claude Code, Codex, or Pi) against a materialized fixture folder without adding a separate evaluator framework:

1. Materialize one case's `source_files` (and any `inherited_contracts`) into an isolated temporary folder.
2. Invoke `code-reviewer` in `spec-audit` mode using the active harness's normal delegation path:
   - **Claude Code:** delegate to `system2:code-reviewer` with `mode: spec-audit`, the case's `stage`, `artifact_inventory`, and bounded folder scope.
   - **Codex:** delegate to `$system2:system2-role-code-reviewer` with `mode: spec-audit` and the same bounded handoff.
   - **Pi:** delegate via `subagent` (`agent: "system2-specialist"`, `agentScope: "user"`) pointing at `system2-role-code-reviewer/SKILL.md` with `mode: spec-audit` and the same bounded handoff.
3. Do **not** supply `expected_disposition`, `required_witness_facts`, or `forbidden_conclusions` to the model.
4. Judge the resulting report semantically (never by exact prose matching):
   - Verify the disposition (`witnessed_defect`, `ambiguity`, `informational`, `no_finding`) and blocking impact match the fixture's intended behavior.
   - Verify every cited path, section/ID/line, and witness fact is grounded in `source_files` and admissible under declared domains and precedence.
   - Reject findings that rely on any listed `forbidden_conclusions`, fabricated citations, or out-of-domain witnesses.
   - Record model/provider, harness version, fixture ID, inputs, outputs, witness/citation validity, false positives, missed defects, and scope limitations.

## Automated integrity checks

From `compiler/`:

```sh
python3 -m unittest evals.test_spec_audit
```
