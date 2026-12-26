"""Verify workflow guidance and apply explicitly reviewed lifecycle changes."""

import base64
import hashlib
import json
import os
import re
import secrets
import stat
from contextlib import ExitStack
from copy import copy
from pathlib import Path
from typing import Optional

from . import ir
from .backends import _degradation, _generated, _guidance, antigravity, claude_code, codex, pi
from .backends.base import (
    Backend, _resolved_paths_overlap, build_artifact_ownership, validate_artifact_ownership,
    validate_project_target,
)
from .ir import build, manifest, profiles


_PROJECT_FILES = {
    "claude-code": ("spec/overlay-manifest.lock", ".system2/claude-code/orchestrator.md"),
    "codex": (".system2/codex/system2.codex.lock.json", ".system2/codex/skills/system2/SKILL.md"),
    "pi": (".system2/pi/system2.pi.lock.json", ".system2/pi/.pi/prompts/system2.md"),
    "antigravity": (".system2/antigravity/system2.antigravity.lock.json", ".system2/antigravity/skills/system2/SKILL.md"),
}
_RENDERERS = {"claude-code": claude_code, "codex": codex, "pi": pi, "antigravity": antigravity}
_READ_ERRORS = (profiles.ProfileError, OSError, ValueError, KeyError, TypeError, AttributeError,
                RuntimeError, OverflowError)
_REPAIR = "Repair and review with --set-default, switch or clear; use --no-default only for a new run."


def _json(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def _digest(value) -> str:
    return hashlib.sha256(_json([profiles.SCHEMA_VERSION, value])).hexdigest()


def _marker(scope):
    suffix = "" if scope == "project" else f".{scope}"
    return (f".system2/no-default{suffix}.json",
            _json({"schema_version": profiles.SCHEMA_VERSION, "scope": scope}) + b"\n")


def _project_file(project, relative):
    """Only a missing component, not a redirected or unreadable one, proves absence."""
    path = validate_project_target(project, relative)
    parent = Path(project)
    try:
        for part in relative.split("/")[:-1]:
            parent /= part
            if not stat.S_ISDIR(os.lstat(parent).st_mode):
                raise ValueError(f"Unsafe project directory: {parent}")
        os.lstat(path)
    except FileNotFoundError:
        return None
    return manifest._read_regular(Path(project), relative)


def _project_state(project, target):
    lock, _ = _PROJECT_FILES[target]
    found = _project_file(project, lock)
    if found is not None:
        return found, {}
    return None, _markers(project, target)


def _markers(project, target):
    scopes = {}
    for scope in ("project", target):
        path, expected = _marker(scope)
        marker = _project_file(project, path)
        if marker is not None:
            if marker[0] != expected:
                raise ValueError(f"Invalid suppression at {path}; repair that scope.")
            scopes[scope] = marker[1]
    return scopes


def _snapshot(base, paths, project, report=None, *, recovered=None, allow_newer_schema=False):
    if recovered or allow_newer_schema:
        result, content = ir._compose_snapshot(base, paths, project, recovered=recovered,
                                               allow_newer_schema=allow_newer_schema)
    else:
        result, content = ir.compose_snapshot(base, paths, project_path=project)
    if result.graph is None or result.errors:
        if report is not None:
            report.update(result.report)
        message = "; ".join(result.errors) or "Incomplete installed composition"
        if result.report.get("exit_code") == 3:
            raise profiles.ProfileError(message, 3)
        raise ValueError(message)
    graph = result.graph
    if (sorted(graph.delegation_contract.preferred_order) != sorted(role.name for role in graph.roles)
            or [gate.number for gate in graph.gate_graph.gates] != list(range(6))):
        raise ValueError(f"Incomplete installed workflow or delegation map: {base}")
    roots = result.report["resolved_sources"]
    if report is not None:
        report.update(result.report)
        report["overlays"] = [{**entry, "path": roots[path], "stored_path": path}
                              for path, entry in zip(paths, result.report["overlays"])]
    return result, content, roots


def _recheck(content, roots):
    for source, resolved in roots.items():
        if str(Path(source).resolve(strict=True)) != resolved:
            raise ValueError(f"Source changed during verification: {source}")
    for (source, relative), expected in content.items():
        if manifest._read_regular(Path(roots[source]), relative)[0] != expected:
            raise ValueError(f"Input changed during verification: {source}/{relative}")


def _for_snapshot(backend, result, content):
    """Keep doctor and uninstall dry-run on the validated inputs without rebinding the caller."""
    def replay(base, sources, project, *, dry_run, **options):
        if not dry_run or tuple(sources) != result.graph.overlay_sources:
            raise _changed()
        return result

    reader = copy(backend)
    reader._compose_fn = replay
    if backend.name != "claude-code":
        reader._captured_content = content
    return reader


def _verify_claude(project, lock, graph, content):
    """Check the actual cache tree and agent mapping, not names supplied by the lock."""
    prepared = claude_code._prepare_emit(graph, project, dry_run=True, content=content, previous_lock=lock)
    expected = prepared["lock"]
    if "removal" not in lock:
        expected.pop("removal", None)  # Historical locks predate the optional proof.
    names = [agent["name"] for agent in prepared["auxiliary_agents"]]
    claude_code._check_auxiliary_inventory(lock, names)
    if names:
        lock["contributions_applied"]["auxiliary_agents"] = names
    workflow = _PROJECT_FILES["claude-code"][1]
    artifacts = {workflow: prepared["composed_orchestrator"].encode("utf-8")}
    for item, entry in zip(graph.overlay_inputs, expected["overlays"]):
        files = claude_code._collect_content_files(item.manifest, prepared["valid_anchors_by_agent"])
        cache = entry["local_path"].rstrip("/")
        for relative in files:
            artifacts[f"{cache}/{relative}"] = content[item.source_path, relative]
        for relative, names in claude_code._cache_members(cache, files).items():
            folder = Path(validate_project_target(project, relative))
            manifest._checked_stat(folder, directory=True)
            if set(os.listdir(folder)) != names:
                raise ValueError(f"Unverified Claude cache inventory: {folder}")
        for aux in item.manifest["contributions"].get("auxiliary_agents", []):
            relative = f".claude/agents/{aux['name']}.md"
            text = content[item.source_path, aux["agent_file"]].decode("utf-8")
            scoped = claude_code._scope_auxiliary_agent_markdown(text.replace("\r\n", "\n").replace("\r", "\n"))
            artifacts[relative] = scoped.encode("utf-8")
    # Legacy lock warnings can list peers in set iteration order.
    for warning in lock["warnings"]:
        if not isinstance(warning["overlays"], list):
            raise ValueError("Malformed Claude lock warnings")
        warning["overlays"] = sorted(warning["overlays"])
    if _json(expected) != _json(lock):
        raise ValueError("Claude lock no longer matches the verified sources and recorded timestamp")
    return artifacts


def _workspace_removal(project, backend, installed, lock, owned, role_pattern):
    """A final workspace removal needs the deployed inventory, not fresh sources."""
    lock_path, workflow = _PROJECT_FILES[backend.name]
    inventory = {}
    for path, digest in owned.items():
        actual = _project_file(project, path)
        if not actual or hashlib.sha256(actual[0]).hexdigest() != digest:
            raise ValueError(f"Missing or changed project artifact: {path}")
        inventory[path] = actual

    # The fixed workflow and roles precede any auxiliary skills listed in the workflow.
    expected = dict(backend._artifacts(installed))
    expected[workflow] = expected[workflow].partition("## Gate graph")[0]
    lead = inventory[workflow][0].decode("utf-8")
    for path, name in re.findall(r"^- `(" + role_pattern + r")`:", lead, re.MULTILINE):
        if path in expected:
            raise ValueError(f"Ambiguous auxiliary role: {path}")
        role = _RENDERERS[backend.name]._build_role_skill(installed, name, "")
        expected[path] = role.partition("## Role contract")[0]
    if (list(owned) != list(expected) or lock["ownership"]["artifacts"][-1] != {"path": lock_path}
            or any(not inventory[path][0].startswith(text.encode()) for path, text in expected.items())):
        raise ValueError(f"Unverified workspace inventory: {lock_path}")
    return inventory


def _expected_lock_path(project, target):
    relative = _PROJECT_FILES[target][0]
    if target == "claude-code":
        return os.path.join(project, *relative.split("/"))
    return os.path.join(project, relative)


def _verify_project(base, project, backend, data, *, removing=None):
    target = backend.name
    lock_path, workflow = _PROJECT_FILES[target]
    if (backend.lock_path(project) != _expected_lock_path(project, target)
            or not os.path.samefile(backend._base_path, base)):
        raise ValueError(f"Expected the installed {target} verifier and {lock_path}")
    lock = manifest._json_object(data, lock_path)
    installed = _snapshot(base, [], project)[0].graph
    entries = lock.get("overlays")
    if not isinstance(entries, list) or not entries:
        raise ValueError(f"Missing overlay inventory: {lock_path}")
    if target == "claude-code":
        claude_code._validate_lock_deletion_targets(project, lock)
        claude_code._check_claude_lock(lock, installed.system2_version)
    else:
        _generated._overlay_records(lock)
        details = backend._lock_details(installed)
        owned = dict(validate_artifact_ownership(lock, lock_path))
        prefix = f".system2/{target}/" + (".pi/" if target == "pi" else "")
        if target == "antigravity":
            role_pattern = re.escape(prefix) + r"agents/([a-z0-9]+(?:-[a-z0-9]+)*)\.md"
        else:
            role_pattern = re.escape(prefix) + r"skills/system2-role-([a-z0-9]+(?:-[a-z0-9]+)*)/SKILL\.md"
        if (set(lock) != set(details) | {"ownership", "overlay_sources", "overlays"}
                or any(set(entry) != {"name", "version", "source_path"} for entry in entries)
                or _json(details) != _json({k: lock[k] for k in details})
                or type(lock["ownership"]["schema_version"]) is not int or workflow not in owned
                or any(path != workflow and not re.fullmatch(role_pattern, path) for path in owned)):
            raise ValueError(f"Invalid or stale {target} workspace lock")
    sources = [entry["source_path"] for entry in entries]
    if (len({entry["name"] for entry in entries}) != len(entries)
            or not all(isinstance(path, str) and os.path.isabs(path) and os.path.normpath(path) == path
                       for path in sources)
            or not all(manifest._SEMVER_RE.fullmatch(entry["version"]) for entry in entries)):
        raise ValueError(f"Invalid overlay selectors in {lock_path}")
    recovered = {}
    if removing is not None:
        removed = next((entry for entry in entries if entry["name"] == removing), None)
        if removed is None:
            raise ValueError(f"Overlay {removing!r} is not installed")
        if target == "claude-code":
            # Reproduce the original lock and orchestrator using only the removed
            # overlay's verified cache. Retained sources must still match.
            if removed["source_path"] == base:
                raise ValueError("Cannot substitute cache files for installed inputs")
            _, files, _, deployment = claude_code._verified_cache(
                project, base, removed, final_lock=lock if len(entries) == 1 else None, installed=installed,
            )
            if deployment is not None:
                return _verified_inventory(project, deployment)
            recovered[removed["source_path"]] = {
                path: data for path, data in files.items() if path != "system2.overlay.json"
            }
        elif len(entries) == 1:
            source = os.path.realpath(removed["source_path"])
            if _resolved_paths_overlap(project, source):
                raise ValueError("Project overlaps the removed overlay source")
            return _workspace_removal(project, backend, installed, lock, owned, role_pattern)
        # Partial workspace output hashes cover the combined render, not individual sources.
    # Only explicit Claude replay binds the raw manifest hashes in _verify_claude.
    result, content, roots = _snapshot(
        base, sources, project, recovered=recovered,
        allow_newer_schema=target == "claude-code" and removing is None,
    )
    graph = result.graph
    if target == "claude-code":
        artifacts = _verify_claude(project, lock, graph, content)
        status = "current"
    else:
        backend = _for_snapshot(backend, result, content)
        planned = backend._artifacts(graph)
        ownership = build_artifact_ownership(planned, lock_path)
        if _json(lock) != _json({**details, "ownership": ownership, "overlay_sources": sources,
                                 "overlays": _generated._graph_overlays(graph)}):
            raise ValueError(f"Workspace inventory does not reproduce {lock_path}")
        artifacts = {path: text.encode("utf-8") for path, text in planned}
        status = "ok"
    for path in artifacts:
        manifest._checked_stat(Path(validate_project_target(project, path)))
    if removing is None:
        check = backend.doctor(project)
        if (check.exit_code != 0 or check.status != status or not check.composed
                or not check.validator_available or check.system2_version["installed"] != graph.system2_version):
            raise ValueError(f"Cannot verify {lock_path}: {check.status}")
    _recheck({(source, path): data for (source, path), data in content.items()
              if path not in recovered.get(source, ())}, roots)
    return _verified_inventory(project, artifacts)


def _verified_inventory(project, artifacts):
    inventory = {}
    for path, expected in artifacts.items():
        actual = manifest._read_regular(Path(project), path)
        if actual[0] != expected:
            raise ValueError(f"Changed project artifact: {path}")
        inventory[path] = actual
    return inventory


def _dispatch(base, base_graph, content, target):
    """Project expected dispatch bytes from this distribution, never a peer installation."""
    if target == "claude-code":
        return {path: data for (root, path), data in content.items()
                if root == base and (path.startswith("agents/") or path == "skills/run/SKILL.md")}
    files = {}
    for relative, text in _RENDERERS[target]._planned_files(base_graph, workspace=False):
        path = relative.replace(os.sep, "/")
        if path.startswith(".pi/"):
            path = path[len(".pi/"):]
        if (path == "prompts/system2.md" or path.startswith("skills/system2/")
                or path.startswith("skills/system2-role-")
                or (target == "antigravity" and path.startswith("agents/") and path.endswith(".md"))):
            files[path] = text.encode("utf-8")
    if target == "pi":
        files["compiler/auxiliary/SKILL.md"] = _guidance.PI_AUXILIARY_READER.encode("utf-8")
    return files


def _profile_paths(name):
    store, revision = profiles._read_store()
    entry = store["profiles"].get(name)
    if not entry or not entry["overlays"]:
        raise profiles.ProfileError(f"Missing or empty profile {name!r} in profiles.json")
    paths = profiles.dedup_paths([item["path"] for item in entry["overlays"]])
    if any(not os.path.isabs(path) or os.path.normpath(path) != path
           or (os.name == "posix" and path.startswith("//")) for path in paths):
        raise profiles.ProfileError(f"Ambiguous source path in profile {name!r}; restore normalized absolute paths.")
    return paths, revision


def _verify_material(base, name, target, *, project=None, review=False, report=None):
    """Recompute the binding. Only a review computes a publishable, multi-target record."""
    if target not in _RENDERERS or not profiles._PROFILE_NAME_RE.fullmatch(name):
        raise ValueError("Invalid target or profile name")
    paths, revision = _profile_paths(name)
    if report is None:
        report = {}
    result, content, roots = _snapshot(base, paths, project, report)
    graph = result.graph
    targets = tuple(_RENDERERS) if review else (target,)
    base_graph = None
    if review or target != "claude-code":
        base_result, base_files, _ = _snapshot(base, [], project)
        base_graph = base_result.graph
        if any(content[key] != data for key, data in base_files.items()):
            raise ValueError("Installed base changed during verification")
    digests = {}
    descriptors = {}
    report["effects"] = {}
    warnings = list(graph.warnings.injection)
    for channel in targets:
        renderer = _RENDERERS[channel]
        directory = Path(renderer.__file__).absolute().parent
        path = Path(renderer._DESCRIPTOR_PATH).relative_to(directory).as_posix()
        data, _ = manifest._read_regular(directory, path)
        descriptor = manifest._json_object(data, path)
        if descriptor.get("backend") != channel or descriptor.get("version") != "1.0.0":
            raise ValueError(f"Unsupported {channel} capability descriptor: {path}")
        descriptors[directory, path] = data
        capabilities = renderer._build_degradation_report(graph)
        scoped = capabilities["capabilities"]
        if (capabilities["backend"] != channel
                or set(scoped) != _degradation.ir_capability_union(graph.capabilities.by_agent)):
            raise ValueError(f"Incomplete {channel} capabilities: {path}")
        for cap, entry in scoped.items():
            status, mechanism = entry["status"], entry["mechanism"]
            if (status not in _degradation._FLAG_RULE or (status == "native") != (channel == "claude-code")
                    or not isinstance(mechanism, str) or not mechanism.strip()):
                raise ValueError(f"Invalid {channel} capabilities for {cap}: {path}")
            actual = descriptor["capabilities"][cap]
            if (status, mechanism) != (actual["status"], actual["mechanism"]):
                raise profiles.ProfileError(f"Installed {channel} capabilities changed: {path}; retry review.", 2)
        guidance = _guidance.render_inherited(graph, content, channel)
        if set(guidance["roles"]) != set(guidance["bodies"]) or not all(guidance["bodies"].values()):
            raise ValueError(f"Incomplete {channel} role delivery")
        for label, text in [("lead", guidance["lead"]), *guidance["bodies"].items()]:
            for finding in manifest.scan_for_injection(text, f"guidance/{label}"):
                if finding not in warnings:
                    warnings.append(finding)
        dispatch = _dispatch(base, base_graph, content, channel)
        hashes = {path: hashlib.sha256(data).hexdigest() for path, data in dispatch.items()}
        digests[channel] = _digest([channel, capabilities, guidance, hashes])
        report["effects"][channel] = {key: guidance[key] for key in ("applied", "deferred")}
        if channel == target:
            delivery, installed = guidance, dispatch
    report["injection_warnings"] = warnings
    # The installation can move. Overlay roots and order, unlike the installed base path, matter.
    files = sorted(("" if root == base else root, path, hashlib.sha256(data).hexdigest())
                   for (root, path), data in content.items())
    record = {
        "schema_version": profiles.SCHEMA_VERSION, "profile": name, "release": graph.system2_version,
        "common_sha256": _digest([name, report["overlays"], graph.to_dict(), files, warnings]),
        "targets": digests, "warning_ack_sha256": _digest(warnings) if warnings else None,
    }
    if target != "claude-code":
        root = Path(roots[base])
        if root.name != "base" or root.parent.name != "compiler":
            raise ValueError(f"Expected installed {target} compiler/base, got {base}")
        for path, expected in installed.items():
            if manifest._read_regular(root.parent.parent, path)[0] != expected:
                raise ValueError(f"Installed {target} guidance differs: {path}; repair the installation.")
    for (directory, path), data in descriptors.items():
        if manifest._read_regular(directory, path)[0] != data:
            raise ValueError(f"Capability mapping changed during verification: {path}")
    _recheck(content, roots)
    if _profile_paths(name) != (paths, revision):
        raise profiles._conflict()
    return record, delivery


def _match(record, computed, target):
    for key, label in (("release", "installed release"), ("warning_ack_sha256", "injection warnings"),
                       ("common_sha256", "profile sources, effects or base inputs")):
        if record[key] != computed[key]:
            raise ValueError(f"Stale trust for {record['profile']}: changed {label}")
    if record["targets"][target] != computed["targets"][target]:
        raise ValueError(f"Stale {target} capabilities or guidance for {record['profile']}")


def _pin(record, project, target):
    data = {**record, "project": project, "target": target, "targets": {target: record["targets"][target]}}
    return base64.urlsafe_b64encode(_json(data)).rstrip(b"=").decode("ascii")


def _check_pin(pin, project, target):
    raw = base64.b64decode(pin + "=" * (-len(pin) % 4), altchars=b"-_", validate=True)
    data = manifest._json_object(raw, "workflow pin")
    if (data.pop("project") != project or data.pop("target") != target
            or data["schema_version"] != profiles.SCHEMA_VERSION
            or set(data) != {"schema_version", "profile", "release", "common_sha256", "targets", "warning_ack_sha256"}
            or _pin(data, project, target) != pin):
        raise ValueError("Invalid or mismatched workflow pin")
    return data


def _decide(base, project, backend, bypass, pin=None, role=None):
    target = backend.name
    scopes = []
    empty = {"lead": "", "roles": {}, "deferred": [], "pin": None}
    project_repair = "Inspect and repair the project lock or suppression; preview refresh or removal."
    resume = "Restore the original session and inputs or start anew, retaining valid approvals."
    next_step = resume if pin is not None or role is not None else project_repair
    try:
        if (pin is not None and bypass) or (role is not None and pin is None):
            raise ValueError("A role requires its original pin; bypass cannot be combined with reuse")
        root = str(Path(project).resolve(strict=True))
        identity = manifest._identity(os.stat(root))
        binding = [root, *identity]
        lock, markers = state = _project_state(root, target)
        scopes = list(markers)
        if pin is not None and (lock or scopes):
            raise ValueError("Project state changed since inherited selection")
        if lock:
            verified = _verify_project(base, root, backend, lock[0])
            lead = verified[_PROJECT_FILES[target][1]][0].decode("utf-8")
            result = {**empty, "source": "project", "lead": lead,
                      "reason": f"Verified {target} composition overrides inheritance."}
        elif scopes or bypass:
            reason = ("Inheritance suppressed by " + ", ".join(scopes) if scopes
                      else "Inheritance bypassed for this run (--no-default).")
            result = {**empty, "source": "base", "reason": reason}
        else:
            if pin is None:
                next_step = _REPAIR
                record = profiles.read_default()
            else:
                record = _check_pin(pin, binding, target)
            if record is None:
                result = {**empty, "source": "base", "reason": ""}
            else:
                name = record["profile"]
                computed, guidance = _verify_material(base, name, target, project=root)
                _match(record, computed, target)
                token = _pin(computed, binding, target)
                if pin is not None and token != pin:
                    raise ValueError("Workflow binding changed")
                if role is not None:
                    if role not in guidance["roles"]:
                        raise ValueError(f"No verified additions for role {role!r}")
                    result = {"pin": token, "name": role, "kind": guidance["roles"][role]["kind"],
                              "text": guidance["bodies"][role]}
                else:
                    result = {"source": "inherited", "reason": f"Verified inherited profile {name}.",
                              "pin": token, "lead": guidance["lead"], "roles": guidance["roles"],
                              "deferred": guidance["deferred"]}
            if pin is None and profiles.read_default() != record:
                raise profiles._conflict()
        next_step = resume if pin is not None else project_repair
        if (not os.path.samestat(os.stat(project), os.stat(root))
                or manifest._identity(os.stat(root)) != identity or _project_state(root, target) != state):
            raise ValueError("Project state changed during verification")
        if role is None:
            result["scopes"] = scopes
        return result, ""
    except _READ_ERRORS as exc:
        return {**empty, "source": "blocked", "scopes": scopes,
                "reason": f"Cannot verify {target} workflow: {exc}"}, next_step


def resolve(base: str, project: str, backend: Backend, *, bypass: bool = False,
            pin: Optional[str] = None, role: Optional[str] = None) -> dict:
    result, recovery = _decide(base, project, backend, bypass, pin, role)
    if recovery:
        result["reason"] += ". " + recovery
    return result


def _overlay_facts(name):
    """Preserve readable metadata when the installed verifier or another source failed."""
    try:
        paths, _ = _profile_paths(name)
    except _READ_ERRORS:
        return []
    facts = []
    for path in paths:
        item = {"path": path, "name": None, "version": None}
        try:
            root = Path(path).resolve(strict=True)
            data, _ = manifest._read_regular(root, "system2.overlay.json")
            obj = manifest._json_object(data, path)
            if manifest._KEBAB_RE.fullmatch(obj["name"]) and manifest._SEMVER_RE.fullmatch(obj["version"]):
                item.update(path=str(root), name=obj["name"], version=obj["version"])
        except _READ_ERRORS:
            pass  # Do not substitute cached names or versions.
        facts.append(item)
    return facts


def inspect_default(base: str, target: str) -> dict:
    facts = {"state": "unreadable", "name": None, "overlays": [], "validity": "unverified",
             "reason": "", "next": "Restore the preference and check access before retrying."}
    report = {}
    try:
        record = profiles.read_default()
        if record is None:
            facts.update(state="absent", validity="absent", reason="No configured default.", next="")
            return {"configured": facts}
        facts.update(state="configured", name=record["profile"], next=_REPAIR)
        computed, _ = _verify_material(base, record["profile"], target, report=report)
        facts["validity"] = "stale"
        _match(record, computed, target)
        if profiles.read_default() != record:
            raise profiles._conflict()
        facts.update(validity="valid", reason=f"Verified for {target}.", next="")
    except _READ_ERRORS as exc:
        facts["reason"] = str(exc)
        if (isinstance(exc, profiles.ProfileError) and exc.exit_code == 1
                or report.get("validation_errors") or report.get("conflicts", {}).get("structural_conflicts")):
            facts["validity"] = "invalid"
    if report.get("overlays"):
        facts["overlays"] = [{key: item[key] for key in ("path", "name", "version")}
                             for item in report["overlays"]]
    elif facts["name"]:
        facts["overlays"] = _overlay_facts(facts["name"])
    return {"configured": facts}


def predict_default(base: str, project: str, backend: Backend, *, bypass: bool = False) -> dict:
    result, recovery = _decide(base, project, backend, bypass)
    effective = {key: result[key] for key in ("source", "reason", "scopes")}
    if not effective["reason"]:
        effective["reason"] = "No configured default."
    effective.update(target=backend.name, next=recovery)
    return {**inspect_default(base, backend.name), "effective": effective}


def _project_guard(project):
    return profiles._directory_guard(Path(project).resolve(strict=True), exclusive=True)


def _changed():
    return profiles.ProfileError("Reviewed state changed. Inspect it and preview again before approving.", 2)


def _preference_change(base, project, target, name, plan):
    old, revision = profiles._read_default(allow_legacy_targets=True)
    record = store = None
    plan.update(scope="user", current=old and old["profile"], proposed=name)
    report = plan["report"]
    if name is not None:
        store = _profile_paths(name)[1]
        record, _ = _verify_material(base, name, target, project=project, review=True, report=report)
        profiles._validate_default(record)
        report["action"] = "set" if not old else "renew" if old["profile"] == name else "switch"
        report["release"] = record["release"]
        plan["effects"] = (
            f"New eligible workflows on all supported harnesses inherit verified profile {name}. "
            "Explicit compositions, opt-outs and one-run bypass still win."
        )
    else:
        plan["effects"] = "New workflows without explicit composition use base. Profiles and opt-outs remain."
    if record != old:
        plan["writes" if record else "removals"].append(str(profiles._DEFAULT_PATH))

    def publish():
        if name is not None and _profile_paths(name)[1] != store:
            raise _changed()
        if profiles._read_default(allow_legacy_targets=True) != (old, revision):
            raise _changed()
        profiles.write_default(record, expected=old)

    return [str(profiles._HOME), profiles._home_identity(), revision, store, record], publish


_MISSING_SUPPRESSION = (
    "A default is configured. Final removal requires a harness suppression marker that Windows "
    "cannot safely create. Leave state intact and review removal again on a supported platform."
)


def _change_marker(project, scope, expected):
    """Create without clobbering an intervening marker, or remove one verified revision."""
    if os.name == "nt":
        if expected is None and scope != "project":
            raise profiles.ProfileError(_MISSING_SUPPRESSION, 3)
        raise profiles.ProfileError(
            "Windows cannot safely change suppression markers. "
            "Leave state intact and review the change again on a supported platform.", 3
        )
    path, data = _marker(scope)
    name = Path(path).name
    parent = Path(project) / ".system2"
    if expected is None:
        parent.mkdir(mode=0o700, exist_ok=True)
    before = manifest._checked_stat(parent, directory=True)
    directory = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if not os.path.samestat(before, os.fstat(directory)):
            raise _changed()
        if expected is not None:
            if _project_file(project, path) != (data, expected):
                raise _changed()
            os.unlink(name, dir_fd=directory)
            return None
        temp = f".no-default.{secrets.token_hex(12)}.tmp"
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory)
        created = os.fstat(fd)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
            raw, revision = manifest._read_regular(parent, temp, expected_root=manifest._identity(before))
            if (raw != data or revision[0] != manifest._identity(created)
                    or _project_file(project, path) is not None):
                raise _changed()
            os.link(temp, name, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
        finally:
            if os.path.samestat(created, os.stat(temp, dir_fd=directory, follow_symlinks=False)):
                os.unlink(temp, dir_fd=directory)
        written = _project_file(project, path)
        if not written or written[0] != data or written[1][0] != manifest._identity(created):
            raise _changed()
        return written[1]
    finally:
        os.close(directory)


def _suppression_change(project, target, scope, suppress, plan):
    lock = _project_file(project, _PROJECT_FILES[target][0])
    markers = _markers(project, target)
    try:
        parent = manifest._identity(manifest._checked_stat(Path(project) / ".system2", directory=True))
    except FileNotFoundError:
        parent = None
    active = list(markers)
    proposed = [key for key in active if key != scope]
    if suppress:
        proposed.insert(0, scope)
    plan.update(current=active, proposed=proposed, scope=scope)
    plan["report"].update(project=project, target=target, explicit_lock=lock is not None)
    plan["effects"] = (
        ("Explicit composition still takes precedence. " if lock else "")
        + ("Without a lock, inheritance is suppressed by " + ", ".join(proposed) + "."
           if proposed else "Without a lock, only a verified default can apply. No new trust is granted.")
        + (" The project scope affects all harnesses; local opt-outs remain." if scope == "project"
           else f" Only the {target} opt-out is affected.")
    )
    if active != proposed:
        plan["writes" if suppress else "removals"].append(os.path.join(project, _marker(scope)[0]))

    def publish():
        if _markers(project, target) != markers or _project_file(project, _PROJECT_FILES[target][0]) != lock:
            raise _changed()
        if active != proposed:
            _change_marker(project, scope, markers.get(scope))

    return [parent, markers, lock and lock[1], _marker(scope)[1].decode()], publish


def _verify_claude_removal(base, project, name):
    """Prove ownership from the original cache even if the source text has since changed."""
    lock_path, workflow = _PROJECT_FILES["claude-code"]
    found = _project_file(project, lock_path)
    if found is None:
        raise _changed()
    lock = manifest._json_object(found[0], lock_path)
    targets, _ = claude_code._validate_lock_deletion_targets(project, lock)
    if name not in targets or len(targets) != len(lock["overlays"]):
        raise ValueError("Invalid Claude removal inventory")
    installed = _snapshot(base, [], project)[0].graph
    manifests, sources, content, agents, labels = [], {}, {}, [], []
    removed = [targets[name]]
    for entry in lock["overlays"]:
        overlay = entry["name"]
        if entry["local_path"] != f".system2/overlays/{overlay}/":
            raise ValueError(f"Invalid cache selector for {overlay}")
        obj, files, deployed, artifacts = claude_code._verified_cache(
            project, base, entry, final_lock=lock if len(targets) == 1 else None, installed=installed,
        )
        agents.extend(deployed)
        if overlay == name:
            removed.extend(deployed.values())
        if artifacts is not None:
            _verified_inventory(project, artifacts)
            return lock, agents, removed
        manifests.append(obj)
        source = sources[overlay] = entry["source_path"]
        labels.append((overlay, entry["version"], source))
        content.update({(source, rel): data for rel, data in files.items()})
    claude_code._check_auxiliary_inventory(lock, agents)
    ordered, _ = build._build_ordered_contributions(manifests, sources, installed.anchors, strict=True)
    expected, _ = claude_code._generate_claude_md(
        installed.base_template.text, claude_code._ordered_entries(ordered),
        labels, timestamp=claude_code._claude_timestamp(lock), content=content,
    )
    actual = _project_file(project, workflow)
    if not actual or actual[0] != expected.encode("utf-8"):
        raise ValueError(f"Unverified Claude orchestrator: {workflow}; repair before removal")
    return lock, agents, removed


def _remaining_outputs(base, project, backend, entries, owned, report):
    sources = [entry["source_path"] for entry in entries]
    result, content, roots = _snapshot(base, sources, project, report)
    graph = result.graph
    backend = _for_snapshot(backend, result, content)
    lock_path, workflow = _PROJECT_FILES[backend.name]
    if backend.name == "claude-code":
        # The retained cache and scoped agents were just verified byte for byte.
        prepared = claude_code._prepare_emit(graph, project, dry_run=True, content=content)
        lock = prepared["lock"]
        if lock["overlays"] != entries:
            raise _changed()
        retained = {f".claude/agents/{agent['name']}.md" for agent in prepared["auxiliary_agents"]}
        retained.update(path for path in owned if any(path.startswith(e["local_path"]) for e in entries))
        outputs = {workflow: prepared["composed_orchestrator"], lock_path: json.dumps(lock, indent=2) + "\n"}
        # Only the newly generated timestamp is incidental. Bind the old lock verbatim.
        rendered = {workflow: outputs[workflow].replace(lock["composed_at"], "", 1),
                    lock_path: {**lock, "composed_at": ""}}
    else:
        outputs = dict(backend._outputs(graph))
        rendered = outputs
        retained = set()
    _recheck(content, roots)
    if not (retained | outputs.keys()) <= owned.keys():
        raise ValueError("Uninstall would write outside the verified inventory; review a refresh first.")
    removed = sorted(owned.keys() - retained - outputs.keys())
    hashes = sorted((source, path, hashlib.sha256(data).hexdigest())
                    for (source, path), data in content.items())
    return {**dict.fromkeys(removed), **outputs}, [hashes, rendered], content, roots, backend


def _uninstall_change(base, project, backend, name, plan, stack):
    target = backend.name
    lock_path = _PROJECT_FILES[target][0]
    lock = _project_file(project, lock_path)
    if lock is None:
        raise ValueError(f"No composition at {lock_path}. Inspect the project before retrying.")
    owned = _verify_project(base, project, backend, lock[0], removing=name)
    owned[lock_path] = lock
    entries = manifest._json_object(lock[0], lock_path)["overlays"]
    remaining = [entry for entry in entries if entry["name"] != name]
    report = plan["report"]
    if remaining:
        changes, binding, content, roots, backend = _remaining_outputs(
            base, project, backend, remaining, owned, report
        )
    preview = backend.uninstall(project, name, dry_run=True)
    if preview.errors:
        raise ValueError("; ".join(preview.errors))
    if preview.is_last_overlay != (not remaining) or _project_file(project, lock_path) != lock:
        raise _changed()
    report.update(project=project, target=target, removed=preview.removed,
                  is_last_overlay=preview.is_last_overlay)
    plan.update(scope=target, current=[entry["name"] for entry in entries],
                proposed=[entry["name"] for entry in remaining])
    create_marker = False
    if remaining:
        _recheck(content, roots)
        plan["effects"] = f"Recompose {target} with the remaining overlays. It still overrides inheritance."
    else:
        if stack is not None:
            stack.enter_context(profiles.user_state_guard(exclusive=False))
        preference = profiles._read_default()
        markers = _markers(project, target)
        create_marker = preference[0] is not None and target not in markers
        marker_path, marker_data = _marker(target)
        if create_marker:
            plan["writes"].append(os.path.join(project, marker_path))
        report.update(default=preference[0] and preference[0]["profile"], scopes=list(markers))
        plan["effects"] = f"Return {target} to base."
        if create_marker or target in markers:
            plan["effects"] += f" Keep persistent {target} suppression at {marker_path} until explicitly enabled."
        if "project" in markers:
            plan["effects"] += " Project-wide suppression also remains."
        if create_marker and os.name == "nt":
            plan["effects"] += " " + _MISSING_SUPPRESSION
        changes = dict.fromkeys(owned)
        binding = [str(profiles._HOME), profiles._home_identity(), preference, markers.copy(), marker_data.decode()]
    for path, text in changes.items():
        plan["removals" if text is None else "writes"].append(os.path.join(project, path))
    if target == "claude-code":
        report["prune_if_empty"] = claude_code._cache_dirs(name, changes, last=not remaining)
    for warning in preview.injection_warnings:
        if warning not in report["injection_warnings"]:
            report["injection_warnings"].append(warning)
    revisions = {path: (revision, hashlib.sha256(data).hexdigest())
                 for path, (data, revision) in owned.items()}

    def check_result():
        for other, original in owned.items():
            if other == lock_path:
                continue
            current = _project_file(project, other)
            if other not in changes:
                if current != original:
                    raise _changed()
            elif changes[other] is None:
                if current is not None:
                    raise _changed()
            elif current is None or current[0] != changes[other].encode():
                raise _changed()

    def check(path):
        if _project_file(project, path) != owned[path] or _project_file(project, lock_path) != lock:
            raise _changed()
        if path == lock_path:
            if remaining:
                _recheck(content, roots)
            check_result()
        if not remaining and (_markers(project, target) != markers or profiles._read_default() != preference):
            raise _changed()

    def publish():
        if create_marker:
            markers[target] = _change_marker(project, target, None)
        try:
            _generated._apply_uninstall(project, changes, check)
        except Exception:
            if create_marker and _project_file(project, lock_path) == lock:
                _change_marker(project, target, markers[target])
            raise
        check_result()
        current = _project_file(project, lock_path)
        if remaining:
            if not current or current[0] != changes[lock_path].encode():
                raise _changed()
        elif current is not None or _markers(project, target) != markers or profiles._read_default() != preference:
            raise _changed()
        if target == "claude-code":
            claude_code._remove_cache_dirs(project, report["prune_if_empty"])
        return changes

    return [revisions, binding], publish


_OPERANDS = {
    "set-default": {"name"}, "clear-default": set(), "opt-out-default": set(),
    "enable-default": {"scope"}, "uninstall": {"name"},
}


def _plan(operation):
    return {"operation": operation, "current": None, "proposed": None, "scope": None,
            "effects": "", "writes": [], "removals": [],
            "report": {"injection_warnings": []}, "review_id": None}


def _prepare_change(base, project, backend, operation, operands, plan, stack=None):
    if (not isinstance(operands, dict) or operation not in _OPERANDS
            or set(operands) != _OPERANDS[operation]
            or ("name" in operands and not profiles._PROFILE_NAME_RE.fullmatch(operands["name"]))
            or ("scope" in operands and operands["scope"] not in ("project", "here"))):
        raise ValueError("Invalid reviewed operation or operands")
    target = backend.name
    root = str(Path(project).resolve(strict=True))
    identity = manifest._identity(os.stat(root))
    if (target not in _PROJECT_FILES or not os.path.isdir(root)
            or backend.lock_path(root) != _expected_lock_path(root, target)):
        raise ValueError("Expected a confirmed project and installed consumer target")
    user = operation in ("set-default", "clear-default")
    if not user:
        installed = os.path.realpath(base)
        if _resolved_paths_overlap(installed, root):
            raise ValueError("Project and installed compiler inputs must be separate")
        manifest._checked_stat(root, directory=True)
    if stack is not None:
        stack.enter_context(profiles.user_state_guard(exclusive=True) if user else _project_guard(root))
    if user:
        binding, publish = _preference_change(base, root, target, operands.get("name"), plan)
    elif operation == "uninstall":
        binding, publish = _uninstall_change(base, root, backend, operands["name"], plan, stack)
    else:
        scope = target if operands.get("scope") == "here" else "project"
        binding, publish = _suppression_change(root, target, scope, operation == "opt-out-default", plan)
    if manifest._identity(os.stat(project)) != identity or manifest._identity(os.stat(root)) != identity:
        raise _changed()
    plan["report"]["validation"] = "passed"
    plan["review_id"] = _digest([plan, operands, target, os.path.realpath(base), root, identity, binding])
    return publish


def _change_error(operation, exc, report):
    code = (exc.exit_code if isinstance(exc, profiles.ProfileError)
            else 3 if isinstance(exc, OSError)
            else 2 if report.get("conflicts", {}).get("structural_conflicts") else 1)
    repair = ("Inspect the lock, suppression, owned files and backups. Restore or repair before retrying."
              if operation == "uninstall" else "Inspect the affected state and preview again.")
    return profiles.ProfileError(f"Cannot {operation}: {exc}. {repair}", code)


def review_change(base: str, project: str, backend: Backend, operation: str, operands: dict) -> dict:
    """Preview without acquiring a writer guard or issuing any authority."""
    plan = _plan(operation)
    try:
        _prepare_change(base, project, backend, operation, operands, plan)
    except _READ_ERRORS as exc:
        error = _change_error(operation, exc, plan["report"])
        plan["report"].update(validation="failed", errors=[str(error)], exit_code=error.exit_code)
    return plan


def apply_reviewed(base: str, project: str, backend: Backend, operation: str,
                   operands: dict, consent: dict) -> dict:
    """Rebuild under guard; the caller verifies the provenance of the two replies."""
    if (not isinstance(consent, dict) or not {"review_id", "approval_ref"} <= consent.keys()
            or consent.keys() - {"review_id", "approval_ref", "warning_ack_ref"}
            or any(not isinstance(v, str) or not v.strip() for v in consent.values())
            or not re.fullmatch("[0-9a-f]{64}", consent["review_id"])
            or consent["approval_ref"].strip() == consent["review_id"]):
        raise profiles.ProfileError("Provide the review ID and a distinct explicit approval reference.")
    plan = _plan(operation)
    try:
        with ExitStack() as stack:
            publish = _prepare_change(base, project, backend, operation, operands, plan, stack)
            if plan["review_id"] != consent["review_id"]:
                raise _changed()
            ack = consent.get("warning_ack_ref", "").strip()
            if plan["report"]["injection_warnings"]:
                if not ack or ack in (consent["approval_ref"].strip(), consent["review_id"]):
                    raise profiles.ProfileError("Separate acknowledgment of injection warnings is required.", 4)
            elif ack:
                raise profiles.ProfileError("No injection warnings were presented for acknowledgment.")
            publish()
    except _READ_ERRORS as exc:
        raise _change_error(operation, exc, plan["report"]) from exc
    return {"status": "success", **plan}
