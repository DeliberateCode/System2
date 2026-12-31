"""Regression tests for repository-level evaluations."""

import importlib.util
import os
import tempfile
from pathlib import Path
from unittest import mock

_SPEC = importlib.util.spec_from_file_location(
    "root_run_evals", Path(__file__).with_name("run_evals.py")
)
assert _SPEC and _SPEC.loader
run_evals = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(run_evals)


def test_requirement_identifier_guard_rejects_a_production_script():
    fd, planted_path = tempfile.mkstemp(
        prefix=".identifier-guard-",
        suffix=".py",
        dir=run_evals.REPO_ROOT / "plugin" / "scripts",
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write("# REQ" + "-999\n")
        with mock.patch.object(run_evals, "record") as record:
            run_evals.check_no_requirement_ids_in_implementation_files()
    finally:
        os.unlink(planted_path)

    record.assert_called_once()
    assert record.call_args.args[2] is False
    assert os.path.basename(planted_path) in record.call_args.args[3]


def test_maintained_documentation_balances_harnesses_and_current_contracts():
    repo = run_evals.REPO_ROOT
    readme = (repo / "README.md").read_text(encoding="utf-8")
    installation_index = (repo / "docs" / "installation.md").read_text(
        encoding="utf-8"
    )
    installation_guides = {
        harness: (repo / "docs" / "installation" / filename).read_text(
            encoding="utf-8"
        )
        for harness, filename in (
            ("Claude Code", "claude-code.md"),
            ("Codex", "codex.md"),
            ("Pi", "pi.md"),
            ("Antigravity", "antigravity.md"),
        )
    }
    pi_install = installation_guides["Pi"]
    compiler_readme = (repo / "compiler" / "README.md").read_text(
        encoding="utf-8"
    )
    ci_workflow = (repo / ".github" / "workflows" / "ci.yml").read_text(
        encoding="utf-8"
    )
    overlay_guide = (
        repo / "docs" / "overlays" / "claude-code.md"
    ).read_text(encoding="utf-8")

    assert "all four support the same gates, roles, and project artifacts" in readme
    assert "Codex uses native subagent threads; Pi uses the official subagent extension" in installation_index
    for harness, guide in installation_guides.items():
        for heading in ("## Install", "## Run", "## Runtime boundary", "## Update", "## Remove"):
            assert heading in guide, f"{harness} guide is missing {heading}"
    combined_user_docs = "\n".join(
        [readme, installation_index, *installation_guides.values()]
    ).lower()
    for unequal_claim in (
        "reference harness",
        "reference implementation",
        "reference channel",
        "current reference",
        "primary harness",
    ):
        assert unequal_claim not in combined_user_docs
    assert "No `CLAUDE.md` setup required" in installation_index
    assert "No separate System2 setup" in installation_index
    assert "sets up its specialist automatically" in installation_index
    assert "No separate System2 configuration" in installation_guides["Codex"]
    assert "$system2:system2-compose" in installation_guides["Codex"]
    assert "pi install git:github.com/DeliberateCode/System2" in pi_install
    assert pi_install.index("pi --version") < pi_install.index("pi install git:")
    assert "pi update --self" in pi_install
    assert "/system2 <your task>" in pi_install
    assert "sets up its specialist automatically" in pi_install
    assert "`/system2-setup` is only for checking or retrying" in pi_install
    assert "/system2-compose" in pi_install
    for guide in (installation_guides["Codex"], pi_install):
        assert "Python 3.11 or newer" in guide
        assert "export SYSTEM2_SOURCE" not in guide
    assert "System2 checks its specialist definition before dispatch" in pi_install
    assert "Pi's normal subprocess configuration and permissions" in pi_install
    assert "bash compiler/evals/channel_upgrade_smoke.sh" in ci_workflow
    assert "python -m unittest discover" in ci_workflow
    for target in ("claude-code", "codex", "pi", "antigravity"):
        assert f"`{target}`" in compiler_readme
    assert (
        "Pi extension validates the reserved specialist definition before dispatch "
        "and blocks the call if the definition is missing or invalid"
        in compiler_readme
    )
    assert "subprocess context is not permission isolation" in compiler_readme
    assert "Codex role guidance does not add a permission layer" in compiler_readme
    assert (
        "Each host retains authority over permissions, tools, sandboxing, and trust"
        in compiler_readme
    )
    assert "--base ../plugin" in compiler_readme
    assert "--overlays" in compiler_readme
    assert "optional `.system2/overlays.json` input list" in overlay_guide
    assert "spec/overlay-manifest.lock" in overlay_guide
    assert "--remove overlay-a" in overlay_guide
    assert "--remove OverlayA" not in overlay_guide


def test_claude_agents_preserve_requirements_to_verification_traceability():
    expected_excerpts = {
        "requirements-engineer.md": (
            "Each requirement gets an ID: REQ-001, REQ-002, ...",
            "Traceability Matrix (Requirement -> Design Section -> Task IDs, when those artifacts exist)",
        ),
        "design-architect.md": (
            "Verification Strategy (mapping to acceptance criteria or requirements and proportionate verification",
        ),
        "task-planner.md": (
            "Task ID: TASK-001, TASK-002, ...",
            "Traceability (REQ IDs -> TASK IDs, when `spec/requirements.md` exists)",
        ),
        "executor.md": (
            "Preserve the authorized outcome, explicit user decisions, binding contracts, and permission boundaries.",
            "without requesting a corrective requirements packet",
        ),
        "test-engineer.md": (
            "approved behavior change (cite the authorized outcome, explicit user decision, or spec reference when present)",
        ),
        "eval-engineer.md": ("Traceability (relevant REQ IDs or failure modes -> eval cases",),
        "code-reviewer.md": (
            "Outcome and constraint alignment: satisfaction of the original requested outcome, explicit user decisions, and binding constraints",
        ),
    }

    agents_dir = run_evals.REPO_ROOT / "plugin" / "agents"
    for filename, excerpts in expected_excerpts.items():
        content = (agents_dir / filename).read_text(encoding="utf-8")
        for excerpt in excerpts:
            assert excerpt in content, f"{filename} is missing {excerpt!r}"
