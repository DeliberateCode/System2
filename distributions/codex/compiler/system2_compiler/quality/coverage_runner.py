"""Thin coverage.py helper preserving actual statement/line/branch metrics without dirtying the repo."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from typing import Any, Dict, Optional, Sequence


def run_python_coverage(
    project_root: str,
    coverage_bin: str,
    test_command: Sequence[str],
    *,
    scope: str = ".",
) -> Dict[str, Any]:
    """Run coverage.py into a temporary data file and emit normalized JSON metrics."""
    root_abs = os.path.abspath(project_root)
    with tempfile.TemporaryDirectory(prefix="s2-cov-") as tmp:
        data_file = os.path.join(tmp, ".coverage")
        json_out = os.path.join(tmp, "coverage.json")
        env = dict(os.environ)
        env["COVERAGE_FILE"] = data_file

        cmd = [coverage_bin, "run", "--data-file", data_file]
        # Invoke pytest/unittest via module if command is pytest or python -m ...
        if len(test_command) >= 3 and test_command[1] == "-m":
            cmd.extend(["-m", *test_command[2:]])
        else:
            cmd.extend(["-m", "pytest", *test_command[1:]] if os.path.basename(test_command[0]) == "pytest" else list(test_command))

        try:
            run_proc = subprocess.run(
                cmd,
                cwd=root_abs,
                env=env,
                capture_output=True,
                text=True,
                timeout=120,
            )
        except FileNotFoundError:
            return {
                "status": "unavailable",
                "reason": f"coverage executable not found: {coverage_bin}",
            }
        except subprocess.TimeoutExpired:
            return {
                "status": "errored",
                "reason": "coverage run timed out",
            }

        if not os.path.isfile(data_file):
            return {
                "status": "errored" if run_proc.returncode != 0 else "not_applicable",
                "reason": (
                    "coverage run did not produce measurement data: "
                    + (run_proc.stderr or run_proc.stdout)[-400:]
                ),
            }

        try:
            json_proc = subprocess.run(
                [coverage_bin, "json", "--data-file", data_file, "-o", json_out],
                cwd=root_abs,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return {"status": "errored", "reason": f"coverage json export failed: {exc}"}

        if json_proc.returncode != 0 or not os.path.isfile(json_out):
            return {
                "status": "errored",
                "reason": f"coverage json export failed: {(json_proc.stderr or json_proc.stdout)[-400:]}",
            }

        try:
            with open(json_out, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
        except (OSError, json.JSONDecodeError) as exc:
            return {"status": "errored", "reason": f"Malformed coverage JSON: {exc}"}

    totals = raw.get("totals") if isinstance(raw, dict) else None
    if not isinstance(totals, dict):
        return {"status": "errored", "reason": "Coverage JSON missing 'totals'"}

    stmt_covered = int(totals.get("covered_lines", 0))
    stmt_total = int(totals.get("num_statements", 0))
    stmt_pct = round(float(totals.get("percent_covered", 0.0)), 2)

    has_branches = "num_branches" in totals and int(totals.get("num_branches", 0)) > 0
    branch_covered = int(totals.get("covered_branches", 0)) if has_branches else None
    branch_total = int(totals.get("num_branches", 0)) if has_branches else None
    branch_pct = (
        round((branch_covered / branch_total) * 100.0, 2)
        if has_branches and branch_total and branch_covered is not None
        else None
    )

    metric = "statement+branch" if has_branches else "statement"
    return {
        "status": "passed" if run_proc.returncode == 0 else "failed",
        "exit_code": run_proc.returncode,
        "coverage": {
            "metric": metric,
            "scope": scope,
            "covered": stmt_covered,
            "total": stmt_total,
            "percent": stmt_pct,
            "statement_covered": stmt_covered,
            "statement_total": stmt_total,
            "statement_percent": stmt_pct,
            "branch_covered": branch_covered,
            "branch_total": branch_total,
            "branch_percent": branch_pct,
            "line_covered": None,
            "line_total": None,
            "line_percent": None,
            "source_tool": "coverage.py",
        },
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="System2 coverage.py wrapper.")
    parser.add_argument("--project", default=".")
    parser.add_argument("--coverage-bin", default="coverage")
    parser.add_argument("--scope", default=".")
    parser.add_argument("test_cmd", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)

    test_cmd = list(args.test_cmd)
    if test_cmd and test_cmd[0] == "--":
        test_cmd = test_cmd[1:]
    if not test_cmd:
        test_cmd = [sys.executable, "-m", "unittest", "discover"]

    payload = run_python_coverage(
        args.project,
        args.coverage_bin,
        test_cmd,
        scope=args.scope,
    )
    sys.stdout.write(json.dumps(payload, indent=2) + "\n")
    status = payload.get("status")
    if status == "passed":
        return 0
    if status == "failed":
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
