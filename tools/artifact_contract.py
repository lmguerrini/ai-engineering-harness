"""Pure validation for portable artifact lifecycle contract records."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from errors import IntegrityError
from storage_contract import _closed_mapping

# Keep the provisional six-state vocabulary in one easy-to-change constant.
STATES = ("ACTIVE", "REQUIRED_EVIDENCE", "ARCHIVE", "REGENERABLE", "ORPHANED", "UNKNOWN")
KINDS = (
    "clone", "worktree", "run-root", "snapshot", "fixture", "log", "browser-artifact",
    "candidate-package", "cache", "scratch", "evidence", "report", "other",
)
ZONES = ("CANONICAL_CODE", "ACTIVE_WORKSPACE", "HISTORICAL", "CACHE", "TRANSIENT", "EXTERNAL")
PROTECTIONS = (
    "FROZEN_RELEASE", "PROTECTED_PIN", "EVIDENCE_RETAINED", "GIT_HISTORY", "OTHER_SESSION",
    "OTHER_OWNER", "RECENT", "DECLARED", "ACTIVE_WORKTREE",
)
RETENTION_POLICIES = ("keep", "until-closure", "days", "until-superseded", "UNKNOWN")
_FIELDS = frozenset((
    "artifact_id", "kind", "state", "zone", "protections", "retention",
    "evidence_refs", "source_refs",
))
_RETENTION_FIELDS = frozenset(("policy", "days", "until", "reason"))
_DRIVE_PREFIX = re.compile(r"^[A-Za-z]:")
_REFERENCE = re.compile(r"^sha256-(?P<digest>[0-9a-f]{64})-(?P<name>.+)$")


def _refuse(cause: str) -> IntegrityError:
    """Build a stable Core refusal with a specific cause."""
    return IntegrityError(cause)


def _opaque_identifier(value: object, *, field: str) -> str:
    """Accept bounded opaque IDs while excluding path shapes and controls.

    These values identify records; refusing path syntax prevents machine-local
    locations from entering portable Core records.
    """
    if not isinstance(value, str) or not value:
        raise _refuse(f"{field} must be a non-empty opaque identifier")
    if len(value) > 256:
        raise _refuse(f"{field} exceeds the 256-character identifier limit")
    if value != value.strip():
        raise _refuse(f"{field} must not have leading or trailing whitespace")
    if not any(char.isprintable() and not char.isspace() for char in value):
        raise _refuse(f"{field} must contain a printable non-whitespace character")
    if any(not char.isprintable() for char in value):
        raise _refuse(
            f"{field} must not contain non-printable, zero-width or non-standard space character"
        )
    if value in (".", ".."):
        raise _refuse(f"{field} must not be a dot path component")
    if _DRIVE_PREFIX.match(value):
        raise _refuse(f"{field} must not have a drive prefix")
    if "/" in value or "\\" in value or value.startswith("~"):
        raise _refuse(f"{field} must not look like a filesystem path")
    return value


def _reference_list(value: object, *, field: str) -> list[str]:
    if not isinstance(value, list):
        raise _refuse(f"{field} must be a list")
    result = []
    for index, item in enumerate(value):
        match = _REFERENCE.fullmatch(item) if isinstance(item, str) else None
        if match is None:
            raise _refuse(f"{field}[{index}] must match the evidence reference grammar")
        name = match.group("name")
        if (
            not name or len(name) > 255 or name in (".", "..")
            or "/" in name or "\\" in name
            or any(not char.isprintable() for char in name)
        ):
            raise _refuse(
                f"{field}[{index}] name must be one printable filename component"
            )
        result.append(item)
    return result


def _retention(value: object) -> dict[str, Any]:
    row = _closed_mapping(value, _RETENTION_FIELDS, name="retention")
    policy, days, until, reason = (
        row["policy"], row["days"], row["until"], row["reason"]
    )
    if not isinstance(policy, str) or policy not in RETENTION_POLICIES:
        raise _refuse(f"retention.policy must be one of {RETENTION_POLICIES!r}")
    # Reason is record data, free text, and is never interpreted as Core history.
    if not isinstance(reason, str) or not reason.strip():
        raise _refuse("retention.reason must be a non-empty free-text string")
    if policy == "days":
        if isinstance(days, bool) or not isinstance(days, int) or days < 0:
            raise _refuse("retention.days must be a non-negative integer for policy 'days'")
        if until != "UNKNOWN":
            raise _refuse("retention.until must be 'UNKNOWN' for policy 'days'")
    elif policy == "until-superseded":
        if days != "UNKNOWN":
            raise _refuse("retention.days must be 'UNKNOWN' for policy 'until-superseded'")
        if until == "UNKNOWN":
            raise _refuse("retention.until must name an artifact for policy 'until-superseded'")
        until = _opaque_identifier(until, field="retention.until")
    elif days != "UNKNOWN" or until != "UNKNOWN":
        raise _refuse("retention.days and retention.until must be 'UNKNOWN' for this policy")
    return {"policy": policy, "days": days, "until": until, "reason": reason}


def validate_artifact_contract(document: Mapping[str, Any]) -> dict[str, Any]:
    """Validate and copy a closed lifecycle record without path capabilities.

    ``artifact_id`` and ``source_refs`` are bounded opaque identifiers;
    ``evidence_refs`` use the content-addressed grammar with a single printable
    filename component. Path-shaped identifiers and reference names are
    refused so machine-local locations cannot enter portable Core records.
    """
    row = _closed_mapping(document, _FIELDS, name="artifact contract")
    artifact_id = _opaque_identifier(row["artifact_id"], field="artifact_id")
    for field, vocabulary in (("kind", KINDS), ("state", STATES), ("zone", ZONES)):
        value = row[field]
        if not isinstance(value, str) or value not in vocabulary:
            raise _refuse(f"{field} must be one of {vocabulary!r}")
    protections = row["protections"]
    if not isinstance(protections, list):
        raise _refuse("protections must be a list")
    if any(not isinstance(item, str) or item not in PROTECTIONS for item in protections):
        raise _refuse("protections contains an unsupported value")
    if len(set(protections)) != len(protections):
        raise _refuse("protections must not contain duplicates")
    retention = _retention(row["retention"])
    evidence_refs = _reference_list(row["evidence_refs"], field="evidence_refs")
    raw_source_refs = row["source_refs"]
    if not isinstance(raw_source_refs, list):
        raise _refuse("source_refs must be a list")
    source_refs = [
        _opaque_identifier(item, field=f"source_refs[{index}]")
        for index, item in enumerate(raw_source_refs)
    ]
    return {
        "artifact_id": artifact_id,
        "kind": row["kind"],
        "state": row["state"],
        "zone": row["zone"],
        "protections": list(protections),
        "retention": retention,
        "evidence_refs": evidence_refs,
        "source_refs": source_refs,
    }


def is_non_proposable(state: str, protections: Sequence[str]) -> bool:
    """Return whether state or any protection blocks proposal eligibility."""
    if not isinstance(state, str) or state not in STATES:
        raise _refuse(f"state must be one of {STATES!r}")
    if not isinstance(protections, Sequence) or isinstance(
        protections, (str, bytes, bytearray, memoryview)
    ):
        raise _refuse("protections must be a sequence of protection strings")
    if any(not isinstance(item, str) or item not in PROTECTIONS for item in protections):
        raise _refuse("protections contains an unsupported value")
    return state in ("ACTIVE", "REQUIRED_EVIDENCE", "UNKNOWN") or bool(protections)
