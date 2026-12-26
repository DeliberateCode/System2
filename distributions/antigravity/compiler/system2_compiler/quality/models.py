"""Core data models for System2 shared cross-language quality checks."""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple

POLICY_SCHEMA_VERSION = "system2-quality-policy/1.0.0"
REPORT_SCHEMA_VERSION = "system2-quality-report/1.0.0"
BASELINE_SCHEMA_VERSION = "system2-quality-baseline/1.0.0"

CHECK_STATUSES: Tuple[str, ...] = (
    "passed",
    "failed",
    "errored",
    "not_run",
    "unavailable",
    "not_applicable",
)

ENFORCEMENTS: Tuple[str, ...] = ("required", "advisory")
TIERS: Tuple[str, ...] = ("fast", "task", "deep")
TIER_ORDER: Dict[str, int] = {"fast": 0, "task": 1, "deep": 2}


def normalize_message(text: str) -> str:
    """Collapse volatile whitespace for stable finding fingerprints."""
    return " ".join((text or "").strip().split())


def compute_finding_fingerprint(
    check_id: str,
    rule_id: str,
    file_path: str,
    symbol: str,
    message: str,
    code_excerpt: str = "",
) -> str:
    """Compute a deterministic finding fingerprint independent of raw line drift."""
    parts = [
        check_id.strip(),
        rule_id.strip(),
        file_path.replace("\\", "/").strip(),
        symbol.strip(),
        normalize_message(message),
        normalize_message(code_excerpt),
    ]
    payload = "\0".join(parts).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:20]


@dataclass
class ToolIdentity:
    """Reference to an underlying quality tool and how to inspect its version."""

    name: str
    version_command: Optional[List[str]] = None
    version: Optional[str] = None
    executable: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "version_command": list(self.version_command) if self.version_command else None,
            "version": self.version,
            "executable": self.executable,
        }


@dataclass
class Waiver:
    """Explicit exception/waiver for a check or rule; never hides underlying findings."""

    id: str
    check_id: str
    reason: str
    rule_id: Optional[str] = None
    file: Optional[str] = None
    symbol: Optional[str] = None
    owner: Optional[str] = None
    expires: Optional[str] = None

    def matches(self, finding: "Finding") -> bool:
        if self.check_id != "*" and self.check_id != finding.check_id:
            return False
        if self.rule_id and self.rule_id != finding.rule_id:
            return False
        if self.file and self.file.replace("\\", "/") != finding.file.replace("\\", "/"):
            return False
        if self.symbol and self.symbol != finding.symbol:
            return False
        return True

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Finding:
    """Normalized diagnostic finding emitted by a linter, type-checker, test, or structural rule."""

    check_id: str
    rule_id: str
    message: str
    file: str = ""
    line: Optional[int] = None
    column: Optional[int] = None
    symbol: str = ""
    severity: str = "error"
    enforcement: str = "required"
    code_excerpt: str = ""
    fingerprint: str = ""
    waived: bool = False
    waiver_id: Optional[str] = None
    baseline_state: str = "unclassified"  # pre_existing | introduced | environmental_or_flaky | unclassified
    detail: Optional[Dict[str, Any]] = None

    def __post_init__(self) -> None:
        self.file = self.file.replace("\\", "/")
        if not self.fingerprint:
            self.fingerprint = compute_finding_fingerprint(
                self.check_id,
                self.rule_id,
                self.file,
                self.symbol,
                self.message,
                self.code_excerpt,
            )

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        if data["detail"] is None:
            data.pop("detail")
        return data


@dataclass
class CheckDefinition:
    """Shared contract entry referencing one repository check."""

    id: str
    purpose: str
    language: str
    command: List[str]
    working_dir: str = "."
    package_scope: str = "."
    config_files: List[str] = field(default_factory=list)
    tool: ToolIdentity = field(default_factory=lambda: ToolIdentity(name="unknown"))
    enforcement: str = "required"
    tier: str = "fast"
    profile: Optional[str] = None
    enabled: bool = True
    fix_command: Optional[List[str]] = None
    timeout_seconds: int = 120
    parser: str = "auto"
    report_path: Optional[str] = None
    write_conflict_group: Optional[str] = None
    source: str = "discovered"  # discovered | configured | builtin
    env: Dict[str, str] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "purpose": self.purpose,
            "language": self.language,
            "package_scope": self.package_scope,
            "command": list(self.command),
            "fix_command": list(self.fix_command) if self.fix_command else None,
            "working_dir": self.working_dir,
            "config_files": list(self.config_files),
            "tool": self.tool.to_dict(),
            "enforcement": self.enforcement,
            "tier": self.tier,
            "profile": self.profile,
            "enabled": self.enabled,
            "timeout_seconds": self.timeout_seconds,
            "parser": self.parser,
            "report_path": self.report_path,
            "write_conflict_group": self.write_conflict_group,
            "source": self.source,
            "metadata": dict(self.metadata),
        }


@dataclass
class CoverageSummary:
    """Coverage report preserving actual metric (statement/line/branch) and scope."""

    metric: str  # statement | line | branch | mixed
    scope: str
    covered: int
    total: int
    percent: float
    branch_covered: Optional[int] = None
    branch_total: Optional[int] = None
    branch_percent: Optional[float] = None
    line_covered: Optional[int] = None
    line_total: Optional[int] = None
    line_percent: Optional[float] = None
    statement_covered: Optional[int] = None
    statement_total: Optional[int] = None
    statement_percent: Optional[float] = None
    source_tool: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class MutationSummary:
    """Normalized mutation testing metrics preserving scope, operators, and denominator."""

    code_scope: List[str]
    test_scope: List[str]
    operators: List[str]
    config: Dict[str, Any]
    killed: int
    surviving: int
    equivalent_or_excluded: int
    errors: int
    timeouts: int
    denominator: int
    denominator_formula: str
    score: Optional[float]
    no_coverage: int = 0
    survivors: List[Dict[str, Any]] = field(default_factory=list)
    source_tool: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class CheckResult:
    """Normalized execution outcome for a single check."""

    check_id: str
    purpose: str
    language: str
    package_scope: str
    tier: str
    enforcement: str
    profile: Optional[str]
    command: List[str]
    working_dir: str
    config_files: List[str]
    tool: ToolIdentity
    status: str  # One of CHECK_STATUSES
    reason: str = ""
    exit_code: Optional[int] = None
    duration_ms: int = 0
    findings: List[Finding] = field(default_factory=list)
    waivers_applied: List[Dict[str, Any]] = field(default_factory=list)
    baseline_classification: str = "no_baseline"
    coverage: Optional[CoverageSummary] = None
    mutation: Optional[MutationSummary] = None
    report_path: Optional[str] = None
    stdout_excerpt: str = ""
    stderr_excerpt: str = ""
    fix_applied: bool = False

    def __post_init__(self) -> None:
        if self.status not in CHECK_STATUSES:
            raise ValueError(f"Invalid check status: {self.status!r}")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "check_id": self.check_id,
            "purpose": self.purpose,
            "language": self.language,
            "package_scope": self.package_scope,
            "tier": self.tier,
            "enforcement": self.enforcement,
            "profile": self.profile,
            "command": list(self.command),
            "working_dir": self.working_dir,
            "config_files": list(self.config_files),
            "tool": self.tool.to_dict(),
            "status": self.status,
            "reason": self.reason,
            "exit_code": self.exit_code,
            "duration_ms": self.duration_ms,
            "findings": [f.to_dict() for f in self.findings],
            "waivers_applied": list(self.waivers_applied),
            "baseline_classification": self.baseline_classification,
            "coverage": self.coverage.to_dict() if self.coverage else None,
            "mutation": self.mutation.to_dict() if self.mutation else None,
            "report_path": self.report_path,
            "stdout_excerpt": self.stdout_excerpt,
            "stderr_excerpt": self.stderr_excerpt,
            "fix_applied": self.fix_applied,
        }


@dataclass
class CodeState:
    """Checked code state snapshot for practical freshness verification."""

    git_repo: bool
    git_head: Optional[str]
    git_dirty: Optional[bool]
    tracked_diff_sha256: Optional[str]
    untracked_files_sha256: Optional[str]
    watched_files_sha256: str
    watched_file_count: int
    policy_sha256: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class QualityPolicy:
    """Resolved effective quality policy for a repository."""

    schema_version: str
    project_root: str
    policy_path: Optional[str]
    policy_sha256: str
    allow_preexisting_baseline: bool = False
    baseline_path: Optional[str] = None
    disabled_profiles: List[str] = field(default_factory=list)
    checks: List[CheckDefinition] = field(default_factory=list)
    waivers: List[Waiver] = field(default_factory=list)
    skipped_capabilities: List[Dict[str, Any]] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    workspaces: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "project_root": self.project_root,
            "policy_path": self.policy_path,
            "policy_sha256": self.policy_sha256,
            "allow_preexisting_baseline": self.allow_preexisting_baseline,
            "baseline_path": self.baseline_path,
            "disabled_profiles": list(self.disabled_profiles),
            "workspaces": list(self.workspaces),
            "checks": [c.to_dict() for c in self.checks],
            "waivers": [w.to_dict() for w in self.waivers],
            "skipped_capabilities": list(self.skipped_capabilities),
            "warnings": list(self.warnings),
        }

    def canonical_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, indent=2) + "\n"
