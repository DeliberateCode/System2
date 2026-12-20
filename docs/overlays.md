# Overlays and profiles

An **overlay** adds guidance to System2. A **profile** saves an ordered list of local overlays in `~/.system2/profiles.json`. You can compose a profile in one project or choose it as your default for new workflows across Claude Code, Codex and Pi sharing that home. Inheritance is off until you choose it. Saving a profile or composing it does not select it. Management commands never start a workflow or change `CLAUDE.md` or `AGENTS.md`.

- [Overlay and profile commands for Claude Code](overlays/claude-code.md)
- [Overlay and profile commands for Codex and Pi](overlays/codex-pi.md)

## Choose a shared default

Suppose you have a trusted local copy of the **design-exploration** overlay. This is just an example: substitute your overlay directory containing `system2.overlay.json`, outside the project and the System2 installation. From a project with no composition or opt-out, run these commands one at a time in Claude Code:

```text
/system2:compose create design ../System2-Design-Exploration/plugin
/system2:compose --set-default design --dry-run
/system2:compose --set-default design
/system2:profile --default
/system2:doctor --default
/system2:run Design an import queue that can resume interrupted uploads
```

1. `create` saves the profile immediately. The dry run previews the shared choice without selecting it. Check the ordered paths, names, versions, validation, conflicts, warnings and what each harness would apply or defer. This preview uses **one installation**; it does not test the other hosts.
2. The next command previews again. Confirm that exact change and separately acknowledge any prompt-injection warnings after reviewing the flagged files. A flag or past approval cannot do this. Preview only, refusal or cancellation writes nothing for that operation. Changed inputs require another preview and consent.
3. Profile reports the **configured** choice and its local validity. Doctor also predicts the **effective** source, reason and scopes for a **new** run here. Neither reports what an existing session loaded. Ordinary doctor's `no_lock` refers only to explicit composition. Add `--no-default` to `doctor --default` to predict a one-run bypass.
4. Expect the new run to inherit `design` without writing a project composition. For this example, the Gate 3 consultation comes before design work. If the lead chooses the optional read-only exploration, the design architect synthesizes its findings. An auxiliary never replaces the primary specialist or an independent review.

## Which guidance wins?

Only a new explicit workflow selects guidance. Chat, direct roles and utilities do not. A management command performs only the requested operation; `.system2/overlays.json` is optional compose input only. On workflow entry the first applicable row wins, without merging:

| Condition | Result |
|---|---|
| This harness has an explicit project lock | Use its verified composition, ignoring other harnesses' locks. |
| Project-wide or current-harness opt-out | Use base System2. Check both scopes. |
| Leading `--no-default` | Use base for this run only. |
| Shared choice in `~/.system2/default-profile.json` | Verify and apply the profile in memory. |
| No choice | Quiet base. No migration or compiler needed for known base. |

If the applicable state is uncertain or invalid, System2 stops instead of trying the next row. Bypass skips inheritance only, never a lock or an invalid opt-out. To start a literal task with `--no-default`, put `--` first. It also ends option parsing after a bypass. Later options are task text. See the [Pi quoting difference](installation/pi.md#optional-shared-default).

## Change or remove a choice

Use the compose command for your harness with **one** operation below. Each previews scope, current and proposed state, next-run effects and file changes before confirmation. Use `--dry-run` for preview only.

- `--set-default NAME` selects another nonempty profile or renews trust in the same one. A failed switch leaves the old choice intact. Switch or clear before editing, deleting, overwriting or recreating the selected profile, even with `--force`.
- `--clear-default` removes only the choice, even if its sources are broken, provided the record can be identified safely. An absent choice needs no change. Profiles, project compositions and opt-outs survive.
- `--opt-out-default` suppresses inheritance across this project, even without a default (`.system2/no-default.json`). It does not override explicit composition.
- `--uninstall NAME` removes an explicit overlay by manifest name and recomposes any remaining ones. Last removal returns this harness to base. If a default is configured (even stale), the review includes persistent protection for this harness (`.system2/no-default.<target>.json`, where target is `claude-code`, `codex` or `pi`), even under a project opt-out. If there is no default, no marker is added. If System2 cannot tell, removal stops. Other harnesses and the shared choice are unchanged.
- `--enable-default project` removes only project-wide suppression; `--enable-default here` removes only this harness's marker. If both apply, remove both separately to resume inheritance. Neither grants trust.

## Recovery and host limits

- **Verification failed:** Use the trusted installed compiler, not project code. Repair the installation or sources. For explicit drift, preview `--from-lock` or safe removal; repair malformed opt-outs at their scope. For inheritance, review `--set-default NAME` again, switch, clear or bypass once. Restore unreadable state before changing it. Recheck after updates or reinstalls: changed release, order, content, capabilities, guidance or warnings can require renewed trust even at the same overlay version.
- **Already running:** Waiting, reloading and resuming keep the original selection. Inherited reuse needs the original resolver result and reverified inputs. If those are lost, restore the original session and inputs or explicitly start a new workflow. Valid work approvals survive; trusting guidance does not authorize work.
- **Write refused or interrupted:** Protected updates (including saved profile changes) need directory locking and writable destinations. If the platform or storage cannot safely lock directories, those writes stop; reads do not require a lock. Inspect competing changes before a fresh review. After interrupted removal inspect the lock, markers, owned files and backups; never delete the lock to bypass a failure or change permissions to force a write.
- **Missing delegate:** Inheritance supplies principles, consultations, advisory sources, required sections and specialist text. It defers native agent configuration, tools, hooks, MCP setup and permissions. A read-only assignment is not a sandbox. If discovery, required restrictions or complete delivery cannot be verified, affected work stops. A preview does not prove live dispatch.
- **Downgrade:** Clear the choice and review project opt-outs first. Older releases cannot enforce these safeguards. No need to delete profiles or explicit compositions.

Use the same System2 release across harnesses and keep overlay sources available for verification. See [Installation and Updating](installation.md).
