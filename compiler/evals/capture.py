"""Per-cell golden artifact capture."""

import hashlib
import importlib
import io
import json
import os
import shutil
import sys
import tempfile

from evals import matrix, oracle

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
# The anchor the `core` cell's structural-golden references are stored RELATIVE to:
_WORKSPACE_ROOT = oracle.PLUGIN_REPO_ROOT

DEFAULT_GOLDENS_DIR = os.path.join(_THIS_DIR, "goldens")

# Canonical base workflow source (plugin/skills/run/SKILL.md).
_PLUGIN_ROOT = oracle.PLUGIN_ROOT
_RUN_SKILL_PATH = os.path.join(_PLUGIN_ROOT, "skills", "run", "SKILL.md")
_BEGIN_WORKFLOW_MARKER = "<!-- BEGIN SYSTEM2 WORKFLOW -->"
_END_WORKFLOW_MARKER = "<!-- END SYSTEM2 WORKFLOW -->"

# Read-only structural goldens the `core` cell references (the inventory invariant).
_PLUGIN_GOLDENS_DIR = os.path.join(oracle.PLUGIN_REPO_ROOT, "evals", "goldens")
_STRUCTURAL_GOLDEN_FILES = (
    "agent_inventory.json",
    "delegation_map.json",
    "hook_inventory.json",
    "allowlist_inventory.json",
    "agent_allowlist_bindings.json",
    "template_sections.json",
    "maintenance_thresholds.json",
    "manifest_schemas.json",
    "prohibited_patterns.json",
    "required_readme_patterns.json",
    "skill_inventory.json",
)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: str) -> str:
    with open(path, "rb") as fh:
        return _sha256_bytes(fh.read())


def _read_base_template() -> str:
    """Resolve the canonical workflow body from plugin/skills/run/SKILL.md."""
    if not os.path.isfile(_RUN_SKILL_PATH):
        raise FileNotFoundError(
            f"canonical workflow skill not found: {_RUN_SKILL_PATH}"
        )
    with open(_RUN_SKILL_PATH, "r", encoding="utf-8") as fh:
        skill_content = fh.read()
    begin = skill_content.find(_BEGIN_WORKFLOW_MARKER)
    end = skill_content.find(_END_WORKFLOW_MARKER)
    if begin == -1 or end == -1 or end <= begin:
        raise ValueError(
            f"canonical workflow markers missing in {_RUN_SKILL_PATH}"
        )
    begin += len(_BEGIN_WORKFLOW_MARKER)
    if begin < len(skill_content) and skill_content[begin] == "\n":
        begin += 1
    return skill_content[begin:end].rstrip("\n") + "\n"


def _strip_top_level_field(raw: bytes, field: str) -> bytes:
    """Remove one additive top-level JSON field without reserializing other bytes."""
    text = raw.decode("utf-8")
    decoder = json.JSONDecoder()
    depth = 0
    in_string = False
    escaped = False
    index = 0
    while index < len(text):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            index += 1
            continue
        if char == '"' and depth == 1:
            key, key_end = decoder.raw_decode(text, index)
            colon = key_end
            while colon < len(text) and text[colon].isspace():
                colon += 1
            if key == field and colon < len(text) and text[colon] == ":":
                value_start = colon + 1
                while text[value_start].isspace():
                    value_start += 1
                _, value_end = decoder.raw_decode(text, value_start)
                start = index
                before = start - 1
                while before >= 0 and text[before].isspace():
                    before -= 1
                if before >= 0 and text[before] == ",":
                    start = before
                else:
                    after = value_end
                    while after < len(text) and text[after].isspace():
                        after += 1
                    if after < len(text) and text[after] == ",":
                        value_end = after + 1
                return (text[:start] + text[value_end:]).encode("utf-8")
            in_string = True
        elif char in "[{":
            depth += 1
        elif char in "]}":
            depth -= 1
        index += 1
    return raw


def _reset_dir(path: str) -> None:
    if os.path.isdir(path):
        shutil.rmtree(path)
    os.makedirs(path, exist_ok=True)


def _write_text(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


def _captured_lock_bytes(lock_src: str, cell: "matrix.Cell") -> bytes:
    """Validate exact fixture sources, strip additive degradation_report, and normalize repo root."""
    with open(lock_src, "rb") as fh:
        raw = fh.read()
    raw = _strip_top_level_field(raw, "degradation_report")
    lock = json.loads(raw.decode("utf-8"))
    actual_sources = tuple(
        overlay.get("source_path") for overlay in lock.get("overlays", [])
    )
    expected_sources = matrix.resolved_overlay_sources(cell)
    if actual_sources != expected_sources:
        raise ValueError(
            f"cell {cell.name!r} lock source paths differ from capture inputs: "
            f"expected {expected_sources!r}, got {actual_sources!r}"
        )
    root = os.fsencode(os.path.abspath(oracle.PLUGIN_REPO_ROOT))
    return raw.replace(root, b"<REPO_ROOT>")


def _copy_artifacts(project_dir: str, cell_dir: str, cell: "matrix.Cell") -> None:
    """Copy the composed artifact classes from a project tree into the cell golden dir."""
    if os.path.exists(os.path.join(project_dir, "CLAUDE.md")):
        raise AssertionError(
            f"cell {cell.name!r} must never emit consumer CLAUDE.md"
        )

    orchestrator_rel = os.path.join(".system2", "claude-code", "orchestrator.md")
    orchestrator_src = os.path.join(project_dir, orchestrator_rel)
    if os.path.isfile(orchestrator_src):
        dst = os.path.join(cell_dir, orchestrator_rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(orchestrator_src, dst)

    lock_src = os.path.join(project_dir, "spec", "overlay-manifest.lock")
    if os.path.isfile(lock_src):
        dst = os.path.join(cell_dir, "spec", "overlay-manifest.lock")
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, "wb") as fh:
            fh.write(_captured_lock_bytes(lock_src, cell))

    agents_src = os.path.join(project_dir, ".claude", "agents")
    if os.path.isdir(agents_src):
        for root, dirs, names in os.walk(agents_src):
            dirs.sort()
            for name in sorted(names):
                if name.endswith(".md"):
                    src = os.path.join(root, name)
                    rel = os.path.relpath(src, agents_src)
                    dst = os.path.join(cell_dir, ".claude", "agents", rel)
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    shutil.copyfile(src, dst)

    overlays_src = os.path.join(project_dir, ".system2", "overlays")
    if os.path.isdir(overlays_src):
        for root, _, names in os.walk(overlays_src):
            for name in sorted(names):
                src = os.path.join(root, name)
                rel = os.path.relpath(src, project_dir)
                dst = os.path.join(cell_dir, rel)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copyfile(src, dst)


def _seed_prior_lock(project_dir: str, cell_dir: str) -> None:
    """Seed the temp project with the previously-captured golden lock (if any)."""
    prior = os.path.join(cell_dir, "spec", "overlay-manifest.lock")
    if os.path.isfile(prior):
        dst = os.path.join(project_dir, "spec", "overlay-manifest.lock")
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(prior, dst)


def _materialize_profile_home(cell: "matrix.Cell") -> str:
    """Create a hermetic HOME containing ``.system2/profiles.json`` from the store fixture."""
    home = tempfile.mkdtemp(prefix="capture-home-")
    os.makedirs(os.path.join(home, ".system2"), exist_ok=True)
    with open(cell.profile_store, "r", encoding="utf-8") as fh:
        store = json.load(fh)
    for prof in store.get("profiles", {}).values():
        for overlay in prof.get("overlays", []):
            if isinstance(overlay, dict) and "path" in overlay:
                overlay["path"] = matrix.TEST_OVERLAY
    with open(os.path.join(home, ".system2", "profiles.json"), "w", encoding="utf-8") as fh:
        json.dump(store, fh, indent=2)
    return home


def _capture_composed(cell: "matrix.Cell", cell_dir: str) -> None:
    from system2_compiler import cli, ir
    from system2_compiler.backends.claude_code import ClaudeCodeBackend

    project_dir = tempfile.mkdtemp(prefix=f"capture-{cell.name}-")
    home = None
    saved_home = os.environ.get("HOME")
    saved_stderr = sys.stderr
    try:
        _seed_prior_lock(project_dir, cell_dir)
        if cell.profile is not None:
            home = _materialize_profile_home(cell)
            os.environ["HOME"] = home
            importlib.reload(ir.profiles)
        with tempfile.TemporaryDirectory(prefix="capture-base-") as parent:
            base = oracle._historical_base(parent)
            result = ir.compose(
                base,
                list(cell.overlays),
                project_dir,
                profile=cell.profile,
            )
            if result.graph is None:
                raise RuntimeError(
                    f"cell {cell.name!r} expected a successful compose but the compiler "
                    f"refused: {result.errors!r}"
                )
            ClaudeCodeBackend().emit(result.graph, project_dir)
            warn_buf = io.StringIO()
            sys.stderr = warn_buf
            cli._emit_stderr_warnings(result.report)
            sys.stderr = saved_stderr
            warnings_text = warn_buf.getvalue()
        _reset_dir(cell_dir)
        _copy_artifacts(project_dir, cell_dir, cell)
        _write_text(os.path.join(cell_dir, "warnings.txt"), warnings_text)
    finally:
        sys.stderr = saved_stderr
        if cell.profile is not None:
            if saved_home is not None:
                os.environ["HOME"] = saved_home
            else:
                os.environ.pop("HOME", None)
            importlib.reload(ir.profiles)
        shutil.rmtree(project_dir, ignore_errors=True)
        if home is not None:
            shutil.rmtree(home, ignore_errors=True)


def _capture_refusal(cell: "matrix.Cell", cell_dir: str) -> None:
    from system2_compiler import cli

    project_dir = tempfile.mkdtemp(prefix=f"capture-{cell.name}-")
    saved_stdout = sys.stdout
    saved_stderr = sys.stderr
    try:
        argv = [
            "compile", "--target", "claude-code",
            "--overlays", ",".join(cell.overlays),
            "--base", oracle.PLUGIN_ROOT,
            "--project", project_dir,
            "--format", "json",
        ]
        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()
        sys.stdout = stdout_buf
        sys.stderr = stderr_buf
        code = cli.main(argv)
        sys.stdout = saved_stdout
        sys.stderr = saved_stderr
        stdout = stdout_buf.getvalue()
        stderr = stderr_buf.getvalue()
        if code == 0:
            raise RuntimeError(
                f"cell {cell.name!r} expected a refusal (non-zero exit) but compiler "
                f"exited 0; stdout={stdout[:200]!r}"
            )
        _reset_dir(cell_dir)
        refusal_text = stdout if stdout else stderr
        _write_text(os.path.join(cell_dir, "refusal.txt"), refusal_text)
        _write_text(os.path.join(cell_dir, "warnings.txt"), stderr)
        _write_text(os.path.join(cell_dir, "exit_code.txt"), str(code) + "\n")
    finally:
        sys.stdout = saved_stdout
        sys.stderr = saved_stderr
        shutil.rmtree(project_dir, ignore_errors=True)


def _capture_core(cell_dir: str) -> None:
    """Capture the static inventory invariant for the ``core`` cell."""
    _reset_dir(cell_dir)
    base_template = _read_base_template()
    _write_text(os.path.join(cell_dir, "base_template.md"), base_template)

    references = []
    for name in _STRUCTURAL_GOLDEN_FILES:
        path = os.path.join(_PLUGIN_GOLDENS_DIR, name)
        if not os.path.isfile(path):
            raise FileNotFoundError(f"structural golden not found: {path}")
        rel = os.path.relpath(path, _WORKSPACE_ROOT)
        references.append({"path": rel, "sha256": _sha256_file(path)})

    reference_record = {
        "description": (
            "Static inventory invariant for the 13-agent, 6-gate workflow and its "
            "hook and allowlist bindings."
        ),
        "base_template_sha256": _sha256_bytes(base_template.encode("utf-8")),
        "structural_goldens": references,
    }
    _write_text(
        os.path.join(cell_dir, "structural_goldens.json"),
        json.dumps(reference_record, indent=2) + "\n",
    )


def _capture_cell(cell: "matrix.Cell", cell_dir: str) -> None:
    if cell.name == "core":
        _capture_core(cell_dir)
    elif cell.refusal:
        _capture_refusal(cell, cell_dir)
    else:
        _capture_composed(cell, cell_dir)


def capture_all(
    goldens_dir: str = DEFAULT_GOLDENS_DIR,
    rebaseline: bool = False,
    only: "str | None" = None,
) -> None:
    """Capture declared matrix cells into ``goldens_dir``."""
    oracle.verify_pin()
    os.makedirs(goldens_dir, exist_ok=True)
    if only is not None:
        cell = matrix.get_cell(only)
        _capture_cell(cell, cell.snapshot_dir(goldens_dir))
        return
    for cell in matrix.all_cells():
        _capture_cell(cell, cell.snapshot_dir(goldens_dir))
    matrix.assert_complete(goldens_dir)


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    rebaseline = "--rebaseline" in argv
    only = None
    if "--cell" in argv:
        only = argv[argv.index("--cell") + 1]
    capture_all(rebaseline=rebaseline, only=only)
    target = only if only is not None else f"{len(matrix.all_cells())} cell(s)"
    print(f"captured {target} into {DEFAULT_GOLDENS_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
