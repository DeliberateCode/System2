"""Bundle-equivalence regression tests.

Verifies that the production plugin shim ``plugin/scripts/composer.py`` matches
the source ``system2_compiler.cli`` across every CLI-contract verb — both under
default execution and when the retired ``SYSTEM2_USE_BUNDLE=0`` flag is set —
and never writes consumer ``CLAUDE.md``.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

from evals import oracle
from evals import test_cli_contract as clic

SCRIPTS_DIR = os.path.join(oracle.PLUGIN_ROOT, "scripts")
SHIM_PATH = os.path.join(SCRIPTS_DIR, "composer.py")


def _capture_shim(cell, env_extra):
    """Run *cell*'s composer-flag argv against ``plugin/scripts/composer.py``."""
    home = tempfile.mkdtemp(prefix="bundle-eq-home-")
    project = tempfile.mkdtemp(prefix="bundle-eq-proj-")
    env = clic._hermetic_env(home)
    env.update(env_extra)
    try:
        for step in cell.setup:
            clic._run_compiler_setup(step, project, env)
        argv = clic._resolve_argv(cell.oracle_argv, project, home)
        capture_started = time.time()
        completed = subprocess.run(
            [sys.executable, SHIM_PATH] + argv,
            capture_output=True, text=True, env=env, cwd=SCRIPTS_DIR,
        )
        capture_finished = time.time()
        if os.path.exists(os.path.join(project, "CLAUDE.md")):
            raise AssertionError(
                f"[{cell.name}] composer.py shim unexpectedly wrote consumer CLAUDE.md"
            )
        stdout, stderr = clic._normalize_capture(
            completed.stdout, completed.stderr, project, home,
            capture_started, capture_finished,
        )
        return stdout, stderr, completed.returncode
    finally:
        shutil.rmtree(home, ignore_errors=True)
        shutil.rmtree(project, ignore_errors=True)


class BundleEquivalenceTest(unittest.TestCase):
    """Hard gate: shim/bundle output == source compiler CLI, every verb."""

    @classmethod
    def setUpClass(cls):
        oracle.verify_pin()
        if not os.path.isdir(os.path.join(SCRIPTS_DIR, "_system2_compiler")):
            raise unittest.SkipTest(
                "vendored bundle absent; run `python3 compiler/tools/regen_all.py` first"
            )

    def test_bundle_matches_source_compiler_across_all_verbs(self):
        for cell in clic._cells():
            with self.subTest(cell=cell.name):
                src_out, src_err, src_code = clic._capture_compiler(cell)
                bun_out, bun_err, bun_code = _capture_shim(cell, {})
                self.assertEqual(
                    src_code, bun_code,
                    msg=f"[{cell.name}] exit code: source {src_code} != bundle {bun_code}",
                )
                self.assertEqual(
                    src_out, bun_out,
                    msg=f"[{cell.name}] stdout mismatch: bundle != source compiler",
                )
                self.assertEqual(
                    src_err, bun_err,
                    msg=f"[{cell.name}] stderr mismatch: bundle != source compiler",
                )

    def test_legacy_bypass_env_still_routes_through_bundle(self):
        # SYSTEM2_USE_BUNDLE=0 must not re-enable legacy CLAUDE.md writing.
        for name in ("compose_json", "compose_dry_run_text", "uninstall_last_json"):
            cell = next(c for c in clic._cells() if c.name == name)
            with self.subTest(cell=name):
                src_out, src_err, src_code = clic._capture_compiler(cell)
                off_out, off_err, off_code = _capture_shim(
                    cell, {"SYSTEM2_USE_BUNDLE": "0"}
                )
                self.assertEqual((src_out, src_err, src_code), (off_out, off_err, off_code))

    def test_self_teeth_one_byte_divergence_is_caught(self):
        """A one-byte mutation of the source output must not equal the bundle's."""
        cell = clic._cells()[0]
        src_out, _src_err, _src_code = clic._capture_compiler(cell)
        bun_out, _bun_err, _bun_code = _capture_shim(cell, {})
        self.assertEqual(src_out, bun_out)
        mutated = src_out + "X" if src_out else "X"
        self.assertNotEqual(mutated, bun_out)


if __name__ == "__main__":
    unittest.main()
