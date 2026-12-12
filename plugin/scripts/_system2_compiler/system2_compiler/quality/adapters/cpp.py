"""C++ quality adapter for configured CMake/CTest projects and native Clang quality tools."""
from __future__ import annotations

import json
import os
import re
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..evidence import is_ignored_output_dir
from ..models import CheckDefinition, ToolIdentity
from .base import (
    AdapterDiscoveryResult,
    LanguageAdapter,
    WorkspaceUnit,
    resolve_executable,
    scope_prefix,
)

_CPP_EXTENSIONS = frozenset({
    ".c",
    ".cc",
    ".cpp",
    ".cxx",
    ".h",
    ".hh",
    ".hpp",
    ".hxx",
    ".inl",
    ".ipp",
    ".tpp",
})

_CLANG_FORMAT_CONFIGS = (".clang-format", "_clang-format")
_CMAKE_PRESET_FILES = ("CMakePresets.json", "CMakeUserPresets.json")
_ENABLE_TESTING_RE = re.compile(r"(?i)\b(?:enable_testing\s*\(|include\s*\(\s*CTest\s*\))")
_MULTI_CONFIG_GENERATORS = (
    "Ninja Multi-Config",
    "Xcode",
    "Visual Studio",
)
_CACHE_SCAN_SKIP = frozenset({
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "CMakeFiles",
    ".gradle",
    "target",
})


def _read_text_safe(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def _is_within(child_abs: str, parent_abs: str) -> bool:
    try:
        common = os.path.commonpath([os.path.realpath(parent_abs), os.path.realpath(child_abs)])
        return common == os.path.realpath(parent_abs)
    except ValueError:
        return False


def _find_cpp_files(unit_root: str) -> List[str]:
    """Return sorted unit-relative POSIX paths for C/C++ sources and headers outside build dirs."""
    files: List[str] = []
    for dirpath, dirnames, filenames in os.walk(unit_root):
        rel_dir = os.path.relpath(dirpath, unit_root).replace(os.sep, "/")
        dirnames[:] = [
            d
            for d in sorted(dirnames)
            if not is_ignored_output_dir(dirpath, d, rel_dir)
            and not os.path.islink(os.path.join(dirpath, d))
        ]
        for fn in sorted(filenames):
            _, ext = os.path.splitext(fn)
            if ext.lower() not in _CPP_EXTENSIONS:
                continue
            abs_p = os.path.join(dirpath, fn)
            if os.path.islink(abs_p) or not os.path.isfile(abs_p):
                continue
            files.append(os.path.relpath(abs_p, unit_root).replace(os.sep, "/"))
    files.sort()
    return files


def _read_cmake_cache(cache_path: str) -> Dict[str, str]:
    values: Dict[str, str] = {}
    for raw in _read_text_safe(cache_path).splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("//") or "=" not in line:
            continue
        lhs, rhs = line.split("=", 1)
        key = lhs.split(":", 1)[0].strip()
        values[key] = rhs.strip()
    return values


def _find_configured_build_dirs(unit_root: str, max_depth: int = 3) -> List[str]:
    """Return sorted unit-relative POSIX paths of configured CMake build directories."""
    root_real = os.path.realpath(unit_root)
    found: List[str] = []

    for dirpath, dirnames, filenames in os.walk(unit_root):
        rel = os.path.relpath(dirpath, unit_root).replace(os.sep, "/")
        depth = 0 if rel == "." else len(rel.split("/"))
        if depth > 0 and "CMakeCache.txt" in filenames:
            cache = _read_cmake_cache(os.path.join(dirpath, "CMakeCache.txt"))
            home_dir = cache.get("CMAKE_HOME_DIRECTORY")
            if not home_dir or os.path.realpath(home_dir) == root_real:
                found.append(rel)
            dirnames[:] = []
            continue
        if depth >= max_depth:
            dirnames[:] = []
            continue
        dirnames[:] = [
            d
            for d in sorted(dirnames)
            if d not in _CACHE_SCAN_SKIP and not os.path.islink(os.path.join(dirpath, d))
        ]

    found.sort()
    return found


def _load_presets(unit_root: str) -> Tuple[Optional[Dict[str, List[Dict[str, Any]]]], Optional[str]]:
    """Load CMakePresets.json and CMakeUserPresets.json if present.

    Returns ``(presets_by_kind, error_message)``.
    """
    present = [
        os.path.join(unit_root, fn)
        for fn in _CMAKE_PRESET_FILES
        if os.path.isfile(os.path.join(unit_root, fn))
    ]
    if not present:
        return None, None

    merged: Dict[str, List[Dict[str, Any]]] = {
        "configurePresets": [],
        "buildPresets": [],
        "testPresets": [],
        "workflowPresets": [],
    }
    for path in present:
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, json.JSONDecodeError) as exc:
            return None, f"Malformed CMake presets file '{os.path.basename(path)}': {exc}"
        if not isinstance(data, dict):
            return None, f"Malformed CMake presets file '{os.path.basename(path)}': expected JSON object"
        for key in merged:
            items = data.get(key)
            if isinstance(items, list):
                for entry in items:
                    if isinstance(entry, dict) and isinstance(entry.get("name"), str):
                        merged[key].append(entry)
    return merged, None


def _resolve_preset_field(
    preset: Dict[str, Any],
    all_by_name: Dict[str, Dict[str, Any]],
    field: str,
    depth: int = 0,
) -> Any:
    if depth > 10:
        return None
    if field in preset and preset[field] is not None:
        return preset[field]
    inherits = preset.get("inherits")
    parents: List[str] = []
    if isinstance(inherits, str):
        parents = [inherits]
    elif isinstance(inherits, list):
        parents = [p for p in inherits if isinstance(p, str)]
    for parent_name in parents:
        parent = all_by_name.get(parent_name)
        if parent:
            val = _resolve_preset_field(parent, all_by_name, field, depth + 1)
            if val is not None:
                return val
    return None


def _expand_preset_binary_dir(
    unit_root: str,
    configure_preset: Dict[str, Any],
    all_cfg_by_name: Dict[str, Dict[str, Any]],
) -> Optional[str]:
    raw = _resolve_preset_field(configure_preset, all_cfg_by_name, "binaryDir")
    if not isinstance(raw, str) or not raw.strip():
        return None
    expanded = raw.replace("${sourceDir}", unit_root)
    expanded = expanded.replace("${sourceParentDir}", os.path.dirname(unit_root))
    expanded = expanded.replace("${sourceDirName}", os.path.basename(unit_root))
    expanded = expanded.replace("${presetName}", str(configure_preset.get("name") or ""))
    if "${" in expanded:
        return None
    abs_dir = expanded if os.path.isabs(expanded) else os.path.join(unit_root, expanded)
    try:
        rel = os.path.relpath(os.path.abspath(abs_dir), unit_root).replace(os.sep, "/")
    except ValueError:
        return None
    return rel


def _is_multi_config_generator(generator: Optional[str]) -> bool:
    if not generator:
        return False
    return any(generator.startswith(prefix) for prefix in _MULTI_CONFIG_GENERATORS)


def _ctest_enabled_in_project(unit_root: str, build_dir_rel: Optional[str]) -> bool:
    if build_dir_rel:
        if os.path.isfile(os.path.join(unit_root, build_dir_rel, "CTestTestfile.cmake")):
            return True
    cmake_lists = os.path.join(unit_root, "CMakeLists.txt")
    if os.path.isfile(cmake_lists):
        if _ENABLE_TESTING_RE.search(_read_text_safe(cmake_lists)):
            return True
    return False


def _test_preset_enforces_no_tests_error(
    test_preset_name: str,
    all_test_by_name: Dict[str, Dict[str, Any]],
) -> bool:
    preset = all_test_by_name.get(test_preset_name)
    if not preset:
        return False
    execution = _resolve_preset_field(preset, all_test_by_name, "execution")
    return isinstance(execution, dict) and execution.get("noTestsAction") == "error"


def _extract_compile_db_units(
    compile_db_abs: str, unit_root: str
) -> Tuple[Optional[List[str]], Optional[str]]:
    """Read translation units from compile_commands.json without guessing compiler flags."""
    try:
        with open(compile_db_abs, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        return None, f"Malformed compilation database '{compile_db_abs}': {exc}"
    if not isinstance(data, list):
        return None, f"Malformed compilation database '{compile_db_abs}': expected JSON array"

    tu_files: List[str] = []
    seen = set()
    for entry in data:
        if not isinstance(entry, dict):
            continue
        raw_file = entry.get("file")
        if not isinstance(raw_file, str) or not raw_file.strip():
            continue
        entry_dir = entry.get("directory")
        if os.path.isabs(raw_file):
            abs_file = os.path.abspath(raw_file)
        elif isinstance(entry_dir, str) and entry_dir:
            abs_file = os.path.abspath(os.path.join(entry_dir, raw_file))
        else:
            abs_file = os.path.abspath(os.path.join(unit_root, raw_file))
        if not os.path.isfile(abs_file) or not _is_within(abs_file, unit_root):
            continue
        rel = os.path.relpath(abs_file, unit_root).replace(os.sep, "/")
        # Skip generated sources inside build/output directories.
        parts = rel.split("/")
        in_ignored = False
        curr = unit_root
        for idx, part in enumerate(parts[:-1]):
            rel_parent = "/".join(parts[:idx]) if idx > 0 else "."
            if is_ignored_output_dir(curr, part, rel_parent):
                in_ignored = True
                break
            curr = os.path.join(curr, part)
        if in_ignored:
            continue
        if rel not in seen:
            seen.add(rel)
            tu_files.append(rel)

    tu_files.sort()
    return tu_files, None


class CppAdapter(LanguageAdapter):
    """Discover configured CMake/CTest projects and native Clang quality tools."""

    name = "cpp"

    def detect_workspaces(self, project_root: str) -> List[WorkspaceUnit]:
        root_abs = os.path.abspath(project_root)
        cmake_dirs: List[str] = []

        for dirpath, dirnames, filenames in os.walk(root_abs):
            rel_dir = os.path.relpath(dirpath, root_abs).replace(os.sep, "/")
            dirnames[:] = [
                d
                for d in sorted(dirnames)
                if not is_ignored_output_dir(dirpath, d, rel_dir)
                and not os.path.islink(os.path.join(dirpath, d))
            ]
            if "CMakeLists.txt" in filenames:
                cmake_dirs.append(dirpath)

        cmake_dirs.sort(key=lambda p: (len(os.path.relpath(p, root_abs).split(os.sep)), p))

        units: List[WorkspaceUnit] = []
        seen_roots: List[str] = []
        for dirpath in cmake_dirs:
            if any(_is_within(dirpath, prev) for prev in seen_roots):
                continue
            seen_roots.append(os.path.realpath(dirpath))
            rel_scope = os.path.relpath(dirpath, root_abs).replace(os.sep, "/")
            if rel_scope == "":
                rel_scope = "."
            configs = self._repo_configs(dirpath, rel_scope)
            units.append(
                WorkspaceUnit(
                    language="cpp",
                    scope=rel_scope,
                    root_abs=dirpath,
                    package_manager="cmake",
                    config_files=configs,
                    metadata={"has_cmake": True},
                )
            )

        # Also recognize a non-CMake repo that explicitly configures Clang quality tools
        # alongside C/C++ sources, while keeping build/test execution explicit via quality.json.
        if not units:
            has_clang_cfg = any(
                os.path.isfile(os.path.join(root_abs, fn))
                for fn in (*_CLANG_FORMAT_CONFIGS, ".clang-tidy")
            )
            if has_clang_cfg and _find_cpp_files(root_abs):
                units.append(
                    WorkspaceUnit(
                        language="cpp",
                        scope=".",
                        root_abs=root_abs,
                        package_manager="clang-tools",
                        config_files=self._repo_configs(root_abs, "."),
                        metadata={"has_cmake": False},
                    )
                )

        units.sort(key=lambda u: u.scope)
        return units

    def _repo_configs(self, unit_root: str, scope: str) -> List[str]:
        candidates = (
            "CMakeLists.txt",
            "CMakePresets.json",
            "CMakeUserPresets.json",
            "CTestConfig.cmake",
            ".clang-format",
            "_clang-format",
            ".clang-tidy",
            "compile_commands.json",
        )
        out: List[str] = []
        for fn in candidates:
            if os.path.isfile(os.path.join(unit_root, fn)):
                out.append(fn if scope == "." else f"{scope}/{fn}")
        return out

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
        prefix = scope_prefix("cpp", unit.scope)
        conflict_group = f"cpp:{unit.scope}"

        selected_build_dir: Optional[str] = None
        if unit.metadata.get("has_cmake"):
            selected_build_dir = self._discover_cmake_verify(unit, prefix, result)

        self._discover_clang_format(project_root, unit, prefix, conflict_group, result)
        self._discover_clang_tidy(project_root, unit, prefix, selected_build_dir, result)

    def _discover_cmake_verify(
        self,
        unit: WorkspaceUnit,
        prefix: str,
        result: AdapterDiscoveryResult,
    ) -> Optional[str]:
        unit_root = unit.root_abs
        cmake_bin = resolve_executable("cmake")
        ctest_bin = resolve_executable("ctest")
        cmake_exe = cmake_bin or "cmake"
        ctest_exe = ctest_bin or "ctest"

        base_configs = [
            fn
            for fn in ("CMakeLists.txt", "CMakePresets.json", "CMakeUserPresets.json", "CTestConfig.cmake")
            if os.path.isfile(os.path.join(unit_root, fn))
        ]
        cmake_tool = ToolIdentity(
            name="cmake",
            version_command=[cmake_exe, "--version"],
            executable=cmake_bin,
        )

        presets, preset_error = _load_presets(unit_root)
        if preset_error:
            result.warnings.append(preset_error)
            result.checks.append(
                CheckDefinition(
                    id=f"{prefix}:verify",
                    purpose="verify",
                    language="cpp",
                    package_scope=unit.scope,
                    command=[cmake_exe, "--build", "."],
                    working_dir=unit.scope,
                    config_files=base_configs,
                    tool=cmake_tool,
                    enforcement="required",
                    tier="task",
                    parser="command",
                    timeout_seconds=300,
                    metadata={
                        "diagnostic_granularity": "command",
                        "unresolved_status": "errored",
                        "unresolved_reason": preset_error,
                    },
                )
            )
            return None

        if presets is not None:
            return self._discover_cmake_from_presets(
                unit, prefix, presets, base_configs, cmake_exe, ctest_exe, cmake_tool, result
            )

        # No presets: look for an unambiguous existing configured CMake build directory.
        build_dirs = _find_configured_build_dirs(unit_root)
        if len(build_dirs) == 1:
            bdir = build_dirs[0]
            cache_path = os.path.join(unit_root, bdir, "CMakeCache.txt")
            cache = _read_cmake_cache(cache_path)
            config_types = [c.strip() for c in cache.get("CMAKE_CONFIGURATION_TYPES", "").split(";") if c.strip()]
            if len(config_types) > 1:
                reason = (
                    f"CMake build directory '{bdir}' uses a multi-config generator ({', '.join(config_types)}) "
                    f"without an established build configuration selection. Configure an explicit '{prefix}:verify' "
                    "check with --config in .system2/quality.json."
                )
                result.warnings.append(reason)
                result.checks.append(
                    CheckDefinition(
                        id=f"{prefix}:verify",
                        purpose="verify",
                        language="cpp",
                        package_scope=unit.scope,
                        command=[cmake_exe, "--build", bdir],
                        working_dir=unit.scope,
                        config_files=base_configs + [f"{bdir}/CMakeCache.txt"],
                        tool=cmake_tool,
                        enforcement="required",
                        tier="task",
                        parser="command",
                        timeout_seconds=300,
                        metadata={
                            "diagnostic_granularity": "command",
                            "unresolved_status": "unavailable",
                            "unresolved_reason": reason,
                        },
                    )
                )
                return bdir

            tests_applicable = _ctest_enabled_in_project(unit_root, bdir)
            cmd = [
                sys.executable,
                "-m",
                "system2_compiler.quality.cmake_runner",
                "--cmake-bin",
                cmake_exe,
                "--ctest-bin",
                ctest_exe,
                "--build-dir",
                bdir,
            ]
            if tests_applicable:
                cmd.append("--run-tests")
            else:
                result.skipped_capabilities.append({
                    "capability": f"{prefix}:test",
                    "status": "not_applicable",
                    "reason": (
                        "No CTest configuration (enable_testing()/include(CTest) or CTestTestfile.cmake) "
                        "detected in CMake project."
                    ),
                })

            check_cfgs = list(base_configs) + [f"{bdir}/CMakeCache.txt"]
            if os.path.isfile(os.path.join(unit_root, bdir, "CTestTestfile.cmake")):
                check_cfgs.append(f"{bdir}/CTestTestfile.cmake")

            result.checks.append(
                CheckDefinition(
                    id=f"{prefix}:verify" if tests_applicable else f"{prefix}:build",
                    purpose="verify" if tests_applicable else "build",
                    language="cpp",
                    package_scope=unit.scope,
                    command=cmd,
                    working_dir=unit.scope,
                    config_files=check_cfgs,
                    tool=cmake_tool,
                    enforcement="required",
                    tier="task",
                    parser="cmake-runner",
                    timeout_seconds=300,
                    metadata={
                        "diagnostic_granularity": "command",
                        "build_dir": bdir,
                        "tests_applicable": tests_applicable,
                    },
                )
            )
            return bdir

        if len(build_dirs) > 1:
            reason = (
                f"Multiple configured CMake build directories detected ({', '.join(build_dirs)}). "
                f"Configure an explicit '{prefix}:verify' check in .system2/quality.json to select the "
                "authoritative build directory, configuration, and test scope."
            )
        else:
            reason = (
                f"CMakeLists.txt detected at '{unit.scope}', but no configured CMake build directory "
                "(CMakeCache.txt) or CMakePresets.json was found. Configure a build directory or add an "
                f"explicit '{prefix}:verify' check in .system2/quality.json."
            )
        result.warnings.append(reason)
        result.checks.append(
            CheckDefinition(
                id=f"{prefix}:verify",
                purpose="verify",
                language="cpp",
                package_scope=unit.scope,
                command=[cmake_exe, "--build", "build"],
                working_dir=unit.scope,
                config_files=base_configs,
                tool=cmake_tool,
                enforcement="required",
                tier="task",
                parser="command",
                timeout_seconds=300,
                metadata={
                    "diagnostic_granularity": "command",
                    "unresolved_status": "unavailable",
                    "unresolved_reason": reason,
                },
            )
        )
        return None

    def _discover_cmake_from_presets(
        self,
        unit: WorkspaceUnit,
        prefix: str,
        presets: Dict[str, List[Dict[str, Any]]],
        base_configs: List[str],
        cmake_exe: str,
        ctest_exe: str,
        cmake_tool: ToolIdentity,
        result: AdapterDiscoveryResult,
    ) -> Optional[str]:
        unit_root = unit.root_abs
        all_cfg = {p["name"]: p for p in presets["configurePresets"]}
        all_bld = {p["name"]: p for p in presets["buildPresets"]}
        all_tst = {p["name"]: p for p in presets["testPresets"]}

        vis_wf = [p for p in presets["workflowPresets"] if not p.get("hidden")]
        vis_cfg = [p for p in presets["configurePresets"] if not p.get("hidden")]
        vis_bld = [p for p in presets["buildPresets"] if not p.get("hidden")]
        vis_tst = [p for p in presets["testPresets"] if not p.get("hidden")]

        def _unresolved(reason: str, binary_dir: Optional[str] = None) -> Optional[str]:
            result.warnings.append(reason)
            result.checks.append(
                CheckDefinition(
                    id=f"{prefix}:verify",
                    purpose="verify",
                    language="cpp",
                    package_scope=unit.scope,
                    command=[cmake_exe, "--workflow", "--preset", "<select-preset>"],
                    working_dir=unit.scope,
                    config_files=base_configs,
                    tool=cmake_tool,
                    enforcement="required",
                    tier="task",
                    parser="command",
                    timeout_seconds=300,
                    metadata={
                        "diagnostic_granularity": "command",
                        "unresolved_status": "unavailable",
                        "unresolved_reason": reason,
                    },
                )
            )
            return binary_dir

        # 1. Prefer an unambiguous native workflow preset.
        if len(vis_wf) > 1:
            names = ", ".join(sorted(p["name"] for p in vis_wf))
            return _unresolved(
                f"Multiple CMake workflow presets detected ({names}); select the authoritative preset "
                f"explicitly in .system2/quality.json (check id '{prefix}:verify')."
            )

        if len(vis_wf) == 1:
            wf = vis_wf[0]
            wf_name = wf["name"]
            raw_steps = wf.get("steps")
            if not isinstance(raw_steps, list) or not raw_steps:
                return _unresolved(
                    f"CMake workflow preset '{wf_name}' has no valid steps; "
                    f"configure an explicit '{prefix}:verify' check in .system2/quality.json."
                )

            steps: List[Tuple[str, str]] = []
            for item in raw_steps:
                if (
                    not isinstance(item, dict)
                    or not isinstance(item.get("type"), str)
                    or not item["type"].strip()
                    or not isinstance(item.get("name"), str)
                    or not item["name"].strip()
                ):
                    return _unresolved(
                        f"CMake workflow preset '{wf_name}' contains a malformed step entry; "
                        f"configure an explicit '{prefix}:verify' check in .system2/quality.json."
                    )
                steps.append((item["type"].strip(), item["name"].strip()))

            cfg_name = next((name for stype, name in steps if stype == "configure"), None)
            selected_bdir = (
                _expand_preset_binary_dir(unit_root, all_cfg[cfg_name], all_cfg)
                if cfg_name and cfg_name in all_cfg
                else None
            )

            test_step_names = [name for stype, name in steps if stype == "test"]
            tests_missing_error = [
                name
                for name in test_step_names
                if not _test_preset_enforces_no_tests_error(name, all_tst)
            ]

            # Prefer executing the native workflow intact whenever there are no test steps
            # or every test step natively enforces execution.noTestsAction: "error".
            if not tests_missing_error:
                result.checks.append(
                    CheckDefinition(
                        id=f"{prefix}:verify",
                        purpose="verify",
                        language="cpp",
                        package_scope=unit.scope,
                        command=[cmake_exe, "--workflow", "--preset", wf_name],
                        working_dir=unit.scope,
                        config_files=base_configs,
                        tool=cmake_tool,
                        enforcement="required",
                        tier="task",
                        parser="command",
                        timeout_seconds=300,
                        metadata={
                            "diagnostic_granularity": "command",
                            "workflow_preset": wf_name,
                            "build_dir": selected_bdir,
                        },
                    )
                )
                return selected_bdir

            # One or more test steps lack noTestsAction: "error". Preserve every step in
            # original order through cmake_runner if all step types are supported; otherwise
            # report unresolved rather than silently running a shortened workflow.
            unsupported_types = sorted({
                stype for stype, _ in steps if stype not in ("configure", "build", "test")
            })
            if unsupported_types:
                return _unresolved(
                    f"CMake workflow preset '{wf_name}' includes step type(s) ({', '.join(unsupported_types)}) "
                    f"alongside test preset(s) without execution.noTestsAction='error' ({', '.join(tests_missing_error)}). "
                    "Set execution.noTestsAction to 'error' on those test preset(s) so the native workflow runs intact, "
                    f"or configure an explicit '{prefix}:verify' check in .system2/quality.json.",
                    binary_dir=selected_bdir,
                )

            cmd = [
                sys.executable,
                "-m",
                "system2_compiler.quality.cmake_runner",
                "--cmake-bin",
                cmake_exe,
                "--ctest-bin",
                ctest_exe,
            ]
            for stype, sname in steps:
                cmd.extend(["--step", f"{stype}:{sname}"])
            result.checks.append(
                CheckDefinition(
                    id=f"{prefix}:verify",
                    purpose="verify",
                    language="cpp",
                    package_scope=unit.scope,
                    command=cmd,
                    working_dir=unit.scope,
                    config_files=base_configs,
                    tool=cmake_tool,
                    enforcement="required",
                    tier="task",
                    parser="cmake-runner",
                    timeout_seconds=300,
                    metadata={
                        "diagnostic_granularity": "command",
                        "workflow_preset": wf_name,
                        "workflow_steps": [f"{stype}:{sname}" for stype, sname in steps],
                        "build_dir": selected_bdir,
                    },
                )
            )
            return selected_bdir

        # 2. No workflow presets: require a single unambiguous configure preset.
        if len(vis_cfg) > 1:
            names = ", ".join(sorted(p["name"] for p in vis_cfg))
            return _unresolved(
                f"Multiple CMake configure presets detected ({names}); select the authoritative preset "
                f"explicitly in .system2/quality.json (check id '{prefix}:verify')."
            )
        if len(vis_cfg) == 0:
            return _unresolved(
                f"CMakePresets.json at '{unit.scope}' has no non-hidden configure or workflow preset; "
                f"configure an explicit '{prefix}:verify' check in .system2/quality.json."
            )

        cfg = vis_cfg[0]
        cfg_name = cfg["name"]
        selected_bdir = _expand_preset_binary_dir(unit_root, cfg, all_cfg)
        matching_bld = [
            p for p in vis_bld
            if _resolve_preset_field(p, all_bld, "configurePreset") == cfg_name
        ]
        matching_tst = [
            p for p in vis_tst
            if _resolve_preset_field(p, all_tst, "configurePreset") == cfg_name
        ]
        if len(matching_bld) > 1:
            names = ", ".join(sorted(p["name"] for p in matching_bld))
            return _unresolved(
                f"Multiple CMake build presets match '{cfg_name}' ({names}); select one explicitly "
                f"in .system2/quality.json (check id '{prefix}:verify').",
                binary_dir=selected_bdir,
            )
        if len(matching_tst) > 1:
            names = ", ".join(sorted(p["name"] for p in matching_tst))
            return _unresolved(
                f"Multiple CMake test presets match '{cfg_name}' ({names}); select one explicitly "
                f"in .system2/quality.json (check id '{prefix}:verify').",
                binary_dir=selected_bdir,
            )

        bld_preset = matching_bld[0] if matching_bld else None
        tst_preset = matching_tst[0] if matching_tst else None

        generator = _resolve_preset_field(cfg, all_cfg, "generator")
        is_multi_config = _is_multi_config_generator(generator)
        bld_config: Optional[str] = (
            _resolve_preset_field(bld_preset, all_bld, "configuration") if bld_preset else None
        )
        tst_config: Optional[str] = (
            _resolve_preset_field(tst_preset, all_tst, "configuration") if tst_preset else None
        )
        if is_multi_config and not bld_config:
            return _unresolved(
                f"Configure preset '{cfg_name}' uses multi-config generator '{generator}' without a "
                f"selected build configuration; configure an explicit '{prefix}:verify' check in .system2/quality.json.",
                binary_dir=selected_bdir,
            )

        if not bld_preset and not selected_bdir:
            return _unresolved(
                f"Configure preset '{cfg_name}' has no buildPreset and no resolvable binaryDir; "
                f"configure an explicit '{prefix}:verify' check in .system2/quality.json."
            )

        tests_applicable = bool(tst_preset) or _ctest_enabled_in_project(unit_root, selected_bdir)
        cmd = [
            sys.executable,
            "-m",
            "system2_compiler.quality.cmake_runner",
            "--cmake-bin",
            cmake_exe,
            "--ctest-bin",
            ctest_exe,
            "--configure-preset",
            cfg_name,
        ]
        if bld_preset:
            cmd.extend(["--build-preset", bld_preset["name"]])
        elif selected_bdir:
            cmd.extend(["--build-dir", selected_bdir])

        if tests_applicable:
            if tst_preset:
                cmd.extend(["--test-preset", tst_preset["name"]])
            elif selected_bdir:
                if "--build-dir" not in cmd:
                    cmd.extend(["--build-dir", selected_bdir])
            else:
                return _unresolved(
                    f"CMake tests are enabled for preset '{cfg_name}', but neither a testPreset nor a "
                    f"resolvable binaryDir was found; configure an explicit '{prefix}:verify' check in .system2/quality.json.",
                    binary_dir=selected_bdir,
                )
            # Carry the resolved multi-config build configuration to CTest without
            # overwriting an explicit configuration set on a testPreset.
            if is_multi_config and bld_config and not tst_config:
                cmd.extend(["--config", bld_config])
            cmd.append("--run-tests")
        else:
            result.skipped_capabilities.append({
                "capability": f"{prefix}:test",
                "status": "not_applicable",
                "reason": (
                    "No CTest configuration (enable_testing()/include(CTest), CTestTestfile.cmake, "
                    "or testPresets) detected in CMake project."
                ),
            })

        result.checks.append(
            CheckDefinition(
                id=f"{prefix}:verify" if tests_applicable else f"{prefix}:build",
                purpose="verify" if tests_applicable else "build",
                language="cpp",
                package_scope=unit.scope,
                command=cmd,
                working_dir=unit.scope,
                config_files=base_configs,
                tool=cmake_tool,
                enforcement="required",
                tier="task",
                parser="cmake-runner",
                timeout_seconds=300,
                metadata={
                    "diagnostic_granularity": "command",
                    "configure_preset": cfg_name,
                    "build_preset": bld_preset["name"] if bld_preset else None,
                    "test_preset": tst_preset["name"] if tst_preset else None,
                    "configuration": bld_config if is_multi_config else None,
                    "build_dir": selected_bdir,
                    "tests_applicable": tests_applicable,
                },
            )
        )
        return selected_bdir

    def _discover_clang_format(
        self,
        project_root: str,
        unit: WorkspaceUnit,
        prefix: str,
        conflict_group: str,
        result: AdapterDiscoveryResult,
    ) -> None:
        unit_root = unit.root_abs
        fmt_cfg = None
        for base in (unit_root, project_root):
            for fn in _CLANG_FORMAT_CONFIGS:
                cand = os.path.join(base, fn)
                if os.path.isfile(cand):
                    fmt_cfg = os.path.relpath(cand, project_root).replace(os.sep, "/")
                    break
            if fmt_cfg:
                break

        if not fmt_cfg:
            result.skipped_capabilities.append({
                "capability": f"{prefix}:clang-format",
                "status": "not_applicable",
                "reason": "No .clang-format or _clang-format configuration detected.",
            })
            return

        cpp_files = _find_cpp_files(unit_root)
        if not cpp_files:
            result.skipped_capabilities.append({
                "capability": f"{prefix}:clang-format",
                "status": "not_applicable",
                "reason": "No C/C++ source or header files found to format.",
            })
            return

        cf_bin = resolve_executable("clang-format")
        cf_exe = cf_bin or "clang-format"
        result.checks.append(
            CheckDefinition(
                id=f"{prefix}:clang-format",
                purpose="format",
                language="cpp",
                package_scope=unit.scope,
                command=[cf_exe, "--dry-run", "--Werror", "--style=file", *cpp_files],
                fix_command=[cf_exe, "-i", "--style=file", *cpp_files],
                working_dir=unit.scope,
                config_files=[fmt_cfg],
                tool=ToolIdentity(
                    name="clang-format",
                    version_command=[cf_exe, "--version"],
                    executable=cf_bin,
                ),
                enforcement="required",
                tier="fast",
                parser="command",
                write_conflict_group=conflict_group,
                metadata={"diagnostic_granularity": "command"},
            )
        )

    def _discover_clang_tidy(
        self,
        project_root: str,
        unit: WorkspaceUnit,
        prefix: str,
        selected_build_dir: Optional[str],
        result: AdapterDiscoveryResult,
    ) -> None:
        unit_root = unit.root_abs
        tidy_cfg = None
        for base in (unit_root, project_root):
            cand = os.path.join(base, ".clang-tidy")
            if os.path.isfile(cand):
                tidy_cfg = os.path.relpath(cand, project_root).replace(os.sep, "/")
                break

        if not tidy_cfg:
            result.skipped_capabilities.append({
                "capability": f"{prefix}:clang-tidy",
                "status": "not_applicable",
                "reason": "No .clang-tidy configuration detected.",
            })
            return

        ct_bin = resolve_executable("clang-tidy")
        ct_exe = ct_bin or "clang-tidy"
        tidy_tool = ToolIdentity(
            name="clang-tidy",
            version_command=[ct_exe, "--version"],
            executable=ct_bin,
        )

        # Locate an unambiguous real compilation database; never guess flags from filenames.
        compile_db_abs: Optional[str] = None
        compile_db_dir_rel: Optional[str] = None
        if selected_build_dir:
            cand = os.path.join(unit_root, selected_build_dir, "compile_commands.json")
            if os.path.isfile(cand):
                compile_db_abs = cand
                compile_db_dir_rel = selected_build_dir
        if compile_db_abs is None:
            root_cand = os.path.join(unit_root, "compile_commands.json")
            if os.path.isfile(root_cand):
                compile_db_abs = root_cand
                compile_db_dir_rel = "."

        if compile_db_abs is None or compile_db_dir_rel is None:
            reason = (
                "'.clang-tidy' is configured, but no unambiguous compile_commands.json was found. "
                "Generate a compilation database in the selected build directory "
                "(-DCMAKE_EXPORT_COMPILE_COMMANDS=ON) or configure an explicit "
                f"'{prefix}:clang-tidy' check with compiler arguments in .system2/quality.json."
            )
            result.warnings.append(reason)
            result.checks.append(
                CheckDefinition(
                    id=f"{prefix}:clang-tidy",
                    purpose="lint",
                    language="cpp",
                    package_scope=unit.scope,
                    command=[ct_exe, "-p", "build"],
                    working_dir=unit.scope,
                    config_files=[tidy_cfg],
                    tool=tidy_tool,
                    enforcement="required",
                    tier="fast",
                    parser="clang-tidy",
                    metadata={
                        "unresolved_status": "unavailable",
                        "unresolved_reason": reason,
                    },
                )
            )
            return

        compile_db_repo_rel = os.path.relpath(compile_db_abs, project_root).replace(os.sep, "/")
        tu_files, db_err = _extract_compile_db_units(compile_db_abs, unit_root)
        if db_err:
            result.warnings.append(db_err)
            result.checks.append(
                CheckDefinition(
                    id=f"{prefix}:clang-tidy",
                    purpose="lint",
                    language="cpp",
                    package_scope=unit.scope,
                    command=[ct_exe, "-p", compile_db_dir_rel],
                    working_dir=unit.scope,
                    config_files=[tidy_cfg, compile_db_repo_rel],
                    tool=tidy_tool,
                    enforcement="required",
                    tier="fast",
                    parser="clang-tidy",
                    metadata={
                        "unresolved_status": "errored",
                        "unresolved_reason": db_err,
                    },
                )
            )
            return

        if not tu_files:
            reason = (
                f"Compilation database '{compile_db_repo_rel}' contains no project translation units; "
                f"rebuild/configure CMake or configure an explicit '{prefix}:clang-tidy' check in .system2/quality.json."
            )
            result.warnings.append(reason)
            result.checks.append(
                CheckDefinition(
                    id=f"{prefix}:clang-tidy",
                    purpose="lint",
                    language="cpp",
                    package_scope=unit.scope,
                    command=[ct_exe, "-p", compile_db_dir_rel],
                    working_dir=unit.scope,
                    config_files=[tidy_cfg, compile_db_repo_rel],
                    tool=tidy_tool,
                    enforcement="required",
                    tier="fast",
                    parser="clang-tidy",
                    metadata={
                        "unresolved_status": "unavailable",
                        "unresolved_reason": reason,
                    },
                )
            )
            return

        result.checks.append(
            CheckDefinition(
                id=f"{prefix}:clang-tidy",
                purpose="lint",
                language="cpp",
                package_scope=unit.scope,
                command=[ct_exe, "-p", compile_db_dir_rel, *tu_files],
                working_dir=unit.scope,
                config_files=[tidy_cfg, compile_db_repo_rel],
                tool=tidy_tool,
                enforcement="required",
                tier="fast",
                parser="clang-tidy",
                timeout_seconds=180,
                metadata={"compile_commands": compile_db_repo_rel},
            )
        )
