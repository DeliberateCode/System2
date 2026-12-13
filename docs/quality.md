# Shared Cross-Language Quality Checks

System2 provides a shared, executable quality policy and runner (`system2 quality`) so agents and CI can discover a repository's authoritative tooling, run scoped checks, evaluate structural rules, compare against baselines, and verify evidence freshness across languages without imposing Python conventions on other ecosystems.

## 1. Adopting quality checks in a consuming repository

System2 works in two modes:

1. **Zero-config discovery (default):** Run `system2 quality discover` in any Python, TypeScript, Rust (Cargo), Java (Maven/Gradle), or C++ (CMake/Clang) repository. System2 inspects native configuration files, lockfiles, wrappers, workspace boundaries, and local binaries (`.venv/bin`, `node_modules/.bin`, `PATH`) and derives the effective check set automatically.
2. **Explicit shared contract (`.system2/quality.json`):** Add `.system2/quality.json` (validated against `system2_compiler/quality/schemas/quality-policy.schema.json`) to reference authoritative repository commands, resolve ambiguous build/preset choices, configure baselines or waivers, declare optional deep checks (coverage, mutation), or disable optional profiles.

Native tool configuration (`pyproject.toml`, `ruff.toml`, `mypy.ini`, `tsconfig.json`, `package.json`, `eslint.config.*`, `stryker.config.*`, `Cargo.toml`, `rustfmt.toml`, `clippy.toml`, `pom.xml`, `build.gradle*`, `settings.gradle*`, `CMakeLists.txt`, `CMakePresets.json`, `.clang-format`, `.clang-tidy`) remains authoritative. Do not duplicate rule selections or thresholds into `.system2/quality.json`.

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
- **Run check-only verification (non-fixing commands; never rewrites source, config, or lockfiles):**
  ```sh
  system2 quality check --project . --tier fast --format text
  system2 quality check --project . --tier task --report-out .system2/reports/task.json --format json
  system2 quality check --project . --tier deep --profile mutation --format json
  ```
  `check` mode selects non-fixing commands so source files, native tool configs, and lockfiles are never rewritten. Normal build and cache artifacts (such as Cargo `target/`, Maven `target/`, Gradle `build/` and `.gradle/`, or CMake build outputs) are expected during compiled checks and are excluded from freshness and fix snapshots unless explicitly declared as inputs. Automatic source/config rewrites belong in explicit `fix` mode or repository setup.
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

## 3. Tool discovery and supported language behavior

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

### Rust adapter (`rust`)
- **Discovery:** Recognizes `Cargo.toml` and real Cargo package/workspace boundaries via `cargo metadata --format-version 1 --no-deps` (while still identifying the Rust project when `cargo` is unavailable). Deduplicates workspace members using Cargo's authoritative member list while retaining independent nested Cargo projects (and reporting uncovered nested manifests whose `cargo metadata` fails as unresolved `errored` checks). Preserves native `rust-toolchain*`, `.cargo/config*`, default-member, feature, target, and profile settings.
- **Native checks & separate component availability:**
  - Format (`rust:fmt`, `tier: fast`): `cargo fmt -- --check` (explicit fix: `cargo fmt`). Treated as `required` when `rustfmt.toml`/`.rustfmt.toml` is present and `advisory` otherwise, so a `Cargo.toml` manifest alone does not make optional `rustfmt` mandatory.
  - Compiler check (`rust:check`, `tier: fast`): `cargo check --locked --message-format=json`, normalizing Cargo `compiler-message` JSON diagnostics (code, message, primary file/line/column, native severity) while tolerating unrelated mixed stdout (such as procedural-macro output), ignoring valid non-diagnostic build records, and respecting native warning levels (never adding `--workspace`, `--all-targets`, `--all-features`, or `-D warnings`).
  - Clippy (`rust:clippy`, `tier: fast`): selected in place of `rust:check` when `clippy.toml`, `.clippy.toml`, or `[lints.clippy]`/`[workspace.lints.clippy]` is configured in the workspace root (including virtual workspaces) or a member manifest, avoiding running both for the same scope. Missing `cargo`, `rustfmt`, or `clippy` are tracked separately; any required missing component remains nonpassing (`unavailable`).
  - Tests (`rust:test`, `tier: task`): `cargo test --locked`, preserving native doc-test behavior and command-level output (never assuming test output is JSON).
- **Lockfile policy:** Discovered Cargo `check`, `clippy`, and `test` checks pass `--locked` so existing `Cargo.lock` files are never rewritten and absent lockfiles are never silently generated during `check` mode. When `Cargo.lock` is missing, checks fail with an actionable prerequisite error; generate `Cargo.lock` intentionally (`cargo generate-lockfile`) or override the check command in `.system2/quality.json` if an unlocked workflow is required.

### Java adapter (`java`)
- **Discovery:** Recognizes Maven (`pom.xml`) and Gradle (`build.gradle`, `build.gradle.kts`, `settings.gradle`, `settings.gradle.kts`) projects, preferring checked-in wrappers (`./mvnw`/`mvnw.cmd`, `./gradlew`/`gradlew.bat`) over system `mvn`/`gradle`. Deduplicates only declared Maven `<modules>` and same-build Gradle `include(...)` subprojects under the same build tool so independent nested projects — including Gradle `includeBuild(...)` composite builds and `buildSrc`, which root `check` does not automatically verify, as well as nested Gradle projects under a Maven root or undeclared nested Maven projects — remain separate verification scopes.
- **Native checks:**
  - Root verification (`java:verify` for Maven -> `verify`; `java:check` for Gradle -> `check`, `tier: task`, `enforcement: required`): delegates module, profile, toolchain, and plugin resolution to Maven/Gradle without re-implementing DSL or POM inheritance logic and without injecting external plugins.
  - Fast formatting (`java:format`, `tier: fast`, explicit fix supported): discovered only when Spotless is actively configured in the root build (`<project><build><plugins>` `spotless-maven-plugin` for Maven, excluding `<profiles>` and `<pluginManagement>`; active non-commented, non-`apply false` `com.diffplug.spotless` application for Gradle). For other plugin setups (such as version-catalog aliases or profile-scoped plugins), configure `java:format` explicitly in `.system2/quality.json`.
- **Ambiguity & reporting limits:** If both Maven and Gradle build files exist at the same root (or a Gradle `settings.gradle*` has no build script), discovery retains a nonpassing `unavailable` required check instructing explicit selection in `.system2/quality.json`. Maven/Gradle checks report command-level outcomes only and do not synthesize per-test or per-analyzer pass entries.

### C++ adapter (`cpp`)
- **Supported boundary:** Configured CMake/CTest projects and configured Clang quality tools (`clang-format`, `clang-tidy`). Other build systems (Make, Bazel, Meson, MSBuild) and custom build workflows are supported through explicit `.system2/quality.json` commands; automatic C++ build-system setup is out of scope.
- **Build & test discovery (`tier: task`):**
  - Prefers a single unambiguous native workflow preset (`cmake --workflow --preset <name>` when tests are absent or every test step's preset sets `execution.noTestsAction: "error"`), or an unambiguous configure/build/test preset set or single configured build directory (`CMakeCache.txt`). When a workflow includes test step(s) without `noTestsAction: "error"`, all `configure`/`build`/`test` steps are preserved in original order via `cmake_runner` (enforcing `--no-tests=error` on every test step); workflows that also contain unsupported step types (such as `package`) are reported as unresolved rather than truncated.
  - Multiple presets, multiple configured build directories, multi-config generators without an explicit configuration, or missing build context are never guessed; System2 retains a nonpassing `unavailable` required check explaining what to configure in `.system2/quality.json`. For multi-config presets with a selected build configuration and no explicit test-preset configuration, the resolved configuration is forwarded to CTest (`-C <config>`).
  - When direct orchestration is needed, a minimal CMake sequential helper (`system2_compiler.quality.cmake_runner`) runs incremental `cmake --build` before `ctest --output-on-failure --no-tests=error`, stopping immediately on prerequisite failure and preserving the failed stage so stale binaries are never verified by bare CTest and required test runs cannot pass with zero tests. Projects without CTest (`enable_testing()`/`include(CTest)`/`CTestTestfile.cmake`/`testPresets`) run `cpp:build` and report `cpp:test` as `not_applicable`.
- **Clang quality tools (`tier: fast`):**
  - `cpp:clang-format`: discovered when `.clang-format` or `_clang-format` exists; runs `clang-format --dry-run --Werror --style=file` in check mode and `clang-format -i --style=file` in explicit fix mode.
  - `cpp:clang-tidy`: discovered when `.clang-tidy` exists using an unambiguous real `compile_commands.json` (`-p <dir>`, never guessing compiler flags from filenames). Preserves `.clang-tidy` policy and warning severity, retains emitted warnings even when `clang-tidy` exits 0 (`passed_with_advisories`), and reports a missing or ambiguous compilation database as nonpassing `unavailable`.

Example explicit `.system2/quality.json` override for an ambiguous CMake preset or custom C++ build:
```json
{
  "schema_version": "system2-quality-policy/1.0.0",
  "discover": true,
  "checks": [
    {
      "id": "cpp:verify",
      "purpose": "verify",
      "language": "cpp",
      "command": ["cmake", "--workflow", "--preset", "ci-release"],
      "config_files": ["CMakeLists.txt", "CMakePresets.json"],
      "enforcement": "required",
      "tier": "task",
      "parser": "command"
    }
  ]
}
```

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
  - Because the packaged rules currently cover Python and TypeScript only, pure Rust, Java, or C++ repositories report `structural:ast-grep` as `not_applicable` rather than running the Python/TypeScript rules for an empty pass. Mixed-language repositories containing Python or TypeScript, as well as explicit structural checks configured in `.system2/quality.json`, continue to run normally.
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

### Baseline handling and diagnostic granularity
Baselines compare findings by **stable finding fingerprint** (`(check_id, rule_id, file, symbol, normalized_message, code_excerpt)`), using multiset matching rather than raw finding counts. Removing one old finding while introducing a new finding is always detected as `resolved: 1, introduced: 1` (`introduced_regression`).

Pre-existing failing checks **remain** `status: "failed"` even when `allow_preexisting_baseline: true` permits acceptance (`acceptance_status: "accepted_with_baseline_debt"`). Waivers similarly keep raw findings visible while marking `waived: true` and recording full waiver metadata in `waivers_applied`.

**Command-level vs structured diagnostic limits:** Checks that emit structured native findings (`ruff`, `mypy`, `pyright`, `tsc`, `eslint`, `ast-grep`, `cargo check`/`cargo clippy` JSON, and `clang-tidy`) have stable finding identity and are eligible for fingerprint-based baseline comparison and waivers. Checks with command-level outcomes only (`parser: "command"` or `cmake-runner`, such as Maven `verify`, Gradle `check`, `cargo fmt`, `cargo test`, `clang-format`, and CMake/CTest runs) lack per-finding identity: their failures are marked `baseline_eligible: false` (`baseline_classification: "opaque_command_failure"`) and cannot qualify as pre-existing baseline debt solely because a generic log header matches an earlier failure. Likewise, when Cargo or `clang-tidy` exits non-zero with only non-fatal warnings and no structured error diagnostics — or when Cargo reports an independent command failure such as a failed custom build script or `--locked` prerequisite alongside compiler diagnostics — an additional opaque command failure is recorded so pre-existing diagnostics cannot mask an unrelated failing command.

### Evidence freshness
Every report records `code_state`:
- `git_head`, `git_dirty`, `tracked_diff_sha256` (`git diff HEAD`), `untracked_files_sha256`,
- `watched_files_sha256` (hashes relevant source, header, manifest, lockfile, wrapper, and native quality config files across Python, TypeScript, Rust, Java, and C++, including outside git),
- `policy_sha256` (hashes the resolved effective quality policy).

Known generated output and cache trees (such as Cargo/Maven `target/` next to `Cargo.toml`/`pom.xml`, Gradle `build/` and `.gradle/`, and configured CMake build directories containing `CMakeCache.txt`) are excluded from freshness and fix snapshots without hiding legitimate tracked sources (for example, `src/target/...`). Explicitly declared `config_files` (such as `build/compile_commands.json` used by `clang-tidy`) remain hashed even when they reside inside an excluded build directory. Any uncommitted edit to tracked source/config files, new untracked relevant files, or policy change invalidates earlier passing evidence when checked via `system2 quality verify-freshness`.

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

To add support for another language (for example, Go or Swift) without imposing Python conventions:

1. Create `compiler/system2_compiler/quality/adapters/<lang>.py` subclassing `LanguageAdapter` from `adapters/base.py`.
2. Implement `detect_workspaces(project_root) -> List[WorkspaceUnit]` using that ecosystem's real workspace/manifest files (e.g., `go.mod`, `Package.swift`).
3. Implement `discover(project_root) -> AdapterDiscoveryResult` returning native `CheckDefinition` entries (respecting existing configs, package managers, and working directories) and explicit `skipped_capabilities` for unavailable/unconfigured tools.
4. Register the adapter in `compiler/system2_compiler/quality/adapters/__init__.py` via `register_adapter(...)`.
5. Add consuming fixture and behavioral tests under `compiler/evals/`, regenerate artifacts via `python3 compiler/tools/regen_all.py`, and run the verification suite.
