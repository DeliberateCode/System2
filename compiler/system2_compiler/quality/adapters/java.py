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

_GRADLE_SPOTLESS_RE = re.compile(r"""['"]com\.diffplug\.spotless['"]""")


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
    """Conservatively detect explicit spotless-maven-plugin declaration in root pom.xml."""
    if not os.path.isfile(pom_path):
        return False
    try:
        tree = ET.parse(pom_path)
    except (ET.ParseError, OSError):
        return False
    root = tree.getroot()
    for elem in root.iter():
        tag = elem.tag.rsplit("}", 1)[-1]
        if tag == "artifactId" and (elem.text or "").strip() == "spotless-maven-plugin":
            return True
    return False


def _has_gradle_spotless(unit_root: str) -> bool:
    """Conservatively detect explicit com.diffplug.spotless plugin declaration in root Gradle build."""
    for fn in _GRADLE_BUILD_FILES:
        path = os.path.join(unit_root, fn)
        if os.path.isfile(path) and _GRADLE_SPOTLESS_RE.search(_read_text_safe(path)):
            return True
    return False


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
        seen_roots: List[str] = []

        for dirpath, has_pom, has_gradle_settings, has_gradle_build in candidates:
            # Never emit duplicate aggregate checks for nested Maven modules or Gradle subprojects.
            if any(_is_within(dirpath, prev_root) for prev_root in seen_roots):
                continue
            seen_roots.append(os.path.realpath(dirpath))

            rel_scope = os.path.relpath(dirpath, root_abs).replace(os.sep, "/")
            if rel_scope == "":
                rel_scope = "."

            has_gradle = has_gradle_settings or has_gradle_build
            if has_pom and has_gradle:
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
            elif has_pom:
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
