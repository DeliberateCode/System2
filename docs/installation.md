# Installation and Updating

System2 supports Claude Code, Codex, Pi, and Antigravity for its explicit, opt-in outcome-driven workflow. Installing System2 never creates or modifies a repository's `CLAUDE.md` or `AGENTS.md`, and ordinary conversations in the same repository stay outside System2.

| Harness | After installing | Start workflow | Deliberate inquiry |
|---------|------------------|----------------|--------------------|
| **[Claude Code](installation/claude-code.md)** | Restart Claude Code. No `CLAUDE.md` setup required (`/system2:init` is retired). | `/system2:run <task>` | `/system2:deliberate-inquiry <request>` |
| **[Codex](installation/codex.md)** | Restart Codex. No separate System2 setup. | `$system2:system2 <task>` | `$system2:deliberate-inquiry <request>` |
| **[Pi](installation/pi.md)** | Restart Pi or run `/reload`. The package sets up its specialist automatically. | `/system2 <task>` | `/skill:deliberate-inquiry <request>` |
| **[Antigravity](installation/antigravity.md)** | Run `agy plugin install https://github.com/DeliberateCode/System2/tree/main/distributions/antigravity`. | `/system2 <task>` | `/deliberate-inquiry <request>` |

Codex, Pi, and Antigravity include the overlay and profile tools in the normal install. These commands need Python 3.11 or newer (`python3`); no separate compiler install or environment setting is required. The per-harness guides also cover explicit migration for older repositories (including legacy System2 `CLAUDE.md` personas and Pi/Codex preview files).

All supported harnesses share gates, role contracts, spec artifacts, and verification guidance. Claude Code uses native subagents and plugin hooks. Codex uses native subagent threads; Pi uses the official subagent extension; Antigravity uses native plugin subagents via `invoke_subagent`. On Codex, Pi, and Antigravity, the host remains responsible for permissions and enforcement.

For workflow concepts, see the [README](../README.md). For optional overlays and profiles, see [Overlays and profiles](overlays.md).
