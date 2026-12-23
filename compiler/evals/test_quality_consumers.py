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
_RUST_FIXTURE = _FIXTURES_ROOT / "rust_app"
_MAVEN_FIXTURE = _FIXTURES_ROOT / "java_maven_app"
_GRADLE_FIXTURE = _FIXTURES_ROOT / "java_gradle_app"
_CPP_FIXTURE = _FIXTURES_ROOT / "cpp_cmake_app"
_REPO_ROOT = Path(oracle.PLUGIN_REPO_ROOT)


def _find_cargo_bin_dir() -> Optional[str]:
    direct = shutil.which("cargo")
    if direct:
        return os.path.dirname(direct)
    cargo_home = Path.home() / ".cargo" / "bin"
    if (cargo_home / "cargo").is_file() and os.access(cargo_home / "cargo", os.X_OK):
        return str(cargo_home)
    return None


def _find_clang_format_dir() -> Optional[str]:
    direct = shutil.which("clang-format")
    if direct:
        return os.path.dirname(direct)
    xcode_cf = Path("/Applications/Xcode.app/Contents/Developer/Toolchains/XcodeDefault.xctoolchain/usr/bin/clang-format")
    if xcode_cf.is_file() and os.access(xcode_cf, os.X_OK):
        return str(xcode_cf.parent)
    return None


def _has_working_java() -> bool:
    java = shutil.which("java")
    if not java:
        return False
    try:
        proc = subprocess.run([java, "-version"], capture_output=True, text=True, timeout=10)
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _with_extra_path(extra_dir: Optional[str]) -> Optional[str]:
    """Prepend *extra_dir* to PATH and return the previous PATH value."""
    old = os.environ.get("PATH")
    if extra_dir:
        os.environ["PATH"] = f"{extra_dir}{os.pathsep}{old or ''}"
    return old


def _restore_path(old_path: Optional[str]) -> None:
    if old_path is None:
        os.environ.pop("PATH", None)
    else:
        os.environ["PATH"] = old_path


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
                        "parser": "unittest",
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


class RustConsumerIntegrationTest(unittest.TestCase):
    """Rust / Cargo discovery, workspace boundaries, optional components, lockfile handling, and live execution."""

    def test_rust_workspace_discovery_overrides_and_cargo_absent_fallback(self) -> None:
        with tempfile.TemporaryDirectory(prefix="s2-rust-ws-") as tmp:
            root = Path(tmp)
            (root / "Cargo.toml").write_text(
                '[workspace]\nmembers = ["crates/a", "crates/b"]\nresolver = "2"\n',
                encoding="utf-8",
            )
            for name in ("a", "b"):
                crate = root / "crates" / name
                (crate / "src").mkdir(parents=True)
                (crate / "Cargo.toml").write_text(
                    f'[package]\nname = "{name}"\nversion = "0.1.0"\nedition = "2021"\n',
                    encoding="utf-8",
                )
                (crate / "src" / "lib.rs").write_text("pub fn v() -> i32 { 1 }\n", encoding="utf-8")

            # Discovery even when cargo is absent from PATH still detects the root workspace without duplicating members.
            old_path = os.environ.get("PATH")
            try:
                os.environ["PATH"] = ""
                policy_no_cargo = load_quality_policy(str(root))
                rust_ws = [w for w in policy_no_cargo.workspaces if w["language"] == "rust"]
                self.assertEqual([w["scope"] for w in rust_ws], ["."])
                by_id = {c.id: c for c in policy_no_cargo.checks}
                # Without rustfmt.toml, rust:fmt is advisory (manifest alone does not make optional component mandatory).
                self.assertEqual(by_id["rust:fmt"].enforcement, "advisory")
                self.assertEqual(by_id["rust:check"].enforcement, "required")
                self.assertEqual(by_id["rust:test"].enforcement, "required")
                self.assertNotIn("rust:clippy", by_id)

                # Repeated discovery produces identical policy hash.
                policy_again = load_quality_policy(str(root))
                self.assertEqual(policy_no_cargo.policy_sha256, policy_again.policy_sha256)

                # Executing without cargo reports unavailable and never passes.
                rep = execute_quality_policy(policy_no_cargo, mode="check", tier="fast")
                self.assertEqual(rep["overall_status"], "incomplete")
                res_by_id = {r["check_id"]: r for r in rep["results"]}
                self.assertEqual(res_by_id["rust:check"]["status"], "unavailable")
            finally:
                _restore_path(old_path)

            # Adding clippy.toml selects rust:clippy instead of rust:check (never both for same scope).
            (root / "clippy.toml").write_text("msrv = \"1.70\"\n", encoding="utf-8")
            policy_clippy = load_quality_policy(str(root))
            clippy_ids = [c.id for c in policy_clippy.checks]
            self.assertIn("rust:clippy", clippy_ids)
            self.assertNotIn("rust:check", clippy_ids)

            # Explicit override in .system2/quality.json wins over discovered command.
            (root / ".system2").mkdir()
            (root / ".system2" / "quality.json").write_text(
                json.dumps({
                    "schema_version": "system2-quality-policy/1.0.0",
                    "discover": True,
                    "checks": [
                        {
                            "id": "rust:test",
                            "purpose": "test",
                            "language": "rust",
                            "command": ["cargo", "test", "--locked", "-p", "a"],
                            "enforcement": "required",
                            "tier": "task",
                            "parser": "command",
                        }
                    ],
                }),
                encoding="utf-8",
            )
            overridden = {c.id: c for c in load_quality_policy(str(root)).checks}
            self.assertEqual(overridden["rust:test"].command, ["cargo", "test", "--locked", "-p", "a"])

    def test_rust_consumer_live_cargo_fmt_check_clippy_test_and_lockfile(self) -> None:
        cargo_dir = _find_cargo_bin_dir()
        if not cargo_dir:
            self.skipTest("cargo is not installed in PATH or ~/.cargo/bin")

        old_path = _with_extra_path(cargo_dir)
        try:
            with tempfile.TemporaryDirectory(prefix="s2-rust-live-") as tmp:
                proj = Path(tmp) / "rust_app"
                shutil.copytree(_RUST_FIXTURE, proj)
                # Ensure lockfile format matches the host Cargo version without network access.
                subprocess.run(
                    ["cargo", "generate-lockfile", "--offline"],
                    cwd=proj,
                    check=True,
                    capture_output=True,
                    text=True,
                )

                policy = load_quality_policy(str(proj))
                ids = [c.id for c in policy.checks]
                self.assertEqual(ids, ["rust:fmt", "rust:check", "rust:test"])
                self.assertNotIn("structural:ast-grep", ids)

                # 1. Clean pass across fmt, check, and test (including doc-tests).
                clean = execute_quality_policy(policy, mode="check", tier="task")
                self.assertEqual(clean["overall_status"], "passed", clean)
                self.assertEqual(clean["acceptance_status"], "passed", clean)

                # 2. Check-only format failure does NOT mutate source; explicit fix formats and rechecks green.
                lib_rs = proj / "src" / "lib.rs"
                original_src = lib_rs.read_text(encoding="utf-8")
                unformatted = original_src.replace(
                    "unit_price_cents * quantity", "unit_price_cents*quantity"
                )
                lib_rs.write_text(unformatted, encoding="utf-8")

                fmt_fail = execute_quality_policy(
                    policy, mode="check", tier="fast", check_ids=["rust:fmt"]
                )
                self.assertEqual(fmt_fail["overall_status"], "failed")
                self.assertEqual(lib_rs.read_text(encoding="utf-8"), unformatted)

                fmt_fix = execute_quality_policy(
                    policy, mode="fix", tier="fast", check_ids=["rust:fmt"]
                )
                self.assertEqual(fmt_fix["overall_status"], "passed", fmt_fix)
                self.assertIn("src/lib.rs", fmt_fix["fix_changes"]["files_modified"])

                # 3. Compiler warning preserves native severity 'warning' while exit code 0 stays passed_with_advisories.
                lib_rs.write_text(
                    original_src + "\nfn unused_helper() -> i64 {\n    42\n}\n",
                    encoding="utf-8",
                )
                warn_rep = execute_quality_policy(
                    policy, mode="check", tier="fast", check_ids=["rust:check"]
                )
                self.assertEqual(warn_rep["overall_status"], "passed", warn_rep)
                self.assertEqual(warn_rep["acceptance_status"], "passed_with_advisories", warn_rep)
                chk_res = next(r for r in warn_rep["results"] if r["check_id"] == "rust:check")
                chk_findings = chk_res["findings"]
                self.assertTrue(
                    any(f["rule_id"] == "dead_code" and f["severity"] == "warning" for f in chk_findings),
                    chk_findings,
                )

                # 4. Compiler error surfaces structured cargo-json error diagnostic.
                lib_rs.write_text(
                    original_src.replace(
                        "unit_price_cents * quantity", "\"wrong_type\""
                    ),
                    encoding="utf-8",
                )
                err_rep = execute_quality_policy(
                    policy, mode="check", tier="fast", check_ids=["rust:check"]
                )
                self.assertEqual(err_rep["overall_status"], "failed", err_rep)
                err_res = next(r for r in err_rep["results"] if r["check_id"] == "rust:check")
                err_findings = err_res["findings"]
                self.assertTrue(
                    any(f["rule_id"] == "E0308" and f["severity"] == "error" for f in err_findings),
                    err_findings,
                )

                # 5. Doc-test failure causes rust:test to fail accurately.
                lib_rs.write_text(
                    original_src.replace("750", "999"),
                    encoding="utf-8",
                )
                test_fail = execute_quality_policy(
                    policy, mode="check", tier="task", check_ids=["rust:test"]
                )
                self.assertEqual(test_fail["overall_status"], "failed", test_fail)

                # 6. Clippy selection via [lints.clippy] runs real cargo clippy --message-format=json.
                lib_rs.write_text(
                    original_src.replace(
                        "unit_price_cents * quantity", "return unit_price_cents * quantity;"
                    ),
                    encoding="utf-8",
                )
                cargo_toml = proj / "Cargo.toml"
                cargo_toml.write_text(
                    cargo_toml.read_text(encoding="utf-8")
                    + '\n[lints.clippy]\nneedless_return = "warn"\n',
                    encoding="utf-8",
                )
                clippy_policy = load_quality_policy(str(proj))
                self.assertIn("rust:clippy", [c.id for c in clippy_policy.checks])
                self.assertNotIn("rust:check", [c.id for c in clippy_policy.checks])
                clippy_rep = execute_quality_policy(
                    clippy_policy, mode="check", tier="fast", check_ids=["rust:clippy"]
                )
                self.assertEqual(clippy_rep["overall_status"], "passed", clippy_rep)
                self.assertEqual(clippy_rep["acceptance_status"], "passed_with_advisories", clippy_rep)
                clippy_res = next(r for r in clippy_rep["results"] if r["check_id"] == "rust:clippy")
                self.assertTrue(
                    any("needless_return" in f["rule_id"] for f in clippy_res["findings"]),
                    clippy_res["findings"],
                )

                # 7. Absent Cargo.lock fails with actionable prerequisite error without creating Cargo.lock.
                lock_path = proj / "Cargo.lock"
                lock_path.unlink()
                nolock_policy = load_quality_policy(str(proj))
                nolock_rep = execute_quality_policy(
                    nolock_policy, mode="check", tier="fast", check_ids=["rust:clippy"]
                )
                self.assertEqual(nolock_rep["overall_status"], "failed", nolock_rep)
                self.assertFalse(lock_path.exists(), "Check mode must not silently create Cargo.lock")
                nolock_res = next(r for r in nolock_rep["results"] if r["check_id"] == "rust:clippy")
                self.assertIn("Cargo.lock", nolock_res["reason"])

            # 8. Virtual workspace root [workspace.lints.clippy] selects rust:clippy even when
            #    members only inherit [lints] workspace = true; uncovered broken nested manifest
            #    whose cargo metadata fails remains visible as unresolved/nonpassing.
            with tempfile.TemporaryDirectory(prefix="s2-rust-vws-") as tmp:
                root = Path(tmp)
                (root / "Cargo.toml").write_text(
                    '[workspace]\nmembers = ["crates/a"]\nexclude = ["tools/broken"]\nresolver = "2"\n\n'
                    '[workspace.lints.clippy]\nneedless_return = "warn"\n',
                    encoding="utf-8",
                )
                crate_a = root / "crates" / "a"
                (crate_a / "src").mkdir(parents=True)
                (crate_a / "Cargo.toml").write_text(
                    '[package]\nname = "a"\nversion = "0.1.0"\nedition = "2021"\n\n[lints]\nworkspace = true\n',
                    encoding="utf-8",
                )
                (crate_a / "src" / "lib.rs").write_text("pub fn v() -> i32 { 1 }\n", encoding="utf-8")

                vws_policy = load_quality_policy(str(root))
                vws_ids = [c.id for c in vws_policy.checks]
                self.assertEqual([w["scope"] for w in vws_policy.workspaces if w["language"] == "rust"], ["."])
                self.assertIn("rust:clippy", vws_ids)
                self.assertNotIn("rust:check", vws_ids)

                # Add an uncovered nested Cargo.toml whose metadata lookup fails.
                broken = root / "tools" / "broken"
                broken.mkdir(parents=True)
                (broken / "Cargo.toml").write_text("[package\ninvalid toml\n", encoding="utf-8")

                broken_policy = load_quality_policy(str(root))
                broken_scopes = [w["scope"] for w in broken_policy.workspaces if w["language"] == "rust"]
                self.assertEqual(broken_scopes, [".", "tools/broken"])
                broken_chk = next(c for c in broken_policy.checks if c.id == "rust:tools-broken:check")
                self.assertEqual(broken_chk.metadata.get("unresolved_status"), "errored")
                broken_rep = execute_quality_policy(
                    broken_policy, mode="check", tier="fast", check_ids=["rust:tools-broken:check"]
                )
                self.assertEqual(broken_rep["overall_status"], "errored")
        finally:
            _restore_path(old_path)


class JavaConsumerIntegrationTest(unittest.TestCase):
    """Java Maven & Gradle discovery, wrapper preference, multi-module dedup, ambiguity, and live execution."""

    def test_java_maven_and_gradle_discovery_wrappers_multimodule_and_ambiguity(self) -> None:
        # 1. Maven multi-module with checked-in ./mvnw + spotless-maven-plugin
        with tempfile.TemporaryDirectory(prefix="s2-java-mvn-") as tmp:
            root = Path(tmp)
            (root / "pom.xml").write_text(
                "<project><modelVersion>4.0.0</modelVersion>"
                "<modules><module>mod-a</module></modules>"
                "<build><plugins><plugin><artifactId>spotless-maven-plugin</artifactId></plugin></plugins></build>"
                "</project>\n",
                encoding="utf-8",
            )
            mvnw = root / "mvnw"
            mvnw.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            mvnw.chmod(0o755)
            (root / "mod-a").mkdir()
            (root / "mod-a" / "pom.xml").write_text(
                "<project><modelVersion>4.0.0</modelVersion></project>\n",
                encoding="utf-8",
            )

            policy = load_quality_policy(str(root))
            java_ws = [w for w in policy.workspaces if w["language"] == "java"]
            # Multi-module Maven produces ONE root workspace (no per-module duplicate).
            self.assertEqual([w["scope"] for w in java_ws], ["."])
            by_id = {c.id: c for c in policy.checks}
            self.assertIn("java:verify", by_id)
            self.assertEqual(by_id["java:verify"].tier, "task")
            self.assertEqual(by_id["java:verify"].command, ["./mvnw", "verify"])
            self.assertIn("java:format", by_id)
            self.assertEqual(by_id["java:format"].tier, "fast")
            self.assertEqual(by_id["java:format"].command, ["./mvnw", "spotless:check"])
            self.assertEqual(by_id["java:format"].fix_command, ["./mvnw", "spotless:apply"])
            self.assertEqual(policy.policy_sha256, load_quality_policy(str(root)).policy_sha256)

        # 2. Gradle Kotlin DSL multi-project with checked-in ./gradlew
        with tempfile.TemporaryDirectory(prefix="s2-java-gradle-") as tmp:
            root = Path(tmp)
            (root / "settings.gradle.kts").write_text('rootProject.name = "demo"\ninclude(":app")\n', encoding="utf-8")
            (root / "build.gradle.kts").write_text('plugins { id("com.diffplug.spotless") version "6.25.0" }\n', encoding="utf-8")
            (root / "app").mkdir()
            (root / "app" / "build.gradle.kts").write_text('plugins { java }\n', encoding="utf-8")
            gradlew = root / "gradlew"
            gradlew.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            gradlew.chmod(0o755)

            policy = load_quality_policy(str(root))
            java_ws = [w for w in policy.workspaces if w["language"] == "java"]
            self.assertEqual([w["scope"] for w in java_ws], ["."])
            by_id = {c.id: c for c in policy.checks}
            self.assertEqual(by_id["java:check"].command, ["./gradlew", "check"])
            self.assertEqual(by_id["java:check"].tier, "task")
            self.assertEqual(by_id["java:format"].command, ["./gradlew", "spotlessCheck"])
            self.assertEqual(by_id["java:format"].fix_command, ["./gradlew", "spotlessApply"])

        # 3. Ambiguous Maven + Gradle at same root -> nonpassing unavailable until explicitly overridden.
        with tempfile.TemporaryDirectory(prefix="s2-java-ambig-") as tmp:
            root = Path(tmp)
            (root / "pom.xml").write_text("<project></project>\n", encoding="utf-8")
            (root / "build.gradle").write_text("plugins { id 'java' }\n", encoding="utf-8")

            policy = load_quality_policy(str(root))
            rep = execute_quality_policy(policy, mode="check", tier="task")
            self.assertEqual(rep["overall_status"], "incomplete")
            self.assertEqual(rep["results"][0]["status"], "unavailable")
            self.assertIn("Both Maven", rep["results"][0]["reason"])

            # Explicit override in .system2/quality.json resolves ambiguity.
            (root / ".system2").mkdir()
            (root / ".system2" / "quality.json").write_text(
                json.dumps({
                    "schema_version": "system2-quality-policy/1.0.0",
                    "discover": True,
                    "checks": [
                        {
                            "id": "java:verify",
                            "purpose": "verify",
                            "language": "java",
                            "command": [sys.executable, "-c", "print('selected build ok')"],
                            "enforcement": "required",
                            "tier": "task",
                            "parser": "command",
                        }
                    ],
                }),
                encoding="utf-8",
            )
            resolved = execute_quality_policy(load_quality_policy(str(root)), mode="check", tier="task")
            self.assertEqual(resolved["overall_status"], "passed")

        # 4. Independent nested Java projects are preserved while declared modules remain deduplicated:
        #    - Passing Maven root + failing independent nested Gradle project -> overall failed.
        #    - Nested Maven project outside parent <modules> remains visible.
        with tempfile.TemporaryDirectory(prefix="s2-java-nested-") as tmp:
            root = Path(tmp)
            (root / "pom.xml").write_text(
                "<project><modelVersion>4.0.0</modelVersion>"
                "<modules><module>included-mod</module></modules></project>\n",
                encoding="utf-8",
            )
            mvnw = root / "mvnw"
            mvnw.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            mvnw.chmod(0o755)
            (root / "included-mod").mkdir()
            (root / "included-mod" / "pom.xml").write_text(
                "<project><modelVersion>4.0.0</modelVersion></project>\n",
                encoding="utf-8",
            )
            (root / "standalone-mvn").mkdir()
            (root / "standalone-mvn" / "pom.xml").write_text(
                "<project><modelVersion>4.0.0</modelVersion></project>\n",
                encoding="utf-8",
            )
            smvnw = root / "standalone-mvn" / "mvnw"
            smvnw.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            smvnw.chmod(0o755)

            tools_gradle = root / "tools"
            tools_gradle.mkdir()
            (tools_gradle / "settings.gradle").write_text("rootProject.name = 'tools'\n", encoding="utf-8")
            (tools_gradle / "build.gradle").write_text("plugins { id 'java' }\n", encoding="utf-8")
            gradlew = tools_gradle / "gradlew"
            gradlew.write_text("#!/bin/sh\necho 'tools gradle failed' >&2\nexit 1\n", encoding="utf-8")
            gradlew.chmod(0o755)

            pol = load_quality_policy(str(root))
            scopes = [w["scope"] for w in pol.workspaces if w["language"] == "java"]
            self.assertEqual(scopes, [".", "standalone-mvn", "tools"])
            ids = [c.id for c in pol.checks]
            self.assertIn("java:verify", ids)
            self.assertIn("java:standalone-mvn:verify", ids)
            self.assertIn("java:tools:check", ids)
            self.assertNotIn("java:included-mod:verify", ids)

            nested_rep = execute_quality_policy(pol, mode="check", tier="task")
            self.assertEqual(nested_rep["overall_status"], "failed")
            self.assertEqual(nested_rep["acceptance_status"], "failed")

        # 4b. Gradle includeBuild and buildSrc are NOT automatically verified by root `check`
        #     and must remain separate checks (while ordinary same-build `include` stays deduplicated).
        for variant, child_dir, root_settings, has_child_settings in (
            (
                "includeBuild",
                "build-logic",
                'rootProject.name = "root"\ninclude(":app")\nincludeBuild("build-logic")\n',
                True,
            ),
            (
                "includeBuild-no-settings",
                "build-logic",
                'rootProject.name = "root"\ninclude(":app")\nincludeBuild("build-logic")\n',
                False,
            ),
            (
                "buildSrc",
                "buildSrc",
                'rootProject.name = "root"\ninclude(":app")\n',
                False,
            ),
        ):
            with self.subTest(gradle_variant=variant), tempfile.TemporaryDirectory(prefix=f"s2-java-{variant}-") as tmp:
                root = Path(tmp)
                (root / "settings.gradle.kts").write_text(root_settings, encoding="utf-8")
                (root / "build.gradle.kts").write_text("plugins { java }\n", encoding="utf-8")
                root_gw = root / "gradlew"
                root_gw.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                root_gw.chmod(0o755)

                (root / "app").mkdir()
                (root / "app" / "build.gradle.kts").write_text("plugins { java }\n", encoding="utf-8")

                child = root / child_dir
                child.mkdir()
                if has_child_settings:
                    (child / "settings.gradle.kts").write_text(f'rootProject.name = "{child_dir}"\n', encoding="utf-8")
                (child / "build.gradle.kts").write_text("plugins { `kotlin-dsl` }\n", encoding="utf-8")
                child_gw = child / "gradlew"
                child_gw.write_text(f"#!/bin/sh\necho '{variant} check failed' >&2\nexit 1\n", encoding="utf-8")
                child_gw.chmod(0o755)

                pol = load_quality_policy(str(root))
                scopes = [w["scope"] for w in pol.workspaces if w["language"] == "java"]
                self.assertEqual(scopes, [".", child_dir])
                ids = [c.id for c in pol.checks]
                self.assertIn("java:check", ids)
                self.assertIn(f"java:{child_dir}:check", ids)
                self.assertNotIn("java:app:check", ids)

                rep = execute_quality_policy(pol, mode="check", tier="task")
                self.assertEqual(rep["overall_status"], "failed", rep)
                self.assertEqual(rep["acceptance_status"], "failed", rep)

        # 5. Inactive Spotless declarations (commented Gradle text, apply false, inactive Maven profile,
        #    and Maven pluginManagement) MUST NOT generate phantom required formatting commands.
        with tempfile.TemporaryDirectory(prefix="s2-java-spotless-inactive-") as tmp:
            root = Path(tmp)
            # Commented Gradle plugin ID
            g1 = root / "g_comment"
            g1.mkdir()
            (g1 / "settings.gradle.kts").write_text('rootProject.name = "g1"\n', encoding="utf-8")
            (g1 / "build.gradle.kts").write_text(
                '// id("com.diffplug.spotless") version "6.25.0"\n'
                '/* id("com.diffplug.spotless") */\n'
                'plugins { java }\n',
                encoding="utf-8",
            )
            self.assertNotIn("java:format", [c.id for c in load_quality_policy(str(g1)).checks])
            self.assertIn("java:check", [c.id for c in load_quality_policy(str(g1)).checks])

            # Gradle apply false without actual application (single-line and multiline)
            g2 = root / "g_apply_false"
            g2.mkdir()
            (g2 / "settings.gradle.kts").write_text('rootProject.name = "g2"\n', encoding="utf-8")
            (g2 / "build.gradle.kts").write_text(
                'plugins {\n'
                '  id("com.diffplug.spotless") version "6.25.0" apply false\n'
                '}\n',
                encoding="utf-8",
            )
            self.assertNotIn("java:format", [c.id for c in load_quality_policy(str(g2)).checks])
            (g2 / "build.gradle.kts").write_text(
                'plugins {\n'
                '  id("com.diffplug.spotless")\n'
                '    .version("6.25.0")\n'
                '    .apply(false)\n'
                '}\n',
                encoding="utf-8",
            )
            self.assertNotIn("java:format", [c.id for c in load_quality_policy(str(g2)).checks])

            # Maven inactive profile and pluginManagement
            m1 = root / "m_profile"
            m1.mkdir()
            (m1 / "pom.xml").write_text(
                "<project><modelVersion>4.0.0</modelVersion>"
                "<build><pluginManagement><plugins><plugin><artifactId>spotless-maven-plugin</artifactId></plugin></plugins></pluginManagement></build>"
                "<profiles><profile><id>fmt</id><build><plugins><plugin><artifactId>spotless-maven-plugin</artifactId></plugin></plugins></build></profile></profiles>"
                "</project>\n",
                encoding="utf-8",
            )
            m1_ids = [c.id for c in load_quality_policy(str(m1)).checks]
            self.assertNotIn("java:format", m1_ids)
            self.assertIn("java:verify", m1_ids)

    def test_java_maven_consumer_live_verify(self) -> None:
        if not (shutil.which("mvn") and _has_working_java()):
            self.skipTest("mvn or a working Java runtime is not available")

        with tempfile.TemporaryDirectory(prefix="s2-mvn-live-") as tmp:
            proj = Path(tmp) / "java_maven_app"
            shutil.copytree(_MAVEN_FIXTURE, proj)
            policy = load_quality_policy(str(proj))
            self.assertIn("java:verify", [c.id for c in policy.checks])

            clean = execute_quality_policy(policy, mode="check", tier="task")
            self.assertEqual(clean["overall_status"], "passed", clean)

            pricing = proj / "src" / "main" / "java" / "demo" / "Pricing.java"
            pricing.write_text(
                pricing.read_text(encoding="utf-8").replace(
                    "unitPriceCents * quantity", "unitPriceCents + quantity"
                ),
                encoding="utf-8",
            )
            broken = execute_quality_policy(policy, mode="check", tier="task")
            self.assertEqual(broken["overall_status"], "failed", broken)

    def test_java_gradle_consumer_live_check(self) -> None:
        if not (shutil.which("gradle") and _has_working_java()):
            self.skipTest("gradle or a working Java runtime is not available")

        with tempfile.TemporaryDirectory(prefix="s2-gradle-live-") as tmp:
            proj = Path(tmp) / "java_gradle_app"
            shutil.copytree(_GRADLE_FIXTURE, proj)
            policy = load_quality_policy(str(proj))
            self.assertIn("java:check", [c.id for c in policy.checks])

            clean = execute_quality_policy(policy, mode="check", tier="task")
            self.assertEqual(clean["overall_status"], "passed", clean)

            pricing = proj / "src" / "main" / "java" / "demo" / "Pricing.java"
            pricing.write_text(
                pricing.read_text(encoding="utf-8").replace(
                    "unitPriceCents * quantity", "unitPriceCents + quantity"
                ),
                encoding="utf-8",
            )
            broken = execute_quality_policy(policy, mode="check", tier="task")
            self.assertEqual(broken["overall_status"], "failed", broken)


class CppConsumerIntegrationTest(unittest.TestCase):
    """C++ CMake/CTest & Clang discovery, ambiguity, clang-format live check/fix, and live CMake/clang-tidy."""

    def test_cpp_cmake_discovery_ambiguity_no_tests_vs_enabled_tests_and_clang_tidy_context(self) -> None:
        # 1. Missing build context and missing compile_commands.json both surface nonpassing unavailable.
        with tempfile.TemporaryDirectory(prefix="s2-cpp-missing-") as tmp:
            proj = Path(tmp) / "cpp_cmake_app"
            shutil.copytree(_CPP_FIXTURE, proj)

            policy = load_quality_policy(str(proj))
            by_id = {c.id: c for c in policy.checks}
            self.assertIn("cpp:verify", by_id)
            self.assertIn("cpp:clang-format", by_id)
            self.assertIn("cpp:clang-tidy", by_id)
            self.assertEqual(by_id["cpp:verify"].metadata.get("unresolved_status"), "unavailable")
            self.assertEqual(by_id["cpp:clang-tidy"].metadata.get("unresolved_status"), "unavailable")

            rep = execute_quality_policy(
                policy, mode="check", tier="task", check_ids=["cpp:verify", "cpp:clang-tidy"]
            )
            self.assertEqual(rep["overall_status"], "incomplete")

        # 2. Multiple configured build directories -> ambiguous (never guesses first one).
        with tempfile.TemporaryDirectory(prefix="s2-cpp-ambig-dirs-") as tmp:
            proj = Path(tmp) / "cpp_cmake_app"
            shutil.copytree(_CPP_FIXTURE, proj)
            for bname in ("build-debug", "build-release"):
                bdir = proj / bname
                bdir.mkdir()
                (bdir / "CMakeCache.txt").write_text(
                    f"CMAKE_HOME_DIRECTORY:INTERNAL={proj}\n", encoding="utf-8"
                )
            policy = load_quality_policy(str(proj))
            verify_chk = next(c for c in policy.checks if c.id == "cpp:verify")
            self.assertEqual(verify_chk.metadata.get("unresolved_status"), "unavailable")
            self.assertIn("build-debug", verify_chk.metadata.get("unresolved_reason", ""))
            self.assertIn("build-release", verify_chk.metadata.get("unresolved_reason", ""))

        # 3. Multiple presets -> ambiguous (never guesses first preset); single workflowPreset -> native command.
        with tempfile.TemporaryDirectory(prefix="s2-cpp-presets-") as tmp:
            root = Path(tmp)
            (root / "CMakeLists.txt").write_text(
                "cmake_minimum_required(VERSION 3.16)\nproject(p LANGUAGES CXX)\nenable_testing()\n",
                encoding="utf-8",
            )
            (root / "CMakePresets.json").write_text(
                json.dumps({
                    "version": 6,
                    "configurePresets": [
                        {"name": "debug", "binaryDir": "${sourceDir}/build/debug"},
                        {"name": "release", "binaryDir": "${sourceDir}/build/release"},
                    ],
                }),
                encoding="utf-8",
            )
            pol_ambig = load_quality_policy(str(root))
            v_ambig = next(c for c in pol_ambig.checks if c.id == "cpp:verify")
            self.assertEqual(v_ambig.metadata.get("unresolved_status"), "unavailable")
            self.assertIn("debug", v_ambig.metadata.get("unresolved_reason", ""))
            self.assertIn("release", v_ambig.metadata.get("unresolved_reason", ""))

            # Single workflow preset with noTestsAction: "error" uses native `cmake --workflow --preset`.
            (root / "CMakePresets.json").write_text(
                json.dumps({
                    "version": 6,
                    "configurePresets": [{"name": "ci", "binaryDir": "${sourceDir}/build"}],
                    "buildPresets": [{"name": "ci", "configurePreset": "ci"}],
                    "testPresets": [{"name": "ci", "configurePreset": "ci", "execution": {"noTestsAction": "error"}}],
                    "workflowPresets": [
                        {
                            "name": "ci",
                            "steps": [
                                {"type": "configure", "name": "ci"},
                                {"type": "build", "name": "ci"},
                                {"type": "test", "name": "ci"},
                            ],
                        }
                    ],
                }),
                encoding="utf-8",
            )
            pol_wf = load_quality_policy(str(root))
            v_wf = next(c for c in pol_wf.checks if c.id == "cpp:verify")
            self.assertNotIn("unresolved_status", v_wf.metadata)
            self.assertEqual(v_wf.command[1:], ["--workflow", "--preset", "ci"])

            # Workflow with TWO test steps where second lacks noTestsAction: "error" preserves ALL steps in order.
            (root / "CMakePresets.json").write_text(
                json.dumps({
                    "version": 6,
                    "configurePresets": [{"name": "ci", "binaryDir": "${sourceDir}/build"}],
                    "buildPresets": [{"name": "ci", "configurePreset": "ci"}],
                    "testPresets": [
                        {"name": "unit", "configurePreset": "ci", "execution": {"noTestsAction": "error"}},
                        {"name": "integration", "configurePreset": "ci"},
                    ],
                    "workflowPresets": [
                        {
                            "name": "ci",
                            "steps": [
                                {"type": "configure", "name": "ci"},
                                {"type": "build", "name": "ci"},
                                {"type": "test", "name": "unit"},
                                {"type": "test", "name": "integration"},
                            ],
                        }
                    ],
                }),
                encoding="utf-8",
            )
            pol_wf2 = load_quality_policy(str(root))
            v_wf2 = next(c for c in pol_wf2.checks if c.id == "cpp:verify")
            self.assertEqual(v_wf2.parser, "cmake-runner")
            self.assertEqual(
                v_wf2.metadata.get("workflow_steps"),
                ["configure:ci", "build:ci", "test:unit", "test:integration"],
            )

            # Workflow with unsupported 'package' step + test preset lacking noTestsAction: "error"
            # reports unresolved instead of dropping the package step.
            (root / "CMakePresets.json").write_text(
                json.dumps({
                    "version": 6,
                    "configurePresets": [{"name": "ci", "binaryDir": "${sourceDir}/build"}],
                    "buildPresets": [{"name": "ci", "configurePreset": "ci"}],
                    "testPresets": [{"name": "unit", "configurePreset": "ci"}],
                    "workflowPresets": [
                        {
                            "name": "ci",
                            "steps": [
                                {"type": "configure", "name": "ci"},
                                {"type": "build", "name": "ci"},
                                {"type": "test", "name": "unit"},
                                {"type": "package", "name": "ci"},
                            ],
                        }
                    ],
                }),
                encoding="utf-8",
            )
            pol_pkg = load_quality_policy(str(root))
            v_pkg = next(c for c in pol_pkg.checks if c.id == "cpp:verify")
            self.assertEqual(v_pkg.metadata.get("unresolved_status"), "unavailable")
            self.assertIn("package", v_pkg.metadata.get("unresolved_reason", ""))

            # Multi-config configure preset + Release build preset + no testPreset forwards --config Release.
            (root / "CMakePresets.json").write_text(
                json.dumps({
                    "version": 6,
                    "configurePresets": [
                        {"name": "mc", "generator": "Ninja Multi-Config", "binaryDir": "${sourceDir}/build-mc"}
                    ],
                    "buildPresets": [
                        {"name": "mc-rel", "configurePreset": "mc", "configuration": "Release"}
                    ],
                }),
                encoding="utf-8",
            )
            pol_mc = load_quality_policy(str(root))
            v_mc = next(c for c in pol_mc.checks if c.id == "cpp:verify")
            self.assertNotIn("unresolved_status", v_mc.metadata)
            self.assertIn("--config", v_mc.command)
            self.assertEqual(v_mc.command[v_mc.command.index("--config") + 1], "Release")

            # Explicit testPreset configuration is NOT overwritten by buildPreset configuration.
            (root / "CMakePresets.json").write_text(
                json.dumps({
                    "version": 6,
                    "configurePresets": [
                        {"name": "mc", "generator": "Ninja Multi-Config", "binaryDir": "${sourceDir}/build-mc"}
                    ],
                    "buildPresets": [
                        {"name": "mc-rel", "configurePreset": "mc", "configuration": "Release"}
                    ],
                    "testPresets": [
                        {"name": "mc-tst", "configurePreset": "mc", "configuration": "RelWithDebInfo"}
                    ],
                }),
                encoding="utf-8",
            )
            pol_mc_tst = load_quality_policy(str(root))
            v_mc_tst = next(c for c in pol_mc_tst.checks if c.id == "cpp:verify")
            self.assertNotIn("--config", v_mc_tst.command)

        # 4. CMake project WITHOUT enable_testing() distinguishes no-test project (cpp:build + not_applicable test).
        with tempfile.TemporaryDirectory(prefix="s2-cpp-notest-") as tmp:
            root = Path(tmp)
            (root / "CMakeLists.txt").write_text(
                "cmake_minimum_required(VERSION 3.16)\nproject(libonly LANGUAGES CXX)\nadd_library(a a.cpp)\n",
                encoding="utf-8",
            )
            (root / "a.cpp").write_text("int f() { return 1; }\n", encoding="utf-8")
            (root / "build").mkdir()
            (root / "build" / "CMakeCache.txt").write_text(
                f"CMAKE_HOME_DIRECTORY:INTERNAL={root}\n", encoding="utf-8"
            )
            pol = load_quality_policy(str(root))
            self.assertIn("cpp:build", [c.id for c in pol.checks])
            self.assertNotIn("cpp:verify", [c.id for c in pol.checks])
            self.assertTrue(
                any(s["capability"] == "cpp:test" and s["status"] == "not_applicable" for s in pol.skipped_capabilities),
                pol.skipped_capabilities,
            )

    def test_cpp_live_clang_format_check_only_and_fix_mode(self) -> None:
        cf_dir = _find_clang_format_dir()
        if not cf_dir:
            self.skipTest("clang-format is not available")

        old_path = _with_extra_path(cf_dir)
        try:
            with tempfile.TemporaryDirectory(prefix="s2-cpp-cf-") as tmp:
                proj = Path(tmp) / "cpp_cmake_app"
                shutil.copytree(_CPP_FIXTURE, proj)
                policy = load_quality_policy(str(proj))

                clean = execute_quality_policy(
                    policy, mode="check", tier="fast", check_ids=["cpp:clang-format"]
                )
                self.assertEqual(clean["overall_status"], "passed", clean)

                src_file = proj / "src" / "math_lib.cpp"
                bad_src = '#include "math_lib.hpp"\nnamespace demo{int line_total_cents(int unit_price_cents,int quantity){return unit_price_cents*quantity;}}\n'
                src_file.write_text(bad_src, encoding="utf-8")

                # Check-only detects violation without rewriting file.
                fail_rep = execute_quality_policy(
                    policy, mode="check", tier="fast", check_ids=["cpp:clang-format"]
                )
                self.assertEqual(fail_rep["overall_status"], "failed", fail_rep)
                self.assertEqual(src_file.read_text(encoding="utf-8"), bad_src)

                # Explicit fix mode formats file, records modification, and rechecks green.
                fix_rep = execute_quality_policy(
                    policy, mode="fix", tier="fast", check_ids=["cpp:clang-format"]
                )
                self.assertEqual(fix_rep["overall_status"], "passed", fix_rep)
                self.assertIn("src/math_lib.cpp", fix_rep["fix_changes"]["files_modified"])
        finally:
            _restore_path(old_path)

    def test_cpp_live_cmake_ctest_and_clang_tidy(self) -> None:
        if not (shutil.which("cmake") and shutil.which("ctest")):
            self.skipTest("cmake/ctest not available in this environment")

        with tempfile.TemporaryDirectory(prefix="s2-cpp-live-") as tmp:
            proj = Path(tmp) / "cpp_cmake_app"
            shutil.copytree(_CPP_FIXTURE, proj)

            # Configure the project natively into build/ (exports compile_commands.json).
            cfg = subprocess.run(
                ["cmake", "-S", str(proj), "-B", str(proj / "build")],
                cwd=proj,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(cfg.returncode, 0, cfg.stderr + cfg.stdout)

            policy = load_quality_policy(str(proj))
            by_id = {c.id: c for c in policy.checks}
            self.assertIn("cpp:verify", by_id)
            self.assertIn("cpp:clang-tidy", by_id)
            self.assertIn("build/compile_commands.json", by_id["cpp:clang-tidy"].config_files)

            # 1. Clean build + test passes.
            clean = execute_quality_policy(
                policy, mode="check", tier="task", check_ids=["cpp:verify"]
            )
            self.assertEqual(clean["overall_status"], "passed", clean)

            # 2. Source defect rebuilds before testing (never stale binary!) and fails at test stage.
            math_cpp = proj / "src" / "math_lib.cpp"
            orig_math = math_cpp.read_text(encoding="utf-8")
            math_cpp.write_text(
                orig_math.replace("unit_price_cents * quantity", "unit_price_cents + quantity"),
                encoding="utf-8",
            )
            test_fail = execute_quality_policy(
                policy, mode="check", tier="task", check_ids=["cpp:verify"]
            )
            self.assertEqual(test_fail["overall_status"], "failed", test_fail)
            tf_res = next(r for r in test_fail["results"] if r["check_id"] == "cpp:verify")
            self.assertIn("test", tf_res["reason"])

            # 3. Compile error stops at build stage and skips dependent test stage.
            math_cpp.write_text(
                orig_math.replace("unit_price_cents * quantity", "undefined_symbol_xyz"),
                encoding="utf-8",
            )
            build_fail = execute_quality_policy(
                policy, mode="check", tier="task", check_ids=["cpp:verify"]
            )
            self.assertEqual(build_fail["overall_status"], "failed", build_fail)
            bf_res = next(r for r in build_fail["results"] if r["check_id"] == "cpp:verify")
            self.assertIn("build", bf_res["reason"])
            self.assertIn("skipped dependent stage", bf_res["reason"])

            # Restore clean source.
            math_cpp.write_text(orig_math, encoding="utf-8")

            # 4. Required tests with 0 registered tests MUST fail via --no-tests=error.
            cmake_lists = proj / "CMakeLists.txt"
            orig_cm = cmake_lists.read_text(encoding="utf-8")
            cmake_lists.write_text(
                orig_cm.replace("add_test(NAME math_tests COMMAND test_math)\n", ""),
                encoding="utf-8",
            )
            subprocess.run(
                ["cmake", "-S", str(proj), "-B", str(proj / "build")],
                cwd=proj,
                check=True,
                capture_output=True,
                text=True,
                timeout=60,
            )
            zero_tests = execute_quality_policy(
                load_quality_policy(str(proj)), mode="check", tier="task", check_ids=["cpp:verify"]
            )
            self.assertEqual(zero_tests["overall_status"], "failed", zero_tests)
            cmake_lists.write_text(orig_cm, encoding="utf-8")

            # 5. Live clang-tidy when installed: warning on exit 0 is retained and surfaced.
            if shutil.which("clang-tidy"):
                math_cpp.write_text(
                    '#include "math_lib.hpp"\n\nnamespace demo {\n\n'
                    "int line_total_cents(int unit_price_cents, int quantity) {\n"
                    "  const int *ptr = 0;\n"
                    "  return ptr == 0 ? unit_price_cents * quantity : 0;\n"
                    "}\n\n} // namespace demo\n",
                    encoding="utf-8",
                )
                tidy_rep = execute_quality_policy(
                    policy, mode="check", tier="fast", check_ids=["cpp:clang-tidy"]
                )
                self.assertEqual(tidy_rep["overall_status"], "passed", tidy_rep)
                self.assertEqual(tidy_rep["acceptance_status"], "passed_with_advisories", tidy_rep)
                tidy_res = next(r for r in tidy_rep["results"] if r["check_id"] == "cpp:clang-tidy")
                self.assertTrue(
                    any("modernize-use-nullptr" in f["rule_id"] for f in tidy_res["findings"]),
                    tidy_res["findings"],
                )

            # 6. Live native workflow preset with two test steps (first passes, second fails,
            #    first lacks noTestsAction='error') MUST run the second test step and fail.
            with tempfile.TemporaryDirectory(prefix="s2-cpp-wf2-") as wf_tmp:
                wf_proj = Path(wf_tmp) / "wf_app"
                wf_proj.mkdir()
                (wf_proj / "CMakeLists.txt").write_text(
                    "cmake_minimum_required(VERSION 3.25)\n"
                    "project(wf_app LANGUAGES CXX)\n"
                    "enable_testing()\n"
                    "add_executable(ok_test ok.cpp)\n"
                    "add_executable(fail_test fail.cpp)\n"
                    "add_test(NAME unit_ok COMMAND ok_test)\n"
                    "add_test(NAME integration_fail COMMAND fail_test)\n",
                    encoding="utf-8",
                )
                (wf_proj / "ok.cpp").write_text("int main() { return 0; }\n", encoding="utf-8")
                (wf_proj / "fail.cpp").write_text("int main() { return 1; }\n", encoding="utf-8")
                (wf_proj / "CMakePresets.json").write_text(
                    json.dumps({
                        "version": 6,
                        "configurePresets": [{"name": "ci", "binaryDir": "${sourceDir}/build"}],
                        "buildPresets": [{"name": "ci", "configurePreset": "ci"}],
                        "testPresets": [
                            {"name": "unit", "configurePreset": "ci", "filter": {"include": {"name": "^unit_"}}},
                            {"name": "integration", "configurePreset": "ci", "filter": {"include": {"name": "^integration_"}}},
                        ],
                        "workflowPresets": [
                            {
                                "name": "ci",
                                "steps": [
                                    {"type": "configure", "name": "ci"},
                                    {"type": "build", "name": "ci"},
                                    {"type": "test", "name": "unit"},
                                    {"type": "test", "name": "integration"},
                                ],
                            }
                        ],
                    }),
                    encoding="utf-8",
                )
                wf_policy = load_quality_policy(str(wf_proj))
                wf_rep = execute_quality_policy(
                    wf_policy, mode="check", tier="task", check_ids=["cpp:verify"]
                )
                self.assertEqual(wf_rep["overall_status"], "failed", wf_rep)
                wf_res = next(r for r in wf_rep["results"] if r["check_id"] == "cpp:verify")
                self.assertIn("test:integration", wf_res["reason"])

            # 7. Live native multi-config generator (Ninja Multi-Config) + Release buildPreset
            #    + enabled tests + no testPreset passes -C Release to CTest.
            if shutil.which("ninja"):
                with tempfile.TemporaryDirectory(prefix="s2-cpp-mc-") as mc_tmp:
                    mc_proj = Path(mc_tmp) / "mc_app"
                    mc_proj.mkdir()
                    (mc_proj / "CMakeLists.txt").write_text(
                        "cmake_minimum_required(VERSION 3.21)\n"
                        "project(mc_app LANGUAGES CXX)\n"
                        "enable_testing()\n"
                        "add_executable(test_mc main.cpp)\n"
                        "target_compile_definitions(test_mc PRIVATE IS_RELEASE=$<CONFIG:Release>)\n"
                        "add_test(NAME check_release COMMAND test_mc)\n",
                        encoding="utf-8",
                    )
                    (mc_proj / "main.cpp").write_text(
                        "int main() { return IS_RELEASE ? 0 : 1; }\n", encoding="utf-8"
                    )
                    (mc_proj / "CMakePresets.json").write_text(
                        json.dumps({
                            "version": 6,
                            "configurePresets": [
                                {"name": "mc", "generator": "Ninja Multi-Config", "binaryDir": "${sourceDir}/build-mc"}
                            ],
                            "buildPresets": [
                                {"name": "mc-rel", "configurePreset": "mc", "configuration": "Release"}
                            ],
                        }),
                        encoding="utf-8",
                    )
                    mc_policy = load_quality_policy(str(mc_proj))
                    mc_pass = execute_quality_policy(
                        mc_policy, mode="check", tier="task", check_ids=["cpp:verify"]
                    )
                    self.assertEqual(mc_pass["overall_status"], "passed", mc_pass)

                    # Failing Release test must surface accurately.
                    (mc_proj / "main.cpp").write_text("int main() { return 1; }\n", encoding="utf-8")
                    mc_fail = execute_quality_policy(
                        mc_policy, mode="check", tier="task", check_ids=["cpp:verify"]
                    )
                    self.assertEqual(mc_fail["overall_status"], "failed", mc_fail)


if __name__ == "__main__":
    unittest.main()
