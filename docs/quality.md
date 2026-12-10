# Shared Cross-Language Quality Checks

System2 provides a shared, executable quality policy and runner (`system2 quality`) so agents and CI can discover a repository's authoritative tooling, run scoped checks, evaluate structural rules, compare against baselines, and verify evidence freshness across languages without imposing Python conventions on other ecosystems.

## 1. Adopting quality checks in a consuming repository

System2 works in two modes:

1. **Zero-config discovery (default):** Run `system2 quality discover` in any Python or TypeScript repository. System2 inspects native configuration files, lockfiles, package scripts, workspace boundaries, and local binaries (`.venv/bin`, `node_modules/.bin`, `PATH`) and derives the effective check set automatically.
2. **Explicit shared contract (`.system2/quality.json`):** Add `.system2/quality.json` (validated against `system2_compiler/quality/schemas/quality-policy.schema.json`) to reference authoritative repository commands, configure baselines or waivers, declare optional deep checks (coverage, mutation), or disable optional profiles.

Native tool configuration (`pyproject.toml`, `ruff.toml`, `mypy.ini`, `tsconfig.json`, `package.json`, `eslint.config.*`, `stryker.config.*`) remains authoritative. Do not duplicate rule selections or thresholds into `.system2/quality.json`.

Example `.system2/quality.json`:

```json
{
  "schema_version": "system2-quality-policy/1.0.0",
  "discover": true,
  "baseline_path": ".system2/quality-baseline.json",
  "allow_preexisting_baseline": false,
  "disabled_profiles": [],
  "checks": [
    {
      "id": "python:pytest",
      "purpose": "test",
      "language": "python",
      "command": ["pytest", "-q"],
      "working_dir": ".",
      "config_files": ["pyproject.toml"],
      "enforcement": "required",
      "tier": "task",
      "parser": "pytest"
    }
  ],
  "waivers": [
    {
      "id": "W-001",
      "check_id": "python:ruff-check",
      "rule_id": "E501",
      "file": "src/generated_sql.py",
      "reason": "Generated SQL template line length",
      "owner": "platform"
    }
  ]
}
```

## 2. Entry points and exact invocation commands

The same `system2 quality` CLI is packaged into every distribution:

| Environment | Command |
|-------------|---------|
| Installed `system2-compiler` CLI | `system2 quality <subcommand> [options]` |
| Claude Code plugin | `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/quality.py" <subcommand> [options]` |
| Codex / Pi bundled compiler | `python3 -ISB "$SYSTEM2_COMPILER" quality <subcommand> [options]` |

### Subcommands

- **Discover tooling and effective policy (read-only):**
  ```sh
  system2 quality discover --project . --format text
  system2 quality discover --project . --format json
  ```
- **Run check-only verification (never rewrites source files):**
  ```sh
  system2 quality check --project . --tier fast --format text
  system2 quality check --project . --tier task --report-out .system2/reports/task.json --format json
  system2 quality check --project . --tier deep --profile mutation --format json
  ```
- **Run explicit sequential fixers, capture modified files, and re-verify:**
  ```sh
  system2 quality fix --project . --tier fast --format text
  ```
  Fixers execute sequentially (grouped deterministically by `write_conflict_group`), never as concurrent writers on overlapping files. After fixing, the runner records modified files in `fix_changes.files_modified` and re-runs check-only verification.
- **Capture a current baseline snapshot:**
  ```sh
  system2 quality baseline --project . --tier task --output .system2/quality-baseline.json
  ```
- **Verify whether a previously recorded report is still fresh:**
  ```sh
  system2 quality verify-freshness --project . --report .system2/reports/task.json --format json
  ```

## 3. Tool discovery and supported Python and TypeScript behavior

### Python adapter (`python`)
- **Discovery:** Inspects `pyproject.toml`, `setup.cfg`, `setup.py`, `ruff.toml`, `.ruff.toml`, `mypy.ini`, `.mypy.ini`, `pyrightconfig.json`, `pytest.ini`, `tox.ini`, `.coveragerc`, lockfiles (`uv.lock`, `poetry.lock`, `Pipfile.lock`, `pdm.lock`), and virtualenv binaries (`.venv/bin`, `venv/bin`).
- **Native checks:**
  - Lint: `ruff check --output-format json .` (fix: `ruff check --fix .`)
  - Format: `ruff format --check .` or `black --check .` (respects existing config; never introduces competing formatters)
  - Typecheck: `mypy` or `pyright` (respects configured checker)
  - Tests: `pytest` or `python -m unittest discover` (respects existing framework)
  - Coverage (`tier: deep`, `profile: coverage`, advisory): `coverage.py` into a temporary data file (never leaves `.coverage` clutter in the repo), preserving exact `statement` and `branch` metrics separately without imposing a universal threshold
  - Mutation (`tier: deep`, `profile: mutation`, advisory): `mutmut` when configured in `pyproject.toml`/`setup.cfg`, or any explicitly configured mutation command in `.system2/quality.json` (reported as `not_applicable` when unconfigured and `unavailable` when the executable is missing)
- **Unavailable tools:** Reported explicitly in `skipped_or_unsupported` or with check status `unavailable`.

### TypeScript adapter (`typescript`)
- **Discovery:** Inspects `package.json` (including `workspaces` monorepo layouts), `tsconfig.json`, lockfiles (`pnpm-lock.yaml`, `yarn.lock`, `package-lock.json`, `bun.lock*`), `eslint.config.*` / `.eslintrc*`, `biome.json`, Prettier configs, and `stryker.config.*`. Preserves the repository's existing package manager without migrating it.
- **Project-context type checking:** Prefers established `package.json` scripts (`typecheck`, `type-check`, `check-types`, `tsc`) or runs `tsc --noEmit -p tsconfig.json` from the package directory. Isolated filenames are never passed to `tsc` (including in the Claude Code `type-checker.py` PostToolUse hook).
- **Lint, format, tests, coverage, mutation:** Respects existing `package.json` scripts (`lint`, `format:check`, `test`, `test:coverage`, `mutate`/`test:mutation`), falling back to local `node_modules/.bin/*` (`eslint`, `biome`, `prettier`, `stryker`) or `node --test`.

## 4. Optional mutation capabilities

Mutation testing is placed in the `deep` tier under `profile: "mutation"` and is **advisory by default** so it does not run after every edit. System2 invokes established language-specific mutation tools rather than implementing a custom mutator:

- **External mutation tools:** Native discovery and report normalization are included for **StrykerJS** (TypeScript/JavaScript, parsing `mutation-testing-elements` JSON reports) and **`mutmut`** (Python), plus any explicitly configured mutation command in `.system2/quality.json`. Normalized reports preserve `code_scope`, `test_scope`, `operators`, `config`, `killed`, `surviving` (with file, line, operator, and mutation detail), `equivalent_or_excluded`, `errors`, `timeouts`, `denominator`, `denominator_formula`, and `score`.
- **Unavailable / unconfigured tools:** When a repository has no mutation config or the configured executable (`stryker`, `mutmut`) is not installed, System2 explicitly reports `not_applicable` or `unavailable` rather than substituting a synthetic runner.
- **Diagnosis:** Surviving mutants require human/agent diagnosis (missing assertion, equivalent behavior, inappropriate scope, or tooling issue); do not weaken assertions or add implementation-mirroring tests solely to raise scores.

## 5. Required vs advisory findings and structural rules

- **Required checks:** Established repository tests, linters, formatters, and typecheckers gate acceptance (`enforcement: "required"`). Routine failures trigger bounded in-scope correction under the existing workflow mandate.
- **Advisory checks:** Custom structural rules are `enforcement: "advisory"` by default (`profile: "structural"`). They surface structured review signals without blocking execution or creating an extra human approval gate when judged justified by `code-reviewer`.
- **Cross-language structural rule pack (via `ast-grep`):** Prefer native linter rules (`ruff`, `eslint`, `biome`) where their semantics fit. For cross-language structural gaps, System2 packages a small **`ast-grep`** rule pack (`system2_compiler/quality/rules/ast-grep/`) and invokes `ast-grep` / `sg scan --config <sgconfig.yml> --json`:
  - `S2Q001` (`empty-error-handler`): detects explicitly empty `except` / `catch` blocks across Python and TypeScript.
  - `S2Q002` (`vacuous-literal-assertion`): detects `assert True`, `assert $A == $A`, `expect(true).toBe(true)`, `assert.strictEqual($A, $A)`, `assert.ok(true)`, etc.
  - `S2Q003` (`thin-forwarding-helper`): detects single-call forwarding helpers passing arguments verbatim. Findings explicitly note that structural detection is not proof that a helper is unnecessary and ask reviewers to evaluate boundary, protocol, API, or test-seam value before removing.
  - When `ast-grep` (`ast-grep`/`sg`) is not installed in the environment, `structural:ast-grep` reports `status: "unavailable"` without failing required checks.
- **Suppressions:** Intentional exceptions may use `ast-grep`'s standard ignore directives or explicit policy `waivers`; edits to suppressions, exclusions, assertions, and thresholds remain visible to code review.

## 6. Output states, baselines, waivers, and evidence freshness

### Normalized check statuses
Every check emits one of six explicit statuses:
- `passed` — command succeeded cleanly with no failing diagnostics.
- `failed` — command completed and reported failures/findings.
- `errored` — timeout, OS signal interruption, crash, malformed JSON/report, or parser failure.
- `not_run` — filtered by tier/profile/check selection, disabled, or explicitly skipped (`--skip-check`).
- `unavailable` — required executable or runtime dependency is missing.
- `not_applicable` — no applicable files or configuration exist for this check.

**Hard invariant:** A missing executable, timeout, malformed report, interrupted process, parser failure, or skipped required check **never** produces `passed` (exit code `2`, `overall_status: "errored"` or `"incomplete"`).

### Baseline handling
Baselines compare findings by **stable finding fingerprint** (`(check_id, rule_id, file, symbol, normalized_message, code_excerpt)`), using multiset matching rather than raw finding counts. Removing one old finding while introducing a new finding is always detected as `resolved: 1, introduced: 1` (`introduced_regression`).

Pre-existing failing checks **remain** `status: "failed"` even when `allow_preexisting_baseline: true` permits acceptance (`acceptance_status: "accepted_with_baseline_debt"`). Waivers similarly keep raw findings visible while marking `waived: true` and recording full waiver metadata in `waivers_applied`.

### Evidence freshness
Every report records `code_state`:
- `git_head`, `git_dirty`, `tracked_diff_sha256` (`git diff HEAD`), `untracked_files_sha256`,
- `watched_files_sha256` (hashes all relevant source and configuration files, including outside git),
- `policy_sha256` (hashes the resolved effective quality policy).

Any uncommitted edit to tracked source/config files, new untracked relevant files, or policy change invalidates earlier passing evidence when checked via `system2 quality verify-freshness`.

## 7. Invocation tiers: local vs CI scope

- **Tier A — `fast`:** Formatting check, lint, typecheck, and fast advisory structural checks. Used during implementation (`executor`).
- **Tier B — `task`:** Includes `fast` plus required unit/integration tests and generated-artifact checks. Used for task verification (`test-engineer`) and standard PR CI.
- **Tier C — `deep`:** Explicitly selected mutation testing (`--profile mutation`), scoped coverage (`--profile coverage`), or behavioral evals. Used at milestones or targeted verification — never automatically after every edit.

CI and local runs share the exact same policy contract (`.system2/quality.json`) and `system2 quality check` commands.

## 8. Harness-specific enforcement limits

System2 is honest about what is enforced versus instructed across harnesses:

| Harness | Command execution | Hooks / Runtime | Enforcement boundary |
|---------|-------------------|-----------------|----------------------|
| **Claude Code** | `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/quality.py"` or `system2 quality` | PostToolUse `auto-formatter.py`, `type-checker.py` (project-aware `tsconfig.json`), PreToolUse allowlists | Hooks run locally under Claude Code; `.system2/` is excluded from default executor allowlist; CI enforces merge gates. |
| **Codex** | `python3 -ISB "$SYSTEM2_COMPILER" quality` or `system2 quality` | None installed by System2 | Role skills instruct agents when to run quality checks; real commands execute checks; Codex sandbox/approvals and CI enforce boundaries. |
| **Pi** | `python3 -ISB "$SYSTEM2_COMPILER" quality` or `system2 quality` | Lead-only `agent_before_settle` continuation guard tracks task/verification state | Continuation guard is a scheduling safeguard, not a permission sandbox or proof of correctness; real commands and CI enforce checks. |

Emitted Markdown instructs agents; real commands execute checks; CI or host runtime controls enforce gates.

## 9. Disabling an optional profile without disabling unrelated checks

Optional profiles (`structural`, `coverage`, `mutation`, or custom profile names) can be disabled per-invocation or in `.system2/quality.json` without affecting unrelated checks:

- **CLI flag:**
  ```sh
  system2 quality check --tier task --disable-profile structural
  ```
- **Policy file (`.system2/quality.json`):**
  ```json
  {
    "schema_version": "system2-quality-policy/1.0.0",
    "disabled_profiles": ["mutation"]
  }
  ```

Disabled profile checks are recorded as `status: "not_run"` with `reason: "disabled_profile:<name>"`, while all unrelated required and advisory checks run normally.

## 10. Adding another small language adapter

To add support for another language (for example, Go or Rust) without imposing Python conventions:

1. Create `compiler/system2_compiler/quality/adapters/<lang>.py` subclassing `LanguageAdapter` from `adapters/base.py`.
2. Implement `detect_workspaces(project_root) -> List[WorkspaceUnit]` using that ecosystem's real workspace/manifest files (e.g., `go.mod`, `Cargo.toml`).
3. Implement `discover(project_root) -> AdapterDiscoveryResult` returning native `CheckDefinition` entries (respecting existing configs, package managers, and working directories) and explicit `skipped_capabilities` for unavailable/unconfigured tools.
4. Register the adapter in `compiler/system2_compiler/quality/adapters/__init__.py` via `register_adapter(...)`.
5. Add consuming fixture and behavioral tests under `compiler/evals/`, regenerate artifacts via `python3 compiler/tools/regen_all.py`, and run the verification suite.
