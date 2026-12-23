"""User-level overlay-profile store and resolution module."""

import argparse
import datetime
import hashlib
import json
import os
import re
import secrets
import sys
import tempfile
import threading
from collections import namedtuple
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import ContextManager, List, Optional, Set

DEFAULT_STORE_PATH = os.path.join(os.path.expanduser("~"), ".system2", "profiles.json")
SCHEMA_VERSION = "1.0.0"
_PROFILE_NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


class ProfileError(Exception):
    """Profile operation failure carrying a user-facing message and exit code."""

    def __init__(self, message: str, exit_code: int = 1):
        super().__init__(message)
        self.message = message
        self.exit_code = exit_code


_HOME = Path(DEFAULT_STORE_PATH).parent.parent
_DEFAULT_PATH = _HOME / ".system2" / "default-profile.json"
_guard = threading.local()


def _conflict():
    return ProfileError("User state changed or is busy. Inspect it again before retrying.", 2)


def _home_identity():
    from .manifest import _checked_stat, _identity

    if not _HOME.is_absolute():
        raise ProfileError("Cannot establish an absolute user home.", 3)
    home = _checked_stat(_HOME, directory=True, user=True)
    if getattr(_guard, "pid", None) == os.getpid():
        if not os.path.samestat(home, os.fstat(_guard.fd)):
            raise _conflict()
    return _identity(home)


@contextmanager
def _directory_guard(root, *, exclusive):
    """Lock a stable, read-open directory, not a file that writers replace."""
    fd = None
    try:
        try:
            if os.name == "nt":
                import ctypes
                import msvcrt
                import stat
                from .manifest import _identity

                def directory_id(info):
                    identity = _identity(info)
                    if not stat.S_ISDIR(info.st_mode) or not all(identity):
                        raise ValueError("Unusable directory identity")
                    if info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                        tag = getattr(info, "st_reparse_tag", 0)
                        if not tag or tag & 0x20000000:  # Unknown tag or name surrogate.
                            raise ValueError("Unsafe directory reparse point")
                    return identity

                api = _windows_directory_api()
                invalid = ctypes.c_void_p(-1).value
                before = directory_id(os.lstat(root))
                # Both share only read. Adding FILE_ADD_FILE to LIST_DIRECTORY |
                # READ_ATTRIBUTES must make the opposite-mode open conflict either way.
                for probe, writer in ((False, exclusive), (True, not exclusive)):
                    handle = None
                    try:
                        handle = api.CreateFileW(
                            str(root), 0x83 if writer else 0x81, 1, None,
                            3, 0x02200000, None,  # OPEN_EXISTING, BACKUP_SEMANTICS | OPEN_REPARSE_POINT
                        )
                        if handle == invalid:
                            error = ctypes.get_last_error()
                            if error != 32:  # ERROR_SHARING_VIOLATION
                                raise ctypes.WinError(error)
                            if not probe:
                                raise ProfileError(f"State at {root} is busy. Inspect and retry.", 2)
                        elif not handle or probe:
                            raise ValueError("Cannot verify directory sharing")
                        else:
                            fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY | os.O_NOINHERIT)
                    finally:
                        if handle and handle != invalid and (probe or fd is None):
                            if not api.CloseHandle(handle):
                                raise ctypes.WinError(ctypes.get_last_error())
                    if not (before == directory_id(os.fstat(fd)) == directory_id(os.lstat(root))):
                        raise ProfileError(f"Directory changed at {root}. Inspect and retry.", 2)
            else:
                import fcntl

                before = os.lstat(root)
                fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
                fcntl.flock(fd, mode | fcntl.LOCK_NB)
                if not (os.path.samestat(before, os.fstat(fd)) and os.path.samestat(before, os.lstat(root))):
                    raise ProfileError(f"Directory changed at {root}. Inspect and retry.", 2)
        except (ImportError, AttributeError, OSError, ValueError, NotImplementedError) as exc:
            if os.name != "nt" and isinstance(exc, BlockingIOError):
                raise ProfileError(f"State at {root} is busy. Inspect and retry.", 2) from exc
            raise ProfileError(f"Cannot safely coordinate state at {root}: {exc}", 3) from exc
        yield fd
    finally:
        if fd is not None:
            os.close(fd)


@contextmanager
def user_state_guard(*, exclusive: bool) -> ContextManager[None]:
    """Coordinate cooperating commands on the stable, read-open home directory."""
    if getattr(_guard, "pid", None) == os.getpid():
        raise _conflict()
    try:
        home = _home_identity()
    except (OSError, ValueError) as exc:
        raise ProfileError(f"Cannot safely coordinate user state at {_HOME}: {exc}", 3) from exc
    with _directory_guard(_HOME, exclusive=exclusive) as fd:
        info = os.fstat(fd)
        if home != (info.st_dev, info.st_ino):
            raise _conflict()
        _guard.pid, _guard.fd, _guard.exclusive = os.getpid(), fd, exclusive
        try:
            yield
        finally:
            _guard.pid = None


def _read_state(path: Path):
    """Read one fixed user object and its revision; only verified absence is None."""
    from .manifest import _checked_stat, _identity, _json_object, _read_regular

    try:
        home = _home_identity()
        parent = None
        try:
            parent = _identity(_checked_stat(path.parent, directory=True, user=True))
            os.lstat(path)
        except FileNotFoundError:
            if home != _home_identity():
                raise _conflict()
            if parent is not None:
                current = _checked_stat(path.parent, directory=True, user=True)
                if _identity(current) != parent:
                    raise _conflict()
            return None, None
        data, revision = _read_regular(
            _HOME, f".system2/{path.name}", user=True, expected_root=home
        )
        if parent != _identity(_checked_stat(path.parent, directory=True, user=True)):
            raise _conflict()
        return _json_object(data, str(path)), (parent, revision, hashlib.sha256(data).hexdigest())
    except ValueError as exc:
        raise ProfileError(f"Cannot use {path}: {exc}. Restore it before retrying.") from exc
    except OSError as exc:
        raise ProfileError(f"Cannot read {path}: {exc}. Check access and retry.", 3) from exc


def _validate_default(record: dict) -> None:
    from system2_compiler.channel_version import _SEMVER_RE

    def digest(value):
        return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value)

    keys = {"schema_version", "profile", "release", "common_sha256", "targets", "warning_ack_sha256"}
    if not (
        isinstance(record, dict) and set(record) == keys
        and record["schema_version"] == SCHEMA_VERSION
        and isinstance(record["profile"], str) and _PROFILE_NAME_RE.fullmatch(record["profile"])
        and isinstance(record["release"], str) and _SEMVER_RE.fullmatch(record["release"])
        and digest(record["common_sha256"])
        and isinstance(record["targets"], dict)
        and set(record["targets"]) == {"claude-code", "codex", "pi"}
        and all(digest(value) for value in record["targets"].values())
        and (record["warning_ack_sha256"] is None or digest(record["warning_ack_sha256"]))
    ):
        raise ProfileError(f"Invalid or unsupported {_DEFAULT_PATH}. Restore it before retrying.")


def _read_default():
    record, revision = _read_state(_DEFAULT_PATH)
    if record is not None:
        _validate_default(record)
    return record, revision


def read_default() -> Optional[dict]:
    """Read the choice independently of profile health and project state."""
    return _read_default()[0]


def _read_store(*, require_schema=True):
    """Read ordered definitions for review or update without opening any sources."""
    store, revision = _read_state(Path(DEFAULT_STORE_PATH))
    if store is None:
        store = {"schema_version": SCHEMA_VERSION, "profiles": {}}
    _validate_store(store, require_schema=require_schema)
    return store, revision


def _publish(path, record, revision, *, choice_revision=None):
    """Stage privately and compare the live revisions just before publication."""
    from .manifest import _checked_stat, _identity, _read_regular, _revision

    if os.name == "nt":
        raise ProfileError(f"Safe publication of {path} is unavailable on Windows.", 3)
    directory = None
    staged = None
    try:
        _home_identity()
        try:
            parent = _checked_stat(path.parent, directory=True, user=True)
        except FileNotFoundError:
            if revision is not None or record is None:
                raise _conflict()
            os.mkdir(".system2", 0o700, dir_fd=_guard.fd)
            parent = _checked_stat(path.parent, directory=True, user=True)
        directory = os.open(
            ".system2", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=_guard.fd
        )
        if not os.path.samestat(parent, os.fstat(directory)):
            raise _conflict()
        if record is not None:
            temp = f".{path.name}.{secrets.token_hex(12)}.tmp"
            fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory)
            with os.fdopen(fd, "wb") as fh:
                staged = os.fstat(fd)
                payload = (json.dumps(record, indent=2, allow_nan=False) + "\n").encode()
                fh.write(payload)
            data, staged_revision = _read_regular(
                path.parent, temp, user=True, expected_root=_identity(parent)
            )
            if data != payload or staged_revision[0] != _identity(staged):
                raise _conflict()
        if path != _DEFAULT_PATH and _read_default()[1] != choice_revision:
            raise _conflict()
        if (_read_state(path)[1] != revision
                or not os.path.samestat(parent, os.lstat(path.parent))):
            raise _conflict()
        if record is None:
            os.unlink(path.name, dir_fd=directory)
        else:
            live = os.stat(temp, dir_fd=directory, follow_symlinks=False)
            if _revision(live) != staged_revision:
                raise _conflict()
            os.replace(temp, path.name, src_dir_fd=directory, dst_dir_fd=directory)
            staged = None
    except (OSError, ValueError, NotImplementedError) as exc:
        raise ProfileError(f"Failed to write {path}: {exc}. Inspect state before retrying.", 3) from exc
    finally:
        if staged is not None:
            try:
                if os.path.samestat(staged, os.stat(temp, dir_fd=directory, follow_symlinks=False)):
                    os.unlink(temp, dir_fd=directory)
            except OSError:
                pass
        if directory is not None:
            os.close(directory)


def write_default(record: Optional[dict], *, expected: Optional[dict]) -> None:
    """Compare and replace one reviewed choice, optionally within an apply guard."""
    if record is not None:
        _validate_default(record)
    held = getattr(_guard, "pid", None) == os.getpid() and _guard.exclusive
    with nullcontext() if held else user_state_guard(exclusive=True):
        current, revision = _read_default()
        if expected != current:
            raise _conflict()
        if record != current:
            _publish(_DEFAULT_PATH, record, revision)


def _assert_mutable(name, choice):
    if choice is not None and choice["profile"] == name:
        raise ProfileError(
            f"Profile '{name}' is the selected default. Clear or switch the default first.", 2
        )


def _windows_directory_api():
    import ctypes
    from ctypes import wintypes as w

    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.CreateFileW.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE)
    api.CreateFileW.restype = w.HANDLE
    api.CloseHandle.argtypes = (w.HANDLE,)
    api.CloseHandle.restype = w.BOOL
    return api


def _matches_entry(name, fixed, parent, identity):
    """Compare one Windows component in the directory that would resolve it."""
    if name == fixed:
        return True
    if name.isascii() and name.lower() != fixed:
        return False
    import ctypes
    from ctypes import wintypes as w

    api = _windows_directory_api()
    compare = api.CompareStringOrdinal
    compare.argtypes = (w.LPCWSTR, ctypes.c_int, w.LPCWSTR, ctypes.c_int, w.BOOL)
    compare.restype = ctypes.c_int
    result = compare(name, -1, fixed, -1, True)
    if not result:
        raise ctypes.WinError(ctypes.get_last_error())
    if result != 2:  # CSTR_EQUAL
        return False
    if identity is None:
        # A future directory cannot establish a case-sensitive distinction.
        return True

    query = api.GetFileInformationByHandleEx
    query.argtypes = (w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD)
    query.restype = w.BOOL
    # Read attributes, allow all sharing, open the directory itself (not a redirect).
    handle = api.CreateFileW(str(parent), 0x80, 7, None, 3, 0x02200000, None)
    if handle == w.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        flags = w.DWORD()
        file_id = (ctypes.c_uint64 * 3)()  # Volume serial and 128-bit file ID.
        if (not query(handle, 18, file_id, ctypes.sizeof(file_id))  # FileIdInfo
                or not query(handle, 23, ctypes.byref(flags), ctypes.sizeof(flags))):  # FileCaseSensitiveInfo
            raise ctypes.WinError(ctypes.get_last_error())
        if (file_id[0], file_id[1] | file_id[2] << 64) != identity:
            raise _conflict()
        return not (flags.value & 1)  # FILE_CS_FLAG_CASE_SENSITIVE_DIR
    finally:
        if not api.CloseHandle(handle):
            raise ctypes.WinError(ctypes.get_last_error())


_StoreBinding = namedtuple("_StoreBinding", "shared home state store choice ancestor directory leaf")


def _windows_store_binding(path):
    """Bind a write to the existing directory and the suffix it would create."""
    import stat
    from .manifest import _checked_stat, _identity, _revision

    def observe(target, *, directory=False, fixed=False):
        try:
            info = os.lstat(target)
        except FileNotFoundError:
            return None
        if fixed and directory:
            info = _checked_stat(target, directory=True, user=True)
        elif not fixed:
            # Follow existing aliases for identity; a dangling link is not absence.
            info = os.stat(target)
            valid = stat.S_ISDIR if directory else stat.S_ISREG
            if not valid(info.st_mode):
                raise ValueError(f"Invalid store path component: {target}")
        if not all(_identity(info)):
            raise ValueError(f"Missing file identity at {target}")
        return _identity(info) if directory else _revision(info)

    try:
        home = _home_identity()
        if not all(home):
            raise ValueError("Missing home identity")
        parent = _DEFAULT_PATH.parent
        state = observe(parent, directory=True, fixed=True)
        store = observe(DEFAULT_STORE_PATH, fixed=True)
        choice = observe(_DEFAULT_PATH, fixed=True)
        ancestor = path.parent
        while (directory := observe(ancestor, directory=True)) is None:
            if ancestor == ancestor.parent:
                raise ValueError("Missing store root")
            ancestor = ancestor.parent
        parts = path.parts[len(ancestor.parts):]
        leaf = observe(path) if len(parts) == 1 else None
        if leaf is not None and choice is not None and leaf[0] == choice[0]:
            raise ValueError("Reserved default choice")
        shared = leaf is not None and store is not None and leaf[0] == store[0]

        in_state = directory == state
        if directory == home and _matches_entry(parts[0], parent.name, _HOME, home):
            if len(parts) == 1 or state is not None:
                raise ValueError("Reserved user state directory")
            in_state = True
            parts = parts[1:]
        if (leaf is None and (directory == home or in_state)
                and re.fullmatch(r"[^.]{1,6}~\d+(?:\.[^.]{0,3})?", parts[0])):
            raise ValueError("Ambiguous short name")
        if in_state:
            if _matches_entry(parts[0], _DEFAULT_PATH.name, parent, state):
                raise ValueError("Reserved default choice")
            if not shared and _matches_entry(parts[0], Path(DEFAULT_STORE_PATH).name, parent, state):
                if len(parts) != 1:
                    raise ValueError("Reserved profile store")
                shared = True
        # Shared writers validate both fixed files under the exclusive guard.
        if not shared:
            for target, revision in ((DEFAULT_STORE_PATH, store), (_DEFAULT_PATH, choice)):
                if revision is not None and _revision(_checked_stat(target, user=True)) != revision:
                    raise _conflict()
        return _StoreBinding(shared, home, state, store, choice, ancestor, directory, leaf)
    except (ImportError, AttributeError, OSError, ValueError, NotImplementedError) as exc:
        raise ProfileError(f"Cannot identify profile store {path}: {exc}", 3) from exc


def _store_destination(store_path):
    if os.name != "nt":
        return _shared_store(store_path), store_path, None
    try:
        raw = os.fspath(store_path)
        if (os.path.basename(raw) in ("", ".", "..")
                or any(":" in part or (part != ".." and part.endswith((".", " ")))
                       for part in Path(os.path.splitdrive(raw)[1]).parts)):
            raise ValueError("Ambiguous store path")
        path = Path(os.path.abspath(raw))
        if not path.is_absolute() or not path.name:
            raise ValueError("Missing absolute store destination")
    except (OSError, ValueError) as exc:
        raise ProfileError(f"Cannot identify profile store {store_path}: {exc}", 3) from exc
    binding = _windows_store_binding(path)
    return binding.shared, path, binding


def _check_store_binding(path, binding):
    if binding and binding != _windows_store_binding(path):
        raise _conflict()


@contextmanager
def _edit_store(name, store_path):
    shared, store_path, binding = _store_destination(store_path)
    if not shared:
        if binding:
            store = _load_alternate(store_path, binding.leaf is not None)
            yield store
            _save_alternate(store, store_path, binding)
        else:
            store = load_store(store_path)
            yield store
            save_store_atomic(store, store_path)
        return
    with user_state_guard(exclusive=True):
        _check_store_binding(store_path, binding)
        choice, choice_revision = _read_default()
        _assert_mutable(name, choice)
        store, revision = _read_store()
        yield store
        _validate_store(store)
        _check_store_binding(store_path, binding)
        _publish(Path(DEFAULT_STORE_PATH), store, revision, choice_revision=choice_revision)


def _validate_store(store: dict, *, require_schema=False) -> None:
    """Structural validation of a loaded store. Raises ProfileError (exit 1)."""
    if not isinstance(store, dict):
        raise ProfileError(
            "~/.system2/profiles.json is malformed: top level is not an object. "
            "Fix or remove the file.",
            exit_code=1,
        )
    if require_schema and store.get("schema_version") != SCHEMA_VERSION:
        raise ProfileError("Unsupported profiles.json schema_version. Restore version 1.0.0.")
    profiles = store.get("profiles")
    if not isinstance(profiles, dict):
        raise ProfileError(
            "~/.system2/profiles.json is malformed: 'profiles' is not an object. "
            "Fix or remove the file.",
            exit_code=1,
        )
    for name, entry in profiles.items():
        if not isinstance(name, str) or not _PROFILE_NAME_RE.fullmatch(name):
            raise ProfileError(
                "~/.system2/profiles.json is malformed: invalid profile name "
                f"{name!r} (must be kebab-case). Fix or remove the file.",
                exit_code=1,
            )
        if not isinstance(entry, dict) or not isinstance(entry.get("overlays"), list):
            raise ProfileError(
                "~/.system2/profiles.json is malformed: profile "
                f"'{name}' has no 'overlays' list. Fix or remove the file.",
                exit_code=1,
            )
        for index, overlay in enumerate(entry["overlays"]):
            if not isinstance(overlay, dict):
                raise ProfileError(
                    "~/.system2/profiles.json is malformed: profile "
                    f"'{name}' overlay #{index} is not an object. "
                    "Fix or remove the file.",
                    exit_code=1,
                )
            path = overlay.get("path")
            if not isinstance(path, str) or not path or "\x00" in path:
                raise ProfileError(
                    "~/.system2/profiles.json is malformed: profile "
                    f"'{name}' overlay #{index} has no string 'path'. "
                    "Fix or remove the file.",
                    exit_code=1,
                )


def _shared_store(path):
    if os.path.abspath(path) == os.path.abspath(DEFAULT_STORE_PATH):
        return True
    try:
        return os.path.samefile(path, DEFAULT_STORE_PATH)
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise ProfileError(f"Cannot identify profile store {path}: {exc}", 3) from exc


def load_store(store_path: str = DEFAULT_STORE_PATH) -> dict:
    """Load and validate the profile store."""
    if __package__ and _shared_store(store_path):
        return _read_store(require_schema=False)[0]
    return _load_alternate(store_path, os.path.exists(store_path))


def _load_alternate(store_path, exists):
    if not exists:
        return {"schema_version": SCHEMA_VERSION, "profiles": {}}
    try:
        with open(store_path, "r", encoding="utf-8") as fh:
            store = json.load(fh)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ProfileError(
            f"~/.system2/profiles.json is malformed: {exc}. Fix or remove the file.",
            exit_code=1,
        )
    except OSError as exc:
        raise ProfileError(
            f"Cannot read {store_path}: {exc.strerror or exc}.",
            exit_code=3,
        )
    _validate_store(store)
    return store


def save_store_atomic(store: dict, store_path: str = DEFAULT_STORE_PATH) -> None:
    """Atomically write the store: mkdirs, temp file, os.replace."""
    shared, store_path, binding = _store_destination(store_path)
    if shared:
        with user_state_guard(exclusive=True):
            _check_store_binding(store_path, binding)
            choice, choice_revision = _read_default()
            current, revision = _read_store()
            _validate_store(store, require_schema=True)
            if choice is not None:
                name = choice["profile"]
                if current["profiles"].get(name) != store["profiles"].get(name):
                    _assert_mutable(name, choice)
            _check_store_binding(store_path, binding)
            _publish(Path(DEFAULT_STORE_PATH), store, revision, choice_revision=choice_revision)
        return
    _save_alternate(store, store_path, binding)


def _save_alternate(store, store_path, binding):
    store_dir = os.path.dirname(store_path)
    tmp_path: Optional[str] = None
    staged = None
    try:
        _check_store_binding(store_path, binding)
        if not binding:
            os.makedirs(store_dir, exist_ok=True)
        elif binding.ancestor != store_path.parent:
            os.makedirs(store_dir)
            # Only our new parent directories may extend the original binding.
            current = _windows_store_binding(store_path)
            from .manifest import _identity

            if binding.directory == binding.home and not binding.state and current.state:
                created = binding.ancestor / store_path.parts[len(binding.ancestor.parts)]
                binding = binding._replace(state=_identity(os.stat(created)))
            if (_identity(os.stat(binding.ancestor)) != binding.directory
                    or current != binding._replace(ancestor=store_path.parent, directory=current.directory)):
                raise _conflict()
            binding = current
        fd, tmp_path = tempfile.mkstemp(dir=store_dir, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            if binding:
                staged = os.fstat(fd)
            json.dump(store, fh, indent=2)
            fh.write("\n")
        _check_store_binding(store_path, binding)
        if binding and not os.path.samestat(staged, os.lstat(tmp_path)):
            raise _conflict()
        os.replace(tmp_path, store_path)
    except (ProfileError, OSError) as exc:
        if binding:
            try:
                if staged is not None and os.path.samestat(staged, os.lstat(tmp_path)):
                    os.unlink(tmp_path)
            except OSError:
                pass
        elif tmp_path is not None and os.path.exists(tmp_path):
            os.unlink(tmp_path)
        if isinstance(exc, ProfileError):
            raise
        raise ProfileError(
            f"Failed to write {store_path}: {exc}",
            exit_code=3,
        )


def normalize_path(raw: str, base_cwd: str) -> str:
    """Expand ``~``, resolve a relative path against ``base_cwd``, and normalize."""
    expanded = os.path.expanduser(raw)
    if not os.path.isabs(expanded):
        expanded = os.path.join(base_cwd, expanded)
    return os.path.normpath(expanded)


def dedup_paths(paths: List[str]) -> List[str]:
    """Order-preserving dedup over already-normalized path strings (first wins)."""
    seen = set()
    result = []
    for path in paths:
        if path not in seen:
            seen.add(path)
            result.append(path)
    return result


StaleEntry = namedtuple("StaleEntry", ["path", "reason"])
ResolveResult = namedtuple("ResolveResult", ["ordered_paths", "stale", "unknown"])


def _read_overlay_name(path: str) -> Optional[str]:
    """Return the validated overlay name from a path's ``system2.overlay.json``."""
    manifest_file = os.path.join(path, "system2.overlay.json")
    try:
        with open(manifest_file, "r", encoding="utf-8") as fh:
            manifest = json.load(fh)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(manifest, dict):
        return None
    name = manifest.get("name")
    if isinstance(name, str) and _PROFILE_NAME_RE.match(name):
        return name
    return None


def available_profiles(store: dict) -> List[str]:
    """Return the profile names defined in *store*, in definition order."""
    profiles = store.get("profiles")
    if not isinstance(profiles, dict):
        return []
    return list(profiles.keys())


def _unknown_profile_error(name: str, available: List[str]) -> dict:
    """Build the unknown-profile error in both text and JSON forms."""
    if available:
        text = (
            f"ERROR: No such profile '{name}'. "
            f"Available profiles: {', '.join(available)}."
        )
    else:
        text = f"ERROR: No such profile '{name}'. No profiles are defined yet."
    return {
        "exit_code": 1,
        "text": text,
        "json": {
            "status": "error",
            "message": f"No such profile '{name}'.",
            "available_profiles": available,
        },
    }


def unknown_profile_message(
    name: str, store_path: str = DEFAULT_STORE_PATH
) -> str:
    """Return the plain unknown-profile message for *name* (no "ERROR: " prefix)."""
    text = _unknown_profile_error(name, list_profiles(store_path))["text"]
    prefix = "ERROR: "
    return text[len(prefix):] if text.startswith(prefix) else text


def resolve_profile(
    name: str,
    store_path: str = DEFAULT_STORE_PATH,
    stale_policy: str = "hard_fail",
) -> ResolveResult:
    """Resolve a profile name to ordered absolute source paths."""
    store = load_store(store_path)
    profiles = store.get("profiles", {})
    entry = profiles.get(name)
    if entry is None:
        return ResolveResult([], [], True)

    ordered_paths: List[str] = []
    stale: List[StaleEntry] = []
    for overlay in entry.get("overlays", []):
        if not isinstance(overlay, dict):
            continue
        path = overlay.get("path")
        if not isinstance(path, str):
            continue
        ordered_paths.append(path)
        if not os.path.isdir(path):
            stale.append(StaleEntry(path, "path missing"))
        elif _read_overlay_name(path) is None:
            stale.append(StaleEntry(path, "no valid manifest"))
    return ResolveResult(ordered_paths, stale, False)


def list_profiles(store_path: str = DEFAULT_STORE_PATH) -> List[str]:
    """Return all defined profile names in definition order (empty store -> [])."""
    return available_profiles(load_store(store_path))


def inspect_profile(name: str, store_path: str = DEFAULT_STORE_PATH) -> dict:
    """Return a read-only inspection of *name*: one record per source path."""
    store = load_store(store_path)
    profiles = store.get("profiles", {})
    entry = profiles.get(name)
    if entry is None:
        raise ProfileError(
            _unknown_profile_error(name, available_profiles(store))["json"][
                "message"
            ],
            exit_code=1,
        )

    overlays = []
    for overlay in entry.get("overlays", []):
        if not isinstance(overlay, dict):
            continue
        path = overlay.get("path")
        if not isinstance(path, str):
            continue
        record = {
            "path": path,
            "cached_name": overlay.get("cached_name"),
            "cached_version": overlay.get("cached_version"),
            "resolved_name": None,
            "resolved_version": None,
            "stale": True,
            "annotation": "unresolvable (path missing / no valid manifest)",
        }
        resolved_name = _read_overlay_name(path)
        if resolved_name is not None:
            record["resolved_name"] = resolved_name
            try:
                with open(
                    os.path.join(path, "system2.overlay.json"),
                    "r",
                    encoding="utf-8",
                ) as fh:
                    version = json.load(fh).get("version")
            except (OSError, UnicodeDecodeError, json.JSONDecodeError, AttributeError):
                version = None
            record["resolved_version"] = version if isinstance(version, str) else None
            record["stale"] = False
            record["annotation"] = ""
        overlays.append(record)
    return {"name": name, "overlays": overlays}


def _lock_source_paths(project_path: str, lock_file: Optional[str] = None) -> Set[str]:
    """Return the set of ``source_path`` values in a project's composition lock."""
    lock_file = lock_file or os.path.join(project_path, "spec", "overlay-manifest.lock")
    try:
        with open(lock_file, "r", encoding="utf-8") as fh:
            lock = json.load(fh)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return set()
    if not isinstance(lock, dict):
        return set()
    sources: Set[str] = set()
    for overlay in lock.get("overlays", []) or []:
        if not isinstance(overlay, dict):
            continue
        source = overlay.get("source_path")
        if isinstance(source, str):
            sources.add(source)
    return sources


def active_profile_for_lock(
    project_path: str,
    name: str,
    store_path: str = DEFAULT_STORE_PATH,
    *,
    lock_file: Optional[str] = None,
) -> bool:
    """Return True iff *name* is the active profile for the project's lock."""
    resolved = resolve_profile(name, store_path)
    if resolved.unknown:
        return False
    if resolved.stale:
        return False
    lock_sources = _lock_source_paths(project_path, lock_file)
    if not lock_sources:
        return False
    return set(resolved.ordered_paths) == lock_sources


def _now_iso() -> str:
    """Return the current UTC time as an ISO-8601 ``...Z`` timestamp."""
    return (
        datetime.datetime.now(datetime.timezone.utc)
        .replace(microsecond=0)
        .strftime("%Y-%m-%dT%H:%M:%SZ")
    )


def _read_overlay_version(path: str) -> Optional[str]:
    """Return the live overlay ``version`` string at *path*, or None."""
    try:
        with open(
            os.path.join(path, "system2.overlay.json"), "r", encoding="utf-8"
        ) as fh:
            manifest = json.load(fh)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(manifest, dict):
        return None
    version = manifest.get("version")
    return version if isinstance(version, str) else None


def _overlay_entry(
    path: str,
    cached_name: Optional[str] = None,
    cached_version: Optional[str] = None,
) -> dict:
    """Build a stored overlay entry with an advisory name/version cache."""
    name = _read_overlay_name(path)
    if name is None:
        name = cached_name
    version = _read_overlay_version(path)
    if version is None:
        version = cached_version
    return {"path": path, "cached_name": name, "cached_version": version}


def _summary(name: str, entry: dict, store_path: str) -> dict:
    """Build the mutation summary for a stored profile *entry*."""
    overlays = []
    for overlay in entry.get("overlays", []):
        if not isinstance(overlay, dict):
            continue
        path = overlay.get("path")
        resolved = _read_overlay_name(path) if isinstance(path, str) else None
        overlays.append(
            {"path": path, "name": resolved or overlay.get("cached_name")}
        )
    return {"name": name, "overlays": overlays, "store_path": store_path}


def create_profile(
    name: str,
    raw_paths: List[str],
    base_cwd: str,
    force: bool = False,
    store_path: str = DEFAULT_STORE_PATH,
) -> dict:
    """Create a new profile from *raw_paths*. Composes nothing."""
    if not isinstance(name, str) or not _PROFILE_NAME_RE.fullmatch(name):
        raise ProfileError(
            f"Invalid profile name '{name}': must be kebab-case "
            "([a-z0-9] segments joined by '-').",
            exit_code=1,
        )
    if not raw_paths:
        raise ProfileError(
            "Cannot create a profile with no overlay paths. Supply at least one path.",
            exit_code=1,
        )

    with _edit_store(name, store_path) as store:
        if name in store.get("profiles", {}) and not force:
            raise ProfileError(
                f"Profile '{name}' already exists. Re-run with force to overwrite.",
                exit_code=1,
            )

        paths = dedup_paths([normalize_path(p, base_cwd) for p in raw_paths])
        now = _now_iso()
        entry = {
            "overlays": [_overlay_entry(p) for p in paths],
            "created_at": now,
            "updated_at": now,
        }
        store.setdefault("profiles", {})[name] = entry
        return _summary(name, entry, store_path)


def edit_profile(
    name: str,
    adds: List[str],
    removes: List[str],
    base_cwd: str,
    store_path: str = DEFAULT_STORE_PATH,
) -> dict:
    """Add and/or remove overlays on an existing profile in one call."""
    with _edit_store(name, store_path) as store:
        entry = store.get("profiles", {}).get(name)
        if entry is None:
            raise ProfileError(
                _unknown_profile_error(name, available_profiles(store))["json"][
                    "message"
                ],
                exit_code=1,
            )

        _edit_entry(name, entry, adds, removes, base_cwd)
        return _summary(name, entry, store_path)


def _edit_entry(name, entry, adds, removes, base_cwd):
    overlays = [dict(o) for o in entry.get("overlays", []) if isinstance(o, dict)]

    if removes:
        # Prefer live names; use the cache only for stale paths.
        effective_names = []
        blockers = []
        for overlay in overlays:
            path = overlay.get("path")
            eff = _read_overlay_name(path) if isinstance(path, str) else None
            if eff is None:
                eff = overlay.get("cached_name")
            effective_names.append(eff)
            if eff is None and isinstance(path, str):
                blockers.append(path)

        remove_set = set(removes)
        for target in removes:
            if target not in effective_names:
                if blockers:
                    raise ProfileError(
                        f"Cannot confirm overlay '{target}' for removal: "
                        f"stale path blocks name resolution: {blockers[0]}. "
                        "Fix the path or remove valid entries by name.",
                        exit_code=1,
                    )
                raise ProfileError(
                    f"Overlay '{target}' not found in profile '{name}'.",
                    exit_code=1,
                )
        overlays = [
            overlay
            for overlay, eff in zip(overlays, effective_names)
            if eff not in remove_set
        ]

    existing_paths = {o.get("path") for o in overlays}
    for raw in adds:
        norm = normalize_path(raw, base_cwd)
        if norm not in existing_paths:
            overlays.append(_overlay_entry(norm))
            existing_paths.add(norm)

    # Order-preserving dedup by path.
    seen = set()
    deduped = []
    for overlay in overlays:
        path = overlay.get("path")
        if path not in seen:
            seen.add(path)
            deduped.append(overlay)
    if not deduped:
        raise ProfileError(
            f"Edit would leave profile '{name}' with no overlays; a profile "
            "must keep at least one (use delete to remove the profile).",
            exit_code=1,
        )
    entry["overlays"] = deduped
    entry["updated_at"] = _now_iso()


def delete_profile(
    name: str,
    store_path: str = DEFAULT_STORE_PATH,
) -> dict:
    """Delete a profile entry and atomically save. Touches no project artifact."""
    with _edit_store(name, store_path) as store:
        profiles = store.get("profiles", {})
        entry = profiles.get(name)
        if entry is None:
            raise ProfileError(
                _unknown_profile_error(name, available_profiles(store))["json"][
                    "message"
                ],
                exit_code=1,
            )
        summary = _summary(name, entry, store_path)
        del profiles[name]
        return summary


def save_profile_from_lock(
    name: str,
    project_path: str,
    force: bool = False,
    store_path: str = DEFAULT_STORE_PATH,
    *,
    lock_file: Optional[str] = None,
) -> dict:
    """Capture a project's current composition (from its lock) as a profile."""
    if not isinstance(name, str) or not _PROFILE_NAME_RE.fullmatch(name):
        raise ProfileError(
            f"Invalid profile name '{name}': must be kebab-case "
            "([a-z0-9] segments joined by '-').",
            exit_code=1,
        )

    with _edit_store(name, store_path) as store:
        paths, cached = _lock_entries(project_path, lock_file)
        if name in store["profiles"] and not force:
            raise ProfileError(
                f"Profile '{name}' already exists. Re-run with force to overwrite.",
                exit_code=1,
            )
        now = _now_iso()
        overlays = [_overlay_entry(path, *cached[path]) for path in paths]
        entry = {"overlays": overlays, "created_at": now, "updated_at": now}
        store["profiles"][name] = entry
        return _summary(name, entry, store_path)


def _lock_entries(project_path, lock_file):
    lock_file = lock_file or os.path.join(project_path, "spec", "overlay-manifest.lock")
    try:
        with open(lock_file, "r", encoding="utf-8") as fh:
            lock = json.load(fh)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        lock = None
    lock_overlays = lock.get("overlays") if isinstance(lock, dict) else None
    if not isinstance(lock_overlays, list) or not lock_overlays:
        raise ProfileError(
            "No current composition to capture: no readable overlay lock at "
            f"{lock_file}. Compose first, then save.",
            exit_code=1,
        )

    cached = {}
    ordered_raw = []
    for overlay in lock_overlays:
        if not isinstance(overlay, dict):
            continue
        source = overlay.get("source_path")
        if not isinstance(source, str) or not source:
            continue
        ordered_raw.append(source)
        ov_name = overlay.get("name")
        ov_version = overlay.get("version")
        cached[source] = (
            ov_name if isinstance(ov_name, str) else None,
            ov_version if isinstance(ov_version, str) else None,
        )
    if not ordered_raw:
        raise ProfileError(
            "No current composition to capture: the overlay lock at "
            f"{lock_file} lists no source paths. Compose first, then save.",
            exit_code=1,
        )

    cwd = os.getcwd()
    paths = dedup_paths([normalize_path(p, cwd) for p in ordered_raw])

    by_norm = {}
    for raw in ordered_raw:
        by_norm.setdefault(normalize_path(raw, cwd), cached[raw])
    return paths, by_norm


def main() -> None:
    """Read-only CLI entry point: ``--list`` / ``--inspect`` / ``--resolve``."""
    parser = argparse.ArgumentParser(
        prog="profiles.py",
        description="Read-only overlay-profile inspection (no mutation verbs).",
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--list", action="store_true", help="List profile names")
    group.add_argument("--inspect", metavar="NAME", help="Inspect one profile")
    group.add_argument(
        "--resolve",
        metavar="NAME",
        help="Print ordered paths + stale list as JSON (composer.py helper)",
    )
    parser.add_argument(
        "--format", choices=["text", "json"], default="text", help="Output format"
    )
    args = parser.parse_args()

    try:
        if args.list:
            names = list_profiles()
            if args.format == "json":
                print(json.dumps({"profiles": names}))
            elif names:
                print("\n".join(names))
            else:
                print("No profiles are defined yet.")
        elif args.inspect is not None:
            result = inspect_profile(args.inspect)
            if args.format == "json":
                print(json.dumps(result, indent=2))
            else:
                print(f"Profile '{result['name']}':")
                for record in result["overlays"]:
                    if record["stale"]:
                        print(f"  {record['path']} -- {record['annotation']}")
                    else:
                        print(
                            f"  {record['path']} -- {record['resolved_name']} "
                            f"v{record['resolved_version']}"
                        )
        else:
            result = resolve_profile(args.resolve)
            if result.unknown:
                err = _unknown_profile_error(
                    args.resolve, list_profiles()
                )
                raise ProfileError(err["json"]["message"], exit_code=1)
            print(
                json.dumps(
                    {
                        "ordered_paths": result.ordered_paths,
                        "stale": [
                            {"path": s.path, "reason": s.reason}
                            for s in result.stale
                        ],
                    }
                )
            )
    except ProfileError as exc:
        if args.format == "json":
            print(json.dumps({"status": "error", "message": exc.message}))
        else:
            print(exc.message, file=sys.stderr)
        sys.exit(exc.exit_code)


if __name__ == "__main__":
    main()
