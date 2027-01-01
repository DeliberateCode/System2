# Installation and Updating (Antigravity)

System2 is available as a native Antigravity plugin. It extends Antigravity's base orchestrator through opt-in workflow, deliberate-inquiry, doctor, overlay, and profile skills, and registers all 13 pipeline specialist roles plus a dedicated host-restricted `deliberate-interviewer` as native plugin subagents (`subagent: true`, `mainAgent: false`). Overlay and profile commands need Python 3.11 or newer on your `PATH`.

## Install

### Using Antigravity CLI (recommended)

Install directly from GitHub in one command — this stages the plugin in `~/.gemini/config/plugins/system2`, which is automatically shared with Antigravity App, IDE, and `agy` CLI:

```sh
agy plugin install https://github.com/DeliberateCode/System2/tree/main/distributions/antigravity
```

Verify the installation with:

```sh
agy plugin list
```

### Manual installation (without `agy` CLI)

Clone this repository and copy `distributions/antigravity` into your global Antigravity plugins directory:

```sh
git clone https://github.com/DeliberateCode/System2.git
mkdir -p ~/.gemini/config/plugins
cp -R System2/distributions/antigravity ~/.gemini/config/plugins/system2
```

Antigravity discovers `~/.gemini/config/plugins/system2/` automatically on the next turn. Open the plugin's page in **Plugins > Installed** to inspect its skills and subagents or toggle it on and off.

## Run

Open your project and explicitly invoke `/system2 <your task>` (or ask Antigravity to run the `system2` skill). Ordinary conversations stay outside System2 unless you explicitly invoke `/system2` or request a specialist subagent.

- Installing or running System2 never creates or modifies your repository's `CLAUDE.md` or `AGENTS.md`.
- For an existing System2 project, invoke `/system2` and ask it to read the current `spec/` files and diff, then continue the next unfinished task.
- Directly requesting a specialist subagent (for example `code-reviewer` in `spec-audit` mode, or `test-engineer`) completes only that bounded assignment without starting the full workflow.
- Use `/deliberate-inquiry <request>` to test premises, assumptions, and alternatives with a dedicated `deliberate-interviewer` subagent across rounds (`invoke_subagent` -> idle re-engagement via `send_message` -> cleanup via `manage_subagents`).
- Use `/system2-doctor` for a read-only summary of the current workflow state. `/system2-compose` and `/system2-profile` work with the bundled compiler and do not start an engineering workflow.
- Completion (after Gate 5 approval or bounded completion), cancellation, or explicit user exit ends System2 workflow obligations while preserving `spec/` evidence; waiting at an approval gate (including Gate 5) is not completion. Ending a workflow does not erase instructions already present in chat history; start a fresh conversation for clean context separation.

### Optional shared default

With an existing profile named `design`, run these in Antigravity, not your shell:

```text
/system2-compose --set-default design
/system2-profile --default
/system2-doctor --default
/system2 Review the import queue
```

Review and confirm the shared choice. Profile shows what you chose; doctor predicts a new start here. To skip inheritance once instead, use `/system2 --no-default Review the import queue`. This does not bypass an Antigravity workspace composition. Quoted `"--no-default"` and later options are literal; `--` ends option parsing. The remaining task keeps its quotes and newlines.

After updating, check `/system2-doctor --default`. If inherited guidance changed, repair the sources and review the same name again, or use `/system2-compose --clear-default`. For a stale explicit lock, preview `/system2-compose --from-lock`. See the [worked example and recovery guide](../overlays.md#choose-a-shared-default).

## Runtime boundary

System2 extends Antigravity's base orchestrator via plugin skills (`skills/system2/SKILL.md`, `skills/deliberate-inquiry/SKILL.md`) and delegates each specialist step to a fresh native subagent (`agents/<role>.md`) via `invoke_subagent` and `send_message`. For `/deliberate-inquiry`, `agents/deliberate-interviewer.md` sets `inheritMcp: false` and `tools: [send_message]` (verified on Antigravity `1.6.4` to expose only `send_message` and `manage_task`, with zero file-read, file-write, shell, web, spawn, or MCP tools). If a reload or server restart drops an active interviewer `conversationId`, the skill discloses that limitation rather than inventing continuity. Read-only pipeline roles such as `code-reviewer` omit `edit_file` and `write_file` in their tool lists; doc/spec-only roles omit `run_command`. Inherited auxiliary assignments carry the verified contract as text to a compatible read-only subagent (`research`). The parent handles gates, user communication, and evidence collection. Separate subagents are not separate permission sandboxes: Antigravity's sandbox, approval policy, and tool permissions remain authoritative, and System2 bundles opt-in monitoring hooks without modifying Antigravity configuration. For [monitoring](../monitoring.md), check `/hooks` and use `/system2 --monitor pi <task>`.

## Update

With the CLI:

```sh
agy plugin uninstall system2
agy plugin install https://github.com/DeliberateCode/System2/tree/main/distributions/antigravity
```

Or if installed manually from a clone:

```sh
git -C System2 pull --ff-only
rm -rf ~/.gemini/config/plugins/system2
cp -R System2/distributions/antigravity ~/.gemini/config/plugins/system2
```

## Remove

```sh
agy plugin uninstall system2
```

Or remove `~/.gemini/config/plugins/system2` (or disable/uninstall `system2` on its plugin page in Antigravity **Plugins > Installed**). Existing project specs under `spec/` remain project files and are not deleted automatically.
