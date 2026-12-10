"""Shared, cross-language quality policy, discovery, execution, and evidence package."""
from __future__ import annotations

from .baseline import apply_baseline_comparison, build_baseline_snapshot, load_baseline
from .evidence import capture_code_state, verify_report_freshness
from .models import (
    BASELINE_SCHEMA_VERSION,
    CHECK_STATUSES,
    POLICY_SCHEMA_VERSION,
    REPORT_SCHEMA_VERSION,
    CheckDefinition,
    CheckResult,
    CodeState,
    CoverageSummary,
    Finding,
    MutationSummary,
    QualityPolicy,
    ToolIdentity,
    Waiver,
)
from .policy import DEFAULT_POLICY_RELPATH, PolicyValidationError, load_quality_policy
from .runner import execute_quality_policy, exit_code_for_report, format_human_summary

__all__ = [
    "BASELINE_SCHEMA_VERSION",
    "CHECK_STATUSES",
    "DEFAULT_POLICY_RELPATH",
    "POLICY_SCHEMA_VERSION",
    "REPORT_SCHEMA_VERSION",
    "CheckDefinition",
    "CheckResult",
    "CodeState",
    "CoverageSummary",
    "Finding",
    "MutationSummary",
    "PolicyValidationError",
    "QualityPolicy",
    "ToolIdentity",
    "Waiver",
    "apply_baseline_comparison",
    "build_baseline_snapshot",
    "capture_code_state",
    "execute_quality_policy",
    "exit_code_for_report",
    "format_human_summary",
    "load_baseline",
    "load_quality_policy",
    "verify_report_freshness",
]
