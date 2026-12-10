"""Thin report normalizers for established mutation-testing tools (StrykerJS, mutmut)."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from .models import MutationSummary


def parse_stryker_report(data: Dict[str, Any]) -> MutationSummary:
    """Parse a StrykerJS / mutation-testing-elements JSON report into MutationSummary."""
    files = data.get("files")
    if not isinstance(files, dict):
        raise ValueError("Malformed Stryker report: missing 'files' object")

    killed = 0
    surviving = 0
    no_coverage = 0
    equivalent_or_excluded = 0
    errors = 0
    timeouts = 0
    operators = set()
    survivors: List[Dict[str, Any]] = []
    code_scope = sorted(files.keys())

    for rel_path, file_entry in files.items():
        if not isinstance(file_entry, dict):
            continue
        for m in file_entry.get("mutants", []) or []:
            if not isinstance(m, dict):
                continue
            status = str(m.get("status", ""))
            mutator = str(m.get("mutatorName", "unknown"))
            operators.add(mutator)
            if status == "Killed":
                killed += 1
            elif status == "Survived":
                surviving += 1
                loc = m.get("location") or {}
                start = loc.get("start") or {}
                survivors.append({
                    "id": str(m.get("id", "")),
                    "file": rel_path,
                    "line": start.get("line"),
                    "operator": mutator,
                    "description": str(m.get("replacement", "")),
                    "diagnosis_note": (
                        "Surviving mutant requires diagnosis: missing assertion, "
                        "equivalent behavior, inappropriate scope, or tooling issue."
                    ),
                })
            elif status == "NoCoverage":
                no_coverage += 1
            elif status == "Timeout":
                timeouts += 1
            elif status in ("Ignored", "Pending"):
                equivalent_or_excluded += 1
            elif status in ("CompileError", "RuntimeError"):
                errors += 1

    detected = killed + timeouts
    undetected = surviving + no_coverage
    denominator = detected + undetected
    score = round((detected / denominator) * 100.0, 2) if denominator > 0 else None
    test_files = data.get("testFiles")
    test_scope = sorted(test_files.keys()) if isinstance(test_files, dict) else []

    return MutationSummary(
        code_scope=code_scope,
        test_scope=test_scope,
        operators=sorted(operators),
        config=dict(data.get("config") or {}),
        killed=killed,
        surviving=surviving,
        equivalent_or_excluded=equivalent_or_excluded,
        errors=errors,
        timeouts=timeouts,
        denominator=denominator,
        denominator_formula="(killed + timeouts) / (killed + timeouts + surviving + no_coverage) (StrykerJS detected/undetected)",
        score=score,
        no_coverage=no_coverage,
        survivors=survivors,
        source_tool="stryker",
    )


def parse_mutmut_output(text: str, code_scope: Optional[List[str]] = None) -> MutationSummary:
    """Parse mutmut summary output into MutationSummary."""
    def _extract(pattern: str) -> int:
        m = re.search(pattern, text, re.IGNORECASE)
        return int(m.group(1)) if m else 0

    killed = _extract(r"(?:killed[:\s]+|🎉\s*)(\d+)")
    surviving = _extract(r"(?:survived[:\s]+|🙁\s*)(\d+)")
    timeouts = _extract(r"(?:timeout[s]?[:\s]+|⏰\s*)(\d+)")
    skipped = _extract(r"(?:skipped[:\s]+|🔇\s*)(\d+)")
    errors = _extract(r"(?:suspicious[:\s]+|errors?[:\s]+|🤔\s*)(\d+)")

    denominator = killed + surviving
    score = round((killed / denominator) * 100.0, 2) if denominator > 0 else None
    return MutationSummary(
        code_scope=list(code_scope or []),
        test_scope=[],
        operators=["mutmut"],
        config={},
        killed=killed,
        surviving=surviving,
        equivalent_or_excluded=skipped,
        errors=errors,
        timeouts=timeouts,
        denominator=denominator,
        denominator_formula="killed + surviving",
        score=score,
        survivors=[],
        source_tool="mutmut",
    )
