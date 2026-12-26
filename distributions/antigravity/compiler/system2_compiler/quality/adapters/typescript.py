"""TypeScript / JavaScript quality adapter respecting project config and workspace layout."""
from __future__ import annotations

import glob
import json
import os
from typing import Any, Dict, List, Optional, Tuple

from ..models import CheckDefinition, ToolIdentity
from .base import (
    AdapterDiscoveryResult,
    LanguageAdapter,
    WorkspaceUnit,
    resolve_executable,
    scope_prefix,
)

_ESLINT_CONFIGS = (
    "eslint.config.js",
    "eslint.config.mjs",
    "eslint.config.cjs",
    "eslint.config.ts",
    ".eslintrc",
    ".eslintrc.json",
    ".eslintrc.js",
    ".eslintrc.cjs",
    ".eslintrc.yml",
    ".eslintrc.yaml",
)

_BIOME_CONFIGS = ("biome.json", "biome.jsonc")

_PRETTIER_CONFIGS = (
    ".prettierrc",
    ".prettierrc.json",
    ".prettierrc.js",
    ".prettierrc.cjs",
    ".prettierrc.yml",
    ".prettierrc.yaml",
    "prettier.config.js",
    "prettier.config.cjs",
    "prettier.config.mjs",
)

_STRYKER_CONFIGS = (
    "stryker.config.json",
    "stryker.config.mjs",
    "stryker.config.js",
    "stryker.conf.json",
    "stryker.conf.mjs",
    "stryker.conf.js",
)

_DEFAULT_NPM_TEST_PLACEHOLDER = 'echo "Error: no test specified" && exit 1'


def _read_json_safe(path: str) -> Optional[Dict[str, Any]]:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _detect_package_manager(project_root: str, pkg: Optional[Dict[str, Any]]) -> str:
    if pkg and isinstance(pkg.get("packageManager"), str):
        pm_name = pkg["packageManager"].split("@", 1)[0].strip()
        if pm_name in ("pnpm", "yarn", "npm", "bun"):
            return pm_name
    if os.path.isfile(os.path.join(project_root, "pnpm-lock.yaml")):
        return "pnpm"
    if os.path.isfile(os.path.join(project_root, "yarn.lock")):
        return "yarn"
    if os.path.isfile(os.path.join(project_root, "bun.lockb")) or os.path.isfile(
        os.path.join(project_root, "bun.lock")
    ):
        return "bun"
    return "npm"


def _pm_run_cmd(pm: str, script: str) -> List[str]:
    if pm == "yarn":
        return ["yarn", script]
    if pm == "pnpm":
        return ["pnpm", "run", script]
    if pm == "bun":
        return ["bun", "run", script]
    return ["npm", "run", script]


def _node_bin_dirs(project_root: str, unit_root: str) -> List[str]:
    dirs: List[str] = []
    for base in (unit_root, project_root):
        candidate = os.path.join(base, "node_modules", ".bin")
        if os.path.isdir(candidate) and candidate not in dirs:
            dirs.append(candidate)
    return dirs


def _has_ts_or_js_files(root: str) -> Tuple[bool, bool]:
    """Return ``(has_ts, has_test_files)`` quickly."""
    has_ts = False
    has_tests = False
    skip = {".git", "node_modules", "dist", "build", "out", ".venv", "venv", "coverage"}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in sorted(dirnames) if d not in skip]
        for fn in sorted(filenames):
            lower = fn.lower()
            if lower.endswith((".ts", ".tsx", ".mts", ".cts")):
                has_ts = True
            if (
                ".test." in lower
                or ".spec." in lower
                or os.path.basename(dirpath) in ("test", "tests", "__tests__")
            ) and lower.endswith((".ts", ".tsx", ".mts", ".js", ".mjs", ".cjs")):
                has_tests = True
            if has_ts and has_tests:
                return True, True
    return has_ts, has_tests


def _expand_workspace_globs(project_root: str, pkg: Dict[str, Any]) -> List[str]:
    ws = pkg.get("workspaces")
    patterns: List[str] = []
    if isinstance(ws, list):
        patterns = [p for p in ws if isinstance(p, str)]
    elif isinstance(ws, dict) and isinstance(ws.get("packages"), list):
        patterns = [p for p in ws["packages"] if isinstance(p, str)]

    dirs: List[str] = []
    for pat in patterns:
        if pat.startswith("!"):
            continue
        for match in sorted(glob.glob(os.path.join(project_root, pat))):
            if os.path.isdir(match) and (
                os.path.isfile(os.path.join(match, "package.json"))
                or os.path.isfile(os.path.join(match, "tsconfig.json"))
            ):
                rel = os.path.relpath(match, project_root).replace(os.sep, "/")
                if rel not in dirs:
                    dirs.append(rel)
    return dirs


class TypeScriptAdapter(LanguageAdapter):
    """Discover TypeScript project checks respecting tsconfig, package scripts, and workspaces."""

    name = "typescript"

    def detect_workspaces(self, project_root: str) -> List[WorkspaceUnit]:
        root_abs = os.path.abspath(project_root)
        root_pkg_path = os.path.join(root_abs, "package.json")
        root_pkg = _read_json_safe(root_pkg_path) if os.path.isfile(root_pkg_path) else None
        pm = _detect_package_manager(root_abs, root_pkg)

        workspace_rels: List[str] = []
        if root_pkg:
            workspace_rels = _expand_workspace_globs(root_abs, root_pkg)

        units: List[WorkspaceUnit] = []
        candidate_scopes = workspace_rels if workspace_rels else ["."]
        # Also include root if it has its own tsconfig or scripts alongside workspaces.
        if workspace_rels and (
            os.path.isfile(os.path.join(root_abs, "tsconfig.json"))
            or (root_pkg and isinstance(root_pkg.get("scripts"), dict) and root_pkg["scripts"])
        ):
            candidate_scopes = ["."] + workspace_rels

        for scope in candidate_scopes:
            unit_root = root_abs if scope == "." else os.path.join(root_abs, scope)
            pkg_path = os.path.join(unit_root, "package.json")
            pkg = _read_json_safe(pkg_path) if os.path.isfile(pkg_path) else None
            has_tsconfig = os.path.isfile(os.path.join(unit_root, "tsconfig.json"))
            has_ts_files, has_tests = _has_ts_or_js_files(unit_root)
            has_ts_dep = False
            if pkg:
                for dep_key in ("dependencies", "devDependencies", "peerDependencies"):
                    deps = pkg.get(dep_key)
                    if isinstance(deps, dict) and "typescript" in deps:
                        has_ts_dep = True
            if not (has_tsconfig or has_ts_dep or has_ts_files):
                continue

            configs: List[str] = []
            for fn in ("package.json", "tsconfig.json", *_ESLINT_CONFIGS, *_BIOME_CONFIGS, *_PRETTIER_CONFIGS, *_STRYKER_CONFIGS):
                if os.path.isfile(os.path.join(unit_root, fn)):
                    rel = fn if scope == "." else f"{scope}/{fn}"
                    configs.append(rel)

            units.append(
                WorkspaceUnit(
                    language="typescript",
                    scope=scope,
                    root_abs=unit_root,
                    package_manager=pm,
                    config_files=configs,
                    metadata={
                        "has_tsconfig": has_tsconfig,
                        "has_tests": has_tests,
                        "package_name": (pkg or {}).get("name"),
                    },
                )
            )
        return units

    def discover(self, project_root: str) -> AdapterDiscoveryResult:
        root_abs = os.path.abspath(project_root)
        units = self.detect_workspaces(root_abs)
        result = AdapterDiscoveryResult(workspaces=units)
        if not units:
            return result

        for unit in units:
            self._discover_unit(root_abs, unit, result)
        return result

    def _discover_unit(
        self,
        project_root: str,
        unit: WorkspaceUnit,
        result: AdapterDiscoveryResult,
    ) -> None:
        unit_root = unit.root_abs
        bin_dirs = _node_bin_dirs(project_root, unit_root)
        prefix = scope_prefix("typescript", unit.scope)
        conflict_group = f"typescript:{unit.scope}"
        pm = unit.package_manager or "npm"

        pkg_path = os.path.join(unit_root, "package.json")
        pkg = _read_json_safe(pkg_path) or {}
        scripts = pkg.get("scripts") if isinstance(pkg.get("scripts"), dict) else {}

        tsconfig_exists = os.path.isfile(os.path.join(unit_root, "tsconfig.json"))
        tsc_bin = resolve_executable("tsc", bin_dirs)
        eslint_bin = resolve_executable("eslint", bin_dirs)
        biome_bin = resolve_executable("biome", bin_dirs)
        prettier_bin = resolve_executable("prettier", bin_dirs)
        stryker_bin = resolve_executable("stryker", bin_dirs)
        node_bin = resolve_executable("node", bin_dirs)

        # 1. Typecheck — ALWAYS respects tsconfig / project context (never isolated filenames!)
        typecheck_script = next(
            (name for name in ("typecheck", "type-check", "check-types", "tsc") if name in scripts),
            None,
        )
        if typecheck_script:
            result.checks.append(
                CheckDefinition(
                    id=f"{prefix}:typecheck",
                    purpose="typecheck",
                    language="typescript",
                    package_scope=unit.scope,
                    command=_pm_run_cmd(pm, typecheck_script),
                    working_dir=unit.scope,
                    config_files=[f for f in ("package.json", "tsconfig.json") if os.path.isfile(os.path.join(unit_root, f))],
                    tool=ToolIdentity(name="tsc", version_command=[tsc_bin, "--version"] if tsc_bin else None, executable=resolve_executable(pm, bin_dirs)),
                    enforcement="required",
                    tier="fast",
                    parser="tsc",
                )
            )
        elif tsconfig_exists:
            exe = tsc_bin or "tsc"
            result.checks.append(
                CheckDefinition(
                    id=f"{prefix}:typecheck",
                    purpose="typecheck",
                    language="typescript",
                    package_scope=unit.scope,
                    command=[exe, "--noEmit", "-p", "tsconfig.json"],
                    working_dir=unit.scope,
                    config_files=["tsconfig.json"],
                    tool=ToolIdentity(name="tsc", version_command=[exe, "--version"], executable=tsc_bin),
                    enforcement="required",
                    tier="fast",
                    parser="tsc",
                )
            )
        else:
            result.skipped_capabilities.append({
                "capability": f"{prefix}:typecheck",
                "status": "not_applicable",
                "reason": "No tsconfig.json or typecheck script found in package",
            })

        # 2. Lint (prefer established package.json script, then biome/eslint config)
        eslint_cfg = next((f for f in _ESLINT_CONFIGS if os.path.isfile(os.path.join(unit_root, f))), None)
        biome_cfg = next((f for f in _BIOME_CONFIGS if os.path.isfile(os.path.join(unit_root, f))), None)
        lint_script = "lint" if "lint" in scripts else None
        lint_fix_script = next((s for s in ("lint:fix", "fix") if s in scripts), None)

        if lint_script:
            result.checks.append(
                CheckDefinition(
                    id=f"{prefix}:lint",
                    purpose="lint",
                    language="typescript",
                    package_scope=unit.scope,
                    command=_pm_run_cmd(pm, lint_script),
                    fix_command=_pm_run_cmd(pm, lint_fix_script) if lint_fix_script else None,
                    working_dir=unit.scope,
                    config_files=[f for f in ("package.json", eslint_cfg, biome_cfg) if f and os.path.isfile(os.path.join(unit_root, f))],
                    tool=ToolIdentity(name=pm, version_command=[pm, "--version"], executable=resolve_executable(pm, bin_dirs)),
                    enforcement="required",
                    tier="fast",
                    parser="eslint" if "eslint" in str(scripts.get(lint_script, "")).lower() else "generic",
                    write_conflict_group=conflict_group,
                )
            )
        elif biome_cfg:
            exe = biome_bin or "biome"
            result.checks.append(
                CheckDefinition(
                    id=f"{prefix}:biome",
                    purpose="lint",
                    language="typescript",
                    package_scope=unit.scope,
                    command=[exe, "check", "."],
                    fix_command=[exe, "check", "--write", "."],
                    working_dir=unit.scope,
                    config_files=[biome_cfg],
                    tool=ToolIdentity(name="biome", version_command=[exe, "--version"], executable=biome_bin),
                    enforcement="required",
                    tier="fast",
                    parser="generic",
                    write_conflict_group=conflict_group,
                )
            )
        elif eslint_cfg:
            exe = eslint_bin or "eslint"
            result.checks.append(
                CheckDefinition(
                    id=f"{prefix}:eslint",
                    purpose="lint",
                    language="typescript",
                    package_scope=unit.scope,
                    command=[exe, "--format", "json", "."],
                    fix_command=[exe, "--fix", "."],
                    working_dir=unit.scope,
                    config_files=[eslint_cfg],
                    tool=ToolIdentity(name="eslint", version_command=[exe, "--version"], executable=eslint_bin),
                    enforcement="required",
                    tier="fast",
                    parser="eslint",
                    write_conflict_group=conflict_group,
                )
            )
        else:
            result.skipped_capabilities.append({
                "capability": f"{prefix}:lint",
                "status": "not_applicable",
                "reason": "No lint script, ESLint config, or Biome config detected",
            })

        # 3. Format (respect existing formatter; never add competing formatter when biome is configured)
        prettier_cfg = next((f for f in _PRETTIER_CONFIGS if os.path.isfile(os.path.join(unit_root, f))), None)
        fmt_check_script = next((s for s in ("format:check", "fmt:check", "check:format") if s in scripts), None)
        fmt_fix_script = next((s for s in ("format", "fmt") if s in scripts), None)
        if fmt_check_script:
            result.checks.append(
                CheckDefinition(
                    id=f"{prefix}:format",
                    purpose="format",
                    language="typescript",
                    package_scope=unit.scope,
                    command=_pm_run_cmd(pm, fmt_check_script),
                    fix_command=_pm_run_cmd(pm, fmt_fix_script) if fmt_fix_script else None,
                    working_dir=unit.scope,
                    config_files=[f for f in ("package.json", prettier_cfg) if f],
                    tool=ToolIdentity(name=pm, version_command=[pm, "--version"], executable=resolve_executable(pm, bin_dirs)),
                    enforcement="required",
                    tier="fast",
                    parser="generic",
                    write_conflict_group=conflict_group,
                )
            )
        elif prettier_cfg and not biome_cfg:
            exe = prettier_bin or "prettier"
            result.checks.append(
                CheckDefinition(
                    id=f"{prefix}:format",
                    purpose="format",
                    language="typescript",
                    package_scope=unit.scope,
                    command=[exe, "--check", "."],
                    fix_command=[exe, "--write", "."],
                    working_dir=unit.scope,
                    config_files=[prettier_cfg],
                    tool=ToolIdentity(name="prettier", version_command=[exe, "--version"], executable=prettier_bin),
                    enforcement="required",
                    tier="fast",
                    parser="generic",
                    write_conflict_group=conflict_group,
                )
            )

        # 4. Tests (respect existing package.json test script or native test runner)
        test_script_val = str(scripts.get("test", "")).strip()
        if test_script_val and test_script_val != _DEFAULT_NPM_TEST_PLACEHOLDER:
            result.checks.append(
                CheckDefinition(
                    id=f"{prefix}:test",
                    purpose="test",
                    language="typescript",
                    package_scope=unit.scope,
                    command=_pm_run_cmd(pm, "test"),
                    working_dir=unit.scope,
                    config_files=["package.json"] if os.path.isfile(pkg_path) else [],
                    tool=ToolIdentity(name=pm, version_command=[pm, "--version"], executable=resolve_executable(pm, bin_dirs)),
                    enforcement="required",
                    tier="task",
                    parser="node-test" if "node --test" in test_script_val else "generic",
                )
            )
        elif unit.metadata.get("has_tests") and node_bin:
            result.checks.append(
                CheckDefinition(
                    id=f"{prefix}:test",
                    purpose="test",
                    language="typescript",
                    package_scope=unit.scope,
                    command=[node_bin, "--test"],
                    working_dir=unit.scope,
                    config_files=["package.json"] if os.path.isfile(pkg_path) else [],
                    tool=ToolIdentity(name="node", version_command=[node_bin, "--version"], executable=node_bin),
                    enforcement="required",
                    tier="task",
                    parser="node-test",
                )
            )
        else:
            result.skipped_capabilities.append({
                "capability": f"{prefix}:test",
                "status": "not_applicable",
                "reason": "No configured test script or test files detected",
            })

        # 5. Coverage (explicitly configured script only; never impose universal threshold)
        cov_script = next((s for s in ("test:coverage", "coverage") if s in scripts), None)
        if cov_script:
            result.checks.append(
                CheckDefinition(
                    id=f"{prefix}:coverage",
                    purpose="coverage",
                    language="typescript",
                    package_scope=unit.scope,
                    command=_pm_run_cmd(pm, cov_script),
                    working_dir=unit.scope,
                    config_files=["package.json"],
                    tool=ToolIdentity(name=pm, version_command=[pm, "--version"], executable=resolve_executable(pm, bin_dirs)),
                    enforcement="advisory",
                    tier="deep",
                    profile="coverage",
                    parser="generic",
                )
            )

        # 6. Mutation testing (StrykerJS or configured mutation script)
        stryker_cfg = next((f for f in _STRYKER_CONFIGS if os.path.isfile(os.path.join(unit_root, f))), None)
        mut_script = next((s for s in ("test:mutation", "mutate", "mutation") if s in scripts), None)
        if mut_script:
            result.checks.append(
                CheckDefinition(
                    id=f"{prefix}:mutation",
                    purpose="mutation",
                    language="typescript",
                    package_scope=unit.scope,
                    command=_pm_run_cmd(pm, mut_script),
                    working_dir=unit.scope,
                    config_files=[f for f in ("package.json", stryker_cfg) if f],
                    tool=ToolIdentity(name="stryker" if stryker_cfg else pm, version_command=[stryker_bin, "--version"] if stryker_bin else None, executable=resolve_executable(pm, bin_dirs)),
                    enforcement="advisory",
                    tier="deep",
                    profile="mutation",
                    timeout_seconds=300,
                    parser="stryker" if stryker_cfg else "mutation-json",
                    report_path="reports/mutation/mutation.json" if stryker_cfg else None,
                )
            )
        elif stryker_cfg:
            exe = stryker_bin or "stryker"
            result.checks.append(
                CheckDefinition(
                    id=f"{prefix}:stryker",
                    purpose="mutation",
                    language="typescript",
                    package_scope=unit.scope,
                    command=[exe, "run"],
                    working_dir=unit.scope,
                    config_files=[stryker_cfg],
                    tool=ToolIdentity(name="stryker", version_command=[exe, "--version"], executable=stryker_bin),
                    enforcement="advisory",
                    tier="deep",
                    profile="mutation",
                    timeout_seconds=300,
                    parser="stryker",
                    report_path="reports/mutation/mutation.json",
                )
            )
        else:
            result.skipped_capabilities.append({
                "capability": f"{prefix}:mutation",
                "status": "not_applicable",
                "reason": "No StrykerJS configuration or mutation script detected",
            })
