"""Pi package layout and install-path checks."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_HERE = os.path.dirname(os.path.abspath(__file__))
_COMPILER_ROOT = os.path.dirname(_HERE)
_TOOLS_DIR = os.path.join(_COMPILER_ROOT, "tools")
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)

import build_pi_package  # noqa: E402
from evals import matrix, oracle  # noqa: E402
from system2_compiler import ir  # noqa: E402
from system2_compiler.backends.pi import PiBackend  # noqa: E402


def _build(dest):
    with tempfile.TemporaryDirectory(prefix="pi-emission-") as staging:
        result = ir.compose(oracle.PLUGIN_ROOT, [], staging)
        if result.graph is None:
            raise AssertionError(result.errors)
        PiBackend().emit(result.graph, staging)
        build_pi_package.build(
            staging, dest, interviewer_contract=result.graph.inquiry.interviewer_contract,
        )


def _assert_installed_version_lifecycle(test, channel, version_key):
    source = Path(oracle.PLUGIN_REPO_ROOT)
    expected = (source / "VERSION").read_text(encoding="utf-8").strip()
    old_version = "0.0.0" if expected != "0.0.0" else "0.0.0-older"
    ambient_version = "0.0.1" if expected != "0.0.1" else "0.0.2"
    with tempfile.TemporaryDirectory(prefix=f"{channel}-installed-") as tmp:
        root = Path(tmp).resolve()
        install = root / "install" / "compiler"
        shutil.copytree(source / "distributions" / channel / "compiler", install)
        home = root / "home"
        home.mkdir()
        project = root / "project"
        project.mkdir()
        overlay = root / "test-overlay"
        shutil.copytree(matrix.TEST_OVERLAY, overlay)
        (root / "VERSION").write_text(ambient_version + "\n", encoding="utf-8")
        lock = project / ".system2" / channel / f"system2.{channel}.lock.json"

        def run(*args, code=0):
            result = subprocess.run(
                [sys.executable, "-ISB", str(install / "run.py"), *args, "--format", "json"],
                cwd=project, env={"HOME": str(home), "PATH": os.defpath},
                capture_output=True, text=True, timeout=30,
            )
            test.assertEqual(result.returncode, code, result.stderr + result.stdout)
            return json.loads(result.stdout)

        compose = ("compile", "--overlays", str(overlay))
        test.assertEqual(run(*compose, "--dry-run")["status"], "success")
        test.assertFalse(lock.exists())
        test.assertEqual(run(*compose)["status"], "success")
        data = json.loads(lock.read_bytes())
        test.assertEqual(data[version_key], expected)
        current_versions = {"installed": expected, "locked": expected}
        healthy = run("doctor")
        test.assertEqual(healthy["status"], "ok")
        test.assertEqual(healthy["system2_version"], current_versions)

        data[version_key] = old_version
        lock.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        stale_bytes = lock.read_bytes()
        stale = run("doctor", code=1)
        test.assertEqual(stale["status"], "stale_base")
        test.assertEqual(stale["system2_version"], {"installed": expected, "locked": old_version})
        kinds = {detail["kind"] for detail in stale["details"]}
        test.assertIn("stale_base", kinds)
        test.assertNotIn("broken", kinds)

        refresh = ("compile", "--from-lock")
        test.assertEqual(run(*refresh, "--dry-run")["status"], "success")
        test.assertEqual(lock.read_bytes(), stale_bytes)
        test.assertEqual(run(*refresh)["status"], "success")
        test.assertEqual(json.loads(lock.read_bytes())[version_key], expected)
        refreshed = run("doctor")
        test.assertEqual(refreshed["status"], "ok")
        test.assertEqual(refreshed["system2_version"], current_versions)


class PiPackageTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="pi-package-")
        self.addCleanup(self.temp.cleanup)
        self.root = self.temp.name
        _build(self.root)
        self.package = json.loads(Path(self.root, "package.json").read_text())

    def test_package_exposes_only_the_setup_extension_entrypoint(self):
        self.assertEqual(
            set(os.listdir(self.root)),
            {"LICENSE", "README.md", "package.json", "prompts", "skills", "subagents"},
        )
        self.assertEqual(
            self.package["pi"],
            {
                "extensions": ["./subagents/index.ts"],
                "skills": ["./skills"],
                "prompts": ["./prompts/*.md"],
            },
        )
        for key in ("extensions", "scripts", "dependencies"):
            self.assertNotIn(key, self.package)
        self.assertIn("compiler", self.package["files"])

    def test_package_has_the_simple_command_surface(self):
        self.assertEqual(
            set(os.listdir(os.path.join(self.root, "prompts"))),
            {"system2.md", "system2-doctor.md", "system2-compose.md", "system2-profile.md"},
        )
        skills = sorted(os.listdir(os.path.join(self.root, "skills")))
        role_skills = [name for name in skills if name.startswith("system2-role-")]
        self.assertEqual(len(role_skills), 13)
        self.assertEqual(set(skills) - set(role_skills), {"deliberate-inquiry"})

    def test_readme_documents_install_run_update_and_remove(self):
        readme = Path(self.root, "README.md").read_text()
        source = "git:github.com/DeliberateCode/System2"
        self.assertIn(f"pi install {source}", readme)
        self.assertIn("/system2 <your task>", readme)
        self.assertIn(f"pi update {source}", readme)
        self.assertIn(f"pi remove {source}", readme)
        self.assertIn("/system2-setup", readme)
        self.assertIn("bundled official Pi example", readme)

    def test_repository_root_is_installable_from_git(self):
        root_manifest = json.loads(Path(
            oracle.PLUGIN_REPO_ROOT, "package.json"
        ).read_text())
        self.assertEqual(
            root_manifest["pi"],
            {
                "extensions": ["./distributions/pi/subagents/index.ts"],
                "skills": ["./distributions/pi/skills"],
                "prompts": ["./distributions/pi/prompts/*.md"],
            },
        )
        self.assertIn("pi-package", root_manifest["keywords"])
        self.assertEqual(root_manifest["files"], ["distributions/pi"])
        self.assertEqual(root_manifest["name"], self.package["name"])
        self.assertEqual(root_manifest["version"], self.package["version"])
        version = Path(oracle.PLUGIN_REPO_ROOT, "VERSION").read_text(encoding="utf-8").strip()
        self.assertEqual(self.package["version"], version)
        self.assertEqual(root_manifest["peerDependencies"], self.package["peerDependencies"])

    def test_installed_compiler_reports_and_refreshes_release_version(self):
        _assert_installed_version_lifecycle(self, "pi", "pi_package_version")


if __name__ == "__main__":
    unittest.main()
