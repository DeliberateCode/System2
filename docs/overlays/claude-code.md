# Overlays (optional extensions) — Claude Code

Overlays are System2's opt-in mechanism for extending the base workflow without forking the
plugin. This page covers the overlay and reusable profile commands provided by the
Claude Code integration. See the [Overlays index](../overlays.md) for channel availability, and
[Installation and Updating (Claude Code)](../installation/claude-code.md) for setup.

Overlays are entirely optional: without overlays, `/system2:run` uses the base System2 workflow. Configuring or activating overlays does not create or modify `CLAUDE.md` or `AGENTS.md` and does not start an engineering workflow.

## Inherit or compose?

See [Choose a shared default](../overlays.md#choose-a-shared-default) for a complete example. `/system2:compose --set-default backend-stack` reviews an existing profile for future eligible workflows on all three harnesses. `/system2:compose --profile backend-stack` instead writes a composition for this project on Claude Code. That composition takes precedence.

Inheritance passes full additions (including non-inline text) to native System2 specialists. It does not register auxiliary agents. A selected auxiliary needs a compatible native delegate; a matching name is not enough. If native discovery is required, separately review explicit composition and start a fresh session.

## Composing overlays

System2 includes an opt-in overlay mechanism for extending the base workflow without forking the plugin. Overlays are local directories with a `system2.overlay.json` manifest and referenced content files.

Preview an overlay composition without writing files:

```
/system2:compose --dry-run /path/to/my-overlay
```

Apply an overlay after preview and approval:

```
/system2:compose /path/to/my-overlay
```

As an alternative to passing paths, a project may provide `.system2/overlays.json`
with an `"overlays"` array of path strings. This is an optional input list; the generated
composition lock remains `spec/overlay-manifest.lock`.

`/system2:compose` validates manifests, detects structural conflicts, reports warnings, then writes project-local composed artifacts into passive System2-owned storage (never `CLAUDE.md` or `AGENTS.md`):

- `.system2/claude-code/orchestrator.md` with base System2 instructions plus overlay-contributed sections (loaded by `/system2:run` when `spec/overlay-manifest.lock` is present and current)
- `.system2/overlays/<overlay-name>/` with local copies of overlay content
- `.claude/agents/<auxiliary-agent>.md` for overlay-contributed auxiliary agents (scoped to active System2 workflows or explicit requests)
- `spec/overlay-manifest.lock` with versions, hashes, and applied contributions

The lock file records the overlay source paths used during composition. On subsequent updates, `--from-lock` reads those paths so you don't need to retype them:

```
/system2:compose --from-lock
```

For a newer manifest schema, `/system2:compose --allow-newer-schema /path/to/my-overlay` requests degraded composition. System2 warns and skips unknown contribution types. `/system2:run` can reuse the verified project composition without that flag. Other validation and drift checks still apply, and shared defaults still require supported schemas.

To remove an overlay, use `--uninstall` with the overlay's name (not its path):

```
/system2:compose --uninstall my-overlay
```

Review and confirm the removal preview. If other overlays remain, System2 checks their sources against the lock before recomposing the project and removing the named overlay's cached content and auxiliary agents.

You can remove the **last overlay** even if its source moved or its manifest changed, provided System2 can verify the deployed workflow, cache and auxiliary agents. New single-overlay locks include a workflow hash in the optional `removal` proof.

Older locks without this proof don't record enough information to verify the whole workflow. If the manifest is missing or has changed, restore the exact original `system2.overlay.json` at the source path recorded in the lock and preview again.

If ownership is ambiguous or System2 detects edits to deployed files, removal stops without deleting them. Back up edits, restore the originals as needed and preview again. Never delete the lock to force removal.

On success, System2 removes the verified files, then `spec/overlay-manifest.lock`, returning `/system2:run` to the base workflow. If a default is configured, System2 keeps a Claude opt-out here. To remove just that protection later, use `/system2:compose --enable-default here`. See [overlapping scopes and recovery](../overlays.md#change-or-remove-a-choice).

Overlay composition is explicit and never starts a workflow on its own. Invoke `/system2:run <task>` when you want to run System2.

## Overlay profiles

A profile is a named, ordered list of overlays. Once you have settled on a useful combination of overlays, you can save it as a profile and activate it by name in any project instead of retyping overlay paths. Profiles are stored at `~/.system2/profiles.json` (user-level, shared across every project on your machine) and are independent of per-project state: the optional `.system2/overlays.json` input list, `spec/overlay-manifest.lock`, and `.system2/overlays/` cache.

The `/system2:compose` namespace creates, activates, and changes profiles. Activate a profile to compose its overlay set in the current project (a dry-run preview is shown before any files are written):

```
/system2:compose --profile backend-stack
```

Capture the project's current composed overlay set as a profile, with no paths typed:

```
/system2:compose --save-profile backend-stack
```

Define a profile explicitly from overlay paths:

```
/system2:compose create backend-stack /path/to/overlay-a /path/to/overlay-b
```

If the profile is your default, switch or use `/system2:compose --clear-default` before editing or deleting it. Adjust a profile by adding paths or removing overlays by name (flags are repeatable):

```
/system2:compose edit backend-stack --add /path/to/overlay-c --remove overlay-a
```

Remove a profile:

```
/system2:compose delete backend-stack
```

The `/system2:profile` namespace is strictly read-only. List every saved profile, or inspect one to see its ordered overlay set with resolved names and stale annotations:

```
/system2:profile list
/system2:profile list --profile backend-stack
```

Activation never composes a partial set. If a profile references an overlay path that is missing or no longer valid, activation fails cleanly, names the offending path, and writes nothing.
