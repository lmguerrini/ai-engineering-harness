"""Report artifact lifecycles without turning a space shortage into data loss.

This module is report-only. It never deletes, moves or truncates anything: it
reads sizes and bytes and prints proposals, and every proposal is a decision
for a human who approves exact paths. The one thing it may write is an
explicit ``--out`` file, created exclusively and never inside a declared tree.

Other owners' trees are not entered. A ``walk: false`` root is only checked for
existence and for free space. Its size is reported as not measured, because a
directory's own inode size says nothing about its contents.

Allocated bytes use each entry's ``st_blocks * 512`` when available. APFS
cloned extents may be counted for each clone, making per-file allocation an
upper bound on unique physical use for clones, not unique physical recovery.
``EXACT`` means every entry the walk enters was measured (other owners' roots
and other filesystems are not entered); missing block counts, truncation, or
walk errors make its allocation a ``LOWER_BOUND``.

## Protections win

Automatic protections are applied before any rule and nothing can lift them:
declared protect paths and the symlink targets reachable from them, linked
worktrees, repositories with changes, unpushed commits or an unknown state,
tracked files, files Git reports as ignored (unless a rule classes them
SCRATCH or CACHE explicitly), ``.git`` internals and bare repositories,
retained evidence, and anything changed in the last 24 hours (the later of
mtime and ctime). A walked root inside a repository is classified at the
repository's top level and its tracked paths are mapped back to the walk. When
that mapping cannot be shown to be sound the whole root stays protected.

Never-propose rules match case-insensitively, since over-protection is safe.
Rules that make a path proposable keep case-sensitive matching.

A hardlinked file with a link outside the walked roots is listed, but its
bytes are never counted as recoverable: removing one name frees nothing.

Paths are compared by identity, the ``(st_dev, st_ino)`` pair, and never by
spelling. A case variant, a firmlink alias or a symlink names the same file,
and a comparison of strings lets it step over a boundary.

## Rule precedence

A path may match several rules. The outcome does not depend on their order
between classes:

1. A never-propose class (``PROTECTED``, ``ACCEPTED_EVIDENCE``, ``ACTIVE``,
   ``PACKAGE``) from any matching rule wins over every other class.
2. Among the remaining matches the most specific rule wins: the glob with the
   longest literal prefix, that is, the text before its first wildcard.
3. Rules of equal specificity are broken by declaration order, earliest first.

A path no rule matches is ``UNKNOWN`` and is never proposed.
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import math
import os
import re
import shutil
import stat
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import evidence_index
import gitread
import workspace_report
from errors import IntegrityError, run_cli

__all__ = ["declarations", "report", "main"]

CLASSES = frozenset({
    "ACTIVE", "ACCEPTED_EVIDENCE", "PACKAGE", "SUPERSEDED", "SCRATCH", "CACHE",
    "PROTECTED", "UNKNOWN",
})
NEVER_PROPOSE = frozenset({"PROTECTED", "ACCEPTED_EVIDENCE", "ACTIVE", "PACKAGE"})
OWNERS = frozenset({"rp", "shared", "unknown"})
ROOT_KEYS = frozenset({"path", "owner", "walk"})
RULE_KEYS = frozenset({"glob", "class", "retention_days", "superseded_by", "regenerable_from"})
EVIDENCE_KEYS = frozenset({"index", "evidence_dir"})
TOP_KEYS = ("roots", "rules", "protect", "evidence_indices", "references")
RETAINED_EVIDENCE = frozenset({"PERMANENT", "RELEASE"})
DAY_SECONDS = 86_400
GIB = 1024 ** 3
HASH_CHUNK_BYTES = 1024 ** 2
DEFAULT_MAX_ENTRIES = 2_000_000
DEFAULT_DEDUP_MIN_BYTES = HASH_CHUNK_BYTES
DEFAULT_HASH_BUDGET_BYTES = 2 * GIB
DEFAULT_WARN_PERCENT = 10
DEFAULT_WARN_BYTES = 50 * GIB
DEFAULT_CRITICAL_PERCENT = 5
DEFAULT_CRITICAL_BYTES = 20 * GIB
DECLARED_REASON = "declared protected path"
DIRTY_REASON = "repository has changes or Git status was unavailable"
UNPUSHED_REASON = "repository has unpushed commits or its push state was unavailable"
LINKED_REASON = "linked worktree (.git file)"
MAIN_REASON = "repository participates in linked worktrees"
COMMON_DIR_REASON = "Git common directory unavailable"
GIT_INTERNALS_REASON = "inside a .git directory"
TRACKED_REASON = "tracked by a Git repository"
IGNORED_PRIVATE_REASON = "classified ignored-private by the workspace report"
IGNORED_REASON = "ignored by Git, so possibly private data"
IGNORED_UNKNOWN_REASON = "Git could not list the ignored files of this repository"
UNMAPPED_REASON = "inside a repository whose tracked paths could not be mapped to the walk"
EXPLICIT_RECLAIM = frozenset({"SCRATCH", "CACHE"})
RECENT_REASON = "modified within the last 24 hours"
DUPLICATE_REASON = "duplicate of protected evidence"
FILESYSTEM_REASON = "different filesystem, not entered"
NOT_MEASURED_REASON = "not measured (other owner)"
NO_GIT_REASON = "repository not inspected (no-git mode)"
NOT_SCANNED_REASON = "not scanned (max-entries reached before this root)"
TRUNCATED_REASON = "truncated (max-entries reached, size is a lower bound)"
IRREVERSIBLE = "irreversible"
RISK_LEVELS = ("LOW", "MEDIUM", "HIGH")

Document = dict[str, Any]
Identity = tuple[int, int]
GitReader = Callable[..., Any]
WorkspaceReader = Callable[[Path], Any]


def _path_string(value: Any, name: str) -> None:
    """Refuse a declared path that is empty, contains NUL or is not absolute."""
    if not isinstance(value, str) or not value or "\0" in value:
        raise IntegrityError(f"{name} must be a nonempty path string")
    if not os.path.isabs(value):
        raise IntegrityError(f"{name} must be an absolute path")


def _nonnegative_number(value: Any, name: str) -> None:
    """Refuse a boolean, non-numeric, non-finite or negative number."""
    if (
        isinstance(value, bool) or not isinstance(value, (int, float))
        or not math.isfinite(value) or value < 0
    ):
        raise IntegrityError(f"{name} must be a finite nonnegative number")


def _validate_roots(roots: list[Any]) -> None:
    """Refuse roots outside the closed schema or walking another owner's tree."""
    for position, root in enumerate(roots):
        if not isinstance(root, dict) or set(root) != ROOT_KEYS:
            raise IntegrityError(f"roots[{position}] has an invalid closed schema")
        owner = root["owner"]
        valid_owner = isinstance(owner, str) and (
            owner in OWNERS or (owner.startswith("project:") and len(owner) > 8)
        )
        if not valid_owner:
            raise IntegrityError(f"roots[{position}].owner is invalid")
        _path_string(root["path"], f"roots[{position}].path")
        if not isinstance(root["walk"], bool):
            raise IntegrityError(f"roots[{position}].walk must be a boolean")
        if owner != "rp" and root["walk"]:
            raise IntegrityError(f"roots[{position}] is not RP-owned and must use walk:false")


def _validate_rules(rules: list[Any]) -> None:
    """Refuse rules outside the closed schema, and SCRATCH without a retention."""
    for position, rule in enumerate(rules):
        if (
            not isinstance(rule, dict) or set(rule) - RULE_KEYS
            or not {"glob", "class"} <= set(rule)
        ):
            raise IntegrityError(f"rules[{position}] has an invalid closed schema")
        if not isinstance(rule["class"], str) or rule["class"] not in CLASSES:
            raise IntegrityError(f"rules[{position}].class is invalid")
        if not isinstance(rule["glob"], str):
            raise IntegrityError(f"rules[{position}].glob is invalid")
        if "retention_days" in rule:
            _nonnegative_number(rule["retention_days"], "retention_days")
        elif rule["class"] == "SCRATCH":
            # Without a stated retention there is no age at which scratch expires.
            raise IntegrityError(f"rules[{position}] is SCRATCH and requires retention_days")
        for key in ("superseded_by", "regenerable_from"):
            if key in rule and (not isinstance(rule[key], str) or not rule[key].strip()):
                raise IntegrityError(f"rules[{position}].{key} must be a nonempty string")


def _validate_document(raw: Any) -> Document:
    """Return the declarations with every closed-schema field checked."""
    if not isinstance(raw, dict) or set(raw) - set(TOP_KEYS):
        raise IntegrityError("declarations have an invalid closed schema")
    document = {key: raw.get(key, []) for key in TOP_KEYS}
    for key, value in document.items():
        if not isinstance(value, list):
            raise IntegrityError(f"{key} must be a list")
    _validate_roots(document["roots"])
    _validate_rules(document["rules"])
    for key in ("protect", "references"):
        for position, value in enumerate(document[key]):
            _path_string(value, f"{key}[{position}]")
    for position, declaration in enumerate(document["evidence_indices"]):
        if not isinstance(declaration, dict) or set(declaration) != EVIDENCE_KEYS:
            raise IntegrityError(f"evidence_indices[{position}] has an invalid closed schema")
        for key in sorted(EVIDENCE_KEYS):
            _path_string(declaration[key], f"evidence_indices[{position}].{key}")
    return document


def declarations(path: str | Path) -> Document:
    """Read the closed declaration schema, refusing unknown fields and bad values."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise IntegrityError(f"cannot read declarations: {exc}") from exc
    return _validate_document(raw)


def _identity(metadata: os.stat_result) -> Identity:
    """The (device, inode) pair that names a file whatever its spelling."""
    return (metadata.st_dev, metadata.st_ino)


def _stat_identity(path: str | Path) -> Identity:
    """Identity of the file a path reaches, following symlinks."""
    return _identity(os.stat(path))


def _ancestor_identities(path: str | Path) -> set[Identity]:
    """Identities of a path and of every existing ancestor of its resolved form."""
    resolved = Path(os.path.realpath(path))
    found = set()
    for candidate in (resolved, *resolved.parents):
        try:
            found.add(_stat_identity(candidate))
        except OSError:
            continue
    return found


def _same_directory(left: str | Path, right: str | Path) -> bool:
    """Whether two spellings name one file."""
    try:
        return _stat_identity(left) == _stat_identity(right)
    except OSError:
        return False


def _last_change(metadata: os.stat_result) -> float:
    """The later of mtime and ctime, since ctime also moves on renames and chmod."""
    return max(metadata.st_mtime, metadata.st_ctime)


def _error(path: str, exc: BaseException) -> Document:
    """One recorded failure to read a path."""
    return {"path": path, "error": f"{type(exc).__name__}: {exc}"}


@dataclass
class _Protected:
    """Protected identities, the spelling that declared each and the reasons."""

    reasons: dict[Identity, set[str]] = field(default_factory=dict)
    names: dict[Identity, str] = field(default_factory=dict)

    def add(self, identity: Identity, name: str, reason: str) -> None:
        """Record one reason a file is protected."""
        self.reasons.setdefault(identity, set()).add(reason)
        self.names.setdefault(identity, name)


@dataclass
class _Root:
    """A declared root resolved to the directory it names."""

    specification: Document
    path: str
    identity: Identity
    device: int
    ancestors: set[Identity]


def _resolve_roots(document: Document) -> list[_Root]:
    """Resolve each declared root to the directory it names, refusing a missing one."""
    roots = []
    for position, specification in enumerate(document["roots"]):
        path = os.path.realpath(specification["path"])
        try:
            metadata = os.stat(path)
        except OSError as exc:
            raise IntegrityError(f"roots[{position}] cannot be read: {exc}") from exc
        if specification["walk"] and not stat.S_ISDIR(metadata.st_mode):
            raise IntegrityError(f"roots[{position}] is walked and must be a directory")
        roots.append(_Root(
            specification, path, _identity(metadata), metadata.st_dev,
            _ancestor_identities(path),
        ))
    return roots


def _refuse_overlaps(roots: list[_Root]) -> None:
    """Refuse walked roots that alias, contain or sit inside one another's trees."""
    walked = [root for root in roots if root.specification["walk"]]
    opaque = [root for root in roots if not root.specification["walk"]]
    for position, first in enumerate(walked):
        for second in walked[position + 1:]:
            if first.identity in second.ancestors or second.identity in first.ancestors:
                raise IntegrityError(f"walked roots {first.path} and {second.path} overlap")
        for other in opaque:
            if other.identity in first.ancestors:
                raise IntegrityError(
                    f"walked root {first.path} lies inside walk:false {other.path}"
                )


def _specificity(rule: Document) -> int:
    """Length of the literal text before the glob's first wildcard."""
    glob = rule["glob"]
    for position, character in enumerate(glob):
        if character in "*?[":
            return position
    return len(glob)


def _rule_matches(relative: str, rule: Document) -> bool:
    """Whether a rule's glob matches, ignoring case for never-propose classes only."""
    if rule["class"] in NEVER_PROPOSE:
        return fnmatch.fnmatchcase(relative.lower(), rule["glob"].lower())
    return fnmatch.fnmatchcase(relative, rule["glob"])


def _match_rule(relative: str, rules: list[Document]) -> Document | None:
    """The rule that classifies a path, by the precedence in the module docstring."""
    matches = [rule for rule in rules if _rule_matches(relative, rule)]
    if not matches:
        return None
    pool = [rule for rule in matches if rule["class"] in NEVER_PROPOSE] or matches
    # max keeps the first of equally specific rules, so declaration order breaks ties.
    return max(pool, key=_specificity)


def _sha256_file(path: str | Path, identity: Identity) -> str:
    """Hash only the regular inode recorded by the walk, without blocking on a FIFO."""
    digest = hashlib.sha256()
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode) or _identity(metadata) != identity:
            raise OSError("hash candidate is no longer the recorded regular file")
        while True:
            block = os.read(descriptor, HASH_CHUNK_BYTES)
            if not block:
                break
            digest.update(block)
    finally:
        os.close(descriptor)
    return digest.hexdigest()


class _Hasher:
    """SHA-256 of regular files within one byte budget, each inode hashed once."""

    def __init__(self, budget: int, errors: list[Document]) -> None:
        self.budget = budget
        self.hashed = 0
        self.unhashed: dict[Identity, int] = {}
        self.digests: dict[Identity, str] = {}
        self.errors = errors

    def digest(self, entry: Document) -> str | None:
        """The file's digest, or None when the budget or a read error prevents it."""
        identity = entry["identity"]
        if identity in self.digests:
            return self.digests[identity]
        size = entry["size"]
        if self.hashed + size > self.budget:
            self.unhashed[identity] = size
            return None
        try:
            digest = _sha256_file(entry["path"], identity)
        except OSError as exc:
            self.unhashed[identity] = size
            self.errors.append(_error(entry["path"], exc))
            return None
        self.hashed += size
        self.digests[identity] = digest
        self.unhashed.pop(identity, None)
        return digest

    def summary(self) -> Document:
        """Bytes hashed and bytes left unhashed, so a bounded run is visible."""
        return {
            "hashed_bytes": self.hashed,
            "not_hashed_bytes": sum(self.unhashed.values()),
            "budget_bytes": self.budget,
        }


def _repository_toplevel(path: str, git_reader: GitReader) -> str | None:
    """The repository root Git reports for a path, or None if it did not answer."""
    answer = git_reader(path, "rev-parse", "--show-toplevel")
    if not answer.answered or not answer.ok:
        return None
    return answer.value.strip()


def _repository_protections(
    path: str, toplevel: str | None, git_reader: GitReader,
) -> list[str]:
    """Reasons a repository, or one Git could not be asked about, stays."""
    if toplevel is None:
        marker = next(
            (os.path.join(parent, ".git") for parent in (path, *Path(path).parents)
             if os.path.lexists(os.path.join(parent, ".git"))),
            None,
        )
        if marker is None:
            return []
        # A refused Git read is not proof that a repository is clean.
        reasons = [DIRTY_REASON]
        if os.path.isfile(marker):
            reasons.append(LINKED_REASON)
        return reasons
    repository = toplevel
    reasons = []
    status = git_reader(repository, "status", "--porcelain", "--untracked-files=all")
    if not status.answered or not status.ok or status.value.strip():
        reasons.append(DIRTY_REASON)
    # A commit on a local branch that no remote has is the only copy of that work.
    unpushed = git_reader(repository, "rev-list", "--branches", "--not", "--remotes", "-n", "1")
    if not unpushed.answered or not unpushed.ok or unpushed.value.strip():
        reasons.append(UNPUSHED_REASON)
    common = git_reader(repository, "rev-parse", "--git-common-dir")
    if not common.answered or not common.ok:
        # Without the common directory, shared worktrees cannot be ruled out.
        reasons.append(COMMON_DIR_REASON)
    else:
        common_path = os.path.join(repository, common.value.strip())
        if os.path.isdir(os.path.join(common_path, "worktrees")):
            reasons.append(MAIN_REASON)
    if os.path.isfile(os.path.join(repository, ".git")):
        reasons.append(LINKED_REASON)
    return reasons


@dataclass
class _Repository:
    """What a repository root contributes to its subtree."""

    root: str
    reasons: frozenset[str]
    tracked: dict[str, str]
    ignored: frozenset[str]


def _is_bare_repository(path: str) -> bool:
    """Whether a directory looks like a bare repository: HEAD, objects/ and refs/."""
    return (
        os.path.isfile(os.path.join(path, "HEAD"))
        and os.path.isdir(os.path.join(path, "objects"))
        and os.path.isdir(os.path.join(path, "refs"))
    )


def _repository_top(path: str, toplevel: str) -> str | None:
    """The top level spelled as the walk spells it, or None if the mapping is unsound."""
    if _same_directory(toplevel, path):
        return path
    top = os.path.realpath(toplevel)
    if path.startswith(top + os.sep) and _stat_identity(top) in _ancestor_identities(path):
        return top
    return None


def _inspect_repository(
    path: str, git_reader: GitReader, workspace_reader: WorkspaceReader,
    workspaces: Document,
) -> _Repository:
    """A repository's protections and the paths its workspace report tracks."""
    toplevel = _repository_toplevel(path, git_reader)
    reasons = _repository_protections(path, toplevel, git_reader)
    tracked: dict[str, str] = {}
    ignored: frozenset[str] = frozenset()
    if toplevel is None:
        return _Repository(path, frozenset(reasons), tracked, ignored)
    top = _repository_top(path, toplevel)
    if top is None:
        reasons.append(UNMAPPED_REASON)
        return _Repository(path, frozenset(reasons), tracked, ignored)
    classified = workspace_reader(Path(top))
    workspaces[top] = {
        "tracked": len(classified.tracked_product),
        "ignored_private": len(classified.ignored_private),
        "safe_generated": len(classified.safe_generated),
        "unknown": len(classified.unknown),
    }
    for relative in classified.ignored_private:
        tracked[relative] = IGNORED_PRIVATE_REASON
    for relative in classified.tracked_product:
        tracked[relative] = TRACKED_REASON
    listing = git_reader(top, "ls-files", "--others", "--ignored", "--exclude-standard", "-z")
    if not listing.answered or not listing.ok:
        reasons.append(IGNORED_UNKNOWN_REASON)
    else:
        ignored = frozenset(item for item in listing.value.split("\0") if item)
    return _Repository(top, frozenset(reasons), tracked, ignored)


def _read_references(document: Document, boundary_ids: set[Identity]) -> dict[str, list[str]]:
    """Every reference file's lines. A file that cannot be read is a refusal."""
    references = {}
    for reference in document["references"]:
        if _ancestor_identities(reference) & boundary_ids:
            raise IntegrityError(f"reference {reference} lies inside a walk:false root")
        try:
            text = Path(reference).read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            raise IntegrityError(f"cannot read reference {reference}: {exc}") from exc
        references[reference] = text.splitlines()
    return references


def _protect_evidence(
    document: Document, boundary_ids: set[Identity], protected: _Protected,
) -> list[str]:
    """Protect PERMANENT and RELEASE evidence, resolved as evidence_index resolves it.

    A retained file that is missing or altered is a refusal. A TRANSIENT one is
    only a note, since nothing here depends on it.
    """
    notes = []
    for declaration in document["evidence_indices"]:
        index = declaration["index"]
        evidence_dir = declaration["evidence_dir"]
        for path in (index, evidence_dir):
            if _ancestor_identities(path) & boundary_ids:
                raise IntegrityError(f"evidence path {path} lies inside a walk:false root")
        try:
            raw = json.loads(Path(index).read_text(encoding="utf-8"))
            certification = evidence_index.certification_from(raw)
        except (OSError, ValueError, TypeError, evidence_index.EvidenceError) as exc:
            raise IntegrityError(f"cannot parse evidence index {index}: {exc}") from exc
        for entry in certification.entries:
            problems = evidence_index.verify_reference(evidence_dir, entry.reference)
            if entry.retention not in RETAINED_EVIDENCE:
                notes.extend(
                    f"evidence index {index}: TRANSIENT {problem}" for problem in problems
                )
                continue
            # A retained file that is absent protects nothing, so refuse instead of guessing.
            if problems:
                raise IntegrityError(f"evidence index {index}: {', '.join(problems)}")
            artifact = os.path.join(evidence_dir, entry.reference)
            protected.add(
                _stat_identity(artifact), artifact, f"evidence retention {entry.retention}",
            )
    return notes


@dataclass
class _ProtectScan:
    """Entries visited and directories already read while following protect paths."""

    max_entries: int
    count: int = 0
    visited: set[Identity] = field(default_factory=set)


def _follow_link(
    link: str, label: str, protected: _Protected, boundary_ids: set[Identity],
    stack: list[tuple[str, int]],
) -> None:
    """Protect where a symlink ends, and queue that target when it is a directory."""
    target = os.path.realpath(link)
    try:
        metadata = os.stat(target)
    except OSError:
        # A dangling or looping link leads nowhere that could be proposed.
        return
    protected.add(
        _identity(metadata), target, f"symlink target reachable from protected path {label}",
    )
    if stat.S_ISDIR(metadata.st_mode) and not _ancestor_identities(target) & boundary_ids:
        stack.append((target, metadata.st_dev))


def _scan_protected_tree(
    top: str, label: str, protected: _Protected, boundary_ids: set[Identity],
    scan: _ProtectScan,
) -> None:
    """Follow every symlink under a protect path, never crossing walk:false."""
    stack = [(top, os.stat(top).st_dev)]
    while stack:
        directory, device = stack.pop()
        identity = _stat_identity(directory)
        if identity in scan.visited:
            continue
        scan.visited.add(identity)
        try:
            with os.scandir(directory) as scanner:
                children = list(scanner)
        except OSError as exc:
            raise IntegrityError(f"cannot read protected tree {directory}: {exc}") from exc
        for child in children:
            scan.count += 1
            if scan.count > scan.max_entries:
                raise IntegrityError("protected path scan exceeds max-entries")
            if child.is_symlink():
                _follow_link(child.path, label, protected, boundary_ids, stack)
            elif child.is_dir(follow_symlinks=False):
                metadata = child.stat(follow_symlinks=False)
                if metadata.st_dev == device and _identity(metadata) not in boundary_ids:
                    stack.append((child.path, device))


def _protect_declared(
    document: Document, boundary_ids: set[Identity], max_entries: int,
) -> _Protected:
    """Protect declared paths and everything their symlinks reach, transitively."""
    protected = _Protected()
    scan = _ProtectScan(max_entries)
    for declared in document["protect"]:
        try:
            metadata = os.stat(declared)
        except OSError as exc:
            raise IntegrityError(f"protect path {declared} cannot be read: {exc}") from exc
        protected.add(_identity(metadata), declared, DECLARED_REASON)
        if os.path.islink(declared):
            protected.add(
                _identity(metadata), declared, f"symlink target of protected path {declared}",
            )
        if stat.S_ISDIR(metadata.st_mode) and not _ancestor_identities(declared) & boundary_ids:
            _scan_protected_tree(declared, declared, protected, boundary_ids, scan)
    return protected


def _check_output(out: str | Path, roots: list[_Root], protected: _Protected) -> None:
    """Refuse an --out that exists or reaches a declared tree, compared by identity."""
    if os.path.lexists(out):
        raise IntegrityError("--out already exists and is never overwritten")
    forbidden = {root.identity for root in roots} | set(protected.reasons)
    if _ancestor_identities(out) & forbidden:
        raise IntegrityError("--out must not lie inside a declared root or protected tree")


def _disk_status(
    root: str, warn_percent: float, warn_bytes: int, critical_percent: float,
    critical_bytes: int,
) -> Document:
    """Free-space status of the filesystem holding a root, against the thresholds."""
    usage = shutil.disk_usage(root)
    free_percent = 100 * usage.free / usage.total if usage.total else 0
    if free_percent < critical_percent or usage.free < critical_bytes:
        status = "CRITICAL"
    elif free_percent < warn_percent or usage.free < warn_bytes:
        status = "WARN"
    else:
        status = "OK"
    return {
        "representative_root": root, "total": usage.total, "used": usage.used,
        "free": usage.free, "free_percent": round(free_percent, 2), "status": status,
    }


def _entry_name(entry: os.DirEntry[str]) -> str:
    """Sort key giving directory entries a deterministic order."""
    return entry.name


class _WalkEntry:
    """Keep the report path while DirEntry.stat uses the scanned directory fd."""

    def __init__(self, entry: os.DirEntry[str], directory: str) -> None:
        self.name = entry.name
        self.path = os.path.join(directory, entry.name)
        self._entry = entry

    def stat(self, **options: Any) -> os.stat_result:
        return self._entry.stat(**options)


class _Walker:
    """Walks the declared rp roots by lstat, never entering another owner's tree."""

    def __init__(
        self, document: Document, now: float, max_entries: int, git_reader: GitReader,
        workspace_reader: WorkspaceReader, protected: _Protected, boundary_ids: set[Identity],
        no_git: bool = False,
    ) -> None:
        self.document = document
        self.now = now
        self.max_entries = max_entries
        self.git_reader = git_reader
        self.workspace_reader = workspace_reader
        self.protected = protected
        self.boundary_ids = boundary_ids
        self.no_git = no_git
        self.entries: list[Document] = []
        self.seen: dict[Identity, Document] = {}
        self.directories: set[Identity] = set()
        self.workspaces: Document = {}
        self.errors: list[Document] = []
        self.count = 0
        self.truncated = False
        self.root: _Root | None = None
        self.summary: Document = {}
        self.top_level: dict[str, int] = defaultdict(int)
        self.top_level_allocated: dict[str, int] = defaultdict(int)
        self.stack: list[tuple[str, str, frozenset[str], _Repository, tuple[Identity, ...]]] = []
        self.root_fd: int | None = None
        self.repositories: dict[str, set[Identity]] = {}

    def walk(self, root: _Root) -> Document:
        """Measure one walked root and return its summary."""
        self.root = root
        self.summary = {
            "path": root.path, "owner": root.specification["owner"], "walk": True,
            "size": 0, "allocated": 0, "allocated_quality": "EXACT",
            "reason": None, "scanned": True, "truncated": False,
            "top_level": {}, "top_level_allocated": {}, "skipped": [],
        }
        self.top_level = defaultdict(int)
        self.top_level_allocated = defaultdict(int)
        repository = self._inspect(root.path)
        inherited = set(repository.reasons)
        if _is_bare_repository(root.path):
            inherited.add(GIT_INTERNALS_REASON)
        for identity in root.ancestors:
            inherited |= self.protected.reasons.get(identity, set())
        self.directories.add(root.identity)
        self.stack = [(root.path, "", frozenset(inherited), repository, ())]
        try:
            self.root_fd = os.open(root.path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            if _identity(os.fstat(self.root_fd)) != root.identity:
                raise OSError("root directory identity changed before descent")
            while self.stack and not self.summary["truncated"]:
                self._read_directory(*self.stack.pop())
        except OSError as exc:
            self.errors.append(_error(root.path, exc))
            self.summary["allocated_quality"] = "LOWER_BOUND"
        finally:
            if self.root_fd is not None:
                os.close(self.root_fd)
                self.root_fd = None
        self.summary["top_level"] = dict(self.top_level)
        self.summary["top_level_allocated"] = dict(self.top_level_allocated)
        if self.summary["truncated"]:
            self.summary["reason"] = TRUNCATED_REASON
            self.summary["allocated_quality"] = "LOWER_BOUND"
        return self.summary

    def _inspect(self, path: str) -> _Repository:
        """Inspect the repository rooted at a path."""
        found = _repository_shape(path)
        if found:
            self.repositories.setdefault(found[0], set()).add(found[1])
        if self.no_git:
            if found:
                return _Repository(found[0], frozenset({NO_GIT_REASON}), {}, frozenset())
            return _Repository(path, frozenset(), {}, frozenset())
        return _inspect_repository(path, self.git_reader, self.workspace_reader, self.workspaces)

    def _open_directory(
        self, base: str, identities: tuple[Identity, ...],
    ) -> tuple[int, bool]:
        """Reopen a directory from the checked root using at most one extra fd."""
        current = self.root_fd
        assert current is not None
        owned = False
        try:
            for name, identity in zip(base.split("/"), identities):
                next_fd = os.open(
                    name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=current,
                )
                try:
                    if _identity(os.fstat(next_fd)) != identity:
                        raise OSError("directory identity changed before descent")
                except BaseException:
                    os.close(next_fd)
                    raise
                if owned:
                    os.close(current)
                current, owned = next_fd, True
            return current, owned
        except BaseException:
            if owned:
                os.close(current)
            raise

    def _read_directory(
        self, directory: str, base: str, inherited: frozenset[str], repository: _Repository,
        identities: tuple[Identity, ...],
    ) -> None:
        """Visit the children of one directory in name order, up to max-entries."""
        try:
            descriptor, owned = self._open_directory(base, identities)
            try:
                with os.scandir(descriptor) as scanner:
                    children = sorted(
                        (_WalkEntry(child, directory) for child in scanner), key=_entry_name,
                    )
                for child in children:
                    if self.count >= self.max_entries:
                        self.truncated = True
                        self.summary["truncated"] = True
                        return
                    self.count += 1
                    relative = f"{base}/{child.name}" if base else child.name
                    try:
                        self._visit(child, relative, inherited, repository, identities)
                    except (OSError, RuntimeError) as exc:
                        self.errors.append(_error(child.path, exc))
                        self.summary["allocated_quality"] = "LOWER_BOUND"
            finally:
                if owned:
                    os.close(descriptor)
        except (OSError, RuntimeError) as exc:
            error = _error(directory, exc)
            error["error"] = f"{directory}: {error['error']}"
            self.errors.append(error)
            self.summary["allocated_quality"] = "LOWER_BOUND"

    def _visit(
        self, child: _WalkEntry, relative: str, inherited: frozenset[str],
        repository: _Repository, identities: tuple[Identity, ...],
    ) -> None:
        """Record one directory entry with the protections that apply to it."""
        root = self.root
        metadata = child.stat(follow_symlinks=False)
        identity = _identity(metadata)
        is_directory = stat.S_ISDIR(metadata.st_mode)
        if identity in self.boundary_ids:
            self._skip(child.path, "another owner's root (walk:false)")
            return
        if is_directory and identity in self.directories:
            self._skip(child.path, "already walked through another path")
            return
        reasons = set(inherited)
        reasons |= self.protected.reasons.get(identity, set())
        if child.name == ".git":
            reasons.add(GIT_INTERNALS_REASON)
        same_device = metadata.st_dev == root.device
        if is_directory and not same_device:
            reasons.add(FILESYSTEM_REASON)
        if is_directory and same_device and (
            os.path.lexists(os.path.join(child.path, ".git")) or _is_bare_repository(child.path)
        ):
            repository = self._inspect(child.path)
            reasons |= repository.reasons
        if is_directory and same_device and _is_bare_repository(child.path):
            reasons.add(GIT_INTERNALS_REASON)
        propagated = frozenset(reasons)
        rule = _match_rule(relative, self.document["rules"])
        classification = rule["class"] if rule else "UNKNOWN"
        if not is_directory:
            inside = child.path[len(repository.root) + 1:]
            tracked = repository.tracked.get(inside)
            if tracked:
                reasons.add(tracked)
            if inside in repository.ignored and classification not in EXPLICIT_RECLAIM:
                reasons.add(IGNORED_REASON)
        changed = _last_change(metadata)
        if self.now - changed < DAY_SECONDS:
            reasons.add(RECENT_REASON)
        existing = None if is_directory else self.seen.get(identity)
        if existing is not None:
            self._merge_link(existing, child.path, classification, reasons)
            return
        try:
            allocated = metadata.st_blocks * 512
        except AttributeError:
            allocated = "UNKNOWN"
        entry = {
            "path": child.path, "relative": relative, "root": root.path,
            "owner": root.specification["owner"], "class": classification, "rule": rule,
            "size": metadata.st_size, "allocated": allocated,
            "changed": changed, "directory": is_directory,
            "symlink": stat.S_ISLNK(metadata.st_mode), "regular": stat.S_ISREG(metadata.st_mode),
            "identity": identity, "protected": reasons, "links": [],
            "nlink": metadata.st_nlink,
        }
        self.entries.append(entry)
        self.summary["size"] += metadata.st_size
        folder = relative.split("/", 1)[0]
        self.top_level[folder] += metadata.st_size
        if allocated == "UNKNOWN":
            self.summary["allocated_quality"] = "LOWER_BOUND"
            self.top_level_allocated[folder] += 0
        else:
            self.summary["allocated"] += allocated
            self.top_level_allocated[folder] += allocated
        if not is_directory:
            self.seen[identity] = entry
        elif same_device:
            self.directories.add(identity)
            self.stack.append((child.path, relative, propagated, repository, identities + (identity,)))

    def _skip(self, path: str, reason: str) -> None:
        """Record an entry the walk deliberately did not take."""
        self.summary["skipped"].append({"path": path, "reason": reason})

    @staticmethod
    def _merge_link(
        existing: Document, path: str, classification: str, reasons: set[str],
    ) -> None:
        """Count a hardlinked inode once. Any link's protection covers all of them."""
        existing["links"].append(path)
        existing["protected"] |= reasons
        if classification in NEVER_PROPOSE:
            existing["protected"].add(f"hardlinked to {path}, classed {classification}")


def _replacement(entry: Document, by_location: dict[tuple[str, str], Document]) -> Document | None:
    """The regular file named by superseded_by within the entry's own root."""
    target = (entry["rule"] or {}).get("superseded_by")
    found = by_location.get((entry["root"], target)) or by_location.get(("", target))
    if found is None or found["root"] != entry["root"] or not found["regular"]:
        return None
    return found


def _candidate_reason(
    entry: Document, by_location: dict[tuple[str, str], Document], now: float,
) -> str:
    """Why an entry qualifies for a proposal, or an empty string when it never does."""
    if entry["owner"] != "rp" or entry["protected"] or not entry["regular"]:
        return ""
    rule = entry["rule"] or {}
    age_days = (now - entry["changed"]) / DAY_SECONDS
    explanation = ""
    if entry["class"] == "SCRATCH":
        retention = rule.get("retention_days", 0)
        if age_days > retention:
            explanation = f"age {age_days:.1f} days exceeds retention {retention} days"
    elif entry["class"] == "CACHE":
        if rule.get("regenerable_from"):
            explanation = f"regenerable from {rule['regenerable_from']}, age {age_days:.1f} days"
    elif entry["class"] == "SUPERSEDED":
        newer = _replacement(entry, by_location)
        if newer and newer["class"] != "SUPERSEDED":
            explanation = f"superseded by {rule['superseded_by']}, age {age_days:.1f} days"
    if not explanation:
        return ""
    return f"rule {rule.get('glob', '<unmatched>')}: {explanation}"


def _external_links(entry: Document) -> int:
    """Links to this inode that the walk never saw, so a removal cannot free its bytes."""
    if not entry["regular"]:
        return 0
    return max(0, entry["nlink"] - 1 - len(entry["links"]))


def _deduplicate(entries: list[Document], minimum: int, hasher: _Hasher) -> list[Document]:
    """Group same-size regular files by digest and protect copies of retained evidence."""
    sizes = defaultdict(list)
    for entry in entries:
        if entry["owner"] == "rp" and entry["regular"] and entry["size"] >= minimum:
            sizes[entry["size"]].append(entry)
    groups = defaultdict(list)
    for size, same_size in sorted(sizes.items()):
        if len(same_size) < 2:
            continue
        for entry in same_size:
            digest = hasher.digest(entry)
            if digest is not None:
                groups[(size, digest)].append(entry)
    duplicates = []
    for (size, digest), copies in sorted(groups.items()):
        if len(copies) < 2:
            continue
        # Equal bytes do not weaken evidence retention. Protect the copies too.
        retained = any(
            reason.startswith("evidence retention ")
            for copy in copies for reason in copy["protected"]
        )
        if retained:
            for copy in copies:
                copy["protected"].add(DUPLICATE_REASON)
        removable = [copy for copy in copies if not _external_links(copy)]
        # Keeping a copy that has outside links costs nothing, since it frees nothing anyway.
        kept = 1 if len(removable) == len(copies) else 0
        duplicates.append({
            "size_each": size, "sha256": digest,
            "paths": sorted(copy["path"] for copy in copies),
            "recoverable_if_deduplicated": size * (len(removable) - kept),
            "externally_linked": sorted(
                copy["path"] for copy in copies if _external_links(copy)
            ),
        })
    return duplicates


def _dependencies(
    references: dict[str, list[str]], entries: list[Document],
) -> dict[str, list[Document]]:
    """Reference lines naming each entry's basename, bounded so punctuation still matches."""
    dependencies = defaultdict(list)
    for entry in entries:
        name = os.path.basename(entry["path"])
        # A trailing period ends a sentence, while a period inside a name continues it.
        pattern = re.compile(
            r"(?<![A-Za-z0-9_.-])" + re.escape(name) + r"(?![A-Za-z0-9_-])(?!\.[A-Za-z0-9_-])"
        )
        for reference, lines in references.items():
            for number, line in enumerate(lines, 1):
                if name in line and pattern.search(line):
                    dependencies[entry["path"]].append({"file": reference, "line": number})
    return dependencies


def _proposal(
    entry: Document, replacement: Document | None, hasher: _Hasher,
    dependencies: list[Document], reason: str,
) -> Document:
    """Assemble one proposal with its reversibility and risk."""
    classification = entry["class"]
    rule = entry["rule"] or {}
    verifiable = True
    if classification == "CACHE":
        reversibility = f"regenerable from {rule['regenerable_from']}"
    elif classification == "SUPERSEDED":
        digest = hasher.digest(replacement) if replacement else None
        verifiable = digest is not None
        reversibility = (
            f"superseded by {rule['superseded_by']} "
            f"(sha256 {digest or 'unavailable: not hashed within the budget'})"
        )
    else:
        reversibility = IRREVERSIBLE
    # Irreversible, or reversible only through an unverified copy, is never lower than HIGH.
    if reversibility == IRREVERSIBLE or not verifiable:
        risk = "HIGH"
    elif dependencies:
        risk = "MEDIUM"
    else:
        risk = "LOW"
    external = _external_links(entry)
    if external:
        reason += f", hardlinked outside the walked roots ({external} more), frees no space"
    return {
        "path": entry["path"], "size": entry["size"], "owner": entry["owner"],
        "root": entry["root"], "relative": entry["relative"],
        "class": classification, "reason": reason, "dependencies": dependencies,
        "risk": risk, "reversibility": reversibility, "linked_paths": sorted(entry["links"]),
        "external_links": external, "recoverable_bytes": 0 if external else entry["size"],
    }


def _recommendation(proposal: Document) -> str:
    """Apply the closed human-review recommendation policy to a candidate."""
    if proposal["class"] == "SUPERSEDED" and proposal["dependencies"]:
        return "ARCHIVE_THEN_HITL"
    if proposal["risk"] == "LOW" and proposal["reversibility"].startswith("regenerable from "):
        return "PROPOSE_DELETE_AFTER_HITL"
    if proposal["risk"] == "HIGH":
        return "KEEP" if proposal["reversibility"] == IRREVERSIBLE else "OWNER_DECISION"
    return "OWNER_DECISION"


def _repository_shape(path: str) -> tuple[str, Identity] | None:
    """Find a repository by disk markers without asking Git anything."""
    current = Path(os.path.realpath(path))
    candidates = (current, *current.parents)
    for candidate in candidates:
        try:
            metadata = os.stat(candidate)
        except OSError:
            continue
        if not stat.S_ISDIR(metadata.st_mode):
            continue
        marker = candidate / ".git"
        if os.path.lexists(marker) or _is_bare_repository(str(candidate)) or (
            candidate == current and candidate.name == ".git"
        ):
            return str(candidate), _identity(metadata)
    return None


def _rank(proposals: list[Document]) -> tuple[list[Document], list[Document]]:
    """Sort candidates and aggregate recoverable bytes by their root-level folder."""
    ranked = []
    for proposal in proposals:
        item = dict(proposal)
        item["recommendation"] = _recommendation(proposal)
        ranked.append(item)
    ranked.sort(key=lambda item: (-item["recoverable_bytes"], item["path"]))
    groups: dict[str, list[Document]] = defaultdict(list)
    for item in ranked:
        first = item["relative"].split("/", 1)[0]
        folder = str(Path(item["root"]) / first)
        item["top_level_folder"] = folder
        groups[folder].append(item)
    folders = [
        {"folder": folder, "recoverable_bytes": sum(x["recoverable_bytes"] for x in items),
         "count": len(items), "items": items}
        for folder, items in sorted(groups.items(), key=lambda pair: (-sum(x["recoverable_bytes"] for x in pair[1]), pair[0]))
    ]
    return ranked, folders


def _largest_protected_items(
    walker: _Walker, protected: _Protected, *, limit: int,
) -> list[Document]:
    """Summarize the largest repositories and explicitly retained package/evidence paths."""
    candidates: dict[tuple[str, str], Document] = {}
    for repository in walker.repositories:
        # The marker identifies the repository directory; sum each walked inode beneath it.
        size = sum(
            entry["size"] for entry in walker.entries
            if entry["path"] == repository or entry["path"].startswith(repository.rstrip(os.sep) + os.sep)
        )
        reasons = sorted({
            reason for entry in walker.entries
            if entry["path"] == repository or entry["path"].startswith(repository.rstrip(os.sep) + os.sep)
            for reason in entry["protected"]
        })
        candidates[("repository", repository)] = {
            "path": repository, "size": size, "class": "REPOSITORY",
            "protection_reason": NO_GIT_REASON if walker.no_git else "; ".join(reasons) or "repository safety protection",
        }
    for entry in walker.entries:
        reasons = set(entry["protected"])
        classification = entry["class"]
        if classification in {"ACCEPTED_EVIDENCE", "PACKAGE"} or any("evidence retention" in r for r in reasons):
            kind = "ACCEPTED_EVIDENCE" if classification == "ACCEPTED_EVIDENCE" or any("evidence retention" in r for r in reasons) else "PACKAGE"
            candidates[(kind, entry["path"])] = {
                "path": entry["path"], "size": entry["size"], "class": kind,
                "protection_reason": "; ".join(sorted(reasons)) or f"classified {classification}",
            }
    return sorted(candidates.values(), key=lambda item: (-item["size"], item["path"]))[:limit]


def _validate_limits(**limits: Any) -> None:
    """Refuse a non-numeric or negative limit, and a max-entries below one."""
    for name, value in limits.items():
        _nonnegative_number(value, name)
    if limits["max_entries"] < 1:
        raise IntegrityError("max-entries must be positive")


def report(
    document: Document, *, max_entries: int = DEFAULT_MAX_ENTRIES,
    dedup_min_bytes: int = DEFAULT_DEDUP_MIN_BYTES,
    hash_budget_bytes: int = DEFAULT_HASH_BUDGET_BYTES,
    warn_percent: float = DEFAULT_WARN_PERCENT, warn_bytes: int = DEFAULT_WARN_BYTES,
    critical_percent: float = DEFAULT_CRITICAL_PERCENT,
    critical_bytes: int = DEFAULT_CRITICAL_BYTES, out: str | Path | None = None,
    git_reader: GitReader | None = None, workspace_reader: WorkspaceReader | None = None,
    no_git: bool = False,
) -> Document:
    """Measure declared roots and describe candidates without acting on any path.

    Readers are injectable so protection tests need no Git writes or barrier
    bypass. Production uses gitread and the pack's workspace classifier.
    Disk status is measured for every root before any walking, so a truncated
    walk cannot hide a full filesystem. A walk:false root reports no size.
    Duplicate recovery is a theoretical byte count, separate from proposals.
    """
    document = _validate_document(document)
    _validate_limits(
        max_entries=max_entries, dedup_min_bytes=dedup_min_bytes,
        hash_budget_bytes=hash_budget_bytes, warn_percent=warn_percent,
        warn_bytes=warn_bytes, critical_percent=critical_percent,
        critical_bytes=critical_bytes,
    )
    roots = _resolve_roots(document)
    _refuse_overlaps(roots)
    filesystems = {}
    for root in roots:
        filesystems.setdefault(str(root.device), _disk_status(
            root.path, warn_percent, warn_bytes, critical_percent, critical_bytes,
        ))
    boundary_ids = {root.identity for root in roots if not root.specification["walk"]}
    references = _read_references(document, boundary_ids)
    protected = _protect_declared(document, boundary_ids, max_entries)
    notes = _protect_evidence(document, boundary_ids, protected)
    if out is not None:
        _check_output(out, roots, protected)
    now = time.time()
    walker = _Walker(
        document, now, max_entries, git_reader or gitread.probe,
        workspace_reader or workspace_report.classify_workspace, protected, boundary_ids, no_git,
    )
    summaries = []
    for root in roots:
        if not root.specification["walk"]:
            summaries.append(_opaque_summary(root))
        elif walker.truncated:
            summaries.append(_unscanned_summary(root))
        else:
            summaries.append(walker.walk(root))
    hasher = _Hasher(hash_budget_bytes, walker.errors)
    duplicates = _deduplicate(walker.entries, dedup_min_bytes, hasher)
    proposals, withheld = _propose(walker.entries, references, hasher, now)
    ranked, by_folder = _rank(proposals)
    all_protections = defaultdict(set)
    for identity, reasons in protected.reasons.items():
        all_protections[protected.names[identity]] |= reasons
    for entry in walker.entries:
        if entry["protected"]:
            all_protections[entry["path"]] |= entry["protected"]
    return {
        "disk_status": filesystems, "roots": summaries,
        "workspace_classification": walker.workspaces,
        "classification_counts": dict(Counter(entry["class"] for entry in walker.entries)),
        "protections": [
            {"path": path, "reasons": sorted(reasons)}
            for path, reasons in sorted(all_protections.items())
        ],
        "dedup_groups": duplicates, "hashing": hasher.summary(), "proposals": proposals,
        "ranked_reclaimable": ranked, "ranked_reclaimable_by_folder": by_folder,
        "no_git": no_git,
        "largest_protected_items": _largest_protected_items(walker, protected, limit=20),
        "withheld": withheld,
        "recoverable_bytes_by_risk": {
            risk: sum(
                proposal["recoverable_bytes"] for proposal in proposals
                if proposal["risk"] == risk
            )
            for risk in RISK_LEVELS
        },
        "truncated": walker.truncated,
        "truncated_roots": [item["path"] for item in summaries if item["truncated"]],
        "unscanned_roots": [
            item["path"] for item in summaries if item["walk"] and not item["scanned"]
        ],
        "entries_scanned": walker.count, "errors": walker.errors, "notes": notes,
    }


def _opaque_summary(root: _Root) -> Document:
    """Summary of a walk:false root, which is never measured or entered."""
    return {
        "path": root.path, "owner": root.specification["owner"], "walk": False,
        "size": None, "allocated": None, "allocated_quality": None,
        "reason": NOT_MEASURED_REASON, "scanned": False, "truncated": False,
        "top_level": {}, "top_level_allocated": {}, "skipped": [],
    }


def _unscanned_summary(root: _Root) -> Document:
    """Summary of a walked root that a truncated scan never reached."""
    return {
        "path": root.path, "owner": root.specification["owner"], "walk": True,
        "size": None, "allocated": None, "allocated_quality": None,
        "reason": NOT_SCANNED_REASON, "scanned": False, "truncated": False,
        "top_level": {}, "top_level_allocated": {}, "skipped": [],
    }


def _propose(
    entries: list[Document], references: dict[str, list[str]], hasher: _Hasher, now: float,
) -> tuple[list[Document], list[Document]]:
    """Proposals for qualifying entries, and the ones withheld to keep a replacement."""
    by_location = {}
    for entry in entries:
        by_location[(entry["root"], entry["relative"])] = entry
        by_location[("", entry["path"])] = entry
        for link in entry["links"]:
            by_location[("", link)] = entry
    qualified = {}
    for entry in entries:
        reason = _candidate_reason(entry, by_location, now)
        if reason:
            qualified[entry["path"]] = (entry, reason)
    # A replacement is what makes its predecessor safe to drop, so neither goes.
    dropped = {}
    for path, (entry, _) in sorted(qualified.items()):
        replacement = _replacement(entry, by_location) if entry["class"] == "SUPERSEDED" else None
        if replacement is not None and replacement["path"] in qualified:
            dropped[path] = f"its replacement {replacement['path']} would also be proposed"
            dropped.setdefault(
                replacement["path"], f"it replaces {path}, which would also be proposed",
            )
    survivors = [
        (entry, reason) for path, (entry, reason) in sorted(qualified.items())
        if path not in dropped
    ]
    dependencies = _dependencies(references, [entry for entry, _ in survivors])
    proposals = []
    for entry, reason in survivors:
        replacement = _replacement(entry, by_location) if entry["class"] == "SUPERSEDED" else None
        proposals.append(
            _proposal(entry, replacement, hasher, dependencies[entry["path"]], reason)
        )
    withheld = [{"path": path, "reason": reason} for path, reason in sorted(dropped.items())]
    return proposals, withheld


def _size_text(size: int | None, reason: str | None) -> str:
    """A root's size, or the reason it has none."""
    if size is None:
        return reason or "unknown"
    return f"{size} bytes" + (f" ({reason})" if reason else "")


def _render(result: Document, top: int = 50) -> str:
    """The report as text for a person."""
    lines = ["Filesystem status:"]
    for device, item in result["disk_status"].items():
        lines.append(
            f"  {item['representative_root']} (device {device}): {item['status']}, "
            f"{item['free']} bytes free ({item['free_percent']}%)"
        )
    lines.append("Roots:")
    lines.append("  Ranking and classification use logical size; allocated bytes are informational.")
    for root in result["roots"]:
        allocated = _size_text(root["allocated"], root["reason"])
        quality = f" ({root['allocated_quality']})" if root["allocated_quality"] else ""
        lines.append(
            f"  {root['path']}: logical {_size_text(root['size'], root['reason'])}; "
            f"allocated {allocated}{quality}"
        )
        for name, size in sorted(root["top_level"].items()):
            lower_bound = " (lower bound)" if root["allocated_quality"] == "LOWER_BOUND" else ""
            lines.append(
                f"    {name}: logical {size} bytes; "
                f"allocated {root['top_level_allocated'][name]} bytes{lower_bound}"
            )
    counts = ", ".join(
        f"{name}={count}" for name, count in sorted(result["classification_counts"].items())
    )
    lines.append(f"Classification counts: {counts}")
    lines.append("Protections:")
    lines.extend(
        f"  {item['path']}: {', '.join(item['reasons'])}" for item in result["protections"]
    )
    lines.append("Deduplication groups:")
    for group in result["dedup_groups"]:
        lines.append(
            f"  {group['recoverable_if_deduplicated']} bytes recoverable, "
            f"sha256 {group['sha256']}"
        )
        lines.extend(f"    {path}" for path in group["paths"])
    lines.append("Deletion proposals (no action taken):")
    lines.append(f"Ranked reclaimable candidates (top {top}; no action taken):")
    lines.append("  rank  recoverable  size  owner/class  risk  recommendation  path")
    for rank, proposal in enumerate(result["ranked_reclaimable"][:top], 1):
        lines.append(
            f"  {rank:>4}  {proposal['recoverable_bytes']:>11}  {proposal['size']:>5}  "
            f"{proposal['owner']}/{proposal['class']}  {proposal['risk']}  "
            f"{proposal['recommendation']}  {proposal['path']}"
        )
    lines.append("Folder subtotals:")
    for folder in result["ranked_reclaimable_by_folder"]:
        lines.append(f"  {folder['recoverable_bytes']} bytes, {folder['count']} candidates: {folder['folder']}")
    lines.append("Recommendation rules: LOW and regenerable → PROPOSE_DELETE_AFTER_HITL; SUPERSEDED with references → ARCHIVE_THEN_HITL; HIGH → KEEP when irreversible, otherwise OWNER_DECISION; all other cases → OWNER_DECISION.")
    lines.append("Largest protected items:")
    for item in result["largest_protected_items"]:
        lines.append(f"  {item['size']} bytes  {item['class']}  {item['path']}  ({item['protection_reason']})")
    lines.append("Proposal details:")
    for proposal in result["ranked_reclaimable"][:top]:
        lines.append(f"  {proposal['path']}: {proposal['reason']}; reversibility: {proposal['reversibility']}")
        cited = ", ".join(f"{item['file']}:{item['line']}" for item in proposal["dependencies"])
        lines.append(f"    dependencies: {cited or 'none'}; recommendation: {proposal['recommendation']}")
    lines.extend(f"Withheld {item['path']}: {item['reason']}" for item in result["withheld"])
    totals = ", ".join(
        f"{risk}={size}" for risk, size in result["recoverable_bytes_by_risk"].items()
    )
    lines.append(f"Recoverable bytes by risk: {totals}")
    hashing = result["hashing"]
    lines.append(
        f"Hashed {hashing['hashed_bytes']} bytes, not hashed {hashing['not_hashed_bytes']} "
        f"(budget {hashing['budget_bytes']}), entries scanned: {result['entries_scanned']}"
    )
    lines.append(f"Truncated: {result['truncated']}")
    lines.extend(f"  truncated root: {path}" for path in result["truncated_roots"])
    lines.extend(f"  unscanned root: {path}" for path in result["unscanned_roots"])
    lines.extend(f"Note: {note}" for note in result["notes"])
    lines.extend(f"Error reading {item['path']}: {item['error']}" for item in result["errors"])
    return "\n".join(lines)


def _write_output(path: str, body: str) -> None:
    """Create the output file exclusively, so an existing file is never written."""
    try:
        with open(path, "x", encoding="utf-8") as stream:
            print(body, file=stream)
    except OSError as exc:
        raise IntegrityError(f"cannot create --out {path}: {exc}") from exc


def _cli(argv: list[str]) -> int:
    """Parse the command line, run the report and return the exit status."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("report")
    command.add_argument("--declarations", required=True)
    command.add_argument("--json", action="store_true")
    command.add_argument("--out")
    command.add_argument("--no-git", action="store_true", help="never invoke Git or workspace inspection; protect repository-shaped trees")
    command.add_argument("--top", type=int, default=50, help="number of ranked candidates in text output")
    command.add_argument("--max-entries", type=int, default=DEFAULT_MAX_ENTRIES)
    command.add_argument("--dedup-min-bytes", type=int, default=DEFAULT_DEDUP_MIN_BYTES)
    command.add_argument("--hash-budget-bytes", type=int, default=DEFAULT_HASH_BUDGET_BYTES)
    command.add_argument("--warn-percent", type=float, default=DEFAULT_WARN_PERCENT)
    command.add_argument("--warn-bytes", type=int, default=DEFAULT_WARN_BYTES)
    command.add_argument("--critical-percent", type=float, default=DEFAULT_CRITICAL_PERCENT)
    command.add_argument("--critical-bytes", type=int, default=DEFAULT_CRITICAL_BYTES)
    arguments = parser.parse_args(argv)
    result = report(
        declarations(arguments.declarations), max_entries=arguments.max_entries,
        dedup_min_bytes=arguments.dedup_min_bytes, hash_budget_bytes=arguments.hash_budget_bytes,
        warn_percent=arguments.warn_percent, warn_bytes=arguments.warn_bytes,
        critical_percent=arguments.critical_percent, critical_bytes=arguments.critical_bytes,
        out=arguments.out, no_git=arguments.no_git,
    )
    if arguments.top < 0:
        raise IntegrityError("top must be nonnegative")
    body = json.dumps(result, indent=2, sort_keys=True) if arguments.json else _render(result, arguments.top)
    if arguments.out:
        _write_output(arguments.out, body)
    else:
        print(body)
    return 1 if any(item["status"] == "CRITICAL" for item in result["disk_status"].values()) else 0


def main(argv: list[str] | None = None) -> int:
    """Run the report CLI with the pack's stable integrity-refusal exit codes."""
    return run_cli(_cli, sys.argv[1:] if argv is None else argv)


if __name__ == "__main__":
    from artifact_lifecycle import _cli as _entry

    raise SystemExit(run_cli(_entry, sys.argv[1:]))
