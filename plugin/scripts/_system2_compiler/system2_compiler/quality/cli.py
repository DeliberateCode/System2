"""CLI entrypoint for ``system2 quality`` subcommands."""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import List, Optional, Sequence

from .baseline import build_baseline_snapshot
from .evidence import verify_report_freshness
from .policy import PolicyValidationError, load_quality_policy
from .runner import execute_quality_policy, exit_code_for_report, format_human_summary


def _emit_error(msg: str, fmt: str) -> int:
    if fmt == "json":
        sys.stdout.write(json.dumps({"status": "error", "message": msg}, indent=2) + "\n")
    else:
        sys.stderr.write(f"ERROR: {msg}\n")
    return 2


def _add_shared_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--project", default=".", help="Target repository root (default: current directory).")
    parser.add_argument("--policy", default=None, help="Optional path to quality policy JSON (default: .system2/quality.json).")
    parser.add_argument(
        "--disable-profile",
        action="append",
        default=[],
        help="Disable an optional profile (e.g. structural, mutation, coverage) without affecting unrelated checks.",
    )
    parser.add_argument("--format", choices=["text", "json"], default="text", help="Output format (default: text).")


def _format_discovery_text(policy_dict: dict) -> str:
    lines = [
        f"System2 Quality Discovery ({policy_dict['project_root']})",
        f"  Policy file:       {policy_dict['policy_path'] or '(discovered defaults; no .system2/quality.json)'}",
        f"  Policy SHA-256:    {policy_dict['policy_sha256'][:16]}",
    ]
    if policy_dict.get("disabled_profiles"):
        lines.append(f"  Disabled profiles: {', '.join(policy_dict['disabled_profiles'])}")
    lines.append("\nWorkspaces:")
    if policy_dict.get("workspaces"):
        for ws in policy_dict["workspaces"]:
            lines.append(
                f"  - {ws['language']} @ {ws['scope']} (pm={ws['package_manager']}, configs={', '.join(ws['config_files']) or 'none'})"
            )
    else:
        lines.append("  (none detected)")
    lines.append("\nChecks:")
    if policy_dict.get("checks"):
        for chk in policy_dict["checks"]:
            state = "enabled" if chk["enabled"] else "disabled"
            prof = f", profile={chk['profile']}" if chk.get("profile") else ""
            fix_note = ", fixable" if chk.get("fix_command") else ""
            lines.append(
                f"  - {chk['id']} [{chk['tier']}, {chk['enforcement']}{prof}, {state}{fix_note}]: "
                f"{' '.join(chk['command'])} (cwd={chk['working_dir']})"
            )
    else:
        lines.append("  (none)")
    if policy_dict.get("skipped_capabilities"):
        lines.append("\nUnavailable / Not applicable capabilities:")
        for cap in policy_dict["skipped_capabilities"]:
            lines.append(f"  - {cap['capability']}: {cap['status']} ({cap['reason']})")
    return "\n".join(lines) + "\n"


def _write_json_file(path: str, data: dict) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
        fh.write("\n")


def run_quality_cli(argv: Optional[Sequence[str]] = None) -> int:
    """Dispatch ``system2 quality <subcommand>``."""
    parser = argparse.ArgumentParser(
        prog="system2 quality",
        description="Shared cross-language quality discovery, execution, baselines, and freshness verification.",
    )
    sub = parser.add_subparsers(dest="subcommand")

    p_discover = sub.add_parser("discover", help="Discover native repository quality tooling and effective policy.")
    _add_shared_args(p_discover)

    for name, help_text in (
        ("check", "Run check-only verification without mutating source files."),
        ("fix", "Explicitly run sequential fixers, record modified files, and re-verify."),
    ):
        p = sub.add_parser(name, help=help_text)
        _add_shared_args(p)
        p.add_argument("--tier", choices=["fast", "task", "deep"], default="fast", help="Invocation tier (default: fast).")
        p.add_argument("--check", dest="checks", action="append", default=[], help="Run only specific check ID(s); repeatable.")
        p.add_argument("--profile", dest="profiles", action="append", default=[], help="Run checks in specific profile(s); repeatable.")
        p.add_argument("--skip-check", dest="skip_checks", action="append", default=[], help="Explicitly skip check ID(s) (skipped required checks never pass).")
        p.add_argument("--baseline", default=None, help="Path to baseline snapshot JSON for regression comparison.")
        p.add_argument(
            "--allow-preexisting",
            action="store_true",
            default=None,
            help="Accept pre-existing baseline-only failures while keeping raw check status as failed.",
        )
        p.add_argument("--report-out", default=None, help="Optional path to write full JSON quality report.")

    p_base = sub.add_parser("baseline", help="Capture current quality findings into a baseline snapshot JSON.")
    _add_shared_args(p_base)
    p_base.add_argument("--tier", choices=["fast", "task", "deep"], default="task", help="Invocation tier (default: task).")
    p_base.add_argument("--check", dest="checks", action="append", default=[])
    p_base.add_argument("--profile", dest="profiles", action="append", default=[])
    p_base.add_argument("--output", required=True, help="Output path for baseline JSON snapshot.")

    p_fresh = sub.add_parser("verify-freshness", help="Verify whether a previously recorded report is still fresh.")
    _add_shared_args(p_fresh)
    p_fresh.add_argument("--report", required=True, help="Path to a previously recorded quality report JSON.")

    args = parser.parse_args(list(argv) if argv is not None else [])
    if not args.subcommand:
        parser.print_help()
        return 1

    fmt = getattr(args, "format", "text")
    try:
        policy = load_quality_policy(
            args.project,
            policy_path=args.policy,
            disable_profiles=args.disable_profile,
        )
    except PolicyValidationError as exc:
        return _emit_error(str(exc), fmt)

    if args.subcommand == "discover":
        payload = policy.to_dict()
        if fmt == "json":
            sys.stdout.write(json.dumps(payload, indent=2) + "\n")
        else:
            sys.stdout.write(_format_discovery_text(payload))
        return 0

    if args.subcommand in ("check", "fix"):
        report = execute_quality_policy(
            policy,
            mode=args.subcommand,
            tier=args.tier,
            check_ids=args.checks or None,
            profiles=args.profiles or None,
            skip_checks=args.skip_checks or None,
            baseline_path=args.baseline,
            allow_preexisting_baseline=args.allow_preexisting,
        )
        if args.report_out:
            try:
                _write_json_file(args.report_out, report)
            except OSError as exc:
                return _emit_error(f"Cannot write report to {args.report_out}: {exc}", fmt)
        if fmt == "json":
            sys.stdout.write(json.dumps(report, indent=2) + "\n")
        else:
            sys.stdout.write(format_human_summary(report))
        return exit_code_for_report(report)

    if args.subcommand == "baseline":
        report = execute_quality_policy(
            policy,
            mode="check",
            tier=args.tier,
            check_ids=args.checks or None,
            profiles=args.profiles or None,
        )
        snapshot = build_baseline_snapshot(report)
        try:
            _write_json_file(args.output, snapshot)
        except OSError as exc:
            return _emit_error(f"Cannot write baseline to {args.output}: {exc}", fmt)
        if fmt == "json":
            sys.stdout.write(json.dumps({"status": "captured", "output": args.output, "findings_count": len(snapshot["findings"])}, indent=2) + "\n")
        else:
            sys.stdout.write(
                f"Captured quality baseline to {args.output} "
                f"({len(snapshot['findings'])} finding(s), {len(snapshot['failing_checks'])} failing check(s)).\n"
            )
        return 0

    if args.subcommand == "verify-freshness":
        try:
            with open(args.report, "r", encoding="utf-8") as fh:
                recorded = json.load(fh)
        except (OSError, json.JSONDecodeError) as exc:
            return _emit_error(f"Cannot read report {args.report}: {exc}", fmt)
        all_configs: List[str] = []
        for chk in policy.checks:
            all_configs.extend(chk.config_files)
        if policy.policy_path:
            all_configs.append(policy.policy_path)
        verdict = verify_report_freshness(
            recorded,
            policy.project_root,
            current_policy_sha256=policy.policy_sha256,
            config_files=all_configs,
        )
        if fmt == "json":
            sys.stdout.write(json.dumps(verdict, indent=2) + "\n")
        else:
            if verdict["fresh"]:
                sys.stdout.write("Report is FRESH (code state and quality policy match).\n")
            else:
                sys.stdout.write(f"Report is STALE: {', '.join(verdict['reasons'])}\n")
        return 0 if verdict["fresh"] else 1

    return 1


if __name__ == "__main__":
    raise SystemExit(run_quality_cli(sys.argv[1:]))
