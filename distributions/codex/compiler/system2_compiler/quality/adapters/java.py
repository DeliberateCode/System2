"""Java quality adapter supporting Maven and Gradle with wrapper preference and native delegation."""
from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional, Tuple

from ..evidence import is_ignored_output_dir
from ..models import CheckDefinition, ToolIdentity
from .base import (
    AdapterDiscoveryResult,
    LanguageAdapter,
    WorkspaceUnit,
    resolve_executable,
    scope_prefix,
)

_MAVEN_CONFIG_FILES = (
    "pom.xml",
    "mvnw",
    "mvnw.cmd",
    os.path.join(".mvn", "maven.config"),
    os.path.join(".mvn", "jvm.config"),
    os.path.join(".mvn", "extensions.xml"),
    os.path.join(".mvn", "wrapper", "maven-wrapper.properties"),
)

_GRADLE_BUILD_FILES = ("build.gradle", "build.gradle.kts")
_GRADLE_SETTINGS_FILES = ("settings.gradle", "settings.gradle.kts")
_GRADLE_CONFIG_FILES = (
    "build.gradle",
    "build.gradle.kts",
    "settings.gradle",
    "settings.gradle.kts",
    "gradle.properties",
    "gradlew",
    "gradlew.bat",
    os.path.join("gradle", "wrapper", "gradle-wrapper.properties"),
    os.path.join("gradle", "libs.versions.toml"),
)

_GRADLE_SPOTLESS_ID_RE = re.compile(
    r"""\bid\s*(?:\(\s*)?['"]com\.diffplug\.spotless['"]\s*\)?"""
)
_GRADLE_APPLY_FALSE_RE = re.compile(r"""(?:\.\s*|\b)apply\s*(?:\(\s*false\s*\)|\s+false\b)""")
_GRADLE_APPLY_SPOTLESS_RE = re.compile(
    r"""\bapply\s*(?:\(\s*plugin\s*=\s*|\s+plugin\s*:\s*)['"]com\.diffplug\.spotless['"]"""
)
_GRADLE_INCLUDE_LINE_RE = re.compile(r"""\binclude\s*(?:\(([^)]*)\)|([^\n;{}]*))""")
_GRADLE_INCLUDE_BUILD_RE = re.compile(
    r"""\bincludeBuild\s*(?:\(\s*)?['"]([^'"]+)['"]"""
)
_QUOTED_STR_RE = re.compile(r"""['"]([^'"]+)['"]""")


def _local_tag(elem: ET.Element) -> str:
    return elem.tag.rsplit("}", 1)[-1]


def _strip_c_style_comments(text: str) -> str:
    """Strip // line comments and /* ... */ block comments while preserving quoted strings."""
    out: List[str] = []
    i = 0
    n = len(text)
    in_quote: Optional[str] = None
    while i < n:
        ch = text[i]
        if in_quote:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == in_quote:
                in_quote = None
            i += 1
            continue
        if ch in ('"', "'"):
            in_quote = ch
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            i += 2
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                if text[i] == "\n":
                    out.append("\n")
                i += 1
            i = min(n, i + 2)
            continue
        out.append(ch)
        i += 1
    return "".join(out)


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


def _has_maven_spotless(pom_path: str) -> bool:
    """Detect active spotless-maven-plugin declared directly under <project>/<build>/<plugins>."""
    if not os.path.isfile(pom_path):
        return False
    try:
        tree = ET.parse(pom_path)
    except (ET.ParseError, OSError):
        return False
    root = tree.getroot()
    for build in root:
        if _local_tag(build) != "build":
            continue
        for child in build:
            if _local_tag(child) != "plugins":
                continue
            for plugin in child:
                if _local_tag(plugin) != "plugin":
                    continue
                for field in plugin:
                    if (
                        _local_tag(field) == "artifactId"
                        and (field.text or "").strip() == "spotless-maven-plugin"
                    ):
                        return True
    return False


def _has_gradle_spotless(unit_root: str) -> bool:
    """Detect active com.diffplug.spotless plugin application in root Gradle build script.

    Ignores commented text and ``apply false`` declarations without an actual application.
    """
    for fn in _GRADLE_BUILD_FILES:
        path = os.path.join(unit_root, fn)
        if not os.path.isfile(path):
            continue
        cleaned = _strip_c_style_comments(_read_text_safe(path))
        if _GRADLE_APPLY_SPOTLESS_RE.search(cleaned):
            return True
        lines = cleaned.splitlines()
        for idx, raw_line in enumerate(lines):
            if not _GRADLE_SPOTLESS_ID_RE.search(raw_line):
                continue
            # Combine immediate chained continuation lines (e.g. .version(...)\n.apply(false)).
            stmt = raw_line
            j = idx + 1
            while j < len(lines):
                nxt = lines[j].strip()
                if not nxt:
                    j += 1
                    continue
                if nxt.startswith((".", "apply ", "apply(", "version ", "version(")):
                    stmt += " " + nxt
                    j += 1
                    continue
                break
            if not _GRADLE_APPLY_FALSE_RE.search(stmt):
                return True
    return False


def _maven_declared_module_dirs(pom_dir: str, _visited: Optional[set] = None) -> set:
    """Return realpaths of module directories declared in top-level <project>/<modules>."""
    visited = _visited if _visited is not None else set()
    dir_real = os.path.realpath(pom_dir)
    if dir_real in visited:
        return set()
    visited.add(dir_real)

    pom_path = os.path.join(pom_dir, "pom.xml")
    if not os.path.isfile(pom_path):
        return set()
    try:
        tree = ET.parse(pom_path)
    except (ET.ParseError, OSError):
        return set()

    covered = set()
    root = tree.getroot()
    for child in root:
        if _local_tag(child) != "modules":
            continue
        for mod in child:
            if _local_tag(mod) != "module":
                continue
            rel = (mod.text or "").strip()
            if not rel:
                continue
            mod_abs = os.path.abspath(os.path.join(pom_dir, rel))
            if os.path.isfile(mod_abs) and os.path.basename(mod_abs) == "pom.xml":
                mod_abs = os.path.dirname(mod_abs)
            if os.path.isdir(mod_abs):
                covered.add(os.path.realpath(mod_abs))
                covered.update(_maven_declared_module_dirs(mod_abs, visited))
    return covered


def _gradle_covered_dirs(gradle_root: str) -> Tuple[set, set, set]:
    """Return ``(subproject_dirs, included_build_dirs, buildsrc_dirs)`` realpaths for *gradle_root*."""
    subprojects = set()
    included_builds = set()
    buildsrc_dirs = set()

    buildsrc = os.path.join(gradle_root, "buildSrc")
    if os.path.isdir(buildsrc):
        buildsrc_dirs.add(os.path.realpath(buildsrc))

    for fn in _GRADLE_SETTINGS_FILES:
        settings_path = os.path.join(gradle_root, fn)
        if not os.path.isfile(settings_path):
            continue
        cleaned = _strip_c_style_comments(_read_text_safe(settings_path))
        for match in _GRADLE_INCLUDE_BUILD_RE.finditer(cleaned):
            rel = match.group(1).strip()
            if rel:
                target = os.path.abspath(os.path.join(gradle_root, rel))
                if os.path.isdir(target):
                    included_builds.add(os.path.realpath(target))
        for match in _GRADLE_INCLUDE_LINE_RE.finditer(cleaned):
            args_text = match.group(1) if match.group(1) is not None else (match.group(2) or "")
            for str_match in _QUOTED_STR_RE.finditer(args_text):
                proj_path = str_match.group(1).strip().lstrip(":")
                if not proj_path:
                    continue
                rel_dir = proj_path.replace(":", os.sep)
                target = os.path.abspath(os.path.join(gradle_root, rel_dir))
                if os.path.isdir(target):
                    subprojects.add(os.path.realpath(target))
    return subprojects, included_builds, buildsrc_dirs


def _has_any_gradle_build_script(unit_root: str) -> bool:
    """Return True if *unit_root* or a subproject contains build.gradle or build.gradle.kts."""
    for dirpath, dirnames, filenames in os.walk(unit_root):
        rel_dir = os.path.relpath(dirpath, unit_root).replace(os.sep, "/")
        dirnames[:] = [
            d
            for d in sorted(dirnames)
            if not is_ignored_output_dir(dirpath, d, rel_dir)
            and not os.path.islink(os.path.join(dirpath, d))
        ]
        if any(fn in filenames for fn in _GRADLE_BUILD_FILES):
            return True
    return False


def _resolve_wrapper_or_tool(
    unit_root: str,
    *,
    posix_wrapper: str,
    win_wrapper: str,
    system_tool: str,
) -> Tuple[str, Optional[str], Optional[str], bool]:
    """Return ``(cmd_head, resolved_exe, error_reason, uses_wrapper)``."""
    wrapper_name = win_wrapper if os.name == "nt" else posix_wrapper
    wrapper_abs = os.path.join(unit_root, wrapper_name)
    if os.path.isfile(wrapper_abs):
        if os.name == "nt" or os.access(wrapper_abs, os.X_OK):
            cmd_head = f".{os.sep}{wrapper_name}"
            return cmd_head, wrapper_abs, None, True
        return (
            f"./{wrapper_name}",
            None,
            (
                f"Checked-in wrapper './{wrapper_name}' exists in '{unit_root}' but is not executable; "
                f"mark it executable (chmod +x {wrapper_name}) or configure an explicit command in .system2/quality.json."
            ),
            True,
        )
    sys_bin = resolve_executable(system_tool)
    return (sys_bin or system_tool), sys_bin, None, False


def _collect_unit_configs(unit_root: str, scope: str, candidates: Tuple[str, ...]) -> Tuple[List[str], List[str]]:
    """Return ``(repo_relative_configs, unit_relative_configs)``."""
    repo_rel: List[str] = []
    unit_rel: List[str] = []
    for rel in candidates:
        if os.path.isfile(os.path.join(unit_root, rel)):
            posix = rel.replace(os.sep, "/")
            unit_rel.append(posix)
            repo_rel.append(posix if scope == "." else f"{scope}/{posix}")
    return repo_rel, unit_rel


class JavaAdapter(LanguageAdapter):
    """Discover Maven and Gradle Java projects, preferring checked-in wrappers and root lifecycles."""

    name = "java"

    def detect_workspaces(self, project_root: str) -> List[WorkspaceUnit]:
        root_abs = os.path.abspath(project_root)
        candidates: List[Tuple[str, bool, bool, bool]] = []

        for dirpath, dirnames, filenames in os.walk(root_abs):
            rel_dir = os.path.relpath(dirpath, root_abs).replace(os.sep, "/")
            dirnames[:] = [
                d
                for d in sorted(dirnames)
                if not is_ignored_output_dir(dirpath, d, rel_dir)
                and not os.path.islink(os.path.join(dirpath, d))
            ]
            has_pom = "pom.xml" in filenames
            has_gradle_settings = any(f in filenames for f in _GRADLE_SETTINGS_FILES)
            has_gradle_build = any(f in filenames for f in _GRADLE_BUILD_FILES)
            if has_pom or has_gradle_settings or has_gradle_build:
                candidates.append((dirpath, has_pom, has_gradle_settings, has_gradle_build))

        candidates.sort(key=lambda item: (len(os.path.relpath(item[0], root_abs).split(os.sep)), item[0]))

        units: List[WorkspaceUnit] = []
        covered_maven_dirs = set()
        covered_gradle_subprojects = set()
        covered_gradle_builds = set()
        covered_buildsrc_dirs: List[str] = []

        for dirpath, has_pom, has_gradle_settings, has_gradle_build in candidates:
            dir_real = os.path.realpath(dirpath)
            has_gradle = has_gradle_settings or has_gradle_build

            # Deduplicate only when an enclosing project of the SAME build tool
            # establishes membership (Maven <modules>, Gradle include/includeBuild/buildSrc).
            maven_covered = has_pom and (dir_real in covered_maven_dirs)
            gradle_covered = has_gradle and (
                dir_real in covered_gradle_builds
                or (
                    not has_gradle_settings
                    and (
                        dir_real in covered_gradle_subprojects
                        or any(_is_within(dirpath, bsrc) for bsrc in covered_buildsrc_dirs)
                    )
                )
            )

            eff_pom = has_pom and not maven_covered
            eff_gradle = has_gradle and not gradle_covered
            if not eff_pom and not eff_gradle:
                continue

            if eff_pom:
                covered_maven_dirs.update(_maven_declared_module_dirs(dirpath))
            if eff_gradle:
                subprojects, inc_builds, buildsrcs = _gradle_covered_dirs(dirpath)
                covered_gradle_subprojects.update(subprojects)
                covered_gradle_builds.update(inc_builds)
                covered_buildsrc_dirs.extend(buildsrcs)

            rel_scope = os.path.relpath(dirpath, root_abs).replace(os.sep, "/")
            if rel_scope == "":
                rel_scope = "."

            if eff_pom and eff_gradle:
                maven_repo, _ = _collect_unit_configs(dirpath, rel_scope, _MAVEN_CONFIG_FILES)
                gradle_repo, _ = _collect_unit_configs(dirpath, rel_scope, _GRADLE_CONFIG_FILES)
                configs = sorted(set(maven_repo + gradle_repo))
                units.append(
                    WorkspaceUnit(
                        language="java",
                        scope=rel_scope,
                        root_abs=dirpath,
                        package_manager="ambiguous",
                        config_files=configs,
                        metadata={
                            "ambiguous_build_tools": ["maven", "gradle"],
                        },
                    )
                )
            elif eff_pom:
                maven_repo, _ = _collect_unit_configs(dirpath, rel_scope, _MAVEN_CONFIG_FILES)
                units.append(
                    WorkspaceUnit(
                        language="java",
                        scope=rel_scope,
                        root_abs=dirpath,
                        package_manager="maven",
                        config_files=maven_repo,
                        metadata={
                            "uses_wrapper": os.path.isfile(os.path.join(dirpath, "mvnw"))
                            or os.path.isfile(os.path.join(dirpath, "mvnw.cmd")),
                        },
                    )
                )
            else:
                gradle_repo, _ = _collect_unit_configs(dirpath, rel_scope, _GRADLE_CONFIG_FILES)
                units.append(
                    WorkspaceUnit(
                        language="java",
                        scope=rel_scope,
                        root_abs=dirpath,
                        package_manager="gradle",
                        config_files=gradle_repo,
                        metadata={
                            "uses_wrapper": os.path.isfile(os.path.join(dirpath, "gradlew"))
                            or os.path.isfile(os.path.join(dirpath, "gradlew.bat")),
                            "has_settings": has_gradle_settings,
                            "has_build_script": has_gradle_build or _has_any_gradle_build_script(dirpath),
                        },
                    )
                )

        units.sort(key=lambda u: u.scope)
        return units

    def discover(self, project_root: str) -> AdapterDiscoveryResult:
        root_abs = os.path.abspath(project_root)
        units = self.detect_workspaces(root_abs)
        result = AdapterDiscoveryResult(workspaces=units)
        if not units:
            return result

        for unit in units:
            self._discover_unit(unit, result)
        return result

    def _discover_unit(self, unit: WorkspaceUnit, result: AdapterDiscoveryResult) -> None:
        unit_root = unit.root_abs
        prefix = scope_prefix("java", unit.scope)
        conflict_group = f"java:{unit.scope}"
        pm = unit.package_manager

        if pm == "ambiguous":
            _, maven_unit = _collect_unit_configs(unit_root, unit.scope, _MAVEN_CONFIG_FILES)
            _, gradle_unit = _collect_unit_configs(unit_root, unit.scope, _GRADLE_CONFIG_FILES)
            all_unit_cfgs = sorted(set(maven_unit + gradle_unit))
            reason = (
                f"Both Maven (pom.xml) and Gradle build files were detected at '{unit.scope}'. "
                f"Configure an explicit '{prefix}:verify' check in .system2/quality.json to select "
                "the authoritative build tool and verification task."
            )
            result.warnings.append(reason)
            result.checks.append(
                CheckDefinition(
                    id=f"{prefix}:verify",
                    purpose="verify",
                    language="java",
                    package_scope=unit.scope,
                    command=["mvn", "verify"],
                    working_dir=unit.scope,
                    config_files=all_unit_cfgs,
                    tool=ToolIdentity(name="java-build"),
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
            return

        if pm == "maven":
            _, unit_cfgs = _collect_unit_configs(unit_root, unit.scope, _MAVEN_CONFIG_FILES)
            cmd_head, resolved_exe, wrapper_err, uses_wrapper = _resolve_wrapper_or_tool(
                unit_root,
                posix_wrapper="mvnw",
                win_wrapper="mvnw.cmd",
                system_tool="mvn",
            )
            tool = ToolIdentity(
                name="mvnw" if uses_wrapper else "mvn",
                version_command=[cmd_head, "--version"],
                executable=resolved_exe,
            )
            base_meta: Dict[str, Any] = {
                "diagnostic_granularity": "command",
                "build_tool": "maven",
                "uses_wrapper": uses_wrapper,
            }
            if wrapper_err:
                base_meta["unresolved_status"] = "unavailable"
                base_meta["unresolved_reason"] = wrapper_err

            if _has_maven_spotless(os.path.join(unit_root, "pom.xml")):
                result.checks.append(
                    CheckDefinition(
                        id=f"{prefix}:format",
                        purpose="format",
                        language="java",
                        package_scope=unit.scope,
                        command=[cmd_head, "spotless:check"],
                        fix_command=[cmd_head, "spotless:apply"],
                        working_dir=unit.scope,
                        config_files=unit_cfgs,
                        tool=tool,
                        enforcement="required",
                        tier="fast",
                        parser="command",
                        timeout_seconds=180,
                        write_conflict_group=conflict_group,
                        metadata=dict(base_meta),
                    )
                )

            result.checks.append(
                CheckDefinition(
                    id=f"{prefix}:verify",
                    purpose="verify",
                    language="java",
                    package_scope=unit.scope,
                    command=[cmd_head, "verify"],
                    working_dir=unit.scope,
                    config_files=unit_cfgs,
                    tool=tool,
                    enforcement="required",
                    tier="task",
                    parser="command",
                    timeout_seconds=300,
                    metadata=dict(base_meta),
                )
            )
            return

        if pm == "gradle":
            _, unit_cfgs = _collect_unit_configs(unit_root, unit.scope, _GRADLE_CONFIG_FILES)
            cmd_head, resolved_exe, wrapper_err, uses_wrapper = _resolve_wrapper_or_tool(
                unit_root,
                posix_wrapper="gradlew",
                win_wrapper="gradlew.bat",
                system_tool="gradle",
            )
            tool = ToolIdentity(
                name="gradlew" if uses_wrapper else "gradle",
                version_command=[cmd_head, "--version"],
                executable=resolved_exe,
            )
            base_meta = {
                "diagnostic_granularity": "command",
                "build_tool": "gradle",
                "uses_wrapper": uses_wrapper,
            }
            if wrapper_err:
                base_meta["unresolved_status"] = "unavailable"
                base_meta["unresolved_reason"] = wrapper_err
            elif not unit.metadata.get("has_build_script"):
                reason = (
                    f"Gradle settings file detected at '{unit.scope}', but no build.gradle or "
                    "build.gradle.kts file was found. Configure an explicit check in .system2/quality.json."
                )
                base_meta["unresolved_status"] = "unavailable"
                base_meta["unresolved_reason"] = reason
                result.warnings.append(reason)

            if _has_gradle_spotless(unit_root):
                result.checks.append(
                    CheckDefinition(
                        id=f"{prefix}:format",
                        purpose="format",
                        language="java",
                        package_scope=unit.scope,
                        command=[cmd_head, "spotlessCheck"],
                        fix_command=[cmd_head, "spotlessApply"],
                        working_dir=unit.scope,
                        config_files=unit_cfgs,
                        tool=tool,
                        enforcement="required",
                        tier="fast",
                        parser="command",
                        timeout_seconds=180,
                        write_conflict_group=conflict_group,
                        metadata=dict(base_meta),
                    )
                )

            result.checks.append(
                CheckDefinition(
                    id=f"{prefix}:check",
                    purpose="verify",
                    language="java",
                    package_scope=unit.scope,
                    command=[cmd_head, "check"],
                    working_dir=unit.scope,
                    config_files=unit_cfgs,
                    tool=tool,
                    enforcement="required",
                    tier="task",
                    parser="command",
                    timeout_seconds=300,
                    metadata=dict(base_meta),
                )
            )
