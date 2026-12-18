---
name: doctor
description: Read-only drift and status check for System2 projects. Reports whether overlays, .system2/claude-code/orchestrator.md, and the vendored compiler bundle are current, stale, or broken, and surfaces any legacy System2 persona in CLAUDE.md without editing files or starting an engineering workflow.
argument-hint: ""
disable-model-invocation: true
---

# /system2:doctor -- Composition Drift Check

You are executing the `/system2:doctor` skill. This command is **strictly read-only**: it never writes files and never starts a System2 engineering workflow.

Set `PROJECT_ROOT` to the current project root directory and `PLUGIN_ROOT` to `${CLAUDE_PLUGIN_ROOT}`.

## 1. Run composition drift check

```sh
python3 "${PLUGIN_ROOT}/scripts/composer.py" \
  --base "${PLUGIN_ROOT}" \
  --project "${PROJECT_ROOT}" \
  --doctor \
  --format text
```

Capture stdout, stderr, and exit code (0 = current, 1 = drift/broken/no lock; informational).

## 2. Run vendored-bundle integrity (tamper) check

Independently verify that the vendored compiler copy under `${PLUGIN_ROOT}/scripts/_system2_compiler/` matches its recorded `compiler_source_sha256` in `BUNDLE.json` (report-only; does not block composition or alter Step 1):

```sh
python3 "${PLUGIN_ROOT}/scripts/_system2_compiler/_freshness.py"
```

Capture stdout, stderr, and exit code (0 = untampered, 1 = tampered). Note that this checks **internal bundle integrity (tamper)** only; cross-repo **staleness** vs. compiler source is checked in CI via `compiler/tools/check_bundle_fresh.py`.

## 3. Present results and next steps

If either diagnostic command could not run or errored unexpectedly, report it honestly as unrun/errored rather than healthy. Keep composition freshness (Step 1) distinct from internal bundle integrity (Step 2).

Present the Step 1 report (System2 installed vs. locked version, `.system2/claude-code/orchestrator.md` status, per-overlay status, and any findings including advisory legacy System2 persona notices in `CLAUDE.md`) and give the matching next step:

- **Current**: everything matches `spec/overlay-manifest.lock`; no action needed.
- **Stale base** or **Stale overlay**: plugin version or overlay manifest/content changed since last composition; suggest `/system2:compose --from-lock` to preview a refresh.
- **Broken**: list missing overlay source paths or project-local copies; user should fix paths then run `/system2:compose --from-lock`.
- **No lock file**: project is not composed with overlays; suggest `/system2:compose <overlay_path>` if overlays are desired.

Present the Step 2 result (`bundle_freshness` provenance and `bundle_tampered` status):

- **Untampered (`ok`)**: vendored engine matches `BUNDLE.json`; no action needed.
- **Tampered**: warn clearly that `_system2_compiler/` was modified and should be reinstalled or regenerated via `compiler/tools/build_bundle.py`.

## Notes

- If findings mention legacy System2 persona sections in `CLAUDE.md`, remind the user to review and remove only those legacy sections manually while preserving project guidance.
- `/system2:doctor` does not re-validate overlay manifests or check conflicts — those run during `/system2:compose`.
