"""Read adapter-published runtime state without contacting an execution surface.

Schema ``runtime-pack-provider-state-1`` is a JSON object with finite epoch
``observed_at``, nonempty ``source``, and ``entries``. Each entry has ``identity``
as the eight strings in qualification's configuration-key order (surface,
family, client, model_observed, effort, isolation, network,
authentication_class), ``state`` from the runtime vocabulary except derived
UNQUALIFIED, and a ``reason``. An empty entries list asserts nothing about
unlisted configurations. This reader only opens the supplied document.
Freshness is enforced by ``read_inventory`` only; direct ``RuntimeState``
inputs and ``state_for`` do not age observations.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from errors import GateRefusal

NOT_INSTALLED = "NOT_INSTALLED"
UNAVAILABLE = "UNAVAILABLE"
UNQUALIFIED = "UNQUALIFIED"
QUOTA_EXHAUSTED = "QUOTA_EXHAUSTED"
REFUSED = "REFUSED"
AVAILABLE = "AVAILABLE"
UNKNOWN = "UNKNOWN"
SCHEMA = "runtime-pack-provider-state-1"
STATES = frozenset((NOT_INSTALLED, UNAVAILABLE, UNQUALIFIED,
                    QUOTA_EXHAUSTED, REFUSED, AVAILABLE, UNKNOWN))
_PUBLISHED = STATES - {UNQUALIFIED}


class InventoryError(GateRefusal):
    code = "PROVIDER_STATE_REFUSAL"


class MissingInventoryError(InventoryError):
    code = "MISSING_INVENTORY"


def _bounded_reason(value: object) -> str:
    cleaned = "".join(ch if ch.isprintable() else "�" for ch in str(value))
    return cleaned[:510] + "…" if len(cleaned) > 511 else cleaned


def _finite(value: object) -> bool:
    try:
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    except OverflowError:
        return False


@dataclass(frozen=True)
class RuntimeState:
    identity: tuple[str, ...]
    state: str
    observed_at: float
    source: str
    reason: str

    def __post_init__(self) -> None:
        if (not isinstance(self.identity, tuple) or len(self.identity) != 8
                or any(not isinstance(part, str) or not part.strip() for part in self.identity)
                or not isinstance(self.state, str) or self.state not in _PUBLISHED
                or not _finite(self.observed_at)
                or not isinstance(self.source, str) or not self.source.strip()
                or not isinstance(self.reason, str)):
            raise InventoryError("invalid_runtime_state")
        object.__setattr__(self, "source", _bounded_reason(self.source))
        object.__setattr__(self, "reason", _bounded_reason(self.reason))


def read_inventory(path: str | Path, *, now: float, max_age_s: float = 300.0) -> tuple[RuntimeState, ...]:
    """Read one snapshot; stale entries become UNKNOWN and are never cached."""
    if not _finite(now):
        raise InventoryError("invalid_now")
    if not _finite(max_age_s) or max_age_s < 0:
        raise InventoryError("invalid_max_age")
    try:
        raw = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise MissingInventoryError("missing_inventory") from exc
    except (OSError, UnicodeError) as exc:
        raise InventoryError("unreadable_inventory") from exc
    try:
        document = json.loads(raw)
    except (ValueError, TypeError, RecursionError) as exc:
        raise InventoryError("malformed_inventory") from exc
    if not isinstance(document, dict) or document.get("schema") != SCHEMA:
        raise InventoryError("invalid_schema")
    if set(document) != {"schema", "observed_at", "source", "entries"}:
        raise InventoryError("invalid_inventory_fields")
    observed_at = document.get("observed_at")
    source = document.get("source")
    entries = document.get("entries")
    if (not _finite(observed_at) or not isinstance(source, str)
            or not source.strip() or not isinstance(entries, list)):
        raise InventoryError("invalid_inventory_fields")
    if observed_at > now:
        raise InventoryError("future_observation")
    result = []
    seen = set()
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {"identity", "state", "reason"}:
            raise InventoryError("invalid_entry")
        identity = entry.get("identity")
        state = entry.get("state")
        reason = entry.get("reason")
        if (not isinstance(identity, list) or len(identity) != 8
                or any(not isinstance(part, str) or not part.strip() for part in identity)
                or not isinstance(state, str) or state not in _PUBLISHED
                or not isinstance(reason, str)):
            raise InventoryError("invalid_entry")
        key = tuple(identity)
        if key in seen:
            raise InventoryError("duplicate_identity")
        seen.add(key)
        result.append(RuntimeState(key, UNKNOWN if now - observed_at > max_age_s else state,
                                   float(observed_at), _bounded_reason(source),
                                   "stale" if now - observed_at > max_age_s else _bounded_reason(reason)))
    return tuple(result)


def state_for(states: Mapping | tuple[RuntimeState, ...] | list[RuntimeState],
              identity: tuple[str, ...]) -> str:
    """Return the configuration's state, or UNKNOWN when it has no entry."""
    if isinstance(states, Mapping):
        entry = states.get(tuple(identity))
        return entry.state if isinstance(entry, RuntimeState) else UNKNOWN
    for entry in states:
        if entry.identity == tuple(identity):
            return entry.state
    return UNKNOWN


def effective_state(runtime: RuntimeState | str, grade: object) -> str:
    state = runtime.state if isinstance(runtime, RuntimeState) else runtime
    name = getattr(grade, "grade", grade)
    return UNQUALIFIED if state == AVAILABLE and name not in ("confirmed", "provisional") else state
