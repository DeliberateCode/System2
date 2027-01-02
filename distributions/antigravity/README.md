# System2 for Antigravity (v1.8.3)

Deliberate, outcome-driven, verification-first engineering workflows for Antigravity.

## What this plugin provides

- **5 opt-in skills** extending Antigravity's base orchestrator without touching repository `AGENTS.md` or `CLAUDE.md`:
  - `/system2 <task>` — Start or resume a System2 gate workflow (Gates 0–5).
  - `/deliberate-inquiry <request>` — Test assumptions and refine an assignment with a host-restricted questioning-only interviewer.
  - `/system2-doctor` — Read-only status summary of `spec/` artifacts, diff, and overlay state.
  - `/system2-compose` — Preview and apply optional project overlays or shared default profiles.
  - `/system2-profile` — Read-only listing and inspection of saved overlay profiles.
- **13 native pipeline specialist subagents** plus **1 dedicated `deliberate-interviewer` subagent** (`subagent: true`, `mainAgent: false`) with least-privilege native tool allowlists (`deliberate-interviewer` restricts tools to `send_message` with `inheritMcp: false`; `code-reviewer` is read-only; spec/doc roles omit shell execution).
- **Bundled compiler & quality CLI** (`compiler/run.py`) for overlays, profiles, and `system2 quality` (requires Python 3.11+).

## Usage

Invoke `/system2 <your task>` explicitly when you want the gated workflow. Ordinary conversations remain outside System2.

For full documentation, see https://github.com/DeliberateCode/System2/blob/main/docs/installation/antigravity.md.
