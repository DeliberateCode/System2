"""Cross-harness contract tests for deliberate-inquiry and deliberate-interviewer."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from evals import oracle
from system2_compiler import ir
from system2_compiler.backends.antigravity import AntigravityBackend
from system2_compiler.backends.codex import CodexBackend
from system2_compiler.backends.pi import PiBackend

_REPO_ROOT = Path(oracle.PLUGIN_REPO_ROOT)
_PLUGIN_ROOT = Path(oracle.PLUGIN_ROOT)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class DeliberateInquiryCrossHarnessContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="deliberate-inquiry-contract-")
        root = Path(cls.tmp.name)
        cls.dirs = {
            "codex": root / "codex",
            "pi": root / "pi",
            "antigravity": root / "antigravity",
        }
        for d in cls.dirs.values():
            d.mkdir()
        result = ir.compose(str(_PLUGIN_ROOT), [], str(cls.dirs["codex"]))
        if result.graph is None:
            raise AssertionError(result.errors)
        cls.graph = result.graph
        CodexBackend().emit(cls.graph, str(cls.dirs["codex"]))
        PiBackend().emit(cls.graph, str(cls.dirs["pi"]))
        AntigravityBackend().emit(cls.graph, str(cls.dirs["antigravity"]))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_all_four_harnesses_preserve_two_agent_contract_and_guardrails(self):
        skills = {
            "claude-code": _read(_PLUGIN_ROOT / "skills" / "deliberate-inquiry" / "SKILL.md"),
            "pi": _read(self.dirs["pi"] / ".pi" / "skills" / "deliberate-inquiry" / "SKILL.md"),
            "antigravity": _read(self.dirs["antigravity"] / "skills" / "deliberate-inquiry" / "SKILL.md"),
            "codex": _read(self.dirs["codex"] / "skills" / "deliberate-inquiry" / "SKILL.md"),
        }
        required_clauses = (
            "You are the primary agent",
            "For clear, trivial, or ordinary reversible work with no material gap or reserved choice, skip inquiry",
            "## Use one separate interviewer",
            "## Investigate and reply",
            "## Stop and synthesize",
            "No minimum rounds, no consensus requirement, no mandatory brief artifact, no additional approval gate, and no automatic trigger based merely on ambiguity.",
            "never silently substitute a fresh interviewer pretending continuity",
            "self-critique",
            "never authorizes implementation, waives approval gates, activates System2, or replaces mandatory independent final review",
        )
        for harness, text in skills.items():
            with self.subTest(harness=harness):
                self.assertTrue(text.startswith("---\n"))
                self.assertIn("name: deliberate-inquiry\n", text)
                for clause in required_clauses:
                    self.assertIn(clause, text)

    def _emit_with(self, skill_edits=(), contract_edit=None):
        """Compose an edited copy of the canonical plugin and return each channel's files."""
        with tempfile.TemporaryDirectory(prefix="deliberate-inquiry-source-") as tmp:
            base = Path(tmp, "plugin")
            shutil.copytree(_PLUGIN_ROOT, base)
            edits = [("skills/deliberate-inquiry/SKILL.md", old, new) for old, new in skill_edits]
            if contract_edit:
                edits.append(("agents/deliberate-interviewer.md", *contract_edit))
            for relative, old, new in edits:
                text = _read(base / relative)
                self.assertEqual(text.count(old), 1, old)
                (base / relative).write_text(text.replace(old, new), encoding="utf-8")
            graph = ir.compose(str(base), [], str(Path(tmp, "project"))).graph
            return graph, {
                backend.name: dict(backend._planned_files(graph))
                for backend in (CodexBackend(), PiBackend(), AntigravityBackend())
            }

    def test_canonical_wording_reaches_every_generated_channel(self):
        graph, files = self._emit_with(
            skill_edits=[
                ("Match effort to stakes", "MARKER-STEP Match effort to stakes"),
                ("Seek and weigh counterevidence", "MARKER-EVIDENCE Seek and weigh counterevidence"),
                ("Inquiry is not approval", "MARKER-CLOSE Inquiry is not approval"),
            ],
            contract_edit=("Group independent questions.", "MARKER-CONTRACT Group independent questions."),
        )
        skill = "skills/deliberate-inquiry/SKILL.md"
        for text in (files["codex"][skill], files["pi"][".pi/" + skill], files["antigravity"][skill]):
            for marker in ("MARKER-STEP", "MARKER-EVIDENCE", "MARKER-CLOSE"):
                self.assertIn(marker, text)
            for claude_only in ("agentId", "SendMessage(", "subagent_type", "In Claude Code"):
                self.assertNotIn(claude_only, text)
        self.assertIn("MARKER-CONTRACT", files["codex"][skill])
        self.assertIn("MARKER-CONTRACT", files["antigravity"]["agents/deliberate-interviewer.md"])
        # build_pi_package.py writes this value into inquiry.ts.
        self.assertIn("MARKER-CONTRACT", graph.inquiry.interviewer_contract)

    def test_unadapted_native_passage_is_refused(self):
        with self.assertRaisesRegex(ValueError, "expected one match for 'record'"):
            self._emit_with(skill_edits=[("Record the returned `agentId`.", "Note the agent.")])

    def test_claude_code_interviewer_uses_verified_zero_tool_pattern_and_sendmessage_continuity(self):
        agent_text = _read(_PLUGIN_ROOT / "agents" / "deliberate-interviewer.md")
        fm = agent_text.split("---\n", 2)[1]
        self.assertIn("name: deliberate-interviewer", fm)
        self.assertIn("model: inherit", fm)
        self.assertIn("permissionMode: dontAsk", fm)
        # Must NOT rely on empty `tools: []` (which defaults to all tools in Claude Code 2.1.358)
        self.assertNotIn("tools: []", fm)
        self.assertIn("tools:\n  - Read\n", fm)
        self.assertIn("disallowedTools:\n  - Read\n  - mcp__*\n", fm)

        plugin_json = json.loads(_read(_PLUGIN_ROOT / ".claude-plugin" / "plugin.json"))
        self.assertIn("./agents/deliberate-interviewer.md", plugin_json["agents"])

        skill_text = _read(_PLUGIN_ROOT / "skills" / "deliberate-inquiry" / "SKILL.md")
        self.assertIn('Agent(subagent_type="system2:deliberate-interviewer"', skill_text)
        self.assertIn("SendMessage(to=<agentId>", skill_text)
        self.assertIn("--no-session-persistence", skill_text)

    def test_antigravity_interviewer_uses_verified_send_message_allowlist_and_cleanup(self):
        agent_text = _read(self.dirs["antigravity"] / "agents" / "deliberate-interviewer.md")
        fm = agent_text.split("---\n", 2)[1]
        self.assertIn("name: deliberate-interviewer\n", fm)
        self.assertIn("subagent: true\n", fm)
        self.assertIn("mainAgent: false\n", fm)
        self.assertIn("inheritMcp: false\n", fm)
        self.assertIn("tools:\n- send_message\n", fm)
        for forbidden_tool in ("read_file", "edit_file", "write_file", "run_command", "search_web"):
            self.assertNotIn(forbidden_tool, fm)

        skill_text = _read(self.dirs["antigravity"] / "skills" / "deliberate-inquiry" / "SKILL.md")
        self.assertIn('invoke_subagent(TypeName="deliberate-interviewer"', skill_text)
        self.assertIn("send_message(Recipient=<conversationId>", skill_text)
        self.assertIn('manage_subagents(Action="kill"', skill_text)
        # Body must stay well below Antigravity's 24000-byte skill load cap
        body = skill_text.split("---\n", 2)[2]
        self.assertLess(len(body.encode("utf-8")), 24000)

    def test_pi_uses_zero_tool_system2_inquiry_and_preserves_older_pi_compatibility(self):
        skill_text = _read(self.dirs["pi"] / ".pi" / "skills" / "deliberate-inquiry" / "SKILL.md")
        self.assertIn("system2_inquiry", skill_text)
        self.assertIn('{"action":"start","message":"..."}', skill_text)
        self.assertIn('{"action":"reply","id":"<UUID>","message":"..."}', skill_text)
        self.assertIn('{"action":"end","id":"<UUID>"}', skill_text)
        self.assertIn("persist: true", skill_text)
        self.assertIn("Pi 1.10.0", skill_text)

        inquiry_ts = _read(_REPO_ROOT / "compiler" / "tools" / "templates" / "pi_subagents" / "inquiry.ts")
        self.assertIn('import * as piAgent from "@earendil-works/pi-coding-agent"', inquiry_ts)
        self.assertIn("isInquiryPiVersionSupported", inquiry_ts)
        self.assertIn("streamSimple", inquiry_ts)
        self.assertIn('event.type.startsWith("toolcall")', inquiry_ts)

    def test_codex_declares_honest_advisory_boundary_and_self_critique_fallback(self):
        skill_text = _read(self.dirs["codex"] / "skills" / "deliberate-inquiry" / "SKILL.md")
        self.assertIn('fork_turns: "none"', skill_text)
        self.assertIn("followup_task", skill_text)
        self.assertIn("send_input", skill_text)
        self.assertIn("instructions-guided, not host-locked", skill_text)
        self.assertIn("cannot bundle custom agent TOMLs", skill_text)
        self.assertIn("Mandatory fallback when host-locked isolation is required", skill_text)
        self.assertIn("do **not** spawn an unrestricted Codex interviewer", skill_text)
        # Must NEVER falsely claim host-enforced tool removal on Codex
        self.assertNotIn("Codex host-enforces zero tools", skill_text)

        lock = json.loads(_read(self.dirs["codex"] / "system2.codex.lock.json"))
        self.assertIn("instructions-guided, not host-locked", lock["FIDELITY"])

    def test_orchestrator_integrates_deliberate_inquiry_without_new_gate_and_preserves_overlays(self):
        orch_surfaces = {
            "claude-code": self.graph.base_template.text,
            "codex": _read(self.dirs["codex"] / "skills" / "system2" / "SKILL.md"),
            "pi": _read(self.dirs["pi"] / ".pi" / "prompts" / "system2.md"),
            "antigravity": _read(self.dirs["antigravity"] / "skills" / "system2" / "SKILL.md"),
        }
        for harness, text in orch_surfaces.items():
            with self.subTest(harness=harness):
                self.assertIn("- Deliberate inquiry.", text)
                self.assertIn("Ordinary reversible decisions proceed without inquiry.", text)
                self.assertIn("Specialists do not run inquiry themselves", text)
                self.assertIn("never authorizes implementation, waives approval, or replaces mandatory independent final review", text)

        # Overlay compatibility invariant: 13 pipeline roles and 22 anchors untouched
        anchor_map = json.loads(_read(_PLUGIN_ROOT / "schemas" / "anchor-map.json"))
        self.assertEqual(len(anchor_map["agents"]), 13)
        self.assertNotIn("deliberate-interviewer", anchor_map["agents"])
        total_anchors = sum(len(v["anchors"]) for v in anchor_map["agents"].values())
        self.assertEqual(total_anchors, 22)
        self.assertEqual(len(self.graph.roles), 13)
        self.assertNotIn("deliberate-interviewer", self.graph.delegation_contract.preferred_order)


if __name__ == "__main__":
    unittest.main()
