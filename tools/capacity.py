"""A refusal before a dispatch, not a queue that dispatches.

Eight workers went out in two waves drawn from the coordinator's own rolling
window. Two came back complete, three partial, three with nothing. **Eighty-one
records were lost**, and the rule that produced the wave was not careless — it
was a recorded routing rule, *default to the worker*, which had been correct
every previous time because the pools had always been independent. It had never
stated that precondition, because the precondition had never been false.

Weekly capacity was never the binding constraint. The rolling session window
was, and six of eight workers died on it.

So this module exists to answer one question before one dispatch: **given what
is known about this pool, is issuing this dispatch safe?** It holds no queue, it
has no dispatch verb, and it never decides what to run next. The frozen record
forbids a scheduler and this is not one: a queue that later drains is a
scheduler however it is described.

## What it will not invent

There is **no universal reserve percentage here, and there will not be one.** A
number that fits one provider's window is wrong for another's, and a wrong one
fails in both directions — too low reproduces the loss, too high strands
capacity that had no other use. The project declares its reserves and this
module enforces them.

`UNKNOWN` is a first-class reading and the common one: one of the two providers
in the evidence base had **no machine-readable capacity surface at all**. A gate
that cannot represent `UNKNOWN` will invent a number, so this one represents it
and becomes **conservative** rather than precise — serial dispatch on that pool
and no fan-out. It does not refuse outright, because a gate that deadlocks
whenever telemetry is absent is a gate a coordinator routes around.

## Authority does not move

`policy/hitl-matrix.md` row 15 governs wait-versus-spend, and **the wait-versus-
spend branch is not automated here.** A dispatch that carries a semantic or
product decision may go to the executor class it was classed for and nowhere
else, whatever is still answering. Rerouting it under resource pressure is
refused, not preferred against.

That rule was asserted once with no field on a task to hang it on, so the
rehearsal that tested it could only pass on a hand-labelled fixture. It is a
**precondition** here: a dispatch that does not state its authority class is
refused before anything else is considered.

## The cost policy, before the arithmetic (D32 invariant 6)

A route that reaches this module has already passed whatever billing checks its
caller made. **Cost is verified here anyway, before any arithmetic**, whenever
the caller supplies the project's `cost_policy` — the pools that project
authorises billing against and what it says about each billing mode — because a
window that can carry the dispatch says nothing about whether the POOL may be
billed at all. An unknown billing mode, a metered target, a mode or pool the
policy does not positively authorise, or a billed route without an established
fingerprint is refused with a sentence that states **no arithmetic was
performed**; the window, the reserve and the cost are never compared on a route
that fails here — nor is the reserve summed nor the reading aged, because the
denial is reached before any capacity analysis at all and can be produced by a
reserve whose total refuses to be computed. Before the policy is asked, the
records that describe the route must agree: a stated pool mode, provider or
pool id that contradicts the bound manifest, a manifest and a fingerprint that
contradict each other, or a mode the policy's `pool_modes` declares
differently, is refused the same way. A pool contradicted by the fingerprint
established for the route is the one exception: that is a caller defect and is
RAISED as an `IntegrityError`, as it always was, after the policy's own
refusals. A caller that supplies no policy keeps the earlier capacity
arithmetic behaviour for ordinary routes except a route any of whose records
states `metered_api`, which is refused before arithmetic; those disagreements
are still refused or raised and a pool that states `local` with neither a
manifest nor a fingerprint still refuses unless a cost policy declares that
exact mode for its pool id; the
earlier interface had no place to establish that exemption safely.

The fingerprint a billed route must carry is `provider_manifest`'s — computed
by whoever inspected the environment, supplied here as a fact. This module never
reads an environment itself: names, never values, is that module's rule and a
gate that went looking for credentials would be a gate positioned to leak one.

## Not dispatched is not dispatched-and-lost

Three of the eight were the second. A record that cannot tell them apart cannot
learn anything from either, so the outcome vocabulary keeps them separate and
`IN_FLIGHT` distinct from both.
"""

from __future__ import annotations

import math
import re
import unicodedata
from datetime import datetime, timezone
from dataclasses import dataclass, field
from typing import Mapping, Sequence

import provider_manifest
import resource_observation
from errors import IntegrityError, PreconditionError

__all__ = [
    "UNKNOWN",
    "PoolKind",
    "WindowKind",
    "Pool",
    "Reserve",
    "AuthorityClass",
    "Dispatch",
    "Verdict",
    "RefusalClass",
    "Decision",
    "DispatchOutcome",
    "CostPolicy",
    "cost_policy_from",
    "ALLOW",
    "REFUSE_MODE",
    "gate",
    "pool_from_observation",
]

#: Not a number, not zero, and never estimated into one.
UNKNOWN = "UNKNOWN"


#: Beyond this, the age of a reading is reported as an unknown rather than
#: ignored. NOT a judgement that the reading is wrong — a window that refills
#: weekly and one that refills per-minute disagree about an hour, and this
#: module does not know which it is looking at. It is the point past which
#: silence about the age would itself be a claim.
_STALE_READING_SECONDS = 3600.0


def _caller_clock(now: object) -> "float | None":
    """The optional caller clock, validated — a named refusal, never a traceback.

    `gate` is the boundary a rehearsal hands its deterministic clock to, and a
    clock that is not a finite number cannot age a reading in either direction:
    `datetime.fromtimestamp` raises `ValueError`/`OverflowError` on NaN and the
    infinities — an interpreter error where this pack has a word for a refusal —
    while against a NaN every comparison is false, so `freshness` would answer
    FRESH and the gate would DISPATCH on a reading nobody dated. `bool` is an
    `int` in Python and is refused like every other non-number; `None` is the
    default and stays the clock, exactly as before.
    """
    if now is None:
        return None
    if isinstance(now, bool) or not isinstance(now, (int, float)) or not _is_moment(now):
        raise IntegrityError(
            "`now` is a finite number of epoch seconds, or None for the clock; a moment nobody "
            "can compare cannot age a reading, and every comparison against a non-finite one "
            "is false — so it would pass every freshness guard rather than fail one",
            found=(repr(now) if isinstance(now, float)
                   or (isinstance(now, int) and now.bit_length() <= 64)
                   else type(now).__name__),
        )
    return now


def _is_moment(value: "int | float") -> bool:
    """Whether a number is an epoch second a calendar date can be made from.

    NaN and the infinities are no moment, and neither is a number no float can
    hold or one past the years `datetime` represents: `math.isfinite` raises
    `OverflowError` on an integer of 400 digits and `datetime.fromtimestamp`
    raises it on `1e20`, interpreter errors where this pack has a word for a
    refusal.
    """
    try:
        datetime.fromtimestamp(value, tz=timezone.utc)
    except (OverflowError, ValueError, OSError):
        return False
    return True


def _age_seconds(observed_at, now: "float | None" = None) -> "float | None":
    # `now` is an input, not an ambient fact: a rehearsal that aged a reading
    # against the wall clock could not reproduce a verdict an hour later, which
    # is the same defect as a fixture whose synthetic clock is compared against
    # the real one. Absent, it is the clock — exactly as before.
    moment = _moment(observed_at) if isinstance(observed_at, str) and observed_at else None
    if moment is None:
        return None
    clock = (datetime.fromtimestamp(now, tz=timezone.utc) if now is not None
             else datetime.now(timezone.utc))
    return (clock - moment).total_seconds()


def _iso_utc(epoch: object) -> "str | None":
    """An epoch moment as `YYYY-MM-DDTHH:MM:SSZ`, or None when it is not a moment.

    The pool's own timestamps are ISO text while an observation counts in epoch
    seconds, and a writer that copied the number across would produce a reading
    nobody could age — the field exists to be parsed by `_moment`.
    """
    if isinstance(epoch, bool) or not isinstance(epoch, (int, float)):
        return None
    if not math.isfinite(epoch):
        return None
    return datetime.fromtimestamp(float(epoch), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _moment(text: str) -> "datetime | None":
    """An ISO-8601 instant, or None. Naive input is read as UTC."""
    try:
        parsed = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


class PoolKind:
    #: Drawn from the same window the coordinator itself consumes. The failure
    #: mode: spending it can leave nothing to read the result with.
    SHARED_WITH_COORDINATOR = "shared_with_coordinator"
    #: A genuinely separate quota. The reason the recovery routing worked.
    INDEPENDENT = "independent"
    UNKNOWN = UNKNOWN

    ALL = (SHARED_WITH_COORDINATOR, INDEPENDENT, UNKNOWN)


class WindowKind:
    ROLLING = "rolling"
    WEEKLY = "weekly"
    UNKNOWN = UNKNOWN

    ALL = (ROLLING, WEEKLY, UNKNOWN)


class AuthorityClass:
    #: The task carries no semantic or product decision, so which executor runs
    #: it is a routing question.
    AUTHORITY_FREE = "authority_free"
    #: The task carries a decision. It goes where it was classed to go, and
    #: nowhere else, whatever is still answering.
    CARRIES_AUTHORITY = "carries_authority"

    ALL = (AUTHORITY_FREE, CARRIES_AUTHORITY)


class Verdict:
    DISPATCH = "DISPATCH"
    #: Allowed, and only one at a time on this pool. What `UNKNOWN` earns.
    #:
    #: A blind reader called this a violation of the no-evidence rule: the gate
    #: answers *may dispatch* with five unknowns behind it. **The verdict is
    #: deliberate and it is kept.** No machine-readable quota surface is the
    #: ORDINARY case for the providers this pack routes to, and a gate that
    #: refused every dispatch it could not compute would refuse all of them —
    #: which is not conservatism, it is unusability, and the coordinator would
    #: route around it within a day.
    #:
    #: What UNKNOWN buys is the most conservative posture that still permits
    #: work: one at a time, so an unmeasured window cannot be drained in
    #: parallel, and every unknown named in the decision. The reader's point is
    #: answered by disclosure rather than by refusal, and `why` now says
    #: explicitly when NO arithmetic was performed at all — which is a different
    #: statement from arithmetic that came out favourable.
    DISPATCH_SERIALLY = "DISPATCH_SERIALLY"
    REFUSE = "REFUSE"
    #: The pool is spent. Names the reset horizon, or says it is unknown.
    REFUSE_UNTIL_RESET = "REFUSE_UNTIL_RESET"
    #: A human decision under row 15. This module does not take it.
    ESCALATE_ROW_15 = "ESCALATE_ROW_15"

    ALL = (DISPATCH, DISPATCH_SERIALLY, REFUSE, REFUSE_UNTIL_RESET, ESCALATE_ROW_15)


class RefusalClass:
    """Names why a decision refuses dispatch so callers need not parse prose."""
    #: The task's authority or its declared fallback routes forbid this reroute.
    AUTHORITY = "AUTHORITY"
    #: The billing route fails a positive project policy requirement, or its
    #: billing facts disagree or cannot be verified, so no arithmetic runs.
    BILLING_POLICY = "BILLING_POLICY"
    #: Before reset, the pool cannot cover this dispatch's estimated cost.
    PROVIDER_EXHAUSTED = "PROVIDER_EXHAUSTED"
    #: The dispatch would consume capacity reserved for declared work.
    DECLARED_RESERVE = "DECLARED_RESERVE"
    #: Capacity remains, but not enough to read and verify this result.
    RESULT_UNAFFORDABLE = "RESULT_UNAFFORDABLE"
    #: Unknown capacity cannot safely admit another active dispatch.
    ADMISSION = "ADMISSION"
    #: A human decision is required under escalation policy.
    ESCALATION = "ESCALATION"

    ALL = (AUTHORITY, BILLING_POLICY, PROVIDER_EXHAUSTED, DECLARED_RESERVE,
           RESULT_UNAFFORDABLE, ADMISSION, ESCALATION)


class DispatchOutcome:
    """What became of a dispatch. Four answers, and the first two are the ones
    a two-valued record conflates.

    **Produced, not merely enumerated.** An auditor observed that nothing in the
    release wrote or read any of these values and that the only test restated
    the class definition — *an assertion that would pass unchanged if the
    mechanism it names were deleted, because there was no mechanism.* So
    `Decision.outcome` derives one: a refusal is `NOT_DISPATCHED`, and a
    permitted dispatch is `IN_FLIGHT` until a caller records what became of it.
    The two the record must never conflate are then produced by different
    parties at different times, which is the distinction they exist for.
    """

    NOT_DISPATCHED = "NOT_DISPATCHED"
    DISPATCHED_AND_LOST = "DISPATCHED_AND_LOST"
    DISPATCHED_AND_CONSUMED = "DISPATCHED_AND_CONSUMED"
    IN_FLIGHT = "IN_FLIGHT"

    ALL = (NOT_DISPATCHED, DISPATCHED_AND_LOST, DISPATCHED_AND_CONSUMED, IN_FLIGHT)


def _quantity(value: object, *, field: str) -> float | str:
    """A non-negative number, or `UNKNOWN`. Nothing in between."""
    if value == UNKNOWN or value is None:
        return UNKNOWN
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise IntegrityError(
            f"{field} is a non-negative quantity or UNKNOWN; a guess dressed as a number is the "
            "thing this module exists not to produce",
            found=repr(value),
        )
    # Checked BEFORE the sign, because every comparison against a NaN is False:
    # `NaN < 0` is False, so a NaN passed the sign check, and then
    # `remaining - cost < reserve` was False too and the gate DISPATCHED an
    # unmeasurable pool. Found by a cross-vendor auditor. `gitread` already
    # refuses a non-finite timeout for exactly this reason and the rule was not
    # carried across.
    if not math.isfinite(value):
        raise IntegrityError(
            f"{field} is not a finite number, and every comparison against it is false — so it "
            "would pass every guard below rather than fail one. UNKNOWN is how this module says "
            "it does not know",
            found=repr(value),
        )
    if value < 0:
        raise IntegrityError(f"{field} is a non-negative quantity or UNKNOWN", found=repr(value))
    return float(value)


@dataclass(frozen=True)
class Pool:
    """One quota window, as it was last observed.

    ``observed_at`` matters as much as ``remaining``: a reading is evidence
    about the moment it was taken, it carries its own age, and it licenses no
    claim about what the next dispatch will cost.
    """

    pool_id: str
    kind: str = PoolKind.UNKNOWN
    window: str = WindowKind.UNKNOWN
    #: Units left, in whatever the provider counts. `UNKNOWN` is the ordinary
    #: case for a provider with no machine-readable surface.
    remaining: float | str = UNKNOWN
    unit: str = "units"
    #: When the window refills, if that is observable. Surfaced so a coordinator
    #: can reason about it; this module encodes no preference, because "spend it
    #: before it resets" is a routing judgement and not a safety rule.
    resets_at: str | None = None
    observed_at: str | None = None
    #: Dispatches already running against this pool.
    active_workers: int = 0
    #: How this pool's capacity is paid for. UNKNOWN or one of the declared
    #: billing modes — read from `provider_manifest` rather than restated here,
    #: because two vocabularies for one fact is how a metered route comes to read
    #: as a subscription one (D29).
    billing_mode: str = UNKNOWN
    #: Who was read. A figure nobody can attribute cannot be re-derived when the
    #: provider's surface changes.
    provider_id: str = UNKNOWN
    #: The normalised observation this reading came from, exactly as
    #: `resource_observation.ResourceObservation.as_record()` produces it (D33).
    #: A pool that carries one is judged for freshness by THAT source's own
    #: horizon rather than by this module's reporting ceiling; a pool without one
    #: is a 2.5.0-shaped declaration and behaves exactly as before.
    observation: dict | None = None
    #: Which of the observation's windows this pool is measured against, when
    #: the pool was built from one (`pool_from_observation`). The observation
    #: carries every window its source exposed and the pool's figures come from
    #: one of them, so a pool whose OWN window the source marked UNAVAILABLE is
    #: UNAVAILABLE however fresh a sibling window is. Absent, the pool is judged
    #: by the observation as a whole, exactly as before.
    window_name: str | None = None

    def __post_init__(self) -> None:
        if not (self.pool_id or "").strip():
            raise IntegrityError("a pool has an id; an unnamed window cannot be reasoned about")
        if self.kind not in PoolKind.ALL:
            raise IntegrityError("no such pool kind", kind=repr(self.kind),
                                 known=", ".join(PoolKind.ALL))
        if self.window not in WindowKind.ALL:
            raise IntegrityError("no such window kind", window=repr(self.window),
                                 known=", ".join(WindowKind.ALL))
        if not isinstance(self.unit, str):
            # `unit: str` is the contract this class declares, and a None, a
            # number or a mapping were all silently accepted — stored on the
            # pool, printed by this gate's own sentences (`{n} {unit} would
            # remain`), and read back by a capacity record whose per-entry
            # quarantine could never fire on a constructor that never refused.
            # Refused HERE, at the boundary that owns the field. Every string
            # keeps exactly the legitimacy it had — the public default, UNKNOWN,
            # and whatever words a provider actually counts in — and no unit
            # vocabulary is invented; the type it found is named, never the
            # value, which could be a mapping of any size.
            raise IntegrityError(
                "a pool's unit is text — whatever the provider counts in, named in its own "
                "words; a unit that is not text cannot label a quantity, and the record reader "
                "cannot quarantine what the constructor accepts",
                pool_id=self.pool_id, found=type(self.unit).__name__,
            )
        object.__setattr__(self, "remaining", _quantity(self.remaining, field="remaining"))
        if not isinstance(self.active_workers, int) or isinstance(self.active_workers, bool) or self.active_workers < 0:
            raise IntegrityError("active_workers is a count", found=repr(self.active_workers))
        if self.billing_mode != UNKNOWN and self.billing_mode not in provider_manifest.BILLING_MODES:
            raise IntegrityError(
                "a pool's billing_mode is UNKNOWN or one of the declared billing modes; a mode "
                "nobody declared is how a metered route reads as a subscription one",
                pool_id=self.pool_id, found=repr(self.billing_mode),
                known=", ".join(provider_manifest.BILLING_MODES),
            )
        if not isinstance(self.provider_id, str) or not any(
                unicodedata.category(ch)[0] in "LN" and ch not in
                "\u115f\u1160\u3164\uffa0\u2800" for ch in self.provider_id):
            found = (type(self.provider_id).__name__ if not isinstance(self.provider_id, str)
                     else repr(self.provider_id) if len(self.provider_id) <= 40
                     else f"str of {len(self.provider_id)} invisible characters")
            raise IntegrityError(
                "a pool's provider_id is non-empty text identifying who was read",
                pool_id=self.pool_id, found=found,
            )
        if self.window_name is not None and (
                not isinstance(self.window_name, str) or not self.window_name.strip()):
            raise IntegrityError(
                "a pool's window_name is the non-blank name of the observation window it is "
                "measured against, or absent",
                pool_id=self.pool_id, found=type(self.window_name).__name__,
            )
        if self.observation is not None:
            # VALIDATED THROUGH THE READER THAT OWNS THE SHAPE, then stored as
            # that reader's own `as_record()` — a plain dict of plain values, so
            # `dataclasses.asdict(pool)` and `Pool(**asdict(pool))` round-trip and
            # equality keeps comparing. `from_record` refuses an unknown key by
            # name, so a record grown a field no reader implements is a stated
            # refusal here too, never a silently slimmer observation.
            object.__setattr__(
                self, "observation",
                resource_observation.from_record(self.observation).as_record(),
            )

        # A NUMBER WITH NO MOMENT IS NOT A READING. The docstring two lines up
        # says `observed_at` matters as much as `remaining`, and the class
        # accepted a bare `remaining=100` and gated on it with no unknowns
        # recorded — a figure with no age, which is the one property that
        # distinguishes a measurement from an assertion. Found by a blind
        # auditor quoting this class's own contract back at it.
        #
        # `UNKNOWN` needs no timestamp: it is already the answer this module
        # gives when it does not know, and dating it would suggest otherwise.
        if self.remaining != UNKNOWN:
            # NOT MERELY NON-BLANK. The first version tested for a non-empty
            # string, so `--observed-at not-a-time` dispatched and an integer
            # raised a bare `AttributeError` — a required field nobody can read
            # is a required field in name only, which is what a blind reader
            # said about it.
            moment = self.observed_at if isinstance(self.observed_at, str) else None
            parsed = _moment(moment) if moment else None
            if parsed is None:
                raise IntegrityError(
                    "a numeric capacity reading states WHEN it was taken, as a timestamp that can "
                    "be read. A reading is evidence about a moment, and one whose moment cannot "
                    "be parsed can be neither aged nor compared",
                    pool_id=self.pool_id, remaining=repr(self.remaining),
                    observed_at=repr(self.observed_at),
                )
    @property
    def known(self) -> bool:
        return self.remaining != UNKNOWN

    @property
    def own_window_unavailable(self) -> bool:
        """Whether the window this pool is measured against is one its own
        observation marks UNAVAILABLE (or does not carry at all)."""
        if self.observation is None or self.window_name is None:
            return False
        observed = resource_observation.from_record(self.observation)
        return observed.window(self.window_name).availability == "UNAVAILABLE"

    def freshness_reason(self, now: float) -> str:
        """One sentence saying why `freshness` reached the verdict it did.

        The observation's own sentence, except where only this pool's window is
        unexposed: the source exposes others, so "no window is exposed" would
        be false of it.
        """
        observed = resource_observation.from_record(self.observation)
        if self.own_window_unavailable and observed.freshness(now) != "UNAVAILABLE":
            return (f"the window this pool is measured against ({self.window_name}) is not "
                    "exposed by this source")
        return observed.freshness_reason(now)

    def freshness(self, now: float) -> str:
        """FRESH, STALE, UNKNOWN or UNAVAILABLE — computed now, never stored.

        A pool that carries an observation is judged by that source's own
        horizon: the horizon travels with the reading so the verdict is about
        the source that made it, not about whoever happens to ask later (D33).
        A pool without one falls back to this module's own rule — a reading is
        STALE past `_STALE_READING_SECONDS`, UNKNOWN when there is no reading to
        age — which is the same disclosure-by-age the gate has always made.
        """
        if self.observation is not None:
            if self.own_window_unavailable:
                return "UNAVAILABLE"
            return resource_observation.from_record(self.observation).freshness(now)
        if self.remaining == UNKNOWN:
            return UNKNOWN
        age = _age_seconds(self.observed_at, now=now)
        if age is None:
            return UNKNOWN
        return "STALE" if age > _STALE_READING_SECONDS else "FRESH"


def pool_from_observation(
    observation, *, pool_id: str, kind: str, window: str, window_name: str,
    billing_mode: str = UNKNOWN, provider_id: str = UNKNOWN,
    unit: str = "percent of the window remaining", active_workers: int = 0,
) -> Pool:
    """One pool built from one named window of a normalised observation (D33).

    The observation, not the caller, supplies the figures: remaining is the
    window's own `remaining_percentage` when the source states one, else
    `100 - used_percentage` when THAT is stated, else UNKNOWN — never zero,
    because a denominator the source did not establish is not an empty window.
    The whole observation travels onto the pool as its record, so the pool can
    be re-judged for freshness by the horizon of the source that read it.
    """
    carried = tuple(item.name for item in observation.windows)
    if window_name not in carried:
        # Refused rather than defaulted: `ResourceObservation.window` answers a
        # missing name with an all-UNKNOWN window, and a pool silently measured
        # against a window the source never exposed is an invented reading.
        raise IntegrityError(
            "the observation does not carry the window this pool would be measured against",
            pool_id=pool_id, wanted=window_name,
            carried=", ".join(carried) or "none",
        )
    reading = observation.window(window_name)
    remaining: float | str = UNKNOWN
    if reading.remaining_percentage != UNKNOWN:
        remaining = float(reading.remaining_percentage)
    elif reading.used_percentage != UNKNOWN:
        remaining = 100.0 - float(reading.used_percentage)
    return Pool(
        pool_id=pool_id, kind=kind, window=window, remaining=remaining, unit=unit,
        resets_at=_iso_utc(reading.resets_at), observed_at=_iso_utc(observation.observed_at),
        active_workers=active_workers, billing_mode=billing_mode, provider_id=provider_id,
        observation=observation.as_record(), window_name=window_name,
    )


@dataclass(frozen=True)
class Reserve:
    """What is held back, declared by the project rather than by this module.

    Three distinct reserves because they are spent at three different moments
    and one of them was asked for and never instrumented. Any may be `UNKNOWN`,
    and `UNKNOWN` makes the total unknown rather than zero.
    """

    #: What the coordinator needs to keep working at all.
    coordinator: float | str = UNKNOWN
    #: What reading and verifying the result will cost. A result that cannot be
    #: consumed is negative return however cheap it was to produce.
    result_consumption: float | str = UNKNOWN
    #: Repairs and the audits a closure requires. An audit that is unaffordable
    #: at close is an audit that will be skipped at close.
    repair_and_audit: float | str = UNKNOWN

    def __post_init__(self) -> None:
        for name in ("coordinator", "result_consumption", "repair_and_audit"):
            object.__setattr__(self, name, _quantity(getattr(self, name), field=name))

    @property
    def total(self) -> float | str:
        parts = [self.coordinator, self.result_consumption, self.repair_and_audit]
        if any(part == UNKNOWN for part in parts):
            return UNKNOWN
        return sum(parts)

    @property
    def declared(self) -> bool:
        return self.total != UNKNOWN


#: D32: what a cost policy may say about a billing mode. Exactly two words,
#: and no third — a disposition a policy does not state positively is REFUSE_MODE,
#: the same direction D29 gives every unestablished billing fact.
ALLOW = "allow"
REFUSE_MODE = "refuse"

#: The closed disposition vocabulary, stated once so a refusal can name it.
_MODE_DISPOSITIONS = (ALLOW, REFUSE_MODE)

#: A billing-pool id, on the same slug shape `provider_manifest` requires of a
#: manifest's `billing_pool_id` — one vocabulary for one fact, so a pool this
#: module joins against is spelled the way the manifest that declared it is.
_POOL_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]*$")

# Modes whose route may be fingerprinted as an established no-billing route.
# Without a manifest, these need a per-pool declaration in the cost policy.
_FINGERPRINT_EXEMPT_MODES = frozenset({"local"})

#: The only keys a `cost_policy:` block implements. An unread key is a
#: declaration the project believes it made — the same rule `adapter_pin`
#: applies to `adapters:` and `provider_manifest` to a manifest.
_COST_POLICY_FIELDS = frozenset({"authorised_pools", "modes", "pool_modes"})


def _fail_closed_dispositions() -> dict:
    """Every billing mode refused: the posture of a policy that names no mode.

    Materialised rather than implied, so the fail-closed default is a value a
    report can print and a test can read — `metered_api: refuse` is right there
    in the mapping instead of being an absence somebody has to remember.
    """
    return {mode: REFUSE_MODE for mode in provider_manifest.BILLING_MODES}


@dataclass(frozen=True)
class CostPolicy:
    """The pools a project authorises billing against, and what it says about
    each billing mode (D32 invariant 6: verified before dispatch, before any
    arithmetic).

    Declared by the project in `PROJECT.yaml cost_policy:` and parsed by
    :func:`cost_policy_from`; constructed directly only by callers that want
    the fail-closed default, which authorises no pool and allows no mode.

    `authorised_pools` is explicit and complete: a pool not named in it is not
    authorised, whatever provider, credential or window stands behind it.
    `mode_dispositions` covers every mode in `provider_manifest.BILLING_MODES`
    — a mode the declaration omitted lands here as REFUSE_MODE, never as a
    presumption of permission, and `metered_api` can never be ALLOW (D32
    invariant 4: exhausted subscription quota goes to another authorised
    subscription or local pool, or PARK — never metered).
    """

    authorised_pools: tuple[str, ...] = ()
    mode_dispositions: Mapping[str, str] = field(default_factory=_fail_closed_dispositions)
    pool_modes: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.authorised_pools, tuple) or not all(
            isinstance(pool, str) and _POOL_SLUG.fullmatch(pool)
            for pool in self.authorised_pools
        ):
            raise IntegrityError(
                "a cost policy's authorised_pools are billing-pool ids — lowercase slugs — and "
                "a pool id nobody can spell is not a pool this policy authorised",
                found=repr(self.authorised_pools),
            )
        if len(set(self.authorised_pools)) != len(self.authorised_pools):
            raise IntegrityError(
                "a cost policy names each authorised pool once; a pool carried twice is two "
                "answers to one question", found=repr(self.authorised_pools),
            )
        if not isinstance(self.mode_dispositions, Mapping):
            raise IntegrityError(
                "a cost policy's mode_dispositions is a mapping of billing mode to disposition",
                found=repr(self.mode_dispositions),
            )
        modes = tuple(self.mode_dispositions)
        if set(modes) != set(provider_manifest.BILLING_MODES):
            # Materialised at parse; a direct construction that names only some
            # modes would silently allow none and still claim to be a policy.
            raise IntegrityError(
                "a cost policy states a disposition for every billing mode",
                found=", ".join(modes) or "none",
                known=", ".join(provider_manifest.BILLING_MODES),
            )
        for mode, disposition in self.mode_dispositions.items():
            if disposition not in _MODE_DISPOSITIONS:
                raise IntegrityError(
                    f"a cost policy's disposition for {mode!r} is one of two words",
                    found=repr(disposition), known=", ".join(_MODE_DISPOSITIONS),
                )
            if mode == "metered_api" and disposition == ALLOW:
                raise IntegrityError(
                    "a cost policy may not allow 'metered_api': exhausted subscription quota goes "
                    "to another authorised subscription or local pool, or PARK — never to a "
                    "metered one (D32)",
                )
        if not isinstance(self.pool_modes, Mapping):
            raise IntegrityError("a cost policy's pool_modes is a mapping of pool id to billing mode")
        for pool_id, mode in self.pool_modes.items():
            if pool_id not in self.authorised_pools:
                raise IntegrityError("cost_policy.pool_modes ids must be in authorised_pools", found=repr(pool_id))
            if mode not in provider_manifest.BILLING_MODES:
                raise IntegrityError("cost_policy.pool_modes names a billing mode outside the declared vocabulary",
                                      found=repr(mode), known=", ".join(provider_manifest.BILLING_MODES))
            if mode == "metered_api":
                raise IntegrityError("cost_policy.pool_modes may not declare 'metered_api': it can never route")

    def allows_mode(self, mode: str) -> bool:
        return self.mode_dispositions.get(mode) == ALLOW

    def authorises_pool(self, pool_id: str) -> bool:
        return pool_id in self.authorised_pools


def cost_policy_from(value: object) -> CostPolicy:
    """Parse a `cost_policy:` block, refusing anything it cannot read exactly.

    Takes the mapping the contract parser produces. Every malformed declaration
    raises; there is no path through this function that turns "could not read
    the policy" into "no policy". With no policy, ordinary capacity arithmetic
    remains available, except that manifest mismatches and unbound
    fingerprint-exempt local routes still refuse before arithmetic.

    Two refusals are worth naming because they are the ones a reader might
    expect to be permissive and are not. A mode the `modes:` block omits is
    REFUSE_MODE, not presumed allowed — D29's rule that an unestablished
    billing fact is a denied one, applied to the policy's own silence. And
    `metered_api: allow` is refused outright: no cost policy this pack reads
    may authorise a metered route, whatever window it has (D32 invariant 4).
    """
    if value is None:
        raise IntegrityError(
            "cost_policy is declared with no content. It names its authorised pools and its "
            "disposition for each billing mode explicitly, or the block is omitted entirely — "
            "a key with nothing under it states nothing, and a gate cannot guess whether that "
            "was 'no policy' or 'a policy I failed to write'",
        )
    if not isinstance(value, Mapping):
        raise IntegrityError(
            "`cost_policy:` must be a mapping", found=type(value).__name__
        )
    unknown = sorted(set(value) - _COST_POLICY_FIELDS)
    if unknown:
        raise IntegrityError(
            "`cost_policy:` declares field(s) this gate does not implement",
            unknown=", ".join(str(key) for key in unknown),
            known=", ".join(sorted(_COST_POLICY_FIELDS)),
        )

    if "authorised_pools" not in value:
        raise IntegrityError(
            "cost_policy.authorised_pools is required and explicit: the pools a project "
            "authorises billing against are named, never inferred from what turns up",
        )
    pools = value.get("authorised_pools")
    if not isinstance(pools, (list, tuple)):
        raise IntegrityError(
            "cost_policy.authorised_pools must be a list of billing-pool ids",
            found=type(pools).__name__,
        )
    for pool in pools:
        if not isinstance(pool, str):
            raise IntegrityError(
                "cost_policy.authorised_pools entries are billing-pool id strings",
                found=type(pool).__name__,
            )

    if "modes" not in value:
        raise IntegrityError(
            "cost_policy.modes is required: a policy states its disposition for each billing "
            "mode, and a mode it does not name is refused rather than presumed",
        )
    modes = value.get("modes")
    if not isinstance(modes, Mapping):
        raise IntegrityError(
            "cost_policy.modes must be a mapping of billing mode to allow or refuse",
            found=type(modes).__name__,
        )
    for mode, disposition in modes.items():
        if mode not in provider_manifest.BILLING_MODES:
            raise IntegrityError(
                "cost_policy.modes names a billing mode outside the declared vocabulary",
                found=repr(mode), known=", ".join(provider_manifest.BILLING_MODES),
            )
        if not isinstance(disposition, str) or disposition not in _MODE_DISPOSITIONS:
            raise IntegrityError(
                f"cost_policy.modes[{mode!r}] is 'allow' or 'refuse'",
                found=repr(disposition), known=", ".join(_MODE_DISPOSITIONS),
            )

    pool_modes = value.get("pool_modes", {})
    if not isinstance(pool_modes, Mapping):
        raise IntegrityError("cost_policy.pool_modes must be a mapping of pool id to billing mode")
    for pool_id, mode in pool_modes.items():
        if pool_id not in pools:
            raise IntegrityError("cost_policy.pool_modes ids must be in authorised_pools", found=repr(pool_id))
        if mode not in provider_manifest.BILLING_MODES:
            raise IntegrityError("cost_policy.pool_modes names a billing mode outside the declared vocabulary",
                                 found=repr(mode), known=", ".join(provider_manifest.BILLING_MODES))

    # An omitted mode is materialised as refused HERE, at parse, so the object
    # a gate holds carries the whole policy and not a silence somebody has to
    # interpret the same way twice.
    declared = _fail_closed_dispositions()
    declared.update({mode: disposition for mode, disposition in modes.items()})
    return CostPolicy(
        authorised_pools=tuple(pools),
        mode_dispositions=declared,
        pool_modes=dict(pool_modes),
    )


@dataclass(frozen=True)
class Dispatch:
    """One proposed dispatch, and what it would cost."""

    task_id: str
    pool_id: str
    #: **A precondition.** The rule that authority attaches to the task and not
    #: to the route was once asserted with no field on a task to hang it on, so
    #: the rehearsal that tested it could only pass on a hand-labelled fixture.
    authority_class: str = ""
    allowed_executor_class: str = ""
    allowed_fallback_routes: tuple[str, ...] = ()
    #: **The billing-route proof, supplied as a fact.** What
    #: `provider_manifest.fingerprint` established about the exact route this
    #: dispatch would take — provider, gateway, client, credential REFERENCE,
    #: pool, mode and the three negative facts — computed by whoever inspected
    #: the environment, never by this module. Under a supplied
    #: :class:`CostPolicy`, a `subscription` or `prepaid_existing` route must
    #: carry one before arithmetic (D32); a `local` route may omit it when its
    #: mode is established by a manifest or exact `pool_modes` declaration.
    #: Whenever it is supplied it is type-checked and must agree with the
    #: manifest, `pool_modes` and the stated pool on mode, provider and pool
    #: id; a stated pool it contradicts raises an `IntegrityError`, even
    #: without a policy. Ordinary capacity arithmetic otherwise keeps its
    #: earlier posture.
    route_fingerprint: object | None = None
    estimated_cost: float | str = UNKNOWN
    #: What it will cost to read and verify the result. Separate from the cost
    #: of producing it, because they are spent at different moments and only
    #: the second decides whether the first was worth anything.
    result_consumption_cost: float | str = UNKNOWN
    #: The executor this dispatch would actually go to, when it differs from
    #: the class it was declared for. Naming one is a reroute request.
    reroute_to: str | None = None

    def __post_init__(self) -> None:
        if not (self.task_id or "").strip():
            raise IntegrityError("a dispatch names its task")
        if self.authority_class not in AuthorityClass.ALL:
            raise PreconditionError(
                "a dispatch states its authority class before anything else is considered: "
                "authority attaches to the TASK, not to the route, and a rule with no field to "
                "hang it on can only be tested on a hand-labelled fixture",
                task_id=self.task_id, found=repr(self.authority_class),
                known=", ".join(AuthorityClass.ALL),
            )
        if not (self.allowed_executor_class or "").strip():
            raise PreconditionError(
                "a dispatch names the executor class it was classed for",
                task_id=self.task_id,
            )
        object.__setattr__(self, "estimated_cost", _quantity(self.estimated_cost, field="estimated_cost"))
        object.__setattr__(self, "result_consumption_cost",
                           _quantity(self.result_consumption_cost, field="result_consumption_cost"))


@dataclass(frozen=True)
class Decision:
    task_id: str
    verdict: str
    why: str
    pool_id: str = ""
    #: Everything that could not be established. Named, so a reader can see
    #: which parts of the arithmetic were done and which were skipped.
    unknowns: tuple[str, ...] = ()
    resets_at: str | None = None
    refusal_class: str | None = None

    def __post_init__(self) -> None:
        dispatching = self.verdict in (Verdict.DISPATCH, Verdict.DISPATCH_SERIALLY)
        if dispatching and self.refusal_class is not None:
            raise IntegrityError("a dispatching decision has no refusal class")
        if not dispatching and self.refusal_class not in RefusalClass.ALL:
            raise IntegrityError("a non-dispatching decision has a known refusal class",
                                 verdict=self.verdict, found=repr(self.refusal_class))

    @property
    def may_dispatch(self) -> bool:
        return self.verdict in (Verdict.DISPATCH, Verdict.DISPATCH_SERIALLY)

    @property
    def outcome(self) -> str:
        """The outcome this decision produces, before anything runs.

        A refusal is `NOT_DISPATCHED` and nothing else can make it one later; a
        permitted dispatch is `IN_FLIGHT` until whoever ran it records
        `DISPATCHED_AND_CONSUMED` or `DISPATCHED_AND_LOST`. Three of eight
        dispatches were the second, and a record that cannot tell *not
        dispatched* from *dispatched and lost* cannot learn from either.
        """
        return DispatchOutcome.IN_FLIGHT if self.may_dispatch else DispatchOutcome.NOT_DISPATCHED

    def render(self) -> str:
        lines = [f"dispatch {self.task_id} on pool {self.pool_id or UNKNOWN}: {self.verdict}",
                 f"  {self.why}", f"  outcome so far: {self.outcome}"]
        if self.unknowns:
            lines.append(f"  not established: {', '.join(self.unknowns)}")
        if self.verdict == Verdict.REFUSE_UNTIL_RESET:
            lines.append(f"  the window resets at: {self.resets_at or UNKNOWN}")
        if not self.may_dispatch:
            lines.append(f"  refusal class: {self.refusal_class}")
        return "\n".join(lines)


#: The sentence every cost-policy refusal carries. A refusal that names the
#: window, the reserve or a figure that "would remain" is a refusal the
#: arithmetic produced, and this precondition exists precisely so that a route
#: the policy denies never gets one of those: the two are distinguishable by
#: reading the decision, which is the only interface a coordinator has.
_NO_ARITHMETIC = (
    "NO ARITHMETIC WAS PERFORMED: this refusal was reached before the window, the reserve or "
    "the cost was compared, so no figure in it was computed and none came out favourable"
)


@dataclass(frozen=True)
class BillingMismatch:
    """One named disagreement between records that describe the same billing route.

    `declared_by` is the record that holds the authority the other is compared
    with: the bound manifest, the route's established fingerprint, or the cost
    policy's `pool_modes`.
    """

    field: str
    stated: object
    stated_by: str
    declared: object
    declared_by: str
    #: Set when the declaration being compared is a pool id's `pool_modes` entry.
    pool_id: str | None = None

    @property
    def reason(self) -> str:
        if self.stated_by == "cost policy":
            return (f"{self.field} mismatch: cost policy declares {self.stated!r} for pool "
                    f"{self.pool_id!r}, {self.declared_by} states {self.declared!r}")
        return (f"{self.field} mismatch: {self.stated_by} states {self.stated!r}, "
                f"{self.declared_by} states {self.declared!r}")

    @property
    def is_proof_for_another_route(self) -> bool:
        """A stated pool contradicted by the fingerprint established for the route."""
        return self.stated_by == "capacity pool" and self.declared_by == "route fingerprint"


_IDENTITY_FIELDS = ("billing_mode", "provider_id", "billing_pool_id")


def _identity_gap(stated_by: str, stated: tuple, declared_by: str,
                  declared: tuple) -> "BillingMismatch | None":
    """The first of mode, provider and pool id on which two records disagree.

    A mode or provider the first record leaves `UNKNOWN` states nothing and is
    not compared; a pool id is always stated.
    """
    for index, name in enumerate(_IDENTITY_FIELDS):
        if index < 2 and stated[index] == UNKNOWN:
            continue
        if stated[index] != declared[index]:
            return BillingMismatch(name, stated[index], stated_by, declared[index], declared_by)
    return None


def billing_mismatch(pool: "Pool | None" = None, *,
                     manifest: "provider_manifest.ProviderManifest | None" = None,
                     fingerprint: "provider_manifest.RouteFingerprint | None" = None,
                     pool_modes: Mapping[str, str] | None = None,
                     pool_id: str | None = None) -> "BillingMismatch | None":
    """The one comparison every authoritative billing record is held to.

    The bound manifest and the route's established fingerprint are both
    authorities for what the route bills as, who provides it and which pool it
    draws on; the capacity record's pool states those facts and the cost
    policy's `pool_modes` declares a mode per pool id. Wherever two of them are
    present and disagree on a stated field, the first disagreement is returned,
    in this order: the pool against the manifest, the manifest against the
    fingerprint, every mode against `pool_modes`, and last the pool against the
    fingerprint. `None` means they agree, which is not the same as the route
    being allowed.

    `UNKNOWN` mode or provider on the pool states nothing and is not compared.
    `pool` may be absent where the caller has no capacity record for the route;
    `pool_id` then names the pool id `pool_modes` is read by. The capacity gate,
    the eligibility report and the capacity record writer all call this
    function, so they cannot come to disagree about what a mismatch is.
    """
    stated = None if pool is None else (pool.billing_mode, pool.provider_id, pool.pool_id)
    manifest_facts = None if manifest is None else (
        manifest.billing.billing_mode, manifest.provider_id, manifest.billing.billing_pool_id)
    proof_facts = None if fingerprint is None else (
        fingerprint.billing_mode, fingerprint.provider_id, fingerprint.billing_pool_id)

    if stated is not None and manifest_facts is not None:
        gap = _identity_gap("capacity pool", stated, "manifest", manifest_facts)
        if gap is not None:
            return gap
    if manifest_facts is not None and proof_facts is not None:
        gap = _identity_gap("manifest", manifest_facts, "route fingerprint", proof_facts)
        if gap is not None:
            return gap
    if pool_modes:
        if pool is not None:
            key = pool.pool_id
        elif manifest_facts is not None:
            key = manifest_facts[2]
        elif proof_facts is not None:
            key = proof_facts[2]
        else:
            key = pool_id
        if key in pool_modes:
            for source, facts in (("capacity pool", stated), ("manifest", manifest_facts),
                                  ("route fingerprint", proof_facts)):
                if facts is None or facts[0] == UNKNOWN or facts[0] == pool_modes[key]:
                    continue
                return BillingMismatch("billing_mode", pool_modes[key], "cost policy",
                                       facts[0], source, pool_id=key)
    if stated is not None and proof_facts is not None:
        return _identity_gap("capacity pool", stated, "route fingerprint", proof_facts)
    return None


def _refused_mismatch(mismatch: BillingMismatch, common: dict) -> Decision:
    return Decision(**common, verdict=Verdict.REFUSE, refusal_class=RefusalClass.BILLING_POLICY, why=(
        f"{mismatch.reason}; the route is refused before arithmetic. {_NO_ARITHMETIC}"))


def _raise_proof_for_another_route(dispatch: Dispatch, pool: Pool,
                                    mismatch: "BillingMismatch | None") -> None:
    """A fingerprint established against another route than the pool states.

    A caller defect, raised loudly rather than read generously. It is raised
    after the policy's own refusals, where it always was, so an unauthorised or
    disallowed route is still refused as such. The message names the field.
    """
    if mismatch is None:
        return
    raise IntegrityError(
        "the route fingerprint was established against a different route than this dispatch "
        f"names ({mismatch.reason}); a proof about another route does not clear this one",
        task_id=dispatch.task_id, pool_id=pool.pool_id, field=mismatch.field,
    )


def _unverifiable_local(pool: Pool, mode: str, common: dict) -> Decision:
    return Decision(**common, verdict=Verdict.REFUSE, refusal_class=RefusalClass.BILLING_POLICY, why=(
        f"billing mode {mode!r} for pool {pool.pool_id!r} is unverifiable without a bound manifest "
        f"or an established fingerprint; declare exactly this mode in cost_policy.pool_modes or "
        f"bind the manifest. {_NO_ARITHMETIC}"))


def _cost_policy_refusal(dispatch: Dispatch, pool: Pool, policy: CostPolicy | None,
                         common: dict, manifest: "provider_manifest.ProviderManifest | None" = None
                         ) -> "Decision | None":
    """The pre-arithmetic billing precondition, or None when it passes.

    First consistency, then the cost policy, in the order D29/D32 state. The
    bound manifest and the route's established fingerprint are authorities, and
    a stated pool, a policy `pool_modes` entry or the other authority that
    disagrees with either is refused first (`billing_mismatch`), before the
    policy is asked anything; only a stated pool contradicted by the
    fingerprint is raised (`IntegrityError`) instead, after the policy's own
    refusals below. Then: an unestablished billing mode is hard deny
    before anything else is asked; a metered target is denied whatever the
    window holds; a mode the policy does not positively allow is denied before
    the pool is asked; an unauthorised pool is denied before the route's proof
    is asked; and a billed route without an established fingerprint — or one
    whose proof, run through the same `routability` the eligibility report
    uses, is anything but ROUTABLE — is denied before the arithmetic runs.
    `local` alone may omit the fingerprint, which is `routability`'s own rule
    for local, but without a bound manifest or a fingerprint a pool that states
    `local` is believed only where the policy's `pool_modes` declares exactly
    that mode for the pool id.

    The route's mode is the bound manifest's, else the pool's own statement;
    a pool whose mode is `UNKNOWN` is hard denied under a policy unless a
    manifest establishes the mode, whatever fingerprint it carries. With no
    policy the consistency check, the metered refusal and the `local` rule
    above apply; other routes reach capacity arithmetic as they always did.

    This function never reads `reserve` and never touches `pool.remaining`:
    that is not an implementation detail but the property itself, and the
    counting oracle in the suite proves it by watching `Reserve.total` stay at
    ZERO — `gate` reaches this precondition before the unknowns bookkeeping
    that used to sum the reserve on denied routes too, so a denial is produced
    even by a reserve whose total raises if touched.
    """
    fingerprint = dispatch.route_fingerprint
    if fingerprint is not None and not isinstance(
        fingerprint, provider_manifest.RouteFingerprint
    ):
        # A caller that supplies a proof-shaped object that is not a proof is a
        # caller defect, refused loudly rather than read generously — the same
        # rule the pool-id mismatch at the top of `gate` applies.
        raise IntegrityError(
            "the route fingerprint supplied for this dispatch is not a provider_manifest "
            "RouteFingerprint; a billing proof nobody can read is not a billing proof",
            task_id=dispatch.task_id, pool_id=pool.pool_id,
            found=type(fingerprint).__name__,
        )

    mismatch = billing_mismatch(
        pool, manifest=manifest, fingerprint=fingerprint,
        pool_modes=None if policy is None else policy.pool_modes)
    if mismatch is not None and not mismatch.is_proof_for_another_route:
        return _refused_mismatch(mismatch, common)

    mode = pool.billing_mode if manifest is None else manifest.billing.billing_mode
    established = manifest is not None or fingerprint is not None
    if policy is None:
        _raise_proof_for_another_route(dispatch, pool, mismatch)
        if mode == "metered_api" or (fingerprint is not None
                                     and fingerprint.billing_mode == "metered_api"):
            return Decision(**common, verdict=Verdict.REFUSE, refusal_class=RefusalClass.BILLING_POLICY, why=(
                f"pool {pool.pool_id} bills as 'metered_api', and a metered target is refused "
                f"whatever the window holds: no route may name a metered pool (D29/D32). "
                f"{_NO_ARITHMETIC}"))
        if mode in _FINGERPRINT_EXEMPT_MODES and not established:
            return _unverifiable_local(pool, mode, common)
        return None
    if mode == UNKNOWN:
        return Decision(**common, verdict=Verdict.REFUSE, refusal_class=RefusalClass.BILLING_POLICY, why=(
            f"the billing mode of pool {pool.pool_id} is not established, and an unestablished "
            f"billing mode is hard deny (D29). {_NO_ARITHMETIC}"))
    if mode == "metered_api":
        return Decision(**common, verdict=Verdict.REFUSE, refusal_class=RefusalClass.BILLING_POLICY, why=(
            f"pool {pool.pool_id} bills as 'metered_api', and a metered target is refused "
            f"whatever the window holds: no route may name a metered pool (D29/D32). "
            f"{_NO_ARITHMETIC}"))
    if not policy.allows_mode(mode):
        return Decision(**common, verdict=Verdict.REFUSE, refusal_class=RefusalClass.BILLING_POLICY, why=(
            f"the project's cost policy does not allow billing mode {mode!r}; a mode it does "
            f"not positively name 'allow' is refused, never presumed (D29). {_NO_ARITHMETIC}"))
    if not policy.authorises_pool(pool.pool_id):
        return Decision(**common, verdict=Verdict.REFUSE, refusal_class=RefusalClass.BILLING_POLICY, why=(
            f"pool {pool.pool_id!r} is not among the pools the project's cost policy authorises "
            f"({', '.join(policy.authorised_pools) or 'none'}); an unauthorised pool reaches no "
            f"arithmetic whatever window stands behind it. {_NO_ARITHMETIC}"))
    _raise_proof_for_another_route(dispatch, pool, mismatch)

    if fingerprint is None:
        if (manifest is None and mode in _FINGERPRINT_EXEMPT_MODES
                and policy.pool_modes.get(pool.pool_id) != mode):
            return _unverifiable_local(pool, mode, common)
        if mode in ("subscription", "prepaid_existing"):
            return Decision(**common, verdict=Verdict.REFUSE, refusal_class=RefusalClass.BILLING_POLICY, why=(
                f"the route this dispatch would take carries no established fingerprint, and a "
                f"{mode} route is routable only when every field of its fingerprint is positively "
                f"established — provider, gateway, client, credential reference, pool, mode and "
                f"the three negative facts (D29/D32). {_NO_ARITHMETIC}"))
        return None

    verdict = provider_manifest.routability(
        fingerprint, authorised_pools=policy.authorised_pools)
    if verdict.disposition != provider_manifest.ROUTABLE:
        return Decision(**common, verdict=Verdict.REFUSE, refusal_class=RefusalClass.BILLING_POLICY, why=(
            "billing safety refuses this exact route: "
            + "; ".join(verdict.reasons)
            + f". {_NO_ARITHMETIC}"))
    return None


def gate(dispatch: Dispatch, pool: Pool, reserve: Reserve, *, now: float | None = None,
         cost_policy: "CostPolicy | None" = None,
         manifest: "provider_manifest.ProviderManifest | None" = None) -> Decision:
    """Whether issuing this dispatch is safe, given what is known.

    Order is deliberate. The caller's clock is validated first, because a
    verdict aged at a moment nobody can compare is not a verdict. Authority
    next, because no amount of capacity makes rerouting a decision acceptable.
    Then the billing route, because no window, however deep, authorises a pool
    the project has not authorised (D32 invariant 6, before any arithmetic):
    first that the records describing the route agree with one another, then
    — when a cost policy is supplied — what the policy allows. Both precede ANY
    capacity analysis: on a route they deny the reserve is never summed, the
    reading is never aged and no unknown is named, which is what makes "NO
    ARITHMETIC WAS PERFORMED" a report of fact rather than a hope — the
    refusal can be produced by a reserve whose total refuses to be computed at
    all. Then the arithmetic where it can be done, then the conservative
    posture where it cannot. Nothing here queues, retries or chooses what to
    run next.

    `now` is the moment freshness is judged at, supplied by the caller so a
    rehearsal can reproduce a verdict; absent, it is the clock. Supplied, it
    must be a finite number and never a bool, and anything else is a named
    refusal rather than an interpreter error. `cost_policy` is the project's
    declared cost policy, if it declared one. `manifest` is the provider
    manifest bound to this route, if the caller has one: with the dispatch's
    fingerprint it is an authority for the route's mode, provider and pool id,
    and a pool, a `pool_modes` entry or the other record that disagrees with
    either is refused before arithmetic (`billing_mismatch`); a pool the
    fingerprint contradicts is raised as an `IntegrityError` rather than
    refused, as it always was. Without a policy, capacity keeps its earlier
    arithmetic posture, but those disagreements are still refused or raised,
    any route with a record stating `metered_api` is refused, and a pool that
    states `local` with neither a manifest nor a fingerprint is refused too:
    only a policy's `pool_modes`
    can say it is local.
    """
    now = _caller_clock(now)
    if dispatch.pool_id != pool.pool_id:
        raise IntegrityError(
            "this dispatch was measured against a different pool than the one it names",
            task_id=dispatch.task_id, dispatch_pool=dispatch.pool_id, measured=pool.pool_id,
        )

    # A refusal reached before any capacity analysis names NO unknowns and
    # quotes no figures, because naming them is part of the analysis these
    # preconditions exist to precede.
    common = dict(task_id=dispatch.task_id, pool_id=pool.pool_id,
                  unknowns=(), resets_at=pool.resets_at)
    # --- authority, before anything about capacity ---------------------------
    if dispatch.reroute_to and dispatch.reroute_to != dispatch.allowed_executor_class:
        if dispatch.authority_class == AuthorityClass.CARRIES_AUTHORITY:
            return Decision(**common, verdict=Verdict.REFUSE, refusal_class=RefusalClass.AUTHORITY, why=(
                f"this task carries a semantic or product decision, so it goes to "
                f"{dispatch.allowed_executor_class!r} and nowhere else. Authority attaches to the "
                f"TASK, not to the route, and resource pressure does not move it"))
        if dispatch.reroute_to not in dispatch.allowed_fallback_routes:
            return Decision(**common, verdict=Verdict.REFUSE, refusal_class=RefusalClass.AUTHORITY, why=(
                f"{dispatch.reroute_to!r} is not among the fallback routes this task declared "
                f"({', '.join(dispatch.allowed_fallback_routes) or 'none'}); a reroute to an "
                "undeclared executor is a routing decision nobody recorded"))

    # --- the billing route, before any arithmetic (D32 invariant 6) -----------
    if manifest is not None and not isinstance(manifest, provider_manifest.ProviderManifest):
        raise IntegrityError(
            "the manifest supplied to this gate is not a provider_manifest.ProviderManifest; "
            "a manifest-shaped object nobody can read is not a billing authority",
            found=type(manifest).__name__,
        )
    refused = _cost_policy_refusal(dispatch, pool, cost_policy, common, manifest)
    if refused is not None:
        return refused

    # --- how old the reading is, surfaced rather than judged ------------------
    #
    # HOW OLD THE READING IS, surfaced as an unknown rather than aged against a
    # built-in ceiling. The class docstring says the moment matters as much as
    # the figure and `gate` never looked at it: a reading from 2020 produced a
    # confident DISPATCH with no unknowns. What "too old" means depends on the
    # window and the provider — EXCEPT where the reading itself carries the
    # answer: a pool with an observation is judged by that source's own horizon
    # (D33), and the sentence it gets names the horizon rather than this
    # module's reporting ceiling. One sentence for one fact, so where the
    # observation speaks, the age line is not also added.
    unknowns = []
    if pool.observation is not None:
        moment = (datetime.now(timezone.utc).timestamp() if now is None else now)
        verdict = pool.freshness(moment)
        # NOT ONLY STALE. The owning reader has four verdicts and the other
        # three — UNKNOWN, UNAVAILABLE, and a reading dated in the future as
        # UNKNOWN's cause — establish nothing about this moment, so none of
        # them may buy a clean DISPATCH with no unknowns named. Each is
        # disclosed in that source's own words and conservatism does the rest;
        # nothing here is refused outright.
        if verdict != "FRESH":
            unknowns.append(
                f"the pool's own observation is {verdict} at its source's horizon "
                f"({pool.freshness_reason(moment)})")
    else:
        age = _age_seconds(pool.observed_at, now=now)
        if age is not None and age > _STALE_READING_SECONDS:
            unknowns.append(f"whether a reading {age / 3600:.0f}h old still describes this window")
        elif age is not None and age < 0:
            # The owning reader's own rule for a future moment, given to a
            # legacy declaration too: a reading dated after `now` is not
            # evidence about `now`. Disclosed, not denied — a legacy pool keeps
            # the posture it has always had.
            unknowns.append(
                f"whether a reading {-age:.0f}s in the future describes this window; a "
                "reading from the future is not evidence about now")
    if not pool.known:
        unknowns.append(f"how much of pool {pool.pool_id} remains")
    if pool.kind == PoolKind.UNKNOWN:
        unknowns.append("whether this pool is shared with the coordinator")
    if not reserve.declared:
        unknowns.append("the reserve this project holds back")
    if dispatch.estimated_cost == UNKNOWN:
        unknowns.append("what this dispatch would cost")
    if dispatch.result_consumption_cost == UNKNOWN:
        unknowns.append("what reading the result would cost")
    common = dict(task_id=dispatch.task_id, pool_id=pool.pool_id,
                  unknowns=tuple(unknowns), resets_at=pool.resets_at)

    # --- the arithmetic, where it can be done --------------------------------
    if pool.known and reserve.declared and dispatch.estimated_cost != UNKNOWN:
        after_production = pool.remaining - dispatch.estimated_cost
        if after_production < 0:
            return Decision(**common, verdict=Verdict.REFUSE_UNTIL_RESET, refusal_class=RefusalClass.PROVIDER_EXHAUSTED, why=(
                f"the pool holds {pool.remaining:g} {pool.unit} and this dispatch is estimated at "
                f"{dispatch.estimated_cost:g}; issuing it is how three of eight workers came back "
                "with nothing"))
        if after_production < reserve.total:
            return Decision(**common, verdict=Verdict.REFUSE, refusal_class=RefusalClass.DECLARED_RESERVE, why=(
                f"{after_production:g} {pool.unit} would remain against a declared reserve of "
                f"{reserve.total:g}. Continuation safety outranks utilisation: a window spent to "
                "the floor leaves nothing to repair, audit or read a result with"))

        if dispatch.result_consumption_cost != UNKNOWN:
            after_consumption = after_production - dispatch.result_consumption_cost
            if after_consumption < reserve.coordinator:
                return Decision(**common, verdict=Verdict.REFUSE, refusal_class=RefusalClass.RESULT_UNAFFORDABLE, why=(
                    "the result could not be read and verified before this pool is exhausted, so "
                    "this dispatch scores negative return however cheap it is to produce: work "
                    "nobody can consume is work nobody did"))

        if pool.kind == PoolKind.SHARED_WITH_COORDINATOR and pool.active_workers >= 1:
            return Decision(**common, verdict=Verdict.DISPATCH_SERIALLY, why=(
                f"{pool.active_workers} dispatch(es) already draw on the coordinator's own window; "
                "eight in two waves on one shared window returned two results and lost eighty-one "
                "records"))
        if unknowns:
            # THE RESERVE EXISTS FOR THE RESULT, so an unknown cost of reading
            # it is not a detail the arithmetic may step over. The gate computed
            # production against the reserve, found room, and answered DISPATCH
            # while carrying `what reading the result would cost` as unknown —
            # a confident answer about work whose result may be unaffordable to
            # consume. Found by an independent reader, and it is the failure
            # this whole module was built from: eight dispatches on one window
            # returned two results and lost eighty-one records.
            return Decision(**common, verdict=Verdict.DISPATCH_SERIALLY, why=(
                f"{after_production:g} {pool.unit} would remain against a reserve of "
                f"{reserve.total:g} — but {len(unknowns)} thing(s) are not established, so this "
                f"proceeds one at a time. Arithmetic that skipped an unknown is not arithmetic "
                f"that cleared it"))
        return Decision(**common, verdict=Verdict.DISPATCH, why=(
            f"{after_production:g} {pool.unit} would remain, above the declared reserve of "
            f"{reserve.total:g}"))

    # --- conservative, because something is not known ------------------------
    if pool.active_workers >= 1:
        return Decision(**common, verdict=Verdict.REFUSE, refusal_class=RefusalClass.ADMISSION, why=(
            f"{len(unknowns)} thing(s) about this pool are not established and {pool.active_workers} "
            "dispatch(es) are already running on it. Fanning out on a window nobody can measure is "
            "the exact shape of the measured loss"))
    nothing_measured = (pool.remaining == UNKNOWN and reserve.total == UNKNOWN
                        and dispatch.estimated_cost == UNKNOWN)
    return Decision(**common, verdict=Verdict.DISPATCH_SERIALLY, why=(
        (
            "NO ARITHMETIC WAS PERFORMED. Neither the window, nor the reserve, nor the cost is "
            "established, so nothing here was computed and nothing came out favourable — this is "
            "the most conservative posture that still permits work, and it is a posture rather "
            "than a result. "
            if nothing_measured else
            f"{len(unknowns)} thing(s) are not established, so the arithmetic below is partial. "
        )
        + "One at a time and no fan-out. Unknown is not zero and it is not a refusal either: a "
          "gate that deadlocked whenever telemetry was absent is a gate a coordinator routes "
          "around"))


def wait_or_spend(dispatch: Dispatch, pool: Pool) -> Decision:
    """The branch this module deliberately does not take.

    Whether to wait for a window to reset or to spend scarce capacity now is
    `policy/hitl-matrix.md` row 15 — budget expansion, or wait-versus-spend
    beyond policy — and it is a human decision. Provided as a named refusal so
    a caller reaching for it finds the row rather than an answer.
    """
    return Decision(
        task_id=dispatch.task_id, pool_id=pool.pool_id, verdict=Verdict.ESCALATE_ROW_15,
        refusal_class=RefusalClass.ESCALATION,
        resets_at=pool.resets_at,
        why=("waiting for a reset against spending scarce capacity now is row 15 and is not "
             "automated here; state the options, what each costs, and a recommendation"),
    )


def _cli(argv: list[str]) -> int:
    """Gate one proposed dispatch against one pool.

    Usage: ``capacity.py TASK --pool ID --authority CLASS --executor CLASS
                         [--remaining N | --remaining UNKNOWN] [--unit U]
                         [--kind K] [--window W] [--active N] [--resets-at WHEN]
                         [--cost N] [--consumption-cost N]
                         [--reserve-coordinator N] [--reserve-consumption N]
                         [--reserve-repair N] [--reroute-to CLASS]
                         [--fallback CLASS ...]``

    Exit status: ``0`` may dispatch, ``1`` refused, ``2`` a human decision.
    """
    import argparse

    def _maybe(value):
        return UNKNOWN if value is None or value == UNKNOWN else float(value)

    parser = argparse.ArgumentParser(
        prog="capacity.py", description="Refuse a dispatch a window cannot safely carry.")
    parser.add_argument("task")
    parser.add_argument("--pool", required=True)
    parser.add_argument("--authority", required=True, choices=list(AuthorityClass.ALL))
    parser.add_argument("--executor", required=True)
    parser.add_argument("--remaining", default=None)
    parser.add_argument("--unit", default="units")
    parser.add_argument("--kind", default=PoolKind.UNKNOWN, choices=list(PoolKind.ALL))
    parser.add_argument("--window", default=WindowKind.UNKNOWN, choices=list(WindowKind.ALL))
    parser.add_argument("--active", type=int, default=0)
    parser.add_argument("--resets-at", default=None)
    parser.add_argument("--observed-at", default=None)
    parser.add_argument("--cost", default=None)
    parser.add_argument("--consumption-cost", default=None)
    parser.add_argument("--reserve-coordinator", default=None)
    parser.add_argument("--reserve-consumption", default=None)
    parser.add_argument("--reserve-repair", default=None)
    parser.add_argument("--reroute-to", default=None)
    parser.add_argument("--fallback", action="append", default=[])
    args = parser.parse_args(argv)

    try:
        pool = Pool(pool_id=args.pool, kind=args.kind, window=args.window,
                    remaining=_maybe(args.remaining), unit=args.unit,
                    resets_at=args.resets_at, observed_at=args.observed_at,
                    active_workers=args.active)
    except IntegrityError as exc:
        # Reported, not raised through the command line. A reading the module
        # will not accept is an answer this command has to give, and a traceback
        # is not one.
        print(exc.render() if hasattr(exc, "render") else str(exc))
        return 2
    reserve = Reserve(coordinator=_maybe(args.reserve_coordinator),
                      result_consumption=_maybe(args.reserve_consumption),
                      repair_and_audit=_maybe(args.reserve_repair))
    dispatch = Dispatch(
        task_id=args.task, pool_id=args.pool, authority_class=args.authority,
        allowed_executor_class=args.executor, allowed_fallback_routes=tuple(args.fallback),
        estimated_cost=_maybe(args.cost), result_consumption_cost=_maybe(args.consumption_cost),
        reroute_to=args.reroute_to,
    )
    decision = gate(dispatch, pool, reserve)
    print(decision.render())
    if decision.verdict == Verdict.ESCALATE_ROW_15:
        return 2
    return 0 if decision.may_dispatch else 1


if __name__ == "__main__":
    import sys

    # Run the module, not a second copy of it. A file executed as a script is
    # `__main__`, and a sibling that imports it BY NAME gets a separate module
    # object with separate class objects — so an `isinstance` check across that
    # boundary is False for an object that is exactly that class. Imported
    # statically, by name, because a dynamic import would route around the
    # toolbelt's import-closure check.
    from errors import run_cli
    from capacity import _cli as _entry

    raise SystemExit(run_cli(_entry, sys.argv[1:]))
