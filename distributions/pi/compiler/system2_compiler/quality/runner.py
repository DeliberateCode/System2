"""Execution, parsing, fix serialization, and reporting engine for System2 quality checks."""
from __future__ import annotations

import datetime
import json
import os
import re
import shutil
import subprocess
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .adapters.base import probe_tool_version, resolve_executable
from .baseline import apply_baseline_comparison, load_baseline
from .evidence import capture_code_state, collect_policy_config_files, is_ignored_output_dir
from .models import (
    CHECK_STATUSES,
    REPORT_SCHEMA_VERSION,
    TIER_ORDER,
    CheckDefinition,
    CheckResult,
    CoverageSummary,
    Finding,
    MutationSummary,
    QualityPolicy,
    ToolIdentity,
    Waiver,
)
from .mutation import parse_mutmut_output, parse_stryker_report
from .structural import parse_ast_grep_json

_MYPY_RE = re.compile(
    r"^(?P<file>[^:\n]+):(?P<line>\d+)(?::(?P<col>\d+))?:\s*(?P<sev>error|warning|note):\s*(?P<msg>.+?)(?:\s+\[(?P<code>[^\]]+)\])?\s*$"
)
_TSC_RE = re.compile(
    r"^(?P<file>[^(\n]+)\((?P<line>\d+),(?P<col>\d+)\):\s*(?P<sev>error|warning)\s+(?P<code>TS\d+):\s*(?P<msg>.+)$"
)
_CLANG_TIDY_RE = re.compile(
    r"^(?P<file>.+?):(?P<line>\d+):(?P<col>\d+):\s*(?P<sev>error|warning|note):\s*(?P<msg>.+?)(?:\s+\[(?P<rule>[^\]]+)\])?\s*$"
)
_PYTEST_FAIL_RE = re.compile(r"^FAILED\s+(?P<nodeid>\S+)(?:\s+-\s+(?P<msg>.+))?$")
_UNITTEST_SUMMARY_RE = re.compile(r"(?m)^Ran (?P<count>\d+) tests? in [^\r\n]+$")
_UNITTEST_LOADER_FAILURE_RE = re.compile(
    r"(?im)(?:unittest\.loader\._FailedTest|^ImportError: Failed to import test module:)"
)
_TAP_NOT_OK_RE = re.compile(r"^\s*not ok\s+\d+\s*-?\s*(?P<msg>.+)$")


def _package_parent_dir() -> str:
    """Return the directory containing the ``system2_compiler`` package."""
    # .../system2_compiler/quality/runner.py -> parent of system2_compiler
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _build_subprocess_env(check: CheckDefinition, project_root: str) -> Dict[str, str]:
    env = dict(os.environ)
    env.update(check.env)
    pkg_parent = _package_parent_dir()
    existing_pp = env.get("PYTHONPATH", "")
    parts = [pkg_parent] + ([existing_pp] if existing_pp else [])
    env["PYTHONPATH"] = os.pathsep.join(parts)

    # Prepend workspace-local node_modules/.bin and .venv/bin to PATH for convenience
    extra_bins: List[str] = []
    work_abs = os.path.abspath(os.path.join(project_root, check.working_dir))
    for base in (work_abs, os.path.abspath(project_root)):
        for rel in (os.path.join("node_modules", ".bin"), os.path.join(".venv", "bin"), os.path.join("venv", "bin")):
            cand = os.path.join(base, rel)
            if os.path.isdir(cand) and cand not in extra_bins:
                extra_bins.append(cand)
    if extra_bins:
        env["PATH"] = os.pathsep.join(extra_bins + [env.get("PATH", "")])
    return env


def _resolve_command_executable(cmd: Sequence[str], env: Dict[str, str], cwd: str) -> Optional[str]:
    if not cmd:
        return None
    head = cmd[0]
    if os.path.sep in head or (os.path.altsep and os.path.altsep in head):
        abs_head = head if os.path.isabs(head) else os.path.join(cwd, head)
        return abs_head if os.path.isfile(abs_head) and os.access(abs_head, os.X_OK) else None
    path_dirs = [p for p in env.get("PATH", "").split(os.pathsep) if p]
    return resolve_executable(head, path_dirs) or shutil.which(head)


def _snapshot_tree_hashes(project_root: str) -> Dict[str, bytes]:
    """Capture file byte snapshots for fix-mode change detection."""
    import hashlib

    snap: Dict[str, bytes] = {}
    root_abs = os.path.abspath(project_root)
    for dirpath, dirnames, filenames in os.walk(root_abs):
        rel_dir = os.path.relpath(dirpath, root_abs).replace(os.sep, "/")
        dirnames[:] = [
            d for d in sorted(dirnames)
            if not is_ignored_output_dir(dirpath, d, rel_dir)
            and not os.path.islink(os.path.join(dirpath, d))
        ]
        for fn in sorted(filenames):
            abs_p = os.path.join(dirpath, fn)
            if os.path.islink(abs_p) or not os.path.isfile(abs_p):
                continue
            rel = os.path.relpath(abs_p, root_abs).replace(os.sep, "/")
            try:
                with open(abs_p, "rb") as fh:
                    snap[rel] = hashlib.sha256(fh.read()).digest()
            except OSError:
                pass
    return snap


def _diff_snapshots(before: Dict[str, bytes], after: Dict[str, bytes]) -> List[str]:
    changed = set()
    for path, digest in after.items():
        if before.get(path) != digest:
            changed.add(path)
    for path in before:
        if path not in after:
            changed.add(path)
    return sorted(changed)


# ---------------------------------------------------------------------------
# Output parsers (strict: malformed structured output raises ValueError -> errored)
# ---------------------------------------------------------------------------


def _rel_file(path: str, project_root: str, working_dir: str) -> str:
    if not path:
        return ""
    if os.path.isabs(path):
        try:
            rel = os.path.relpath(path, project_root).replace(os.sep, "/")
            return rel
        except ValueError:
            return path.replace("\\", "/")
    norm = path.replace("\\", "/")
    if working_dir and working_dir != ".":
        combined = os.path.normpath(os.path.join(working_dir, norm)).replace(os.sep, "/")
        return combined
    return norm.lstrip("./") if norm.startswith("./") else norm


def _parse_ruff(
    check: CheckDefinition, stdout: str, stderr: str, exit_code: int, project_root: str
) -> Tuple[str, List[Finding], str]:
    text = stdout.strip()
    if exit_code not in (0, 1):
        return "errored", [], f"ruff exited with error code {exit_code}: {stderr.strip()[:200]}"
    if not text:
        return ("passed" if exit_code == 0 else "failed"), [], ""
    try:
        items = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Malformed ruff JSON output: {exc}") from exc
    if not isinstance(items, list):
        raise ValueError("Malformed ruff JSON output: expected a list")

    findings: List[Finding] = []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Malformed ruff diagnostic item")
        loc = item.get("location") or {}
        findings.append(
            Finding(
                check_id=check.id,
                rule_id=str(item.get("code") or "ruff"),
                file=_rel_file(str(item.get("filename") or ""), project_root, check.working_dir),
                line=loc.get("row"),
                column=loc.get("column"),
                symbol="",
                severity="error" if check.enforcement == "required" else "advisory",
                enforcement=check.enforcement,
                message=str(item.get("message") or ""),
            )
        )
    status = "passed" if (exit_code == 0 and not findings) else "failed"
    return status, findings, ""


def _parse_mypy(
    check: CheckDefinition, stdout: str, stderr: str, exit_code: int, project_root: str
) -> Tuple[str, List[Finding], str]:
    if exit_code not in (0, 1):
        return "errored", [], f"mypy exited with error code {exit_code}: {(stderr or stdout).strip()[:200]}"
    findings: List[Finding] = []
    for line in (stdout + "\n" + stderr).splitlines():
        m = _MYPY_RE.match(line.strip())
        if not m:
            continue
        if m.group("sev") == "note":
            continue
        findings.append(
            Finding(
                check_id=check.id,
                rule_id=m.group("code") or "mypy",
                file=_rel_file(m.group("file"), project_root, check.working_dir),
                line=int(m.group("line")),
                column=int(m.group("col")) if m.group("col") else None,
                symbol="",
                severity=m.group("sev"),
                enforcement=check.enforcement,
                message=m.group("msg").strip(),
            )
        )
    status = "passed" if exit_code == 0 else "failed"
    return status, findings, ""


def _parse_pyright(
    check: CheckDefinition, stdout: str, stderr: str, exit_code: int, project_root: str
) -> Tuple[str, List[Finding], str]:
    text = stdout.strip()
    if exit_code not in (0, 1):
        return "errored", [], f"pyright exited with error code {exit_code}: {stderr.strip()[:200]}"
    try:
        data = json.loads(text) if text else {}
    except json.JSONDecodeError as exc:
        raise ValueError(f"Malformed pyright JSON output: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("Malformed pyright JSON output: expected an object")
    findings: List[Finding] = []
    for diag in data.get("generalDiagnostics", []) or []:
        if not isinstance(diag, dict):
            continue
        rng = (diag.get("range") or {}).get("start") or {}
        findings.append(
            Finding(
                check_id=check.id,
                rule_id=str(diag.get("rule") or "pyright"),
                file=_rel_file(str(diag.get("file") or ""), project_root, check.working_dir),
                line=(int(rng["line"]) + 1) if "line" in rng else None,
                column=(int(rng["character"]) + 1) if "character" in rng else None,
                symbol="",
                severity=str(diag.get("severity") or "error"),
                enforcement=check.enforcement,
                message=str(diag.get("message") or ""),
            )
        )
    return ("passed" if exit_code == 0 else "failed"), findings, ""


def _parse_tsc(
    check: CheckDefinition, stdout: str, stderr: str, exit_code: int, project_root: str
) -> Tuple[str, List[Finding], str]:
    findings: List[Finding] = []
    for line in (stdout + "\n" + stderr).splitlines():
        m = _TSC_RE.match(line.strip())
        if not m:
            continue
        findings.append(
            Finding(
                check_id=check.id,
                rule_id=m.group("code"),
                file=_rel_file(m.group("file"), project_root, check.working_dir),
                line=int(m.group("line")),
                column=int(m.group("col")),
                symbol="",
                severity=m.group("sev"),
                enforcement=check.enforcement,
                message=m.group("msg").strip(),
            )
        )
    if exit_code == 0:
        return "passed", findings, ""
    return "failed", findings, ""


def _parse_eslint(
    check: CheckDefinition, stdout: str, stderr: str, exit_code: int, project_root: str
) -> Tuple[str, List[Finding], str]:
    if exit_code not in (0, 1):
        return "errored", [], f"eslint exited with error code {exit_code}: {(stderr or stdout).strip()[:200]}"
    text = stdout.strip()
    findings: List[Finding] = []
    if text.startswith("["):
        try:
            items = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Malformed eslint JSON output: {exc}") from exc
        for file_res in items:
            if not isinstance(file_res, dict):
                continue
            fpath = _rel_file(str(file_res.get("filePath") or ""), project_root, check.working_dir)
            for msg in file_res.get("messages", []) or []:
                if not isinstance(msg, dict):
                    continue
                sev = "error" if msg.get("severity") == 2 else "warning"
                findings.append(
                    Finding(
                        check_id=check.id,
                        rule_id=str(msg.get("ruleId") or "eslint"),
                        file=fpath,
                        line=msg.get("line"),
                        column=msg.get("column"),
                        symbol="",
                        severity=sev,
                        enforcement=check.enforcement,
                        message=str(msg.get("message") or ""),
                    )
                )
    return ("passed" if exit_code == 0 else "failed"), findings, ""


def _parse_pytest(
    check: CheckDefinition, stdout: str, stderr: str, exit_code: int, project_root: str
) -> Tuple[str, List[Finding], str]:
    # pytest exit codes: 0=passed, 1=tests failed, 2=interrupted/usage, 3=internal, 4=usage, 5=no tests
    if exit_code == 5:
        return "not_applicable", [], "pytest collected 0 tests"
    if exit_code not in (0, 1):
        return "errored", [], f"pytest exited with code {exit_code}: {(stderr or stdout).strip()[:200]}"
    findings: List[Finding] = []
    for line in (stdout + "\n" + stderr).splitlines():
        m = _PYTEST_FAIL_RE.match(line.strip())
        if not m:
            continue
        nodeid = m.group("nodeid")
        file_part = nodeid.split("::", 1)[0]
        sym_part = nodeid.split("::", 1)[1] if "::" in nodeid else ""
        findings.append(
            Finding(
                check_id=check.id,
                rule_id="pytest-failure",
                file=_rel_file(file_part, project_root, check.working_dir),
                line=None,
                column=None,
                symbol=sym_part,
                severity="error",
                enforcement=check.enforcement,
                message=(m.group("msg") or f"Test failed: {nodeid}").strip(),
            )
        )
    return ("passed" if exit_code == 0 else "failed"), findings, ""


def _parse_unittest(
    check: CheckDefinition, stdout: str, stderr: str, exit_code: int, project_root: str
) -> Tuple[str, List[Finding], str]:
    combined = stdout + "\n" + stderr
    if _UNITTEST_LOADER_FAILURE_RE.search(combined):
        return "errored", [], "unittest discovery failed while importing a test module"

    stderr_summaries = list(_UNITTEST_SUMMARY_RE.finditer(stderr))
    stdout_summaries = list(_UNITTEST_SUMMARY_RE.finditer(stdout))
    summary = stderr_summaries[-1] if stderr_summaries else (
        stdout_summaries[-1] if stdout_summaries else None
    )
    if summary is None:
        excerpt = next((line.strip() for line in combined.splitlines() if line.strip()), "")
        detail = f": {excerpt[:200]}" if excerpt else ""
        return "errored", [], f"unittest did not report a valid executed-test summary{detail}"

    count = int(summary.group("count"))
    if count == 0:
        return "not_applicable", [], "unittest ran 0 tests"
    if exit_code == 0:
        return "passed", [], ""
    return "failed", [], ""


def _parse_node_test(
    check: CheckDefinition, stdout: str, stderr: str, exit_code: int, project_root: str
) -> Tuple[str, List[Finding], str]:
    findings: List[Finding] = []
    for line in (stdout + "\n" + stderr).splitlines():
        m = _TAP_NOT_OK_RE.match(line)
        if m:
            findings.append(
                Finding(
                    check_id=check.id,
                    rule_id="node-test-failure",
                    file="",
                    symbol="",
                    severity="error",
                    enforcement=check.enforcement,
                    message=m.group("msg").strip(),
                )
            )
    return ("passed" if exit_code == 0 else "failed"), findings, ""


def _parse_ast_grep(
    check: CheckDefinition, stdout: str, stderr: str, exit_code: int, project_root: str
) -> Tuple[str, List[Finding], str]:
    if exit_code not in (0, 1):
        return "errored", [], f"ast-grep exited with error code {exit_code}: {stderr.strip()[:200]}"
    findings = parse_ast_grep_json(
        stdout,
        check_id=check.id,
        enforcement=check.enforcement,
        project_root=project_root,
        working_dir=check.working_dir,
    )
    return ("passed" if not findings else "failed"), findings, ""


def _parse_coverage_py(
    check: CheckDefinition, stdout: str, stderr: str, exit_code: int
) -> Tuple[str, Optional[CoverageSummary], str]:
    try:
        data = json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Malformed coverage JSON output: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("Malformed coverage payload")
    status = str(data.get("status") or ("passed" if exit_code == 0 else "errored"))
    reason = str(data.get("reason") or "")
    cov_raw = data.get("coverage")
    cov = CoverageSummary(**cov_raw) if isinstance(cov_raw, dict) else None
    return status, cov, reason


def _parse_mutation_json(
    check: CheckDefinition, stdout: str, stderr: str, exit_code: int
) -> Tuple[str, List[Finding], Optional[MutationSummary], str]:
    try:
        data = json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Malformed mutation JSON output: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("Malformed mutation payload")
    status = str(data.get("status") or ("passed" if exit_code == 0 else "errored"))
    reason = str(data.get("reason") or "")
    mut_raw = data.get("mutation")
    mut = MutationSummary(**mut_raw) if isinstance(mut_raw, dict) else None
    findings: List[Finding] = []
    if mut:
        for surv in mut.survivors:
            findings.append(
                Finding(
                    check_id=check.id,
                    rule_id=f"mutant-survived:{surv.get('operator', 'unknown')}",
                    file=str(surv.get("file") or ""),
                    line=surv.get("line"),
                    symbol=str(surv.get("id") or ""),
                    severity="advisory" if check.enforcement == "advisory" else "error",
                    enforcement=check.enforcement,
                    message=(
                        f"Surviving mutant ({surv.get('description', '')}): "
                        "requires diagnosis (missing assertion, equivalent mutant, scope, or tooling)."
                    ),
                )
            )
    return status, findings, mut, reason


def _opaque_command_finding(
    check: CheckDefinition,
    message: str,
    *,
    rule_id: Optional[str] = None,
    extra_detail: Optional[Dict[str, Any]] = None,
) -> Finding:
    """Create a command-level failure finding explicitly marked ineligible for baseline suppression."""
    detail: Dict[str, Any] = {
        "diagnostic_granularity": "command",
        "baseline_eligible": False,
    }
    if extra_detail:
        detail.update(extra_detail)
    return Finding(
        check_id=check.id,
        rule_id=rule_id or f"{check.purpose}-failed",
        file="",
        severity="error" if check.enforcement == "required" else "advisory",
        enforcement=check.enforcement,
        message=message,
        detail=detail,
    )


def _detect_cargo_missing_component(command: Sequence[str], stderr: str) -> Optional[str]:
    lower = (stderr or "").lower()
    subcmd = command[1] if len(command) > 1 else ""
    if subcmd in ("fmt", "clippy"):
        if (
            f"no such command: `{subcmd}`" in lower
            or f"no such subcommand: `{subcmd}`" in lower
            or f"'cargo-{subcmd}' is not installed" in lower
            or f"component '{subcmd}' is not installed" in lower
            or ("rustfmt" in lower and "not installed" in lower)
            or ("clippy" in lower and "not installed" in lower)
        ):
            comp = "rustfmt" if subcmd == "fmt" else "clippy"
            return f"Cargo component '{comp}' is not installed for the active Rust toolchain"
    return None


def _detect_cargo_lockfile_error(command: Sequence[str], stderr: str) -> Optional[str]:
    if "--locked" not in command:
        return None
    lower = (stderr or "").lower()
    if "cannot create the lock file" in lower and "--locked" in lower:
        return (
            "Cargo.lock is missing and --locked prevents silently creating a lockfile during check mode; "
            "run 'cargo generate-lockfile' or override this check in .system2/quality.json if an unlocked check is intended."
        )
    if "lock file" in lower and "needs to be updated" in lower and "--locked" in lower:
        return (
            "Cargo.lock is out of date with Cargo.toml and --locked preserved the existing lockfile; "
            "update Cargo.lock intentionally or override this check in .system2/quality.json."
        )
    return None


def _detect_cargo_independent_failure(stderr: str) -> Optional[str]:
    """Detect independent Cargo command failures (e.g. build-script failures) not explained by rustc JSON."""
    for raw_line in (stderr or "").splitlines():
        line = raw_line.strip()
        if line.lower().startswith("error: failed to run custom build command"):
            return line[:240]
    return None


def _parse_cargo_json(
    check: CheckDefinition, stdout: str, stderr: str, exit_code: int, project_root: str
) -> Tuple[str, List[Finding], str]:
    missing_comp = _detect_cargo_missing_component(check.command, stderr)
    if exit_code != 0 and missing_comp:
        return "unavailable", [], missing_comp

    findings: List[Finding] = []
    default_rule = "clippy" if "clippy" in check.command else "rustc"
    valid_cargo_records = 0
    unparsed_brace_error: Optional[str] = None

    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line or not line.startswith("{"):
            # Cargo --message-format=json may be interspersed with unrelated text
            # (for example, procedural-macro stdout); preserve it in stdout_excerpt.
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError as exc:
            if '"reason"' in line:
                raise ValueError(f"Malformed Cargo JSON record: {exc}") from exc
            if unparsed_brace_error is None:
                unparsed_brace_error = str(exc)
            continue
        if not isinstance(rec, dict):
            continue
        rec_reason = rec.get("reason")
        if not isinstance(rec_reason, str):
            # Do not assume arbitrary JSON objects from build/macro output originated from Cargo.
            continue
        valid_cargo_records += 1
        # Ignore valid non-diagnostic Cargo build records (compiler-artifact, build-finished, etc.).
        if rec_reason != "compiler-message":
            continue
        msg_obj = rec.get("message")
        if not isinstance(msg_obj, dict):
            raise ValueError("Malformed Cargo compiler-message record: expected 'message' object")
        raw_spans = msg_obj.get("spans")
        if raw_spans is not None and not isinstance(raw_spans, list):
            raise ValueError("Malformed Cargo compiler-message record: expected 'spans' list")
        level = str(msg_obj.get("level") or "").strip().lower()
        if level not in ("error", "warning", "error: internal compiler error"):
            continue
        msg_text = str(msg_obj.get("message") or "").strip()
        spans = raw_spans or []
        code_obj = msg_obj.get("code")
        rule_code = (
            str(code_obj.get("code"))
            if isinstance(code_obj, dict) and code_obj.get("code")
            else ""
        )
        # Skip Cargo/rustc summary trailers without spans or diagnostic codes
        # (e.g. "aborting due to 1 previous error", "1 warning emitted").
        if not spans and not rule_code and (
            msg_text.startswith("aborting due to")
            or msg_text.endswith("emitted")
            or msg_text.endswith("generated")
        ):
            continue

        primary_span = None
        for sp in spans:
            if isinstance(sp, dict) and sp.get("is_primary"):
                primary_span = sp
                break
        if primary_span is None and spans and isinstance(spans[0], dict):
            primary_span = spans[0]

        file_path = ""
        line_no: Optional[int] = None
        col_no: Optional[int] = None
        excerpt = ""
        if primary_span:
            file_path = _rel_file(str(primary_span.get("file_name") or ""), project_root, check.working_dir)
            if isinstance(primary_span.get("line_start"), int):
                line_no = primary_span["line_start"]
            if isinstance(primary_span.get("column_start"), int):
                col_no = primary_span["column_start"]
            text_list = primary_span.get("text") or []
            if isinstance(text_list, list):
                for entry in text_list:
                    if isinstance(entry, dict) and entry.get("text"):
                        excerpt = str(entry["text"]).strip()
                        break

        severity = "warning" if level == "warning" else "error"
        findings.append(
            Finding(
                check_id=check.id,
                rule_id=rule_code or default_rule,
                file=file_path,
                line=line_no,
                column=col_no,
                symbol="",
                severity=severity,
                enforcement=check.enforcement,
                code_excerpt=excerpt,
                message=msg_text,
            )
        )

    if valid_cargo_records == 0 and unparsed_brace_error is not None:
        raise ValueError(f"Malformed Cargo JSON output: {unparsed_brace_error}")

    if exit_code == 0:
        reason = (
            f"Cargo completed with {len(findings)} compiler warning(s) (non-fatal under repository warning settings)"
            if findings
            else ""
        )
        return "passed", findings, reason

    # Independent Cargo command failures (such as lockfile or build-script failures)
    # must be surfaced as opaque, baseline-ineligible failures even when structured
    # compiler errors are also present.
    lock_err = _detect_cargo_lockfile_error(check.command, stderr)
    if lock_err:
        findings.append(_opaque_command_finding(check, lock_err, rule_id="cargo-lockfile-prerequisite"))
        return "failed", findings, lock_err

    indep_err = _detect_cargo_independent_failure(stderr)
    if indep_err:
        findings.append(_opaque_command_finding(check, indep_err, rule_id="cargo-build-script-failed"))
        return "failed", findings, indep_err

    # Structured error diagnostics (including denied warnings promoted to level="error")
    # explain the nonzero exit; warnings alone cannot account for a failing command.
    if any(f.severity == "error" for f in findings):
        return "failed", findings, ""

    excerpt_lines = [ln.strip() for ln in (stderr or stdout).splitlines() if ln.strip()]
    first_line = excerpt_lines[0][:240] if excerpt_lines else f"Cargo exited with code {exit_code}"
    findings.append(_opaque_command_finding(check, first_line, rule_id="cargo-command-failed"))
    return (
        "failed",
        findings,
        "Cargo exited non-zero without structured error diagnostics",
    )


def _parse_clang_tidy(
    check: CheckDefinition, stdout: str, stderr: str, exit_code: int, project_root: str
) -> Tuple[str, List[Finding], str]:
    findings: List[Finding] = []
    combined = (stdout or "") + "\n" + (stderr or "")
    for raw_line in combined.splitlines():
        m = _CLANG_TIDY_RE.match(raw_line.strip())
        if not m:
            continue
        sev = m.group("sev")
        if sev == "note":
            continue
        findings.append(
            Finding(
                check_id=check.id,
                rule_id=(m.group("rule") or "clang-tidy").strip(),
                file=_rel_file(m.group("file").strip(), project_root, check.working_dir),
                line=int(m.group("line")),
                column=int(m.group("col")),
                symbol="",
                severity=sev,
                enforcement=check.enforcement,
                message=m.group("msg").strip(),
            )
        )

    if exit_code == 0:
        if findings:
            return (
                "passed",
                findings,
                f"clang-tidy exited 0 with {len(findings)} warning diagnostic(s) (preserved per .clang-tidy policy)",
            )
        return "passed", [], ""

    # Native errors and WarningsAsErrors diagnostics are emitted with severity="error";
    # non-fatal warnings alone do not account for a nonzero exit code.
    if any(f.severity == "error" for f in findings):
        return "failed", findings, ""

    lower_err = (stderr or stdout).lower()
    if "error while trying to load a compilation database" in lower_err or "compilation database" in lower_err:
        return (
            "errored",
            findings,
            f"clang-tidy could not load compilation database: {(stderr or stdout).strip()[:240]}",
        )
    excerpt_lines = [ln.strip() for ln in (stderr or stdout).splitlines() if ln.strip()]
    first_line = excerpt_lines[0][:240] if excerpt_lines else f"clang-tidy exited with code {exit_code}"
    findings.append(_opaque_command_finding(check, first_line, rule_id="clang-tidy-command-failed"))
    return (
        "failed",
        findings,
        "clang-tidy exited non-zero without structured error diagnostics",
    )


def _parse_command_only(
    check: CheckDefinition, stdout: str, stderr: str, exit_code: int
) -> Tuple[str, List[Finding], str]:
    if check.language == "rust" and exit_code != 0:
        missing_comp = _detect_cargo_missing_component(check.command, stderr)
        if missing_comp:
            return "unavailable", [], missing_comp
        lock_err = _detect_cargo_lockfile_error(check.command, stderr)
        if lock_err:
            return (
                "failed",
                [_opaque_command_finding(check, lock_err, rule_id="cargo-lockfile-prerequisite")],
                lock_err,
            )

    if exit_code == 0:
        return "passed", [], ""

    excerpt = [ln.strip() for ln in (stderr or stdout).splitlines() if ln.strip()]
    first_line = excerpt[0][:240] if excerpt else f"Command exited with code {exit_code}"
    return (
        "failed",
        [_opaque_command_finding(check, first_line)],
        "Command-level check failed (no per-finding diagnostic identity)",
    )


def _parse_cmake_runner(
    check: CheckDefinition, stdout: str, stderr: str, exit_code: int
) -> Tuple[str, List[Finding], str, str, str]:
    try:
        data = json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Malformed CMake runner JSON output: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("Malformed CMake runner payload: expected an object")
    status = str(data.get("status") or ("passed" if exit_code == 0 else "errored"))
    if status not in CHECK_STATUSES:
        raise ValueError(f"Invalid CMake runner status: {status!r}")
    reason = str(data.get("reason") or "")
    failed_stage = data.get("failed_stage")
    stage_stdout = str(data.get("stdout_excerpt") or "")
    stage_stderr = str(data.get("stderr_excerpt") or "")
    findings: List[Finding] = []
    if status == "failed":
        excerpt_lines = [ln.strip() for ln in (stage_stderr or stage_stdout).splitlines() if ln.strip()]
        msg = excerpt_lines[0][:240] if excerpt_lines else (reason or f"CMake verification failed (exit {exit_code})")
        extra: Dict[str, Any] = {}
        if failed_stage:
            extra["failed_stage"] = str(failed_stage)
        if isinstance(data.get("skipped_stages"), list) and data["skipped_stages"]:
            extra["skipped_stages"] = list(data["skipped_stages"])
        findings.append(
            _opaque_command_finding(
                check,
                msg,
                rule_id=f"cmake-{failed_stage}-failed" if failed_stage else "cmake-verify-failed",
                extra_detail=extra,
            )
        )
    return status, findings, reason, stage_stdout, stage_stderr


def _parse_stryker(
    check: CheckDefinition, stdout: str, stderr: str, exit_code: int, project_root: str
) -> Tuple[str, List[Finding], Optional[MutationSummary], str]:
    report_data = None
    if check.report_path:
        rpt_abs = os.path.join(project_root, check.working_dir, check.report_path)
        if os.path.isfile(rpt_abs):
            try:
                with open(rpt_abs, "r", encoding="utf-8") as fh:
                    report_data = json.load(fh)
            except (OSError, json.JSONDecodeError) as exc:
                raise ValueError(f"Malformed Stryker report at {check.report_path}: {exc}") from exc
    if report_data is None and stdout.strip().startswith("{"):
        try:
            report_data = json.loads(stdout)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Malformed Stryker JSON stdout: {exc}") from exc
    if report_data is None:
        if exit_code != 0:
            return "errored", [], None, f"Stryker exited {exit_code} without a JSON report"
        raise ValueError("Stryker completed without producing a readable JSON report")

    mut = parse_stryker_report(report_data)
    findings = [
        Finding(
            check_id=check.id,
            rule_id=f"mutant-survived:{s.get('operator', 'stryker')}",
            file=str(s.get("file") or ""),
            line=s.get("line"),
            symbol=str(s.get("id") or ""),
            severity="advisory" if check.enforcement == "advisory" else "error",
            enforcement=check.enforcement,
            message=f"Surviving Stryker mutant ({s.get('operator', '')} -> {s.get('description', '')})",
        )
        for s in mut.survivors
    ]
    status = (
        "passed"
        if (exit_code == 0 and mut.surviving == 0 and mut.no_coverage == 0 and mut.errors == 0)
        else "failed"
    )
    return status, findings, mut, ""


def _apply_waivers(result: CheckResult, waivers: Sequence[Waiver]) -> None:
    applied: List[Dict[str, Any]] = []
    for finding in result.findings:
        for waiver in waivers:
            if waiver.matches(finding):
                finding.waived = True
                finding.waiver_id = waiver.id
                applied.append({
                    "waiver_id": waiver.id,
                    "check_id": result.check_id,
                    "rule_id": finding.rule_id,
                    "file": finding.file,
                    "fingerprint": finding.fingerprint,
                    "reason": waiver.reason,
                    "owner": waiver.owner,
                    "expires": waiver.expires,
                })
                break
    result.waivers_applied = applied


def _run_single_check(
    check: CheckDefinition,
    project_root: str,
    waivers: Sequence[Waiver],
    *,
    fix_applied: bool = False,
) -> CheckResult:
    cwd = os.path.abspath(os.path.join(project_root, check.working_dir))
    env = _build_subprocess_env(check, project_root)
    resolved_exe = _resolve_command_executable(check.command, env, cwd)

    tool = ToolIdentity(
        name=check.tool.name,
        version_command=list(check.tool.version_command) if check.tool.version_command else None,
        version=check.tool.version,
        executable=resolved_exe,
    )

    unresolved_status = check.metadata.get("unresolved_status")
    if isinstance(unresolved_status, str) and unresolved_status in CHECK_STATUSES:
        return CheckResult(
            check_id=check.id,
            purpose=check.purpose,
            language=check.language,
            package_scope=check.package_scope,
            tier=check.tier,
            enforcement=check.enforcement,
            profile=check.profile,
            command=list(check.command),
            working_dir=check.working_dir,
            config_files=list(check.config_files),
            tool=tool,
            status=unresolved_status,
            reason=str(check.metadata.get("unresolved_reason") or "Required check prerequisite unresolved"),
            fix_applied=fix_applied,
        )

    if not os.path.isdir(cwd):
        return CheckResult(
            check_id=check.id,
            purpose=check.purpose,
            language=check.language,
            package_scope=check.package_scope,
            tier=check.tier,
            enforcement=check.enforcement,
            profile=check.profile,
            command=list(check.command),
            working_dir=check.working_dir,
            config_files=list(check.config_files),
            tool=tool,
            status="errored",
            reason=f"Working directory does not exist: {check.working_dir}",
            fix_applied=fix_applied,
        )

    if resolved_exe is None:
        return CheckResult(
            check_id=check.id,
            purpose=check.purpose,
            language=check.language,
            package_scope=check.package_scope,
            tier=check.tier,
            enforcement=check.enforcement,
            profile=check.profile,
            command=list(check.command),
            working_dir=check.working_dir,
            config_files=list(check.config_files),
            tool=tool,
            status="unavailable",
            reason=f"Executable not found: {check.command[0]}",
            fix_applied=fix_applied,
        )

    if tool.version is None and tool.version_command:
        tool.version = probe_tool_version(tool.version_command, cwd)

    started = time.monotonic()
    try:
        proc = subprocess.run(
            list(check.command),
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=check.timeout_seconds,
        )
    except FileNotFoundError:
        return CheckResult(
            check_id=check.id,
            purpose=check.purpose,
            language=check.language,
            package_scope=check.package_scope,
            tier=check.tier,
            enforcement=check.enforcement,
            profile=check.profile,
            command=list(check.command),
            working_dir=check.working_dir,
            config_files=list(check.config_files),
            tool=tool,
            status="unavailable",
            reason=f"Executable not found: {check.command[0]}",
            duration_ms=int((time.monotonic() - started) * 1000),
            fix_applied=fix_applied,
        )
    except subprocess.TimeoutExpired:
        return CheckResult(
            check_id=check.id,
            purpose=check.purpose,
            language=check.language,
            package_scope=check.package_scope,
            tier=check.tier,
            enforcement=check.enforcement,
            profile=check.profile,
            command=list(check.command),
            working_dir=check.working_dir,
            config_files=list(check.config_files),
            tool=tool,
            status="errored",
            reason=f"Check timed out after {check.timeout_seconds}s",
            duration_ms=int((time.monotonic() - started) * 1000),
            fix_applied=fix_applied,
        )
    except KeyboardInterrupt:
        return CheckResult(
            check_id=check.id,
            purpose=check.purpose,
            language=check.language,
            package_scope=check.package_scope,
            tier=check.tier,
            enforcement=check.enforcement,
            profile=check.profile,
            command=list(check.command),
            working_dir=check.working_dir,
            config_files=list(check.config_files),
            tool=tool,
            status="errored",
            reason="Check interrupted (KeyboardInterrupt)",
            duration_ms=int((time.monotonic() - started) * 1000),
            fix_applied=fix_applied,
        )
    except OSError as exc:
        return CheckResult(
            check_id=check.id,
            purpose=check.purpose,
            language=check.language,
            package_scope=check.package_scope,
            tier=check.tier,
            enforcement=check.enforcement,
            profile=check.profile,
            command=list(check.command),
            working_dir=check.working_dir,
            config_files=list(check.config_files),
            tool=tool,
            status="errored",
            reason=f"Failed to execute command: {exc}",
            duration_ms=int((time.monotonic() - started) * 1000),
            fix_applied=fix_applied,
        )

    duration_ms = int((time.monotonic() - started) * 1000)

    # Interrupted by OS signal -> NEVER a pass, always errored.
    if proc.returncode < 0:
        return CheckResult(
            check_id=check.id,
            purpose=check.purpose,
            language=check.language,
            package_scope=check.package_scope,
            tier=check.tier,
            enforcement=check.enforcement,
            profile=check.profile,
            command=list(check.command),
            working_dir=check.working_dir,
            config_files=list(check.config_files),
            tool=tool,
            status="errored",
            reason=f"Process interrupted by signal {-proc.returncode}",
            exit_code=proc.returncode,
            duration_ms=duration_ms,
            stdout_excerpt=proc.stdout[:1000],
            stderr_excerpt=proc.stderr[:1000],
            fix_applied=fix_applied,
        )

    findings: List[Finding] = []
    coverage: Optional[CoverageSummary] = None
    mutation: Optional[MutationSummary] = None
    reason = ""
    stdout_excerpt = proc.stdout[:1200]
    stderr_excerpt = proc.stderr[:1200]
    parser = check.parser

    try:
        if parser == "ruff":
            status, findings, reason = _parse_ruff(check, proc.stdout, proc.stderr, proc.returncode, project_root)
        elif parser == "mypy":
            status, findings, reason = _parse_mypy(check, proc.stdout, proc.stderr, proc.returncode, project_root)
        elif parser == "pyright":
            status, findings, reason = _parse_pyright(check, proc.stdout, proc.stderr, proc.returncode, project_root)
        elif parser == "tsc":
            status, findings, reason = _parse_tsc(check, proc.stdout, proc.stderr, proc.returncode, project_root)
        elif parser == "eslint":
            status, findings, reason = _parse_eslint(check, proc.stdout, proc.stderr, proc.returncode, project_root)
        elif parser == "pytest":
            status, findings, reason = _parse_pytest(check, proc.stdout, proc.stderr, proc.returncode, project_root)
        elif parser == "unittest":
            status, findings, reason = _parse_unittest(check, proc.stdout, proc.stderr, proc.returncode, project_root)
        elif parser == "node-test":
            status, findings, reason = _parse_node_test(check, proc.stdout, proc.stderr, proc.returncode, project_root)
        elif parser == "cargo-json":
            status, findings, reason = _parse_cargo_json(check, proc.stdout, proc.stderr, proc.returncode, project_root)
        elif parser == "clang-tidy":
            status, findings, reason = _parse_clang_tidy(check, proc.stdout, proc.stderr, proc.returncode, project_root)
        elif parser == "command":
            status, findings, reason = _parse_command_only(check, proc.stdout, proc.stderr, proc.returncode)
        elif parser == "cmake-runner":
            status, findings, reason, stage_out, stage_err = _parse_cmake_runner(
                check, proc.stdout, proc.stderr, proc.returncode
            )
            stdout_excerpt = stage_out[:1200]
            stderr_excerpt = stage_err[:1200]
        elif parser in ("ast-grep", "structural"):
            status, findings, reason = _parse_ast_grep(check, proc.stdout, proc.stderr, proc.returncode, project_root)
        elif parser == "coverage-py":
            status, coverage, reason = _parse_coverage_py(check, proc.stdout, proc.stderr, proc.returncode)
        elif parser == "mutation-json":
            status, findings, mutation, reason = _parse_mutation_json(check, proc.stdout, proc.stderr, proc.returncode)
        elif parser == "stryker":
            status, findings, mutation, reason = _parse_stryker(check, proc.stdout, proc.stderr, proc.returncode, project_root)
        elif parser == "mutmut":
            mutation = parse_mutmut_output(proc.stdout + "\n" + proc.stderr)
            status = "passed" if (proc.returncode == 0 and mutation.surviving == 0) else "failed"
        else:
            status = "passed" if proc.returncode == 0 else "failed"
            if status == "failed":
                excerpt = (proc.stderr or proc.stdout).strip().splitlines()
                first_line = excerpt[0][:240] if excerpt else f"Command exited with code {proc.returncode}"
                findings.append(
                    Finding(
                        check_id=check.id,
                        rule_id=f"{check.purpose}-failed",
                        file="",
                        severity="error" if check.enforcement == "required" else "advisory",
                        enforcement=check.enforcement,
                        message=first_line,
                    )
                )
    except ValueError as exc:
        status = "errored"
        findings = []
        reason = f"Parser failure: {exc}"

    result = CheckResult(
        check_id=check.id,
        purpose=check.purpose,
        language=check.language,
        package_scope=check.package_scope,
        tier=check.tier,
        enforcement=check.enforcement,
        profile=check.profile,
        command=list(check.command),
        working_dir=check.working_dir,
        config_files=list(check.config_files),
        tool=tool,
        status=status,
        reason=reason,
        exit_code=proc.returncode,
        duration_ms=duration_ms,
        findings=findings,
        coverage=coverage,
        mutation=mutation,
        report_path=check.report_path,
        stdout_excerpt=stdout_excerpt,
        stderr_excerpt=stderr_excerpt,
        fix_applied=fix_applied,
    )
    _apply_waivers(result, waivers)
    return result


def _is_selected(
    check: CheckDefinition,
    *,
    tier: str,
    check_ids: Optional[Sequence[str]],
    profiles: Optional[Sequence[str]],
) -> Tuple[bool, str]:
    if not check.enabled:
        return False, str(check.metadata.get("disabled_reason") or "disabled_in_policy")
    if check_ids:
        if check.id in check_ids:
            return True, ""
        return False, "filtered_by_check_id"
    if profiles:
        if check.profile in profiles:
            return True, ""
        return False, "filtered_by_profile"
    if TIER_ORDER.get(check.tier, 0) <= TIER_ORDER.get(tier, 0):
        return True, ""
    return False, f"tier_filtered:{tier}"


def _run_fix_step(check: CheckDefinition, project_root: str) -> Tuple[bool, str]:
    """Run one explicit fix command sequentially; returns (succeeded, message)."""
    if not check.fix_command:
        return False, "no_fix_command"
    if check.metadata.get("unresolved_status"):
        return False, str(check.metadata.get("unresolved_reason") or "unresolved")
    cwd = os.path.abspath(os.path.join(project_root, check.working_dir))
    env = _build_subprocess_env(check, project_root)
    resolved_exe = _resolve_command_executable(check.fix_command, env, cwd)
    if resolved_exe is None:
        return False, f"Fix executable not found: {check.fix_command[0]}"
    try:
        proc = subprocess.run(
            list(check.fix_command),
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=check.timeout_seconds,
        )
        return proc.returncode == 0, (proc.stderr or proc.stdout).strip()[:300]
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)


def execute_quality_policy(
    policy: QualityPolicy,
    *,
    mode: str = "check",  # check | fix
    tier: str = "fast",
    check_ids: Optional[Sequence[str]] = None,
    profiles: Optional[Sequence[str]] = None,
    skip_checks: Optional[Sequence[str]] = None,
    baseline_path: Optional[str] = None,
    allow_preexisting_baseline: Optional[bool] = None,
) -> Dict[str, Any]:
    """Execute selected checks (or explicit sequential fix + recheck) and produce normalized report."""
    if mode not in ("check", "fix"):
        raise ValueError(f"Unsupported execution mode: {mode!r}")

    project_root = policy.project_root
    skip_set = set(skip_checks or ())
    effective_allow_preexisting = (
        policy.allow_preexisting_baseline
        if allow_preexisting_baseline is None
        else allow_preexisting_baseline
    )

    resolved_baseline_path = baseline_path or policy.baseline_path
    baseline_data: Optional[Dict[str, Any]] = None
    baseline_error: Optional[str] = None
    if resolved_baseline_path:
        abs_b = (
            resolved_baseline_path
            if os.path.isabs(resolved_baseline_path)
            else os.path.join(project_root, resolved_baseline_path)
        )
        try:
            baseline_data = load_baseline(abs_b)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            baseline_error = str(exc)

    # Determine selected checks and skipped checks.
    selected: List[CheckDefinition] = []
    results: List[CheckResult] = []
    explicitly_skipped_required: List[str] = []

    for chk in policy.checks:
        if chk.id in skip_set:
            if chk.enforcement == "required":
                explicitly_skipped_required.append(chk.id)
            results.append(
                CheckResult(
                    check_id=chk.id,
                    purpose=chk.purpose,
                    language=chk.language,
                    package_scope=chk.package_scope,
                    tier=chk.tier,
                    enforcement=chk.enforcement,
                    profile=chk.profile,
                    command=list(chk.command),
                    working_dir=chk.working_dir,
                    config_files=list(chk.config_files),
                    tool=chk.tool,
                    status="not_run",
                    reason="explicitly_skipped",
                )
            )
            continue

        run_it, skip_reason = _is_selected(
            chk, tier=tier, check_ids=check_ids, profiles=profiles
        )
        if not run_it:
            results.append(
                CheckResult(
                    check_id=chk.id,
                    purpose=chk.purpose,
                    language=chk.language,
                    package_scope=chk.package_scope,
                    tier=chk.tier,
                    enforcement=chk.enforcement,
                    profile=chk.profile,
                    command=list(chk.command),
                    working_dir=chk.working_dir,
                    config_files=list(chk.config_files),
                    tool=chk.tool,
                    status="not_run",
                    reason=skip_reason,
                )
            )
            continue

        selected.append(chk)

    # Explicit fix mode: execute fixers sequentially (serialized by conflict group,
    # never concurrent writers), record changed files, then recheck all selected checks.
    fix_changes: Dict[str, Any] = {
        "fix_mode": mode == "fix",
        "fixers_run": [],
        "files_modified": [],
    }
    fixed_ids = set()
    if mode == "fix":
        before_snap = _snapshot_tree_hashes(project_root)
        # Deterministic sequential order grouped by write_conflict_group:
        # run non-format fixers (e.g. lint --fix) BEFORE formatters so formatting
        # is applied cleanly to the final fixed source.
        fixable = sorted(
            [c for c in selected if c.fix_command],
            key=lambda c: (
                c.write_conflict_group or c.package_scope,
                1 if c.purpose == "format" else 0,
                c.id,
            ),
        )
        for chk in fixable:
            ok, msg = _run_fix_step(chk, project_root)
            fixed_ids.add(chk.id)
            fix_changes["fixers_run"].append({
                "check_id": chk.id,
                "command": list(chk.fix_command or []),
                "write_conflict_group": chk.write_conflict_group,
                "succeeded": ok,
                "note": msg,
            })
        after_snap = _snapshot_tree_hashes(project_root)
        fix_changes["files_modified"] = _diff_snapshots(before_snap, after_snap)

    # Execute selected checks (non-fixing check commands).
    executed_results: List[CheckResult] = []
    for chk in selected:
        res = _run_single_check(
            chk,
            project_root,
            policy.waivers,
            fix_applied=(chk.id in fixed_ids),
        )
        executed_results.append(res)

    # Preserve policy check order in final results list.
    by_id = {r.check_id: r for r in results + executed_results}
    ordered_results = [by_id[c.id] for c in policy.checks if c.id in by_id]

    # Apply baseline comparison (identity-aware, preserving raw failed status).
    baseline_summary = apply_baseline_comparison(ordered_results, baseline_data)
    if baseline_error:
        baseline_summary["baseline_error"] = baseline_error

    # Capture checked code state AFTER any fixes (so evidence matches the verified tree).
    all_configs = collect_policy_config_files(policy)
    code_state = capture_code_state(
        project_root,
        policy_sha256=policy.policy_sha256,
        config_files=all_configs,
    )

    # Compute overall_status and acceptance_status without ever disguising errors/skips.
    has_error = bool(baseline_error) or any(r.status == "errored" for r in ordered_results)
    has_incomplete_required = bool(explicitly_skipped_required) or any(
        r.enforcement == "required" and r.status in ("unavailable", "not_applicable")
        for r in ordered_results
    )
    failing_required = [
        r for r in ordered_results
        if r.enforcement == "required" and r.status == "failed"
    ]
    advisory_findings = sum(
        len([f for f in r.findings if not f.waived])
        for r in ordered_results
        if r.enforcement == "advisory"
    )
    nonfatal_warning_findings = sum(
        len([f for f in r.findings if not f.waived and f.severity == "warning"])
        for r in ordered_results
        if r.enforcement == "required" and r.status == "passed"
    )
    all_waivers_applied = [w for r in ordered_results for w in r.waivers_applied]

    if has_error:
        overall_status = "errored"
        acceptance_status = "errored"
    elif has_incomplete_required:
        overall_status = "incomplete"
        acceptance_status = "incomplete"
    elif failing_required:
        overall_status = "failed"
        all_waived = all(
            bool(r.findings) and all(f.waived for f in r.findings)
            for r in failing_required
        )
        all_preexisting_only = (
            effective_allow_preexisting
            and baseline_summary.get("baseline_used") is True
            and baseline_summary.get("introduced_count", 0) == 0
            and all(r.baseline_classification == "pre_existing_only" for r in failing_required)
        )
        if all_waived:
            acceptance_status = "accepted_with_waivers"
        elif all_preexisting_only:
            acceptance_status = "accepted_with_baseline_debt"
        else:
            acceptance_status = "failed"
    else:
        overall_status = "passed"
        acceptance_status = (
            "passed_with_advisories"
            if (advisory_findings > 0 or nonfatal_warning_findings > 0)
            else "passed"
        )

    status_counts: Dict[str, int] = {}
    for r in ordered_results:
        status_counts[r.status] = status_counts.get(r.status, 0) + 1

    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "mode": mode,
        "tier": tier,
        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "project_root": project_root,
        "overall_status": overall_status,
        "acceptance_status": acceptance_status,
        "code_state": code_state.to_dict(),
        "policy_identity": {
            "policy_path": policy.policy_path,
            "policy_sha256": policy.policy_sha256,
            "disabled_profiles": list(policy.disabled_profiles),
            "allow_preexisting_baseline": effective_allow_preexisting,
        },
        "summary_counts": {
            "checks_total": len(ordered_results),
            "by_status": status_counts,
            "required_failed": len(failing_required),
            "advisory_findings": advisory_findings,
            "waivers_applied": len(all_waivers_applied),
        },
        "baseline_summary": baseline_summary,
        "waivers_applied": all_waivers_applied,
        "skipped_or_unsupported": list(policy.skipped_capabilities),
        "fix_changes": fix_changes,
        "results": [r.to_dict() for r in ordered_results],
    }


def exit_code_for_report(report: Dict[str, Any]) -> int:
    acc = report.get("acceptance_status")
    if acc in ("passed", "passed_with_advisories", "accepted_with_baseline_debt", "accepted_with_waivers"):
        return 0
    if acc in ("errored", "incomplete"):
        return 2
    return 1


def format_human_summary(report: Dict[str, Any]) -> str:
    """Render a concise, actionable human-readable summary of a quality report."""
    lines = [
        f"System2 Quality Report ({report.get('mode', 'check')}, tier={report.get('tier', 'fast')})",
        f"  Overall status:    {report.get('overall_status')}",
        f"  Acceptance status: {report.get('acceptance_status')}",
    ]
    cs = report.get("code_state") or {}
    if cs.get("git_repo"):
        head = (cs.get("git_head") or "unborn")[:12]
        dirty = "dirty" if cs.get("git_dirty") else "clean"
        lines.append(f"  Code state:        git={head} ({dirty}), watched={cs.get('watched_files_sha256', '')[:12]}")
    else:
        lines.append(f"  Code state:        non-git, watched={cs.get('watched_files_sha256', '')[:12]}")

    fix_info = report.get("fix_changes") or {}
    if fix_info.get("fix_mode"):
        modified = fix_info.get("files_modified") or []
        lines.append(f"  Fix changes:       {len(modified)} file(s) modified")

    bs = report.get("baseline_summary") or {}
    if bs.get("baseline_used"):
        lines.append(
            "  Baseline diff:     "
            f"introduced={bs.get('introduced_count', 0)}, "
            f"pre_existing={bs.get('pre_existing_count', 0)}, "
            f"resolved={bs.get('resolved_count', 0)}, "
            f"env/flaky={bs.get('environmental_or_flaky_count', 0)}"
        )

    lines.append("\nChecks:")
    for r in report.get("results", []):
        tag = f"[{r['status'].upper()}]"
        enf = r["enforcement"]
        extra = []
        if r.get("reason"):
            extra.append(r["reason"])
        if r.get("findings"):
            extra.append(f"{len(r['findings'])} finding(s)")
        if r.get("coverage"):
            cov = r["coverage"]
            extra.append(f"coverage({cov['metric']})={cov['percent']}% ({cov['covered']}/{cov['total']})")
        if r.get("mutation"):
            mut = r["mutation"]
            extra.append(
                f"mutation: killed={mut['killed']}, surviving={mut['surviving']}, "
                f"timeouts={mut['timeouts']}, errors={mut['errors']}, score={mut['score']}%"
            )
        suffix = f" -- {'; '.join(extra)}" if extra else ""
        lines.append(f"  {tag:16} {r['check_id']} ({enf}, {r['tier']}){suffix}")
        for f in r.get("findings", [])[:5]:
            loc = f"{f['file']}:{f['line']}" if f.get("file") and f.get("line") else f.get("file") or "-"
            flags = []
            if f.get("waived"):
                flags.append(f"waived:{f.get('waiver_id')}")
            if f.get("baseline_state") and f["baseline_state"] != "unclassified":
                flags.append(f["baseline_state"])
            flag_str = f" ({', '.join(flags)})" if flags else ""
            lines.append(f"      - {f['rule_id']} @ {loc}: {f['message']}{flag_str}")
        if len(r.get("findings", [])) > 5:
            lines.append(f"      ... and {len(r['findings']) - 5} more finding(s)")

    skipped = report.get("skipped_or_unsupported") or []
    if skipped:
        lines.append("\nUnavailable / Not applicable capabilities:")
        for item in skipped:
            lines.append(f"  - {item.get('capability')}: {item.get('status')} ({item.get('reason')})")

    return "\n".join(lines) + "\n"
