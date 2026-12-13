"""Minimal CMake-specific sequential helper for configure/build/test ordering."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple


def run_cmake_sequence(
    *,
    cmake_bin: str = "cmake",
    ctest_bin: str = "ctest",
    configure_preset: Optional[str] = None,
    build_preset: Optional[str] = None,
    build_dir: Optional[str] = None,
    config: Optional[str] = None,
    test_preset: Optional[str] = None,
    run_tests: bool = False,
    steps: Optional[Sequence[str]] = None,
    timeout_seconds: int = 300,
    cwd: Optional[str] = None,
) -> Dict[str, Any]:
    """Run CMake configure/build/test stages strictly sequentially, stopping on first failure."""
    work_dir = os.path.abspath(cwd or os.getcwd())
    stages: List[Tuple[str, List[str]]] = []

    if steps:
        for raw_step in steps:
            if ":" not in raw_step:
                return {
                    "status": "errored",
                    "failed_stage": None,
                    "skipped_stages": [],
                    "exit_code": None,
                    "reason": f"Invalid CMake step specification (expected '<type>:<preset>'): {raw_step!r}",
                    "stages": [],
                    "stdout_excerpt": "",
                    "stderr_excerpt": "",
                }
            step_type, preset_name = raw_step.split(":", 1)
            if not preset_name:
                return {
                    "status": "errored",
                    "failed_stage": None,
                    "skipped_stages": [],
                    "exit_code": None,
                    "reason": f"CMake step missing preset name: {raw_step!r}",
                    "stages": [],
                    "stdout_excerpt": "",
                    "stderr_excerpt": "",
                }
            if step_type == "configure":
                stages.append((f"configure:{preset_name}", [cmake_bin, "--preset", preset_name]))
            elif step_type == "build":
                stages.append((f"build:{preset_name}", [cmake_bin, "--build", "--preset", preset_name]))
            elif step_type == "test":
                stages.append((
                    f"test:{preset_name}",
                    [ctest_bin, "--preset", preset_name, "--output-on-failure", "--no-tests=error"],
                ))
            else:
                return {
                    "status": "errored",
                    "failed_stage": None,
                    "skipped_stages": [],
                    "exit_code": None,
                    "reason": f"Unsupported CMake workflow step type: {step_type!r}",
                    "stages": [],
                    "stdout_excerpt": "",
                    "stderr_excerpt": "",
                }
    else:
        if configure_preset:
            stages.append(("configure", [cmake_bin, "--preset", configure_preset]))

        if build_preset:
            cmd = [cmake_bin, "--build", "--preset", build_preset]
            if config:
                cmd.extend(["--config", config])
            stages.append(("build", cmd))
        elif build_dir:
            cmd = [cmake_bin, "--build", build_dir]
            if config:
                cmd.extend(["--config", config])
            stages.append(("build", cmd))

        if run_tests:
            if test_preset:
                cmd = [ctest_bin, "--preset", test_preset, "--output-on-failure", "--no-tests=error"]
            elif build_dir:
                cmd = [ctest_bin, "--test-dir", build_dir, "--output-on-failure", "--no-tests=error"]
            else:
                return {
                    "status": "errored",
                    "failed_stage": "test",
                    "skipped_stages": [],
                    "exit_code": None,
                    "reason": "CMake test stage requires either --test-preset or --build-dir",
                    "stages": [],
                    "stdout_excerpt": "",
                    "stderr_excerpt": "",
                }
            if config:
                cmd.extend(["-C", config])
            stages.append(("test", cmd))

    if not stages:
        return {
            "status": "errored",
            "failed_stage": None,
            "skipped_stages": [],
            "exit_code": None,
            "reason": "No CMake stages specified",
            "stages": [],
            "stdout_excerpt": "",
            "stderr_excerpt": "",
        }

    deadline = time.monotonic() + max(1, timeout_seconds)
    stage_records: List[Dict[str, Any]] = []
    last_stdout = ""
    last_stderr = ""

    for idx, (stage_name, cmd) in enumerate(stages):
        remaining_names = [s[0] for s in stages[idx + 1 :]]
        remaining_timeout = max(1.0, deadline - time.monotonic())
        started = time.monotonic()
        try:
            proc = subprocess.run(
                cmd,
                cwd=work_dir,
                capture_output=True,
                text=True,
                timeout=remaining_timeout,
            )
        except FileNotFoundError:
            stage_records.append({
                "stage": stage_name,
                "command": list(cmd),
                "status": "unavailable",
                "exit_code": None,
                "duration_ms": int((time.monotonic() - started) * 1000),
            })
            reason = f"CMake stage '{stage_name}' unavailable: executable not found: {cmd[0]}"
            if remaining_names:
                reason += f"; skipped dependent stage(s): {', '.join(remaining_names)}"
            return {
                "status": "unavailable",
                "failed_stage": stage_name,
                "skipped_stages": remaining_names,
                "exit_code": None,
                "reason": reason,
                "stages": stage_records,
                "stdout_excerpt": "",
                "stderr_excerpt": "",
            }
        except subprocess.TimeoutExpired:
            stage_records.append({
                "stage": stage_name,
                "command": list(cmd),
                "status": "errored",
                "exit_code": None,
                "duration_ms": int((time.monotonic() - started) * 1000),
            })
            reason = f"CMake stage '{stage_name}' timed out"
            if remaining_names:
                reason += f"; skipped dependent stage(s): {', '.join(remaining_names)}"
            return {
                "status": "errored",
                "failed_stage": stage_name,
                "skipped_stages": remaining_names,
                "exit_code": None,
                "reason": reason,
                "stages": stage_records,
                "stdout_excerpt": "",
                "stderr_excerpt": "",
            }
        except OSError as exc:
            stage_records.append({
                "stage": stage_name,
                "command": list(cmd),
                "status": "errored",
                "exit_code": None,
                "duration_ms": int((time.monotonic() - started) * 1000),
            })
            reason = f"CMake stage '{stage_name}' could not execute: {exc}"
            if remaining_names:
                reason += f"; skipped dependent stage(s): {', '.join(remaining_names)}"
            return {
                "status": "errored",
                "failed_stage": stage_name,
                "skipped_stages": remaining_names,
                "exit_code": None,
                "reason": reason,
                "stages": stage_records,
                "stdout_excerpt": "",
                "stderr_excerpt": "",
            }

        duration_ms = int((time.monotonic() - started) * 1000)
        last_stdout = proc.stdout or ""
        last_stderr = proc.stderr or ""

        if proc.returncode < 0:
            stage_records.append({
                "stage": stage_name,
                "command": list(cmd),
                "status": "errored",
                "exit_code": proc.returncode,
                "duration_ms": duration_ms,
            })
            reason = f"CMake stage '{stage_name}' interrupted by signal {-proc.returncode}"
            if remaining_names:
                reason += f"; skipped dependent stage(s): {', '.join(remaining_names)}"
            return {
                "status": "errored",
                "failed_stage": stage_name,
                "skipped_stages": remaining_names,
                "exit_code": proc.returncode,
                "reason": reason,
                "stages": stage_records,
                "stdout_excerpt": last_stdout[:1200],
                "stderr_excerpt": last_stderr[:1200],
            }

        if proc.returncode != 0:
            stage_records.append({
                "stage": stage_name,
                "command": list(cmd),
                "status": "failed",
                "exit_code": proc.returncode,
                "duration_ms": duration_ms,
            })
            reason = f"CMake stage '{stage_name}' failed (exit code {proc.returncode})"
            if remaining_names:
                reason += f"; skipped dependent stage(s): {', '.join(remaining_names)}"
            return {
                "status": "failed",
                "failed_stage": stage_name,
                "skipped_stages": remaining_names,
                "exit_code": proc.returncode,
                "reason": reason,
                "stages": stage_records,
                "stdout_excerpt": last_stdout[:1200],
                "stderr_excerpt": last_stderr[:1200],
            }

        stage_records.append({
            "stage": stage_name,
            "command": list(cmd),
            "status": "passed",
            "exit_code": 0,
            "duration_ms": duration_ms,
        })

    return {
        "status": "passed",
        "failed_stage": None,
        "skipped_stages": [],
        "exit_code": 0,
        "reason": "",
        "stages": stage_records,
        "stdout_excerpt": last_stdout[:1200],
        "stderr_excerpt": last_stderr[:1200],
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="System2 sequential CMake configure/build/test runner."
    )
    parser.add_argument("--cmake-bin", default="cmake")
    parser.add_argument("--ctest-bin", default="ctest")
    parser.add_argument("--configure-preset", default=None)
    parser.add_argument("--build-preset", default=None)
    parser.add_argument("--build-dir", default=None)
    parser.add_argument("--config", default=None)
    parser.add_argument("--test-preset", default=None)
    parser.add_argument("--run-tests", action="store_true")
    parser.add_argument(
        "--step",
        dest="steps",
        action="append",
        default=[],
        help="Ordered CMake workflow step '<configure|build|test>:<preset>'; repeatable.",
    )
    parser.add_argument("--timeout", type=int, default=300)
    args = parser.parse_args(argv)

    payload = run_cmake_sequence(
        cmake_bin=args.cmake_bin,
        ctest_bin=args.ctest_bin,
        configure_preset=args.configure_preset,
        build_preset=args.build_preset,
        build_dir=args.build_dir,
        config=args.config,
        test_preset=args.test_preset,
        run_tests=args.run_tests,
        steps=args.steps or None,
        timeout_seconds=args.timeout,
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
