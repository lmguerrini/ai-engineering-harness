"""The live dashboard's transport and snapshot adapter — a projection, not an authority.

The pack's static console (`tools/console.py` + `console/consoled.py`) answers
*what is the state of everything* by re-rendering the whole pin/history/routing
picture: 40-60 seconds of latency for one change, up to ~160 under continuous
writes, and a page that can sit unchanged — and therefore stale-looking, or
stale — for fifteen minutes. This module is the other shape: a small loopback
HTTP/SSE server that re-derives ONE cheap question every second — *where is
each project's coordinator, and how old is that reading* — and hands the
result to a presentation file it does not own.

## What this module is allowed to know

Everything here is delegated, never re-decided:

*   the STATE of a project is `continuation.derive`'s answer, computed from the
    declaration and the artifacts. There is no stored `state` field to trust
    and this adapter would not trust one: a record that carried a stale state
    sentence would be a record disagreeing with its own artifacts, and the
    derivation is what survives that (`DECISIONS.md` D23 clause 8).
*   the FIRST UNBLOCKED ACTION is the record's own first outstanding item not
    covered by a blocker, an unscoped blocker covering everything — exactly
    `projection`'s rule, mirrored.
*   FRESHNESS is computed at read time against the caller's clock and never
    stored, the rule `resource_observation` and `capacity_record` already
    hold. A stale source is a QUALITY attribute of the reading and is never
    turned into a PAUSED/COMPLETE state: a project whose record has not been
    rewritten in a month still shows the state its artifacts derive, with the
    age stated beside it.
*   CAPACITY rows are `capacity_record.read_pools` readings with their own
    freshness verdicts — declared readings, not client-side dollar estimates.
    One stored pool can carry several independent windows in its normalized
    observation, and each exposed window is its own row with its own name,
    availability, reset moment and native counters; the pool is not duplicated
    to show them, and a window the source does not expose is UNAVAILABLE on
    its own row, never absent and never zero.
*   A project with NO capacity record at all may still have quota FACTS: the
    coordinator's own qualified observer publishes the exact native records it
    derived (`resource_observation.ResourceObservation.as_record()` payloads)
    as `evidence.resource_observations`, and — ONLY where the CAPACITY.json
    path is genuinely absent, positively established as a `FileNotFoundError`
    by one no-follow `lstat` and never inferred from an unreadable one — those
    records supply the resource window rows instead. Every record is read back
    through `resource_observation.from_record` and nothing else, each reading
    carries its own billing pool, its own observed moment and its own freshness
    horizon (re-aged at read time, never borrowed from the record's rewrite),
    and the pool-intent fields a stored `capacity.Pool` declares — kind,
    window, unit — stay null, because no observation licenses inventing a pool
    that was never declared. A CAPACITY.json that is present but refused —
    malformed, oversized, quarantined, a FIFO, a symlink that resolves to
    nothing, a path whose own metadata cannot be read — is never quietly
    replaced by these rows: the refusal stays visible and the rows stay empty,
    because a fallback that hid an owning loader's refusal would be a second
    authority, and one that filled in over an unreadable `stat` would be
    guessing that a file it could not see is not there.
*   PROGRESS and ETA come only from named machine-readable evidence
    (`evidence.overview`, or a structured artifact the project itself names).
    No percentage or ETA is scraped out of prose, because a sentence that says
    "we're nearly there" is not a measurement. A named artifact is opened
    component-by-component, no-follow, from a descriptor anchored at the
    project's own directory, so neither the name it carries nor a link placed
    where it points can take the read outside the project.
*   WORKERS are the coordinator's own declared `evidence.workers` rows — actual
    job evidence supplied by the continuation, and this adapter's ONLY worker
    source: no process is probed, no account is polled, no service or framework
    is asked. Each row is aged from ITS OWN `updated_at`, never the record's
    timestamp; a requested model or provider is never promoted to an observed
    one; and no worker-derived progress or ETA exists, because a worker list is
    not a measurement of the work. A project declaring no `workers` field is
    UNAVAILABLE — never an invented zero — while an explicit empty list is a
    known zero. The `work` counts stay what they always were: waits and
    authorised items, which are not GLM agents.

## The observation budget

One observer thread, one cache, every client. Re-derivation — which may ask
the process table a question — happens only when a declared source signature
changes (the record, the capacity file, or a sentinel/output path a wait
names), when a declared deadline crossed since the last derivation, or after a
bounded floor (default five seconds) so a PROCESS wait cannot go unasked
forever. Nothing recursive, no git, no history walk, no per-second `ps` storm.
Wall-clock facts — freshness, age, elapsed — are recomputed from the CACHED
record every tick, so time can cross a staleness threshold with no source
write and the snapshot still changes.

## What this never does

It writes nothing, anywhere: no project file, no record, no registry edit. It
binds 127.0.0.1 only, validates the Host header against the configured
loopback port (a DNS-rebinding probe arrives with someone else's name and is
refused), serves exactly three GET routes, takes no path from any request, and
sends no CORS header. The browser view is a projection of durable artifacts;
it is not a scheduler, not a control surface, and not able to make the
coordinator do anything.
"""

from __future__ import annotations

import argparse
import errno
import hashlib
import json
import math
import os
import re
import stat
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import capacity_record
import continuation
import resource_observation
from errors import PreconditionError

__all__ = [
    "SCHEMA",
    "TIERS",
    "RegistryEntry",
    "load_registry",
    "build_snapshot",
    "revision_of",
    "DashboardObserver",
    "sse_frame",
    "sse_frames",
    "host_allowed",
    "route_request",
    "LiveDashboardHandler",
    "make_server",
    "serve",
    "main",
]

#: The one snapshot schema this module emits. A presentation file keyed to
#: another schema is a presentation file reading a document it was never
#: given, and the schema is how it says so.
SCHEMA = "rp-live-dashboard-1"

#: What a registry entry may be classified as. The registry names roots; a
#: tier is a classification the REGISTRY declares, and an entry that declares
#: none is `unknown` — which is a fact about the registry, not about the
#: project's state.
TIERS = ("active", "legacy", "reconciliation", "unknown")

#: The registry is local trusted configuration, so it may name roots — but it
#: is still untrusted INPUT to this reader, and every read of it is bounded.
MAX_REGISTRY_BYTES = 256 * 1024
MAX_REGISTRY_PROJECTS = 64

#: A continuation record past this size is refused before it is parsed. The
#: records this pack writes are small; one that is not is a finding, and
#: holding it would make "bounded" a word rather than a property.
MAX_RECORD_BYTES = 1024 * 1024
MAX_CAPACITY_BYTES = 1024 * 1024

#: A project-named structured artifact past this size is likewise refused.
MAX_OVERVIEW_ARTIFACT_BYTES = 64 * 1024

#: How many waits' referenced paths the signature set tracks, reports, and
#: dates. A record declaring thousands of waits still loads (that is
#: `continuation.load`'s contract) but this adapter's per-tick work over it is
#: bounded, and the bound is disclosed as a warning when it binds.
MAX_WAITS_TRACKED = 32
MAX_WAITS_REPORTED = 64

MAX_ACTIONABLE = 64
MAX_BLOCKERS = 32
#: Every text field this module re-emits is clipped to this, because the
#: browser renders it and a value of unbounded length is not a reading, it is
#: a file.
MAX_TEXT = 200
MAX_EVENT_TEXT = 200
MAX_STAGES = 200
MAX_EVENTS = 20
#: How many quarantined wait findings a project row lists before counting the
#: rest, the same bound the capacity quarantine lines keep.
_WAIT_FINDINGS_LISTED = 8
MAX_POOLS = 16
#: How many normalized windows one pool's observation may contribute as rows.
#: One billing pool can carry several independent windows (a rolling one AND a
#: weekly one), and each is a reading — but a hand-edited observation carrying
#: hundreds would make "bounded rows" a word rather than a property, so the
#: bound binds and says so as a warning.
MAX_WINDOWS_PER_POOL = 8
#: How many resource rows one project's capacity record yields in total, for
#: the same reason `MAX_POOLS` exists: pools × windows is still bounded.
MAX_RESOURCE_ROWS = 32
#: The states a declared worker row may carry. `unknown` is a fact about the
#: declaration — a row that states none, or one this vocabulary does not name,
#: is recorded as unknown rather than guessed idle, running or finished.
WORKER_STATES = ("running", "queued", "blocked", "completed", "paused", "waiting",
                 "unknown")
#: How many declared worker rows one project's `evidence.workers` may
#: contribute. The coordinator supplies its own rows from actual job evidence;
#: a declaration carrying hundreds would make "bounded rows" a word rather than
#: a property, so the bound binds and says so as a warning.
MAX_WORKERS_PER_PROJECT = 16
#: `GET /` will not serve a page larger than this. The bundled page is one
#: file this pack ships; one that has grown past this is not it.
MAX_DASHBOARD_HTML_BYTES = 2 * 1024 * 1024

#: Heartbeat cadence for an idle SSE connection. At most every fifteen
#: seconds, per the contract — a comment, not an event, so it can never be
#: mistaken for state.
HEARTBEAT_SECONDS = 15.0

#: Connected SSE clients above this are refused with 503. One shared observer
#: serves them all; the bound keeps "many browser tabs" from becoming "many
#: threads a browser can wedge open".
MAX_SSE_CLIENTS = 8

_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

#: The routes this server answers. Exact strings, compared before any
#: decoding: a path that is not byte-for-byte one of these is unknown, and
#: there is no directory, no alias and nothing to traverse into.
ROUTES = ("/", "/api/snapshot", "/events")

#: Whether this platform can open a path component RELATIVE to a directory
#: descriptor while refusing links — the capability the named-artifact boundary
#: (`_read_bounded_within`) is built on. Read once, at import: it is a fact
#: about the platform, not about whatever `os.open` currently refers to.
_OPENAT_NOFOLLOW_SUPPORTED = (
    bool(getattr(os, "O_NOFOLLOW", 0)) and os.open in os.supports_dir_fd)


# --- small shared helpers -------------------------------------------------------------


def _bounded_warnings(warnings, limit: int, *, trailing=(), capacity_first: int = 0,
                      native_first: int = 0, wait_first: int = 0) -> list[str]:
    """At most `limit` warning lines, and never a silent drop.

    The snapshot's warning arrays are bounded by contract. When there are more
    warnings than the bound, one slot says how many were not shown, so a reader
    can tell a short list from a truncated one. `trailing` lines always keep
    their slots at the end. Capacity record warnings and native observation
    notes occupy the first `capacity_first` and next `native_first` slots;
    hidden counts name each source, so a source note is never hidden behind a
    generic number. Quarantined wait findings, when there are any, occupy the
    `wait_first` slots after those, and the note says how many of them were
    hidden even when none was: a reader told that waits were quarantined is
    told whether the list shows all of them.
    """
    lines = [_clip(w) for w in warnings]
    tail = [_clip(w) for w in trailing]
    room = limit - len(tail)
    if len(lines) <= room:
        return lines + tail
    kept = lines[:room - 1]
    omitted = len(lines) - len(kept)
    hidden_capacity = max(0, capacity_first - len(kept))
    hidden_native = max(0, capacity_first + native_first - max(len(kept), capacity_first))
    note = f"{omitted} more warnings are not shown"
    if hidden_capacity:
        note += f", {hidden_capacity} of them capacity record warnings"
    if hidden_native:
        note += f", {hidden_native} of them native observation notes"
    if wait_first:
        sources_first = capacity_first + native_first
        hidden_wait = max(0, sources_first + wait_first - max(len(kept), sources_first))
        note += f", {hidden_wait} of them wait quarantine findings"
    return kept + [note] + tail


def _clip(text: object, limit: int = MAX_TEXT) -> str:
    """Any value this module re-emits, as one bounded line of text.

    The snapshot's arrays and strings are bounded by contract; this is where
    that happens, in one place, so no field can opt out by accident. Control
    characters are collapsed so a value cannot smuggle a second line into a
    place that renders one.
    """
    single = " ".join(str(text).split())
    return single if len(single) <= limit else single[: limit - 1] + "…"


def _stat_signature(path: Path) -> tuple:
    """What a cheap `stat` says about one file: enough to detect a change,
    never enough to require reading it. `(name, exists, is_file, mtime_ns,
    size)` — a missing file is a signature too, because appearing is a change.
    """
    try:
        info = path.stat()
    except OSError:
        try:
            if path.is_symlink():
                return (path.name, "broken-link", True)
        except OSError:
            pass
        return (path.name, False, False, 0, 0)
    return (path.name, True, path.is_file(), info.st_mtime_ns, info.st_size)


def _read_bounded(path: Path, limit: int, *, what: str = "the file") -> str:
    """Read at most `limit + 1` bytes from a REGULAR file, so an oversized file
    is DETECTED by the extra byte rather than held in memory — and a FIFO,
    socket or device is refused WITHOUT BLOCKING.

    The open is nonblocking and the descriptor's own type is checked before
    anything is read, because `open(2)` on a FIFO BLOCKS IN THE OPEN: a bound
    that only capped the read would still wedge the reader at the door. The
    bound is on the READ itself, never on a prior `stat` — a file that grows
    between a size check and its read is still capped, because the cap is the
    read. Raises `PreconditionError` for the two refusals this reader owns and
    `OSError` as the caller's problem to sentence."""
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    try:
        return _read_fd_bounded(descriptor, limit, what=what, path=path)
    finally:
        os.close(descriptor)  # every path: refused, capped or read


def _read_fd_bounded(descriptor: int, limit: int, *, what: str, path: Path) -> str:
    """The bounded read itself, from a descriptor the caller has already opened
    and still owns — shared by the owner readers that open a path they trust
    (`_read_bounded`) and the boundary reader that opens each component of an
    UNTRUSTED name no-follow (`_read_bounded_within`), so the regular-file
    refusal, the cap and the decode are one rule in one place. The caller
    closes the descriptor on every path; this function never opens one."""
    mode = os.fstat(descriptor).st_mode
    if not stat.S_ISREG(mode):
        raise PreconditionError(
            f"{what} is not a regular file, so it cannot be read bounded",
            path=str(path), found=oct(stat.S_IFMT(mode)))
    chunks: list[bytes] = []
    total = 0
    while total <= limit:
        chunk = os.read(descriptor, limit + 1 - total)
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
    raw = b"".join(chunks)
    if len(raw) > limit:
        raise PreconditionError(
            f"{what} is larger than this reader will hold", path=str(path),
            limit=limit, size_at_least=len(raw))
    return raw.decode("utf-8")


def _link_refusal(exc: OSError, walk: int, name: str, *, what: str, where: str) -> OSError:
    """Raise `exc` as a named LINK refusal when the component that just refused
    a no-follow open really is a symbolic link; otherwise return it untouched
    for the caller to re-raise.

    The open has ALREADY failed closed — whatever this decides, nothing further
    is ever opened on the strength of it — so the one no-follow `fstatat` here
    only WORDS the refusal; it is not a check that gates an open. It is needed
    because platforms disagree on the errno for a link a no-follow open refuses
    (`ELOOP` for the leaf on Darwin and Linux, `ENOTDIR` when the link is a
    DIRECTORY component on Darwin), and "a symbolic link was refused" is the
    sentence the operator needs, not whichever errno happened to surface."""
    if exc.errno in (errno.ELOOP, errno.EMLINK, errno.ENOTDIR):
        try:
            if stat.S_ISLNK(os.stat(name, dir_fd=walk, follow_symlinks=False).st_mode):
                raise PreconditionError(
                    f"{what} is {where}, and the project boundary refuses to follow links "
                    "out of or within the project",
                    component=name) from exc
        except OSError:
            pass  # the wording is not knowable; the original refusal stands
    return exc


def _root_link_refusal(exc: OSError, root: Path, *, what: str) -> OSError:
    """Raise `exc` as a named LINK refusal when the PROJECT ROOT itself — the
    anchor every descendant open is relative to — is a symbolic link;
    otherwise return it untouched for the caller to re-raise.

    The anchor is the one open in this boundary that takes a PATH rather than
    a component relative to a descriptor, so it is also the one place a link
    could be followed quietly: the registry resolved the root and the record
    was loaded from the real directory BEFORE this open, and the name can be
    retargeted — or aliased — in between. The open has ALREADY failed closed
    (`O_NOFOLLOW` on the final component), so the one no-follow `stat` here
    only WORDS the refusal; it is not a check that gates an open. An ANCESTOR
    of the root is a trusted path, not this boundary's to police:
    `O_NOFOLLOW` speaks only about the final component, and nothing here
    claims isolation from an administrator moving directories the registry
    never named as the boundary."""
    if exc.errno in (errno.ELOOP, errno.EMLINK, errno.ENOTDIR):
        try:
            if stat.S_ISLNK(os.stat(root, follow_symlinks=False).st_mode):
                raise PreconditionError(
                    f"{what} is not read: the project root itself is a symbolic link, and "
                    "the project boundary does not follow a link at its own anchor",
                    component=str(root)) from exc
        except OSError:
            pass  # the wording is not knowable; the original refusal stands
    return exc


def _read_bounded_within(root: Path, parts: "tuple[str, ...]", limit: int, *,
                         what: str = "the file") -> str:
    """Read at most `limit + 1` bytes from the RELATIVE `parts` under `root`,
    opening every component NO-FOLLOW from a descriptor instead of from a path.

    This is the boundary the project's own NAMED artifact is confined to.
    `evidence.overview_artifact` is free-form text in the record's contract, so
    what it names is untrusted input and the project directory is the boundary;
    a lexical refusal of absolute paths and `..` cannot see a SYMLINK, and a
    symlink inside the project — pointing out of it, or at another place inside
    it, or sitting anywhere in the middle of the name — was followed without a
    word. Deciding with `lstat` and then opening the path again is the same
    defect one step apart: the name can be retargeted between the check and the
    open, so nothing here re-resolves a path it has already looked at. The root
    is opened once as a directory with the SAME `O_NOFOLLOW` as every
    component below it — it is the one open here that takes a path, and a root
    retargeted to a link between the record load and this open would otherwise
    move the whole boundary to whatever the link names — while the root's
    ANCESTORS stay trusted paths this boundary does not police, because
    `O_NOFOLLOW` speaks only about the final component. Each component is
    opened relative to the descriptor above it with `O_NOFOLLOW` (a link is
    `ELOOP`, a non-directory is `ENOTDIR`); and the bytes come from the leaf
    descriptor that survived those refusals, so a name retargeted after the
    open still reads the file that was opened. A leaf that is a FIFO, socket or directory is refused by
    the descriptor's own metadata — the leaf open is nonblocking, so a FIFO
    cannot block in the open — and every descriptor is closed on every path,
    refused or read. Raises `PreconditionError` for the refusals this reader
    owns and `OSError` as the caller's problem to sentence. A platform without
    descriptor-relative opens or `O_NOFOLLOW` is refused outright: a boundary
    that cannot be asked for is not a boundary."""
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    if not _OPENAT_NOFOLLOW_SUPPORTED:
        raise PreconditionError(
            f"{what} is not read: this platform cannot open a named path inside a "
            "boundary without following links")
    if not parts:
        raise PreconditionError(
            f"{what} names the project root itself, which is not a file this reader reads")
    cloexec = getattr(os, "O_CLOEXEC", 0)
    step_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | nofollow | cloexec
    leaf_flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | nofollow | cloexec
    # The anchor open: a directory open of the root PATH, with no descriptor
    # to be relative to, so it carries `O_NOFOLLOW` itself — otherwise the
    # descendant discipline below would hold every name INSIDE a boundary
    # that a retargeted root had already moved.
    try:
        walk = os.open(root, step_flags)
    except OSError as exc:
        raise _root_link_refusal(exc, root, what=what)
    try:
        for name in parts[:-1]:
            try:
                step = os.open(name, step_flags, dir_fd=walk)
            except OSError as exc:
                raise _link_refusal(exc, walk, name, what=what,
                                    where=f"reached through a symbolic link ({name})")
            os.close(walk)
            walk = step
        try:
            leaf = os.open(parts[-1], leaf_flags, dir_fd=walk)
        except OSError as exc:
            raise _link_refusal(exc, walk, parts[-1], what=what,
                                where="a symbolic link")
        try:
            return _read_fd_bounded(leaf, limit, what=what, path=root.joinpath(*parts))
        finally:
            os.close(leaf)
    finally:
        os.close(walk)


def _moment(text: object) -> "datetime | None":
    """One timezone-bearing instant, or `None`.

    Unlike `continuation._moment`, a timestamp with NO offset is not silently
    read as UTC here: this module's contract requires timezone-bearing
    timestamps for ETA and start moments (a naive clock reading is ambiguous
    about which clock), and refusing it is the honest answer for those fields.
    """
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        parsed = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _epoch(moment: datetime) -> float:
    return moment.timestamp()


def _iso(now_epoch: float) -> str:
    """The house timestamp shape for an observation moment."""
    return datetime.fromtimestamp(now_epoch, tz=timezone.utc).isoformat(timespec="seconds")


def _iso_utc_z(epoch: float) -> str:
    """An epoch moment as `YYYY-MM-DDTHH:MM:SSZ` — the shape a capacity pool's
    own `resets_at`/`observed_at` fields carry (`capacity._iso_utc`), so a
    per-window reset moment is rendered in the same house shape the pool-level
    field already uses. The moment is the SOURCE's; nothing here reads a clock.
    A moment this host cannot render is a reading without one, not a crash."""
    try:
        return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (OverflowError, OSError, ValueError):
        return ""


def _finite_float(value: object) -> "float | None":
    """A finite non-boolean number, or None. The same guard `_resource_rows`
    has always applied to a pool's `remaining`, stated once so it can be
    applied to every figure a normalized window carries too: an observation
    rebuilt by its owning reader can still hold a value this module will not
    re-emit as a number, and `None` — not zero, not a string — is how this
    snapshot says a figure is not established."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _utc_moment(text: object) -> "datetime | None":
    """`continuation._moment`'s rule, for fields where the pack's own records
    are the input: naive is read as UTC, because every record this pack writes
    is unambiguous in that direction and refusing would turn a formatting
    difference into a stop."""
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        parsed = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


# --- the registry ---------------------------------------------------------------------


@dataclass(frozen=True)
class RegistryEntry:
    """One project as the registry names it: WHERE to look and how the registry
    classifies it. Never what the project's state is — that is derived, from
    the project's own artifacts, every time anybody asks."""

    id: str
    name: str
    root: Path
    tier: str = "unknown"


def load_registry(path: "str | Path") -> tuple[list[RegistryEntry], list[str]]:
    """Read the registry. The file is data, never authority.

    Same shape `console.registry` reads — `{"projects": [{"name", "root"}]}`
    or bare path strings — plus an optional `id` and `tier` per entry. An
    unreadable registry, or one with no projects list, is a refusal: a
    dashboard that silently showed nothing would be a dashboard asserting
    "no projects", which is not what a broken registry says. A registry that
    names a missing directory is NOT a refusal — that is an entry, shown as
    unreadable, because a project that vanishes from a console is worse than
    one shown broken.
    """
    target = Path(path)
    try:
        text = _read_bounded(target, MAX_REGISTRY_BYTES, what="the registry")
    except PreconditionError:
        raise
    except OSError as exc:
        raise PreconditionError("the registry cannot be read",
                                path=str(target), error=type(exc).__name__) from exc
    except UnicodeDecodeError as exc:
        raise PreconditionError("the registry is not UTF-8 text",
                                path=str(target)) from exc
    try:
        document = json.loads(text)
    except ValueError as exc:
        raise PreconditionError("the registry is not readable JSON",
                                path=str(target), error=str(exc)[:120]) from exc
    if not isinstance(document, dict) or not isinstance(document.get("projects"), list):
        raise PreconditionError(
            "a registry declares a projects list", path=str(target),
            found=type(document).__name__ if not isinstance(document, dict) else "an object without one")

    entries: list[RegistryEntry] = []
    warnings: list[str] = []
    for index, row in enumerate(document["projects"][: MAX_REGISTRY_PROJECTS]):
        position = index + 1
        if len(entries) >= MAX_REGISTRY_PROJECTS:
            break
        if isinstance(row, str):
            root_text = row
            name, tier, entry_id = None, None, None
        elif isinstance(row, dict) and row.get("root"):
            root_text = row.get("root")
            name = row.get("name")
            tier = row.get("tier")
            entry_id = row.get("id")
        else:
            warnings.append(f"registry entry {position} names no root and was skipped")
            continue
        if not isinstance(root_text, str) or not root_text.strip():
            warnings.append(f"registry entry {position} names no root and was skipped")
            continue
        root = Path(root_text.strip())
        stable = entry_id if isinstance(entry_id, str) and _ID.fullmatch(entry_id) else None
        if entry_id is not None and stable is None:
            warnings.append(
                f"registry entry {position} declares id {_clip(entry_id, 40)!r}, which is not a "
                f"short stable name; the index id is used instead")
        tier_value = "unknown"
        if tier is not None:
            if isinstance(tier, str) and tier in TIERS:
                tier_value = tier
            else:
                warnings.append(
                    f"registry entry {position} declares tier {_clip(tier, 40)!r}, which is not "
                    f"one of {', '.join(TIERS)}; recorded as unknown")
        label = name if isinstance(name, str) and name.strip() else (root.name or str(root))
        entries.append(RegistryEntry(
            id=stable or f"p{position}",
            name=_clip(label, 120),
            root=root,
            tier=tier_value,
        ))
    if len(document["projects"]) > MAX_REGISTRY_PROJECTS:
        warnings.append(
            f"the registry names {len(document['projects'])} projects; only the first "
            f"{MAX_REGISTRY_PROJECTS} are shown")
    return entries, warnings


# --- progress, from named machine-readable evidence only ------------------------------


def _a_count(value: object) -> "int | None":
    """A finite, non-boolean, nonnegative integer. JSON can deliver `true`
    (which is an `int` in Python), `1.5`, `NaN`, a numeric string or a nested
    object, and every one of them must read as *not a count* rather than as
    something a division can be performed on."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if value < 0:
        return None
    return value


def _overview_document(record: "continuation.ContinuationRecord | None", root: Path,
                       warnings: list[str]) -> "dict | None":
    """The `evidence.overview` object, or the structured artifact the project
    itself names — never both guessed together.

    The artifact path must be RELATIVE and must stay inside the project root:
    `evidence` is free-form text in the record's own contract, so a value there
    is untrusted input, and an absolute path or a `..` escape is refused with a
    sentence rather than read. The record's own directory is the boundary — and
    that boundary is ENFORCED at the open, not merely spelled on the string:
    every component of the name is opened no-follow from a descriptor anchored
    at the root (`_read_bounded_within`) — and the anchor itself is opened
    no-follow, so a symlink — out of the project, within it, partway down the
    name, at the root, or retargeted at the moment of the open —
    is a refusal, never a read of what it points at.
    """
    if record is None:
        return None
    evidence = record.evidence if isinstance(record.evidence, dict) else {}
    overview = evidence.get("overview")
    if overview is not None:
        if not isinstance(overview, dict):
            warnings.append(
                "evidence.overview is present and is not an object, so no progress reading was "
                f"taken from it (found {_clip(type(overview).__name__, 40)})")
            overview = None
    if overview is None:
        named = evidence.get("overview_artifact")
        if named is None:
            return None
        if not isinstance(named, str) or not named.strip():
            warnings.append(
                "evidence.overview_artifact is present and is not a path, so no progress reading "
                "was taken from it")
            return None
        candidate = Path(named.strip())
        if candidate.is_absolute() or ".." in candidate.parts:
            warnings.append(
                "evidence.overview_artifact must name a path inside the project; this one does "
                f"not, so it was not read ({_clip(named, 80)})")
            return None
        try:
            document = json.loads(_read_bounded_within(
                root, candidate.parts, MAX_OVERVIEW_ARTIFACT_BYTES,
                what="the named overview artifact"))
        except PreconditionError as exc:
            warnings.append(f"the named overview artifact was not read: {exc.cause}")
            return None
        except OSError as exc:
            warnings.append(
                f"the named overview artifact cannot be read ({type(exc).__name__}), so no "
                f"progress reading was taken from it")
            return None
        except ValueError as exc:
            warnings.append(
                f"the named overview artifact is not readable JSON ({str(exc)[:80]}), so no "
                f"progress reading was taken from it")
            return None
        if not isinstance(document, dict):
            warnings.append(
                "the named overview artifact is not an object, so no progress reading was taken "
                "from it")
            return None
        overview = document
    return overview


def _stages_tasks(stages: object, warnings: list[str]) -> "list[dict] | None":
    """Declared structured stages as `{id,title,status,dependency?}` rows.

    Only the four named fields are taken; a stage missing its id, title or
    status is a declaration gap and is reported, because a task row that is
    mostly `null` is a row that looks counted and is not."""
    if stages is None:
        return None
    if not isinstance(stages, list):
        warnings.append("evidence.overview.stages is present and is not a list, so no task rows "
                        "were taken from it")
        return None
    tasks: list[dict] = []
    broken = 0
    for raw in stages[: MAX_STAGES]:
        if not isinstance(raw, dict):
            broken += 1
            continue
        task_id = raw.get("id")
        title = raw.get("title")
        status = raw.get("status")
        if not (isinstance(task_id, str) and task_id.strip()
                and isinstance(title, str) and title.strip()
                and isinstance(status, str) and status.strip()):
            broken += 1
            continue
        row = {"id": _clip(task_id, 80), "title": _clip(title), "status": _clip(status, 40)}
        dependency = raw.get("dependency")
        if dependency is not None:
            # Carried as null when it is not text: the id/title/status rule is
            # the strict one, and a null dependency hides nothing.
            row["dependency"] = _clip(dependency, 80) if isinstance(dependency, str) else None
        tasks.append(row)
    if len(stages) > MAX_STAGES:
        warnings.append(
            f"evidence.overview declares {len(stages)} stages; only the first {MAX_STAGES} are "
            f"shown")
    if broken:
        warnings.append(
            f"{broken} declared stage(s) lack an id, title or status and were not shown as tasks")
    return tasks


def _progress_reading(record: "continuation.ContinuationRecord | None", root: Path,
                      now_epoch: float, warnings: list[str]) -> dict:
    """`{progress, eta, elapsed_seconds, tasks}` — each present only when the
    named evidence actually establishes it, and each refusal is a warning
    rather than a silent empty value.

    Completed and required must be finite nonnegative integers with
    `0 <= completed <= required` and `required > 0`; a label must be nonempty
    text. ETA needs a timezone-bearing `eta_at` and a nonempty documented
    `eta_basis`. `started_at` must be timezone-bearing for an elapsed figure,
    and a start in the future establishes no elapsed time at all.
    """
    out = {"progress": None, "eta": None, "elapsed_seconds": None, "tasks": []}
    overview = _overview_document(record, root, warnings)
    if overview is None:
        return out

    label = overview.get("label")
    completed = _a_count(overview.get("completed"))
    required = _a_count(overview.get("required"))
    if completed is None or required is None:
        warnings.append(
            "evidence.overview does not state completed and required as nonnegative integers, so "
            "progress is unknown rather than assumed")
    elif required <= 0:
        warnings.append("evidence.overview states required as zero, so no fraction of it is a "
                        "progress reading")
    elif completed > required:
        warnings.append(
            f"evidence.overview states {completed} completed of {required} required, which is not "
            f"a position a denominator can hold, so progress is unknown")
    elif not (isinstance(label, str) and label.strip()):
        warnings.append("evidence.overview states no label, so its counts have nothing to name "
                        "and progress is not shown")
    else:
        out["progress"] = {"completed": completed, "required": required,
                           "label": _clip(label, 120)}

    eta_at = overview.get("eta_at")
    eta_basis = overview.get("eta_basis")
    if eta_at is not None or eta_basis is not None:
        moment = _moment(eta_at)
        if moment is None:
            warnings.append(
                "evidence.overview.eta_at is not a timezone-bearing timestamp, so no ETA is "
                "shown — a clock reading without a zone is ambiguous about which clock")
        elif not (isinstance(eta_basis, str) and eta_basis.strip()):
            warnings.append(
                "evidence.overview states an ETA moment with no documented basis, so no ETA is "
                "shown — a forecast nobody can check is not a reading")
        else:
            out["eta"] = {"at": _clip(eta_at, 40), "basis": _clip(eta_basis)}

    started = _moment(overview.get("started_at"))
    if overview.get("started_at") is not None:
        if started is None:
            warnings.append(
                "evidence.overview.started_at is not a timezone-bearing timestamp, so no elapsed "
                "figure is shown")
        else:
            elapsed = now_epoch - _epoch(started)
            if elapsed < 0:
                warnings.append(
                    "evidence.overview.started_at is in the future, and a start that has not "
                    "happened establishes no elapsed time")
            else:
                out["elapsed_seconds"] = int(elapsed)

    stages = overview.get("stages")
    if stages is not None:
        tasks = _stages_tasks(stages, warnings)
        out["tasks"] = tasks or []
    return out


# --- declared workers: the coordinator's own evidence, nothing probed --------------------


def _workers_unavailable() -> dict:
    """The worker reading that establishes nothing: unavailable, no rows, and
    every count `None` — because unknown is not zero, and a project that
    declares no worker rows has not declared zero workers."""
    return {"availability": "UNAVAILABLE", "rows": [],
            "counts": {state: None for state in WORKER_STATES}}


def _worker_declared_text(raw: dict, name: str, worker_id: str,
                          warnings: list[str]) -> "str | None":
    """One optional declared text field (label, requested/observed model or
    provider) as bounded text, or `None`. A value that is not text and not null
    is a named refusal, never a stringified object that only looks like a
    reading."""
    value = raw.get(name)
    if value is None:
        return None
    if isinstance(value, str):
        return _clip(value) if value.strip() else None
    warnings.append(
        f"worker {_clip(worker_id, 40)!r} declares {name} as {_clip(type(value).__name__, 40)!r}, "
        f"which is not text; no {name.replace('_', ' ')} reading is shown")
    return None


def _worker_row(position: int, raw: object, seen: set,
                *, stale_after: float, now_epoch: float,
                warnings: list[str]) -> "dict | None":
    """One declared worker as a bounded row, or `None` when the row cannot be
    read at all.

    The row is the coordinator's own declaration and nothing else: age comes
    from the ROW's own `updated_at` (never the record's timestamp, so a freshly
    rewritten record cannot make a month-old row new), elapsed comes only from
    the row's own start/finish moments or the current clock for unfinished
    work, and a requested model or provider is carried as requested — it never
    becomes the observed one. STALE is a freshness verdict over `updated_at`
    against `stale_after`, computed independently of the state, so a paused or
    waiting worker can be FRESH and a running one STALE."""
    if not isinstance(raw, dict):
        warnings.append(
            f"evidence.workers entry {position} is not an object, so no worker reading was "
            f"taken from it")
        return None
    worker_id = raw.get("id")
    if not isinstance(worker_id, str) or not worker_id.strip() or not worker_id.isprintable():
        warnings.append(
            f"evidence.workers entry {position} declares no printable id, so it was not shown "
            f"as a worker")
        return None
    if worker_id in seen:
        warnings.append(
            f"evidence.workers entry {position} repeats the id {_clip(worker_id, 40)!r} an "
            f"earlier row already carries; the later row is not shown and nothing it says "
            f"overwrites the first")
        return None
    seen.add(worker_id)
    short = repr(_clip(worker_id, 40))

    state = raw.get("state")
    if state is None:
        state = "unknown"
    elif not (isinstance(state, str) and state in WORKER_STATES):
        warnings.append(
            f"worker {short} declares state {_clip(state, 40)!r}, which is not one of "
            f"{', '.join(WORKER_STATES)}; recorded as unknown")
        state = "unknown"

    updated_text = raw.get("updated_at")
    updated = _moment(updated_text)
    if updated_text is not None and updated is None:
        warnings.append(
            f"worker {short} declares updated_at that is not a timezone-bearing timestamp, so "
            f"the row's age is unknown")
    if updated is None:
        freshness, age_seconds = "UNKNOWN", None
    else:
        age = now_epoch - _epoch(updated)
        if age < 0:
            warnings.append(
                f"worker {short} declares updated_at in the future, and a reading from the "
                f"future is not evidence about now")
            freshness, age_seconds = "UNKNOWN", None
        else:
            age_seconds = int(age)
            freshness = "FRESH" if age <= stale_after else "STALE"

    started_text = raw.get("started_at")
    finished_text = raw.get("finished_at")
    started = _moment(started_text)
    finished = _moment(finished_text)
    if started_text is not None and started is None:
        warnings.append(
            f"worker {short} declares started_at that is not a timezone-bearing timestamp, so "
            f"no elapsed figure is shown")
    if finished_text is not None and finished is None:
        warnings.append(
            f"worker {short} declares finished_at that is not a timezone-bearing timestamp, so "
            f"no elapsed figure is shown")
    elapsed = None
    if started is not None:
        start_epoch = _epoch(started)
        if start_epoch > now_epoch:
            warnings.append(
                f"worker {short} declares started_at in the future, and a start that has not "
                f"happened establishes no elapsed time")
        elif finished_text is None and state == "completed":
            warnings.append(
                f"worker {short} declares state completed with no finished_at, and a "
                f"completion is not a duration; no elapsed figure is shown")
        elif finished_text is None:
            # Unfinished work: the current clock is the honest other endpoint.
            elapsed = int(now_epoch - start_epoch)
        elif finished is not None:
            if _epoch(finished) < start_epoch:
                warnings.append(
                    f"worker {short} declares finished_at before started_at, and a negative "
                    f"duration is not a reading; no elapsed figure is shown")
            else:
                elapsed = int(_epoch(finished) - start_epoch)
        # finished declared but unreadable: no duration is invented for it.

    def _moment_text(text: object) -> "str | None":
        return (_clip(text, 40) if isinstance(text, str) and text.strip() else None)

    return {
        "id": _clip(worker_id, 80),
        "label": _worker_declared_text(raw, "label", worker_id, warnings),
        "state": state,
        "started_at": _moment_text(started_text),
        "updated_at": _moment_text(updated_text),
        "finished_at": _moment_text(finished_text),
        "freshness": freshness,
        "age_seconds": age_seconds,
        "elapsed_seconds": elapsed,
        "model_requested": _worker_declared_text(raw, "model_requested", worker_id, warnings),
        "model_observed": _worker_declared_text(raw, "model_observed", worker_id, warnings),
        "provider_requested": _worker_declared_text(raw, "provider_requested", worker_id,
                                                    warnings),
        "provider_observed": _worker_declared_text(raw, "provider_observed", worker_id,
                                                   warnings),
    }


def _workers_reading(record: "continuation.ContinuationRecord | None", *,
                     stale_after: float, now_epoch: float,
                     warnings: list[str]) -> dict:
    """`{availability, rows, counts}` — the `evidence.workers` declaration as a
    bounded, structured reading.

    The rows are the coordinator's own, supplied from actual job evidence; this
    adapter adds no second source. Rows past `MAX_WORKERS_PER_PROJECT` are
    bounded with a warning; unreadable or duplicate rows are dropped with
    warnings. Either way the population this reading saw is INCOMPLETE, so the
    summary is a conservative PARTIAL (or, when nothing is readable,
    UNAVAILABLE) and the `counts` stay `None` per state — unknown, never the
    arithmetic of a bounded or damaged subset masquerading as the population's
    totals — never a silent last-wins overwrite. A project declaring no
    `workers` field is UNAVAILABLE; an explicit empty list establishes a known
    zero, and a declaration of at most `MAX_WORKERS_PER_PROJECT` fully readable
    rows is complete and counted as read. No progress or ETA is derived from
    any of it, and the `work` counts elsewhere in the snapshot are not touched
    by this reading."""
    if record is None or not isinstance(record.evidence, dict):
        return _workers_unavailable()
    declared = record.evidence.get("workers")
    if declared is None:
        return _workers_unavailable()
    if not isinstance(declared, list):
        warnings.append(
            f"evidence.workers is present and is not a list, so no worker reading was taken "
            f"from it (found {_clip(type(declared).__name__, 40)})")
        return _workers_unavailable()
    rows: list[dict] = []
    counts = {state: 0 for state in WORKER_STATES}
    seen: set = set()
    dropped = 0
    overflow = len(declared) > MAX_WORKERS_PER_PROJECT
    # The population-level verdicts are stated BEFORE the per-row ones: a
    # project's warnings are themselves bounded, and a wall of per-row refusals
    # must not push the verdict that the population is incomplete back out of
    # the reading entirely.
    if overflow:
        warnings.append(
            f"evidence.workers declares {len(declared)} workers; only the first "
            f"{MAX_WORKERS_PER_PROJECT} are shown, so the state totals are unknown rather "
            f"than counted from the bounded rows")
    for index, raw in enumerate(declared[:MAX_WORKERS_PER_PROJECT]):
        row = _worker_row(index + 1, raw, seen, stale_after=stale_after,
                          now_epoch=now_epoch, warnings=warnings)
        if row is None:
            dropped += 1
            continue
        rows.append(row)
        counts[row["state"]] += 1
    if not dropped and not overflow:
        return {"availability": "AVAILABLE", "rows": rows, "counts": counts}
    if dropped:
        warnings.append(
            f"{dropped} declared worker row(s) could not be read and are not shown, so the "
            f"worker summary is partial rather than complete and its state totals are "
            f"unknown, not the readable subset's arithmetic")
    if rows:
        return {"availability": "PARTIAL", "rows": rows,
                "counts": {state: None for state in WORKER_STATES}}
    return _workers_unavailable()


# --- one project ----------------------------------------------------------------------


def _wait_path(wait: "continuation.Wait", root: Path) -> "Path | None":
    """The path a wait's completion is observed at, resolved against the
    project root exactly as `continuation._observe` resolves it."""
    if not wait.path:
        return None
    target = Path(wait.path)
    return target if target.is_absolute() else root / target


def _wait_signatures(record: "continuation.ContinuationRecord | None", root: Path) -> tuple:
    """Cheap `stat` signatures for the paths live waits reference, bounded to
    `MAX_WAITS_TRACKED`. A sentinel appearing, an output root growing or a
    completion marker landing is a change in what the derivation would say,
    and this is how the cache learns of it without re-deriving to ask."""
    if record is None:
        return ()
    marks: list[tuple] = []
    for wait in record.waits[:MAX_WAITS_TRACKED]:
        if wait.retired or wait.kind not in (continuation.WaitKind.EXIT_FILE,
                                             continuation.WaitKind.PATH_EXISTS,
                                             continuation.WaitKind.OUTPUT_ROOT):
            continue
        target = _wait_path(wait, root)
        if target is not None:
            marks.append(_stat_signature(target))
    if len(record.waits) > MAX_WAITS_TRACKED:
        marks.append((f"waits-bounded-at-{MAX_WAITS_TRACKED}", True, True, 0, 0))
    return tuple(marks)


def _deadline_crossed(cache: "_ProjectCache", now_epoch: float) -> bool:
    """Whether a declared wait deadline passed SINCE the last derivation.

    Expiry is a state change with no file behind it — the deadline is
    arithmetic over `declared_at` and the clock — so a cache keyed only on
    source signatures would hold `WAITING_ON_IDENTIFIED_JOB` forever. The
    crossing is computed from the CACHED record, and crossing it is a reason
    to re-derive.
    """
    if cache.record is None or cache.derived_at_epoch <= 0:
        return False
    for wait in cache.record.waits:
        if wait.retired or wait.consumed or wait.not_beyond_seconds is None:
            continue
        try:
            bound = float(wait.not_beyond_seconds)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(bound) or bound <= 0:
            continue
        declared = _utc_moment(wait.declared_at)
        if declared is None:
            continue
        deadline = _epoch(declared) + bound
        if cache.derived_at_epoch < deadline <= now_epoch:
            return True
    return False


@dataclass
class _ProjectCache:
    """What one project's last observation established, so the next tick can
    be cheap. The record is the parsed declaration; `report` is the derived
    state as of `derived_at_epoch`. Nothing here is a STORED state — it is a
    cache of a derivation, invalidated by signature, deadline or floor."""

    record_stats: tuple = ()
    capacity_stats: tuple = ()
    wait_stats: tuple = ()
    record: "continuation.ContinuationRecord | None" = None
    load_error: str = ""
    report: "continuation.LivenessReport | None" = None
    derive_error: str = ""
    derived_at_epoch: float = 0.0
    capacity_pools: list = field(default_factory=list)
    capacity_warnings: tuple = ()
    bounded_waits: bool = False
    #: The wait entries the record was read without, one finding each. Not
    #: empty means the record is the admitted part only, and closure is blocked.
    wait_findings: tuple = ()


def _load_record(root: Path, *, max_bytes: "int | None" = None
                 ) -> tuple["continuation.ContinuationRecord | None", str]:
    """Read and parse the project's continuation record, or sentence the
    refusal. Never raises: a malformed record is a READING ("this project's
    declaration cannot be read"), not an exception in a server thread.

    `max_bytes` is opt-in and `None` by default (the legacy whole-file read);
    the bound is applied by the OWNING reader, `continuation.load`, not by a
    second parser here."""
    path = root / "CONTINUATION.json"
    try:
        return continuation.load(path, max_bytes=max_bytes), ""
    except Exception as exc:
        return None, _load_refusal(exc)


def _load_refusal(exc: Exception) -> str:
    """The sentence a refused record reads as, whichever reader refused it."""
    if isinstance(exc, PreconditionError):
        detail = exc.detail.get("error") or exc.detail.get("path") or ""
        return _clip(exc.cause + (f" ({detail})" if detail else ""))
    return _clip(f"{type(exc).__name__}: {exc}")  # the reader's own last net


def _load_record_quarantined(root: Path, *, max_bytes: "int | None" = None
                             ) -> tuple["continuation.ContinuationRecord | None", tuple, str]:
    """`_load_record` through the wait quarantine reader: `(record, findings, error)`.

    A record whose only defect is wait entries nobody can read is READ — its
    admitted part, with one finding per entry held out — rather than refused
    whole, so the dashboard shows the coordinator's position and the count
    that blocks it instead of an unreadable project. Anything else is refused
    in exactly the sentence `_load_record` gives it. Never raises."""
    path = root / "CONTINUATION.json"
    try:
        record, findings = continuation.load_with_quarantine(path, max_bytes=max_bytes)
    except Exception as exc:
        return None, (), _load_refusal(exc)
    return record, findings, ""


def _load_record_bounded(root: Path) -> tuple["continuation.ContinuationRecord | None", str]:
    """`_load_record` with this adapter's published record bound applied to the
    ACTUAL owning read — `continuation.load`'s opt-in `max_bytes` — not to a
    prior `stat`.

    The first version of this bound stat'ed the path and then handed the same
    unbounded `load` the file anyway, which bounded nothing: a file growing
    after the size check was still read whole, and a FIFO named
    CONTINUATION.json blocked in the open and wedged `--once`. The bound now
    caps the read itself, in the one parser that owns the record's semantics,
    and a nonregular file is refused without blocking."""
    return _load_record(root, max_bytes=MAX_RECORD_BYTES)


def _covered_by_a_blocker(record: "continuation.ContinuationRecord",
                          report: "continuation.LivenessReport") -> set:
    """`projection`'s rule, mirrored: a blocker naming nothing names
    everything, so an unscoped blocker covers the whole outstanding list. A
    dashboard that offered an action its own record forbids would be a reader
    that had become an authority."""
    if any(not blocker.blocks for blocker in record.blockers):
        return set(report.actionable)
    return {name for blocker in record.blockers for name in blocker.blocks}


def _events_from_record(record: "continuation.ContinuationRecord | None",
                        now_epoch: float) -> list[dict]:
    """The events a durable artifact can actually date, newest first, bounded.

    Only `CONTINUATION.json`'s own timestamps are used — `updated_at` and each
    wait's `declared_at` — plus the one derived event the pack's own event
    vocabulary names (`deadline passed`, arithmetic over durable fields). No
    event is invented from the present state, and no timestamp is guessed: an
    undateable moment contributes no event rather than an event at midnight.
    """
    if record is None:
        return []
    events: list[tuple[float, dict]] = []
    written = _utc_moment(record.updated_at)
    if written is not None:
        events.append((_epoch(written), {
            "at": _clip(record.updated_at, 40), "kind": "reading written",
            "text": "the continuation record was last rewritten",
        }))
    for wait in record.waits[:MAX_WAITS_REPORTED]:
        declared = _utc_moment(wait.declared_at)
        if declared is None:
            continue
        events.append((_epoch(declared), {
            "at": _clip(wait.declared_at, 40), "kind": "wait declared",
            "text": _clip(wait.expects or wait.job_id, MAX_EVENT_TEXT),
        }))
        if wait.not_beyond_seconds:
            try:
                bound = float(wait.not_beyond_seconds)
            except (TypeError, ValueError):
                bound = float("nan")
            if math.isfinite(bound) and bound > 0:
                due = _epoch(declared) + bound
                if due <= now_epoch:
                    events.append((due, {
                        "at": _clip(_iso(due), 40), "kind": "deadline passed",
                        "text": _clip(f"{wait.job_id}: the declared limit ran out", MAX_EVENT_TEXT),
                    }))
    events.sort(key=lambda item: item[0], reverse=True)
    return [event for _, event in events[:MAX_EVENTS]]


def _pool_row(pool, now_epoch: float) -> dict:
    """One row for a pool that carries no normalized observation: a 2.5-shaped
    declaration, rendered exactly as it always was, with the additive window
    fields present as nulls so one schema serves both shapes. A pool without an
    observation has no window name, no native counters and no established
    percentage, and `None` is what this snapshot says for each of those."""
    return {
        "pool_id": _clip(pool.pool_id, 80),
        "kind": _clip(pool.kind, 40),
        "window": _clip(pool.window, 40),
        "remaining": (float(pool.remaining)
                      if isinstance(pool.remaining, (int, float))
                      and not isinstance(pool.remaining, bool)
                      and math.isfinite(float(pool.remaining)) else None),
        "unit": _clip(pool.unit, 40),
        "freshness": _clip(pool.freshness(now_epoch), 20),
        "observed_at": _clip(pool.observed_at or "", 40) or None,
        "resets_at": _clip(pool.resets_at or "", 40) or None,
        "window_name": None,
        "native_remaining": None,
        "native_limit": None,
        "native_unit": None,
        "remaining_percentage": None,
        "availability": None,
    }


def _row_identity_text(value: object, limit: int) -> "str | None":
    """One identity field of a resource row as bounded text, or `None`.

    The pool-declared identity fields (`pool_id`, `kind`, `window`, `unit`) are
    strings a stored `capacity.Pool` validated; a native observation supplies
    only some of them, and the ones it cannot supply are `None` — this
    snapshot's word for unknown — never the string `"None"`, never `UNKNOWN`
    rendered as if it were a value, and never a zero standing in for a reading
    that was never taken.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    return _clip(value, limit)


def _observation_window_rows(observation, now_epoch: float, *, pool_id, kind, window,
                             unit, observed_at) -> list[dict]:
    """One row per window a normalized observation exposes — the shared window
    projection both resource sources render through.

    The repair this projection owed: one billing pool can carry several
    INDEPENDENT windows — a rolling five-hour one and a weekly one — and a
    display that showed only the pool's declared window kind was silently
    omitting every other window the source actually reported. The identity
    fields are the CALLER's, because they are facts about the CONTAINER: a
    stored pool supplies its own declared `pool_id`/`kind`/`window`/`unit` and
    its own reading moment, and a native observation supplies only its billing
    pool and its own observed moment, leaving the pool-intent fields null —
    an observation is facts about windows, never a declared pool.

    Everything is read through the observation's owning reader — the record
    rebuilt with `resource_observation.from_record`, the same interface
    `Pool.freshness` already uses — never re-parsed here. Each row carries the
    window's own name, its own availability, its own reset moment and its own
    native counters. Percentages travel only where the source stated one or
    the owning reader derived one from the source's own natives; a window with
    native counters and no denominator renders its counters and NO percentage.
    A window the source does not expose is UNAVAILABLE on its own row and
    cannot borrow a sibling window's freshness; UNKNOWN stays null and never
    becomes zero, and a real zero stays zero.
    """
    rows: list[dict] = []
    for exposed in observation.windows[:MAX_WINDOWS_PER_POOL]:
        availability = (exposed.availability
                        if exposed.availability in ("AVAILABLE", "UNAVAILABLE") else None)
        if availability == "UNAVAILABLE":
            # NOT the observation-level verdict: a window the source does not
            # expose establishes nothing, and the pool's other windows being
            # fresh is not this row's fact to borrow.
            freshness = "UNAVAILABLE"
        else:
            freshness = _clip(observation.freshness(now_epoch), 20)
        remaining_percentage = _finite_float(exposed.remaining_percentage)
        used = _finite_float(exposed.used_percentage)
        remaining = remaining_percentage
        if remaining is None and used is not None and 0 <= used <= 100:
            # The same rule `capacity.pool_from_observation` holds for the
            # pool-level figure: a stated used percentage is arithmetic over an
            # established source figure, and `100 - used` is the remaining one.
            remaining = 100.0 - used
        resets = _finite_float(exposed.resets_at)
        reset_text = _iso_utc_z(resets) if resets is not None else ""
        rows.append({
            "pool_id": _row_identity_text(pool_id, 80),
            "kind": _row_identity_text(kind, 40),
            "window": _row_identity_text(window, 40),
            "remaining": remaining,
            "unit": _row_identity_text(unit, 40),
            "freshness": freshness,
            "observed_at": _row_identity_text(observed_at, 40),
            "resets_at": reset_text or None,
            # The owning reader says `UNKNOWN` for a text field it does not
            # know; this snapshot's word for that is null, the same word it
            # uses for an unknown figure — never the literal string, and never
            # a value that only looks like one.
            "window_name": (_clip(exposed.name, 40)
                            if isinstance(exposed.name, str) and exposed.name.strip()
                            and exposed.name != resource_observation.UNKNOWN else None),
            "native_remaining": _finite_float(exposed.native_remaining),
            "native_limit": _finite_float(exposed.native_limit),
            "native_unit": (_clip(exposed.native_unit, 40)
                            if isinstance(exposed.native_unit, str)
                            and exposed.native_unit.strip()
                            and exposed.native_unit != resource_observation.UNKNOWN else None),
            "remaining_percentage": remaining_percentage,
            "availability": availability,
        })
    return rows


def _window_rows(pool, observation, now_epoch: float) -> list[dict]:
    """A stored pool's window rows: the pool's own declared identity around the
    shared per-window projection. The source is still ONE stored pool; these
    rows are that pool's windows, never duplicate CAPACITY pools."""
    return _observation_window_rows(
        observation, now_epoch,
        pool_id=_clip(pool.pool_id, 80),
        kind=_clip(pool.kind, 40),
        window=_clip(pool.window, 40),
        unit=_clip(pool.unit, 40),
        observed_at=_clip(pool.observed_at or "", 40) or None)


def _native_observation_rows(record: "continuation.ContinuationRecord | None",
                             now_epoch: float) -> "tuple[list[dict], list[str]]":
    """The optional native quota reading as rows, and the warnings it earned.

    `evidence.resource_observations` is the coordinator's own publication of
    the exact records its qualified observer derived — `ResourceObservation
    .as_record()` payloads — and this is the display side of that contract:
    read-only, and rebuilt through `resource_observation.from_record` and
    nothing else, so no second parser grows beside the reader that owns the
    shape. Each readable observation contributes its own billing pool's
    windows, with the READING's own observed moment and its own freshness
    horizon, so the rows re-age at read time and never borrow the record's
    rewrite timestamp. The pool-intent fields a stored `capacity.Pool` would
    declare — kind, window, unit — stay null: a reading is facts about
    windows, and no observation licenses inventing the pool around them.

    A record the owning reader refuses is dropped with a warning, never
    half-read; a repeated billing pool is a duplicate reading of one pool and
    the FIRST is kept — nothing a later record says overwrites an earlier one.
    The bounds are the existing ones — records at `MAX_POOLS`, windows per
    observation at `MAX_WINDOWS_PER_POOL`, rows at `MAX_RESOURCE_ROWS` — and
    each says so when it binds. Absent optional evidence is not a defect and
    earns no warning; an unreadable one leaves the quota unknown, never zero.
    """
    if record is None or not isinstance(record.evidence, dict):
        return [], []
    declared = record.evidence.get("resource_observations")
    if declared is None:
        return [], []
    if not isinstance(declared, list):
        return [], [
            "evidence.resource_observations is present and is not a list, so no native quota "
            f"reading was taken from it (found {_clip(type(declared).__name__, 40)})"]
    notes: list[str] = []
    readings: list = []
    seen_pools: set = set()
    unreadable = 0
    duplicates = 0
    overflow = len(declared) > MAX_POOLS
    # The population-level verdict first, as the declared-worker reading does:
    # a project's warnings are themselves bounded, and the bound that cut the
    # population must not be pushed out of the reading by per-record refusals.
    if overflow:
        notes.append(
            f"evidence.resource_observations declares {len(declared)} records; only the first "
            f"{MAX_POOLS} are shown, so the native quota reading is bounded rather than "
            f"complete")
    for index, raw in enumerate(declared[:MAX_POOLS]):
        position = index + 1
        try:
            reading = resource_observation.from_record(raw)
        except Exception as exc:  # the owning reader's refusal, as a sentence
            unreadable += 1
            notes.append(_clip(
                f"native observation record {position} could not be read back through its "
                f"own reader, so none of its windows are shown: {type(exc).__name__}: {exc}",
                MAX_TEXT))
            continue
        pool = reading.billing_pool_id
        # An UNKNOWN pool id establishes no attribution, so it is not an
        # identity two records can share: deduplicating on it would drop a
        # distinct reading on the strength of a field neither one stated.
        if isinstance(pool, str) and pool.strip() and pool != resource_observation.UNKNOWN:
            if pool in seen_pools:
                duplicates += 1
                continue
            seen_pools.add(pool)
        readings.append(reading)
    rows: list[dict] = []
    truncated = False
    for reading in readings:
        if len(reading.windows) > MAX_WINDOWS_PER_POOL:
            notes.append(_clip(
                f"the native observation for pool {reading.billing_pool_id} carries "
                f"{len(reading.windows)} windows; only the first {MAX_WINDOWS_PER_POOL} "
                f"are shown", MAX_TEXT))
        moment = _finite_float(reading.observed_at)
        pool_id = reading.billing_pool_id
        if not (isinstance(pool_id, str) and pool_id.strip()
                and pool_id != resource_observation.UNKNOWN):
            pool_id = None
        built = _observation_window_rows(
            reading, now_epoch,
            pool_id=pool_id, kind=None, window=None, unit=None,
            observed_at=(_iso_utc_z(moment) or None) if moment is not None else None)
        for row in built:
            if len(rows) >= MAX_RESOURCE_ROWS:
                truncated = True
                break
            rows.append(row)
        if truncated:
            break
    if truncated:
        notes.append(
            f"the native observations expose more than {MAX_RESOURCE_ROWS} window rows; only "
            f"the first {MAX_RESOURCE_ROWS} are shown")
    if duplicates:
        notes.append(
            f"{duplicates} native observation record(s) repeat a billing pool an earlier "
            f"reading already carries; the later record is not shown and nothing it says "
            f"overwrites the first")
    if unreadable:
        notes.append(
            f"{unreadable} native observation record(s) could not be read and are not shown, "
            f"so the native quota reading is partial rather than complete")
    return rows, notes


def _capacity_presence(path: Path) -> "tuple[str, str]":
    """One no-follow metadata probe of the capacity path: `absent`, `present`,
    `dangling`, or `unknown` — and for `unknown`, what the metadata call said.

    `Path.exists` and `os.path.lexists` cannot be this answer, because both
    collapse EVERY `OSError` to "no": on this runtime an EACCES on the exact
    file answers `False` from each, and a fallback keyed on that "no" shows the
    record's own published observations over a capacity path that is PRESENT
    and refused — a second authority standing in for a loader that never got
    to speak. Only a `FileNotFoundError` positively establishes absence; every
    other metadata failure — EACCES, EPERM, EIO, an unreadable parent, a
    symlink that cannot be resolved — is uncertainty, and uncertainty is a
    refusal with zero fallback rows, never a licence for alternative facts.

    The probe is `lstat`, which does not follow, so a dangling symlink is
    PRESENT — it has a directory entry — and only a path with no entry at all
    is `absent`. A symlink whose follow `stat` lands on nothing is `dangling`;
    one whose follow fails any other way is `unknown`. Nothing here opens the
    file, so a FIFO named CAPACITY.json still cannot block, and the owning
    reader keeps that refusal exactly as it always has."""
    def _refused(exc: BaseException) -> str:
        return f"{type(exc).__name__} (errno {exc.errno})" if isinstance(
            exc, OSError) else type(exc).__name__

    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return "absent", ""
    except OSError as exc:
        # ENOENT delivered as a plain OSError is still the one errno that
        # positively names a missing directory entry; anything else — EACCES,
        # EPERM, EIO, ENOTDIR — says the metadata could not be READ, and a file
        # whose metadata could not be read is not a file that is not there.
        if exc.errno == errno.ENOENT:
            return "absent", ""
        return "unknown", _refused(exc)
    if not stat.S_ISLNK(info.st_mode):
        return "present", ""
    try:
        os.stat(path)
    except FileNotFoundError:
        return "dangling", ""
    except OSError as exc:
        if exc.errno == errno.ENOENT:
            return "dangling", ""
        return "unknown", _refused(exc)
    return "present", ""


def _resource_rows(root: Path, cache: "_ProjectCache", now_epoch: float) -> list[dict]:
    """Declared capacity readings with their own freshness verdicts — one row
    per exposed window — or, where no capacity record exists at all, the
    coordinator's own published native observations.

    Normalised readings from `capacity_record.read_pools` — never client
    dollar estimates, never a computed cost. A pool the reader quarantined is
    a warning in the project's own list, not a row that silently vanished. A
    pool that carries a normalized observation contributes one row per window
    that observation exposes (its own name, freshness, reset moment and native
    counters); a pool without one contributes its single legacy row. Rows are
    bounded per pool and per project, and the bounds say so as warnings.

    CAPACITY.json stays authoritative whenever it is PRESENT, including when
    the owning loader refuses it: a malformed, oversized, quarantined or FIFO
    capacity path yields its refusal and NO rows, and the optional native
    observations are never used to fill the gap, because a fallback that hid
    an owning loader's refusal would be a second authority. Presence itself is
    decided by `_capacity_presence` — one no-follow `lstat`, never
    `Path.exists`/`os.path.lexists`, which collapse an unreadable `stat` into
    "absent" — so only a positively established `FileNotFoundError` hands the
    rows to the record's own published observations, and a path whose metadata
    cannot be read is this project's own named refusal with no rows at all.
    Those rows' freshness is recomputed here at read time from each reading's
    own moment, so they age with the observation clock alone."""
    path = root / "CAPACITY.json"
    stats = _stat_signature(path)
    presence, why = _capacity_presence(path)
    # The refusal MODE — and, within `unknown`, the named CAUSE of the refusal
    # — is part of the cache key, not just the stat signature: a metadata
    # refusal and a genuinely absent path can stat identically (both read as
    # "no file"), and so can two different refusals of the same present file
    # (EACCES and EIO each stat as "no file" while naming different facts), so
    # a warning — or a fallback — that outlived its cause would be the cache
    # speaking, not the source. `why` is empty for every other verdict, so
    # their identity is unchanged.
    key = (presence, why, stats)
    if presence == "absent":
        if key != cache.capacity_stats:
            cache.capacity_pools = []
            cache.capacity_stats = key
        # Recomputed on every read: no cache of these rows exists, so their
        # freshness re-ages with the caller's clock and a record rewrite that
        # carries no new observed_at cannot make them fresh.
        rows, notes = _native_observation_rows(cache.record, now_epoch)
        cache.capacity_warnings = tuple(_clip(note, MAX_TEXT) for note in notes)
        return rows
    if presence == "dangling":
        # Present but resolving to nothing: a refusal to show, never a silent
        # empty view and never a switch to alternative facts.
        if key != cache.capacity_stats:
            cache.capacity_pools = []
            cache.capacity_warnings = (
                "CAPACITY.json names a path that resolves to nothing, so no capacity "
                "reading was taken and the native observations the record publishes were "
                "not used in its place",)
            cache.capacity_stats = key
        return []
    if presence == "unknown":
        # Metadata the reader could not read: NOT absence, and never a licence
        # for the record's own observations. The refusal names what happened,
        # because "permission denied" and "input/output error" are different
        # facts for whoever has to go look at the directory.
        if key != cache.capacity_stats:
            cache.capacity_pools = []
            cache.capacity_warnings = (
                "CAPACITY.json's metadata could not be read"
                + (f" ({why})" if why else "")
                + " — not absence — so no capacity reading was taken and the record's "
                  "native observations were not used in its place",)
            cache.capacity_stats = key
        return []
    if key != cache.capacity_stats:
        try:
            # The bound is passed TO the owning reader rather than enforced by
            # a second one here: `read_pools` keeps the record's semantics, and
            # `MAX_CAPACITY_BYTES` stops being a number on the wall. A record
            # past the bound — or a FIFO named CAPACITY.json — becomes this
            # project's own warning instead of an unbounded read or a wedged
            # observer.
            pools, quarantined = capacity_record.read_pools(
                path, now=now_epoch, max_bytes=MAX_CAPACITY_BYTES)
        except Exception as exc:
            pools, quarantined = [], (f"the capacity record could not be read: "
                                      f"{_clip(type(exc).__name__ + ': ' + str(exc))}",)
        cache.capacity_pools = pools[:MAX_POOLS]
        cache.capacity_warnings = tuple(_clip(q, MAX_TEXT) for q in quarantined[:8])
        if len(quarantined) > 8:
            # Bounded, but never silent: the omitted quarantines are counted.
            cache.capacity_warnings = cache.capacity_warnings + (
                f"{len(quarantined) - 8} more capacity record entries were quarantined and are not "
                f"listed",)
        cache.capacity_stats = key
        if len(pools) > MAX_POOLS:
            cache.capacity_warnings = cache.capacity_warnings + (
                f"the capacity record declares {len(pools)} pools; only the first {MAX_POOLS} "
                f"are shown",)
        # The window and row bounds are over the CACHED pools, so they are
        # computed when the cache is filled — the same content the per-tick
        # row build below will render, judged once rather than every second.
        for pool in cache.capacity_pools:
            windows = _pool_observation_windows(pool)
            if len(windows) > MAX_WINDOWS_PER_POOL:
                cache.capacity_warnings += (
                    _clip(f"pool {pool.pool_id} carries {len(windows)} normalized windows; only "
                          f"the first {MAX_WINDOWS_PER_POOL} are shown", MAX_TEXT),)
        if _resource_row_count(cache.capacity_pools) > MAX_RESOURCE_ROWS:
            cache.capacity_warnings += (
                f"the capacity record declares more than {MAX_RESOURCE_ROWS} capacity window "
                f"rows; only the first {MAX_RESOURCE_ROWS} are shown",)
    rows: list[dict] = []
    for pool in cache.capacity_pools:
        if len(rows) >= MAX_RESOURCE_ROWS:
            break
        observation = _pool_observation(pool)
        if observation is None or not observation.windows:
            # No observation, or one that exposes no windows at all: the pool's
            # own legacy row, so a readable pool never vanishes from the view.
            rows.append(_pool_row(pool, now_epoch))
            continue
        rows.extend(_window_rows(pool, observation, now_epoch)[:MAX_RESOURCE_ROWS - len(rows)])
    return rows


def _pool_observation(pool):
    """The pool's normalized observation, rebuilt by the reader that owns its
    shape — or None when the pool does not carry one. A `capacity.Pool` has
    already validated its observation through this same interface at
    construction, so a refusal here is not expected; if one arrives anyway the
    pool keeps its legacy single row rather than losing its windows to an
    exception in a server thread."""
    if getattr(pool, "observation", None) is None:
        return None
    try:
        return resource_observation.from_record(pool.observation)
    except Exception:
        return None


def _pool_observation_windows(pool) -> tuple:
    """The pool observation's exposed windows, as the owning reader holds them
    (empty for a pool without one) — the input the row bounds are judged over."""
    observation = _pool_observation(pool)
    return observation.windows if observation is not None else ()


def _resource_row_count(pools: list) -> int:
    """How many resource rows the cached pools will render: one per exposed
    window for an observation-backed pool, one for a legacy pool, each pool
    itself capped at `MAX_WINDOWS_PER_POOL`."""
    total = 0
    for pool in pools:
        total += min(len(_pool_observation_windows(pool)) or 1, MAX_WINDOWS_PER_POOL)
    return total


def _project_snapshot(entry: RegistryEntry, cache: "_ProjectCache", *,
                      stale_after: float, now_epoch: float, trailing: tuple = ()) -> dict:
    """One project as presentation data. Every unestablishable reading is
    `null` with a warning; nothing is rendered as a healthy empty."""
    warnings: list[str] = []
    record, report = cache.record, cache.report
    quarantined = len(cache.wait_findings) if record is not None else 0
    entries = "entry" if quarantined == 1 else "entries"

    if record is None:
        warnings.append(cache.load_error or "no continuation record, so the coordinator's "
                                             "position cannot be read — which is not the same as "
                                             "there being nothing to do")
        state, state_reason = "UNKNOWN", _clip(cache.load_error or "no continuation record")
        capability = None
        next_action = None
        source_updated_at = None
        freshness, age_seconds = "UNKNOWN", None
        work = {"active": None, "queued": None, "blocked": None, "completed": None}
        # No record means no worker declaration to read: unavailable, never zero.
        workers = _workers_unavailable()
    else:
        if cache.derive_error:
            warnings.append(_clip(cache.derive_error))
            state, state_reason = "UNKNOWN", _clip(cache.derive_error)
        else:
            state = report.state
            state_reason = _clip(report.why)
        capability = _clip(record.capability, 120) or None
        covered = _covered_by_a_blocker(record, report) if report is not None else set()
        unblocked = [item for item in (report.actionable if report else ())
                     if item not in covered]
        next_action = _clip(unblocked[0]) if unblocked else None
        source_updated_at = _clip(record.updated_at, 40) or None
        written = _utc_moment(record.updated_at)
        if written is None:
            freshness, age_seconds = "UNKNOWN", None
            if record.updated_at:
                warnings.append(
                    "the record's own timestamp cannot be read, so the reading's age is unknown")
        else:
            age = now_epoch - _epoch(written)
            if age < 0:
                freshness, age_seconds = "UNKNOWN", None
                warnings.append(
                    "the record's own timestamp is in the future, and a reading from the future "
                    "is not evidence about now")
            else:
                age_seconds = int(age)
                freshness = "FRESH" if age <= stale_after else "STALE"
        observations = report.observations if report is not None else ()
        finished = report.superseded if report is not None else ()
        # UNKNOWN IS NOT ZERO. A wait whose liveness could not be established
        # (`pid: "not-a-pid"`, an output root that cannot be classified) makes
        # the number of running workers UNESTABLISHED — counting it as 0 is
        # counting a missing observation as an observation of nothing, and a
        # dashboard that rendered 0 workers over an unreadable record would be
        # asserting the very thing it failed to read. Counts the record itself
        # establishes (queued, blocked) stand; the observation-dependent ones
        # become null with a warning. Never inferred from tier or prose.
        if report is None:
            work = {"active": None, "queued": None,
                    "blocked": len(record.blockers), "completed": None}
        elif cache.wait_findings or report.unobservable:
            # A WAIT NOBODY COULD READ is a worker nobody can count: the
            # admitted waits' observations are not all of them, so the number
            # running is not established either.
            if cache.wait_findings:
                warnings.append(
                    f"the number of running workers is not established ({quarantined} wait "
                    f"{entries} quarantined); an unreadable observation is not proof of zero")
            if report.unobservable:
                warnings.append(
                    "the number of running workers is not established (job(s) "
                    f"{', '.join(report.unobservable[:4])}"
                    + (", …" if len(report.unobservable) > 4 else "")
                    + "); an unreadable observation is not proof of zero")
            work = {"active": None, "queued": len(unblocked),
                    "blocked": len(record.blockers), "completed": len(finished)}
        else:
            running = sum(1 for o in observations if o.finished is False)
            work = {"active": running, "queued": len(unblocked),
                    "blocked": len(record.blockers), "completed": len(finished)}
        # The declared-worker reading: the coordinator's own evidence rows,
        # aged per row, structurally separate from the work counts above.
        workers = _workers_reading(record, stale_after=stale_after, now_epoch=now_epoch,
                                   warnings=warnings)

    reading = _progress_reading(record, entry.root, now_epoch, warnings)
    resources = _resource_rows(entry.root, cache, now_epoch)
    # Source notes are listed first (see `_bounded_warnings`).

    blockers: list[dict] = []
    if record is not None:
        for blocker in record.blockers[:MAX_BLOCKERS]:
            blockers.append({
                "kind": _clip(blocker.kind, 20),
                "detail": _clip(blocker.detail),
                "blocks": [_clip(name, 120) for name in blocker.blocks[:MAX_BLOCKERS]],
            })
        if len(record.blockers) > MAX_BLOCKERS:
            warnings.append(
                f"the record declares {len(record.blockers)} blockers; only the first "
                f"{MAX_BLOCKERS} are shown")
        if len(record.actionable) > MAX_ACTIONABLE:
            warnings.append(
                f"the record declares {len(record.actionable)} authorised items; work counts are "
                f"computed over all of them, only the first unblocked one is shown as next action")

    def _verification_row(name: object, value: object) -> dict:
        """Keep the legacy fields while exposing a bounded, typed reading."""
        if isinstance(value, str):
            kind = "text"
        elif isinstance(value, dict):
            kind = "record"
        elif isinstance(value, list):
            kind = "list"
        else:
            kind = "other"

        schema = (value.get("schema") if isinstance(value, dict) else None)
        if schema not in ("rp-mission-1", "rp-coordination-1"):
            schema = None
        summary: dict = {}
        if kind == "text":
            summary["status"] = _clip(value)
        elif schema == "rp-mission-1":
            for key in ("scope", "observed_at", "population_id"):
                field = value.get(key)
                if isinstance(field, str):
                    summary[key] = _clip(field, 200)
            if isinstance(value.get("complete"), bool):
                summary["complete"] = value["complete"]
            if isinstance(value.get("declared_tasks"), int) and not isinstance(value.get("declared_tasks"), bool):
                summary["declared_tasks"] = value["declared_tasks"]
            if isinstance(value.get("capabilities"), list):
                summary["capabilities"] = len(value["capabilities"])
        elif schema == "rp-coordination-1":
            for key in ("mode", "observed_at"):
                field = value.get(key)
                if isinstance(field, str):
                    summary[key] = _clip(field, 200)
            if isinstance(value.get("assignments"), list):
                summary["assignments"] = len(value["assignments"])
        elif kind == "record":
            keys = sorted((key for key in value if isinstance(key, str)), key=lambda key: key)
            summary["fields"] = [_clip(key, 80) for key in keys[:24]]
            scalars = {}
            for key in keys:
                field = value[key]
                if isinstance(field, (str, int, float, bool)) and not isinstance(field, (dict, list)):
                    if isinstance(field, str):
                        scalars[_clip(key, 80)] = _clip(field, 120)
                    elif isinstance(field, bool) or isinstance(field, int):
                        scalars[_clip(key, 80)] = field
                    else:
                        import math
                        if math.isfinite(field):
                            scalars[_clip(key, 80)] = field
                    if len(scalars) >= 6:
                        break
            summary["scalars"] = scalars
        elif kind == "list":
            summary["items"] = len(value)

        if isinstance(value, str):
            detail = value
        else:
            try:
                detail = json.dumps(value, ensure_ascii=False, indent=2, default=str)
            except Exception:
                try:
                    detail = str(value)
                except Exception:
                    detail = "[unavailable]"
        truncated = len(detail) > 4000
        detail = detail[:4000]
        try:
            legacy_value = _clip(value if isinstance(value, str) else json.dumps(value, default=str)[:MAX_TEXT])
        except Exception:
            try:
                legacy_value = _clip(str(value))
            except Exception:
                legacy_value = "[unavailable]"
        return {
            "name": _clip(name, 80), "value": legacy_value,
            "kind": kind, "schema": schema, "summary": summary,
            "detail": detail, "detail_truncated": truncated,
        }

    verification = []
    if record is not None and isinstance(record.evidence, dict):
        for name in sorted(record.evidence):
            # `overview` has its own structured reading, and `workers` and the
            # native `resource_observations` now have ones too: re-emitting any
            # of them as clipped generic JSON would say the same thing twice,
            # once without its contract.
            if name in ("overview", "overview_artifact", "workers",
                        "resource_observations"):
                continue
            value = record.evidence[name]
            verification.append(_verification_row(name, value))
            if len(verification) >= MAX_EVENTS:
                break

    # QUARANTINED WAITS: the findings lead the ordinary warnings (after the
    # capacity and native lines, which keep their own slots), the first ones
    # listed and the rest counted; and one reserved line, kept whatever else
    # crowds the bounded list, says the count and that closure is blocked.
    wait_lines: list[str] = []
    reserved: tuple = ()
    if quarantined:
        wait_lines = [_clip(finding) for finding in cache.wait_findings[:_WAIT_FINDINGS_LISTED]]
        if quarantined > _WAIT_FINDINGS_LISTED:
            wait_lines.append(f"{quarantined - _WAIT_FINDINGS_LISTED} more wait entries were "
                              "quarantined and are not listed")
        reserved = (f"CONTINUATION.json: {quarantined} wait {entries} quarantined; "
                    "closure blocked",)

    return {
        "id": entry.id,
        "name": entry.name,
        "tier": entry.tier,
        "state": state,
        "state_reason": state_reason,
        "capability": capability,
        "next_action": next_action,
        "source_updated_at": source_updated_at,
        "freshness": freshness,
        "age_seconds": age_seconds,
        "progress": reading["progress"],
        "eta": reading["eta"],
        "elapsed_seconds": reading["elapsed_seconds"],
        "work": work,
        "workers": workers,
        "blockers": blockers,
        "tasks": reading["tasks"][: MAX_STAGES],
        "events": _events_from_record(record, now_epoch),
        "verification": verification,
        "resources": resources,
        "warnings": _bounded_warnings(list(cache.capacity_warnings) + wait_lines + warnings, 16,
                                      trailing=reserved + tuple(trailing),
                                      capacity_first=(len(cache.capacity_warnings)
                                                      if cache.capacity_stats[0] != "absent" else 0),
                                      native_first=(len(cache.capacity_warnings)
                                                    if cache.capacity_stats[0] == "absent" else 0),
                                      wait_first=len(wait_lines)),
    }


def _observe_project(entry: RegistryEntry, cache: "_ProjectCache | None", *,
                     stale_after: float, now_epoch: float,
                     derive_floor: float) -> "_ProjectCache":
    """Refresh one project's cache as far as the observation budget allows and
    return it. Re-derives only on a signature change, a deadline crossing, or
    the floor; freshness, age and elapsed are recomputed by
    `_project_snapshot` from the cached record every call, which is how
    wall-clock aging changes the snapshot with no source write."""
    root = entry.root
    record_stats = _stat_signature(root / "CONTINUATION.json")
    if cache is None or cache.record_stats != record_stats:
        # This adapter's published record bound, applied to the owning read.
        record, wait_findings, load_error = _load_record_quarantined(
            root, max_bytes=MAX_RECORD_BYTES)
        cache = _ProjectCache(record_stats=record_stats, record=record, load_error=load_error,
                              wait_findings=wait_findings)
    wait_stats = _wait_signatures(cache.record, root)
    must_derive = (
        (cache.report is None and cache.record is not None and not cache.load_error)
        or wait_stats != cache.wait_stats
        or _deadline_crossed(cache, now_epoch)
        or (cache.record is not None and now_epoch - cache.derived_at_epoch >= derive_floor)
    )
    if must_derive and cache.record is not None and not cache.load_error:
        try:
            # THE ONLY DERIVATION SITE, for the snapshot, the observer's ticks
            # and Mission Control alike: quarantined waits block closure on
            # every path, the cached one included.
            cache.report = continuation.derive_with_quarantine(
                cache.record, cache.wait_findings, relative_to=root, now=_iso(now_epoch))
            cache.derive_error = ""
        except Exception as exc:  # a saved record is untrusted input; a state, not a traceback
            cache.report = None
            cache.derive_error = _clip(
                f"the continuation record could not be derived: {type(exc).__name__}: {exc}")
        cache.wait_stats = wait_stats
        cache.derived_at_epoch = now_epoch
    elif cache.load_error and cache.record is None:
        cache.wait_stats = wait_stats
        cache.derived_at_epoch = now_epoch
    return cache


# --- the snapshot ---------------------------------------------------------------------


def _volatile_stripped(snapshot: dict) -> dict:
    """The snapshot with the fields that move with the observation clock
    alone removed. What remains is the CONTENT; its digest is the revision, so
    two observations of unchanged content share a revision and only a
    meaningful change — state, freshness verdict, a count, a warning — mints
    a new one. The revision's OWN field is stripped too: it is derived from
    this digest, and feeding it back would change the digest with every value
    it names — a signature that signs itself is not a signature of anything.
    A declared worker's `age_seconds`/`elapsed_seconds` move with the clock the
    same way the project's own do, so they are stripped per row too — while the
    row's freshness VERDICT stays, because crossing the staleness horizon is
    content."""
    trimmed = {key: value for key, value in snapshot.items()
               if key not in ("observed_at", "revision")}
    projects: list[dict] = []
    for project in snapshot.get("projects", []):
        row = {key: value for key, value in project.items()
               if key not in ("age_seconds", "elapsed_seconds")}
        declared = row.get("workers")
        if isinstance(declared, dict):
            kept = dict(declared)
            worker_rows = kept.get("rows")
            if isinstance(worker_rows, list):
                kept["rows"] = [
                    {key: value for key, value in worker.items()
                     if key not in ("age_seconds", "elapsed_seconds")}
                    if isinstance(worker, dict) else worker
                    for worker in worker_rows]
            row["workers"] = kept
        projects.append(row)
    trimmed["projects"] = projects
    return trimmed


def revision_of(snapshot: dict) -> str:
    """The stable content signature: sixteen hex characters of SHA-256 over
    the content with the observation clock's own fields and the revision
    itself stripped. Recomputing this over a parsed snapshot reproduces the
    revision the snapshot carries — that round trip is what makes the SSE
    `id:` line a content id rather than a random one."""
    payload = json.dumps(_volatile_stripped(snapshot), sort_keys=True,
                         separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def build_snapshot(registry_path: "str | Path", *, stale_after: float = 3600.0,
                   now: "float | None" = None, clock=time.time) -> dict:
    """One complete snapshot, derived now. This is `--once` and the observer's
    first pass: no cache, no server, no socket — the whole snapshot contract
    in one call a test can make against fixtures."""
    if now is None:
        now = clock()
    if not (isinstance(stale_after, (int, float)) and math.isfinite(stale_after)
            and stale_after > 0):
        raise PreconditionError("--stale-after is a positive number of seconds",
                                found=repr(stale_after))
    entries, warnings = load_registry(registry_path)
    projects = []
    for entry in entries:
        try:
            cache = _observe_project(entry, None, stale_after=stale_after,
                                     now_epoch=now, derive_floor=0.0)
            projects.append(_project_snapshot(entry, cache, stale_after=stale_after,
                                              now_epoch=now))
        except Exception as exc:  # the project, not the dashboard, is what breaks
            projects.append({
                "id": entry.id, "name": entry.name, "tier": entry.tier,
                "state": "UNKNOWN",
                "state_reason": _clip(f"the project could not be observed: "
                                      f"{type(exc).__name__}: {exc}"),
                "capability": None, "next_action": None, "source_updated_at": None,
                "freshness": "UNKNOWN", "age_seconds": None, "progress": None, "eta": None,
                "elapsed_seconds": None,
                "work": {"active": None, "queued": None, "blocked": None, "completed": None},
                "workers": _workers_unavailable(),
                "blockers": [], "tasks": [], "events": [], "verification": [],
                "resources": [],
                "warnings": [_clip(f"the project could not be observed: "
                                   f"{type(exc).__name__}")],
            })
    snapshot = {
        "schema": SCHEMA,
        "observed_at": _iso(now),
        "revision": "",
        "projects": projects,
        "warnings": _bounded_warnings(warnings, 32),
    }
    snapshot["revision"] = revision_of(snapshot)
    return snapshot


# --- the shared observer --------------------------------------------------------------


class DashboardObserver:
    """One observation loop and one cache, shared by every HTTP and SSE
    client. A dashboard with one poll per browser tab is a dashboard whose
    cost scales with the number of tabs open, and the expensive question —
    what did the artifacts change to — is asked once per interval regardless.

    The clock is injected so a rehearsal can age a reading without waiting,
    and so freshness is an input rather than an ambient fact.
    """

    def __init__(self, registry_path: "str | Path", *, interval: float = 1.0,
                 stale_after: float = 3600.0, derive_floor: float = 5.0,
                 clock=time.time) -> None:
        if not (isinstance(interval, (int, float)) and math.isfinite(interval) and interval > 0):
            raise PreconditionError("--interval is a positive number of seconds",
                                    found=repr(interval))
        if not (isinstance(derive_floor, (int, float)) and math.isfinite(derive_floor)
                and derive_floor >= 0):
            raise PreconditionError("the derive floor is a nonnegative number of seconds",
                                    found=repr(derive_floor))
        self.registry_path = Path(registry_path)
        self.interval = interval
        self.stale_after = stale_after
        self.derive_floor = derive_floor
        self.clock = clock
        self._lock = threading.Lock()
        self._condition = threading.Condition(self._lock)
        self._cache: dict[str, _ProjectCache] = {}
        self._latest: "dict | None" = None
        #: The entries the last SUCCESSFUL registry read named, so a registry
        #: that fails under a running server can degrade to named, aged, last
        #: known readings instead of freezing the last healthy snapshot whole.
        self._entries: list[RegistryEntry] = []

    def refresh(self, now_epoch: "float | None" = None) -> str:
        """Build the current snapshot through the cache and publish it. Every
        caller — the loop thread, a test, a first HTTP request — gets the same
        single observation pass; the revision is returned so a caller can tell
        whether anything meaningful moved.

        A registry that cannot be read is PUBLISHED as a degraded snapshot, not
        swallowed: the loop keeps its last known projects, labelled as such,
        ages them on the observation clock, and mints a new revision naming the
        failure — so a connected client learns the source went away instead of
        watching a fresh-looking page lie by omission."""
        if now_epoch is None:
            now_epoch = self.clock()
        try:
            entries, warnings = load_registry(self.registry_path)
        except Exception as exc:
            return self._publish(self._degraded_snapshot(now_epoch, exc))
        self._entries = entries
        projects = []
        for entry in entries:
            try:
                cache = _observe_project(
                    entry, self._cache.get(entry.id), stale_after=self.stale_after,
                    now_epoch=now_epoch, derive_floor=self.derive_floor)
                self._cache[entry.id] = cache
                projects.append(_project_snapshot(entry, cache, stale_after=self.stale_after,
                                                  now_epoch=now_epoch))
            except Exception as exc:
                projects.append({
                    "id": entry.id, "name": entry.name, "tier": entry.tier,
                    "state": "UNKNOWN",
                    "state_reason": _clip(f"the project could not be observed: "
                                          f"{type(exc).__name__}: {exc}"),
                    "capability": None, "next_action": None, "source_updated_at": None,
                    "freshness": "UNKNOWN", "age_seconds": None, "progress": None, "eta": None,
                    "elapsed_seconds": None,
                    "work": {"active": None, "queued": None, "blocked": None, "completed": None},
                    "workers": _workers_unavailable(),
                    "blockers": [], "tasks": [], "events": [], "verification": [],
                    "resources": [],
                    "warnings": [_clip(f"the project could not be observed: "
                                       f"{type(exc).__name__}")],
                })
        snapshot = {
            "schema": SCHEMA,
            "observed_at": _iso(now_epoch),
            "revision": "",
            "projects": projects,
            "warnings": _bounded_warnings(warnings, 32),
        }
        return self._publish(snapshot)

    def _publish(self, snapshot: dict) -> str:
        """Stamp the content revision and swap it in as the latest, waking every
        SSE waiter when the revision is new. The one place `_latest` changes."""
        snapshot["revision"] = revision_of(snapshot)
        with self._condition:
            previous = self._latest["revision"] if self._latest else None
            self._latest = snapshot
            if previous != snapshot["revision"]:
                self._condition.notify_all()
        return snapshot["revision"]

    def _degraded_snapshot(self, now_epoch: float, exc: Exception) -> dict:
        """A snapshot that NAMES the source failure instead of freezing the last
        healthy one.

        The first version of this loop swallowed the failure and kept the last
        good `_latest` forever: no warning, freshness frozen at FRESH, and a
        client watching a deleted registry saw a healthy dashboard for as long
        as the server ran. Here the last known projects are kept and LABELLED,
        their freshness is recomputed against the CURRENT clock — the
        observation clock keeps aging cached sources while the source is
        unavailable — and their states stay the last derived states: no PAUSED,
        no terminal verdict, no second authority, and `source_updated_at` stays
        exactly what the record said, so old evidence is never retimestamped as
        fresh. UNKNOWN is acceptable wherever freshness cannot be established.
        """
        if isinstance(exc, PreconditionError):
            detail = exc.detail.get("path") or ""
            cause = exc.cause + (f" ({detail})" if detail else "")
        else:
            cause = f"{type(exc).__name__}: {exc}"
        label = ("the registry could not be read, so this row is the last known reading and "
                 "its age keeps growing")
        projects = []
        for entry in self._entries:
            cache = self._cache.get(entry.id)
            if cache is None:
                continue
            try:
                # The degraded label keeps its slot inside the one bounding step,
                # so the omitted-warning count stays exact.
                project = _project_snapshot(entry, cache, stale_after=self.stale_after,
                                            now_epoch=now_epoch, trailing=(label,))
            except Exception:
                continue  # the degraded pass never raises; a row it cannot render is dropped
            projects.append(project)
        snapshot = {
            "schema": SCHEMA,
            "observed_at": _iso(now_epoch),
            "revision": "",
            "projects": projects,
            "warnings": [_clip(
                f"the registry could not be read ({_clip(cause)}), so the projects below are "
                f"the last known readings, aged on the observation clock and not re-established "
                f"until it returns")][:32],
        }
        return snapshot

    def snapshot(self) -> dict:
        """The latest snapshot, building one on first ask. Thread-safe: the
        build happens outside the lock (there is one builder at a time in the
        server; a first concurrent ask may build twice, harmlessly) and only
        the swap is locked."""
        with self._lock:
            latest = self._latest
        if latest is not None:
            return latest
        self.refresh()
        with self._lock:
            return self._latest  # type: ignore[return-value]

    def revision(self) -> str:
        latest = self.snapshot()
        return latest["revision"]

    def wait_for_change(self, seen: str, timeout: float) -> "str | None":
        """Block until the revision moves past `seen`, or timeout. Returns the
        new revision or `None`. This is the seam the SSE writers wait on — one
        condition, one notifier, no per-client polling of the sources."""
        deadline = time.monotonic() + timeout
        with self._condition:
            while True:
                current = self._latest["revision"] if self._latest else None
                if current is not None and current != seen:
                    return current
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                self._condition.wait(remaining)

    def run(self, stop: threading.Event) -> None:
        """The observation loop: refresh, sleep the interval, repeat, until
        stopped. One thread, one cache — the shared observer. A tick that
        cannot complete (a registry deleted under a running server, a disk
        error) is survived AND PUBLISHED: `refresh` degrades to named, aged,
        last known readings rather than dying, and a tick that fails past even
        that is skipped while the loop tries again, because a dashboard that
        died with its registry would be a dashboard asserting nothing
        happened."""
        while not stop.is_set():
            try:
                self.refresh()
            except Exception:
                pass
            stop.wait(self.interval)


# --- SSE, as pure functions first -----------------------------------------------------


def sse_frame(snapshot: dict) -> str:
    """One SSE `snapshot` event: `event:` line, `id:` the content revision,
    `data:` the whole snapshot as one JSON line. A reconnecting client asks
    for this frame first and is caught up in one message, because there is no
    incremental history to replay — the snapshot IS the state."""
    payload = json.dumps(snapshot, separators=(",", ":"), default=str)
    return f"event: snapshot\nid: {snapshot['revision']}\ndata: {payload}\n\n"


def sse_frames(source, *, stop: threading.Event, heartbeat_every: float = HEARTBEAT_SECONDS,
               clock=time.monotonic, sleep=time.sleep, tick: float = 0.2):
    """The SSE stream a `/events` connection writes, as a generator of frames.

    Kept pure — no socket, no server — so the change/heartbeat/reconnect
    behaviour is testable without binding anything: `source` needs only
    `snapshot()`. The connection sends the current snapshot immediately, then
    a new frame on every meaningful revision change, and a heartbeat comment
    at most every `heartbeat_every` seconds while idle so a proxy cannot time
    the connection out. Heartbeats are comments and can never be read as
    state; a content frame resets the heartbeat clock.
    """
    current = source.snapshot()
    sent = current["revision"]
    yield sse_frame(current)
    next_heartbeat = clock() + heartbeat_every
    while not stop.is_set():
        sleep(tick)
        current = source.snapshot()
        if current["revision"] != sent:
            sent = current["revision"]
            next_heartbeat = clock() + heartbeat_every
            yield sse_frame(current)
            continue
        if clock() >= next_heartbeat:
            next_heartbeat = clock() + heartbeat_every
            yield ": keep-alive\n\n"


# --- HTTP: routing, host validation, the handler ---------------------------------------


def route_request(method: str, raw_path: str) -> tuple[str, str]:
    """Map a request to one of the three routes, or name the refusal.

    The path is compared EXACTLY, query string aside, before any decoding: a
    route is a literal string this server chose, so `/../etc/passwd`,
    `/api/snapshot/extra` and `/%2e%2e/` are all simply unknown, and there is
    no filesystem behind any of them for a traversal to reach. Only GET is
    answered — this server has no writes, so it has no other verb."""
    route = urlsplit(raw_path).path
    if method != "GET":
        return "", "method-not-allowed"
    if route in ROUTES:
        return route, ""
    return "", "not-found"


def host_allowed(host_header: "str | None", port: int) -> bool:
    """Whether the Host header names THIS loopback server on THIS port.

    DNS-rebinding protection: a page fetched at `http://evil.example:8787`
    arrives with `Host: evil.example:8787`, and a browser's same-origin rules
    would let that page read responses a name-based check admitted. The header
    must name the loopback address or `localhost` AND the configured port,
    exactly, case-insensitively — no wildcard, no missing port, no other name.
    """
    if not host_header:
        return False
    host = host_header.strip().lower()
    return host in (f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}")


#: The content security policy for the bundled page: nothing from anywhere
#: except this origin, inline script and style because the bundle is one file,
#: and no framing. The page renders untrusted fields as text; the policy is
#: the second wall behind that.
_CSP = ("default-src 'none'; script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline'; connect-src 'self'; "
        "img-src 'self' data:; font-src 'self'; base-uri 'none'; "
        "form-action 'none'; frame-ancestors 'none'")


class LiveDashboardHandler(BaseHTTPRequestHandler):
    """Read-only GET-only loopback handler: the page, the snapshot, the
    stream. Writes nothing, serves no file a request names, and answers no
    verb that could.

    All configuration lives on the SERVER instance `make_server` built — never
    on this class, where a second server would silently share the first one's
    observer, port and page.
    """

    server_version = "rp-live-dashboard/1"
    protocol_version = "HTTP/1.1"

    @property
    def observer(self) -> "DashboardObserver":
        return self.server.observer  # type: ignore[attr-defined]

    @property
    def dashboard_port(self) -> int:
        return self.server.dashboard_port  # type: ignore[attr-defined]

    @property
    def html_path(self) -> "Path | None":
        return getattr(self.server, "html_path", None)

    @property
    def sse_slots(self) -> "threading.BoundedSemaphore":
        return getattr(self.server, "sse_slots", None)

    @property
    def stop_event(self) -> "threading.Event":
        return getattr(self.server, "stop_event", None) or threading.Event()

    def log_message(self, fmt: str, *args) -> None:  # quiet by default
        pass

    # -- plumbing ---------------------------------------------------------------------

    def _refuse(self, status: int, sentence: str, *, allow: str = "") -> None:
        body = (sentence + "\n").encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if allow:
            self.send_header("Allow", allow)
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def _serve_bytes(self, body: bytes, content_type: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        # No CORS header is sent anywhere in this server: absent means the
        # browser's same-origin default, which is the whole policy here.
        self.send_header("Content-Security-Policy", _CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    # -- the three routes ----------------------------------------------------------------

    def _dashboard_page(self) -> None:
        """`GET /` serves exactly the bundled `dashboard.html` — one file this
        pack ships, never a directory, never a path anyone asked for. The UI
        is delivered independently of this server, so a missing page is 503
        with a sentence, not an error, and `--once` never reads it at all."""
        path = self.html_path
        if path is None or not path.is_file():
            self._refuse(503, "dashboard.html is not present; the UI is delivered separately "
                              "from this server")
            return
        try:
            with open(path, "rb") as handle:
                body = handle.read(MAX_DASHBOARD_HTML_BYTES + 1)
        except OSError:
            self._refuse(503, "dashboard.html could not be read")
            return
        if len(body) > MAX_DASHBOARD_HTML_BYTES:
            self._refuse(503, "dashboard.html is larger than this server will serve")
            return
        self._serve_bytes(body, "text/html; charset=utf-8")

    def _api_snapshot(self) -> None:
        try:
            snapshot = self.observer.snapshot()
        except Exception as exc:
            self._refuse(503, f"no snapshot could be built: {type(exc).__name__}")
            return
        body = json.dumps(snapshot, indent=2, default=str).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _events(self) -> None:
        """The SSE stream. One shared observer behind every connection; each
        connection only writes. A connection that goes away is noticed on the
        next write — the socket times out, the write fails, the thread ends.
        Bounded slots, so a wedged browser cannot accumulate threads."""
        slots = self.sse_slots
        if slots is not None and not slots.acquire(blocking=False):
            self._refuse(503, f"this server holds at most {MAX_SSE_CLIENTS} dashboard stream "
                              f"connections")
            return
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.connection.settimeout(HEARTBEAT_SECONDS + 5.0)
            self.close_connection = True
            for frame in sse_frames(self.observer, stop=self.stop_event):
                self.wfile.write(frame.encode("utf-8"))
                self.wfile.flush()
        except Exception:
            # A client that went away, a socket that timed out, or a snapshot
            # that could not be built: the connection is closed either way and
            # the thread ends here. A stream must never take the server down.
            pass
        finally:
            if slots is not None:
                slots.release()
            self.close_connection = True

    # -- dispatch ----------------------------------------------------------------------

    def do_GET(self) -> None:
        if not host_allowed(self.headers.get("Host"), self.dashboard_port):
            # A Host this server did not expect is a request from somewhere
            # this server was never pointed at; refusing it is the whole
            # DNS-rebinding defence, so it is 400 and closed.
            self._refuse(400, "this server answers loopback requests only")
            return
        route, problem = route_request(self.command, self.path)
        if problem == "method-not-allowed":
            self._refuse(405, "this server answers GET only", allow="GET")
            return
        if problem == "not-found":
            self._refuse(404, "no such route")
            return
        if route == "/":
            self._dashboard_page()
            return
        if route == "/api/snapshot":
            self._api_snapshot()
            return
        if route == "/events":
            self._events()
            return
        self._refuse(404, "no such route")

    def do_HEAD(self) -> None:
        # A HEAD response carries headers and no body — writing one anyway is
        # a protocol violation some clients treat as a broken connection.
        self.send_response(405)
        self.send_header("Allow", "GET")
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.close_connection = True

    def do_POST(self) -> None:
        self._refuse(405, "this server is read-only and answers GET only", allow="GET")

    do_PUT = do_POST
    do_DELETE = do_POST
    do_PATCH = do_POST
    do_OPTIONS = do_POST


def make_server(observer: DashboardObserver, *, port: int,
                html_path: "str | Path | None" = None) -> ThreadingHTTPServer:
    """Build (and bind) the loopback server. Binding happens here, once, on
    127.0.0.1 only — there is no flag that points this server anywhere else,
    because a dashboard that listened off-loopback would be a control surface
    the contract never authorised."""
    if not (isinstance(port, int) and 1 <= port <= 65535):
        raise PreconditionError("--port is a loopback port number", found=repr(port))
    if html_path is None:
        html_path = Path(__file__).resolve().parent / "dashboard.html"
    server = ThreadingHTTPServer(("127.0.0.1", port), LiveDashboardHandler)
    server.daemon_threads = True
    server.observer = observer  # type: ignore[attr-defined]
    server.dashboard_port = port  # type: ignore[attr-defined]
    server.html_path = Path(html_path)  # type: ignore[attr-defined]
    server.sse_slots = threading.BoundedSemaphore(MAX_SSE_CLIENTS)  # type: ignore[attr-defined]
    server.stop_event = threading.Event()  # type: ignore[attr-defined]
    return server


def serve(observer: DashboardObserver, *, port: int,
          html_path: "str | Path | None" = None) -> int:
    """Run the server until TERM or INT. The observer runs on one thread of
    its own; `serve_forever` runs on the main thread; the signal handler stops
    both, from a thread of its own because `shutdown` may not be called from
    the thread running `serve_forever`."""
    import signal

    server = make_server(observer, port=port, html_path=html_path)
    stop = server.stop_event  # type: ignore[attr-defined]
    observer_stop = threading.Event()

    def _stop(signum, frame) -> None:
        stop.set()
        observer_stop.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)
    watcher = threading.Thread(target=observer.run, args=(observer_stop,), daemon=True)
    watcher.start()
    try:
        server.serve_forever(poll_interval=0.2)
    finally:
        stop.set()
        observer_stop.set()
        server.server_close()
        watcher.join(timeout=2.0)
    return 0


# --- the command line -----------------------------------------------------------------


def _cli(argv: list[str]) -> int:
    """Run the live dashboard.

    Usage: ``live_dashboard.py --registry REGISTRY [--port PORT] [--interval SECONDS]
                              [--stale-after SECONDS] [--once]``

    ``--once`` prints one snapshot as JSON and exits, so the data contract can
    be verified offline with no server, no socket and no page — the UI is
    delivered independently and `--once` never reads it. Without ``--once``
    this serves the dashboard on 127.0.0.1 until TERM or INT. Exit status:
    ``0`` success, ``2`` a refusal (reported, not a traceback).
    """
    parser = argparse.ArgumentParser(
        prog="live_dashboard.py",
        description="Local read-only live dashboard: derive each registry project's "
                    "coordinator state from its durable artifacts and serve one snapshot.",
    )
    parser.add_argument("--registry", required=True, metavar="REGISTRY",
                        help="path to the project registry (a JSON file with a projects list)")
    parser.add_argument("--port", type=int, default=8787, metavar="PORT",
                        help="loopback port to serve on (default 8787)")
    parser.add_argument("--interval", type=float, default=1.0, metavar="SECONDS",
                        help="source observation interval (default 1)")
    parser.add_argument("--stale-after", type=float, default=3600.0, metavar="SECONDS",
                        help="age at which a project's reading is STALE (default 3600)")
    parser.add_argument("--derive-floor", type=float, default=5.0, metavar="SECONDS",
                        help="longest time between full re-derivations of one project, so a "
                             "PROCESS wait is re-asked at a bounded cadence (default 5)")
    parser.add_argument("--once", action="store_true",
                        help="print one snapshot as JSON and exit; no server, no page needed")
    parser.add_argument("--html", metavar="PATH", default=None,
                        help="path to the bundled dashboard page, instead of the sibling "
                             "dashboard.html")
    args = parser.parse_args(argv)

    if not Path(args.registry).is_file():
        raise PreconditionError("the registry named on the command line is not a file",
                                path=str(args.registry))
    if not (1 <= args.port <= 65535):
        raise PreconditionError("--port is a loopback port number", found=repr(args.port))
    if not (args.interval > 0 and args.interval <= 60):
        raise PreconditionError("--interval is a number of seconds between 0 and 60",
                                found=repr(args.interval))
    if not (args.stale_after > 0):
        raise PreconditionError("--stale-after is a positive number of seconds",
                                found=repr(args.stale_after))

    observer = DashboardObserver(
        args.registry, interval=args.interval, stale_after=args.stale_after,
        derive_floor=args.derive_floor)
    if args.once:
        print(json.dumps(observer.snapshot(), indent=2, default=str))
        return 0
    return serve(observer, port=args.port, html_path=args.html)


def main(argv: "list[str] | None" = None) -> int:
    import sys

    from errors import run_cli

    return run_cli(_cli, sys.argv[1:] if argv is None else argv)


if __name__ == "__main__":
    import sys

    # Run the module, not a second copy of it. A file executed as a script is
    # `__main__`, and a sibling that imports it BY NAME gets a separate module
    # object with separate class objects — so an `isinstance` check across that
    # boundary is False for an object that is exactly that class. Imported
    # statically, by name, because a dynamic import would route around the
    # toolbelt's import-closure check.
    from errors import run_cli
    from live_dashboard import _cli as _entry

    raise SystemExit(run_cli(_entry, sys.argv[1:]))
