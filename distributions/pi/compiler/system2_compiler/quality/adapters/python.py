"""Python quality adapter: discovers native Python tooling without forcing replacements."""
from __future__ import annotations

import ast
import io
import os
import re
import sys
import tokenize
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..models import CheckDefinition, ToolIdentity
from .base import (
    AdapterDiscoveryResult,
    LanguageAdapter,
    WorkspaceUnit,
    resolve_executable,
    scope_prefix,
)

_PY_CONFIG_FILES = (
    "pyproject.toml",
    "setup.cfg",
    "setup.py",
    "ruff.toml",
    ".ruff.toml",
    "mypy.ini",
    ".mypy.ini",
    "pyrightconfig.json",
    "pytest.ini",
    "tox.ini",
    ".coveragerc",
)

_SKIP_WALK_DIRS = frozenset({
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    "dist",
    "build",
    "out",
})


def _read_text_safe(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def _parse_pyproject_sections(pyproject_path: str) -> Dict[str, Any]:
    """Read pyproject.toml using tomllib on 3.11+ or lightweight section scan on 3.8-3.10."""
    text = _read_text_safe(pyproject_path)
    if not text:
        return {}
    try:
        import tomllib  # type: ignore[import-not-found]

        data = tomllib.loads(text)
        if isinstance(data, dict):
            return data
    except Exception:
        pass

    # Fallback for Python < 3.11: extract `[tool.<name>]` presence and simple keys.
    tool_map: Dict[str, Any] = {}
    for match in re.finditer(r"(?m)^\s*\[tool\.([A-Za-z0-9_-]+)(?:\.[^\]]+)?\]\s*$", text):
        tool_map.setdefault(match.group(1), {})
    return {"tool": tool_map}


def _tokenized_initializer_has_unittest_tests(text: str) -> bool:
    try:
        source = tokenize.untokenize(
            (
                token.type,
                "" if token.type in (tokenize.STRING, tokenize.COMMENT) else token.string,
            )
            for token in tokenize.generate_tokens(io.StringIO(text).readline)
        )
    except (IndentationError, tokenize.TokenError):
        return False

    if re.search(r"(?m)^def\s+load_tests\s*\(", source):
        return True

    unittest_names = {"unittest"}
    for match in re.finditer(
        r"(?m)^import\s+unittest(?:\s+as\s+(?P<alias>[A-Za-z_]\w*))?", source
    ):
        unittest_names.add(match.group("alias") or "unittest")

    testcase_names = set()
    for match in re.finditer(
        r"(?m)^from\s+unittest(?:\.case)?\s+import\s+(?P<names>[^\n]+)", source
    ):
        for item in match.group("names").strip("() ").split(","):
            parts = item.strip().split()
            if parts and parts[0] in ("TestCase", "*"):
                testcase_names.add(
                    parts[2] if len(parts) == 3 and parts[1] == "as" else "TestCase"
                )

    for match in re.finditer(
        r"(?ms)^class\s+[A-Za-z_]\w*(?:\s*\[[^\n]*\])?\s*\((?P<bases>.*?)\)\s*:",
        source,
    ):
        bases = match.group("bases")
        if any(
            re.search(rf"\b{re.escape(name)}\s*\.\s*TestCase\b", bases)
            for name in unittest_names
        ):
            return True
        if any(
            re.search(rf"\b{re.escape(name)}\b", bases)
            for name in testcase_names
        ):
            return True
    return False


def _initializer_has_unittest_tests(path: str) -> bool:
    text = _read_text_safe(path)
    if not text.strip():
        return False
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return _tokenized_initializer_has_unittest_tests(text)

    unittest_names = {"unittest"}
    testcase_names = set()
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "load_tests":
            return True
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "unittest":
                    unittest_names.add(alias.asname or alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module in ("unittest", "unittest.case"):
            for alias in node.names:
                if alias.name in ("TestCase", "*"):
                    testcase_names.add(alias.asname or "TestCase")

    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        for base in node.bases:
            if isinstance(base, ast.Name) and base.id in testcase_names:
                return True
            if (
                isinstance(base, ast.Attribute)
                and base.attr == "TestCase"
                and isinstance(base.value, ast.Name)
                and base.value.id in unittest_names
            ):
                return True
    return False


def _find_python_files(root: str, limit: int = 200) -> Tuple[List[str], List[str]]:
    """Return ``(source_files, test_files)`` relative to *root*."""
    sources: List[str] = []
    tests: List[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [
            d for d in sorted(dirnames)
            if d not in _SKIP_WALK_DIRS and not d.endswith(".egg-info")
        ]
        for fn in sorted(filenames):
            if not fn.endswith(".py"):
                continue
            rel = os.path.relpath(os.path.join(dirpath, fn), root).replace(os.sep, "/")
            parts = rel.split("/")
            in_test_dir = any(p in ("tests", "test") for p in parts[:-1])
            is_test = (
                fn.startswith("test_")
                or fn.endswith("_test.py")
                or (fn != "__init__.py" and in_test_dir)
                or (
                    fn == "__init__.py"
                    and in_test_dir
                    and _initializer_has_unittest_tests(os.path.join(dirpath, fn))
                )
            )
            if is_test:
                tests.append(rel)
            else:
                sources.append(rel)
            if len(sources) + len(tests) >= limit:
                return sources, tests
    return sources, tests


def _venv_bin_dirs(project_root: str, unit_root: str) -> List[str]:
    dirs: List[str] = []
    for base in (unit_root, project_root):
        for venv_name in (".venv", "venv"):
            for sub in ("bin", "Scripts"):
                candidate = os.path.join(base, venv_name, sub)
                if os.path.isdir(candidate) and candidate not in dirs:
                    dirs.append(candidate)
    return dirs


def _detect_package_manager(unit_root: str, project_root: str) -> str:
    for base in (unit_root, project_root):
        if os.path.isfile(os.path.join(base, "uv.lock")):
            return "uv"
        if os.path.isfile(os.path.join(base, "poetry.lock")):
            return "poetry"
        if os.path.isfile(os.path.join(base, "Pipfile.lock")):
            return "pipenv"
        if os.path.isfile(os.path.join(base, "pdm.lock")):
            return "pdm"
    return "pip/python"


def _detect_unittest_usage(unit_root: str, test_files: Sequence[str]) -> bool:
    for rel in test_files[:10]:
        if os.path.basename(rel) == "__init__.py":
            return True
        content = _read_text_safe(os.path.join(unit_root, rel))
        if "import unittest" in content or "from unittest" in content:
            return True
    return False


class PythonAdapter(LanguageAdapter):
    """Discover native Python lint, format, typecheck, test, coverage, and mutation checks."""

    name = "python"

    def detect_workspaces(self, project_root: str) -> List[WorkspaceUnit]:
        root_abs = os.path.abspath(project_root)
        configs = [
            fn for fn in _PY_CONFIG_FILES if os.path.isfile(os.path.join(root_abs, fn))
        ]
        sources, tests = _find_python_files(root_abs, limit=50)
        if not configs and not sources and not tests:
            return []

        return [
            WorkspaceUnit(
                language="python",
                scope=".",
                root_abs=root_abs,
                package_manager=_detect_package_manager(root_abs, root_abs),
                config_files=configs,
                metadata={
                    "source_file_count": len(sources),
                    "test_file_count": len(tests),
                },
            )
        ]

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
        bin_dirs = _venv_bin_dirs(project_root, unit_root)
        prefix = scope_prefix("python", unit.scope)
        conflict_group = f"python:{unit.scope}"

        pyproject_path = os.path.join(unit_root, "pyproject.toml")
        pyproject = _parse_pyproject_sections(pyproject_path) if os.path.isfile(pyproject_path) else {}
        tools_cfg = pyproject.get("tool") if isinstance(pyproject.get("tool"), dict) else {}

        has_ruff_cfg = (
            "ruff" in tools_cfg
            or os.path.isfile(os.path.join(unit_root, "ruff.toml"))
            or os.path.isfile(os.path.join(unit_root, ".ruff.toml"))
        )
        has_black_cfg = "black" in tools_cfg
        has_mypy_cfg = (
            "mypy" in tools_cfg
            or os.path.isfile(os.path.join(unit_root, "mypy.ini"))
            or os.path.isfile(os.path.join(unit_root, ".mypy.ini"))
            or "[mypy" in _read_text_safe(os.path.join(unit_root, "setup.cfg"))
        )
        has_pyright_cfg = (
            "pyright" in tools_cfg
            or os.path.isfile(os.path.join(unit_root, "pyrightconfig.json"))
        )
        has_pytest_cfg = (
            "pytest" in tools_cfg
            or os.path.isfile(os.path.join(unit_root, "pytest.ini"))
            or "[tool:pytest]" in _read_text_safe(os.path.join(unit_root, "setup.cfg"))
        )
        has_coverage_cfg = (
            "coverage" in tools_cfg
            or os.path.isfile(os.path.join(unit_root, ".coveragerc"))
        )
        has_mutmut_cfg = (
            "mutmut" in tools_cfg
            or "[mutmut]" in _read_text_safe(os.path.join(unit_root, "setup.cfg"))
        )

        ruff_bin = resolve_executable("ruff", bin_dirs)
        black_bin = resolve_executable("black", bin_dirs)
        mypy_bin = resolve_executable("mypy", bin_dirs)
        pyright_bin = resolve_executable("pyright", bin_dirs)
        pytest_bin = resolve_executable("pytest", bin_dirs)
        mutmut_bin = resolve_executable("mutmut", bin_dirs)
        python_bin = resolve_executable("python3", bin_dirs) or sys.executable

        # 1. Lint (ruff)
        if has_ruff_cfg or ruff_bin:
            ruff_configs = [
                f for f in ("ruff.toml", ".ruff.toml", "pyproject.toml")
                if os.path.isfile(os.path.join(unit_root, f))
            ]
            exe = ruff_bin or "ruff"
            result.checks.append(
                CheckDefinition(
                    id=f"{prefix}:ruff-check",
                    purpose="lint",
                    language="python",
                    package_scope=unit.scope,
                    command=[exe, "check", "--output-format", "json", "."],
                    fix_command=[exe, "check", "--fix", "."],
                    working_dir=unit.scope,
                    config_files=ruff_configs,
                    tool=ToolIdentity(name="ruff", version_command=[exe, "--version"], executable=ruff_bin),
                    enforcement="required" if has_ruff_cfg else "advisory",
                    tier="fast",
                    parser="ruff",
                    write_conflict_group=conflict_group,
                )
            )
        else:
            result.skipped_capabilities.append({
                "capability": f"{prefix}:lint",
                "status": "unavailable",
                "reason": "ruff is not configured or installed in this environment",
            })

        # 2. Format (never introduce competing formatters: preserve explicit Black config even when Ruff lints)
        if has_black_cfg:
            exe = black_bin or "black"
            result.checks.append(
                CheckDefinition(
                    id=f"{prefix}:format",
                    purpose="format",
                    language="python",
                    package_scope=unit.scope,
                    command=[exe, "--check", "."],
                    fix_command=[exe, "."],
                    working_dir=unit.scope,
                    config_files=["pyproject.toml"] if os.path.isfile(pyproject_path) else [],
                    tool=ToolIdentity(name="black", version_command=[exe, "--version"], executable=black_bin),
                    enforcement="required",
                    tier="fast",
                    parser="generic",
                    write_conflict_group=conflict_group,
                )
            )
        elif has_ruff_cfg or ruff_bin:
            exe = ruff_bin or "ruff"
            ruff_configs = [
                f for f in ("ruff.toml", ".ruff.toml", "pyproject.toml")
                if os.path.isfile(os.path.join(unit_root, f))
            ]
            result.checks.append(
                CheckDefinition(
                    id=f"{prefix}:format",
                    purpose="format",
                    language="python",
                    package_scope=unit.scope,
                    command=[exe, "format", "--check", "."],
                    fix_command=[exe, "format", "."],
                    working_dir=unit.scope,
                    config_files=ruff_configs,
                    tool=ToolIdentity(name="ruff", version_command=[exe, "--version"], executable=ruff_bin),
                    enforcement="required" if has_ruff_cfg else "advisory",
                    tier="fast",
                    parser="generic",
                    write_conflict_group=conflict_group,
                )
            )
        else:
            result.skipped_capabilities.append({
                "capability": f"{prefix}:format",
                "status": "unavailable",
                "reason": "No Python formatter (ruff/black) configured or installed",
            })

        # 3. Typecheck (mypy or pyright; respect configured tool)
        typecheck_added = False
        if has_mypy_cfg or (mypy_bin and not has_pyright_cfg):
            exe = mypy_bin or "mypy"
            mypy_configs = [
                f for f in ("mypy.ini", ".mypy.ini", "pyproject.toml", "setup.cfg")
                if os.path.isfile(os.path.join(unit_root, f))
            ]
            result.checks.append(
                CheckDefinition(
                    id=f"{prefix}:mypy",
                    purpose="typecheck",
                    language="python",
                    package_scope=unit.scope,
                    command=[exe, "--show-column-numbers", "--no-error-summary", "."],
                    working_dir=unit.scope,
                    config_files=mypy_configs,
                    tool=ToolIdentity(name="mypy", version_command=[exe, "--version"], executable=mypy_bin),
                    enforcement="required" if has_mypy_cfg else "advisory",
                    tier="fast",
                    parser="mypy",
                )
            )
            typecheck_added = True

        if has_pyright_cfg:
            exe = pyright_bin or "pyright"
            pyright_configs = [
                f for f in ("pyrightconfig.json", "pyproject.toml")
                if os.path.isfile(os.path.join(unit_root, f))
            ]
            result.checks.append(
                CheckDefinition(
                    id=f"{prefix}:pyright",
                    purpose="typecheck",
                    language="python",
                    package_scope=unit.scope,
                    command=[exe, "--outputjson"],
                    working_dir=unit.scope,
                    config_files=pyright_configs,
                    tool=ToolIdentity(name="pyright", version_command=[exe, "--version"], executable=pyright_bin),
                    enforcement="required",
                    tier="fast",
                    parser="pyright",
                )
            )
            typecheck_added = True

        if not typecheck_added:
            result.skipped_capabilities.append({
                "capability": f"{prefix}:typecheck",
                "status": "unavailable",
                "reason": "No Python typechecker (mypy/pyright) configured or installed",
            })

        # 4. Tests (respect existing test framework: pytest vs unittest)
        sources, tests = _find_python_files(unit_root, limit=200)
        test_cmd_for_mutation: Optional[List[str]] = None
        if tests or has_pytest_cfg:
            if has_pytest_cfg or (pytest_bin and not _detect_unittest_usage(unit_root, tests)):
                exe = pytest_bin or "pytest"
                pytest_configs = [
                    f for f in ("pytest.ini", "pyproject.toml", "setup.cfg")
                    if os.path.isfile(os.path.join(unit_root, f))
                ]
                test_cmd_for_mutation = [exe, "-q"]
                result.checks.append(
                    CheckDefinition(
                        id=f"{prefix}:pytest",
                        purpose="test",
                        language="python",
                        package_scope=unit.scope,
                        command=[exe, "-q"],
                        working_dir=unit.scope,
                        config_files=pytest_configs,
                        tool=ToolIdentity(name="pytest", version_command=[exe, "--version"], executable=pytest_bin),
                        enforcement="required",
                        tier="task",
                        parser="pytest",
                    )
                )
            else:
                test_cmd_for_mutation = [python_bin, "-m", "unittest", "discover", "-v"]
                result.checks.append(
                    CheckDefinition(
                        id=f"{prefix}:unittest",
                        purpose="test",
                        language="python",
                        package_scope=unit.scope,
                        command=[python_bin, "-m", "unittest", "discover", "-v"],
                        working_dir=unit.scope,
                        config_files=[],
                        tool=ToolIdentity(name="unittest", version_command=[python_bin, "--version"], executable=python_bin),
                        enforcement="required",
                        tier="task",
                        parser="unittest",
                    )
                )
        else:
            result.skipped_capabilities.append({
                "capability": f"{prefix}:test",
                "status": "not_applicable",
                "reason": "No Python test files detected",
            })

        # 5. Coverage (explicitly configured or coverage binary present; advisory, no universal 95% gate)
        coverage_bin = resolve_executable("coverage", bin_dirs)
        if (has_coverage_cfg or coverage_bin) and test_cmd_for_mutation:
            cov_exe = coverage_bin or "coverage"
            cov_configs = [
                f for f in (".coveragerc", "pyproject.toml", "setup.cfg")
                if os.path.isfile(os.path.join(unit_root, f))
            ]
            # Use coverage run + json report via python helper if coverage is available.
            result.checks.append(
                CheckDefinition(
                    id=f"{prefix}:coverage",
                    purpose="coverage",
                    language="python",
                    package_scope=unit.scope,
                    command=[
                        sys.executable,
                        "-m",
                        "system2_compiler.quality.coverage_runner",
                        "--project",
                        ".",
                        "--coverage-bin",
                        cov_exe,
                        "--",
                        *test_cmd_for_mutation,
                    ],
                    working_dir=unit.scope,
                    config_files=cov_configs,
                    tool=ToolIdentity(name="coverage", version_command=[cov_exe, "--version"], executable=coverage_bin),
                    enforcement="advisory",
                    tier="deep",
                    profile="coverage",
                    parser="coverage-py",
                )
            )
        else:
            result.skipped_capabilities.append({
                "capability": f"{prefix}:coverage",
                "status": "unavailable" if tests else "not_applicable",
                "reason": "coverage.py is not configured or installed",
            })

        # 6. Mutation testing (deep tier, profile="mutation"; established tools only)
        if has_mutmut_cfg:
            exe = mutmut_bin or "mutmut"
            result.checks.append(
                CheckDefinition(
                    id=f"{prefix}:mutmut",
                    purpose="mutation",
                    language="python",
                    package_scope=unit.scope,
                    command=[exe, "run"],
                    working_dir=unit.scope,
                    config_files=[f for f in ("pyproject.toml", "setup.cfg") if os.path.isfile(os.path.join(unit_root, f))],
                    tool=ToolIdentity(name="mutmut", version_command=[exe, "--version"], executable=mutmut_bin),
                    enforcement="advisory",
                    tier="deep",
                    profile="mutation",
                    timeout_seconds=300,
                    parser="mutmut",
                )
            )
        else:
            result.skipped_capabilities.append({
                "capability": f"{prefix}:mutation",
                "status": "not_applicable",
                "reason": "No mutmut configuration detected; configure mutmut or an explicit mutation check in .system2/quality.json",
            })
