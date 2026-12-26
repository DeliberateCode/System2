"""Load, validate, and merge repository quality policies with adapter discovery."""
from __future__ import annotations

import hashlib
import json
import os
from typing import Any, Dict, List, Optional, Sequence

from .adapters import discover_workspace_checks
from .models import (
    ENFORCEMENTS,
    POLICY_SCHEMA_VERSION,
    TIERS,
    CheckDefinition,
    QualityPolicy,
    ToolIdentity,
    Waiver,
)
from .structural import default_ast_grep_check, structural_rules_applicable

DEFAULT_POLICY_RELPATH = os.path.join(".system2", "quality.json")


class PolicyValidationError(ValueError):
    """Raised when a repository quality policy file is invalid."""


def _validate_str_list(value: Any, field: str) -> List[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise PolicyValidationError(f"{field} must be a list of non-empty strings")
    return list(value)


def _parse_check_definition(raw: Any, index: int) -> CheckDefinition:
    if not isinstance(raw, dict):
        raise PolicyValidationError(f"checks[{index}] must be an object")
    for req in ("id", "purpose", "language", "command"):
        if req not in raw:
            raise PolicyValidationError(f"checks[{index}] missing required field {req!r}")
    cid = raw["id"]
    purpose = raw["purpose"]
    language = raw["language"]
    if not isinstance(cid, str) or not cid.strip():
        raise PolicyValidationError(f"checks[{index}].id must be a non-empty string")
    if not isinstance(purpose, str) or not purpose.strip():
        raise PolicyValidationError(f"checks[{index}].purpose must be a non-empty string")
    if not isinstance(language, str) or not language.strip():
        raise PolicyValidationError(f"checks[{index}].language must be a non-empty string")
    command = _validate_str_list(raw["command"], f"checks[{index}].command")
    if not command:
        raise PolicyValidationError(f"checks[{index}].command must not be empty")

    fix_cmd_raw = raw.get("fix_command")
    fix_command = None
    if fix_cmd_raw is not None:
        fix_command = _validate_str_list(fix_cmd_raw, f"checks[{index}].fix_command")

    enforcement = raw.get("enforcement", "required")
    if enforcement not in ENFORCEMENTS:
        raise PolicyValidationError(
            f"checks[{index}].enforcement must be one of {ENFORCEMENTS}, got {enforcement!r}"
        )
    tier = raw.get("tier", "fast")
    if tier not in TIERS:
        raise PolicyValidationError(
            f"checks[{index}].tier must be one of {TIERS}, got {tier!r}"
        )

    timeout = raw.get("timeout_seconds", 120)
    if not isinstance(timeout, int) or timeout < 1:
        raise PolicyValidationError(f"checks[{index}].timeout_seconds must be a positive integer")

    tool_raw = raw.get("tool") or {}
    if not isinstance(tool_raw, dict):
        raise PolicyValidationError(f"checks[{index}].tool must be an object")
    tool_name = str(tool_raw.get("name") or command[0])
    version_cmd = tool_raw.get("version_command")
    if version_cmd is not None:
        version_cmd = _validate_str_list(version_cmd, f"checks[{index}].tool.version_command")

    config_files = raw.get("config_files") or []
    if config_files:
        config_files = _validate_str_list(config_files, f"checks[{index}].config_files")

    env_raw = raw.get("env") or {}
    if not isinstance(env_raw, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in env_raw.items()
    ):
        raise PolicyValidationError(f"checks[{index}].env must be a string-to-string object")

    return CheckDefinition(
        id=cid.strip(),
        purpose=purpose.strip(),
        language=language.strip(),
        package_scope=str(raw.get("package_scope") or "."),
        command=command,
        fix_command=fix_command,
        working_dir=str(raw.get("working_dir") or "."),
        config_files=config_files,
        tool=ToolIdentity(name=tool_name, version_command=version_cmd),
        enforcement=enforcement,
        tier=tier,
        profile=raw.get("profile"),
        enabled=bool(raw.get("enabled", True)),
        timeout_seconds=timeout,
        parser=str(raw.get("parser") or "auto"),
        report_path=raw.get("report_path"),
        write_conflict_group=raw.get("write_conflict_group"),
        source="configured",
        env=dict(env_raw),
        metadata=dict(raw.get("metadata") or {}),
    )


def _parse_waivers(raw_list: Any) -> List[Waiver]:
    if raw_list is None:
        return []
    if not isinstance(raw_list, list):
        raise PolicyValidationError("waivers must be a list")
    waivers: List[Waiver] = []
    for idx, item in enumerate(raw_list):
        if not isinstance(item, dict):
            raise PolicyValidationError(f"waivers[{idx}] must be an object")
        for req in ("id", "check_id", "reason"):
            if not isinstance(item.get(req), str) or not item[req].strip():
                raise PolicyValidationError(f"waivers[{idx}].{req} must be a non-empty string")
        waivers.append(
            Waiver(
                id=item["id"].strip(),
                check_id=item["check_id"].strip(),
                reason=item["reason"].strip(),
                rule_id=item.get("rule_id"),
                file=item.get("file"),
                symbol=item.get("symbol"),
                owner=item.get("owner"),
                expires=item.get("expires"),
            )
        )
    return waivers


def load_quality_policy(
    project_root: str,
    *,
    policy_path: Optional[str] = None,
    disable_profiles: Optional[Sequence[str]] = None,
) -> QualityPolicy:
    """Resolve the effective quality policy for *project_root*.

    If ``.system2/quality.json`` (or *policy_path*) exists, validate and merge
    it with discovered native checks (unless ``discover: false``).
    """
    root_abs = os.path.abspath(project_root)
    if policy_path:
        resolved_policy_path = (
            policy_path if os.path.isabs(policy_path) else os.path.join(root_abs, policy_path)
        )
        explicit_path = True
    else:
        resolved_policy_path = os.path.join(root_abs, DEFAULT_POLICY_RELPATH)
        explicit_path = False

    raw_policy: Dict[str, Any] = {}
    used_policy_path: Optional[str] = None
    if os.path.isfile(resolved_policy_path):
        try:
            with open(resolved_policy_path, "r", encoding="utf-8") as fh:
                loaded = json.load(fh)
        except (OSError, json.JSONDecodeError) as exc:
            raise PolicyValidationError(f"Cannot parse quality policy {resolved_policy_path}: {exc}") from exc
        if not isinstance(loaded, dict):
            raise PolicyValidationError(f"Quality policy must be a JSON object: {resolved_policy_path}")
        schema_ver = loaded.get("schema_version")
        if schema_ver and schema_ver != POLICY_SCHEMA_VERSION:
            raise PolicyValidationError(
                f"Unsupported schema_version {schema_ver!r}; expected {POLICY_SCHEMA_VERSION!r}"
            )
        raw_policy = loaded
        used_policy_path = os.path.relpath(resolved_policy_path, root_abs).replace(os.sep, "/")
    elif explicit_path:
        raise PolicyValidationError(f"Quality policy file not found: {resolved_policy_path}")

    discover_enabled = bool(raw_policy.get("discover", True))
    allow_preexisting = bool(raw_policy.get("allow_preexisting_baseline", False))
    baseline_path = raw_policy.get("baseline_path")
    if baseline_path is not None and not isinstance(baseline_path, str):
        raise PolicyValidationError("baseline_path must be a string or null")

    disabled_profiles_list = list(raw_policy.get("disabled_profiles") or [])
    if not all(isinstance(p, str) for p in disabled_profiles_list):
        raise PolicyValidationError("disabled_profiles must be a list of strings")
    for dp in disable_profiles or ():
        if dp and dp not in disabled_profiles_list:
            disabled_profiles_list.append(dp)
    disabled_profiles_set = set(disabled_profiles_list)

    disabled_checks = set(raw_policy.get("disabled_checks") or [])
    waivers = _parse_waivers(raw_policy.get("waivers"))

    checks_by_id: Dict[str, CheckDefinition] = {}
    ordered_ids: List[str] = []
    skipped_capabilities: List[Dict[str, Any]] = []
    warnings: List[str] = []
    workspaces: List[Dict[str, Any]] = []

    if discover_enabled:
        discovery = discover_workspace_checks(root_abs)
        workspaces = discovery["workspaces"]
        skipped_capabilities.extend(discovery["skipped_capabilities"])
        warnings.extend(discovery["warnings"])
        for check in discovery["checks"]:
            checks_by_id[check.id] = check
            ordered_ids.append(check.id)

        # Register advisory cross-language structural checks via ast-grep only when
        # at least one discovered workspace matches the shipped rule languages
        # (Python/TypeScript). Pure Rust/Java/C++ repos report not_applicable unless
        # an explicit structural check is configured in .system2/quality.json.
        if workspaces:
            if structural_rules_applicable(workspaces):
                struct_check = default_ast_grep_check(root_abs)
                if struct_check.id not in checks_by_id:
                    checks_by_id[struct_check.id] = struct_check
                    ordered_ids.append(struct_check.id)
            else:
                skipped_capabilities.append({
                    "capability": "structural:ast-grep",
                    "status": "not_applicable",
                    "reason": (
                        "Shipped ast-grep rules currently cover Python and TypeScript only; "
                        "no matching workspace detected."
                    ),
                })

    explicit_structural = False
    for idx, raw_chk in enumerate(raw_policy.get("checks") or []):
        parsed = _parse_check_definition(raw_chk, idx)
        if parsed.id == "structural:ast-grep" or parsed.purpose == "structural":
            explicit_structural = True
        if parsed.id not in checks_by_id:
            ordered_ids.append(parsed.id)
        checks_by_id[parsed.id] = parsed

    if explicit_structural:
        skipped_capabilities = [
            item for item in skipped_capabilities if item.get("capability") != "structural:ast-grep"
        ]

    final_checks: List[CheckDefinition] = []
    for cid in ordered_ids:
        chk = checks_by_id[cid]
        if cid in disabled_checks:
            chk.enabled = False
            chk.metadata["disabled_reason"] = "disabled_checks"
        if chk.profile and chk.profile in disabled_profiles_set:
            chk.enabled = False
            chk.metadata["disabled_reason"] = f"disabled_profile:{chk.profile}"
        final_checks.append(chk)

    # Compute deterministic policy hash over the effective configuration + raw file.
    hash_payload = {
        "schema_version": POLICY_SCHEMA_VERSION,
        "policy_path": used_policy_path,
        "raw_policy": raw_policy,
        "disabled_profiles": sorted(disabled_profiles_set),
        "checks": [c.to_dict() for c in final_checks],
        "waivers": [w.to_dict() for w in waivers],
    }
    policy_sha = hashlib.sha256(
        json.dumps(hash_payload, sort_keys=True).encode("utf-8")
    ).hexdigest()

    return QualityPolicy(
        schema_version=POLICY_SCHEMA_VERSION,
        project_root=root_abs,
        policy_path=used_policy_path,
        policy_sha256=policy_sha,
        allow_preexisting_baseline=allow_preexisting,
        baseline_path=baseline_path,
        disabled_profiles=sorted(disabled_profiles_set),
        checks=final_checks,
        waivers=waivers,
        skipped_capabilities=skipped_capabilities,
        warnings=warnings,
        workspaces=workspaces,
    )
