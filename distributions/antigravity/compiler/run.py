"""Run the installed channel's bundled compiler for the current project."""

from pathlib import Path
import sys


def main() -> int:
    if not sys.flags.isolated or not sys.flags.no_site:
        raise SystemExit("Run the bundled compiler with python3 -ISB.")
    if sys.version_info < (3, 11):
        raise SystemExit("System2 overlay commands require Python 3.11 or newer.")
    verbs = {"compile", "from-lock", "uninstall", "doctor", "profile", "quality"}
    if len(sys.argv) < 2 or sys.argv[1] not in verbs:
        raise SystemExit("Usage: python3 -ISB run.py {compile|from-lock|uninstall|doctor|profile|quality} [options]")

    root = Path(__file__).resolve().parent
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(root))
    from system2_compiler.cli import main as compile_command

    verb, *args = sys.argv[1:]
    if verb == "quality":
        has_project = any(a == "--project" or a.startswith("--project=") for a in args)
        quality_args = list(args) if has_project else [*args, "--project", str(Path.cwd())]
        return compile_command([verb, *quality_args])
    for arg in args:
        key = arg.partition("=")[0]
        if key.startswith("--") and key != "--" and any(
            flag.startswith(key) for flag in ("--base", "--project", "--target", "--workspace")
        ):
            raise SystemExit(f"{key} cannot override the installed compiler's roots or target.")
    options = ["--target", "antigravity", "--workspace", "--project", str(Path.cwd())]
    if verb != "profile" or args[:1] == ["default"]:
        options += ["--base", str(root / "base")]
    return compile_command([verb, *args, *options])


if __name__ == "__main__":
    raise SystemExit(main())
