"""Build the Pi package from the backend's canonical project output."""

import json
import math
import os
import re
import shutil
from pathlib import Path

from system2_compiler.channel_version import _read_source_version

__all__ = ["build", "PACKAGE_NAME"]

_TOOLS_DIR = os.path.dirname(os.path.realpath(__file__))
_TEMPLATES_DIR = os.path.join(_TOOLS_DIR, "templates")
_REPO_ROOT = os.path.dirname(os.path.dirname(_TOOLS_DIR))

PACKAGE_NAME = "@deliberatecode/system2"


def build(staging_emission, dest, package_version=None, *, interviewer_contract):
    repo_root = Path(_REPO_ROOT)
    if (repo_root / "VERSION").is_symlink():
        raise ValueError("Cannot read source VERSION: expected a regular file")
    version = _read_source_version(repo_root)
    if package_version is not None and package_version != version:
        raise ValueError("Pi package version mismatch: package.json")
    try:
        package = _decode_release_json(_read_template("pi_package.json"))
        if package.get("name") != PACKAGE_NAME:
            raise ValueError
        package["version"] = version
        package_text = json.dumps(package, indent=2, allow_nan=False) + "\n"
    except (OSError, ValueError, RecursionError):
        raise ValueError("Invalid Pi package template: compiler/tools/templates/pi_package.json") from None
    if os.path.isdir(dest):
        shutil.rmtree(dest)
    os.makedirs(dest)

    for resource in ("prompts", "skills"):
        source = os.path.join(staging_emission, ".pi", resource)
        if not os.path.isdir(source):
            raise FileNotFoundError(f"Pi emission is missing {source}")
        shutil.copytree(source, os.path.join(dest, resource))

    shutil.copytree(os.path.join(_TEMPLATES_DIR, "pi_subagents"), os.path.join(dest, "subagents"))
    # Compile ordinary efforts only from the base workflow, never a project's prompt.
    prompt = Path(dest, "prompts", "system2.md").read_text(encoding="utf-8")
    defaults = {}
    policy = prompt.partition("## Specialist routing\n")[2].partition("\n## ")[0]
    for level, names in re.findall(r"^- (low|medium|high): (.+)$", policy, re.MULTILINE):
        for name in names.split(", "):
            if name in defaults:
                raise ValueError(f"Duplicate specialist effort for {name}")
            defaults[name] = level
    roles = {p.name.removeprefix("system2-role-") for p in Path(dest, "skills").glob("system2-role-*")}
    if not defaults or defaults.keys() != roles:
        raise ValueError("Specialist effort defaults must cover every pipeline role")
    adapter = Path(dest, "subagents", "index.ts")
    adapter.write_text(adapter.read_text(encoding="utf-8").replace(
        "{/*__SPECIALIST_EFFORTS__*/}", json.dumps(defaults, sort_keys=True)
    ), encoding="utf-8")

    inquiry = Path(dest, "subagents", "inquiry.ts")
    source = inquiry.read_text(encoding="utf-8")
    placeholder = '"__INTERVIEWER_CONTRACT__"'
    if source.count(placeholder) != 1:
        raise ValueError(f"Invalid Pi template: expected one {placeholder} in inquiry.ts")
    inquiry.write_text(
        source.replace(placeholder, json.dumps(interviewer_contract, ensure_ascii=False)), encoding="utf-8",
    )

    with open(os.path.join(dest, "package.json"), "w", encoding="utf-8") as stream:
        stream.write(package_text)

    readme = _read_template("pi_readme.md.template").replace(
        "__PACKAGE_NAME__", PACKAGE_NAME
    )
    with open(os.path.join(dest, "README.md"), "w", encoding="utf-8") as stream:
        stream.write(readme)
    shutil.copyfile(os.path.join(_REPO_ROOT, "LICENSE"), os.path.join(dest, "LICENSE"))


def _decode_release_json(text: str) -> dict:
    def unique_object(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError("Duplicate JSON member")
            obj[key] = value
        return obj

    def reject_constant(_):
        raise ValueError("Nonstandard JSON constant")

    def finite_float(text):
        value = float(text)
        if not math.isfinite(value):
            raise ValueError("Non-finite JSON number")
        return value

    payload = json.loads(
        text, object_pairs_hook=unique_object,
        parse_constant=reject_constant, parse_float=finite_float,
    )
    if not isinstance(payload, dict):
        raise ValueError("Expected a JSON object")
    return payload


def _read_template(name):
    with open(os.path.join(_TEMPLATES_DIR, name), "r", encoding="utf-8") as stream:
        return stream.read()
