"""Append-only artifact registry with generation-scoped authority and forensic inspection."""
from __future__ import annotations

import argparse
import copy
import ctypes
import errno
import fcntl
import hashlib
import json
import math
import os
import re
import secrets
import stat
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import artifact_contract
from errors import run_cli

SCHEMA_VERSION = 1
DEFAULT_DIRECTORY = "~/.local/share/engineering-harness/registry/"
DEFAULT_SEGMENT_LIMIT = 4 * 1024 * 1024
DEFAULT_FOOTPRINT_LIMIT = 64 * 1024 * 1024
MAX_LINE = 1024 * 1024
STATES = ("ACTIVE", "EVIDENCE", "ARCHIVE", "REGENERABLE", "ORPHANED", "UNKNOWN")
CONTRACT_TO_REGISTRY_STATE = {s: ("EVIDENCE" if s == "REQUIRED_EVIDENCE" else s)
                              for s in artifact_contract.STATES}
REGISTRY_TO_CONTRACT_STATE = {v: k for k, v in CONTRACT_TO_REGISTRY_STATE.items()}
KINDS = artifact_contract.KINDS
ZONES = artifact_contract.ZONES
PROTECTIONS = artifact_contract.PROTECTIONS
SEGMENT = re.compile(r"ARTIFACTS-([0-9]{6})\.jsonl\Z")
ENTRY_KEYS = frozenset(("id", "path", "identity", "kind", "owner", "state", "zone",
                        "protection", "size", "digest", "dependencies", "retention",
                        "reproduce", "supersedes", "superseded_by", "hitl"))
DATA_KEYS = {"genesis": frozenset(("generation_id", "created_at", "actor", "predecessor")),
             "register": frozenset(("entry",)),
             "transition": frozenset(("to", "reason", "hitl", "hitl_sha256")),
             "measure": frozenset(("identity", "size"))}
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
FILE_NOFOLLOW = os.O_NOFOLLOW | os.O_NONBLOCK
ZERO = "0" * 64

class RegistryError(RuntimeError):
    pass
class FootprintLimit(RegistryError):
    pass
class WriterBusy(RegistryError):
    pass
class FutureSchema(RegistryError):
    pass
class CampaignMismatch(RegistryError):
    pass
class MissingHITL(RegistryError):
    pass
class IntegrityGap(RegistryError):
    pass
class LedgerUnavailable(RegistryError):
    pass
class GenerationNotAuthoritative(RegistryError):
    pass
class NotInitialized(RegistryError):
    pass
class RegistryBusy(RegistryError):
    pass

def _closed(value, keys, name):
    if not isinstance(value, dict) or set(value) != set(keys):
        raise RegistryError(f"{name} has missing or unknown keys")
    return value


def _string(value, name, *, optional=False):
    if optional and value is None:
        return
    if not isinstance(value, str) or not value or len(value) > 4096 or any(
        not ch.isprintable() for ch in value
    ):
        raise RegistryError(f"{name} must be a bounded printable string")


def _identity(value):
    _closed(value, ("dev", "ino", "type"), "identity")
    if any(isinstance(value[k], bool) or not isinstance(value[k], int) or value[k] < 0
           for k in ("dev", "ino")) or value["type"] not in ("file", "directory", "symlink", "other"):
        raise RegistryError("invalid identity")


def _size(value):
    _closed(value, ("bytes", "entries", "measured_at", "method"), "size")
    if value["bytes"] is not None and (isinstance(value["bytes"], bool) or
                                       not isinstance(value["bytes"], int) or value["bytes"] < 0):
        raise RegistryError("invalid size.bytes")
    if isinstance(value["entries"], bool) or not isinstance(value["entries"], int) or value["entries"] < 0:
        raise RegistryError("invalid size.entries")
    _string(value["measured_at"], "size.measured_at", optional=True)
    if value["method"] not in ("filesystem-walk", "lstat-root", "not-measured"):
        raise RegistryError("invalid size.method")


def validate_entry(value):
    """Validate the full, closed artifact record, including nested shapes."""
    _closed(value, ENTRY_KEYS, "entry")
    _string(value["id"], "id")
    _string(value["path"], "path")
    if not os.path.isabs(value["path"]):
        raise RegistryError("path must be absolute")
    _identity(value["identity"])
    if value["kind"] not in KINDS or value["state"] not in STATES or value["zone"] not in ZONES:
        raise RegistryError("unknown kind, state or zone")
    owner = _closed(value["owner"], ("campaign", "capability", "session_id", "created_by"), "owner")
    _string(owner["campaign"], "owner.campaign")
    _string(owner["capability"], "owner.capability", optional=True)
    _string(owner["session_id"], "owner.session_id", optional=True)
    _string(owner["created_by"], "owner.created_by")
    if not isinstance(value["protection"], list) or len(set(map(str, value["protection"]))) != len(value["protection"]) or any(p not in PROTECTIONS for p in value["protection"]):
        raise RegistryError("invalid protection")
    _size(value["size"])
    digest = _closed(value["digest"], ("scope", "value", "measured_at"), "digest")
    if digest["scope"] not in ("tree-git-head", "file-sha256", "none"):
        raise RegistryError("invalid digest scope")
    _string(digest["value"], "digest.value", optional=True)
    _string(digest["measured_at"], "digest.measured_at", optional=True)
    if not isinstance(value["dependencies"], list):
        raise RegistryError("dependencies must be a list")
    for dep in value["dependencies"]:
        _closed(dep, ("target", "relation"), "dependency")
        _string(dep["target"], "dependency.target")
        if dep["relation"] not in ("references", "derived_from", "pins", "supersedes", "worktree_of"):
            raise RegistryError("invalid dependency relation")
    retention = _closed(value["retention"], ("policy", "until", "reason"), "retention")
    if retention["policy"] not in ("keep", "until-closure", "until-superseded") and not (
        isinstance(retention["policy"], str) and re.fullmatch(r"days:[0-9]+", retention["policy"])):
        raise RegistryError("invalid retention policy")
    _string(retention["until"], "retention.until", optional=True)
    _string(retention["reason"], "retention.reason", optional=True)
    reproduce = _closed(value["reproduce"], ("regenerable_from", "est_cost_s", "est_network_bytes"), "reproduce")
    _string(reproduce["regenerable_from"], "reproduce.regenerable_from", optional=True)
    for key in ("est_cost_s", "est_network_bytes"):
        v = reproduce[key]
        if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or
                              not math.isfinite(v) or v < 0):
            raise RegistryError(f"invalid reproduce.{key}")
    for key in ("supersedes", "superseded_by"):
        _string(value[key], key, optional=True)
    if not isinstance(value["hitl"], list):
        raise RegistryError("hitl must be a list")
    for decision in value["hitl"]:
        _string(decision, "hitl decision")
    return value



def _now():
    return datetime.now(timezone.utc).isoformat()

def _encoded(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode("ascii")

def _sha(body):
    return hashlib.sha256(body).hexdigest()

def _digest(value):
    return _sha(_encoded(value))

def _hex(value, size=64):
    return isinstance(value, str) and re.fullmatch(rf"[0-9a-f]{{{size}}}", value) is not None

def _reason_digest(reasons):
    return _digest(sorted(reasons))

def _bounded_reasons(reasons):
    result = []
    total = 0
    for reason in reasons:
        reason = str(reason)
        if len(reason.encode("utf-8")) > 512:
            reason = reason.encode("utf-8")[:509].decode("utf-8", "ignore") + "..."
        if total + len(reason.encode("utf-8")) > 65536:
            if not result or result[-1] != "additional reasons omitted":
                result.append("additional reasons omitted")
            break
        if reason not in result:
            result.append(reason)
            total += len(reason.encode("utf-8"))
    return result

def _full_sync(fd):
    command = getattr(fcntl, "F_FULLFSYNC", None)
    if command is not None:
        try:
            fcntl.fcntl(fd, command)
            return
        except OSError as exc:
            if exc.errno not in (errno.ENOTSUP, errno.EINVAL):
                raise
    os.fsync(fd)

def _identity_from(info):
    mode = info.st_mode
    kind = ("directory" if stat.S_ISDIR(mode) else "file" if stat.S_ISREG(mode) else
            "symlink" if stat.S_ISLNK(mode) else "other")
    return {"dev": info.st_dev, "ino": info.st_ino, "type": kind}

def _directory(path):
    path = Path(os.path.abspath(os.path.expanduser(str(path))))
    fd = os.open(path.anchor, DIR_FLAGS)
    try:
        for part in path.parts[1:]:
            child = os.open(part, DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise RegistryError("unsafe registry directory")
        return fd
    except BaseException:
        os.close(fd)
        raise

def _signature(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns,
            info.st_ctime_ns, stat.S_IMODE(info.st_mode), info.st_nlink)

def _read_regular(path):
    try:
        fd = os.open(str(path), os.O_RDONLY | FILE_NOFOLLOW)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise LedgerUnavailable("LEDGER_UNAVAILABLE: ledger is not a regular file")
            body = bytearray()
            while True:
                part = os.read(fd, 1024 * 1024)
                if not part:
                    break
                body.extend(part)
            return bytes(body), _signature(info)
        finally:
            os.close(fd)
    except (OSError, ValueError) as exc:
        raise LedgerUnavailable(f"LEDGER_UNAVAILABLE: {exc}") from exc

def _ledger_stat(path):
    try:
        fd = os.open(str(path), os.O_RDONLY | FILE_NOFOLLOW)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise LedgerUnavailable("LEDGER_UNAVAILABLE: ledger is not a regular file")
            return _signature(info)
        finally:
            os.close(fd)
    except (OSError, ValueError) as exc:
        raise LedgerUnavailable(f"LEDGER_UNAVAILABLE: {exc}") from exc

def _ledger(path, *, consumed_tolerant=False):
    if path is None:
        raise LedgerUnavailable("LEDGER_UNAVAILABLE: --hitl-ledger required")
    body, sig = _read_regular(path)
    if body and not body.endswith(b"\n"):
        raise LedgerUnavailable("LEDGER_UNAVAILABLE: incomplete ledger line")
    records, ids, generations, anchors, noncanonical = [], {}, [], [], set()
    for line in body.split(b"\n")[:-1]:
        try:
            item = json.loads(line.decode("utf-8"))
            if not isinstance(item, dict):
                raise ValueError("noncanonical line")
            kind = item.get("kind")
            if _encoded(item)[:-1] != line:
                if not consumed_tolerant:
                    raise ValueError("noncanonical line")
                noncanonical.add(item.get("decision_id"))
            common = {"decision_id", "approved_by", "kind", "generation_id", "recorded_at"}
            extra = ({"campaign", "scope"} if kind == "decision" else
                     {"seq", "sha256"} if kind == "anchor" else
                     {"genesis_sha256", "predecessor_generation_id"} if kind == "generation" else None)
            if extra is None or set(item) != common | extra:
                raise ValueError("invalid record keys")
            for name in ("decision_id", "recorded_at"):
                _string(item[name], name)
            if not _hex(item["generation_id"], 32) or item["approved_by"] != "founder":
                raise ValueError("invalid founder or generation")
            if item["decision_id"] in ids:
                raise ValueError("duplicate decision_id")
            if kind == "decision":
                _string(item["campaign"], "campaign")
                scope = _closed(item["scope"], ("kind", "generation_id", "artifact_id", "identity", "from", "to"), "scope")
                if scope["kind"] != "transition" or scope["generation_id"] != item["generation_id"]:
                    raise ValueError("invalid scope")
                _string(scope["artifact_id"], "scope.artifact_id")
                _identity({**_closed(scope["identity"], ("dev", "ino"), "scope.identity"), "type": "file"})
                if scope["from"] not in STATES or scope["to"] not in STATES:
                    raise ValueError("invalid scope state")
            elif kind == "anchor":
                if type(item["seq"]) is not int or item["seq"] < 0 or not _hex(item["sha256"]):
                    raise ValueError("invalid anchor")
                anchors.append(item)
            else:
                if not _hex(item["genesis_sha256"]) or (item["predecessor_generation_id"] is not None and
                    not _hex(item["predecessor_generation_id"], 32)):
                    raise ValueError("invalid generation record")
                generations.append(item)
            row = {"record": item, "sha256": _sha(line)}
            records.append(row)
            ids[item["decision_id"]] = row
        except (ValueError, UnicodeError, TypeError, KeyError, RegistryError, OverflowError, RecursionError, MemoryError) as exc:
            raise LedgerUnavailable(f"LEDGER_UNAVAILABLE: malformed ledger: {exc}") from exc
    generation_ids = {row["generation_id"] for row in generations}
    if any(item["generation_id"] not in generation_ids for item in anchors):
        raise LedgerUnavailable("LEDGER_UNAVAILABLE: anchor has no generation record")
    return {"rows": records, "ids": ids, "generations": generations, "anchors": anchors,
            "noncanonical": noncanonical, "signature": sig}

def _validate_event(value):
    if not isinstance(value, dict):
        raise RegistryError("event must be object")
    version = value.get("schema_version")
    if type(version) is int and version > SCHEMA_VERSION:
        raise FutureSchema("future schema version")
    _closed(value, ("schema_version", "seq", "prev", "generation_id", "event", "id", "campaign", "actor", "data"), "event")
    if version != SCHEMA_VERSION or type(value["seq"]) is not int or value["seq"] < 0 or not _hex(value["prev"]) or not _hex(value["generation_id"], 32):
        raise RegistryError("invalid event header")
    if value["event"] not in DATA_KEYS:
        raise RegistryError("unknown event")
    _string(value["id"], "id")
    _string(value["campaign"], "campaign")
    _string(value["actor"], "actor")
    data = _closed(value["data"], DATA_KEYS[value["event"]], "data")
    kind = value["event"]
    if kind == "genesis":
        if value["seq"] != 0 or value["prev"] != ZERO or value["id"] != "genesis" or data["generation_id"] != value["generation_id"] or data["actor"] != value["actor"]:
            raise RegistryError("invalid genesis")
        _string(data["created_at"], "created_at")
        if data["predecessor"] is not None:
            p = _closed(data["predecessor"], ("generation_id", "head_seq", "head_sha256", "reasons", "reasons_sha256"), "predecessor")
            if not _hex(p["generation_id"], 32) or type(p["head_seq"]) is not int or p["head_seq"] < 0 or not _hex(p["head_sha256"]) or not isinstance(p["reasons"], list) or not _hex(p["reasons_sha256"]) or p["reasons_sha256"] != _reason_digest(p["reasons"]):
                raise RegistryError("invalid predecessor")
    elif kind == "register":
        validate_entry(data["entry"])
        if value["id"] != data["entry"]["id"] or value["campaign"] != data["entry"]["owner"]["campaign"]:
            raise RegistryError("register mismatch")
    elif kind == "transition":
        if data["to"] not in STATES:
            raise RegistryError("invalid state")
        _string(data["reason"], "reason")
        _string(data["hitl"], "hitl", optional=True)
        if data["hitl_sha256"] is not None and not _hex(data["hitl_sha256"]):
            raise RegistryError("invalid hitl hash")
    elif kind == "measure":
        _identity(data["identity"])
        _size(data["size"])
    return value

def _scope(event, entry):
    return {"kind": "transition", "generation_id": event["generation_id"],
            "artifact_id": event["id"], "identity": {k: entry["identity"][k] for k in ("dev", "ino")},
            "from": entry["state"], "to": event["data"]["to"]}

def _fold_one(entries, paths, identities, used, event, ledger):
    kind, id_, data = event["event"], event["id"], event["data"]
    if kind == "register":
        entry = data["entry"]
        identity = (entry["identity"]["dev"], entry["identity"]["ino"])
        if id_ in entries or entry["path"] in paths or identity in identities:
            raise RegistryError("duplicate artifact id, path or identity")
        entries[id_] = copy.deepcopy(entry)
        paths.add(entry["path"])
        identities.add(identity)
        return
    if id_ not in entries:
        raise RegistryError("event references unregistered artifact")
    entry = entries[id_]
    if event["campaign"] != entry["owner"]["campaign"]:
        raise CampaignMismatch("campaign differs from artifact owner")
    if kind == "measure":
        if data["identity"] != entry["identity"]:
            raise RegistryError("measure identity drift")
        entry["size"] = copy.deepcopy(data["size"])
    elif kind == "transition":
        needs = entry["state"] in ("ACTIVE", "EVIDENCE") and data["to"] != entry["state"]
        if needs and not data["hitl"]:
            raise MissingHITL("founder decision required")
        if data["hitl"]:
            if data["hitl"] in used:
                raise RegistryError("decision already consumed")
            row = ledger["ids"].get(data["hitl"]) if ledger else None
            if ledger is not None and (row is None or row["sha256"] != data["hitl_sha256"] or row["record"]["kind"] != "decision" or row["record"]["generation_id"] != event["generation_id"] or row["record"]["campaign"] != event["campaign"] or row["record"]["scope"] != _scope(event, entry)):
                raise RegistryError("ledger decision mismatch")
            used.add(data["hitl"])
            entry["hitl"].append(data["hitl"])
        entry["state"] = data["to"]

class Registry:
    def __init__(self, directory, *, ledger=None, hitl_ledger=None, writer=False,
                 forensic=False, segment_limit=DEFAULT_SEGMENT_LIMIT,
                 footprint_limit=DEFAULT_FOOTPRINT_LIMIT):
        if segment_limit < 1 or footprint_limit < 1:
            raise ValueError("limits must be positive")
        self.directory = Path(os.path.abspath(os.path.expanduser(str(directory))))
        self.ledger_path = ledger if ledger is not None else hitl_ledger
        self.segment_limit = segment_limit
        self.footprint_limit = footprint_limit
        self._writer = writer
        self._forensic = forensic
        self._read_only = False
        self.fd = None
        self.lock_fd = None
        self._entries = {}
        self._notes = []
        self._reasons = []
        self._lines = []
        self._segment_info = []
        self._head_seq = -1
        self._head_sha = ZERO
        self.generation_id = None
        self._predecessor = None
        self._authority_error = None
        self._ledger = None
        try:
            if self.ledger_path is not None or not forensic:
                self._ledger = _ledger(self.ledger_path, consumed_tolerant=True)
            try:
                self.fd = _directory(self.directory)
            except FileNotFoundError as exc:
                raise NotInitialized("NOT_INITIALIZED: registry directory absent") from exc
            if writer:
                try:
                    self.lock_fd = os.open("ARTIFACTS.lock", os.O_RDWR | FILE_NOFOLLOW, dir_fd=self.fd)
                except FileNotFoundError as exc:
                    raise NotInitialized("NOT_INITIALIZED: lock absent") from exc
                self._check_lock()
                try:
                    fcntl.flock(self.lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as exc:
                    raise WriterBusy("writer busy") from exc
            self._stable_load()
            if self._authority_error and not forensic:
                raise GenerationNotAuthoritative("GENERATION_NOT_AUTHORITATIVE")
            self._ledger_signature = self._ledger["signature"] if self._ledger else None
            if writer and not forensic and self.integrity == "OK" and not self._authority_error:
                self._rebuild_checkpoint_if_needed()
        except BaseException:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        if self.lock_fd is not None:
            os.close(self.lock_fd)
            self.lock_fd = None
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def _check_lock(self):
        info = os.fstat(self.lock_fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
            raise RegistryError("unsafe lock file")

    @property
    def integrity(self):
        return "GAP" if self._reasons else "OK"

    @property
    def integrity_reasons(self):
        return copy.deepcopy(self._reasons)

    @property
    def notes(self):
        return copy.deepcopy(self._notes)

    @property
    def entries(self):
        return copy.deepcopy(self._entries) if self.integrity == "OK" and not self._authority_error and not self._forensic and self._ledger else {}

    @property
    def predecessor(self):
        if self._forensic or self._ledger is None:
            raise RegistryError("FORENSIC_ONLY: use inspect")
        return copy.deepcopy(self._predecessor)

    @property
    def writer(self):
        return self._writer

    @property
    def read_only(self):
        return self._forensic or self._ledger is None or self._read_only or self.integrity == "GAP" or bool(self._authority_error)

    def _names(self):
        return os.listdir(self.fd)

    def _disk_signature(self):
        result = []
        for name in self._names():
            info = os.stat(name, dir_fd=self.fd, follow_symlinks=False)
            result.append((name, _signature(info)))
        return tuple(sorted(result))

    def _account_writes(self, *names):
        signature = dict(self._loaded_signature)
        for name in names:
            signature[name] = _signature(os.stat(name, dir_fd=self.fd, follow_symlinks=False))
        self._loaded_signature = tuple(sorted(signature.items()))

    def _footprint(self):
        return sum(os.stat(name, dir_fd=self.fd, follow_symlinks=False).st_size for name in self._names())

    def _read_file(self, name):
        fd = os.open(name, os.O_RDONLY | FILE_NOFOLLOW, dir_fd=self.fd)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) not in (0o400, 0o600):
                raise RegistryError("unsafe type, mode or nlink: " + name)
            parts = []
            while True:
                part = os.read(fd, 1024 * 1024)
                if not part:
                    break
                parts.append(part)
            return b"".join(parts), info
        finally:
            os.close(fd)

    def _read_identity_file(self, name):
        fd = os.open(name, os.O_RDONLY | FILE_NOFOLLOW, dir_fd=self.fd)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return b""
            parts = []
            while True:
                part = os.read(fd, 1024 * 1024)
                if not part:
                    break
                parts.append(part)
            return b"".join(parts)
        finally:
            os.close(fd)

    def _stable_load(self, ledger=None):
        for attempt in range(3):
            try:
                before = self._disk_signature()
                self._load(ledger)
                after = self._disk_signature()
                if self._stable_snapshot(before, after):
                    self._loaded_signature = before
                    return
            except FileNotFoundError:
                continue
        raise RegistryBusy("REGISTRY_BUSY: unstable registry snapshot")

    @staticmethod
    def _stable_snapshot(before, after):
        if before == after:
            return True
        a, b = dict(before), dict(after)
        if set(a) != set(b):
            return False
        segments = sorted(n for n in a if SEGMENT.fullmatch(n))
        newest = segments[-1] if segments else None
        for name in a:
            if a[name] == b[name]:
                continue
            old, new = a[name], b[name]
            if name != newest or old[:2] != new[:2] or new[2] <= old[2] or old[5:] != new[5:]:
                return False
        return True

    def _load(self, ledger=None):
        ledger = self._ledger if ledger is None else ledger
        names = self._names()
        reasons, notes, lines, segment_info = [], [], [], []
        candidates = [n for n in names if n.lower().startswith("artifacts-") and n.lower().endswith(".jsonl")]
        segments = sorted((n for n in candidates if SEGMENT.fullmatch(n)), key=lambda n: int(SEGMENT.fullmatch(n).group(1)))
        for name in candidates:
            if not SEGMENT.fullmatch(name):
                reasons.append("invalid or case-colliding name: " + name)
        numbers = [int(SEGMENT.fullmatch(n).group(1)) for n in segments]
        if not segments:
            reasons.append("genesis segment absent")
        expected = list(range(1, len(numbers) + 1))
        if numbers != expected:
            missing = sorted(set(range(1, max(numbers) + 1)) - set(numbers))
            extra = sorted(set(numbers) - set(expected))
            reasons.append("segment numbering gap or extra number: missing=" + self._ranges(missing) + ", extra=" + self._ranges(extra))
        for name in names:
            if name in segments or name in ("ARTIFACTS.lock", "CHECKPOINT.json", "ARTIFACTS-VIEW.json"):
                continue
            if (name.startswith("ARTIFACTS-VIEW.json.") or name.startswith("CHECKPOINT.json.")) and name.endswith(".tmp"):
                notes.append("unfinished derived temp: " + name)
                continue
            if name.lower().startswith("artifacts-"):
                if name not in candidates:
                    reasons.append("invalid or case-colliding name: " + name)
            else:
                notes.append("unrecognized file: " + name)
        entries, paths, identities, used = {}, set(), set(), set()
        referenced_decisions = set()
        head_seq, head_sha, generation_id, predecessor = -1, ZERO, None, None
        surviving_identity = None
        heads = {}
        seg_digests = {}
        first_gap = False
        newest_fragment = False
        for index, name in enumerate(segments):
            try:
                body, info = self._read_file(name)
            except (OSError, RegistryError) as exc:
                reasons.append("unsafe type, mode or nlink: " + name)
                segment_info.append({"name": name, "error": str(exc)})
                first_gap = True
                try:
                    unsafe_body = self._read_identity_file(name)
                    for raw in unsafe_body.split(b"\n")[:-1]:
                        try:
                            parsed = json.loads(raw.decode("utf-8"))
                            if _encoded(parsed)[:-1] != raw:
                                continue
                            _validate_event(parsed)
                            if surviving_identity is None:
                                surviving_identity = parsed["generation_id"]
                        except (ValueError, UnicodeError, TypeError, KeyError, OverflowError,
                                RegistryError, RecursionError, MemoryError):
                            continue
                except (OSError, RegistryError):
                    pass
                continue
            mode = stat.S_IMODE(info.st_mode)
            segment_info.append({"name": name, "sha256": _sha(body), "mode": mode,
                                 "nlink": info.st_nlink, "size": len(body)})
            seg_digests[name] = _sha(body)
            newest = index == len(segments) - 1
            if newest and mode != 0o600:
                reasons.append("positional seal violation: newest " + name)
            pieces = body.split(b"\n")
            complete = pieces[:-1]
            fragment = pieces[-1]
            if newest:
                newest_fragment = bool(fragment)
            if len(fragment) > MAX_LINE:
                reasons.append("fragment exceeds line limit: " + name)
            elif fragment:
                notes.append("fragment: " + name + " sha256=" + _sha(fragment))
                lines.append({"segment": name, "status": "fragment", "sha256": _sha(fragment), "size": len(fragment)})
            for ordinal, raw in enumerate(complete, 1):
                row = {"segment": name, "line": ordinal, "sha256": _sha(raw),
                       "status": "OK", "parse": "valid", "chain": "valid"}
                lines.append(row)
                if first_gap:
                    row["status"] = "after gap"
                    row["chain"] = "not checked after gap"
                    try:
                        parsed = json.loads(raw.decode("utf-8"))
                        if _encoded(parsed)[:-1] != raw:
                            raise ValueError("non-canonical")
                        _validate_event(parsed)
                        if surviving_identity is None:
                            surviving_identity = parsed["generation_id"]
                        if parsed["event"] == "transition" and parsed["data"]["hitl"]:
                            decision_id = parsed["data"]["hitl"]
                            referenced_decisions.add(decision_id)
                            if ledger:
                                record = ledger["ids"].get(decision_id)
                                if (record is None or record["sha256"] != parsed["data"]["hitl_sha256"] or
                                    record["record"]["kind"] != "decision" or
                                    record["record"]["generation_id"] != parsed["generation_id"] or
                                    record["record"]["campaign"] != parsed["campaign"] or
                                    record["record"]["scope"]["artifact_id"] != parsed["id"] or
                                    record["record"]["scope"]["to"] != parsed["data"]["to"]):
                                    reasons.append("ledger decision mismatch after gap: " + decision_id)
                    except (ValueError, UnicodeError, TypeError, KeyError, OverflowError, RegistryError, RecursionError, MemoryError) as exc:
                        row["parse"] = str(exc)[:400]
                    continue
                try:
                    if len(raw) + 1 > MAX_LINE:
                        raise RegistryError("line exceeds limit")
                    event = json.loads(raw.decode("utf-8"))
                    if _encoded(event)[:-1] != raw:
                        raise RegistryError("non-canonical complete line")
                    _validate_event(event)
                    if surviving_identity is None:
                        surviving_identity = event["generation_id"]
                    if event["event"] == "transition" and event["data"]["hitl"]:
                        referenced_decisions.add(event["data"]["hitl"])
                    if head_seq == -1:
                        if event["event"] != "genesis":
                            generation_id = event["generation_id"]
                            raise RegistryError("invalid genesis")
                        generation_id = event["generation_id"]
                        predecessor = event["data"]["predecessor"]
                    else:
                        if event["event"] == "genesis":
                            raise RegistryError("second genesis")
                        if event["generation_id"] != generation_id:
                            raise RegistryError("generation_id mismatch")
                        if event["seq"] != head_seq + 1 or event["prev"] != head_sha:
                            raise RegistryError("seq or prev break")
                        _fold_one(entries, paths, identities, used, event, ledger)
                    head_seq, head_sha = event["seq"], _sha(raw)
                    heads[head_seq] = head_sha
                except (ValueError, UnicodeError, TypeError, KeyError, OverflowError, RegistryError, RecursionError, MemoryError) as exc:
                    reasons.append(f"{name}:{ordinal}: {exc}")
                    row["status"] = "GAP: " + str(exc)
                    row["chain"] = str(exc)[:400]
                    first_gap = True
        if head_seq < 0:
            reasons.append("invalid genesis in existing segment")
            generation_id = surviving_identity or "0" * 32
            head_seq, head_sha = 0, ZERO
            if surviving_identity is None:
                notes.append("generation identity unknown")
        for index, item in enumerate(segment_info):
            if "mode" not in item:
                continue
            if index < len(segment_info) - 1 and item["mode"] != 0o400:
                following = segment_info[index + 1]
                if not (index == len(segment_info) - 2 and item["mode"] == 0o600 and following.get("size") == 0):
                    reasons.append("positional seal violation: " + item["name"])
        if ledger:
            newest_generation = ledger["generations"][-1] if ledger["generations"] else None
            relevant_noncanonical = {row["record"]["decision_id"] for row in ledger["rows"]
                                     if row["record"]["decision_id"] in ledger["noncanonical"] and
                                     (row["record"]["kind"] == "anchor" and
                                      row["record"]["generation_id"] == generation_id or
                                      row["record"]["kind"] == "generation" and
                                      (row["record"]["generation_id"] == generation_id or
                                       row["record"] is newest_generation))}
            if relevant_noncanonical:
                raise LedgerUnavailable("LEDGER_UNAVAILABLE: noncanonical relevant ledger record")
            own_noncanonical = {row["record"]["decision_id"] for row in ledger["rows"]
                                if row["record"]["kind"] == "decision" and
                                row["record"]["generation_id"] == generation_id and
                                row["record"]["decision_id"] in ledger["noncanonical"]}
            if ledger["noncanonical"] - own_noncanonical - relevant_noncanonical:
                notes.append("noncanonical ledger record of another generation ignored")
            for record in ledger["anchors"]:
                if record["generation_id"] == generation_id:
                    if record["seq"] not in heads:
                        reasons.append("anchor beyond the head: " + record["decision_id"])
                    elif heads[record["seq"]] != record["sha256"]:
                        reasons.append("anchor mismatch: " + record["decision_id"])
        else:
            notes.extend(("anchors not checked", "authority not checked", "decisions not checked"))
        authority_error = None
        if ledger:
            generations = ledger["generations"]
            if generations:
                current = generations[-1]
                if generation_id == "0" * 32 and surviving_identity is None:
                    reasons.append("generation identity unknown: newest generation record cannot be matched")
                elif current["generation_id"] != generation_id:
                    authority_error = "GENERATION_NOT_AUTHORITATIVE"
                elif heads.get(0) is None:
                    reasons.append("recorded generation genesis missing or invalid")
                elif current["genesis_sha256"] != heads[0]:
                    reasons.append("recorded generation genesis hash mismatch")
                else:
                    predecessor_id = predecessor["generation_id"] if predecessor else None
                    if current["predecessor_generation_id"] != predecessor_id:
                        raise LedgerUnavailable("LEDGER_UNAVAILABLE: predecessor mismatch")
            elif predecessor is not None:
                authority_error = "GENERATION_NOT_AUTHORITATIVE"
            else:
                notes.append("unanchored generation")
        self._checkpoint_check(names, segments, seg_digests, generation_id, head_seq, head_sha, notes, reasons)
        if ledger and own_noncanonical:
            if reasons:
                reasons.append("noncanonical own-generation decision: " +
                               ", ".join(sorted(own_noncanonical)))
            elif own_noncanonical - referenced_decisions:
                raise LedgerUnavailable("LEDGER_UNAVAILABLE: noncanonical unconsumed decision")
        self._entries = entries
        self._paths = paths
        self._identities = identities
        self._used = used
        self._head_seq = head_seq
        self._head_sha = head_sha
        self.generation_id = generation_id
        self._predecessor = copy.deepcopy(predecessor)
        self._heads = heads
        self._segment_info = segment_info
        self._lines = lines
        self._notes = _bounded_reasons(notes)
        self._reasons = _bounded_reasons(reasons)
        self._authority_error = authority_error
        self._current_name = segments[-1] if segments else None
        self._current_size = segment_info[-1].get("size", 0) if segment_info else 0
        self._current_fragment = newest_fragment

    @staticmethod
    def _ranges(numbers):
        if not numbers:
            return "none"
        runs = []
        for number in numbers:
            if runs and number == runs[-1][1] + 1:
                runs[-1][1] = number
            else:
                runs.append([number, number])
        return ",".join(f"{a:06d}" if a == b else f"{a:06d}-{b:06d}" for a, b in runs)

    def _checkpoint_check(self, names, segments, digests, generation_id, seq, sha, notes, reasons):
        self._checkpoint_rebuild = False
        if "CHECKPOINT.json" not in names:
            notes.append("checkpoint missing")
            self._checkpoint_rebuild = True
            return
        try:
            body, _ = self._read_file("CHECKPOINT.json")
            obj = json.loads(body.decode("utf-8"))
            if not isinstance(obj, dict) or set(obj) != {"generation_id", "head_seq", "head_sha256", "segments", "state_sha256"}:
                raise ValueError("invalid checkpoint")
            digest = obj.pop("state_sha256")
            if not _hex(digest) or digest != _digest(obj):
                raise ValueError("checkpoint digest mismatch")
            if obj["generation_id"] != generation_id:
                raise ValueError("stale generation")
            if not isinstance(obj["segments"], list):
                raise ValueError("invalid segment list")
            for item in obj["segments"]:
                if not isinstance(item, dict) or set(item) != {"name", "sha256"} or not _hex(item["sha256"]):
                    raise ValueError("invalid segment record")
                if item["name"] not in digests:
                    reasons.append("checkpoint lists missing segment: " + str(item["name"]))
                elif digests[item["name"]] != item["sha256"]:
                    reasons.append("checkpoint segment bytes differ: " + item["name"])
            sealed = segments[:-1]
            listed = [item["name"] for item in obj["segments"]]
            if listed != sealed[:len(listed)]:
                notes.append("checkpoint stale")
        except (OSError, RegistryError, ValueError, UnicodeError, TypeError, KeyError, RecursionError, MemoryError) as exc:
            notes.append("checkpoint corrupt or unsafe: " + str(exc))
            self._checkpoint_rebuild = True

    def _write_derived(self, name, value):
        body = _encoded(value)
        existing = os.stat(name, dir_fd=self.fd, follow_symlinks=False).st_size if name in self._names() else 0
        if self._footprint() - existing + len(body) > self.footprint_limit:
            raise FootprintLimit("footprint cap")
        temporary = name + "." + uuid.uuid4().hex + ".tmp"
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | FILE_NOFOLLOW,
                     0o600, dir_fd=self.fd)
        try:
            os.fchmod(fd, 0o600)
            if os.write(fd, body) != len(body):
                raise RegistryError("short derived write")
            _full_sync(fd)
        finally:
            os.close(fd)
        os.replace(temporary, name, src_dir_fd=self.fd, dst_dir_fd=self.fd)
        _full_sync(self.fd)

    def _checkpoint(self):
        segments = [{"name": item["name"], "sha256": item["sha256"]}
                    for item in self._segment_info[:-1] if "sha256" in item]
        obj = {"generation_id": self.generation_id, "head_seq": self._head_seq,
               "head_sha256": self._head_sha, "segments": segments}
        obj["state_sha256"] = _digest(obj)
        return obj

    def _rebuild_checkpoint_if_needed(self):
        if self._checkpoint_rebuild and self.integrity == "OK":
            try:
                self._write_derived("CHECKPOINT.json", self._checkpoint())
                self._checkpoint_rebuild = False
                self._account_writes("CHECKPOINT.json")
            except (OSError, RegistryError) as exc:
                self._notes.append("checkpoint write failed: " + str(exc)[:400])

    def _rotation(self):
        number = int(SEGMENT.fullmatch(self._current_name).group(1))
        if self._current_size == 0 and number > 1:
            try:
                prior = f"ARTIFACTS-{number-1:06d}.jsonl"
                info = os.stat(prior, dir_fd=self.fd, follow_symlinks=False)
                if stat.S_IMODE(info.st_mode) == 0o600:
                    fd = os.open(prior, os.O_RDONLY | FILE_NOFOLLOW, dir_fd=self.fd)
                    try:
                        os.fchmod(fd, 0o400)
                        _full_sync(fd)
                    finally:
                        os.close(fd)
                self._stable_load()
                if self.integrity != "OK" or self._authority_error:
                    self._read_only = True
                    raise IntegrityGap("GAP or generation not authoritative after resume")
            except BaseException:
                self._read_only = True
                raise
            return
        if number >= 999999:
            raise RegistryError("segment number exhausted")
        next_name = f"ARTIFACTS-{number+1:06d}.jsonl"
        try:
            fd = os.open(next_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | FILE_NOFOLLOW,
                         0o600, dir_fd=self.fd)
            try:
                os.fchmod(fd, 0o600)
                _full_sync(fd)
            finally:
                os.close(fd)
            _full_sync(self.fd)
            fd = os.open(self._current_name, os.O_RDONLY | FILE_NOFOLLOW, dir_fd=self.fd)
            try:
                os.fchmod(fd, 0o400)
                _full_sync(fd)
            finally:
                os.close(fd)
        except BaseException:
            self._read_only = True
            self._stable_load()
            raise
        self._stable_load()
        if self.integrity != "OK" or self._authority_error:
            self._read_only = True
            if self._authority_error:
                raise GenerationNotAuthoritative("GENERATION_NOT_AUTHORITATIVE")
            raise IntegrityGap("GAP: " + "; ".join(self._reasons[:3]))
        try:
            self._write_derived("CHECKPOINT.json", self._checkpoint())
            self._account_writes("CHECKPOINT.json")
        except (OSError, RegistryError) as exc:
            self._notes.append("checkpoint write failed: " + str(exc)[:400])
        try:
            self._write_derived("ARTIFACTS-VIEW.json", {"authority": "non-authoritative snapshot",
                "generation_id": self.generation_id, "head_seq": self._head_seq,
                "head_sha256": self._head_sha, "entries": self._entries})
            self._account_writes("ARTIFACTS-VIEW.json")
        except (OSError, RegistryError) as exc:
            self._notes.append("view write failed: " + str(exc)[:400])

    def _refresh_before_append(self):
        if self.fd is None or not self._writer:
            raise RegistryError("writer required")
        if self._read_only or self._forensic:
            raise RegistryError("writer session read-only")
        if self._ledger is None:
            raise LedgerUnavailable("LEDGER_UNAVAILABLE")
        previous = self.__dict__.copy()
        try:
            ledger_sig = _ledger_stat(self.ledger_path)
            if ledger_sig != self._ledger_signature:
                candidate = _ledger(self.ledger_path, consumed_tolerant=True)
                self._stable_load(candidate)
                self._ledger = candidate
                self._ledger_signature = candidate["signature"]
            elif self._disk_signature() != self._loaded_signature:
                self._stable_load()
        except BaseException:
            self.__dict__.update(previous)
            self._read_only = True
            raise
        if self._authority_error:
            self._read_only = True
            raise GenerationNotAuthoritative("GENERATION_NOT_AUTHORITATIVE")
        if self.integrity == "GAP":
            self._read_only = True
            raise IntegrityGap("GAP: " + "; ".join(self._reasons[:3]))

    def _append(self, kind, id_, data, campaign, actor):
        self._refresh_before_append()
        _string(actor, "actor")
        if not actor.strip():
            raise RegistryError("actor must be nonblank")
        _string(campaign, "campaign")
        event = {"schema_version": SCHEMA_VERSION, "seq": self._head_seq + 1,
                 "prev": self._head_sha, "generation_id": self.generation_id,
                 "event": kind, "id": id_, "campaign": campaign, "actor": actor,
                 "data": copy.deepcopy(data)}
        if kind == "transition" and event["data"]["hitl"]:
            row = self._ledger["ids"].get(event["data"]["hitl"])
            event["data"]["hitl_sha256"] = row["sha256"] if row else None
        _validate_event(event)
        if kind == "register":
            identity = data["entry"]["identity"]
            key = (identity["dev"], identity["ino"])
            if id_ in self._entries or data["entry"]["path"] in self._paths or key in self._identities:
                raise RegistryError("duplicate artifact id, path or identity")
        else:
            trial_entries = {id_: copy.deepcopy(self._entries[id_])} if id_ in self._entries else {}
            _fold_one(trial_entries, set(), set(), set(self._used), event, self._ledger)
        body = _encoded(event)
        if len(body) > MAX_LINE:
            raise RegistryError("line exceeds limit")
        if self._footprint() + len(body) > self.footprint_limit:
            raise FootprintLimit("footprint cap")
        in_progress = self._current_size == 0 and len(self._segment_info) > 1 and self._segment_info[-2].get("mode") == 0o600
        if in_progress or self._current_fragment or self._current_size + len(body) > self.segment_limit:
            self._rotation()
            self._refresh_before_append()
        try:
            fd = os.open(self._current_name, os.O_WRONLY | os.O_APPEND | FILE_NOFOLLOW,
                         dir_fd=self.fd)
            try:
                info = os.fstat(fd)
                expected = next((x for x in self._segment_info if x["name"] == self._current_name), None)
                if not expected or info.st_ino != os.stat(self._current_name, dir_fd=self.fd, follow_symlinks=False).st_ino or info.st_size != self._current_size or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1:
                    raise RegistryError("current segment changed")
                count = os.write(fd, body)
                if count != len(body):
                    raise RegistryError("short segment write")
                _full_sync(fd)
            finally:
                os.close(fd)
        except BaseException:
            self._read_only = True
            self._stable_load()
            raise
        _fold_one(self._entries, self._paths, self._identities, self._used,
                  event, self._ledger)
        self._head_seq = event["seq"]
        self._head_sha = _sha(body[:-1])
        self._heads[self._head_seq] = self._head_sha
        self._current_size += len(body)
        self._segment_info[-1]["size"] = self._current_size
        self._account_writes(self._current_name)
        return copy.deepcopy(event)

    def register(self, path, kind, campaign, capability=None, *, state="UNKNOWN",
                 zone="TRANSIENT", session_id=None, created_by="cli", actor):
        self._refresh_before_append()
        path = os.path.abspath(str(path))
        info = os.lstat(path)
        entry = {"id": str(uuid.uuid4()), "path": path, "identity": _identity_from(info),
                 "kind": kind, "owner": {"campaign": campaign, "capability": capability,
                 "session_id": session_id, "created_by": created_by}, "state": state,
                 "zone": zone, "protection": [],
                 "size": {"bytes": None, "entries": 0, "measured_at": None, "method": "not-measured"},
                 "digest": {"scope": "none", "value": None, "measured_at": None},
                 "dependencies": [], "retention": {"policy": "keep", "until": None, "reason": None},
                 "reproduce": {"regenerable_from": None, "est_cost_s": None, "est_network_bytes": None},
                 "supersedes": None, "superseded_by": None, "hitl": []}
        validate_entry(entry)
        self._append("register", entry["id"], {"entry": entry}, campaign, actor)
        return copy.deepcopy(self._entries[entry["id"]])

    def transition(self, id_, to, reason, campaign, *, hitl=None, actor):
        self._append("transition", id_, {"to": to, "reason": reason, "hitl": hitl,
                        "hitl_sha256": None}, campaign, actor)
        return copy.deepcopy(self._entries[id_])

    def measure(self, id_, campaign, *, actor):
        self._refresh_before_append()
        if id_ not in self._entries:
            raise RegistryError("artifact not found")
        entry = self._entries[id_]
        if campaign != entry["owner"]["campaign"]:
            raise CampaignMismatch("campaign differs from artifact owner")
        info = os.lstat(entry["path"])
        identity = _identity_from(info)
        if identity != entry["identity"]:
            raise RegistryError("measure identity drift")
        size = {"bytes": info.st_size, "entries": 1, "measured_at": _now(), "method": "lstat-root"}
        self._append("measure", id_, {"identity": identity, "size": size}, campaign, actor)
        return copy.deepcopy(self._entries[id_])

    def _integrity_block(self):
        if self.integrity == "GAP":
            return {"state": "GAP", "reasons": copy.deepcopy(self._reasons),
                    "reasons_sha256": _reason_digest(self._reasons), "notes": copy.deepcopy(self._notes)}
        return {"state": "OK", "generation_id": self.generation_id, "head_seq": self._head_seq,
                "head_sha256": self._head_sha, "notes": copy.deepcopy(self._notes),
                "predecessor": copy.deepcopy(self.predecessor)}

    def view(self, *, campaign=None):
        if self.fd is None:
            raise RegistryError("registry closed")
        if self._forensic or self._ledger is None:
            raise RegistryError("FORENSIC_ONLY: use inspect")
        entries = self.entries
        if campaign is not None:
            entries = {k: v for k, v in entries.items() if v["owner"]["campaign"] == campaign}
        return {"entries": entries, "integrity": self._integrity_block()}

    def show(self, *, id_=None, path=None, campaign=None):
        if self._forensic or self._ledger is None:
            raise RegistryError("FORENSIC_ONLY: use inspect")
        if (id_ is None) == (path is None):
            raise RegistryError("select exactly one of id or path")
        if self.integrity == "GAP":
            return {"entry": None, "integrity": self._integrity_block()}
        entry = self._entries.get(id_) if id_ is not None else next((e for e in self._entries.values() if e["path"] == os.path.abspath(path)), None)
        if entry is not None and campaign is not None and entry["owner"]["campaign"] != campaign:
            entry = None
        return {"entry": copy.deepcopy(entry), "integrity": self._integrity_block()}

    def entry(self, id_):
        return self.show(id_=id_)

    def proposable(self, id_):
        if self.fd is None or self._forensic or self._ledger is None or self.integrity != "OK" or self._authority_error or not isinstance(id_, str):
            return False
        entry = self._entries.get(id_)
        return bool(entry and not artifact_contract.is_non_proposable(
            REGISTRY_TO_CONTRACT_STATE[entry["state"]], entry["protection"]))

    def head(self):
        if self.fd is None:
            raise RegistryError("registry closed")
        if self._forensic or self._ledger is None:
            raise RegistryError("FORENSIC_ONLY: use inspect")
        active = self._writer
        if not active:
            try:
                fd = os.open("ARTIFACTS.lock", os.O_RDONLY | FILE_NOFOLLOW, dir_fd=self.fd)
                try:
                    fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
                    fcntl.flock(fd, fcntl.LOCK_UN)
                except BlockingIOError:
                    active = True
                finally:
                    os.close(fd)
            except OSError:
                active = True
        return {"generation_id": self.generation_id, "seq": self._head_seq,
                "sha256": self._head_sha, "writer_active": active}

    def inspect(self):
        return {"forensic": True, "authoritative": False,
                "anchors": "checked" if self._ledger else "not checked",
                "authority": "checked" if self._ledger else "not checked",
                "decisions": "checked" if self._ledger else "not checked",
                "segments": copy.deepcopy(self._segment_info), "lines": copy.deepcopy(self._lines),
                "folded_state": copy.deepcopy(self._entries), "head_seq": self._head_seq,
                "head_sha256": self._head_sha, "generation_id": self.generation_id,
                "reasons": copy.deepcopy(self._reasons), "notes": copy.deepcopy(self._notes)}

    @classmethod
    def init(cls, directory, *, actor, ledger, predecessor=None):
        _string(actor, "actor")
        if not actor.strip():
            raise RegistryError("actor must be nonblank")
        _ledger(ledger, consumed_tolerant=True)
        target = Path(os.path.abspath(os.path.expanduser(str(directory))))
        if target.exists() or target.is_symlink():
            raise RegistryError("registry already exists")
        predecessor_data = None
        if predecessor is not None:
            previous_path = Path(os.path.abspath(os.path.expanduser(str(predecessor))))
            if target == previous_path or previous_path in target.parents:
                raise RegistryError("successor must be outside predecessor")
            previous_info = os.stat(previous_path, follow_symlinks=False)
            for ancestor in (target, *target.parents):
                try:
                    info = os.stat(ancestor)
                except FileNotFoundError:
                    continue
                if (info.st_dev, info.st_ino) == (previous_info.st_dev, previous_info.st_ino):
                    raise RegistryError("successor must be outside predecessor")
            with cls(predecessor, ledger=ledger, forensic=True) as old:
                if old.integrity != "GAP" and not old._authority_error:
                    raise RegistryError("healthy authoritative predecessor refused")
                predecessor_reasons = (old.integrity_reasons if old.integrity == "GAP"
                                       else ["GENERATION_NOT_AUTHORITATIVE"])
                predecessor_data = {"generation_id": old.generation_id,
                    "head_seq": old._head_seq, "head_sha256": old._head_sha,
                    "reasons": predecessor_reasons,
                    "reasons_sha256": _reason_digest(predecessor_reasons)}
        generation_id = secrets.token_hex(16)
        event = {"schema_version": SCHEMA_VERSION, "seq": 0, "prev": ZERO,
                 "generation_id": generation_id, "event": "genesis", "id": "genesis",
                 "campaign": "system", "actor": actor,
                 "data": {"generation_id": generation_id, "created_at": _now(),
                          "actor": actor, "predecessor": predecessor_data}}
        _validate_event(event)
        body = _encoded(event)
        genesis_sha = _sha(body[:-1])
        try:
            rename_exclusive = ctypes.CDLL(None, use_errno=True).renameatx_np
        except (AttributeError, OSError) as exc:
            raise RegistryError("UNSUPPORTED_PLATFORM: exclusive rename unavailable") from exc
        rename_exclusive.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int,
                                     ctypes.c_char_p, ctypes.c_uint)
        rename_exclusive.restype = ctypes.c_int
        parent_fd = os.open(str(target.parent), DIR_FLAGS)
        temporary = target.name + ".init-" + uuid.uuid4().hex
        old_temps = sorted(name for name in os.listdir(parent_fd)
                           if name.startswith(target.name + ".init-"))
        try:
            os.mkdir(temporary, 0o700, dir_fd=parent_fd)
            fd = os.open(temporary, DIR_FLAGS, dir_fd=parent_fd)
            try:
                os.fchmod(fd, 0o700)
                for name, content in (("ARTIFACTS.lock", b""), ("ARTIFACTS-000001.jsonl", body)):
                    child = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | FILE_NOFOLLOW,
                                    0o600, dir_fd=fd)
                    try:
                        os.fchmod(child, 0o600)
                        if content and os.write(child, content) != len(content):
                            raise RegistryError("short init write")
                        _full_sync(child)
                    finally:
                        os.close(child)
                _full_sync(fd)
            finally:
                os.close(fd)
            if rename_exclusive(parent_fd, os.fsencode(temporary), parent_fd,
                                os.fsencode(target.name), 0x4) != 0:
                code = ctypes.get_errno()
                if code == errno.EEXIST:
                    raise RegistryError("registry already exists; unfinished init temp kept: " +
                                        str(target.parent / temporary))
                if code in (errno.ENOTSUP, errno.EINVAL):
                    raise RegistryError("UNSUPPORTED_PLATFORM: exclusive rename refused; unfinished init temp kept: " +
                                        str(target.parent / temporary))
                raise OSError(code, os.strerror(code))
            try:
                _full_sync(parent_fd)
            except OSError as exc:
                raise RegistryError("INIT_SYNC_UNCERTAIN: registry exists; generation_id=" +
                                    generation_id + "; genesis_sha256=" + genesis_sha +
                                    "; parent sync failed: " + str(exc)) from exc
        except Exception as exc:
            try:
                os.stat(temporary, dir_fd=parent_fd, follow_symlinks=False)
            except FileNotFoundError:
                raise exc
            path = str(target.parent / temporary)
            if path in str(exc):
                raise
            raise RegistryError(str(exc) + "; unfinished init temp kept: " + path) from exc
        finally:
            os.close(parent_fd)
        return {"generation_id": generation_id, "genesis_sha256": genesis_sha,
                "predecessor_generation_id": predecessor_data["generation_id"] if predecessor_data else None,
                "notes": ["unfinished init temp kept: " + name for name in old_temps]}

def _cli(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", default=DEFAULT_DIRECTORY)
    parser.add_argument("--hitl-ledger")
    sub = parser.add_subparsers(dest="verb", required=True)
    for verb in ("init", "register", "transition", "measure", "show", "view", "head", "inspect"):
        command = sub.add_parser(verb)
        command.add_argument("--registry", default=argparse.SUPPRESS)
        command.add_argument("--hitl-ledger", default=argparse.SUPPRESS)
        if verb == "init":
            command.add_argument("--actor", required=True)
            command.add_argument("--predecessor")
        elif verb == "register":
            for name in ("path", "kind", "campaign", "capability", "actor"):
                command.add_argument("--" + name, required=True)
            command.add_argument("--state", default="UNKNOWN")
            command.add_argument("--zone", default="TRANSIENT")
            command.add_argument("--session-id")
        elif verb == "transition":
            for name in ("id", "to", "reason", "campaign", "actor"):
                command.add_argument("--" + name, required=True)
            command.add_argument("--hitl")
        elif verb == "measure":
            for name in ("id", "campaign", "actor"):
                command.add_argument("--" + name, required=True)
        elif verb == "show":
            command.add_argument("--campaign")
            selector = command.add_mutually_exclusive_group(required=True)
            selector.add_argument("--id")
            selector.add_argument("--path")
        elif verb == "view":
            command.add_argument("--campaign")
    args = parser.parse_args(argv)
    try:
        if args.verb == "init":
            result = Registry.init(args.registry, actor=args.actor, ledger=args.hitl_ledger,
                                   predecessor=args.predecessor)
            print(json.dumps(result, sort_keys=True))
            return 0
        writer = args.verb in ("register", "transition", "measure")
        with Registry(args.registry, ledger=args.hitl_ledger, writer=writer,
                      forensic=args.verb == "inspect") as registry:
            if args.verb == "register":
                result = registry.register(args.path, args.kind, args.campaign,
                    args.capability, state=args.state, zone=args.zone,
                    session_id=args.session_id, actor=args.actor)
            elif args.verb == "transition":
                result = registry.transition(args.id, args.to, args.reason,
                    args.campaign, hitl=args.hitl, actor=args.actor)
            elif args.verb == "measure":
                result = registry.measure(args.id, args.campaign, actor=args.actor)
            elif args.verb == "show":
                result = registry.show(id_=args.id, path=args.path, campaign=args.campaign)
            elif args.verb == "view":
                result = registry.view(campaign=args.campaign)
            elif args.verb == "head":
                result = registry.head()
            else:
                result = registry.inspect()
            print(json.dumps(result, sort_keys=True))
            return 3 if registry.integrity == "GAP" else 0
    except IntegrityGap as exc:
        print("artifact registry refused: " + str(exc), file=sys.stderr)
        return 3
    except (RegistryError, OSError, KeyError, ValueError, TypeError) as exc:
        print("artifact registry refused: " + str(exc), file=sys.stderr)
        return 2

def main(argv=None):
    return run_cli(_cli, sys.argv[1:] if argv is None else argv)

if __name__ == "__main__":
    from artifact_registry import _cli as _entry
    raise SystemExit(run_cli(_entry, sys.argv[1:]))
