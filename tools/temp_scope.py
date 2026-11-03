"""Owned, same-run temporary scopes with a durable append-only removal ledger.

Protected names are specific markers: ``.git``, ``.rp-evidence``,
``.rp-checkpoint``, ``.rp-backup``, the ledger basename, ``CHECKPOINT*.md``,
``AUTHORIZATION.json`` and ``*.patch``. Generic words such as ``backup`` and
``checkpoint`` are ordinary directory names. Only an entry that is a symlink
this scope registered, with the registered identity and target, is exempt from
the ``.git`` marker; a real ``.git`` directory or file is always refused.

A scope may seal a subtree it has just filled with copies
(``seal_copied_tree``). Sealing records the ``(dev, ino, type)`` of every entry
in the subtree, through directory file descriptors. Only an entry that still
has its sealed identity is exempt from the name markers other than ``.git``,
because a copy of a subject's tree legitimately holds files with those names.
An entry that was moved or created in the subtree after the seal is not
sealed, so the markers apply to it. The link-count, device, owner,
special-file and symlink checks apply to sealed entries as to every other
entry, and no entry may be the live ledger, the ledger's directory or the root.

Removal never uses a path string below the root and never calls
``shutil.rmtree``. The root and the scope are opened with
``O_DIRECTORY|O_NOFOLLOW`` and checked by ``fstat``. The scope is walked
through directory descriptors only, building an inventory of
``{relpath: (dev, ino, type)}``. After the intent record is durable, entries
are removed in post-order through the same descriptors, and each entry is
re-checked against the inventory immediately before ``unlink``/``rmdir`` with
``dir_fd``. Any mismatch stops the removal with a ``partial`` record; an entry
that is not in the inventory is never removed, and ``rmdir`` cannot remove a
directory that has gained one.

RESIDUALS the founder must accept. Each assumes another process of the same
uid acting inside the scope while it is open or being closed. Removal follows
the verified directories by descriptor. If another process moves the verified
scope, or a verified sub-directory after the walk has entered it, out of the
root, the verified entries are removed at their new location, and the close is
then recorded as ``partial``. Only entries matching the inventory's
``(dev, ino, type)`` are removed, and residual 1 applies there too.
The default state base is owned by this uid and not writable by others; a
swap inside its verified private chain therefore requires the same uid and
belongs to this residual class.

1. Single-name swap. Between the final ``stat`` of one name and the ``unlink``
   or ``rmdir`` of that name, that name can be swapped. POSIX has no
   compare-and-unlink, so this cannot be closed. The effect is bounded to that
   one name: any non-directory entry (regular file, symlink, FIFO, socket) may
   be unlinked (a symlink is never followed), and a directory is removed only
   if it is empty. A regular file is pinned by descriptor first. When the
   removed file's verified object is found to survive under the owned root, the
   ledger records ``remove-with-residual`` naming the path. That detection is
   best effort: it does not see a displaced original that went outside the
   root, and it does not cover symlinks or directories. It can also fire
   conservatively, when the verified file gained another link under the root.
   ``unchecked_files > 0`` in the ledger means a residual cannot be ruled out
   for those files; it also counts descriptor-path (``F_GETPATH``) failures. A
   pin that fails with an error proving a swap (ELOOP, ENXIO, EOPNOTSUPP,
   ENOENT) stops the close with ``partial``; only other failures, such as
   EACCES, are counted as unchecked.
2. Pre-seal window. Anything that another process moves into the copied view
   while the view is being built, before ``seal_copied_tree`` runs, is sealed
   with the copies, is exempt from the name markers, and is removed.
3. Content before verification. Plain content that another process places in
   the live private scope before the verification walk is inventoried and
   removed. Only the protected markers, the ledger and non-regular or linked
   entries are refused.
4. Git's own unlinks. Git removes its own lock and temporary files inside the
   scratch and inside repositories. That is outside the control of this
   module.

The ledger holds counts and a digest of the inventory. The full path list is
written to a per-scope inventory file beside the ledger, and only when a
removal is refused or interrupted.
"""
from __future__ import annotations

import errno
import hashlib
import json
import logging
import os
import stat
import tempfile
import time
import uuid
from pathlib import Path

try:
    import fcntl as _fcntl
except ImportError:  # not every platform has it
    _fcntl = None

from errors import HxError

MARKER = ".rp-temp-scope.json"
PROTECTED_NAMES = frozenset({".git", ".rp-evidence", ".rp-checkpoint", ".rp-backup"})
SWAP_ERRNOS = frozenset(getattr(errno, name) for name in ("ELOOP", "ENXIO", "EOPNOTSUPP", "ENOENT")
                        if hasattr(errno, name))
DIRECTORY_FLAGS = (os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
                   | getattr(os, "O_CLOEXEC", 0))
log = logging.getLogger(__name__)
_REMOVAL_FLAG_SCAN_LIMIT = 10_000


class _UnclosedScopes(list):
    """List result with the number of malformed ledger lines encountered."""

    def __init__(self, values=(), *, malformed_count=0):
        super().__init__(values)
        self.malformed_count = malformed_count


def unclosed_scopes(ledger_path) -> list[dict]:
    """Read the ledger and return each scope whose last event is not ``remove``.

    Only the literal ``remove`` event is treated as a successful terminal event;
    outcomes such as ``remove-with-residual`` remain visible for review.
    This deliberately opens only the ledger. Malformed lines are skipped and
    counted on the returned list's ``malformed_count`` attribute; no scope path
    from a record is inspected or acted on.
    """
    latest = {}
    malformed = 0
    with open(ledger_path, "rb") as ledger:
        for line in ledger:
            try:
                record = json.loads(line.decode("utf-8", errors="strict"))
                if (not isinstance(record, dict) or not isinstance(record.get("event"), str)
                        or any(key in record and record[key] is not None
                               and not isinstance(record[key], str) for key in ("run_id", "path"))):
                    raise ValueError("not a lifecycle record")
            except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
                malformed += 1
                continue
            run_id = record.get("run_id")
            path = record.get("path")
            if run_id is None and path is None:
                continue
            # Constructor failure can be logged before run_id is attached. Use
            # the path as the stable key for both that event and later events.
            key = path if path is not None else ("run_id", run_id)
            latest[key] = record
    open_scopes = [
        {"path": record.get("path"), "run_id": record.get("run_id"),
         "last_event": record.get("event"), "outcome": record.get("outcome"),
         "reason": record.get("reason")}
        for record in latest.values() if record.get("event") != "remove"
    ]
    return _UnclosedScopes(open_scopes, malformed_count=malformed)


class TempScopeRefused(RuntimeError):
    """Scope creation or cleanup could not prove all required conditions."""


class WrittenScopeNotClosed(HxError):
    """The data was written, but its temporary scope could not be closed or recorded."""

    code = "HX_WRITTEN_SCOPE_NOT_CLOSED"


def _remove_entry(name, dir_fd, is_dir):
    """The one deletion; tests replace this hook. ``name`` is relative to ``dir_fd``."""
    if is_dir:
        os.rmdir(name, dir_fd=dir_fd)
    else:
        os.unlink(name, dir_fd=dir_fd)


def _fd_removal_supported():
    """True when the platform offers every descriptor-relative call removal needs."""
    named = lambda group: {function.__name__ for function in group}
    return ({"unlink", "rmdir", "stat", "open", "readlink"} <= named(os.supports_dir_fd)
            and "scandir" in named(os.supports_fd) and "stat" in named(os.supports_follow_symlinks))


def _fd_location(descriptor):
    """The path the kernel reports for an open descriptor, or None when it has none."""
    getpath = getattr(_fcntl, "F_GETPATH", None) if _fcntl is not None else None
    try:
        if getpath is not None:
            return os.path.realpath(os.fsdecode(_fcntl.fcntl(descriptor, getpath, b"\0" * 1024)).rstrip("\0"))
        return os.path.realpath(os.readlink(f"/proc/self/fd/{descriptor}"))
    except OSError:
        return None


def _kind(mode):
    return ("symlink" if stat.S_ISLNK(mode) else "directory" if stat.S_ISDIR(mode)
            else "file" if stat.S_ISREG(mode) else "special")


def _removal_flag_reason(scope: Path, reason: str, relative: str | None = None) -> str:
    """Name a removal-blocking BSD flag when a failed close left one in scope."""
    blocking = ("UF_IMMUTABLE", "UF_APPEND", "UF_NOUNLINK", "SF_IMMUTABLE",
                "SF_APPEND", "SF_NOUNLINK")
    values = [(name, getattr(stat, name, 0)) for name in blocking]
    if (not any(value for _name, value in values)
            or not any(token in reason.upper() for token in ("EPERM", "OPERATION NOT PERMITTED"))):
        return reason
    if relative is not None:
        parts = Path(relative).parts
        candidate_names = [str(Path(*parts[:index])) for index in range(len(parts), 0, -1)]
        candidate_names.append(".")
        candidates = [(name, scope if name == "." else scope / name) for name in candidate_names]
    else:
        candidates = []
    if candidates:
        for name, path in candidates:
            try:
                flags = getattr(path.lstat(), "st_flags", 0)
            except OSError:
                continue
            for flag_name, value in values:
                if value and flags & value:
                    return f"{reason}; removal-blocking flag {flag_name} on entry {name}"
        return reason

    # os.walk does not follow links it encounters, but it does follow a
    # symlink supplied as its top-level path. Check the top without following
    # it before starting the fallback scan.
    try:
        top = scope.lstat()
        if stat.S_ISLNK(top.st_mode) or not stat.S_ISDIR(top.st_mode):
            return reason
        examined = 0
        for directory, directories, files in os.walk(scope, followlinks=False):
            for name in [".", *directories, *files]:
                if examined >= _REMOVAL_FLAG_SCAN_LIMIT:
                    return f"{reason}; removal flag scan truncated after {_REMOVAL_FLAG_SCAN_LIMIT} entries"
                examined += 1
                path = Path(directory) if name == "." else Path(directory) / name
                entry = "." if path == scope else str(path.relative_to(scope))
                try:
                    flags = getattr(path.lstat(), "st_flags", 0)
                except OSError:
                    continue
                for flag_name, value in values:
                    if value and flags & value:
                        return f"{reason}; removal-blocking flag {flag_name} on entry {entry}"
    except OSError:
        pass
    return reason


def resolve_scope_location(root=None, ledger=None):
    """Choose the declared pair or a per-user default; never join half-pairs.

    ``RP_TEMP_DEFAULT=0`` restores the former declare-or-refuse behavior. The
    default never uses the system temporary directory or removes old scopes.
    """
    root_value = root if root is not None else os.environ.get("RP_TEMP_ROOT")
    ledger_value = ledger if ledger is not None else os.environ.get("RP_TEMP_LEDGER")
    if (root_value is None) != (ledger_value is None):
        missing = "RP_TEMP_LEDGER" if root_value is not None else "RP_TEMP_ROOT"
        refusal = TempScopeRefused(
            f"{missing} is missing; declare both RP_TEMP_ROOT and RP_TEMP_LEDGER, or neither")
        refusal.ledger = ledger_value
        raise refusal
    if root_value is not None:
        return root_value, ledger_value, "declared"
    if os.environ.get("RP_TEMP_DEFAULT") == "0":
        raise TempScopeRefused("no temporary root was declared")
    xdg_state = os.environ.get("XDG_STATE_HOME")
    if xdg_state:
        base = Path(xdg_state)
        if not base.is_absolute():
            raise TempScopeRefused("XDG_STATE_HOME must be absolute")
    else:
        try:
            base = Path.home() / ".local" / "state"
        except (OSError, RuntimeError) as exc:
            raise TempScopeRefused(f"home directory cannot be resolved: {exc}") from exc
        if not base.is_absolute():
            raise TempScopeRefused("home directory must be absolute")
    directory = Path(os.path.realpath(base)) / "runtime-pack" / "temp"
    return directory / "scopes", directory / "ledger.jsonl", "default"


def _check_state_base(base):
    """Return a descriptor for an owned base; create missing parts only by descriptor."""
    def check_base(info):
        if not stat.S_ISDIR(info.st_mode):
            raise TempScopeRefused(f"default state base {base} is not a real directory")
        if info.st_uid != os.getuid():
            raise TempScopeRefused(f"default state base {base} is not owned by the current uid")
        if info.st_mode & 0o022:
            raise TempScopeRefused(f"default state base {base} is group- or other-writable")

    def check_ancestor(ancestor, info):
        if not stat.S_ISDIR(info.st_mode):
            raise TempScopeRefused(f"default state ancestor {ancestor} is not a real directory")
        if info.st_uid not in (0, os.getuid()):
            raise TempScopeRefused(f"default state ancestor {ancestor} is not owned by root or the current uid")
        if info.st_mode & 0o022 and not info.st_mode & stat.S_ISVTX:
            raise TempScopeRefused(f"default state ancestor {ancestor} is writable without sticky bit")

    def check_existing(path, info):
        if path == base:
            check_base(info)
        else:
            check_ancestor(path, info)

    def inspect(path, *, allow_missing=False):
        kind = "base" if path == base else "ancestor"
        try:
            return path.lstat()
        except FileNotFoundError:
            if allow_missing:
                return None
            raise TempScopeRefused(f"default state {kind} {path} does not exist") from None
        except OSError as exc:
            raise TempScopeRefused(f"default state {kind} {path} cannot be inspected: {exc}") from exc

    missing = []
    anchor = base
    while (anchor_info := inspect(anchor, allow_missing=True)) is None:
        missing.append(anchor.name)
        anchor = anchor.parent
    check_existing(anchor, anchor_info)
    for ancestor in anchor.parents:
        check_ancestor(ancestor, inspect(ancestor))
    try:
        descriptor = os.open(anchor, DIRECTORY_FLAGS)
    except OSError as exc:
        raise TempScopeRefused(f"default state directory {anchor} cannot be opened: {exc}") from exc
    try:
        info = os.fstat(descriptor)
        if (info.st_dev, info.st_ino) != (anchor_info.st_dev, anchor_info.st_ino):
            raise TempScopeRefused(f"default state directory {anchor} changed while it was opened")
        check_existing(anchor, info)
        path = anchor
        for name in reversed(missing):
            path = path / name
            try:
                os.mkdir(name, 0o700, dir_fd=descriptor)
            except FileExistsError:
                pass
            except OSError as exc:
                raise TempScopeRefused(f"default state directory {path} cannot be created: {exc}") from exc
            try:
                child = os.open(name, DIRECTORY_FLAGS, dir_fd=descriptor)
            except OSError as exc:
                raise TempScopeRefused(f"default state directory {path} is not a real directory: {exc}") from exc
            parent = descriptor
            descriptor = child
            os.close(parent)
            info = os.fstat(descriptor)
            if not stat.S_ISDIR(info.st_mode):
                raise TempScopeRefused(f"default state directory {path} is not a real directory")
            if info.st_uid != os.getuid():
                raise TempScopeRefused(f"default state directory {path} is not owned by the current uid")
            if info.st_mode & 0o022:
                raise TempScopeRefused(f"default state directory {path} is group- or other-writable")
        check_base(info)
        base_info = inspect(base)
        check_base(base_info)
        if (base_info.st_dev, base_info.st_ino) != (info.st_dev, info.st_ino):
            raise TempScopeRefused(f"default state base {base} changed after it was opened")
        for ancestor in base.parents:
            check_ancestor(ancestor, inspect(ancestor))
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


def _open_default_chain(root):
    """Open the base and private components without following component links."""
    base = root.parent.parent.parent
    descriptor = _check_state_base(base)
    try:
        path = base
        for name in ("runtime-pack", "temp", "scopes"):
            path = path / name
            try:
                os.mkdir(name, 0o700, dir_fd=descriptor)
            except FileExistsError:
                pass
            except OSError as exc:
                raise TempScopeRefused(f"default temporary directory {path} cannot be created: {exc}") from exc
            try:
                child = os.open(name, DIRECTORY_FLAGS, dir_fd=descriptor)
            except OSError as exc:
                raise TempScopeRefused(f"default temporary directory {path} is not a real directory: {exc}") from exc
            parent = descriptor
            descriptor = child
            os.close(parent)
            info = os.fstat(descriptor)
            if not stat.S_ISDIR(info.st_mode):
                raise TempScopeRefused(f"default temporary directory {path} is not a real directory")
            if info.st_uid != os.getuid():
                raise TempScopeRefused(f"default temporary directory {path} is not owned by the current uid")
            if info.st_mode & 0o077:
                raise TempScopeRefused(f"default temporary directory {path} has group or other permissions")
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


def _prepare_default_root(root):
    os.close(_open_default_chain(root))


def _create_default_scope(root, prefix, ledger, run_id):
    """Create under the verified root descriptor and pin the new leaf identity."""
    if os.sep in prefix or (os.altsep and os.altsep in prefix):
        raise TempScopeRefused("temporary scope prefix must be a single name")
    descriptor = _open_default_chain(root)
    created = None
    try:
        identity = os.fstat(descriptor)
        for _ in range(100):
            name = prefix + uuid.uuid4().hex
            candidate = root / name
            try:
                os.mkdir(name, 0o700, dir_fd=descriptor)
                created = candidate
                break
            except FileExistsError:
                continue
        else:
            raise TempScopeRefused("could not choose an unused temporary scope name")
        try:
            leaf_fd = os.open(name, DIRECTORY_FLAGS, dir_fd=descriptor)
        except OSError as exc:
            raise TempScopeRefused(f"default temporary scope {root / name} cannot be opened: {exc}") from exc
        try:
            leaf = os.fstat(leaf_fd)
            if (not stat.S_ISDIR(leaf.st_mode) or leaf.st_uid != os.getuid()
                    or leaf.st_mode & 0o077):
                raise TempScopeRefused(f"default temporary scope {root / name} is unsafe")
            leaf_identity = (leaf.st_dev, leaf.st_ino)
        finally:
            os.close(leaf_fd)
        path = root / name
        _, current = _root_path(root)
        if current != (identity.st_dev, identity.st_ino):
            raise TempScopeRefused("default temporary root changed during scope creation")
        closing_descriptor = descriptor
        descriptor = None
        os.close(closing_descriptor)
        return path, leaf_identity
    except BaseException as exc:
        if created is not None:
            try:
                _prepare_default_root(root)
                _check_default_ledger(ledger)
                _append(ledger, {"event": "partial", "time": time.time(), "path": str(created),
                                 "run_id": run_id, "outcome": "creation-incomplete",
                                 "reason": f"{type(exc).__name__}: {exc}"}, private=True)
            except BaseException:
                log.exception("default temporary scope creation left an unrecorded orphan: %s", created)
        raise
    finally:
        if descriptor is not None:
            try:
                os.close(descriptor)
            except OSError:
                log.exception("could not close default temporary root descriptor")


def _check_default_ledger(ledger):
    """Reject unsafe existing ledgers before creating a scope or writing a record."""
    try:
        info = ledger.lstat()
    except FileNotFoundError:
        return
    except OSError as exc:
        raise TempScopeRefused(f"default temporary ledger {ledger} cannot be inspected: {exc}") from exc
    if not stat.S_ISREG(info.st_mode):
        raise TempScopeRefused(f"default temporary ledger {ledger} is not a regular file")
    if info.st_uid != os.getuid():
        raise TempScopeRefused(f"default temporary ledger {ledger} is not owned by the current uid")
    if info.st_mode & 0o077:
        raise TempScopeRefused(f"default temporary ledger {ledger} has group or other permissions")


def _root_path(root):
    if not root:
        raise TempScopeRefused("no temporary root was declared")
    path = Path(root)
    if not path.is_absolute():
        raise TempScopeRefused("temporary root path must be absolute")
    try:
        info = path.lstat()
    except OSError as exc:
        raise TempScopeRefused(f"temporary root cannot be inspected: {exc}") from exc
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise TempScopeRefused("temporary root must be a real directory, not a symlink")
    if info.st_uid != os.getuid():
        raise TempScopeRefused("temporary root is not owned by the current uid")
    if info.st_mode & 0o022:
        raise TempScopeRefused("temporary root is group- or world-writable")
    return path, (info.st_dev, info.st_ino)


def _sync(fd):
    full = getattr(_fcntl, "F_FULLFSYNC", None) if _fcntl is not None else None
    if full is not None:
        try:
            _fcntl.fcntl(fd, full)
            return
        except OSError:
            pass
    os.fsync(fd)


def _append(ledger: Path, record: dict, *, private=False) -> None:
    line = (json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n").encode()
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    existed = ledger.exists()
    fd = os.open(ledger, flags, 0o600)
    try:
        if private:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise TempScopeRefused(f"default temporary ledger {ledger} is not a regular file")
            if info.st_uid != os.getuid():
                raise TempScopeRefused(f"default temporary ledger {ledger} is not owned by the current uid")
            if info.st_mode & 0o077:
                raise TempScopeRefused(f"default temporary ledger {ledger} has group or other permissions")
        if os.write(fd, line) != len(line):
            raise OSError("short append to temporary ledger")
        _sync(fd)
    finally:
        os.close(fd)
    if not existed:
        directory = os.open(ledger.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            _sync(directory)
        finally:
            os.close(directory)


class OwnedTempScope:
    """A verified temporary scope; ``close`` records intent before fd-relative removal."""

    def __init__(self, root=None, ledger=None, *, prefix="rp-temp-"):
        ledger_value = None
        source = "declared"
        try:
            root_value, ledger_value, source = resolve_scope_location(root, ledger)
            if source == "default":
                _prepare_default_root(root_value)
                _check_default_ledger(ledger_value)
            self.root, self.root_identity = _root_path(root_value)
        except TempScopeRefused as exc:
            if ledger_value is None:
                ledger_value = getattr(exc, "ledger", None)
            if ledger_value and Path(ledger_value).is_absolute():
                try:
                    if source == "default":
                        _prepare_default_root(Path(ledger_value).parent / "scopes")
                        _check_default_ledger(Path(ledger_value))
                    record = {"event": "refused", "time": time.time(),
                              "outcome": "scope-not-created", "reason": str(exc)}
                    if source == "default":
                        _append(Path(ledger_value), record, private=True)
                    else:
                        _append(Path(ledger_value), record)
                except (OSError, TempScopeRefused):
                    log.exception("could not record temporary scope refusal")
            raise
        self.ledger = Path(ledger_value)
        if not ledger_value:
            raise TempScopeRefused("no temporary ledger was declared")
        if not self.ledger.is_absolute():
            raise TempScopeRefused("temporary ledger path must be absolute")
        self.scope_source = source
        self.pid = os.getpid()
        self.run_id = str(uuid.uuid4())
        self.created_at = time.time()
        if source == "default":
            self.path, created_identity = _create_default_scope(self.root, prefix, self.ledger, self.run_id)
        else:
            self.path = Path(tempfile.mkdtemp(dir=self.root, prefix=prefix))
        try:
            self.closed = False
            self._refusal_recorded = False
            self.ledger_identity = None
            self._registered_symlinks = {}
            self._sealed = {}
            self._rows = []
            self._rows_complete = False
            self._inventory_file = None
            self._residuals = []
            self._unchecked = 0
            self._root_location = None
            self.identity = self._identity(self.path)
        except BaseException as exc:
            try:
                self._event("partial", path=str(self.path), run_id=self.run_id,
                            outcome="creation-incomplete",
                            reason=f"{type(exc).__name__}: {exc}")
            except BaseException:
                log.exception("temporary scope creation left an unrecorded orphan: %s", self.path)
            raise
        marker = {"dev": self.identity[0], "ino": self.identity[1], "pid": self.pid,
                  "run_id": self.run_id, "created_at": self.created_at}
        try:
            if source == "default" and self.identity != created_identity:
                raise TempScopeRefused(f"default temporary scope identity changed before marker: {self.path}")
            (self.path / MARKER).write_text(json.dumps(marker, sort_keys=True), encoding="utf-8")
            self._event("create", path=str(self.path), pid=self.pid, run_id=self.run_id,
                        dev=self.identity[0], ino=self.identity[1], created_at=self.created_at,
                        scope_source=self.scope_source)
            ledger_info = os.stat(self.ledger)
            self.ledger_identity = (ledger_info.st_dev, ledger_info.st_ino)
        except BaseException as exc:
            cleanup_interrupt = None
            try:
                self._event("partial", path=str(self.path), run_id=self.run_id,
                            outcome="creation-incomplete",
                            reason=f"{type(exc).__name__}: {exc}")
            except BaseException as record_exc:
                if not isinstance(record_exc, Exception) and cleanup_interrupt is None:
                    cleanup_interrupt = record_exc
                log.exception("temporary scope creation left an unrecorded orphan: %s", self.path)
            # `mkdtemp` has already created an owned directory, even though the
            # constructor did not finish returning its handle. Attempt the same
            # guarded close path so a marker/ledger initialization failure is
            # visible as refused or partial rather than silently abandoned.
            try:
                self.close_leaving_residue()
            except BaseException as close_exc:
                if not isinstance(close_exc, Exception) and cleanup_interrupt is None:
                    cleanup_interrupt = close_exc
                log.exception("could not close an incompletely initialized temporary scope: %s", self.path)
            if cleanup_interrupt is not None:
                raise cleanup_interrupt from exc
            if isinstance(exc, KeyboardInterrupt):
                raise
            raise TempScopeRefused(f"temporary scope creation failed; inspect {self.path}: {exc}") from exc

    @staticmethod
    def _identity(path):
        info = path.lstat()
        return info.st_dev, info.st_ino

    def _event(self, event, **data):
        record = {"event": event, "time": time.time(), **data}
        if self.scope_source == "default":
            _prepare_default_root(self.root)
            _check_default_ledger(self.ledger)
            _append(self.ledger, record, private=True)
        else:
            _append(self.ledger, record)

    def record_event(self, event, **data):
        """Append a caller-specific lifecycle event to this scope's ledger."""
        self._event(event, path=str(self.path), pid=self.pid, run_id=self.run_id, **data)

    def _scope_parts(self, path, what):
        """The scope-relative parts of ``path``, lexically, with no ``..``."""
        path = Path(path)
        absolute = path if path.is_absolute() else self.path / path
        if ".." in absolute.parts:
            raise TempScopeRefused(f"only an entry inside this scope can be registered as {what}")
        try:
            parts = absolute.relative_to(self.path).parts
        except ValueError as exc:
            raise TempScopeRefused(f"only an entry inside this scope can be registered as {what}") from exc
        if not parts:
            raise TempScopeRefused(f"the scope itself cannot be registered as {what}")
        return parts

    def _locate(self, path, what):
        """The scope-relative path of an existing entry, reached without a link or a ``..``."""
        parts = self._scope_parts(path, what)
        try:
            if self._identity(self.path) != self.identity:
                raise TempScopeRefused("scope path identity changed")
            current = self.path
            for index, part in enumerate(parts):
                current = current / part
                info = current.lstat()
                if index < len(parts) - 1 and stat.S_ISLNK(info.st_mode):
                    raise TempScopeRefused(f"registration path passes through a symlink: {part}")
        except OSError as exc:
            raise TempScopeRefused(f"only an existing entry inside this scope can be registered as {what}") from exc
        return Path(*parts), info

    def register_symlink(self, path):
        """Register a symlink created by this scope so close may unlink it safely."""
        relative, info = self._locate(path, "a symlink")
        if not stat.S_ISLNK(info.st_mode):
            raise TempScopeRefused("only an existing symlink inside this scope can be registered")
        target = os.readlink(self.path / relative)
        self._registered_symlinks[str(relative)] = (info.st_dev, info.st_ino, target)
        self._event("symlink-registered", path=str(self.path), pid=self.pid, run_id=self.run_id,
                    link=str(relative), target=target,
                    dev=info.st_dev, ino=info.st_ino)

    def _open_scope(self):
        """Open the root and the scope by descriptor and check what each one is."""
        root_fd = scope_fd = None
        try:
            root_fd = os.open(self.root, DIRECTORY_FLAGS)
            root = os.fstat(root_fd)
            if ((root.st_dev, root.st_ino) != self.root_identity or not stat.S_ISDIR(root.st_mode)):
                raise TempScopeRefused("declared root identity changed")
            if root.st_uid != os.getuid() or root.st_mode & 0o022:
                raise TempScopeRefused("declared root owner or mode changed")
            scope_fd = os.open(self.path.name, DIRECTORY_FLAGS, dir_fd=root_fd)
            scope = os.fstat(scope_fd)
            if (scope.st_dev, scope.st_ino) != self.identity or not stat.S_ISDIR(scope.st_mode):
                raise TempScopeRefused("scope path identity changed")
            if scope.st_uid != os.getuid():
                raise TempScopeRefused("scope is not owned by the current uid")
            return root_fd, scope_fd
        except BaseException:
            for descriptor in (scope_fd, root_fd):
                if descriptor is not None:
                    os.close(descriptor)
            raise

    def _read_marker(self, scope_fd):
        if not stat.S_ISREG(os.stat(MARKER, dir_fd=scope_fd, follow_symlinks=False).st_mode):
            raise TempScopeRefused("scope marker is not a regular file")
        descriptor = os.open(MARKER, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                             | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0), dir_fd=scope_fd)
        try:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise TempScopeRefused("scope marker is not a regular file")
            with os.fdopen(descriptor, encoding="utf-8", closefd=False) as handle:
                return json.loads(handle.read())
        finally:
            os.close(descriptor)

    def _scan(self, directory_fd, prefix, visit, children=None):
        """Walk below a directory descriptor; every name is reached relative to its parent's descriptor."""
        try:
            names = sorted(entry.name for entry in os.scandir(directory_fd))
        except OSError as exc:
            raise TempScopeRefused(f"scope walk could not inspect {prefix or 'the scope'}: {exc}") from exc
        if children is not None:
            children[prefix] = names
        for name in names:
            relative = f"{prefix}/{name}" if prefix else name
            try:
                info = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
            except OSError as exc:
                raise TempScopeRefused(f"scope walk could not inspect {relative}: {exc}") from exc
            visit(relative, name, info, directory_fd)
            if stat.S_ISDIR(info.st_mode):
                try:
                    child = os.open(name, DIRECTORY_FLAGS, dir_fd=directory_fd)
                except OSError as exc:
                    raise TempScopeRefused(f"scope walk could not open {relative}: {exc}") from exc
                try:
                    opened = os.fstat(child)
                    if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
                        raise TempScopeRefused(f"directory changed while it was opened: {relative}")
                    self._scan(child, relative, visit, children)
                finally:
                    os.close(child)

    def seal_copied_tree(self, path):
        """Record the identity of every entry in a subtree this scope has just filled with copies."""
        parts = self._scope_parts(path, "a copied tree")
        root_fd, scope_fd = self._open_scope()
        descriptors = [root_fd, scope_fd]
        sealed = {}
        try:
            current, name = scope_fd, ""
            for part in parts:
                name = f"{name}/{part}" if name else part
                try:
                    current = os.open(part, DIRECTORY_FLAGS, dir_fd=current)
                except OSError as exc:
                    raise TempScopeRefused(f"copied tree cannot be opened: {name}: {exc}") from exc
                descriptors.append(current)
            info = os.fstat(current)
            if info.st_dev != self.identity[0]:
                raise TempScopeRefused("copied tree root is on a different filesystem")
            sealed[name] = (info.st_dev, info.st_ino, "directory")

            def record(relative, entry_name, entry, directory_fd):
                sealed[relative] = (entry.st_dev, entry.st_ino, _kind(entry.st_mode))

            self._scan(current, name, record)
        finally:
            for descriptor in reversed(descriptors):
                os.close(descriptor)
        self._sealed.update(sealed)
        digest = hashlib.sha256(json.dumps(sorted(sealed.items()), separators=(",", ":")).encode()).hexdigest()
        self._event("tree-sealed", path=str(self.path), pid=self.pid, run_id=self.run_id,
                    tree=name, entries=len(sealed), digest=digest)

    def _verify(self, scope_fd):
        self._rows, self._rows_complete = [], False
        marker = self._read_marker(scope_fd)
        if (marker.get("pid"), marker.get("run_id"), marker.get("dev"), marker.get("ino")) != (
                self.pid, self.run_id, *self.identity):
            raise TempScopeRefused("scope marker does not match this run")
        if os.getpid() != self.pid:
            raise TempScopeRefused("cleanup is running in a different pid")
        try:
            ledger_now = os.stat(self.ledger)
            ledger_directory = os.stat(self.ledger.parent)
        except OSError as exc:
            raise TempScopeRefused(f"the ledger cannot be inspected: {exc}") from exc
        if self.ledger_identity is None or (ledger_now.st_dev, ledger_now.st_ino) != self.ledger_identity:
            raise TempScopeRefused("the ledger identity changed")
        unremovable = {self.ledger_identity, self.root_identity,
                       (ledger_directory.st_dev, ledger_directory.st_ino)}
        marker_names = {one.casefold() for one in PROTECTED_NAMES} | {self.ledger.name.casefold()}
        totals = {"files": 0, "bytes": 0}
        identities = {}

        def check(relative, name, info, directory_fd):
            folded = name.casefold()
            kind = _kind(info.st_mode)
            identity = (info.st_dev, info.st_ino)
            if identity in unremovable:
                raise TempScopeRefused(f"entry is the live ledger, its directory or the root: {name}")
            registered = self._registered_symlinks.get(relative)
            sealed = self._sealed.get(relative) == (*identity, kind)
            if folded == ".git":
                if not (kind == "symlink"
                        and registered == (*identity, os.readlink(name, dir_fd=directory_fd))):
                    raise TempScopeRefused(f"protected marker found: {name}")
            elif not sealed and (
                    folded in marker_names or folded == "authorization.json"
                    or (folded.startswith("checkpoint") and folded.endswith(".md"))
                    or folded.endswith(".patch")):
                raise TempScopeRefused(f"protected marker found: {name}")
            if info.st_uid != os.getuid():
                raise TempScopeRefused(f"entry has foreign owner: {name}")
            if info.st_dev != self.identity[0]:
                raise TempScopeRefused(f"entry is on a different filesystem: {name}")
            if kind == "symlink":
                if not registered or registered != (*identity, os.readlink(name, dir_fd=directory_fd)):
                    raise TempScopeRefused(f"unregistered symlink found: {name}")
            elif kind == "file":
                if info.st_nlink > 1:
                    raise TempScopeRefused(f"hard-linked file found: {name}")
                totals["files"] += 1
                totals["bytes"] += info.st_size
            elif kind != "directory":
                raise TempScopeRefused(f"special file found: {name}")
            identities[relative] = (*identity, kind)
            self._rows.append({"path": relative, "bytes": info.st_size if kind == "file" else 0, "type": kind})

        children = {}
        self._scan(scope_fd, "", check, children)
        self._rows_complete = True
        self._rows.sort(key=lambda row: row["path"])
        digest = hashlib.sha256(json.dumps(self._rows, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        summary = {"files": totals["files"], "bytes": totals["bytes"], "entries": len(self._rows), "digest": digest}
        return summary, identities, children

    def _purge(self, root_fd, scope_fd, identities, children):
        """Remove the verified inventory in post-order, re-checking each entry just before it goes."""
        self._purge_directory(scope_fd, "", identities, children)
        named = os.stat(self.path.name, dir_fd=root_fd, follow_symlinks=False)
        held = os.fstat(scope_fd)
        if ((named.st_dev, named.st_ino) != self.identity or (held.st_dev, held.st_ino) != self.identity
                or not stat.S_ISDIR(named.st_mode)):
            raise TempScopeRefused("the scope name no longer refers to the verified directory")
        _remove_entry(self.path.name, root_fd, True)

    def _purge_directory(self, directory_fd, prefix, identities, children):
        names = list(children[prefix])
        if not prefix and MARKER in names:
            names.remove(MARKER)
            names.append(MARKER)
        for name in names:
            relative = f"{prefix}/{name}" if prefix else name
            expected = identities[relative]
            is_directory = expected[2] == "directory"
            self._expect(name, directory_fd, expected, relative)
            held = None
            if is_directory:
                child = os.open(name, DIRECTORY_FLAGS, dir_fd=directory_fd)
                try:
                    opened = os.fstat(child)
                    if (opened.st_dev, opened.st_ino) != expected[:2]:
                        raise TempScopeRefused(f"directory changed after verification: {relative}")
                    self._purge_directory(child, relative, identities, children)
                finally:
                    os.close(child)
                self._expect(name, directory_fd, expected, relative)
            elif expected[2] == "file":
                held = self._hold_file(name, directory_fd, expected, relative)
            try:
                try:
                    _remove_entry(name, directory_fd, is_directory)
                except OSError as exc:
                    refusal = TempScopeRefused(
                        f"removal failed: {type(exc).__name__}: {exc}"
                    )
                    refusal.relative_entry = relative
                    raise refusal from exc
                if held is not None:
                    self._check_survivor(held, relative)
            finally:
                if held is not None:
                    os.close(held)

    def _hold_file(self, name, directory_fd, expected, relative):
        """Pin the verified file by descriptor, so its fate can be read after the removal."""
        try:
            held = os.open(name, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
                           | getattr(os, "O_CLOEXEC", 0), dir_fd=directory_fd)
        except OSError as exc:
            if exc.errno in SWAP_ERRNOS:
                raise TempScopeRefused(f"entry was replaced before it could be pinned: {relative}") from exc
            self._unchecked += 1
            return None
        info = os.fstat(held)
        if (info.st_dev, info.st_ino) != expected[:2]:
            os.close(held)
            raise TempScopeRefused(f"entry changed after verification: {relative}")
        return held

    def _check_survivor(self, held, relative):
        """A removed file with links left that sits under the owned root was not the one removed."""
        if os.fstat(held).st_nlink == 0:
            return
        where = _fd_location(held)
        if where is None or self._root_location is None:
            self._unchecked += 1
            return
        if where == self._root_location or where.startswith(self._root_location + os.sep):
            self._residuals.append({"path": str(self.path / relative), "now_at": where})

    @staticmethod
    def _expect(name, directory_fd, expected, relative):
        info = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
        if (info.st_dev, info.st_ino, _kind(info.st_mode)) != expected:
            raise TempScopeRefused(f"entry changed after verification: {relative}")

    def _save_inventory(self):
        """Write the full path list beside the ledger; only a refusal or interruption needs it."""
        if self._inventory_file is not None or not self._rows:
            return self._inventory_file
        target = self.ledger.with_name(f"{self.ledger.name}.inventory-{self.run_id}.json")
        body = json.dumps({"run_id": self.run_id, "path": str(self.path),
                           "complete": self._rows_complete, "entries": self._rows},
                          sort_keys=True).encode()
        try:
            descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
            try:
                os.write(descriptor, body)
                _sync(descriptor)
            finally:
                os.close(descriptor)
        except OSError:
            log.exception("could not write the temporary scope inventory file")
            return None
        self._inventory_file = str(target)
        return self._inventory_file

    def _record_failure(self, event, outcome, reason):
        extra = {}
        saved = self._save_inventory()
        if saved:
            extra["inventory_file"] = saved
        self._event(event, path=str(self.path), pid=self.pid, run_id=self.run_id,
                    outcome=outcome, reason=reason, **extra)
        self._refusal_recorded = True

    def close(self, *, keep=False):
        if self.closed:
            return
        if keep:
            try:
                self._event("kept", path=str(self.path), pid=self.pid, run_id=self.run_id)
            except OSError as exc:
                self.closed = True
                raise TempScopeRefused(f"could not record kept scope: {exc}") from exc
            self.closed = True
            return
        intent = False
        failure_recorded = False
        descriptors = []
        try:
            if not _fd_removal_supported():
                raise TempScopeRefused("this platform lacks descriptor-relative removal")
            root_fd, scope_fd = self._open_scope()
            descriptors = [scope_fd, root_fd]
            self._residuals, self._unchecked = [], 0
            self._root_location = _fd_location(root_fd)
            inventory, identities, children = self._verify(scope_fd)
            self._event("removing", path=str(self.path), pid=self.pid, run_id=self.run_id,
                        inventory=inventory)
            intent = True
            self._purge(root_fd, scope_fd, identities, children)
            try:
                if self._residuals:
                    self._event("remove-with-residual", path=str(self.path), pid=self.pid,
                                run_id=self.run_id, files=inventory["files"], bytes=inventory["bytes"],
                                inventory=inventory, outcome="removed-with-residual",
                                residual=self._residuals, unchecked_files=self._unchecked)
                else:
                    self._event("remove", path=str(self.path), pid=self.pid, run_id=self.run_id,
                                files=inventory["files"], bytes=inventory["bytes"], inventory=inventory,
                                outcome="removed", unchecked_files=self._unchecked)
            except (OSError, TempScopeRefused) as exc:
                if self.scope_source != "default" and isinstance(exc, TempScopeRefused):
                    raise
                failure_recorded = True
                try:
                    self._event("removed-unrecorded", path=str(self.path), pid=self.pid,
                                run_id=self.run_id, outcome="removed-unrecorded", inventory=inventory)
                except (OSError, TempScopeRefused):
                    log.exception("the scope was removed but its removal could not be recorded: %s", self.path)
                if self.scope_source == "default":
                    reason = (f"removed-unrecorded: scope {self.path} was removed but its terminal "
                              f"ledger record could not be written: {exc}")
                else:
                    reason = ("removed-unrecorded: the scope was removed but the removal "
                              f"could not be recorded: {exc}")
                raise TempScopeRefused(reason) from exc
        except TempScopeRefused as exc:
            plain_reason = str(exc)
            try:
                reason = _removal_flag_reason(self.path, plain_reason, getattr(exc, "relative_entry", None))
            except BaseException:
                if not failure_recorded:
                    try:
                        self._record_failure("partial" if intent else "refused",
                                             "partial-removal" if intent else "left-for-HITL",
                                             plain_reason)
                    except OSError:
                        log.exception("could not record temporary scope refusal")
                raise
            if not failure_recorded:
                try:
                    self._record_failure("partial" if intent else "refused",
                                         "partial-removal" if intent else "left-for-HITL", reason)
                except OSError:
                    log.exception("could not record temporary scope refusal")
            if reason != str(exc):
                raise TempScopeRefused(reason) from exc
            raise
        except Exception as exc:
            plain_reason = f"{type(exc).__name__}: {exc}"
            try:
                reason = _removal_flag_reason(self.path, plain_reason)
            except BaseException:
                try:
                    self._record_failure("partial" if intent else "refused",
                                         "partial-removal" if intent else "left-for-HITL",
                                         plain_reason)
                except OSError:
                    log.exception("could not record temporary scope close failure")
                raise
            try:
                self._record_failure("partial" if intent else "refused",
                                     "partial-removal" if intent else "left-for-HITL",
                                     reason)
            except OSError:
                log.exception("could not record temporary scope close failure")
            raise TempScopeRefused(f"temporary scope close failed: {reason}") from exc
        except BaseException as exc:
            interrupted = f"{type(exc).__name__} during close"
            try:
                self._record_failure("partial" if intent else "refused", "interrupted",
                                     interrupted)
            except OSError:
                log.exception("could not record interrupted temporary scope close")
            try:
                self._event("closing", path=str(self.path), pid=self.pid, run_id=self.run_id,
                            outcome="interrupted")
            except OSError:
                log.exception("could not record interrupted temporary scope close")
            raise
        finally:
            for descriptor in descriptors:
                os.close(descriptor)
            self.closed = True

    def close_leaving_residue(self):
        """Close; a refusal stays recorded and its residue stays, and does not fail the caller.

        Returns the refusal, or None when the scope was removed.
        """
        try:
            self.close()
        except TempScopeRefused as exc:
            log.warning("temporary scope left for review: %s: %s", self.path, exc)
            return exc
        return None

    def close_interrupted(self, **data):
        """Record an interrupted writer and keep the scope; never raises on a ledger failure."""
        try:
            self.record_event("closing", outcome="interrupted", **data)
        except OSError:
            log.exception("could not record interrupted temporary scope")
        try:
            self.close(keep=True)
        except TempScopeRefused:
            log.exception("could not record kept temporary scope")

    def close_after_write(self, written):
        """Close after the caller's data was published; a close failure says so."""
        try:
            self.close()
        except TempScopeRefused as exc:
            raise WrittenScopeNotClosed(
                f"{written} was written, but its temporary scope could not be closed or recorded",
                scope=str(self.path), reason=str(exc)) from exc

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False
