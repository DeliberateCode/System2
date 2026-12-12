"""Baseline snapshot creation and identity-aware regression comparison."""
from __future__ import annotations

import datetime
import json
from collections import Counter
from typing import Any, Dict, List, Optional, Sequence

from .models import BASELINE_SCHEMA_VERSION, CheckResult


def _is_opaque_finding_dict(entry: Dict[str, Any]) -> bool:
    detail = entry.get("detail")
    return isinstance(detail, dict) and detail.get("baseline_eligible") is False


def _is_opaque_finding(finding: Any) -> bool:
    detail = getattr(finding, "detail", None)
    return isinstance(detail, dict) and detail.get("baseline_eligible") is False


def build_baseline_snapshot(report: Dict[str, Any]) -> Dict[str, Any]:
    """Capture current findings (by stable fingerprint, not just counts) as a baseline."""
    entries: List[Dict[str, Any]] = []
    failing_checks: List[str] = []
    for result in report.get("results", []):
        check_id = result.get("check_id", "")
        result_findings = result.get("findings", [])
        has_opaque = any(_is_opaque_finding_dict(f) for f in result_findings)
        if result.get("status") == "failed" and not has_opaque:
            failing_checks.append(check_id)
        for finding in result_findings:
            if _is_opaque_finding_dict(finding):
                continue
            entries.append({
                "check_id": finding.get("check_id", check_id),
                "rule_id": finding.get("rule_id", ""),
                "file": finding.get("file", ""),
                "symbol": finding.get("symbol", ""),
                "message": finding.get("message", ""),
                "fingerprint": finding.get("fingerprint", ""),
                "enforcement": finding.get("enforcement", result.get("enforcement", "required")),
            })
    return {
        "schema_version": BASELINE_SCHEMA_VERSION,
        "captured_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "code_state": report.get("code_state"),
        "policy_identity": report.get("policy_identity"),
        "failing_checks": sorted(set(failing_checks)),
        "findings": entries,
    }


def load_baseline(path: str) -> Dict[str, Any]:
    """Load and validate a baseline JSON snapshot."""
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict) or not isinstance(data.get("findings"), list):
        raise ValueError(f"Malformed baseline file: {path}")
    return data


def apply_baseline_comparison(
    results: Sequence[CheckResult],
    baseline: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """Compare current CheckResults against baseline using finding fingerprints (multiset).

    Crucial invariants:
    - Removing one old finding and introducing one new finding is detected as
      1 resolved + 1 introduced (never disguised as "no regression" by raw count).
    - A pre-existing failed check REMAINS ``status == "failed"``; baseline
      classification is recorded separately so baseline debt stays visible.
    - Environmental/errored checks are classified as ``environmental_or_flaky``
      rather than silently passed.
    """
    if baseline is None:
        return {
            "baseline_used": False,
            "pre_existing_count": 0,
            "introduced_count": 0,
            "resolved_count": 0,
            "environmental_or_flaky_count": 0,
            "introduced_findings": [],
            "resolved_findings": [],
        }

    baseline_entries = baseline.get("findings", [])
    baseline_failing_checks = set(baseline.get("failing_checks", []))

    # Group baseline fingerprints per check_id as multisets.
    by_check_counts: Dict[str, Counter] = {}
    by_check_samples: Dict[str, Dict[str, List[Dict[str, Any]]]] = {}
    for entry in baseline_entries:
        cid = str(entry.get("check_id", ""))
        fp = str(entry.get("fingerprint", ""))
        if not fp:
            continue
        by_check_counts.setdefault(cid, Counter())[fp] += 1
        by_check_samples.setdefault(cid, {}).setdefault(fp, []).append(entry)

    pre_existing_count = 0
    introduced_count = 0
    resolved_count = 0
    env_flaky_count = 0
    opaque_failure_count = 0
    introduced_list: List[Dict[str, Any]] = []
    resolved_list: List[Dict[str, Any]] = []

    executed_check_ids = set()

    for res in results:
        cid = res.check_id
        if res.status in ("not_run", "not_applicable"):
            res.baseline_classification = "not_evaluated"
            continue
        if res.status in ("errored", "unavailable"):
            res.baseline_classification = "environmental_or_flaky"
            env_flaky_count += 1
            for f in res.findings:
                f.baseline_state = "environmental_or_flaky"
            continue

        executed_check_ids.add(cid)
        remaining = Counter(by_check_counts.get(cid, Counter()))
        check_pre = 0
        check_intro = 0
        check_opaque = 0

        for f in res.findings:
            if _is_opaque_finding(f):
                f.baseline_state = "unclassified"
                check_opaque += 1
                opaque_failure_count += 1
                continue
            if remaining.get(f.fingerprint, 0) > 0:
                remaining[f.fingerprint] -= 1
                f.baseline_state = "pre_existing"
                pre_existing_count += 1
                check_pre += 1
            else:
                f.baseline_state = "introduced"
                introduced_count += 1
                check_intro += 1
                introduced_list.append({
                    "check_id": cid,
                    "rule_id": f.rule_id,
                    "file": f.file,
                    "line": f.line,
                    "symbol": f.symbol,
                    "message": f.message,
                    "fingerprint": f.fingerprint,
                    "enforcement": f.enforcement,
                })

        # Any fingerprints left in `remaining` were resolved.
        for fp, count in remaining.items():
            if count <= 0:
                continue
            samples = by_check_samples.get(cid, {}).get(fp, [])
            for idx in range(count):
                sample = samples[idx] if idx < len(samples) else {"check_id": cid, "fingerprint": fp}
                resolved_count += 1
                resolved_list.append({
                    "check_id": cid,
                    "rule_id": sample.get("rule_id", ""),
                    "file": sample.get("file", ""),
                    "symbol": sample.get("symbol", ""),
                    "message": sample.get("message", ""),
                    "fingerprint": fp,
                })

        if res.status == "passed":
            if check_intro > 0:
                res.baseline_classification = "introduced_warnings"
            elif check_pre > 0:
                res.baseline_classification = "pre_existing_only"
            else:
                res.baseline_classification = "clean"
        elif res.status == "failed":
            if check_intro > 0:
                res.baseline_classification = "introduced_regression"
            elif check_opaque > 0:
                # Opaque command-level failures lack stable finding identity and
                # cannot qualify as pre-existing baseline debt.
                res.baseline_classification = "opaque_command_failure"
            elif check_pre > 0 or (not res.findings and cid in baseline_failing_checks):
                res.baseline_classification = "pre_existing_only"
            else:
                # Failed without structured findings and was NOT failing in baseline.
                res.baseline_classification = "introduced_regression"
                introduced_count += 1
                introduced_list.append({
                    "check_id": cid,
                    "rule_id": "check-failed",
                    "file": "",
                    "line": None,
                    "symbol": "",
                    "message": res.reason or f"Check {cid} failed (was not failing in baseline)",
                    "fingerprint": f"check-failed:{cid}",
                    "enforcement": res.enforcement,
                })

    summary: Dict[str, Any] = {
        "baseline_used": True,
        "pre_existing_count": pre_existing_count,
        "introduced_count": introduced_count,
        "resolved_count": resolved_count,
        "environmental_or_flaky_count": env_flaky_count,
        "introduced_findings": introduced_list,
        "resolved_findings": resolved_list,
    }
    if opaque_failure_count > 0:
        summary["opaque_failure_count"] = opaque_failure_count
    return summary
