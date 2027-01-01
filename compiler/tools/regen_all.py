"""Regenerate and freshness-check every committed generated artifact."""

import argparse
import contextlib
import io
import json
import os
import re
import shutil
import stat
import sys
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable, List, Optional

_TOOLS_DIR = os.path.dirname(os.path.realpath(__file__))
_COMPILER_ROOT = os.path.dirname(_TOOLS_DIR)
_REPO_ROOT = os.path.dirname(_COMPILER_ROOT)

if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)
if _COMPILER_ROOT not in sys.path:
    sys.path.insert(0, _COMPILER_ROOT)

import _provenance  # noqa: E402
import build_bundle  # noqa: E402
import build_pi_package  # noqa: E402
import check_bundle_fresh  # noqa: E402
from system2_compiler import ir  # noqa: E402
from system2_compiler.ir import build as ir_build  # noqa: E402
from system2_compiler.ir import manifest as ir_manifest  # noqa: E402
from system2_compiler.backends._guidance import PI_AUXILIARY_READER  # noqa: E402
from system2_compiler.backends.antigravity import AntigravityBackend  # noqa: E402
from system2_compiler.backends.codex import CodexBackend  # noqa: E402
from system2_compiler.backends.pi import PiBackend  # noqa: E402
from system2_compiler.channel_version import _read_source_version  # noqa: E402

__all__ = [
    "REGISTRY",
    "IGNORED_PROVENANCE_FIELDS",
    "GENERATOR",
    "stale_message",
    "main",
]

# The stale diagnostic names this single documented refresh command.
_REGEN_COMMAND = "python3 compiler/tools/regen_all.py"

# Identifies this generator in every distribution's PROVENANCE.json.
GENERATOR = "compiler/tools/regen_all.py"

# Ignore only volatile provenance breadcrumbs; content hashes still detect staleness.
IGNORED_PROVENANCE_FIELDS = ("generated_at", "generated_from")

# Distribution provenance is compared field-wise to omit volatile breadcrumbs.
_PROVENANCE_FILENAMES = (_provenance.PROVENANCE_FILENAME,)

# Directory names skipped when walking a tree for the --check byte-diff (build/test
# detritus, never committed artifact content).
_WALK_EXCLUDE_DIRS = frozenset(
    {"__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache", ".git"}
)

# Empty overlays keep the committed Codex distribution portable across machines.
_CODEX_OVERLAY_RELPATHS: tuple = ()

_REPO_MANIFESTS = (
    (".claude-plugin/marketplace.json", "system2"),
    ("plugin/.claude-plugin/plugin.json", "system2"),
    ("package.json", build_pi_package.PACKAGE_NAME),
)


@dataclass(frozen=True)
class _Context:
    compiler_root: str
    repo_root: str
    plugin_root: str
    codex_overlays: List[str]
    release_version: str


def _context(*, needs_release: bool = True) -> _Context:
    plugin_root = os.environ.get("SYSTEM2_PLUGIN_ROOT") or os.path.join(
        _REPO_ROOT, "plugin"
    )
    release_version = ""  # The code-only bundle does not use a release version.
    if needs_release:
        try:
            _require_file(
                os.path.join(_REPO_ROOT, "VERSION"), "source VERSION", trusted_root=_REPO_ROOT,
            )
        except (OSError, ValueError):
            raise ValueError("Cannot read source VERSION: expected a regular file") from None
        release_version = _read_source_version(Path(_REPO_ROOT))
    return _Context(
        compiler_root=_COMPILER_ROOT,
        repo_root=_REPO_ROOT,
        plugin_root=os.path.abspath(plugin_root),
        codex_overlays=[os.path.join(_REPO_ROOT, r) for r in _CODEX_OVERLAY_RELPATHS],
        release_version=release_version,
    )


# Builders write deterministic artifact trees under dest_abs.

def _build_bundle(dest_abs: str, ctx: _Context) -> None:
    """Regenerate the vendored Claude bundle by wrapping build_bundle (unweakened)."""
    build_bundle.build_bundle(ctx.compiler_root, dest_abs)


def _plugin_graph_inputs(ctx: _Context):
    """Return only the canonical plugin files consumed by graph construction."""
    schema_path = os.path.join(ctx.plugin_root, "schemas", "overlay.schema.json")
    anchor_map_path = os.path.join(ctx.plugin_root, "schemas", "anchor-map.json")
    anchor_map = _read_json(anchor_map_path, trusted_root=ctx.plugin_root)
    inputs = [
        ("base/plugin_metadata", os.path.join(
            ctx.plugin_root, ".claude-plugin", "plugin.json"
        ), ctx.plugin_root),
        ("base/run_workflow", os.path.join(
            ctx.plugin_root, "skills", "run", "SKILL.md"
        ), ctx.plugin_root),
        ("base/deliberate_inquiry", os.path.join(
            ctx.plugin_root, "skills", "deliberate-inquiry", "SKILL.md"
        ), ctx.plugin_root),
        ("base/deliberate_interviewer", os.path.join(
            ctx.plugin_root, "agents", "deliberate-interviewer.md"
        ), ctx.plugin_root),
        ("base/schema/overlay", schema_path, ctx.plugin_root),
        ("base/schema/anchor_map", anchor_map_path, ctx.plugin_root),
    ]
    inputs.extend(
        (f"base/agent/{name}", os.path.join(
            ctx.plugin_root, "agents", f"{name}.md"
        ), ctx.plugin_root)
        for name in sorted(anchor_map.get("agents", {}))
    )
    inputs.extend(
        (f"base/allowlist/{role}", os.path.join(
            ctx.plugin_root, "allowlists", filename
        ), ctx.plugin_root)
        for role, filename in sorted(ir_build._ROLE_ALLOWLISTS.items())
    )
    return inputs


def _overlay_graph_inputs(index: int, overlay_path: str, ctx: _Context):
    """Return a manifest and only the overlay files it actually references."""
    manifest_path = os.path.join(overlay_path, "system2.overlay.json")
    try:
        manifest = _read_json(manifest_path, trusted_root=overlay_path)
    except FileNotFoundError:
        raise FileNotFoundError(
            f"provenance overlay manifest missing: {manifest_path}"
        ) from None

    references = []
    ir_manifest._collect_content_files_from_manifest(manifest, references)
    agents = manifest.get("contributions", {}).get("agents", {})
    for agent in agents.values():
        if not isinstance(agent, dict):
            continue
        for hook in agent.get("hooks", []):
            if isinstance(hook, dict) and isinstance(hook.get("command"), str):
                references.append(hook["command"])
    for reference in references:
        components = reference.replace("\\", "/").split("/")
        if os.path.isabs(reference) or ".." in components:
            continue  # Preserve validate_manifest's established diagnostics.
        try:
            _require_file(
                os.path.join(overlay_path, reference),
                "provenance overlay source",
                trusted_root=overlay_path,
            )
        except FileNotFoundError:
            pass  # Preserve validate_manifest's established missing-file diagnostic.

    validation = ir_manifest.validate_manifest(
        manifest,
        _read_json(
            os.path.join(ctx.plugin_root, "schemas", "overlay.schema.json"),
            trusted_root=ctx.plugin_root,
        ),
        overlay_path,
        _read_json(
            os.path.join(ctx.plugin_root, "schemas", "anchor-map.json"),
            trusted_root=ctx.plugin_root,
        ),
    )
    if not validation.valid:
        raise ValueError(
            f"invalid provenance overlay {overlay_path!r}: "
            + "; ".join(validation.errors)
        )

    prefix = f"overlay/{index:04d}"
    inputs = [(f"{prefix}/manifest", manifest_path, overlay_path)]
    normalized = {
        os.path.normpath(reference).replace(os.sep, "/"): reference
        for reference in references
    }
    inputs.extend(
        (
            f"{prefix}/reference/{label}",
            os.path.join(overlay_path, reference),
            overlay_path,
        )
        for label, reference in sorted(normalized.items())
    )
    return inputs


def _channel_compiler_template(ctx: _Context) -> str:
    return os.path.join(ctx.compiler_root, "tools", "templates", "channel_compiler.py.template")


def _monitor_hooks(channel: str) -> dict:
    folder = "compiler/system2_compiler/monitoring"
    handler = {"type": "command", "timeout": 5}
    if channel == "antigravity":
        # agy invokes a fixed command via sh or cmd.exe, with no OS override.
        # Preserve Python-only POSIX hosts. All event data stays on stdin.
        # The shell stays alive for ||. Pass its parent, not the transient sh PID.
        # cmd.exe passes a literal $PPID, ignored on Windows.
        handler["command"] = (f'node ./{folder}/launcher.cjs agy "$PPID" || '
                              f'python3 -ISB ./{folder}/hook.py agy "$PPID"')
        return {"system2-monitor": {
            "PreInvocation": [handler], "Stop": [handler],
            "PreToolUse": [{"matcher": "*", "hooks": [handler]}],
            "PostToolUse": [{"matcher": "*", "hooks": [handler]}],
        }}
    handler["command"] = f'python3 -ISB "${{PLUGIN_ROOT}}/{folder}/hook.py" codex'
    handler["commandWindows"] = f'node "${{PLUGIN_ROOT}}/{folder}/launcher.cjs" codex'
    return {"hooks": {name: [{"hooks": [handler]}] for name in (
        "UserPromptSubmit", "SubagentStart", "SubagentStop", "PreToolUse", "PostToolUse",
        "PermissionRequest", "PreModelRequest", "Stop", "Interrupt", "SessionEnd")}}


def _bundle_channel_compiler(dest: str, channel: str, ctx: _Context) -> None:
    """Ship the same compiler and base inputs the source CLI already uses."""
    root = os.path.join(dest, "compiler")
    build_bundle._copy_subtree(ctx.compiler_root, root)
    if channel in ("codex", "antigravity"):
        # Package-owned hooks only. Workspace composition never emits executable hooks.
        target = Path(dest, "hooks", "hooks.json") if channel == "codex" else Path(dest, "hooks.json")
        target.parent.mkdir(exist_ok=True)
        target.write_text(json.dumps(_monitor_hooks(channel), indent=2) + "\n", encoding="utf-8")
    for _label, source, _trusted_root in _plugin_graph_inputs(ctx):
        _require_file(source, "bundled workflow input", trusted_root=ctx.plugin_root)
        path = os.path.join(root, "base", os.path.relpath(source, ctx.plugin_root))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        shutil.copyfile(source, path)
    base_manifest = os.path.join(root, "base", ".claude-plugin", "plugin.json")
    surface = "compiler/base/.claude-plugin/plugin.json"
    metadata = _read_release_json(base_manifest, trusted_root=dest, surface=surface)
    _stamp_manifest_version(base_manifest, metadata, metadata, ctx.release_version, surface=surface)
    template = _channel_compiler_template(ctx)
    _require_file(template, "bundled compiler entry point", trusted_root=ctx.compiler_root)
    with open(template, encoding="utf-8") as stream:
        entrypoint = stream.read().replace("__CHANNEL__", channel)
    with open(os.path.join(root, "run.py"), "w", encoding="utf-8") as stream:
        stream.write(entrypoint)
    license_path = os.path.join(_REPO_ROOT, "LICENSE")
    _require_file(license_path, "bundled compiler license", trusted_root=_REPO_ROOT)
    shutil.copyfile(license_path, os.path.join(root, "LICENSE"))


def _distribution_inputs(channel: str, ctx: _Context):
    """Return stable labels for every effective producer input of *channel*."""
    package_root = os.path.join(ctx.compiler_root, "system2_compiler")
    backend_root = os.path.join(package_root, "backends")
    inputs = _plugin_graph_inputs(ctx) + [
        ("package/compiler", package_root, ctx.compiler_root),
        ("package/entrypoint", _channel_compiler_template(ctx), ctx.compiler_root),
        # Both channels use the release metadata decoder in the Pi builder.
        ("package/pi_builder", os.path.join(
            ctx.compiler_root, "tools", "build_pi_package.py"
        ), ctx.compiler_root),
        ("metadata/license", os.path.join(_REPO_ROOT, "LICENSE"), _REPO_ROOT),
        ("metadata/source_version", os.path.join(_REPO_ROOT, "VERSION"), _REPO_ROOT),
        ("lowering/ir", os.path.join(package_root, "ir"), ctx.compiler_root),
        ("lowering/system2_compiler_init", os.path.join(
            package_root, "__init__.py"
        ), ctx.compiler_root),
        ("backend/base", os.path.join(backend_root, "base.py"), ctx.compiler_root),
        ("backend/degradation", os.path.join(
            backend_root, "_degradation.py"
        ), ctx.compiler_root),
        ("backend/generated", os.path.join(
            backend_root, "_generated.py"
        ), ctx.compiler_root),
        ("backend/guidance", os.path.join(
            backend_root, "_guidance.py"
        ), ctx.compiler_root),
        ("backend/yaml", os.path.join(backend_root, "_yaml.py"), ctx.compiler_root),
        ("generator/regen_all", os.path.join(
            ctx.compiler_root, "tools", "regen_all.py"
        ), ctx.compiler_root),
        ("generator/provenance", os.path.join(
            ctx.compiler_root, "tools", "_provenance.py"
        ), ctx.compiler_root),
        ("generator/build_bundle_helpers", os.path.join(
            ctx.compiler_root, "tools", "build_bundle.py"
        ), ctx.compiler_root),
        ("metadata/channel_version", os.path.join(
            package_root, "channel_version.py"
        ), ctx.compiler_root),
        ("metadata/compiler_project", os.path.join(
            ctx.compiler_root, "pyproject.toml"
        ), ctx.compiler_root),
    ]
    if channel == "codex":
        inputs.extend([
            ("backend/codex", os.path.join(
                backend_root, "codex.py"
            ), ctx.compiler_root),
            ("backend/capabilities/codex", os.path.join(
                backend_root, "capabilities", "codex.json"
            ), ctx.compiler_root),
        ])
        for index, overlay in enumerate(ctx.codex_overlays):
            inputs.extend(_overlay_graph_inputs(index, overlay, ctx))
    elif channel == "pi":
        inputs.extend([
            ("backend/pi", os.path.join(
                backend_root, "pi.py"
            ), ctx.compiler_root),
            ("backend/capabilities/pi", os.path.join(
                backend_root, "capabilities", "pi.json"
            ), ctx.compiler_root),
            ("package/pi_templates", os.path.join(
                ctx.compiler_root, "tools", "templates"
            ), ctx.compiler_root),
        ])
    elif channel == "antigravity":
        inputs.extend([
            ("backend/antigravity", os.path.join(
                backend_root, "antigravity.py"
            ), ctx.compiler_root),
            ("backend/capabilities/antigravity", os.path.join(
                backend_root, "capabilities", "antigravity.json"
            ), ctx.compiler_root),
        ])
    else:
        raise ValueError(f"unknown distribution channel: {channel!r}")
    return inputs


def _require_channel_version(surface: str, emitted_version: object, expected: str) -> None:
    """Reject generated channel metadata that diverges from the authority."""
    if emitted_version != expected:
        raise ValueError(f"Channel version mismatch: {surface}")


def _compose_release(ctx: _Context, overlays: List[str], dest: str, channel: str) -> ir.System2Graph:
    surface = ".claude-plugin/plugin.json"
    _read_release_json(
        os.path.join(ctx.plugin_root, surface), trusted_root=ctx.plugin_root, surface=surface,
    )
    result = ir.compose(ctx.plugin_root, overlays, dest)
    graph = result.graph
    if graph is None:
        raise ValueError(f"{channel} compose refused")
    if graph.system2_version == "unknown":
        raise ValueError(f"{channel} release requires valid base plugin metadata")
    if graph.system2_version != ctx.release_version:
        graph = replace(graph, system2_version=ctx.release_version)
    return graph


def _build_codex(dest_abs: str, ctx: _Context) -> None:
    """Regenerate the Codex plugin tree + lock + PROVENANCE.json under *dest_abs*."""
    if os.path.isdir(dest_abs):
        shutil.rmtree(dest_abs)
    os.makedirs(dest_abs, exist_ok=True)

    graph = _compose_release(ctx, ctx.codex_overlays, dest_abs, "codex")
    backend = CodexBackend(overlay_sources=ctx.codex_overlays)
    backend.emit(graph, dest_abs)
    surface = "system2.codex.lock.json"
    lock = _read_release_json(backend.lock_path(dest_abs), trusted_root=dest_abs, surface=surface)
    _require_channel_version(surface, lock.get(backend.version_key), ctx.release_version)
    surface = ".codex-plugin/plugin.json"
    manifest = _read_release_json(os.path.join(dest_abs, surface), trusted_root=dest_abs, surface=surface)
    _require_channel_version(surface, manifest.get("version"), ctx.release_version)
    _bundle_channel_compiler(dest_abs, "codex", ctx)
    _provenance.write_provenance(
        dest_abs,
        inputs=_distribution_inputs("codex", ctx),
        generator=GENERATOR,
        channel_version=ctx.release_version,
        compiler_root=ctx.compiler_root,
    )


def _build_pi(dest_abs: str, ctx: _Context) -> None:
    """Regenerate the Pi package + PROVENANCE.json."""
    with tempfile.TemporaryDirectory(prefix="pi-emit-") as staging:
        graph = _compose_release(ctx, [], staging, "pi")
        backend = PiBackend()
        backend.emit(graph, staging)
        surface = "system2.pi.lock.json"
        lock = _read_release_json(backend.lock_path(staging), trusted_root=staging, surface=surface)
        _require_channel_version(surface, lock.get(backend.version_key), ctx.release_version)
        build_pi_package.build(
            staging, dest_abs, ctx.release_version,
            interviewer_contract=graph.inquiry.interviewer_contract,
        )
    surface = "package.json"
    package = _read_release_json(os.path.join(dest_abs, surface), trusted_root=dest_abs, surface=surface)
    _require_channel_version(surface, package.get("version"), ctx.release_version)
    _bundle_channel_compiler(dest_abs, "pi", ctx)
    reader = Path(dest_abs, "compiler", "auxiliary", "SKILL.md")
    reader.parent.mkdir()
    reader.write_bytes(PI_AUXILIARY_READER.encode("utf-8"))
    _provenance.write_provenance(
        dest_abs,
        inputs=_distribution_inputs("pi", ctx),
        generator=GENERATOR,
        channel_version=ctx.release_version,
        compiler_root=ctx.compiler_root,
    )


def _build_antigravity(dest_abs: str, ctx: _Context) -> None:
    """Regenerate the Antigravity plugin tree + lock + PROVENANCE.json under *dest_abs*."""
    if os.path.isdir(dest_abs):
        shutil.rmtree(dest_abs)
    os.makedirs(dest_abs, exist_ok=True)

    graph = _compose_release(ctx, [], dest_abs, "antigravity")
    backend = AntigravityBackend()
    backend.emit(graph, dest_abs)
    surface = "system2.antigravity.lock.json"
    lock = _read_release_json(backend.lock_path(dest_abs), trusted_root=dest_abs, surface=surface)
    _require_channel_version(surface, lock.get(backend.version_key), ctx.release_version)
    surface = "plugin.json"
    manifest = _read_release_json(os.path.join(dest_abs, surface), trusted_root=dest_abs, surface=surface)
    _require_channel_version(surface, manifest.get("version"), ctx.release_version)
    _bundle_channel_compiler(dest_abs, "antigravity", ctx)
    _provenance.write_provenance(
        dest_abs,
        inputs=_distribution_inputs("antigravity", ctx),
        generator=GENERATOR,
        channel_version=ctx.release_version,
        compiler_root=ctx.compiler_root,
    )


@dataclass(frozen=True)
class _Artifact:
    name: str
    dest_rel: str        # dir the builder writes into, relative to repo_root
    content_rel: str     # subpath under dest_rel that IS the artifact tree ("" = all)
    builder: Callable[[str, _Context], None]
    # Bundle manifests contain volatile metadata, so compare their source hash.
    bundle_oracle: bool = False


REGISTRY: List[_Artifact] = [
    _Artifact("antigravity", os.path.join("distributions", "antigravity"), "",
              _build_antigravity),
    _Artifact("codex", os.path.join("distributions", "codex"), "",
              _build_codex),
    _Artifact("pi", os.path.join("distributions", "pi"), "",
              _build_pi),
    _Artifact("bundle", os.path.join("plugin", "scripts"), "_system2_compiler",
              _build_bundle, bundle_oracle=True),
]


def stale_message(artifact: str) -> str:
    """Name the stale artifact and its regeneration command."""
    return f"{artifact} is stale: regenerate via {_REGEN_COMMAND}"


def _read_json(path: str, *, trusted_root=None) -> dict:
    trusted_root = os.path.abspath(trusted_root or os.path.dirname(path))
    _require_file(path, "JSON file", trusted_root=trusted_root)
    with open(path, "r", encoding="utf-8") as fh:
        payload = json.load(fh)
    if not isinstance(payload, dict):
        raise ValueError("Expected a JSON object")
    return payload


def _read_release_json(path: str, *, trusted_root: str, surface: str) -> dict:
    try:
        _require_file(path, "release metadata", trusted_root=trusted_root)
        return build_pi_package._decode_release_json(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        raise ValueError(f"Invalid release metadata: {surface}") from None


def _stamp_manifest_version(path: str, payload: dict, entry: dict, version: str, *, surface: str) -> None:
    if not isinstance(entry.get("version"), str):
        raise ValueError(f"Invalid release version field: {surface}")
    if entry["version"] == version:
        return
    entry["version"] = version
    # Reparse the edit to verify that only the structurally selected field changed.
    try:
        text = Path(path).read_bytes().decode("utf-8")
        decoder = json.JSONDecoder()
        for token in re.finditer(r'"(?:[^"\\]|\\.)*"', text):
            if json.loads(token.group()) != "version":
                continue
            separator = re.match(r'\s*:\s*(?=")', text[token.end():])
            if separator is None:
                continue
            start = token.end() + separator.end()
            _, end = decoder.raw_decode(text, start)
            updated = text[:start] + json.dumps(version) + text[end:]
            if build_pi_package._decode_release_json(updated) == payload:
                break
        else:
            raise ValueError
    except (OSError, ValueError, RecursionError):
        raise ValueError(f"Cannot validate manifest edit: {surface}") from None

    try:
        mode = os.lstat(path).st_mode
        if not stat.S_ISREG(mode):
            raise ValueError
        with tempfile.NamedTemporaryFile(dir=os.path.dirname(path), delete=False) as stream:
            temp = Path(stream.name)
            try:
                stream.write(updated.encode("utf-8"))
                stream.close()
                os.chmod(temp, mode & 0o777)
                os.replace(temp, path)
            finally:
                temp.unlink(missing_ok=True)
    except (OSError, ValueError):
        raise ValueError(f"Cannot replace release manifest: {surface}") from None


def _sync_repo_manifests(ctx: _Context, *, check: bool) -> None:
    updates = []
    for relative, identity in _REPO_MANIFESTS:
        path = os.path.join(ctx.repo_root, relative)
        payload = _read_release_json(path, trusted_root=ctx.repo_root, surface=relative)
        entry = payload
        if relative == ".claude-plugin/marketplace.json":
            plugins = payload.get("plugins")
            if not isinstance(plugins, list) or not all(isinstance(item, dict) for item in plugins):
                raise ValueError(f"Invalid plugin list in {relative}")
            entries = [item for item in plugins if item.get("name") == identity]
            if len(entries) != 1 or entries[0].get("source") != "./plugin":
                raise ValueError(f"Invalid System2 entry identity in {relative}")
            entry = entries[0]
        elif entry.get("name") != identity:
            raise ValueError(f"Invalid release manifest identity: {relative}")
        if not isinstance(entry.get("version"), str):
            raise ValueError(f"Invalid release version field: {relative}")
        if entry["version"] != ctx.release_version:
            if check:
                raise ValueError(stale_message(relative))
            updates.append((path, payload, entry, relative))
    for path, payload, entry, relative in updates:
        _stamp_manifest_version(path, payload, entry, ctx.release_version, surface=relative)


# check tree comparison

def _path_mode(path: str, description: str, trusted_root: str) -> int:
    """Return ``path``'s no-follow mode after validating components below root."""
    path = os.path.abspath(path)
    trusted_root = os.path.abspath(trusted_root)
    try:
        if os.path.commonpath((trusted_root, path)) != trusted_root:
            raise ValueError(f"{description} escapes trusted root: {path}")
    except ValueError:
        raise ValueError(f"{description} escapes trusted root: {path}") from None

    relative = os.path.relpath(path, trusted_root)
    components = [] if relative == os.curdir else relative.split(os.sep)
    current = trusted_root
    try:
        if components:
            root_mode = os.lstat(current).st_mode
            if not stat.S_ISDIR(root_mode):
                raise ValueError(
                    f"{description} trusted root has an invalid file type: {current}"
                )
        for index, component in enumerate(components):
            current = os.path.join(current, component)
            mode = os.lstat(current).st_mode
            if index < len(components) - 1 and not stat.S_ISDIR(mode):
                raise ValueError(
                    f"{description} has an invalid ancestor file type: {current}"
                )
        return os.lstat(path).st_mode if not components else mode
    except FileNotFoundError:
        raise FileNotFoundError(f"{description} missing: {current}") from None


def _require_type(
    path: str, predicate, description: str, *, trusted_root: str
) -> None:
    """Reject links, special files, and invalid ancestors without dereferencing."""
    if not predicate(_path_mode(path, description, trusted_root)):
        raise ValueError(f"{description} has an invalid file type: {path}")


def _require_file(path: str, description: str, *, trusted_root: str) -> None:
    _require_type(path, stat.S_ISREG, description, trusted_root=trusted_root)


def _require_directory(path: str, description: str, *, trusted_root: str) -> None:
    _require_type(path, stat.S_ISDIR, description, trusted_root=trusted_root)


def _is_regular_directory(path: str, *, trusted_root=None) -> bool:
    try:
        _require_directory(
            path, "artifact root", trusted_root=trusted_root or path
        )
    except (OSError, ValueError):
        return False
    return True


def _relfiles(root: str, *, trusted_root=None):
    """Return the set of POSIX relpaths under *root*, excluding build/test detritus."""
    root = os.path.abspath(root)
    trusted_root = os.path.abspath(trusted_root or root)
    _require_directory(root, "artifact root", trusted_root=trusted_root)
    out = set()
    for dirpath, dirnames, filenames in os.walk(root):
        _require_directory(
            dirpath, "artifact directory", trusted_root=trusted_root
        )
        retained = []
        for dirname in sorted(dirnames):
            child = os.path.join(dirpath, dirname)
            _require_directory(
                child, "artifact directory", trusted_root=trusted_root
            )
            if dirname not in _WALK_EXCLUDE_DIRS:
                retained.append(dirname)
        dirnames[:] = retained
        for fn in sorted(filenames):
            abspath = os.path.join(dirpath, fn)
            _require_file(abspath, "artifact file", trusted_root=trusted_root)
            if fn.endswith(".pyc"):
                continue
            out.add(os.path.relpath(abspath, root).replace(os.sep, "/"))
    return out


def _provenance_equivalent(
    committed_path: str,
    regen_path: str,
    *,
    committed_trusted_root: str,
    regen_trusted_root: str,
) -> bool:
    """Compare two provenance JSON files field-wise, ignoring volatile breadcrumbs."""
    a = _read_release_json(
        committed_path, trusted_root=committed_trusted_root, surface=_provenance.PROVENANCE_FILENAME,
    )
    b = _read_release_json(
        regen_path, trusted_root=regen_trusted_root, surface=_provenance.PROVENANCE_FILENAME,
    )
    strip = lambda d: {k: v for k, v in d.items() if k not in IGNORED_PROVENANCE_FIELDS}
    return strip(a) == strip(b)


def _bytes_equal(
    a: str, b: str, *, a_trusted_root: str, b_trusted_root: str
) -> bool:
    _require_file(a, "committed artifact", trusted_root=a_trusted_root)
    _require_file(b, "regenerated artifact", trusted_root=b_trusted_root)
    with open(a, "rb") as fa, open(b, "rb") as fb:
        return fa.read() == fb.read()


def _trees_match(
    committed_root: str,
    regen_root: str,
    *,
    committed_trusted_root=None,
    regen_trusted_root=None,
) -> bool:
    """Return True iff the two trees are byte-identical modulo provenance timestamps."""
    committed_trusted_root = committed_trusted_root or committed_root
    regen_trusted_root = regen_trusted_root or regen_root
    try:
        committed_files = _relfiles(
            committed_root, trusted_root=committed_trusted_root
        )
        regen_files = _relfiles(regen_root, trusted_root=regen_trusted_root)
        if committed_files != regen_files:
            return False
        for rel in committed_files:
            committed_path = os.path.join(committed_root, rel)
            regen_path = os.path.join(regen_root, rel)
            if os.path.basename(rel) in _PROVENANCE_FILENAMES:
                if not _provenance_equivalent(
                    committed_path,
                    regen_path,
                    committed_trusted_root=committed_trusted_root,
                    regen_trusted_root=regen_trusted_root,
                ):
                    return False
            elif not _bytes_equal(
                committed_path,
                regen_path,
                a_trusted_root=committed_trusted_root,
                b_trusted_root=regen_trusted_root,
            ):
                return False
    except (OSError, ValueError):
        return False
    return True


# Drivers

def _preflight(selected: List[_Artifact], ctx: _Context, *, sync_manifests: bool) -> None:
    """Validate registered write locations before manifest sync or any builder runs."""
    try:
        root = Path(ctx.repo_root).resolve(strict=True)
        root_info = Path(ctx.repo_root).lstat()
        if not stat.S_ISDIR(root_info.st_mode):
            raise ValueError
        root_chain = {(info.st_dev, info.st_ino) for info in (
            root_info, *(parent.stat() for parent in root.parents),
        )}
    except (OSError, ValueError, RuntimeError):
        raise ValueError("Invalid release layout: output root") from None

    alternate_roots = set()
    alternate_ancestors = set()
    inputs = []
    if any(not art.bundle_oracle for art in selected):
        inputs = [("plugin input", ctx.plugin_root)] + [
            ("Codex overlay input", path) for path in ctx.codex_overlays
        ]
    for surface, source in inputs:
        try:
            canonical_info = None
            if surface == "plugin input":
                try:
                    canonical_info = (root / "plugin").lstat()
                except FileNotFoundError:
                    pass
            physical = Path(source).resolve(strict=True)
            info = physical.stat()
            if not stat.S_ISDIR(info.st_mode):
                raise ValueError
            if (canonical_info is not None and stat.S_ISDIR(canonical_info.st_mode)
                    and os.path.samestat(canonical_info, info)):
                continue
            alternate_roots.add((info.st_dev, info.st_ino))
            for parent in physical.parents:
                info = parent.stat()
                alternate_ancestors.add((info.st_dev, info.st_ino))
        except (OSError, ValueError, RuntimeError):
            raise ValueError(f"Invalid release layout: {surface}") from None

    destinations = [(Path(art.dest_rel, art.content_rel), stat.S_ISDIR) for art in selected]
    if sync_manifests:
        destinations.extend((Path(relative), stat.S_ISREG) for relative, _ in _REPO_MANIFESTS)
    for relative, leaf_type in destinations:
        try:
            if relative.is_absolute() or not relative.parts or ".." in relative.parts:
                raise ValueError
            current = root
            # Compare directory identities as well as validating the physical walk;
            # alternate inputs need not use the same spelling as the checkout.
            if root_chain & alternate_roots:
                raise ValueError
            for index, component in enumerate(relative.parts, 1):
                current /= component
                is_leaf = index == len(relative.parts)
                try:
                    info = current.lstat()
                except FileNotFoundError:
                    if leaf_type is stat.S_ISREG:
                        raise
                    break  # Only directory destinations may have an absent suffix.
                predicate = leaf_type if is_leaf else stat.S_ISDIR
                identity = (info.st_dev, info.st_ino)
                if (not predicate(info.st_mode) or info.st_dev != root_info.st_dev
                        or identity in alternate_roots
                        or (is_leaf and identity in alternate_ancestors)):
                    raise ValueError
        except (OSError, ValueError):
            raise ValueError(f"Unsafe release destination: {relative.as_posix()}") from None


def _regen(selected: List[_Artifact], ctx: _Context) -> int:
    for art in selected:
        dest_abs = os.path.join(ctx.repo_root, art.dest_rel)
        art.builder(dest_abs, ctx)
        sys.stdout.write(f"regenerated {art.name} -> {art.dest_rel}\n")
    return 0


def _bundle_is_fresh(ctx: _Context, committed_root: str) -> bool:
    """Delegate bundle freshness to check_bundle_fresh.py's authoritative criterion."""
    sink = io.StringIO()
    with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
        rc = check_bundle_fresh.check_bundle_fresh(
            ctx.compiler_root,
            committed_root,
            compiler_trusted_root=ctx.compiler_root,
            target_trusted_root=ctx.repo_root,
        )
    return rc == 0


def _check(selected: List[_Artifact], ctx: _Context) -> int:
    for art in selected:
        committed_root = os.path.join(ctx.repo_root, art.dest_rel, art.content_rel)
        if not _is_regular_directory(
            committed_root, trusted_root=ctx.repo_root
        ):
            sys.stderr.write(f"{art.name}: no committed tree at {art.dest_rel} yet\n")
            return 1
        if art.bundle_oracle:
            if not _bundle_is_fresh(ctx, committed_root):
                sys.stderr.write(stale_message(art.name) + "\n")
                return 1
            sys.stdout.write(f"{art.name}: fresh\n")
            continue
        with tempfile.TemporaryDirectory(prefix=f"regen-{art.name}-") as tmp:
            dest_abs = os.path.join(tmp, art.name)
            art.builder(dest_abs, ctx)
            regen_root = os.path.join(dest_abs, art.content_rel)
            if (
                not _trees_match(
                    committed_root,
                    regen_root,
                    committed_trusted_root=ctx.repo_root,
                    regen_trusted_root=tmp,
                )
                or not _provenance.artifacts_match(
                    committed_root, trusted_root=ctx.repo_root
                )
                or not _provenance.artifacts_match(
                    regen_root, trusted_root=tmp
                )
            ):
                sys.stderr.write(stale_message(art.name) + "\n")
                return 1
        sys.stdout.write(f"{art.name}: fresh\n")
    return 0


def _select(only: Optional[str]) -> List[_Artifact]:
    if only is None:
        return list(REGISTRY)
    return [art for art in REGISTRY if art.name == only]


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Single regeneration entrypoint + freshness guard for every "
                    "committed generated artifact.",
    )
    parser.add_argument(
        "--check", action="store_true",
        help="Check committed trees for freshness without writing them; without --only, "
             "also check the repo release manifests.",
    )
    parser.add_argument(
        "--only", choices=[art.name for art in REGISTRY], default=None,
        help="Operate on just this artifact.",
    )
    args = parser.parse_args(argv)

    selected = _select(args.only)
    try:
        ctx = _context(needs_release=args.only != "bundle")
        if not args.check:
            _preflight(selected, ctx, sync_manifests=args.only is None)
        if args.only is None:
            _sync_repo_manifests(ctx, check=args.check)
        return _check(selected, ctx) if args.check else _regen(selected, ctx)
    except (OSError, ValueError) as exc:
        sys.stderr.write(f"Release preparation failed: {exc}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
