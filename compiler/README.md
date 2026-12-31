# System2 Compiler

The compiler turns the canonical System2 workflow and optional overlays into harness-specific artifacts.

## Targets

| Target | Output |
|--------|--------|
| `claude-code` | Claude Code plugin artifacts, project instructions, and native subagent configuration |
| `codex` | Codex plugin with `$system2:system2`, `$system2:system2-doctor`, and 13 role skills |
| `pi` | Pi prompt templates and role skills; the packaged distribution adds automatic setup for the official subagent tool |
| `antigravity` | Antigravity plugin with `/system2`, `/system2-doctor`, `/system2-compose`, `/system2-profile`, and 13 native specialist subagents |

The targets share workflow, gates, and role contracts. Claude Code uses native subagents and plugin hooks. Codex delegates to native subagent threads; Pi delegates via the official example extension. System2's Pi extension validates the reserved specialist definition before dispatch and blocks the call if the definition is missing or invalid. The check does not grant permissions, sandbox the role, or govern its actions after dispatch. A separate subprocess context is not permission isolation. Approvals stay in the parent session. Codex role guidance does not add a permission layer. Each host retains authority over permissions, tools, sandboxing, and trust.

## Source usage

From `compiler/`:

```sh
python3 -m system2_compiler.cli compile \
  --target TARGET \
  --base ../plugin \
  --project /path/to/project \
  --overlays /path/to/overlay
```

Replace `TARGET` with `claude-code`, `codex`, `pi`, or `antigravity`. The CLI also provides `uninstall`, `doctor`, `from-lock`, and `profile`; run `python3 -m system2_compiler.cli --help` for details.

The Codex, Pi, and Antigravity installations include the compiler. The source CLI can also apply project overlays for those targets. Use `--workspace` on `compile`, `from-lock`, `uninstall`, and `doctor` to use `.system2/<target>/` without replacing installed commands. Pass `--project` as the actual project root, not the output directory. Preview writes with `--dry-run` first. `profile save NAME --target TARGET --workspace --project /path/to/project` saves those applied overlay sources to the shared profile store.

The Codex, Pi, and Antigravity backends emit supported contributions as guidance and report unsupported host configuration contributions as deferred. See the [overlay workflow](../docs/overlays/codex-pi.md).

## Generated artifacts

The repository-root `VERSION` is the only editable System2 release version for Claude Code, Pi, Codex, and Antigravity. The source compiler reads it when using the checkout's canonical `plugin/` base. Installed commands read the version from their packaged base manifest instead. The compiler component version (`0.1.0`) is separate.

From the repository root, regenerate the Antigravity, Pi, and Codex distributions and the vendored Claude compiler bundle. The same command synchronizes the `version` fields in the Claude marketplace's System2 entry (`.claude-plugin/marketplace.json`), the Claude plugin manifest (`plugin/.claude-plugin/plugin.json`), and the root Pi manifest (`package.json`):

```sh
python3 compiler/tools/regen_all.py
```

Check that all generated trees exist and are fresh and that the three manifest versions match `VERSION`, without changing checkout files:

```sh
python3 compiler/tools/regen_all.py --check
```

Use `--only bundle`, `--only antigravity`, `--only pi`, or `--only codex` to operate on a single tree. A scoped run does not update or verify the three repository manifest version fields. Do not hand-edit generated trees or derived release version fields.

## Verification

From the repository root:

```sh
python3 -m pip install -r requirements-dev.txt
python3 -m pytest -q
```

Narrow compiler checks:

```sh
cd compiler
python3 -m unittest discover -s evals -p 'test_*.py'
python3 -m evals.run_goldens --driver compiler
```

CI also runs `bash compiler/evals/channel_upgrade_smoke.sh` from the repository root with `PI_PKG_ENTRY` set to Pi 1.10.0's `dist/index.js`. It checks real Pi resource discovery, setup with and without an existing subagent extension, a subprocess handoff with a deterministic child, and both preview transitions. The same job runs `compiler/evals/pi_inquiry_unit.mjs` against that Pi and fails if any test is skipped.

## Invariants

- Backends consume the IR's validated, ordered contributions and read referenced Markdown when needed.
- Generated writes stay under the requested project path.
- Missing capability mappings fail loudly.
- Capability locks describe host-specific enforcement honestly rather than implying identical runtime mechanisms.
- The Claude Code bundle remains dependency-free.
- The Codex plugin delegates through Codex's native tools. Its bundled compiler runs only on demand; it does not install hooks.
- The Pi package reuses a configured `subagent` tool or loads the unchanged official example. It does not implement its own child runner. Source-emitted Pi projects use the installed package's setup; they do not install a second extension.
