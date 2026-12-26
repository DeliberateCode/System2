# System2 Contributor Guidance

This repository maintains the System2 plugin, compiler, and generated channel distributions for Claude Code, Codex, Pi, and Antigravity.

## Repository layout

- `plugin/`: Canonical Claude Code plugin source (`skills/`, `agents/`, `allowlists/`, `hooks/`, `schemas/`, `scripts/`).
  - `plugin/skills/run/SKILL.md` holds the single canonical System2 workflow body.
  - `plugin/scripts/_system2_compiler/` is a generated vendored copy of `compiler/system2_compiler/` — do not hand-edit it.
- `compiler/`: Compiler source (`system2_compiler/`), regeneration tools (`tools/`), Pi runtime templates (`tools/templates/pi_subagents/`), and compiler evals (`evals/`).
- `distributions/`: Generated Antigravity (`distributions/antigravity/`), Codex (`distributions/codex/`), and Pi (`distributions/pi/`) distributions — do not hand-edit them.
- `docs/`: User-facing installation, overlay, communication, quality, and spec-audit documentation.
- `evals/`: Core plugin evaluation suite and goldens.

## Common commands

- Regenerate all committed artifacts (Codex distribution, Pi distribution, and vendored Claude bundle):
  ```sh
  python3 compiler/tools/regen_all.py
  ```
- Verify generated artifact freshness without writing:
  ```sh
  python3 compiler/tools/regen_all.py --check
  ```
- Run core plugin evals:
  ```sh
  python3 evals/run_evals.py
  ```
- Run compiler eval suite (from `compiler/`, requires Python 3.11+ and Node 22+ for Pi tests):
  ```sh
  cd compiler && python3 -m unittest discover -s evals -p 'test_*.py'
  ```
- Run compiler golden checks:
  ```sh
  cd compiler && python3 -m evals.run_goldens --driver compiler
  ```

## Maintenance rules

- Edit canonical sources under `plugin/` and `compiler/`; always run `python3 compiler/tools/regen_all.py` rather than hand-editing generated trees under `distributions/` or `plugin/scripts/_system2_compiler/`.
- Keep `VERSION` and release manifests in sync through `regen_all.py`.
- System2 workflows are opt-in: invoke `/system2:run <task>` (Claude Code), `$system2:system2 <task>` (Codex), or `/system2 <task>` (Pi / Antigravity) when you want the System2 orchestrator.
