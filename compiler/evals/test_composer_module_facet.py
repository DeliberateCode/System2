"""Pin the composer shim's in-process module-import behavior.

Production ``plugin/scripts/composer.py`` must always route both CLI and
in-process Python callers through the vendored ``_system2_compiler`` bundle,
even when ``SYSTEM2_USE_BUNDLE=0`` is set, and must never load or re-export the
retired CLAUDE.md-writing ``composer.py.preflip`` engine.
"""

import importlib
import os
import shutil
import sys
import tempfile
import unittest

from evals import matrix, oracle

_SCRIPTS_DIR = os.path.join(oracle.PLUGIN_ROOT, "scripts")

_FACET_SYMBOLS = ("compose", "main", "drift_check", "_write_outputs", "_uninstall")


class ModuleImportFacetTest(unittest.TestCase):
    """The in-process ``import composer`` facet always routes through the
    vendored bundle and never loads ``composer.py.preflip``."""

    @classmethod
    def setUpClass(cls):
        if _SCRIPTS_DIR not in sys.path:
            sys.path.insert(0, _SCRIPTS_DIR)

    def _fresh_import(self, use_bundle_env):
        """Import composer.py without using a cached module."""
        for name in ("composer", "_composer_preflip"):
            sys.modules.pop(name, None)
        env_backup = os.environ.get("SYSTEM2_USE_BUNDLE")
        try:
            if use_bundle_env is None:
                os.environ.pop("SYSTEM2_USE_BUNDLE", None)
            else:
                os.environ["SYSTEM2_USE_BUNDLE"] = use_bundle_env
            shim = importlib.import_module("composer")
        finally:
            if env_backup is None:
                os.environ.pop("SYSTEM2_USE_BUNDLE", None)
            else:
                os.environ["SYSTEM2_USE_BUNDLE"] = env_backup
        return shim

    def _assert_uses_bundle_not_preflip(self, shim):
        self.assertIsNone(
            sys.modules.get("_composer_preflip"),
            "composer.py must never load the retired '_composer_preflip' engine",
        )
        self.assertFalse(
            os.path.exists(os.path.join(_SCRIPTS_DIR, "composer.py.preflip")),
            "composer.py.preflip must not remain in plugin/scripts/",
        )
        for name in _FACET_SYMBOLS:
            with self.subTest(symbol=name):
                fn = getattr(shim, name, None)
                self.assertTrue(callable(fn), f"composer.{name} must be callable")
                self.assertNotEqual(
                    getattr(fn, "__module__", ""),
                    "_composer_preflip",
                    f"composer.{name} must not come from _composer_preflip",
                )

    def test_in_process_import_uses_bundle_unset(self):
        self._assert_uses_bundle_not_preflip(self._fresh_import(None))

    def test_in_process_import_uses_bundle_on(self):
        self._assert_uses_bundle_not_preflip(self._fresh_import("1"))

    def test_in_process_import_ignores_legacy_bypass_flag(self):
        # SYSTEM2_USE_BUNDLE=0 is retired and must not fall back to the legacy writer.
        shim = self._fresh_import("0")
        self._assert_uses_bundle_not_preflip(shim)
        proj = tempfile.mkdtemp(prefix="facet-no-claude-md-")
        try:
            result = shim.compose(oracle.PLUGIN_ROOT, [matrix.TEST_OVERLAY], proj)
            self.assertEqual(result["errors"], [], result)
            self.assertIn(
                os.path.join(proj, ".system2", "claude-code", "orchestrator.md"),
                result["files_to_write"],
            )
            self.assertNotIn(
                os.path.join(proj, "CLAUDE.md"),
                result["files_to_write"],
            )
            shim._write_outputs(
                proj,
                result["composed_orchestrator"],
                result["lock"],
                result["auxiliary_agents"],
            )
            self.assertFalse(
                os.path.exists(os.path.join(proj, "CLAUDE.md")),
                "composer._write_outputs must never write consumer CLAUDE.md",
            )
            self.assertTrue(
                os.path.isfile(
                    os.path.join(proj, ".system2", "claude-code", "orchestrator.md")
                ),
                "composer._write_outputs must write .system2/claude-code/orchestrator.md",
            )
        finally:
            shutil.rmtree(proj, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
