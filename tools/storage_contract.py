"""Pure byte validation, class-specific estimates, and budget projection."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from fractions import Fraction
from typing import Any

from errors import IntegrityError

UNKNOWN = "UNKNOWN"
MAX_BYTES = 2**63 - 1
RESOURCE_CLASSES = ("LIGHT", "NORMAL", "HEAVY")
QUALITIES = ("EXACT", "LOWER_BOUND", "UNKNOWN")
EXECUTION_STATES = ("planned", "running", "done")
_ESTIMATE_FIELDS = frozenset(("resource_class", "est_disk_bytes", "execution_state"))


def _refuse(cause: str) -> IntegrityError:
    """Build a stable Core refusal with a concise, field-specific cause."""
    return IntegrityError(cause)


def validate_bytes(value: object, *, field: str = "bytes") -> int | str:
    """Return a signed-64-bit non-negative byte count or explicit UNKNOWN."""
    if isinstance(value, str) and value == UNKNOWN:
        return UNKNOWN
    if isinstance(value, bool) or not isinstance(value, int):
        raise _refuse(f"{field} must be an integer byte count or 'UNKNOWN'")
    checked = int(value)
    if checked < 0:
        raise _refuse(f"{field} must not be negative")
    if checked > MAX_BYTES:
        raise _refuse(f"{field} exceeds the maximum supported byte count")
    return checked


def _known_bytes(value: object, *, field: str) -> int:
    checked = validate_bytes(value, field=field)
    if checked == UNKNOWN:
        raise _refuse(f"{field} must be known")
    return checked


def _closed_mapping(
    value: object, fields: frozenset[str], *, name: str
) -> dict[str, Any]:
    """Snapshot and validate a mapping's exact key set before reading values."""
    if not isinstance(value, Mapping):
        raise _refuse(f"{name} must be a mapping")
    snapshot = dict(value)
    keys = set(snapshot)
    missing, extra = fields - keys, keys - fields
    if missing or extra:
        missing_names = sorted(map(repr, missing))
        extra_names = sorted(map(repr, extra))
        raise _refuse(
            f"{name} keys mismatch (missing={missing_names!r}, extra={extra_names!r})"
        )
    return snapshot


def _warn_threshold(warn_fraction: int | float, budget: int) -> Fraction:
    """Compare the decimal fraction users supplied without binary rounding."""
    return Fraction(str(float(warn_fraction))) * budget


def _usage_verdict(used: int, budget: int, threshold: Fraction) -> str:
    if used > budget:
        return "OVER"
    if used >= threshold:
        return "WARN"
    return "OK"


def estimate_disk_bytes(
    resource_class: str,
    est_disk_bytes: int | str,
    *,
    unknown_estimate_bytes: int,
    light_allowance_bytes: int,
) -> int:
    """Resolve declared bytes or the nonzero stand-in for an UNKNOWN estimate."""
    if not isinstance(resource_class, str) or resource_class not in RESOURCE_CLASSES:
        raise _refuse(f"resource_class must be one of {RESOURCE_CLASSES!r}")
    declared = validate_bytes(est_disk_bytes, field="est_disk_bytes")
    unknown_estimate = _known_bytes(
        unknown_estimate_bytes, field="unknown_estimate_bytes"
    )
    light_allowance = _known_bytes(light_allowance_bytes, field="light_allowance_bytes")
    if declared != UNKNOWN:
        return declared
    resolved = light_allowance if resource_class == "LIGHT" else unknown_estimate
    if resolved == 0:
        raise _refuse("UNKNOWN estimate stand-in must be nonzero")
    return resolved


def project_budget(
    used_bytes: int | str,
    quality: str,
    budget_bytes: int,
    warn_fraction: float,
    estimates: Sequence[Mapping[str, Any]],
    *,
    unknown_estimate_bytes: int,
    light_allowance_bytes: int,
) -> dict[str, Any]:
    """Return current and projected budget fields with measurement certainty.

    ``verdict`` describes measured usage: EXACT yields OK/WARN/OVER, LOWER_BOUND
    may establish WARN/OVER but reports UNKNOWN when it would otherwise say OK,
    and UNKNOWN quality or usage yields UNKNOWN. ``used_bytes`` echoes the
    validated count or sentinel; ``budget_bytes`` is a positive validated count.
    ``projected_bytes`` adds planned and running rows, substituting configured
    stand-ins for UNKNOWN estimates; done rows are validated but excluded. With
    known usage and an EXACT or LOWER_BOUND quality it is the numeric sum;
    otherwise it is UNKNOWN. ``quality`` echoes the validated quality and
    ``exact`` is true only for EXACT quality with known usage. ``projected_over``
    is true when the projection exceeds budget, false only for EXACT quality
    when it does not, and UNKNOWN otherwise. ``projected_verdict`` uses the same
    certainty rule as ``verdict`` against projected usage.
    """
    used = validate_bytes(used_bytes, field="used_bytes")
    budget = _known_bytes(budget_bytes, field="budget_bytes")
    if budget == 0:
        raise _refuse("budget_bytes must be greater than zero")
    unknown_estimate = _known_bytes(
        unknown_estimate_bytes, field="unknown_estimate_bytes"
    )
    light_allowance = _known_bytes(light_allowance_bytes, field="light_allowance_bytes")
    if not isinstance(quality, str) or quality not in QUALITIES:
        raise _refuse(f"quality must be one of {QUALITIES!r}")
    if quality != "UNKNOWN" and used == UNKNOWN:
        raise _refuse("known quality requires known used_bytes")
    if isinstance(warn_fraction, bool) or not isinstance(warn_fraction, (int, float)):
        raise _refuse("warn_fraction must be finite and strictly between 0 and 1")
    if not 0 < warn_fraction < 1 or not math.isfinite(warn_fraction):
        raise _refuse("warn_fraction must be finite and strictly between 0 and 1")
    threshold = _warn_threshold(warn_fraction, budget)
    if not isinstance(estimates, Sequence) or isinstance(
        estimates, (str, bytes, bytearray)
    ):
        raise _refuse("estimates must be a sequence of closed estimate rows")

    projected_addition = 0
    for index, raw in enumerate(estimates):
        row = _closed_mapping(raw, _ESTIMATE_FIELDS, name=f"estimates[{index}]")
        resource_class = row["resource_class"]
        state = row["execution_state"]
        if not isinstance(resource_class, str) or resource_class not in RESOURCE_CLASSES:
            raise _refuse(f"estimates[{index}].resource_class is invalid")
        if not isinstance(state, str) or state not in EXECUTION_STATES:
            raise _refuse(f"estimates[{index}].execution_state is invalid")
        estimate = validate_bytes(
            row["est_disk_bytes"], field=f"estimates[{index}].est_disk_bytes"
        )
        if state != "done":
            projected_addition += estimate_disk_bytes(
                resource_class,
                estimate,
                unknown_estimate_bytes=unknown_estimate,
                light_allowance_bytes=light_allowance,
            )

    exact = quality == "EXACT"
    if used == UNKNOWN or quality == "UNKNOWN":
        verdict = "UNKNOWN"
        projected: int | str = UNKNOWN
        projected_over: bool | str = UNKNOWN
        projected_verdict = "UNKNOWN"
    else:
        projected_total = used + projected_addition
        projected = validate_bytes(projected_total, field="projected_bytes")
        measured_verdict = _usage_verdict(used, budget, threshold)
        verdict = (
            measured_verdict
            if exact or measured_verdict != "OK"
            else "UNKNOWN"
        )
        projected_over = (
            True if projected > budget else False if exact else "UNKNOWN"
        )
        projected_measured = _usage_verdict(projected, budget, threshold)
        projected_verdict = (
            projected_measured
            if exact or projected_measured != "OK"
            else "UNKNOWN"
        )

    return {
        "verdict": verdict,
        "used_bytes": used,
        "budget_bytes": budget,
        "projected_bytes": projected,
        "quality": quality,
        "exact": exact,
        "projected_over": projected_over,
        "projected_verdict": projected_verdict,
    }
