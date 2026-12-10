"""End-to-end consuming-repo tests (Python, TypeScript, monorepo workspaces, and packaged distributions)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Optional

from evals import oracle
from system2_compiler.quality import execute_quality_policy, load_quality_policy

_FIXTURES_ROOT = Path(__file__).resolve().parent / "fixtures" / "quality_consumers"
_PY_FIXTURE = _FIXTURES_ROOT / "python_app"
_TS_FIXTURE = _FIXTURES_ROOT / "typescript_app"
_REPO_ROOT = Path(oracle.PLUGIN_REPO_ROOT)


def _find_cached_tsc() -> Optional[str]:
    direct = shutil.which("tsc")
    if direct:
        return direct
    npx_dir = Path.home() / ".npm" / "_npx"
    if npx_dir.is_dir():
        for cand in sorted(npx_dir.glob("*/node_modules/.bin/tsc")):
            if cand.is_file() and os.access(cand, os.X_OK):
                return str(cand)
    return None


def _find_cached_ruff() -> Optional[str]:
    direct = shutil.which("ruff")
    if direct:
        return direct
    uv_archive = Path.home() / ".cache" / "uv" / "archive-v0"
    if uv_archive.is_dir():
        for cand in sorted(uv_archive.glob("*/bin/ruff")):
            if cand.is_file() and os.access(cand, os.X_OK):
                return str(cand)
    return None


def _run_cli(args, cwd: Path, env: Optional[dict] = None) -> subprocess.CompletedProcess:
    run_env = dict(os.environ if env is None else env)
    compiler_root = str(_REPO_ROOT / "compiler")
    existing_pp = run_env.get("PYTHONPATH", "")
    run_env["PYTHONPATH"] = (
        f"{compiler_root}{os.pathsep}{existing_pp}" if existing_pp else compiler_root
    )
    return subprocess.run(
        [sys.executable, "-m", "system2_compiler.cli", "quality", *args],
        cwd=str(cwd),
        env=run_env,
        capture_output=True,
        text=True,
        timeout=60,
    )


class PythonConsumerIntegrationTest(unittest.TestCase):
    """Section 11.1: Real Python consuming fixture discovery, clean pass, and defect detection."""

    def test_python_consumer_discovery_pass_and_deliberate_defect(self) -> None:
        with tempfile.TemporaryDirectory(prefix="s2-py-consumer-") as tmp:
            proj = Path(tmp) / "python_app"
            shutil.copytree(_PY_FIXTURE, proj)

            # Configure an authoritative policy referencing unittest + structural + bounded mutation
            # so this test exercises real checks deterministically even without external wheels installed.
            policy_doc = {
                "schema_version": "system2-quality-policy/1.0.0",
                "discover": True,
                "checks": [
                    {
                        "id": "python:unittest",
                        "purpose": "test",
                        "language": "python",
                        "command": [
                            sys.executable,
                            "-c",
                            "import sys, unittest; sys.path.insert(0, 'src'); "
                            "suite = unittest.defaultTestLoader.discover('tests'); "
                            "res = unittest.TextTestRunner(verbosity=2).run(suite); "
                            "sys.exit(0 if res.wasSuccessful() else 1)",
                        ],
                        "working_dir": ".",
                        "config_files": ["pyproject.toml"],
                        "tool": {"name": "unittest", "version_command": [sys.executable, "--version"]},
                        "enforcement": "required",
                        "tier": "task",
                    }
                ],
            }
            (proj / ".system2").mkdir(parents=True, exist_ok=True)
            (proj / ".system2" / "quality.json").write_text(
                json.dumps(policy_doc, indent=2), encoding="utf-8"
            )

            # 1. Discovery finds Python workspace and native pyproject.toml configs
            disc = _run_cli(["discover", "--project", str(proj), "--format", "json"], cwd=proj)
            self.assertEqual(disc.returncode, 0, disc.stderr + disc.stdout)
            disc_data = json.loads(disc.stdout)
            self.assertTrue(any(w["language"] == "python" for w in disc_data["workspaces"]))
            self.assertTrue(any(c["id"] == "python:unittest" for c in disc_data["checks"]))
            self.assertTrue(any(c["id"] == "structural:ast-grep" for c in disc_data["checks"]))

            # 2. Clean fixture passes task verification (advisory ast-grep reports unavailable when sg is absent, never fails required acceptance)
            clean = _run_cli(
                [
                    "check",
                    "--project",
                    str(proj),
                    "--check",
                    "python:unittest",
                    "--check",
                    "structural:ast-grep",
                    "--format",
                    "json",
                ],
                cwd=proj,
            )
            self.assertEqual(clean.returncode, 0, clean.stderr + clean.stdout)
            clean_data = json.loads(clean.stdout)
            self.assertEqual(clean_data["overall_status"], "passed")
            by_id = {r["check_id"]: r for r in clean_data["results"]}
            self.assertEqual(by_id["python:unittest"]["status"], "passed")
            self.assertIn(by_id["structural:ast-grep"]["status"], ("passed", "unavailable"))

            # 3. Deliberate defect in calculator.py causes python:unittest to fail accurately
            calc = proj / "src" / "billing" / "calculator.py"
            calc.write_text(
                calc.read_text(encoding="utf-8").replace(
                    "return unit_price_cents * quantity",
                    "return unit_price_cents + quantity",
                ),
                encoding="utf-8",
            )
            broken = _run_cli(
                [
                    "check",
                    "--project",
                    str(proj),
                    "--check",
                    "python:unittest",
                    "--format",
                    "json",
                ],
                cwd=proj,
            )
            self.assertEqual(broken.returncode, 1, broken.stderr + broken.stdout)
            broken_data = json.loads(broken.stdout)
            self.assertEqual(broken_data["overall_status"], "failed")
            by_id_b = {r["check_id"]: r for r in broken_data["results"]}
            self.assertEqual(by_id_b["python:unittest"]["status"], "failed")

    def test_python_consumer_real_ruff_check_only_and_sequential_fix(self) -> None:
        ruff_path = _find_cached_ruff()
        if not ruff_path:
            self.skipTest("ruff binary not available in PATH or local cache")

        with tempfile.TemporaryDirectory(prefix="s2-py-ruff-") as tmp:
            proj = Path(tmp) / "python_app"
            shutil.copytree(_PY_FIXTURE, proj)
            venv_bin = proj / ".venv" / "bin"
            venv_bin.mkdir(parents=True)
            os.symlink(ruff_path, venv_bin / "ruff")

            policy = load_quality_policy(str(proj))
            clean = execute_quality_policy(
                policy,
                mode="check",
                tier="fast",
                check_ids=["python:ruff-check", "python:format"],
            )
            self.assertEqual(clean["overall_status"], "passed", clean)

            calc = proj / "src" / "billing" / "calculator.py"
            bad_src = "import os\n\n\ndef extra( x:int )->int:\n    return x+1\n" + calc.read_text(encoding="utf-8")
            calc.write_text(bad_src, encoding="utf-8")

            # Check-only detects lint + format defects without modifying the file
            defect = execute_quality_policy(
                policy,
                mode="check",
                tier="fast",
                check_ids=["python:ruff-check", "python:format"],
            )
            self.assertEqual(defect["overall_status"], "failed")
            self.assertEqual(calc.read_text(encoding="utf-8"), bad_src)

            # Fix mode runs lint-fix before format sequentially, records changed file, and rechecks green
            fixed = execute_quality_policy(
                policy,
                mode="fix",
                tier="fast",
                check_ids=["python:ruff-check", "python:format"],
            )
            self.assertEqual(fixed["overall_status"], "passed", fixed)
            self.assertEqual(
                [f["check_id"] for f in fixed["fix_changes"]["fixers_run"]],
                ["python:ruff-check", "python:format"],
            )
            self.assertIn("src/billing/calculator.py", fixed["fix_changes"]["files_modified"])


class TypeScriptConsumerIntegrationTest(unittest.TestCase):
    """Section 11.1: Real TypeScript consuming fixture, project-context tsc, node --test, and workspaces."""

    def test_typescript_consumer_discovery_pass_and_deliberate_defects(self) -> None:
        node_bin = shutil.which("node")
        if not node_bin:
            self.skipTest("node is not available")

        with tempfile.TemporaryDirectory(prefix="s2-ts-consumer-") as tmp:
            proj = Path(tmp) / "typescript_app"
            shutil.copytree(_TS_FIXTURE, proj)

            # Link cached tsc into local node_modules/.bin if available so real tsc runs!
            tsc_path = _find_cached_tsc()
            if tsc_path:
                bin_dir = proj / "node_modules" / ".bin"
                bin_dir.mkdir(parents=True, exist_ok=True)
                os.symlink(tsc_path, bin_dir / "tsc")

            policy = load_quality_policy(str(proj))
            ids = [c.id for c in policy.checks]
            self.assertIn("typescript:typecheck", ids)
            self.assertIn("typescript:test", ids)
            self.assertIn("structural:ast-grep", ids)
            # Verify typecheck uses package script / project config, NOT isolated filenames
            tc_chk = next(c for c in policy.checks if c.id == "typescript:typecheck")
            self.assertNotIn("src/pricing.ts", " ".join(tc_chk.command))

            # Run real test + advisory ast-grep check (and real tsc if cached/installed)
            selected = ["typescript:test", "structural:ast-grep"]
            if tsc_path:
                selected.append("typescript:typecheck")

            clean_report = execute_quality_policy(policy, mode="check", tier="task", check_ids=selected)
            self.assertEqual(clean_report["overall_status"], "passed", clean_report)

            # Introduce deliberate cross-file TypeScript type defect + runtime bug
            idx_file = proj / "src" / "index.ts"
            idx_file.write_text(
                idx_file.read_text(encoding="utf-8").replace(
                    "applyCouponCents(subtotalCents, couponCents)",
                    "applyCouponCents(subtotalCents, 'bad-type')",
                ),
                encoding="utf-8",
            )
            if tsc_path:
                tc_fail = execute_quality_policy(
                    policy, mode="check", tier="fast", check_ids=["typescript:typecheck"]
                )
                self.assertEqual(tc_fail["overall_status"], "failed", tc_fail)
                tc_res = next(r for r in tc_fail["results"] if r["check_id"] == "typescript:typecheck")
                self.assertEqual(tc_res["status"], "failed")
                self.assertTrue(
                    any(f["rule_id"].startswith("TS") for f in tc_res["findings"]),
                    tc_res,
                )

            # Introduce behavioral bug -> node --test fails
            pricing_file = proj / "src" / "pricing.ts"
            pricing_file.write_text(
                pricing_file.read_text(encoding="utf-8").replace(
                    "total += item.unitCents * item.quantity;",
                    "total += item.unitCents + item.quantity;",
                ),
                encoding="utf-8",
            )
            test_fail = execute_quality_policy(
                policy, mode="check", tier="task", check_ids=["typescript:test"]
            )
            self.assertEqual(test_fail["overall_status"], "failed", test_fail)

    def test_typescript_monorepo_workspaces_preserve_package_manager_and_scope(self) -> None:
        with tempfile.TemporaryDirectory(prefix="s2-ts-mono-") as tmp:
            root = Path(tmp)
            (root / "pnpm-lock.yaml").write_text("lockfileVersion: '9.0'\n", encoding="utf-8")
            (root / "package.json").write_text(
                json.dumps({"name": "mono", "private": True, "workspaces": ["packages/*"]}),
                encoding="utf-8",
            )
            pkg_a = root / "packages" / "web"
            pkg_a.mkdir(parents=True)
            (pkg_a / "package.json").write_text(
                json.dumps({"name": "@mono/web", "scripts": {"typecheck": "tsc --noEmit -p tsconfig.json"}}),
                encoding="utf-8",
            )
            (pkg_a / "tsconfig.json").write_text('{"compilerOptions": {"strict": true}}\n', encoding="utf-8")

            policy = load_quality_policy(str(root))
            ws = [w for w in policy.workspaces if w["language"] == "typescript"]
            self.assertTrue(any(w["scope"] == "packages/web" and w["package_manager"] == "pnpm" for w in ws), ws)
            tc = next(c for c in policy.checks if c.id == "typescript:packages-web:typecheck")
            self.assertEqual(tc.working_dir, "packages/web")
            self.assertEqual(tc.command, ["pnpm", "run", "typecheck"])


class PackagedOutsideCheckoutTest(unittest.TestCase):
    """Section 10 & 11.10: Packaged System2 runners work outside the source checkout."""

    def test_packaged_pi_codex_and_claude_runners_work_outside_source_checkout(self) -> None:
        with tempfile.TemporaryDirectory(prefix="s2-pkg-isolated-") as tmp:
            tmp_root = Path(tmp).resolve()
            consumer = tmp_root / "consumer_ts"
            shutil.copytree(_TS_FIXTURE, consumer)
            env = {"HOME": str(tmp_root / "home"), "PATH": os.environ.get("PATH", os.defpath)}
            Path(env["HOME"]).mkdir()

            # 1. Claude Code plugin wrapper (`plugin/scripts/quality.py` + `_system2_compiler`)
            claude_install = tmp_root / "claude_scripts"
            claude_install.mkdir()
            shutil.copyfile(_REPO_ROOT / "plugin" / "scripts" / "quality.py", claude_install / "quality.py")
            shutil.copytree(
                _REPO_ROOT / "plugin" / "scripts" / "_system2_compiler",
                claude_install / "_system2_compiler",
            )
            claude_proc = subprocess.run(
                [sys.executable, str(claude_install / "quality.py"), "discover", "--project", str(consumer), "--format", "json"],
                cwd=str(consumer),
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(claude_proc.returncode, 0, claude_proc.stderr + claude_proc.stdout)
            claude_data = json.loads(claude_proc.stdout)
            sg_chk = next(c for c in claude_data["checks"] if c["id"] == "structural:ast-grep")
            # Packaged sgconfig.yml resolves inside the isolated installed bundle, NOT the source checkout
            sg_cfg = sg_chk["metadata"]["ast_grep_config"]
            self.assertTrue(os.path.isfile(sg_cfg), sg_cfg)
            self.assertTrue(sg_cfg.startswith(str(claude_install)), sg_cfg)

            # 2. Packaged Pi & Codex `compiler/run.py quality ...` (requires Python 3.11+)
            if sys.version_info >= (3, 11):
                for channel in ("pi", "codex"):
                    with self.subTest(channel=channel):
                        dist_compiler = _REPO_ROOT / "distributions" / channel / "compiler"
                        install = tmp_root / f"{channel}_install" / "compiler"
                        shutil.copytree(dist_compiler, install)
                        report_out = tmp_root / f"{channel}_report.json"

                        # Run real TypeScript test + freshness verification outside checkout!
                        run_proc = subprocess.run(
                            [
                                sys.executable,
                                "-ISB",
                                str(install / "run.py"),
                                "quality",
                                "check",
                                "--check",
                                "typescript:test",
                                "--report-out",
                                str(report_out),
                                "--format",
                                "json",
                            ],
                            cwd=str(consumer),
                            env=env,
                            capture_output=True,
                            text=True,
                            timeout=30,
                        )
                        self.assertEqual(run_proc.returncode, 0, run_proc.stderr + run_proc.stdout)
                        payload = json.loads(run_proc.stdout)
                        self.assertEqual(payload["overall_status"], "passed")
                        self.assertTrue(report_out.is_file())

                        fresh_proc = subprocess.run(
                            [
                                sys.executable,
                                "-ISB",
                                str(install / "run.py"),
                                "quality",
                                "verify-freshness",
                                "--report",
                                str(report_out),
                                "--format",
                                "json",
                            ],
                            cwd=str(consumer),
                            env=env,
                            capture_output=True,
                            text=True,
                            timeout=30,
                        )
                        self.assertEqual(fresh_proc.returncode, 0, fresh_proc.stderr + fresh_proc.stdout)
                        self.assertTrue(json.loads(fresh_proc.stdout)["fresh"])


if __name__ == "__main__":
    unittest.main()
