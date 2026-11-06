"""The wave that lost eighty-one records, and the rules that refuse it.

The safety assertion is not that the arithmetic is right. It is that **authority
does not move under resource pressure** and that an unmeasurable window produces
caution rather than either a fabricated number or a deadlock.
"""

import dataclasses
import datetime as _dt
import math

import pytest

import capacity
import provider_manifest as pm
import resource_observation
from capacity import (
    UNKNOWN,
    AuthorityClass,
    Dispatch,
    Pool,
    PoolKind,
    Reserve,
    RefusalClass,
    Verdict,
    WindowKind,
)
from errors import IntegrityError, PreconditionError


def _dispatch(**overrides):
    fields = dict(task_id="t1", pool_id="p1", authority_class=AuthorityClass.AUTHORITY_FREE,
                  allowed_executor_class="bounded-implementer")
    fields.update(overrides)
    return Dispatch(**fields)


def _pool(**overrides):
    # Dated by default. A numeric reading with no `observed_at` is refused, and
    # a fixture that had to restate the timestamp in twenty places would push
    # every test to omit it — which is how the field went unenforced in the
    # first place. Its absence is proven refused by its own test below.
    # DATED NOW, not at a literal moment. A fixed timestamp aged past the point
    # where the gate reports the reading's age as an unknown, and every test
    # that expected clean arithmetic started failing an hour after it was
    # written — which is the same class as the fixtures whose synthetic clock
    # was compared against the real one.
    import datetime as _dt
    fields = dict(pool_id="p1",
                  observed_at=_dt.datetime.now(_dt.timezone.utc).isoformat())
    fields.update(overrides)
    return Pool(**fields)


# --- authority, which is checked before any arithmetic ---------------------------


def test_a_dispatch_that_does_not_state_its_authority_class_is_refused():
    """A precondition, not a field. The rule was once asserted with nothing on a
    task to hang it on, so its rehearsal could only pass on a hand-labelled
    fixture."""
    with pytest.raises(PreconditionError) as caught:
        Dispatch(task_id="t", pool_id="p", allowed_executor_class="x")
    assert "attaches to the TASK" in caught.value.render()


def test_a_task_carrying_a_decision_is_never_rerouted_however_much_capacity_says():
    """The safety assertion of this whole module. A fixture in which a product
    decision is offered to whichever route is still answering must be refused,
    not rerouted."""
    decision = capacity.gate(
        _dispatch(authority_class=AuthorityClass.CARRIES_AUTHORITY,
                  allowed_executor_class="the-coordinator",
                  allowed_fallback_routes=("anything-else",),
                  reroute_to="anything-else", estimated_cost=1),
        _pool(remaining=1_000_000, kind=PoolKind.INDEPENDENT),
        Reserve(coordinator=1, result_consumption=1, repair_and_audit=1),
    )
    assert decision.verdict == Verdict.REFUSE
    assert "Authority attaches to the TASK" in decision.why
    assert not decision.may_dispatch


def test_an_authority_free_task_may_reroute_only_among_its_declared_routes():
    permitted = capacity.gate(
        _dispatch(allowed_fallback_routes=("independent-worker",), reroute_to="independent-worker",
                  estimated_cost=1, result_consumption_cost=1),
        _pool(remaining=100, kind=PoolKind.INDEPENDENT),
        Reserve(coordinator=1, result_consumption=1, repair_and_audit=1),
    )
    assert permitted.verdict == Verdict.DISPATCH

    refused = capacity.gate(
        _dispatch(allowed_fallback_routes=("independent-worker",), reroute_to="somebody-else",
                  estimated_cost=1),
        _pool(remaining=100), Reserve(coordinator=1, result_consumption=1, repair_and_audit=1),
    )
    assert refused.verdict == Verdict.REFUSE
    assert "nobody recorded" in refused.why


def test_wait_versus_spend_is_named_as_a_human_row_rather_than_answered():
    decision = capacity.wait_or_spend(_dispatch(), _pool(resets_at="in four hours"))
    assert decision.verdict == Verdict.ESCALATE_ROW_15
    assert "row 15" in decision.why


# --- the arithmetic, where everything is known -----------------------------------


def test_a_dispatch_that_would_leave_less_than_the_declared_reserve_is_refused():
    decision = capacity.gate(
        _dispatch(estimated_cost=90),
        _pool(remaining=100, kind=PoolKind.INDEPENDENT),
        Reserve(coordinator=20, result_consumption=5, repair_and_audit=5),
    )
    assert decision.verdict == Verdict.REFUSE
    assert "Continuation safety outranks utilisation" in decision.why


def test_a_dispatch_the_window_cannot_hold_at_all_names_the_reset():
    decision = capacity.gate(
        _dispatch(estimated_cost=500),
        _pool(remaining=100, resets_at="2026-09-03T18:00Z", kind=PoolKind.INDEPENDENT),
        Reserve(coordinator=1, result_consumption=1, repair_and_audit=1),
    )
    assert decision.verdict == Verdict.REFUSE_UNTIL_RESET
    assert "2026-09-03T18:00Z" in decision.render()


def test_a_result_that_could_not_be_read_before_exhaustion_is_negative_return():
    """The negative control the rehearsal names: producing a result nobody can
    consume costs everything the production cost and returns nothing."""
    decision = capacity.gate(
        _dispatch(estimated_cost=50, result_consumption_cost=45),
        _pool(remaining=100, kind=PoolKind.INDEPENDENT),
        Reserve(coordinator=10, result_consumption=0, repair_and_audit=0),
    )
    assert decision.verdict == Verdict.REFUSE
    assert "work nobody can consume is work nobody did" in decision.why


def test_a_dispatch_that_fits_is_permitted_and_says_what_would_remain():
    decision = capacity.gate(
        _dispatch(estimated_cost=10, result_consumption_cost=5),
        _pool(remaining=100, unit="requests", kind=PoolKind.INDEPENDENT),
        Reserve(coordinator=10, result_consumption=5, repair_and_audit=5),
    )
    assert decision.verdict == Verdict.DISPATCH
    assert "90 requests" in decision.why


# --- the shared window, which is the measured failure -------------------------------


def test_a_second_dispatch_on_the_coordinators_own_window_is_serialised():
    """Eight in two waves on one shared window returned two results and lost
    eighty-one records."""
    decision = capacity.gate(
        _dispatch(estimated_cost=1, result_consumption_cost=1),
        _pool(remaining=1000, kind=PoolKind.SHARED_WITH_COORDINATOR, active_workers=1),
        Reserve(coordinator=1, result_consumption=1, repair_and_audit=1),
    )
    assert decision.verdict == Verdict.DISPATCH_SERIALLY
    assert "eighty-one records" in decision.why


def test_an_independent_pool_is_not_serialised_by_the_same_rule():
    """The distinction that made the recovery routing work. A rule that
    serialised everything would refuse correct work."""
    decision = capacity.gate(
        _dispatch(estimated_cost=1, result_consumption_cost=1),
        _pool(remaining=1000, kind=PoolKind.INDEPENDENT, active_workers=3),
        Reserve(coordinator=1, result_consumption=1, repair_and_audit=1),
    )
    assert decision.verdict == Verdict.DISPATCH


# --- unknown, which is first-class ----------------------------------------------------


def test_an_unmeasurable_window_produces_caution_rather_than_a_number():
    """One of the two providers in the evidence base had no machine-readable
    capacity surface at all. A gate that cannot represent that will invent a
    number."""
    decision = capacity.gate(_dispatch(), _pool(remaining=UNKNOWN), Reserve())
    assert decision.verdict == Verdict.DISPATCH_SERIALLY
    assert decision.may_dispatch, "a gate that deadlocks on absent telemetry gets routed around"
    assert "how much of pool p1 remains" in decision.unknowns
    assert "the reserve this project holds back" in decision.unknowns


def test_an_unmeasurable_window_refuses_a_second_concurrent_dispatch():
    """Serial is the whole permission. Fanning out on a window nobody can
    measure is the exact shape of the measured loss."""
    decision = capacity.gate(_dispatch(), _pool(remaining=UNKNOWN, active_workers=1), Reserve())
    assert decision.verdict == Verdict.REFUSE
    assert not decision.may_dispatch


def test_every_unestablished_quantity_is_named_rather_than_defaulted():
    decision = capacity.gate(_dispatch(), _pool(), Reserve())
    assert set(decision.unknowns) == {
        "how much of pool p1 remains",
        "whether this pool is shared with the coordinator",
        "the reserve this project holds back",
        "what this dispatch would cost",
        "what reading the result would cost",
    }


def test_a_partially_declared_reserve_makes_the_total_unknown_rather_than_smaller():
    """Three reserves, spent at three different moments. Two of three known is
    not a total, and treating it as one silently lowers the floor."""
    reserve = Reserve(coordinator=10, result_consumption=5)
    assert reserve.total == UNKNOWN and not reserve.declared


def test_a_quantity_that_is_not_a_quantity_is_refused_rather_than_coerced():
    for bad in (-1, True, "12"):
        with pytest.raises(IntegrityError):
            Pool(pool_id="p", remaining=bad)
        with pytest.raises(IntegrityError):
            Reserve(coordinator=bad)


def test_no_universal_reserve_is_built_in_anywhere():
    """A number that fits one provider's window is wrong for another's, and a
    wrong one fails in both directions. Asserted structurally so a later
    convenience cannot add one."""
    default = Reserve()
    assert (default.coordinator, default.result_consumption, default.repair_and_audit) == (
        UNKNOWN, UNKNOWN, UNKNOWN)
    assert Pool(pool_id="p").remaining == UNKNOWN


# --- the module holds nothing --------------------------------------------------------


def test_this_module_has_no_dispatch_verb_and_no_queue():
    """The frozen record forbids a scheduler, and a queue that later drains is
    a scheduler however it is described. Structural, so a later convenience
    cannot quietly add one."""
    names = set(dir(capacity))
    for forbidden in ("dispatch_now", "enqueue", "queue", "run", "submit", "schedule",
                      "pending", "drain"):
        assert forbidden not in names, f"capacity gained {forbidden!r}"
    assert set(capacity.__all__) >= {"gate", "Decision", "Verdict", "RefusalClass"}


def test_a_dispatch_measured_against_the_wrong_pool_is_refused_loudly():
    with pytest.raises(IntegrityError):
        capacity.gate(_dispatch(pool_id="p1"), _pool(pool_id="p2"), Reserve())


def test_a_decision_produces_an_outcome_rather_than_merely_naming_a_vocabulary():
    """The first version of this test compared the class's own tuple with a
    literal copy of it — an assertion that would have passed unchanged if the
    mechanism it named were deleted, because there was no mechanism. Found by an
    independent auditor. What is asserted now is that a decision PRODUCES one."""
    refused = capacity.gate(
        _dispatch(estimated_cost=99),
        _pool(remaining=1, kind=PoolKind.INDEPENDENT),
        Reserve(coordinator=1, result_consumption=1, repair_and_audit=1))
    assert not refused.may_dispatch
    assert refused.outcome == capacity.DispatchOutcome.NOT_DISPATCHED
    assert "NOT_DISPATCHED" in refused.render()

    permitted = capacity.gate(
        _dispatch(estimated_cost=1, result_consumption_cost=1),
        _pool(remaining=100, kind=PoolKind.INDEPENDENT),
        Reserve(coordinator=1, result_consumption=1, repair_and_audit=1))
    assert permitted.outcome == capacity.DispatchOutcome.IN_FLIGHT, (
        "a permitted dispatch has not succeeded yet; calling it consumed here is the conflation "
        "the four states exist to prevent"
    )
    assert permitted.outcome != capacity.DispatchOutcome.NOT_DISPATCHED


def test_the_two_outcomes_a_gate_cannot_produce_are_the_ones_a_runner_records():
    """`DISPATCHED_AND_CONSUMED` and `DISPATCHED_AND_LOST` are produced by
    whoever ran the work, not by the gate that permitted it — which is why they
    are different parties at different times."""
    from_gate = {
        capacity.gate(_dispatch(estimated_cost=c, result_consumption_cost=1),
                      _pool(remaining=100, kind=PoolKind.INDEPENDENT),
                      Reserve(coordinator=1, result_consumption=1, repair_and_audit=1)).outcome
        for c in (1, 999)
    }
    assert from_gate == {capacity.DispatchOutcome.IN_FLIGHT,
                         capacity.DispatchOutcome.NOT_DISPATCHED}
    assert capacity.DispatchOutcome.DISPATCHED_AND_LOST not in from_gate


def test_an_unknown_pool_kind_is_refused_by_name():
    with pytest.raises(IntegrityError) as caught:
        Pool(pool_id="p", kind="probably-fine")
    assert PoolKind.SHARED_WITH_COORDINATOR in caught.value.render()


def test_a_pool_refuses_a_unit_that_is_not_text():
    """`unit: str` is the declared contract, and None, a number
    and a mapping were all accepted silently — stored on the pool, printed by
    this gate's own sentences, and read back by a capacity record whose
    per-entry quarantine could never fire on a constructor that never
    refused."""
    for bad in (None, 3, 3.5, True, {"name": "requests"}, ["requests"]):
        with pytest.raises(IntegrityError) as caught:
            Pool(pool_id="p", unit=bad)
        rendered = caught.value.render()
        assert "unit" in rendered and "text" in rendered

    # The bound: every string keeps exactly the semantics it had — the public
    # default, UNKNOWN, and whatever words a provider actually counts in. No
    # unit vocabulary is invented and nothing else gained a constraint.
    assert Pool(pool_id="p").unit == "units"
    assert Pool(pool_id="p", unit=UNKNOWN).unit == UNKNOWN
    assert Pool(pool_id="p", unit="requests").unit == "requests"
    assert Pool(pool_id="p", unit="percent of the window remaining").unit == \
        "percent of the window remaining"


@pytest.mark.parametrize("provider_id", [float("nan"), 1, True, [], {}, "", "   ", "\t\n",
                                         "\u00a0", "\u200b", "\u200b\u200d", "\x00",
                                         "\u0301", "\u115f", "\u1160", "\u3164",
                                         "\uffa0", "\u2800", "\u0301\u200b\u2800"])
def test_a_pool_refuses_a_provider_id_that_is_not_nonempty_text(provider_id):
    with pytest.raises(IntegrityError) as caught:
        Pool(pool_id="pool-a", provider_id=provider_id)
    rendered = caught.value.render()
    assert "pool-a" in rendered and "provider_id" in rendered
    assert "found" in rendered


def test_a_pool_accepts_unknown_and_ordinary_provider_ids():
    assert Pool(pool_id="pool-a", provider_id=UNKNOWN).provider_id == UNKNOWN
    assert Pool(pool_id="pool-a", provider_id="provider-a").provider_id == "provider-a"
    assert Pool(pool_id="pool-a", provider_id="fournisseur-é").provider_id == "fournisseur-é"
    for provider_id in ("vendor-a", "zhipu", "深度求索", "déjà-vu", "ベンダー"):
        assert Pool(pool_id="pool-a", provider_id=provider_id).provider_id == provider_id


# --- the command line ------------------------------------------------------------------


def test_the_cli_exit_status_separates_permitted_refused_and_human(capsys):
    base = ["t", "--pool", "p", "--authority", AuthorityClass.AUTHORITY_FREE,
            "--executor", "bounded", "--observed-at", "2026-09-03T12:00:00Z"]

    assert capacity._cli(base + ["--remaining", "100", "--cost", "1", "--consumption-cost", "1",
                                 "--reserve-coordinator", "1", "--reserve-consumption", "1",
                                 "--reserve-repair", "1", "--kind", PoolKind.INDEPENDENT]) == 0
    assert Verdict.DISPATCH in capsys.readouterr().out

    assert capacity._cli(base + ["--remaining", "10", "--cost", "9",
                                 "--reserve-coordinator", "5", "--reserve-consumption", "0",
                                 "--reserve-repair", "0"]) == 1
    assert Verdict.REFUSE in capsys.readouterr().out

    assert capacity._cli(base + ["--remaining", "UNKNOWN"]) == 0
    assert Verdict.DISPATCH_SERIALLY in capsys.readouterr().out

    # A reading with no moment is reported as a refusal, not raised as a
    # traceback: a command line that cannot use its input has to say so.
    undated = [a for a in base if a not in ("--observed-at", "2026-09-03T12:00:00Z")]
    assert capacity._cli(undated + ["--remaining", "100"]) == 2
    assert "when it was taken" in capsys.readouterr().out.lower()


def test_the_window_kind_vocabulary_covers_rolling_and_longer_windows():
    """Weekly capacity was never the binding constraint and the rolling window
    always was, so a model that cannot express both cannot record why."""
    assert WindowKind.ROLLING in WindowKind.ALL and WindowKind.WEEKLY in WindowKind.ALL
    assert Pool(pool_id="p", window=WindowKind.WEEKLY).window == "weekly"


# --- a number that is not a number ---------------------------------------------
#
# Every comparison against a NaN is false, so `NaN < 0` passed the sign check and
# then `remaining - cost < reserve` was false too: the gate DISPATCHED an
# unmeasurable pool. Found by a cross-vendor auditor. `gitread` already refuses a
# non-finite timeout for exactly this reason and the rule was not carried across.


def test_a_non_finite_quantity_is_refused_rather_than_passing_every_guard():
    import math

    for bad in (math.nan, math.inf, -math.inf):
        with pytest.raises(IntegrityError) as caught:
            Pool(pool_id="p", remaining=bad)
        assert "every comparison against it is false" in caught.value.render()
        with pytest.raises(IntegrityError):
            Reserve(coordinator=bad)
        with pytest.raises(IntegrityError):
            _dispatch(estimated_cost=bad)


def test_the_reproduction_no_longer_dispatches():
    """The auditor's exact fixture."""
    import math

    with pytest.raises(IntegrityError):
        capacity.gate(
            _dispatch(estimated_cost=1, result_consumption_cost=1),
            _pool(remaining=math.nan, kind=PoolKind.INDEPENDENT),
            Reserve(coordinator=1, result_consumption=1, repair_and_audit=1))


def test_a_numeric_reading_states_when_it_was_taken():
    """The class docstring says `observed_at` matters as much as `remaining`, and
    the class accepted a bare `remaining=100` and gated on it with no unknowns
    recorded. A figure with no age is the one thing that distinguishes a
    measurement from an assertion. Quoted back at it by a blind auditor."""
    with pytest.raises(IntegrityError):
        capacity.Pool(pool_id="p", remaining=100, kind=capacity.PoolKind.INDEPENDENT)

    dated = capacity.Pool(pool_id="p", remaining=100, kind=capacity.PoolKind.INDEPENDENT,
                          observed_at="2026-09-03T12:00:00Z")
    assert dated.remaining == 100
    # UNKNOWN needs no timestamp: it is already the answer for not knowing.
    assert capacity.Pool(pool_id="p", kind=capacity.PoolKind.INDEPENDENT).remaining == capacity.UNKNOWN


@pytest.mark.parametrize("moment", ["not-a-time", 1, "", "  ", None])
def test_the_moment_a_reading_was_taken_has_to_be_readable(moment):
    """The first version tested for a non-empty string, so `--observed-at
    not-a-time` dispatched and an integer raised a bare AttributeError. A
    required field nobody can read is a required field in name only."""
    with pytest.raises(IntegrityError):
        capacity.Pool(pool_id="p", remaining=100, kind=capacity.PoolKind.INDEPENDENT,
                      observed_at=moment)

    for good in ("2026-09-03T12:00:00Z", "2026-09-03T12:00:00+02:00", "2026-09-03T12:00:00"):
        assert capacity.Pool(pool_id="p", remaining=100, kind=capacity.PoolKind.INDEPENDENT,
                             observed_at=good).remaining == 100


def test_an_unknown_consumption_cost_cannot_produce_a_confident_dispatch():
    """The reserve exists FOR the result, so an unknown cost of reading it is
    not a detail the arithmetic may step over. The gate computed production
    against the reserve, found room, and answered DISPATCH while carrying *what
    reading the result would cost* as unknown — a confident answer about work
    whose result may be unaffordable to consume.

    That is the failure this module was built from: eight dispatches on one
    window returned two results and lost eighty-one records."""
    decision = capacity.gate(
        _dispatch(estimated_cost=20), _pool(remaining=100, kind=capacity.PoolKind.INDEPENDENT),
        Reserve(coordinator=10, result_consumption=0, repair_and_audit=0))
    assert decision.verdict == Verdict.DISPATCH_SERIALLY
    assert decision.unknowns

    # The bound: with the cost known and the room there, it is still DISPATCH.
    known = capacity.gate(
        _dispatch(estimated_cost=20, result_consumption_cost=5),
        _pool(remaining=100, kind=capacity.PoolKind.INDEPENDENT),
        Reserve(coordinator=10, result_consumption=0, repair_and_audit=0))
    assert known.verdict == Verdict.DISPATCH
    assert not known.unknowns


def test_the_age_of_a_reading_is_an_unknown_rather_than_something_nobody_asked():
    """The class docstring says the moment a reading was taken matters as much as
    the figure, and `gate` never looked at it: a reading from 2020 produced a
    confident DISPATCH with no unknowns. Found by an independent reader quoting
    the docstring back.

    The age is REPORTED, not judged. A window that refills weekly and one that
    refills per minute disagree about what an hour means, and this module does
    not know which it is looking at — so it states the age and refuses to invent
    a threshold, the same refusal it makes about the stall horizon."""
    ancient = capacity.Pool(pool_id="p1", kind=capacity.PoolKind.INDEPENDENT,
                            remaining=100, observed_at="2020-01-01T00:00:00Z")
    decision = capacity.gate(_dispatch(estimated_cost=1, result_consumption_cost=1),
                             ancient, Reserve(coordinator=1, result_consumption=1,
                                              repair_and_audit=1))
    assert decision.verdict == Verdict.DISPATCH_SERIALLY
    assert any("old" in u for u in decision.unknowns)

    fresh = capacity.gate(_dispatch(estimated_cost=1, result_consumption_cost=1),
                          _pool(remaining=100, kind=capacity.PoolKind.INDEPENDENT),
                          Reserve(coordinator=1, result_consumption=1, repair_and_audit=1))
    assert fresh.verdict == Verdict.DISPATCH
    assert not fresh.unknowns


# --- the observation a reading came from (D33) ---------------------------------
#
# One normalised observation per pool: the pool is judged for freshness by the
# horizon of the SOURCE that read it, at the moment it is asked, and a pool
# without one keeps behaving exactly as it always did.

#: A fixed moment, so every verdict here is about the reading and never about
#: when the suite happened to run.
_NOW = 1789000000.0


def _quota_observation(observed_at, windows=None):
    """One observation from a quota document, at a caller-supplied moment."""
    return resource_observation.from_provider_quota({
        "schema": "runtime-pack-quota-1",
        "provider_id": "provider-a",
        "billing_pool_id": "pool-a",
        "observed_at": observed_at,
        "windows": windows if windows is not None else [
            {"name": "rolling_5h", "used_percentage": 62.5, "remaining_percentage": 37.5,
             "resets_at": observed_at + 3600},
            {"name": "weekly", "availability": "UNAVAILABLE"},
        ],
    })


def test_an_observation_on_a_pool_validates_and_survives_a_round_trip():
    """A pool that carries an observation stores exactly what `as_record()`
    produces, so the pool survives the document round trip a writer and a
    reader perform — a stored observation that had drifted from the record
    shape would be a second, slimmer reading of the one fact."""
    observation = _quota_observation(_NOW - 60)
    pool = Pool(pool_id="pool-a", kind=PoolKind.INDEPENDENT, window=WindowKind.ROLLING,
                remaining=37.5, observed_at="2026-09-10T00:25:40Z",
                observation=observation.as_record())
    rebuilt = Pool(**dataclasses.asdict(pool))
    assert rebuilt == pool
    assert rebuilt.observation == observation.as_record()
    # A declaration from before this field existed still constructs: additive,
    # not a migration a project must perform to keep gating.
    assert Pool(pool_id="old", remaining=10,
                observed_at="2026-09-03T12:00:00Z").observation is None


def test_an_observation_record_with_an_unknown_key_is_refused_by_name():
    """The record shape is closed, so a record grown a field no reader
    implements is a stated refusal — never a silently slimmer observation that
    still claims to be the reading that was made."""
    record = _quota_observation(_NOW - 60).as_record()
    record["lane_local_note"] = "a field no reader implements"
    with pytest.raises(IntegrityError) as caught:
        Pool(pool_id="pool-a", observation=record)
    assert "lane_local_note" in caught.value.render()


def test_a_billing_mode_that_misstates_the_cost_of_a_route_is_refused():
    """`billing_mode` is read from the declared vocabulary because two
    vocabularies for one fact is how a metered route comes to read as a
    subscription one."""
    with pytest.raises(IntegrityError) as caught:
        Pool(pool_id="pool-a", billing_mode="free_forever")
    assert "declared billing modes" in caught.value.render()
    assert Pool(pool_id="pool-a", billing_mode="subscription").billing_mode == "subscription"


@pytest.mark.parametrize("reading,expected", [
    (_quota_observation(_NOW - 60), "FRESH"),
    (_quota_observation(_NOW - 3600), "STALE"),
    (resource_observation.from_human_reading(
        provider_id="provider-a", billing_pool_id="pool-a",
        windows={"rolling_5h": 40.0}, observed_at=_NOW - 60), "FRESH"),
    (resource_observation.from_human_reading(
        provider_id="provider-a", billing_pool_id="pool-a",
        windows={"rolling_5h": 40.0}, observed_at=_NOW - 8000), "STALE"),
    (_quota_observation(_NOW - 60, windows=[
        {"name": "rolling_5h", "availability": "UNAVAILABLE"}]), "UNAVAILABLE"),
    (_quota_observation(_NOW + 3600), "UNKNOWN"),
], ids=["quota fresh", "quota stale", "human fresh", "human stale",
        "nothing exposed", "from the future"])
def test_freshness_is_judged_at_read_time_against_the_sources_own_horizon(reading, expected):
    """FRESH, STALE, UNKNOWN and UNAVAILABLE, computed at the moment of asking
    rather than stored: a quota document is judged at its 15-minute horizon and
    a human reading at two hours, so the verdict is about the source that made
    the reading and not about whoever happens to ask later."""
    pool = Pool(pool_id="pool-a", observation=reading.as_record())
    assert pool.freshness(_NOW) == expected
    assert pool.freshness(_NOW) in resource_observation.FRESHNESS


def test_a_stale_observation_never_reaches_dispatch():
    """The presentation rule with teeth: whatever else the arithmetic says, a
    reading past its own source's horizon cannot produce a clean DISPATCH — and
    the staleness is named ONCE, by the source's own horizon, not twice by two
    rules that disagree about what old means."""
    pool = capacity.pool_from_observation(
        _quota_observation(_NOW - 3600), pool_id="p1", kind=PoolKind.INDEPENDENT,
        window=WindowKind.ROLLING, window_name="rolling_5h", billing_mode="subscription")
    decision = capacity.gate(
        _dispatch(estimated_cost=1, result_consumption_cost=1), pool,
        Reserve(coordinator=1, result_consumption=1, repair_and_audit=1), now=_NOW)
    assert decision.verdict != Verdict.DISPATCH
    assert decision.verdict == Verdict.DISPATCH_SERIALLY and decision.may_dispatch
    staleness = [u for u in decision.unknowns if "STALE" in u]
    assert len(staleness) == 1, decision.unknowns
    assert "past its" in staleness[0]
    # One sentence for one fact: where the observation speaks, this module's
    # own age line is not also added beside it.
    assert "still describes this window" not in " ".join(decision.unknowns)

    # The bound: the same reading, inside its horizon, dispatches cleanly.
    fresh = capacity.pool_from_observation(
        _quota_observation(_NOW - 60), pool_id="p1", kind=PoolKind.INDEPENDENT,
        window=WindowKind.ROLLING, window_name="rolling_5h")
    clean = capacity.gate(
        _dispatch(estimated_cost=1, result_consumption_cost=1), fresh,
        Reserve(coordinator=1, result_consumption=1, repair_and_audit=1), now=_NOW)
    assert clean.verdict == Verdict.DISPATCH and not clean.unknowns


def test_gate_judges_freshness_against_the_clock_when_no_now_is_given():
    """`now` is an input with a default, not a new requirement on a caller: the
    calls that existed before behave as before, and the default is the clock."""
    import time as _time

    clock = _time.time()
    fresh = capacity.pool_from_observation(
        _quota_observation(clock - 60), pool_id="p1", kind=PoolKind.INDEPENDENT,
        window=WindowKind.ROLLING, window_name="rolling_5h")
    decision = capacity.gate(
        _dispatch(estimated_cost=1, result_consumption_cost=1), fresh,
        Reserve(coordinator=1, result_consumption=1, repair_and_audit=1))
    assert decision.verdict == Verdict.DISPATCH
    assert not decision.unknowns

    ancient = capacity.pool_from_observation(
        _quota_observation(clock - 3600), pool_id="p1", kind=PoolKind.INDEPENDENT,
        window=WindowKind.ROLLING, window_name="rolling_5h")
    aged = capacity.gate(
        _dispatch(estimated_cost=1, result_consumption_cost=1), ancient,
        Reserve(coordinator=1, result_consumption=1, repair_and_audit=1))
    assert aged.verdict != Verdict.DISPATCH


# --- the readings freshness cannot establish -------------
#
# Only STALE was treated conservatively, so every verdict the owning reader
# produces that establishes NOTHING about this moment bought a clean DISPATCH
# with no unknowns named: UNKNOWN (a reading dated in the future, or one whose
# horizon or moment cannot be read) and UNAVAILABLE (a source that exposed no
# window to age).


def test_a_future_observation_cannot_earn_a_clean_dispatch():
    """The owning reader calls a reading dated after `now` UNKNOWN — a moment
    that has not happened establishes nothing about this one — and the gate
    took that as good news: nothing was STALE, so a future reading produced a
    confident DISPATCH with no unknowns named."""
    future = capacity.pool_from_observation(
        _quota_observation(_NOW + 3600), pool_id="p1", kind=PoolKind.INDEPENDENT,
        window=WindowKind.ROLLING, window_name="rolling_5h")
    decision = capacity.gate(
        _dispatch(estimated_cost=1, result_consumption_cost=1), future,
        Reserve(coordinator=1, result_consumption=1, repair_and_audit=1), now=_NOW)
    assert decision.verdict != Verdict.DISPATCH
    assert decision.may_dispatch, "disclosed, not denied — the conservative posture"
    assert decision.verdict == Verdict.DISPATCH_SERIALLY
    disclosed = " ".join(decision.unknowns)
    assert "UNKNOWN" in disclosed and "future" in disclosed

    # The bound: the same reading, dated inside its horizon, dispatches cleanly.
    in_horizon = capacity.pool_from_observation(
        _quota_observation(_NOW - 60), pool_id="p1", kind=PoolKind.INDEPENDENT,
        window=WindowKind.ROLLING, window_name="rolling_5h")
    clean = capacity.gate(
        _dispatch(estimated_cost=1, result_consumption_cost=1), in_horizon,
        Reserve(coordinator=1, result_consumption=1, repair_and_audit=1), now=_NOW)
    assert clean.verdict == Verdict.DISPATCH and not clean.unknowns


def test_an_observation_that_exposes_no_window_cannot_earn_a_clean_dispatch():
    """UNAVAILABLE is the verdict for a source that exposed nothing to age, and
    the gate ignored it for the same reason it ignored UNKNOWN. A numeric figure
    sitting beside such an observation is a declaration, not a reading this
    source made, and it may not buy a clean DISPATCH either."""
    nothing_exposed = Pool(
        pool_id="p1", remaining=100, kind=PoolKind.INDEPENDENT,
        observed_at="2026-09-10T00:25:40Z",
        observation=_quota_observation(_NOW - 60, windows=[
            {"name": "rolling_5h", "availability": "UNAVAILABLE"}]).as_record())
    decision = capacity.gate(
        _dispatch(estimated_cost=1, result_consumption_cost=1), nothing_exposed,
        Reserve(coordinator=1, result_consumption=1, repair_and_audit=1), now=_NOW)
    assert decision.verdict == Verdict.DISPATCH_SERIALLY
    assert decision.may_dispatch
    assert any("UNAVAILABLE" in u for u in decision.unknowns)
    assert not any("STALE" in u for u in decision.unknowns), decision.unknowns


def test_a_legacy_reading_dated_in_the_future_is_disclosed_rather_than_believed():
    """The 2.5-shaped declaration had the same hole: the age went negative, no
    threshold was passed, and a reading dated after `now` produced a clean
    DISPATCH. Disclosed now, by the owning reader's own rule — and without a
    blanket denial of legacy pools: the fresh and stale controls either side
    keep the verdicts they have always had."""
    future = Pool(pool_id="p1", remaining=100, kind=PoolKind.INDEPENDENT,
                  observed_at=capacity._iso_utc(_NOW + 3600))
    decision = capacity.gate(
        _dispatch(estimated_cost=1, result_consumption_cost=1), future,
        Reserve(coordinator=1, result_consumption=1, repair_and_audit=1), now=_NOW)
    assert decision.verdict == Verdict.DISPATCH_SERIALLY
    assert any("future" in u for u in decision.unknowns)

    fresh = Pool(pool_id="p1", remaining=100, kind=PoolKind.INDEPENDENT,
                 observed_at=capacity._iso_utc(_NOW - 60))
    clean = capacity.gate(
        _dispatch(estimated_cost=1, result_consumption_cost=1), fresh,
        Reserve(coordinator=1, result_consumption=1, repair_and_audit=1), now=_NOW)
    assert clean.verdict == Verdict.DISPATCH and not clean.unknowns

    ancient = Pool(pool_id="p1", remaining=100, kind=PoolKind.INDEPENDENT,
                   observed_at=capacity._iso_utc(_NOW - 7200))
    aged = capacity.gate(
        _dispatch(estimated_cost=1, result_consumption_cost=1), ancient,
        Reserve(coordinator=1, result_consumption=1, repair_and_audit=1), now=_NOW)
    assert aged.verdict == Verdict.DISPATCH_SERIALLY
    assert any("old" in u for u in aged.unknowns)


# --- the caller's clock ---------------------------------------
#
# `now` is an input this gate answers from. NaN and the infinities reached the
# interpreter as ValueError/OverflowError on a legacy pool and answered FRESH on
# an observation-bearing one — because every comparison against a NaN is false —
# so the boundary refuses a clock it cannot compare, by name.


@pytest.mark.parametrize("clock", [
    math.nan,
    math.inf,
    -math.inf,
    True,
    False,
    "1789000000.0",
], ids=["nan", "plus infinity", "minus infinity", "true", "false", "a string"])
def test_a_clock_that_cannot_be_compared_is_a_named_refusal_not_a_traceback(clock):
    legacy = _pool(remaining=100, kind=PoolKind.INDEPENDENT,
                   observed_at=capacity._iso_utc(_NOW - 60))
    observed = capacity.pool_from_observation(
        _quota_observation(_NOW - 60), pool_id="p1", kind=PoolKind.INDEPENDENT,
        window=WindowKind.ROLLING, window_name="rolling_5h")
    for pool in (legacy, observed):
        with pytest.raises(IntegrityError) as caught:
            capacity.gate(_dispatch(estimated_cost=1, result_consumption_cost=1), pool,
                          Reserve(coordinator=1, result_consumption=1, repair_and_audit=1),
                          now=clock)
        assert "finite number of epoch seconds" in caught.value.render()


def test_a_finite_caller_clock_keeps_judging_deterministically():
    """The bound on the boundary: an int and a float are both finite clocks,
    `None` stays the clock (proven above), and the verdict each produces is the
    verdict the reading deserves."""
    fresh = capacity.pool_from_observation(
        _quota_observation(_NOW - 60), pool_id="p1", kind=PoolKind.INDEPENDENT,
        window=WindowKind.ROLLING, window_name="rolling_5h")
    for clock in (_NOW, int(_NOW)):
        decision = capacity.gate(
            _dispatch(estimated_cost=1, result_consumption_cost=1), fresh,
            Reserve(coordinator=1, result_consumption=1, repair_and_audit=1), now=clock)
        assert decision.verdict == Verdict.DISPATCH and not decision.unknowns


def test_a_pool_from_an_observation_takes_its_figures_from_the_window():
    """The observation, not the caller, supplies the figure: remaining is the
    window's own stated remaining, else 100 minus what it says is used, else
    UNKNOWN — never zero, because a denominator the source did not establish is
    not an empty window. The timestamps land as ISO UTC a moment reader can
    actually age."""
    stated = capacity.pool_from_observation(
        _quota_observation(_NOW - 60), pool_id="p1", kind=PoolKind.INDEPENDENT,
        window=WindowKind.ROLLING, window_name="rolling_5h")
    assert stated.remaining == 37.5
    assert stated.observation["provenance"] == "provider_endpoint"
    assert capacity._moment(stated.observed_at).timestamp() == _NOW - 60
    assert capacity._moment(stated.resets_at).timestamp() == _NOW - 60 + 3600

    derived = capacity.pool_from_observation(
        _quota_observation(_NOW - 60, windows=[
            {"name": "rolling_5h", "used_percentage": 62.5}]),
        pool_id="p1", kind=PoolKind.INDEPENDENT, window=WindowKind.ROLLING,
        window_name="rolling_5h")
    assert derived.remaining == 37.5

    unmeasured = capacity.pool_from_observation(
        _quota_observation(_NOW - 60, windows=[{"name": "rolling_5h"}]),
        pool_id="p1", kind=PoolKind.INDEPENDENT, window=WindowKind.ROLLING,
        window_name="rolling_5h")
    assert unmeasured.remaining == UNKNOWN

    # A window the source never exposed is refused, naming the windows carried:
    # a pool silently measured against a window that is not there is an
    # invented reading.
    with pytest.raises(IntegrityError) as caught:
        capacity.pool_from_observation(
            _quota_observation(_NOW - 60), pool_id="p1", kind=PoolKind.INDEPENDENT,
            window=WindowKind.ROLLING, window_name="monthly")
    rendered = caught.value.render()
    assert "monthly" in rendered and "rolling_5h" in rendered and "weekly" in rendered


# --- the cost-policy precondition (D32 invariant 6) ---------------------------
#
# Billing safety is a proof about the exact route, and it is verified BEFORE
# the arithmetic: no window, however deep, authorises a pool the project has
# not authorised. The fixtures use invented vendor names, per the convention
# test_provider_manifest.py's own header states; the one vocabulary for a
# billing fact is provider_manifest's, which is why the fingerprints here are
# built by that module rather than restated.


def _route_manifest(**billing_overrides):
    """One subscription manifest for pool-a, overridable field by field."""
    billing = {
        "billing_mode": "subscription", "billing_pool_id": "pool-a",
        "windows": ["rolling_5h"], "authorised_by": "decision-t4",
        "overage_enabled": False, "auto_topup_enabled": False,
        "metered_fallback_enabled": False,
    }
    billing.update(billing_overrides)
    return pm.ProviderManifest.from_mapping({
        "schema": "runtime-pack-provider-1",
        "provider_id": "vendor-a-plan", "vendor": "vendor-a",
        "gateway": "gateway-a.example",
        "surfaces": [{"surface": "cli-a", "client": "worker-a@gateway-a.example",
                      "protocol": "anthropic-compatible"}],
        "adapter": "anthropic-compatible-worker",
        "credential": {"kind": "subscription_key", "env_file_ref": "VENDOR_A_KEY_FILE",
                       "generic_env_forbidden": ["VENDOR_A_API_KEY"]},
        "billing": billing,
        "capacity_observer": {"source": "human-reading", "freshness_horizon_s": 3600,
                              "command": None},
        "discovery": None, "private_terms": ["plan-key-a"],
    })


def _local_manifest():
    """A local route on pool-a: no credential, no observer, its pool alone."""
    document = {
        "schema": "runtime-pack-provider-1",
        "provider_id": "vendor-a-plan", "vendor": "vendor-a",
        "gateway": "gateway-a.example",
        "surfaces": [{"surface": "cli-a", "client": "worker-a@gateway-a.example",
                      "protocol": "anthropic-compatible"}],
        "adapter": "anthropic-compatible-worker",
        "credential": {"kind": "subscription_key", "env_file_ref": None,
                       "generic_env_forbidden": ["VENDOR_A_API_KEY"]},
        "billing": {"billing_mode": "local", "billing_pool_id": "pool-a",
                    "windows": [], "authorised_by": None,
                    "overage_enabled": False, "auto_topup_enabled": False,
                    "metered_fallback_enabled": False},
        "capacity_observer": None, "discovery": None, "private_terms": [],
    }
    return pm.ProviderManifest.from_mapping(document)


def test_local_relabel_is_refused_when_authoritative_manifest_is_bound():
    """The provider's subscription declaration outranks a pool's local label."""
    pool = _pool(pool_id="pool-a", billing_mode="local")
    decision = capacity.gate(_dispatch(pool_id="pool-a"), pool,
                              Reserve(**_FULL_RESERVE), cost_policy=_policy(),
                              manifest=_route_manifest())
    assert decision.verdict == Verdict.REFUSE
    assert "billing_mode mismatch" in decision.why


@pytest.mark.parametrize("field,value", [
    ("billing_mode", "local"), ("provider_id", "other-provider"),
    ("pool_id", "other-pool"),
])
def test_manifest_gate_refuses_each_capacity_identity_mismatch(field, value):
    pool = _deep_subscription_pool()
    if field == "pool_id":
        pool = dataclasses.replace(pool, pool_id=value)
    else:
        pool = dataclasses.replace(pool, **{field: value})
    dispatch = _cheap_dispatch(pool_id=pool.pool_id,
                               route_fingerprint=pm.fingerprint(_route_manifest(), environment={}))
    decision = capacity.gate(dispatch, pool, Reserve(**_FULL_RESERVE),
                             cost_policy=_policy(), manifest=_route_manifest())
    assert decision.verdict == Verdict.REFUSE
    assert field in decision.why and _NO_ARITHMETIC in decision.why


def _policy(**overrides):
    """The project's cost policy: pool-a authorised, subscription and local allowed."""
    document = {
        "authorised_pools": ["pool-a"],
        "modes": {"subscription": "allow", "local": "allow",
                  "prepaid_existing": "refuse", "metered_api": "refuse"},
    }
    document.update(overrides)
    return capacity.cost_policy_from(document)


def _deep_subscription_pool(**overrides):
    """A window that could carry any dispatch here, on an authorised pool."""
    fields = dict(pool_id="pool-a", remaining=10_000, kind=PoolKind.INDEPENDENT,
                  billing_mode="subscription")
    fields.update(overrides)
    return _pool(**fields)


_FULL_RESERVE = dict(coordinator=1, result_consumption=1, repair_and_audit=1)


def _cheap_dispatch(pool_id="pool-a", **overrides):
    fields = dict(pool_id=pool_id, estimated_cost=1, result_consumption_cost=1)
    fields.update(overrides)
    return _dispatch(**fields)


_NO_ARITHMETIC = "NO ARITHMETIC WAS PERFORMED"


def test_an_authorised_subscription_route_with_an_established_fingerprint_reaches_the_arithmetic():
    """The positive case: everything the policy demands is positively
    established, and the gate then runs exactly the arithmetic it always ran."""
    fingerprint = pm.fingerprint(_route_manifest(), environment={})
    assert pm.routability(fingerprint, authorised_pools=("pool-a",)).disposition == pm.ROUTABLE
    decision = capacity.gate(
        _cheap_dispatch(route_fingerprint=fingerprint), _deep_subscription_pool(),
        Reserve(**_FULL_RESERVE), cost_policy=_policy())
    assert decision.verdict == Verdict.DISPATCH
    assert "would remain" in decision.why, "the arithmetic ran and said so"


def test_an_authorised_route_still_meets_the_capacity_gates_after_the_policy_passes():
    """The policy is a gate BEFORE the gates, not a replacement for them: an
    authorised route on a spent window gets the arithmetic's own refusal, with
    the reset named — proof the precondition passes and hands on."""
    fingerprint = pm.fingerprint(_route_manifest(), environment={})
    decision = capacity.gate(
        _dispatch(pool_id="pool-a", estimated_cost=500, result_consumption_cost=1,
                  route_fingerprint=fingerprint),
        _deep_subscription_pool(remaining=10, resets_at="2026-10-21T00:00Z"),
        Reserve(**_FULL_RESERVE), cost_policy=_policy())
    assert decision.verdict == Verdict.REFUSE_UNTIL_RESET
    assert "the pool holds" in decision.why
    assert _NO_ARITHMETIC not in decision.why


def test_a_metered_target_is_refused_before_the_arithmetic_on_a_window_that_could_hold_it():
    """The same ample window refuses a metered target with or without a cost
    policy, before the capacity arithmetic can give a favourable verdict."""
    pool = _pool(pool_id="pool-metered", remaining=10_000, kind=PoolKind.INDEPENDENT,
                 billing_mode="metered_api")
    dispatch = _cheap_dispatch(pool_id="pool-metered")
    reserve = Reserve(**_FULL_RESERVE)

    legacy = capacity.gate(dispatch, pool, reserve)
    assert legacy.verdict == Verdict.REFUSE
    assert legacy.refusal_class == RefusalClass.BILLING_POLICY
    assert _NO_ARITHMETIC in legacy.why

    refused = capacity.gate(dispatch, pool, reserve,
                            cost_policy=_policy(authorised_pools=["pool-a", "pool-metered"]))
    assert refused.verdict == Verdict.REFUSE
    assert not refused.may_dispatch
    assert refused.outcome == capacity.DispatchOutcome.NOT_DISPATCHED
    assert "metered_api" in refused.why
    assert _NO_ARITHMETIC in refused.why
    assert "would remain" not in refused.why


def test_a_dated_metered_pool_without_cost_policy_refuses_before_capacity_arithmetic():
    """A stated metered mode refuses even when the dated window, zero reserve
    and both unit costs would leave ample capacity for a dispatch."""
    pool = _pool(pool_id="pool-metered", kind=PoolKind.INDEPENDENT,
                 billing_mode="metered_api", remaining=100)
    dispatch = _cheap_dispatch(pool_id="pool-metered")
    reserve = Reserve(coordinator=0, result_consumption=0, repair_and_audit=0)

    decision = capacity.gate(dispatch, pool, reserve, cost_policy=None)
    assert decision.verdict == Verdict.REFUSE
    assert decision.refusal_class == RefusalClass.BILLING_POLICY
    assert "metered target is refused whatever the window holds" in decision.why
    assert "D29/D32" in decision.why
    assert decision.why.endswith(capacity._NO_ARITHMETIC)


def test_an_unestablished_billing_mode_is_refused_before_the_arithmetic():
    pool = _pool(pool_id="pool-a", remaining=10_000, kind=PoolKind.INDEPENDENT)
    reserve = Reserve(**_FULL_RESERVE)
    refused = capacity.gate(_cheap_dispatch(), pool, reserve, cost_policy=_policy())
    assert refused.verdict == Verdict.REFUSE
    assert "billing mode" in refused.why and _NO_ARITHMETIC in refused.why

    legacy = capacity.gate(_cheap_dispatch(), pool, reserve)
    assert legacy.verdict == Verdict.DISPATCH, "no policy, no billing judgement: 2.5 unchanged"


def test_a_pool_the_policy_does_not_authorise_is_refused_before_the_arithmetic():
    fingerprint = pm.fingerprint(_route_manifest(), environment={})
    decision = capacity.gate(
        _cheap_dispatch(pool_id="somebody-elses-pool", route_fingerprint=fingerprint),
        _deep_subscription_pool(pool_id="somebody-elses-pool"),
        Reserve(**_FULL_RESERVE), cost_policy=_policy())
    assert decision.verdict == Verdict.REFUSE
    assert "not among the pools" in decision.why and _NO_ARITHMETIC in decision.why
    assert "would remain" not in decision.why


def test_a_mode_the_policy_does_not_name_is_refused_rather_than_presumed():
    policy = _policy(modes={"subscription": "allow"})  # local, prepaid, metered: unsaid
    assert set(policy.mode_dispositions) == set(pm.BILLING_MODES)
    pool = _pool(pool_id="pool-a", remaining=10_000, kind=PoolKind.INDEPENDENT,
                 billing_mode="local")
    decision = capacity.gate(_cheap_dispatch(), pool, Reserve(**_FULL_RESERVE),
                             cost_policy=policy)
    assert decision.verdict == Verdict.REFUSE
    assert "'local'" in decision.why and _NO_ARITHMETIC in decision.why

    legacy = capacity.gate(_cheap_dispatch(), pool, Reserve(**_FULL_RESERVE))
    assert legacy.verdict == Verdict.REFUSE
    assert "unverifiable without a bound manifest or an established fingerprint" in legacy.why


def test_a_local_route_needs_no_fingerprint_and_is_judged_on_its_pool_alone():
    """A no-manifest local declaration is accepted only when policy binds the id."""
    decision = capacity.gate(
        _cheap_dispatch(), _pool(pool_id="pool-a", remaining=100, kind=PoolKind.INDEPENDENT,
                                 billing_mode="local"),
        Reserve(**_FULL_RESERVE), cost_policy=_policy(pool_modes={"pool-a": "local"}))
    assert decision.verdict == Verdict.DISPATCH
    assert "would remain" in decision.why


@pytest.mark.parametrize("pool_modes", [None, {}, {"pool-a": "subscription"}])
def test_unbound_local_pool_requires_an_exact_policy_mode_declaration(pool_modes):
    pool = _pool(pool_id="pool-a", remaining=100, kind=PoolKind.INDEPENDENT, billing_mode="local")
    policy = _policy(**({} if pool_modes is None else {"pool_modes": pool_modes}))
    decision = capacity.gate(_cheap_dispatch(), pool, Reserve(**_FULL_RESERVE), cost_policy=policy)
    assert decision.verdict == Verdict.REFUSE
    if pool_modes == {"pool-a": "subscription"}:
        assert "billing_mode mismatch" in decision.why
    else:
        assert "unverifiable" in decision.why and "declare exactly this mode" in decision.why
    assert _NO_ARITHMETIC in decision.why


def test_cost_policy_pool_modes_is_closed_and_authorised():
    with pytest.raises(IntegrityError, match="authorised_pools"):
        _policy(pool_modes={"other": "local"})
    with pytest.raises(IntegrityError, match="billing mode"):
        _policy(pool_modes={"pool-a": "UNKNOWN"})
    with pytest.raises(IntegrityError, match="may not declare 'metered_api'"):
        _policy(pool_modes={"pool-a": "metered_api"})
    with pytest.raises(IntegrityError, match="does not implement"):
        _policy(unread=True)


def test_bound_manifest_rejects_disagreeing_policy_pool_mode():
    pool = _pool(pool_id="pool-a", billing_mode="subscription")
    decision = capacity.gate(_cheap_dispatch(route_fingerprint=pm.fingerprint(_route_manifest(), environment={})),
                             pool, Reserve(**_FULL_RESERVE),
                             cost_policy=_policy(pool_modes={"pool-a": "local"}), manifest=_route_manifest())
    assert decision.verdict == Verdict.REFUSE
    assert "cost policy" in decision.why and "billing_mode mismatch" in decision.why
    assert _NO_ARITHMETIC in decision.why


@pytest.mark.parametrize(("stated_mode", "proof_manifest", "declared_mode"), [
    # The local fingerprint must not hide a subscription pool_modes declaration
    # when no manifest is bound.
    ("local", "local", "subscription"),
    # The subscription fingerprint must not hide a local pool_modes declaration
    # when no manifest is bound.
    ("subscription", "subscription", "local"),
])
def test_pool_modes_mismatch_refuses_fingerprint_only_route_before_arithmetic(
        stated_mode, proof_manifest, declared_mode):
    manifest = _local_manifest() if proof_manifest == "local" else _route_manifest()
    fingerprint = pm.fingerprint(manifest, environment={})
    pool = _pool(pool_id="pool-a", billing_mode=stated_mode, remaining=10_000,
                 kind=PoolKind.INDEPENDENT)
    decision = capacity.gate(
        _cheap_dispatch(route_fingerprint=fingerprint), pool, Reserve(**_FULL_RESERVE),
        cost_policy=_policy(pool_modes={"pool-a": declared_mode}))
    assert decision.verdict == Verdict.REFUSE
    assert "billing_mode mismatch" in decision.why and _NO_ARITHMETIC in decision.why
    assert "would remain" not in decision.why


def test_manifest_mismatch_gate_is_checked_even_without_a_cost_policy():
    pool = _pool(pool_id="pool-a", billing_mode="local")
    decision = capacity.gate(_cheap_dispatch(), pool, Reserve(**_FULL_RESERVE),
                             manifest=_route_manifest())
    assert decision.verdict == Verdict.REFUSE
    assert "billing_mode mismatch" in decision.why and _NO_ARITHMETIC in decision.why


def test_eb49177_agreeing_billing_inputs_keep_the_recorded_verdicts():
    """Literal differential oracle for the prior capacity behavior."""
    pool = _pool(pool_id="pool-a", billing_mode="subscription", remaining=10_000,
                 kind=PoolKind.INDEPENDENT, observed_at="2026-09-09T22:40:00Z")
    for cost, expected_from_eb49177 in ((1, "DISPATCH_SERIALLY"),
                                        (20_000, "REFUSE_UNTIL_RESET")):
        dispatch = _cheap_dispatch(estimated_cost=cost)
        decision = capacity.gate(dispatch, pool, Reserve(**_FULL_RESERVE), now=1_789_000_000.0)
        assert decision.verdict == expected_from_eb49177


# --- one billing route, one description: the consistency grid ------------------
#
# The gate is asked about a route described by up to five records: the pool's
# own statement, the bound manifest, the route's established fingerprint, the
# cost policy and its `pool_modes`, and the identity the pool carries. The grid
# crosses every combination and holds each to one of two rules. Where any two
# records disagree the gate refuses (or raises) BEFORE arithmetic — the reserve
# in those cells cannot be summed. Where they agree the verdict is exactly what
# the gate gave before manifests and `pool_modes` existed, recorded below as
# literals; the only agreement the gate now refuses is a `local` statement
# nobody but the pool itself vouches for.
#
# The literals were produced by running the grid's own builder (`_grid_gate`
# through `_legacy_verdicts`) against the gate as committed at eb49177, taken
# with `git show eb49177:tools/<module>.py` into a scratch directory that was put
# first on `sys.path`; `_legacy_verdicts()` prints them. An agreeing cell is
# looked up by the mode that governs it (the manifest's, else the pool's
# statement), the fingerprint's mode and the policy, because eb49177 had no
# manifest and no `pool_modes` to be asked about.


class _ExplodingReserve(Reserve):
    """A reserve that fails if anything sums it: proof a refusal did no arithmetic."""

    @property
    def total(self):
        raise AssertionError("the reserve was summed on a route that must refuse first")


_GRID_MODES = (*pm.BILLING_MODES, UNKNOWN)
_GRID_POLICIES = ("none", "allow_routable", "restrictive")
_GRID_ALLOWED = {"allow_routable": ("subscription", "local", "prepaid_existing"),
                 "restrictive": ("subscription",)}
_GRID_IDENTITIES = ("agree", "provider_swap", "pool_swap")
_GRID_DECLARATIONS = ("absent", "agreeing", "disagreeing")


def _grid_policy(kind, declared=None):
    if kind == "none":
        return None
    document = {
        "authorised_pools": ["pool-a", "pool-b"],
        "modes": {mode: ("allow" if mode in _GRID_ALLOWED[kind] else "refuse")
                  for mode in pm.BILLING_MODES},
    }
    if declared is not None:
        document["pool_modes"] = {"pool-a": declared}
    return capacity.cost_policy_from(document)


def _grid_fingerprint(mode):
    return pm.fingerprint(_route_manifest(billing_mode=mode), environment={})


def _grid_gate(stated, fp_mode, policy, *, manifest_mode=None, identity="agree", reserve=None):
    """The gate, asked about one cell. `identity` is what the pool carries."""
    pool_id = "pool-b" if identity == "pool_swap" else "pool-a"
    pool = _pool(pool_id=pool_id, billing_mode=stated, remaining=10_000, kind=PoolKind.INDEPENDENT,
                 provider_id="other-plan" if identity == "provider_swap" else "vendor-a-plan")
    dispatch = _cheap_dispatch(
        pool_id=pool_id, route_fingerprint=None if fp_mode is None else _grid_fingerprint(fp_mode))
    extra = {} if manifest_mode is None else {
        "manifest": _route_manifest(billing_mode=manifest_mode)}
    return capacity.gate(dispatch, pool, reserve or Reserve(**_FULL_RESERVE),
                         cost_policy=policy, **extra)


def test_a_metered_fingerprint_without_a_policy_refuses_an_unknown_mode_pool():
    """The route proof alone can establish metered billing before any capacity is read."""
    decision = _grid_gate(
        UNKNOWN, "metered_api", None,
        reserve=_ExplodingReserve(**_FULL_RESERVE))
    assert decision.verdict == Verdict.REFUSE
    assert decision.refusal_class == RefusalClass.BILLING_POLICY
    assert "metered target is refused whatever the window holds" in decision.why
    assert decision.why.endswith(capacity._NO_ARITHMETIC)


def _grid_outcome(run):
    try:
        decision = run()
    except IntegrityError:
        return "RAISE", ""
    return decision.verdict, decision.why


def _legacy_verdicts():
    """The eb49177 verdict of every (governing mode, fingerprint mode, policy).

    Cells with a metered record and no policy now refuse.
    """
    return {
        (mode, fp_mode, kind): _grid_outcome(
            lambda: _grid_gate(mode, fp_mode, _grid_policy(kind)))[0]
        for mode in _GRID_MODES for fp_mode in (None, *pm.BILLING_MODES) for kind in _GRID_POLICIES
    }


_EB49177_VERDICTS = {
    ("UNKNOWN", None, "allow_routable"): "REFUSE",
    ("UNKNOWN", "local", "allow_routable"): "REFUSE",
    ("UNKNOWN", "metered_api", "allow_routable"): "REFUSE",
    ("UNKNOWN", "prepaid_existing", "allow_routable"): "REFUSE",
    ("UNKNOWN", "subscription", "allow_routable"): "REFUSE",
    ("local", None, "allow_routable"): "DISPATCH",
    ("local", "local", "allow_routable"): "DISPATCH",
    ("local", "metered_api", "allow_routable"): "RAISE",
    ("local", "prepaid_existing", "allow_routable"): "RAISE",
    ("local", "subscription", "allow_routable"): "RAISE",
    ("metered_api", None, "allow_routable"): "REFUSE",
    ("metered_api", "local", "allow_routable"): "REFUSE",
    ("metered_api", "metered_api", "allow_routable"): "REFUSE",
    ("metered_api", "prepaid_existing", "allow_routable"): "REFUSE",
    ("metered_api", "subscription", "allow_routable"): "REFUSE",
    ("prepaid_existing", None, "allow_routable"): "REFUSE",
    ("prepaid_existing", "local", "allow_routable"): "RAISE",
    ("prepaid_existing", "metered_api", "allow_routable"): "RAISE",
    ("prepaid_existing", "prepaid_existing", "allow_routable"): "DISPATCH",
    ("prepaid_existing", "subscription", "allow_routable"): "RAISE",
    ("subscription", None, "allow_routable"): "REFUSE",
    ("subscription", "local", "allow_routable"): "RAISE",
    ("subscription", "metered_api", "allow_routable"): "RAISE",
    ("subscription", "prepaid_existing", "allow_routable"): "RAISE",
    ("subscription", "subscription", "allow_routable"): "DISPATCH",
    ("UNKNOWN", None, "none"): "DISPATCH",
    ("UNKNOWN", "local", "none"): "DISPATCH",
    ("UNKNOWN", "metered_api", "none"): "REFUSE",
    ("UNKNOWN", "prepaid_existing", "none"): "DISPATCH",
    ("UNKNOWN", "subscription", "none"): "DISPATCH",
    ("local", None, "none"): "DISPATCH",
    ("local", "local", "none"): "DISPATCH",
    ("local", "metered_api", "none"): "REFUSE",
    ("local", "prepaid_existing", "none"): "DISPATCH",
    ("local", "subscription", "none"): "DISPATCH",
    ("metered_api", None, "none"): "REFUSE",
    ("metered_api", "local", "none"): "REFUSE",
    ("metered_api", "metered_api", "none"): "REFUSE",
    ("metered_api", "prepaid_existing", "none"): "REFUSE",
    ("metered_api", "subscription", "none"): "REFUSE",
    ("prepaid_existing", None, "none"): "DISPATCH",
    ("prepaid_existing", "local", "none"): "DISPATCH",
    ("prepaid_existing", "metered_api", "none"): "REFUSE",
    ("prepaid_existing", "prepaid_existing", "none"): "DISPATCH",
    ("prepaid_existing", "subscription", "none"): "DISPATCH",
    ("subscription", None, "none"): "DISPATCH",
    ("subscription", "local", "none"): "DISPATCH",
    ("subscription", "metered_api", "none"): "REFUSE",
    ("subscription", "prepaid_existing", "none"): "DISPATCH",
    ("subscription", "subscription", "none"): "DISPATCH",
    ("UNKNOWN", None, "restrictive"): "REFUSE",
    ("UNKNOWN", "local", "restrictive"): "REFUSE",
    ("UNKNOWN", "metered_api", "restrictive"): "REFUSE",
    ("UNKNOWN", "prepaid_existing", "restrictive"): "REFUSE",
    ("UNKNOWN", "subscription", "restrictive"): "REFUSE",
    ("local", None, "restrictive"): "REFUSE",
    ("local", "local", "restrictive"): "REFUSE",
    ("local", "metered_api", "restrictive"): "REFUSE",
    ("local", "prepaid_existing", "restrictive"): "REFUSE",
    ("local", "subscription", "restrictive"): "REFUSE",
    ("metered_api", None, "restrictive"): "REFUSE",
    ("metered_api", "local", "restrictive"): "REFUSE",
    ("metered_api", "metered_api", "restrictive"): "REFUSE",
    ("metered_api", "prepaid_existing", "restrictive"): "REFUSE",
    ("metered_api", "subscription", "restrictive"): "REFUSE",
    ("prepaid_existing", None, "restrictive"): "REFUSE",
    ("prepaid_existing", "local", "restrictive"): "REFUSE",
    ("prepaid_existing", "metered_api", "restrictive"): "REFUSE",
    ("prepaid_existing", "prepaid_existing", "restrictive"): "REFUSE",
    ("prepaid_existing", "subscription", "restrictive"): "REFUSE",
    ("subscription", None, "restrictive"): "REFUSE",
    ("subscription", "local", "restrictive"): "RAISE",
    ("subscription", "metered_api", "restrictive"): "RAISE",
    ("subscription", "prepaid_existing", "restrictive"): "RAISE",
    ("subscription", "subscription", "restrictive"): "DISPATCH",
}


def _grid_cells():
    """Every cell. Two combinations are impossible by construction and omitted:
    a `pool_modes` entry with no cost policy to hold it, and an `agreeing`
    entry where the route has no mode to agree with or its mode is
    `metered_api`, which the closed policy schema refuses to declare."""
    for stated in _GRID_MODES:
        for fp_mode in (None, *pm.BILLING_MODES):
            for manifest_mode in (None, *pm.BILLING_MODES):
                for declaration in _GRID_DECLARATIONS:
                    for kind in _GRID_POLICIES:
                        for identity in _GRID_IDENTITIES:
                            if kind == "none" and declaration != "absent":
                                continue
                            reference = manifest_mode or fp_mode or (
                                None if stated == UNKNOWN else stated)
                            if declaration == "agreeing" and reference in (None, "metered_api"):
                                continue
                            yield stated, fp_mode, manifest_mode, declaration, kind, identity


def _grid_declared(declaration, stated, fp_mode, manifest_mode):
    reference = manifest_mode or fp_mode or (None if stated == UNKNOWN else stated)
    if declaration == "absent":
        return None
    if declaration == "agreeing":
        return reference
    return "subscription" if reference == "local" else "local"


def _grid_expectation(cell):
    """('disagree', None) or ('agree', the verdict eb49177 gave / the local rule)."""
    stated, fp_mode, manifest_mode, declaration, kind, identity = cell
    declared = _grid_declared(declaration, stated, fp_mode, manifest_mode)
    facts = {mode for mode in (None if stated == UNKNOWN else stated, manifest_mode, fp_mode)
             if mode is not None}
    authority = manifest_mode is not None or fp_mode is not None
    if (len(facts) > 1 or (authority and identity != "agree")
            or (declared is not None and identity != "pool_swap"
                and any(mode != declared for mode in facts))):
        return "disagree", None
    governing = manifest_mode or stated
    if (manifest_mode is None and fp_mode is None and governing == "local"
            and not (declared == "local" and identity != "pool_swap")):
        return "agree", "REFUSE"
    return "agree", _EB49177_VERDICTS[(governing, fp_mode, kind)]


def test_billing_consistency_grid_refuses_disagreement_and_keeps_agreement_verdicts():
    disagreements = agreements = dispatched = local_rule = relabelled_dispatch = 0
    for cell in _grid_cells():
        stated, fp_mode, manifest_mode, declaration, kind, identity = cell
        declared = _grid_declared(declaration, stated, fp_mode, manifest_mode)
        policy = _grid_policy(kind, declared)
        side, expected = _grid_expectation(cell)
        if side == "disagree":
            disagreements += 1
            verdict, why = _grid_outcome(lambda: _grid_gate(
                stated, fp_mode, policy, manifest_mode=manifest_mode, identity=identity,
                reserve=_ExplodingReserve(**_FULL_RESERVE)))
            assert verdict in (Verdict.REFUSE, "RAISE"), (cell, verdict, why)
            if verdict == Verdict.REFUSE:
                assert _NO_ARITHMETIC in why, (cell, why)
            if (manifest_mode is None and _EB49177_VERDICTS.get((stated, fp_mode, kind))
                    in (Verdict.DISPATCH, Verdict.DISPATCH_SERIALLY)):
                relabelled_dispatch += 1
        else:
            agreements += 1
            verdict, why = _grid_outcome(lambda: _grid_gate(
                stated, fp_mode, policy, manifest_mode=manifest_mode, identity=identity))
            assert verdict == expected, (cell, verdict, expected, why)
            dispatched += verdict == Verdict.DISPATCH
            if (manifest_mode is None and fp_mode is None and stated == "local"
                    and _EB49177_VERDICTS[("local", None, kind)] == Verdict.DISPATCH
                    and expected == "REFUSE"):
                local_rule += 1
                assert "unverifiable" in why and _NO_ARITHMETIC in why, (cell, why)
    # The grid is not vacuous: each class it asserts on is populated.
    assert disagreements > 2000 and agreements > 150 and dispatched > 20
    assert local_rule > 0 and relabelled_dispatch > 0


def test_legacy_table_is_complete_and_never_dispatches_what_the_policy_refused():
    """Sanity on the recorded literals themselves: one per key, a known word, and
    none of the policy-refused modes ever dispatched at eb49177."""
    assert len(_EB49177_VERDICTS) == len(_GRID_MODES) * 5 * len(_GRID_POLICIES)
    assert set(_EB49177_VERDICTS.values()) <= {
        Verdict.DISPATCH, Verdict.DISPATCH_SERIALLY, Verdict.REFUSE, Verdict.REFUSE_UNTIL_RESET,
        "RAISE"}
    for (mode, _fp, kind), verdict in _EB49177_VERDICTS.items():
        if kind != "none" and mode in ("metered_api", UNKNOWN):
            assert verdict == Verdict.REFUSE


@pytest.mark.parametrize(("stated", "fp_mode", "allowed", "at_eb49177"), [
    ("metered_api", "subscription", ("subscription", "local"), "REFUSE"),
    ("local", "subscription", ("subscription", "local"), "RAISE"),
    ("subscription", "local", ("subscription", "local"), "RAISE"),
    ("prepaid_existing", "subscription", ("subscription", "local"), "REFUSE"),
    ("metered_api", "local", ("subscription", "local"), "REFUSE"),
    ("subscription", "prepaid_existing", ("subscription", "local", "prepaid_existing"), "RAISE"),
])
def test_a_pool_relabelled_against_its_fingerprint_is_refused_without_a_manifest(
        stated, fp_mode, allowed, at_eb49177):
    """Pool and fingerprint disagree, no manifest bound, the policy allows both
    modes and authorises the pool: the stated mode must not win. `at_eb49177`
    is the verdict that commit gave for this row, produced by running it there
    (the same procedure as `_EB49177_VERDICTS`); a dispatch is never one of them."""
    assert at_eb49177 in (Verdict.REFUSE, "RAISE")
    policy = capacity.cost_policy_from({
        "authorised_pools": ["pool-a"],
        "modes": {mode: ("allow" if mode in allowed else "refuse") for mode in pm.BILLING_MODES},
    })
    verdict, why = _grid_outcome(lambda: _grid_gate(
        stated, fp_mode, policy, reserve=_ExplodingReserve(**_FULL_RESERVE)))
    assert verdict in (Verdict.REFUSE, "RAISE"), (verdict, why)


@pytest.mark.parametrize("shape", ["L-fresh100", "L-stale", "L-future", "L-unknown", "L-dup-a",
                                   "L-dup-b", "O-mode-UNKNOWN", "L-fresh0"])
def test_a_legacy_pool_with_a_fingerprint_and_no_manifest_keeps_the_unestablished_refusal(shape):
    """2.5-shaped pools (no billing mode) are hard denied under a policy whatever
    fingerprint they carry; only a bound manifest establishes their mode."""
    fresh = _dt.datetime.fromtimestamp(_NOW - 60, _dt.timezone.utc).isoformat()
    stale = _dt.datetime.fromtimestamp(_NOW - 7 * 86400, _dt.timezone.utc).isoformat()
    future = _dt.datetime.fromtimestamp(_NOW + 3600, _dt.timezone.utc).isoformat()
    pools = {
        "L-fresh100": _pool(pool_id="pool-a", remaining=100, kind=PoolKind.INDEPENDENT,
                            observed_at=fresh),
        "L-stale": _pool(pool_id="pool-a", remaining=100, kind=PoolKind.INDEPENDENT,
                         observed_at=stale),
        "L-future": _pool(pool_id="pool-a", remaining=100, kind=PoolKind.INDEPENDENT,
                          observed_at=future),
        "L-unknown": _pool(pool_id="pool-a", kind=PoolKind.INDEPENDENT, observed_at=fresh),
        # A duplicated pool id: two readings of one id, one fresh and one stale.
        "L-dup-a": _pool(pool_id="pool-a", remaining=100, kind=PoolKind.INDEPENDENT,
                         observed_at=fresh),
        "L-dup-b": _pool(pool_id="pool-a", remaining=100, kind=PoolKind.INDEPENDENT,
                         observed_at=stale),
        "O-mode-UNKNOWN": capacity.pool_from_observation(
            _quota_observation(_NOW - 60), pool_id="pool-a", kind=PoolKind.INDEPENDENT,
            window=WindowKind.ROLLING, window_name="rolling_5h"),
        "L-fresh0": _pool(pool_id="pool-a", remaining=0, kind=PoolKind.INDEPENDENT,
                          observed_at=fresh),
    }
    pool = pools[shape]
    assert pool.billing_mode == UNKNOWN
    reserve = Reserve(**_FULL_RESERVE)
    for fp_mode in pm.BILLING_MODES:
        dispatch = _cheap_dispatch(route_fingerprint=_grid_fingerprint(fp_mode))
        refused = capacity.gate(
            dispatch, pool, _ExplodingReserve(**_FULL_RESERVE), now=_NOW,
            cost_policy=_grid_policy("allow_routable"))
        assert refused.verdict == Verdict.REFUSE
        assert "is not established" in refused.why and _NO_ARITHMETIC in refused.why
        # The same refusal with a policy that declares a mode for the pool: a
        # declaration does not establish what the pool itself leaves UNKNOWN.
        declared = capacity.gate(
            dispatch, pool, _ExplodingReserve(**_FULL_RESERVE), now=_NOW,
            cost_policy=_grid_policy("allow_routable", declared=fp_mode if fp_mode != "metered_api"
                                     else None))
        assert declared.verdict == Verdict.REFUSE and "is not established" in declared.why
    # With the manifest bound the manifest governs: the arithmetic is reached.
    bound = capacity.gate(
        _cheap_dispatch(route_fingerprint=_grid_fingerprint("subscription")), pool, reserve,
        now=_NOW, cost_policy=_grid_policy("allow_routable"),
        manifest=_route_manifest())
    assert _NO_ARITHMETIC not in bound.why


@pytest.mark.parametrize("field,value", [
    ("billing_mode", "local"), ("provider_id", "other-plan"), ("pool_id", "pool-b")])
def test_a_pool_contradicted_by_its_fingerprint_raises_naming_the_field(field, value):
    pool = _deep_subscription_pool(**{"provider_id": "vendor-a-plan", field: value})
    dispatch = _cheap_dispatch(pool_id=pool.pool_id,
                               route_fingerprint=pm.fingerprint(_route_manifest(), environment={}))
    policy = _policy(authorised_pools=["pool-a", "pool-b"], modes={
        "subscription": "allow", "local": "allow", "prepaid_existing": "refuse",
        "metered_api": "refuse"})
    with pytest.raises(IntegrityError) as caught:
        capacity.gate(dispatch, pool, _ExplodingReserve(**_FULL_RESERVE), cost_policy=policy)
    rendered = caught.value.render()
    wanted = "billing_pool_id" if field == "pool_id" else field
    assert "different route" in rendered and f"{wanted} mismatch" in rendered


def test_the_authority_refusal_outranks_a_billing_mismatch():
    """Authority is asked first, then billing, then arithmetic."""
    dispatch = _cheap_dispatch(authority_class=AuthorityClass.CARRIES_AUTHORITY,
                               allowed_executor_class="the-coordinator",
                               allowed_fallback_routes=("anything-else",),
                               reroute_to="anything-else")
    pool = _pool(pool_id="pool-a", billing_mode="local", remaining=10_000, kind=PoolKind.INDEPENDENT)
    decision = capacity.gate(dispatch, pool, _ExplodingReserve(**_FULL_RESERVE),
                             cost_policy=_policy(), manifest=_route_manifest())
    assert decision.verdict == Verdict.REFUSE
    assert "semantic or product decision" in decision.why
    assert "mismatch" not in decision.why
    # Without the authority violation the same inputs are a billing refusal.
    billing = capacity.gate(_cheap_dispatch(), pool, _ExplodingReserve(**_FULL_RESERVE),
                            cost_policy=_policy(), manifest=_route_manifest())
    assert "billing_mode mismatch" in billing.why and _NO_ARITHMETIC in billing.why


@pytest.mark.parametrize("not_a_manifest", [object(), {"billing": {}}, "manifest.json"])
def test_the_gate_refuses_a_manifest_that_is_not_a_provider_manifest(not_a_manifest):
    with pytest.raises(IntegrityError) as caught:
        capacity.gate(_cheap_dispatch(), _deep_subscription_pool(), Reserve(**_FULL_RESERVE),
                      cost_policy=_policy(), manifest=not_a_manifest)
    assert "ProviderManifest" in caught.value.render()


def test_billing_mismatch_names_the_first_disagreement_in_its_stated_order():
    manifest = _route_manifest()
    fingerprint = pm.fingerprint(manifest, environment={})
    local = _grid_fingerprint("local")
    pool = _pool(pool_id="pool-a", billing_mode="subscription", provider_id="vendor-a-plan")

    assert capacity.billing_mismatch(pool, manifest=manifest, fingerprint=fingerprint,
                                     pool_modes={"pool-a": "subscription"}) is None
    assert capacity.billing_mismatch() is None
    # A pool that leaves its mode and provider UNKNOWN states nothing to compare.
    assert capacity.billing_mismatch(_pool(pool_id="pool-a"), manifest=manifest,
                                     fingerprint=fingerprint) is None

    def named(**kwargs):
        found = capacity.billing_mismatch(**kwargs)
        return None if found is None else (found.field, found.stated_by, found.declared_by)

    cases = [
        (dict(pool=dataclasses.replace(pool, billing_mode="local"), manifest=manifest),
         ("billing_mode", "capacity pool", "manifest")),
        (dict(pool=dataclasses.replace(pool, provider_id="other-plan"), manifest=manifest),
         ("provider_id", "capacity pool", "manifest")),
        (dict(pool=dataclasses.replace(pool, pool_id="pool-b"), manifest=manifest),
         ("billing_pool_id", "capacity pool", "manifest")),
        (dict(manifest=manifest, fingerprint=local),
         ("billing_mode", "manifest", "route fingerprint")),
        (dict(pool=pool, pool_modes={"pool-a": "local"}),
         ("billing_mode", "cost policy", "capacity pool")),
        (dict(manifest=manifest, pool_modes={"pool-a": "local"}),
         ("billing_mode", "cost policy", "manifest")),
        (dict(fingerprint=fingerprint, pool_modes={"pool-a": "local"}),
         ("billing_mode", "cost policy", "route fingerprint")),
        (dict(pool=dataclasses.replace(pool, billing_mode="local"), fingerprint=fingerprint),
         ("billing_mode", "capacity pool", "route fingerprint")),
        (dict(pool=dataclasses.replace(pool, provider_id="other-plan"), fingerprint=fingerprint),
         ("provider_id", "capacity pool", "route fingerprint")),
        (dict(pool=dataclasses.replace(pool, pool_id="pool-b"), fingerprint=fingerprint),
         ("billing_pool_id", "capacity pool", "route fingerprint")),
        # Without a pool the declaration is read by the authority's own pool id.
        (dict(pool_id="pool-a", pool_modes={"pool-a": "local"}, manifest=manifest),
         ("billing_mode", "cost policy", "manifest")),
    ]
    for kwargs, expected in cases:
        assert named(**kwargs) == expected, kwargs

    # Order: pool against manifest, before the manifest against the fingerprint,
    # before every mode against pool_modes, before the pool against the fingerprint.
    assert named(pool=dataclasses.replace(pool, billing_mode="local"), manifest=manifest,
                 fingerprint=local, pool_modes={"pool-a": "prepaid_existing"}) == (
        "billing_mode", "capacity pool", "manifest")
    assert named(pool=pool, manifest=manifest, fingerprint=local,
                 pool_modes={"pool-a": "prepaid_existing"}) == (
        "billing_mode", "manifest", "route fingerprint")
    assert named(pool=dataclasses.replace(pool, provider_id="other-plan"),
                 fingerprint=fingerprint, pool_modes={"pool-a": "local"}) == (
        "billing_mode", "cost policy", "capacity pool")


def test_grid_covers_fingerprint_only_no_policy_and_pool_id_swaps():
    """The fingerprint-only fallback, an absent policy, and pool id swaps."""
    reserve = Reserve(**_FULL_RESERVE)
    base = _route_manifest()
    fingerprint = pm.fingerprint(base, environment={})
    for policy_mode in (None, "subscription", "local"):
        policy = None if policy_mode is None else capacity.cost_policy_from({
            "authorised_pools": ["pool-a", "pool-b"],
            "modes": {"subscription": "allow", "local": "allow",
                      "prepaid_existing": "refuse", "metered_api": "refuse"},
            "pool_modes": {"pool-a": policy_mode},
        })
        pool = _pool(pool_id="pool-a", billing_mode="subscription", remaining=10_000,
                     kind=PoolKind.INDEPENDENT)
        dispatch = _cheap_dispatch(pool_id="pool-a", route_fingerprint=fingerprint)
        decision = capacity.gate(dispatch, pool, reserve, cost_policy=policy)
        if policy_mode == "local":
            assert decision.verdict == Verdict.REFUSE
            assert "billing_mode mismatch" in decision.why
        else:
            assert decision.verdict == Verdict.DISPATCH

    # A bound manifest is still validated with no policy; a stated mismatch
    # cannot enter ordinary arithmetic just because the policy was omitted.
    mismatch_pool = _pool(pool_id="pool-a", billing_mode="local", remaining=10_000,
                          kind=PoolKind.INDEPENDENT)
    mismatch = capacity.gate(_cheap_dispatch(), mismatch_pool, reserve,
                             manifest=base)
    assert mismatch.verdict == Verdict.REFUSE
    assert "billing_mode mismatch" in mismatch.why

    swapped_pool = _pool(pool_id="pool-b", billing_mode="subscription", remaining=10_000,
                         kind=PoolKind.INDEPENDENT)
    swapped = capacity.gate(_cheap_dispatch(pool_id="pool-b"), swapped_pool, reserve,
                             manifest=base)
    assert swapped.verdict == Verdict.REFUSE
    assert "billing_pool_id mismatch" in swapped.why


def test_a_local_route_with_a_live_metered_fact_is_refused_even_though_local_needs_no_proof():
    fingerprint = pm.fingerprint(_local_manifest(), environment={"VENDOR_A_API_KEY": "x"})
    assert fingerprint.metered_fallback_enabled is True
    decision = capacity.gate(
        _cheap_dispatch(route_fingerprint=fingerprint),
        _pool(pool_id="pool-a", remaining=100, kind=PoolKind.INDEPENDENT, billing_mode="local"),
        Reserve(**_FULL_RESERVE), cost_policy=_policy())
    assert decision.verdict == Verdict.REFUSE
    assert "billing safety refuses this exact route" in decision.why
    assert _NO_ARITHMETIC in decision.why


def test_a_billed_route_without_an_established_fingerprint_is_refused_before_the_arithmetic():
    decision = capacity.gate(_cheap_dispatch(), _deep_subscription_pool(),
                             Reserve(**_FULL_RESERVE), cost_policy=_policy())
    assert decision.verdict == Verdict.REFUSE
    assert "no established fingerprint" in decision.why and _NO_ARITHMETIC in decision.why
    assert "would remain" not in decision.why


@pytest.mark.parametrize("billing_overrides, environment, flag, expected", [
    ({"metered_fallback_enabled": True}, {}, "metered_fallback_enabled", True),
    ({"metered_fallback_enabled": None}, {}, "metered_fallback_enabled", UNKNOWN),
    ({}, None, "metered_fallback_enabled", UNKNOWN),
    ({"overage_enabled": None}, {}, "overage_enabled", UNKNOWN),
    ({"auto_topup_enabled": None}, {}, "auto_topup_enabled", UNKNOWN),
], ids=["declared true", "never claimed", "no environment read", "overage unknown",
        "auto topup unknown"])
def test_a_fingerprint_with_an_unestablished_fact_is_refused_whatever_the_window(
        billing_overrides, environment, flag, expected):
    """UNKNOWN is hard deny and True is worse; either way the route never
    reaches the arithmetic, on a window that could carry it."""
    fingerprint = pm.fingerprint(_route_manifest(**billing_overrides), environment=environment)
    assert getattr(fingerprint, flag) == expected
    decision = capacity.gate(
        _cheap_dispatch(route_fingerprint=fingerprint), _deep_subscription_pool(),
        Reserve(**_FULL_RESERVE), cost_policy=_policy())
    assert decision.verdict == Verdict.REFUSE
    assert "billing safety refuses this exact route" in decision.why
    assert _NO_ARITHMETIC in decision.why
    assert "would remain" not in decision.why


def test_a_poisoned_environment_cannot_turn_a_refusal_into_permission():
    """The exact poisoning O5 names: a pay-as-you-go credential NAME present
    beside an authorised subscription route. The fingerprint carries the fact,
    the gate refuses on it, and no value travels into any output."""
    secret = "value-that-must-not-print"
    fingerprint = pm.fingerprint(_route_manifest(), environment={"VENDOR_A_API_KEY": secret})
    assert fingerprint.metered_fallback_enabled is True
    decision = capacity.gate(
        _cheap_dispatch(route_fingerprint=fingerprint), _deep_subscription_pool(),
        Reserve(**_FULL_RESERVE), cost_policy=_policy())
    assert decision.verdict == Verdict.REFUSE and not decision.may_dispatch
    assert secret not in decision.render()

    # And poison cannot AUTHORISE either: an unauthorised pool stays refused
    # whatever the environment holds, for the pool's own reason.
    elsewhere = pm.fingerprint(
        _route_manifest(billing_pool_id="somebody-elses-pool"),
        environment={"VENDOR_A_API_KEY": secret})
    refused = capacity.gate(
        _cheap_dispatch(pool_id="somebody-elses-pool", route_fingerprint=elsewhere),
        _deep_subscription_pool(pool_id="somebody-elses-pool"),
        Reserve(**_FULL_RESERVE), cost_policy=_policy())
    assert refused.verdict == Verdict.REFUSE
    assert "not among the pools" in refused.why and _NO_ARITHMETIC in refused.why


def test_exhausted_quota_cannot_nominate_a_metered_alternative():
    """D32 invariant 4 as the gate meets it. The subscription window is spent,
    the coordinator reaches for the reroute it declared, and the alternative
    pool is metered with a window a thousand deep: the first decision is the
    arithmetic's own reset refusal (the route was authorised, the arithmetic
    ran), and the second — the metered alternative — is refused before any
    arithmetic, so it can never become the nomination."""
    dispatch = _dispatch(pool_id="pool-a", estimated_cost=500, result_consumption_cost=1,
                         allowed_fallback_routes=("independent-worker",),
                         reroute_to="independent-worker",
                         route_fingerprint=pm.fingerprint(_route_manifest(), environment={}))
    reserve = Reserve(**_FULL_RESERVE)
    spent = capacity.gate(dispatch, _deep_subscription_pool(remaining=10), reserve,
                          cost_policy=_policy())
    assert spent.verdict == Verdict.REFUSE_UNTIL_RESET

    metered = _pool(pool_id="pool-metered", remaining=1_000_000, kind=PoolKind.INDEPENDENT,
                    billing_mode="metered_api")
    nomination = capacity.gate(
        _dispatch(pool_id="pool-metered", estimated_cost=500, result_consumption_cost=1,
                  allowed_fallback_routes=("independent-worker",),
                  reroute_to="independent-worker"),
        metered, reserve, cost_policy=_policy(
            authorised_pools=["pool-a", "pool-metered"]))
    assert nomination.verdict == Verdict.REFUSE
    assert not nomination.may_dispatch
    assert nomination.outcome == capacity.DispatchOutcome.NOT_DISPATCHED
    assert "metered_api" in nomination.why and _NO_ARITHMETIC in nomination.why
    assert "1e+" not in nomination.why and "would remain" not in nomination.why


def test_exhausted_quota_lists_only_authorised_subscription_or_local_alternatives():
    """When the authorised subscription is exhausted, only an authorised
    subscription or local pool may be offered; other candidates are refused.
    An unbound local pool (no manifest, no fingerprint) is offered only when
    its mode is declared; otherwise its billing is unverifiable."""
    undeclared = capacity.gate(
        _cheap_dispatch(pool_id="pool-c"),
        _pool(pool_id="pool-c", remaining=100, billing_mode="local"), Reserve(**_FULL_RESERVE),
        cost_policy=_policy(authorised_pools=["pool-a", "pool-b", "pool-c"]),
    )
    assert undeclared.verdict == Verdict.REFUSE and "unverifiable" in undeclared.why
    assert undeclared.refusal_class == RefusalClass.BILLING_POLICY
    assert _NO_ARITHMETIC in undeclared.why
    policy = _policy(authorised_pools=["pool-a", "pool-b", "pool-c"],
                     pool_modes={"pool-c": "local"})
    reserve = Reserve(**_FULL_RESERVE)
    exhausted = capacity.gate(
        _cheap_dispatch(pool_id="pool-a", route_fingerprint=pm.fingerprint(
            _route_manifest(), environment={})),
        _pool(pool_id="pool-a", remaining=0, billing_mode="subscription"), reserve,
        cost_policy=policy,
    )
    assert exhausted.verdict == Verdict.REFUSE_UNTIL_RESET

    subscription = _route_manifest(billing_pool_id="pool-b")
    local = dataclasses.replace(
        _local_manifest(),
        billing=dataclasses.replace(_local_manifest().billing, billing_pool_id="pool-c"),
    )
    unauthorised = _route_manifest(billing_pool_id="pool-d")
    metered = _route_manifest(billing_pool_id="pool-e", billing_mode="metered_api")
    candidates = (
        ("pool-b", "subscription", pm.fingerprint(subscription, environment={})),
        ("pool-c", "local", None),
        ("pool-d", "subscription", pm.fingerprint(unauthorised, environment={})),
        ("pool-e", "metered_api", pm.fingerprint(metered, environment={})),
    )
    listed = []
    for pool_id, mode, fingerprint in candidates:
        decision = capacity.gate(
            _cheap_dispatch(pool_id=pool_id, route_fingerprint=fingerprint),
            _pool(pool_id=pool_id, remaining=100, billing_mode=mode), reserve,
            cost_policy=policy,
        )
        if decision.may_dispatch:
            listed.append((pool_id, mode))
        elif pool_id in ("pool-d", "pool-e"):
            assert decision.verdict == Verdict.REFUSE

    assert set(listed) <= {("pool-b", "subscription"), ("pool-c", "local")}
    assert {"pool-b", "pool-c"} <= {pool_id for pool_id, _ in listed}


def test_the_cost_policy_refusal_is_proven_to_precede_the_arithmetic_by_a_counting_oracle(
        monkeypatch):
    """A spy, not a sentence: a policy refusal reads `Reserve.total` ZERO
    times — not even the unknowns bookkeeping that used to sum it on denied
    routes — while the same inputs under an authorising policy (or no policy at
    all) reach it three times and more. If the precondition ever moved below
    the arithmetic, or the bookkeeping back above the precondition, this count
    would say so."""
    accesses = {"count": 0}
    real_total = capacity.Reserve.total.fget

    def counting(self):
        accesses["count"] += 1
        return real_total(self)

    monkeypatch.setattr(capacity.Reserve, "total", property(counting))

    fingerprint = pm.fingerprint(_route_manifest(), environment={})
    dispatch = _cheap_dispatch(route_fingerprint=fingerprint)
    pool = _deep_subscription_pool()
    reserve = Reserve(**_FULL_RESERVE)

    refused = capacity.gate(dispatch, pool, reserve,
                            cost_policy=_policy(authorised_pools=["some-other-pool"]))
    assert refused.verdict == Verdict.REFUSE and _NO_ARITHMETIC in refused.why
    assert accesses["count"] == 0, (
        "the cost-policy refusal read the reserve's total, which is arithmetic — summing the "
        "reserve on a route the sentence says no arithmetic was performed on"
    )

    permitted = capacity.gate(dispatch, pool, reserve, cost_policy=_policy())
    assert permitted.verdict == Verdict.DISPATCH
    assert accesses["count"] >= 3

    legacy = capacity.gate(dispatch, pool, reserve)
    assert legacy.verdict == Verdict.DISPATCH
    assert accesses["count"] >= 6


def test_a_denied_billing_route_refuses_without_any_capacity_analysis(monkeypatch):
    """The refusal has to be reachable by inputs that refuse to be analysed at
    all. The gate built its unknowns — summing the reserve through `declared`,
    ageing the reading through `from_record` — BEFORE the cost-policy
    precondition, so a denied metered route performed the very arithmetic its
    sentence says was not performed, and a reserve that cannot be totalled
    crashed the refusal instead of producing it."""
    observed_pool = Pool(
        pool_id="pool-metered", remaining=1_000_000, kind=PoolKind.INDEPENDENT,
        billing_mode="metered_api", observed_at=capacity._iso_utc(_NOW - 60),
        observation=_quota_observation(_NOW - 60).as_record())

    def detonating_total(self):
        raise AssertionError("the reserve was summed on a route the policy denies")

    def no_freshness_analysis(record):
        raise AssertionError("a reading was aged on a route the policy denies")

    monkeypatch.setattr(capacity.Reserve, "total", property(detonating_total))
    monkeypatch.setattr(resource_observation, "from_record", no_freshness_analysis)

    denied = capacity.gate(
        _cheap_dispatch(pool_id="pool-metered"), observed_pool,
        Reserve(**_FULL_RESERVE),
        cost_policy=_policy(authorised_pools=["pool-a", "pool-metered"]))
    assert denied.verdict == Verdict.REFUSE and not denied.may_dispatch
    assert "metered_api" in denied.why and _NO_ARITHMETIC in denied.why
    assert "would remain" not in denied.why
    assert denied.unknowns == (), "nothing was analysed, so nothing was left unestablished"

    # The bound: an authorised route on the same terms reaches the capacity
    # analysis the denial skipped — proven by that analysis being what answers.
    monkeypatch.undo()
    fingerprint = pm.fingerprint(_route_manifest(), environment={})
    authorised = capacity.gate(_cheap_dispatch(route_fingerprint=fingerprint),
                               _deep_subscription_pool(), Reserve(**_FULL_RESERVE),
                               cost_policy=_policy())
    assert authorised.verdict == Verdict.DISPATCH
    assert "would remain" in authorised.why


def test_a_fingerprint_proved_about_another_pool_does_not_clear_this_one():
    """A caller defect, refused loudly like the pool-id mismatch at the top of
    the gate: a proof about pool-a answers nothing about pool-b."""
    fingerprint = pm.fingerprint(_route_manifest(), environment={})
    with pytest.raises(IntegrityError) as caught:
        capacity.gate(
            _cheap_dispatch(pool_id="pool-b", route_fingerprint=fingerprint),
            _deep_subscription_pool(pool_id="pool-b"),
            Reserve(**_FULL_RESERVE),
            cost_policy=_policy(authorised_pools=["pool-a", "pool-b"]))
    assert "different route" in caught.value.render()


def test_a_fingerprint_shaped_object_that_is_not_a_proof_is_refused_loudly():
    with pytest.raises(IntegrityError) as caught:
        capacity.gate(_cheap_dispatch(route_fingerprint=object()), _deep_subscription_pool(),
                      Reserve(**_FULL_RESERVE), cost_policy=_policy())
    assert "RouteFingerprint" in caught.value.render()


# --- the cost policy's own vocabulary ------------------------------------------


def test_a_policy_that_names_no_mode_refuses_every_mode_by_material_default():
    policy = capacity.cost_policy_from({"authorised_pools": ["pool-a"], "modes": {}})
    assert set(policy.mode_dispositions) == set(pm.BILLING_MODES)
    assert not any(policy.allows_mode(mode) for mode in pm.BILLING_MODES)

    bare = capacity.CostPolicy()
    assert bare.authorised_pools == () and not bare.allows_mode("subscription")


@pytest.mark.parametrize("bad", [
    None,
    "subscription only",
    ["pool-a"],
    {},
    {"modes": {"subscription": "allow"}},
    {"authorised_pools": []},
    {"authorised_pools": ["pool-a"], "modes": {"subscription": "allow"}, "reserve": 5},
    {"authorised_pools": ["pool-a"], "modes": {"subscription": "maybe"}},
    {"authorised_pools": ["pool-a"], "modes": {"barter": "allow"}},
    {"authorised_pools": ["pool-a"], "modes": {"metered_api": "allow"}},
    {"authorised_pools": "pool-a", "modes": {}},
    {"authorised_pools": [7], "modes": {}},
    {"authorised_pools": ["Pool A"], "modes": {}},
    {"authorised_pools": ["pool-a", "pool-a"], "modes": {}},
    {"authorised_pools": ["pool-a"], "modes": ["subscription"]},
], ids=["bare key", "scalar", "list", "empty", "no pools", "no modes", "unknown field",
        "unknown disposition", "unknown mode", "metered allowed", "pools scalar",
        "pool not a string", "pool not a slug", "pool twice", "modes not a mapping"])
def test_the_cost_policy_parser_refuses_what_it_cannot_read_exactly(bad):
    """No path through the parser turns 'could not read the policy' into 'no
    policy', because a gate handed no policy runs the 2.5 arithmetic on routes
    nobody authorised."""
    with pytest.raises(IntegrityError):
        capacity.cost_policy_from(bad)


def test_metered_api_can_never_be_allowed_by_a_policy():
    """Pinned twice, at the parse and at the object, so neither half can grow
    the permission the other refuses."""
    with pytest.raises(IntegrityError, match="never"):
        capacity.cost_policy_from({"authorised_pools": [], "modes": {"metered_api": "allow"}})
    with pytest.raises(IntegrityError):
        capacity.CostPolicy(authorised_pools=(), mode_dispositions={
            **{mode: capacity.REFUSE_MODE for mode in pm.BILLING_MODES},
            "metered_api": capacity.ALLOW})


def test_refusal_classes_cover_authority_and_preserve_why():
    cases = [
        (_dispatch(authority_class=AuthorityClass.CARRIES_AUTHORITY,
                   allowed_executor_class="a", reroute_to="b"), "Authority attaches to the TASK"),
        (_dispatch(allowed_executor_class="a", reroute_to="b"), "nobody recorded"),
    ]
    for dispatch, phrase in cases:
        decision = capacity.gate(dispatch, _pool(remaining=100),
                                 Reserve(coordinator=1, result_consumption=1, repair_and_audit=1))
        assert decision.verdict == Verdict.REFUSE
        assert decision.refusal_class == RefusalClass.AUTHORITY
        assert phrase in decision.why


def test_refusal_class_billing_policy_preserves_why():
    decision = capacity.gate(_dispatch(), _pool(billing_mode="metered_api", remaining=100),
                             Reserve(), cost_policy=_policy())
    assert decision.verdict == Verdict.REFUSE
    assert decision.refusal_class == RefusalClass.BILLING_POLICY
    assert "metered target is refused" in decision.why


@pytest.mark.parametrize("cause", [
    "unknown mode", "metered", "mode not allowed", "pool not authorised",
    "missing fingerprint", "unroutable fingerprint",
])
def test_each_cost_policy_refusal_site_is_billing_policy_through_gate(cause):
    fingerprint = None
    policy = _policy()
    pool_id = "pool-a"
    mode = "subscription"
    if cause == "unknown mode":
        mode = UNKNOWN
    elif cause == "metered":
        pool_id, mode = "pool-metered", "metered_api"
        policy = _policy(authorised_pools=["pool-a", "pool-metered"])
    elif cause == "mode not allowed":
        mode = "prepaid_existing"
    elif cause == "pool not authorised":
        pool_id = "pool-other"
    elif cause == "unroutable fingerprint":
        fingerprint = pm.fingerprint(
            _route_manifest(metered_fallback_enabled=True),
            environment={"VENDOR_A_API_KEY": "present"})
    dispatch = _cheap_dispatch(pool_id=pool_id, route_fingerprint=fingerprint)
    decision = capacity.gate(
        dispatch, _pool(pool_id=pool_id, billing_mode=mode, remaining=10_000),
        Reserve(**_FULL_RESERVE), cost_policy=policy)
    assert decision.verdict == Verdict.REFUSE
    assert decision.refusal_class == RefusalClass.BILLING_POLICY
    assert _NO_ARITHMETIC in decision.why


@pytest.mark.parametrize("with_policy", [True, False])
def test_billing_consistency_refusals_are_billing_policy(with_policy):
    unverifiable = capacity.gate(
        _cheap_dispatch(),
        _pool(pool_id="pool-a", remaining=100, kind=PoolKind.INDEPENDENT, billing_mode="local"),
        Reserve(**_FULL_RESERVE), cost_policy=_policy() if with_policy else None)
    assert unverifiable.verdict == Verdict.REFUSE and "unverifiable" in unverifiable.why
    assert unverifiable.refusal_class == RefusalClass.BILLING_POLICY
    assert _NO_ARITHMETIC in unverifiable.why
    if with_policy:
        mismatch = capacity.gate(
            _cheap_dispatch(),
            _pool(pool_id="pool-a", remaining=100, kind=PoolKind.INDEPENDENT, billing_mode="local"),
            Reserve(**_FULL_RESERVE), cost_policy=_policy(pool_modes={"pool-a": "subscription"}))
        assert mismatch.verdict == Verdict.REFUSE and "billing_mode mismatch" in mismatch.why
        assert mismatch.refusal_class == RefusalClass.BILLING_POLICY


def test_refusal_class_provider_exhausted_preserves_why():
    decision = capacity.gate(_dispatch(estimated_cost=2), _pool(remaining=1),
                             Reserve(coordinator=0, result_consumption=0, repair_and_audit=0))
    assert decision.verdict == Verdict.REFUSE_UNTIL_RESET
    assert decision.refusal_class == RefusalClass.PROVIDER_EXHAUSTED
    assert "issuing it is how three of eight workers came back with nothing" in decision.why
    assert decision.render().endswith("  refusal class: PROVIDER_EXHAUSTED")


def test_refusal_class_declared_reserve_preserves_why():
    decision = capacity.gate(_dispatch(estimated_cost=8), _pool(remaining=10),
                             Reserve(coordinator=1, result_consumption=1, repair_and_audit=1))
    assert decision.verdict == Verdict.REFUSE
    assert decision.refusal_class == RefusalClass.DECLARED_RESERVE
    assert "would remain against a declared reserve" in decision.why


def test_refusal_class_result_unaffordable_preserves_why():
    decision = capacity.gate(_dispatch(estimated_cost=1, result_consumption_cost=8),
                             _pool(remaining=10),
                             Reserve(coordinator=2, result_consumption=1, repair_and_audit=1))
    assert decision.verdict == Verdict.REFUSE
    assert decision.refusal_class == RefusalClass.RESULT_UNAFFORDABLE
    assert "the result could not be read and verified" in decision.why


def test_refusal_class_admission_preserves_why():
    decision = capacity.gate(_dispatch(), _pool(remaining=UNKNOWN, active_workers=1), Reserve())
    assert decision.verdict == Verdict.REFUSE
    assert decision.refusal_class == RefusalClass.ADMISSION
    assert "Fanning out on a window nobody can measure" in decision.why


def test_refusal_class_escalation_preserves_why():
    decision = capacity.wait_or_spend(_dispatch(), _pool())
    assert decision.verdict == Verdict.ESCALATE_ROW_15
    assert decision.refusal_class == RefusalClass.ESCALATION
    assert "is row 15 and is not automated here" in decision.why


def test_decision_refusal_class_invariant_and_render_compatibility():
    from capacity import Decision
    dispatch = Decision("t1", Verdict.DISPATCH, "1 units would remain, above the declared reserve of 0",
                        pool_id="p1")
    assert dispatch.render() == (
        "dispatch t1 on pool p1: DISPATCH\n"
        "  1 units would remain, above the declared reserve of 0\n"
        "  outcome so far: IN_FLIGHT")
    refused = Decision("t1", Verdict.REFUSE, "no", pool_id="p1",
                       refusal_class=RefusalClass.AUTHORITY)
    assert refused.render().endswith("  refusal class: AUTHORITY")
    for args in [("t", Verdict.REFUSE, "no"),
                 ("t", Verdict.DISPATCH, "yes", "", (), None, RefusalClass.AUTHORITY),
                 ("t", Verdict.REFUSE, "no", "", (), None, "OTHER")]:
        with pytest.raises(IntegrityError):
            Decision(*args)


def test_refusal_class_grid_invariant():
    from itertools import product
    policies = (None, _policy(), _policy(modes={}))
    for authority, reroute, policy, known, declared, cost, active, kind in product(
            AuthorityClass.ALL, (False, True), policies, (False, True), (False, True),
            (UNKNOWN, 1), (0, 1), PoolKind.ALL):
        dispatch = _dispatch(authority_class=authority,
                             allowed_executor_class="worker",
                             allowed_fallback_routes=(),
                             reroute_to="other" if reroute else None,
                             estimated_cost=cost)
        pool = _pool(remaining=10 if known else UNKNOWN, active_workers=active, kind=kind)
        reserve = (Reserve(coordinator=1, result_consumption=1, repair_and_audit=1)
                   if declared else Reserve())
        decision = capacity.gate(dispatch, pool, reserve, cost_policy=policy)
        assert decision.may_dispatch == (decision.refusal_class is None)
        if not decision.may_dispatch:
            if decision.verdict in (Verdict.DISPATCH, Verdict.DISPATCH_SERIALLY):
                expected_class = None
            elif "Authority attaches to the TASK" in decision.why or "nobody recorded" in decision.why:
                expected_class = RefusalClass.AUTHORITY
            elif _NO_ARITHMETIC in decision.why:
                expected_class = RefusalClass.BILLING_POLICY
            elif "the pool holds" in decision.why:
                expected_class = RefusalClass.PROVIDER_EXHAUSTED
            elif "would remain against a declared reserve" in decision.why:
                expected_class = RefusalClass.DECLARED_RESERVE
            elif "the result could not be read and verified" in decision.why:
                expected_class = RefusalClass.RESULT_UNAFFORDABLE
            elif "Fanning out on a window nobody can measure" in decision.why:
                expected_class = RefusalClass.ADMISSION
            else:
                raise AssertionError(f"unmapped refusal scenario: {decision.why}")
            assert decision.refusal_class == expected_class


def test_an_omitted_mode_is_materialised_as_refused_and_readable():
    policy = _policy(modes={"subscription": "allow", "metered_api": "refuse"})
    assert policy.mode_dispositions["local"] == capacity.REFUSE_MODE
    assert policy.mode_dispositions["prepaid_existing"] == capacity.REFUSE_MODE
    assert policy.allows_mode("subscription") and not policy.allows_mode("local")


# --- a clock no calendar holds, and the pool's own window ----------------------
#
# `math.isfinite` raises `OverflowError` on an integer of 400 digits and
# `datetime.fromtimestamp` raises it on `1e20`: both were finite numbers to the
# clock guard and interpreter errors one line later.


@pytest.mark.parametrize("clock", [10 ** 400, -(10 ** 400), 1e20, -1e20, 253402300800],
                         ids=["huge int", "huge negative int", "1e20", "-1e20", "year 10000"])
def test_a_clock_past_every_calendar_is_a_named_refusal_not_an_overflow(clock):
    legacy = _pool(remaining=100, kind=PoolKind.INDEPENDENT,
                   observed_at=capacity._iso_utc(_NOW - 60))
    observed = capacity.pool_from_observation(
        _quota_observation(_NOW - 60), pool_id="p1", kind=PoolKind.INDEPENDENT,
        window=WindowKind.ROLLING, window_name="rolling_5h")
    for pool in (legacy, observed):
        with pytest.raises(IntegrityError) as caught:
            capacity.gate(_dispatch(estimated_cost=1, result_consumption_cost=1), pool,
                          Reserve(coordinator=1, result_consumption=1, repair_and_audit=1),
                          now=clock)
        rendered = caught.value.render()
        assert "finite number of epoch seconds" in rendered
        assert len(rendered) < 1000, "the refusal echoed the number it refused"


def test_a_pool_whose_own_window_is_unavailable_is_unavailable_however_fresh_its_sibling():
    observation = _quota_observation(_NOW - 60, windows=[
        {"name": "rolling_5h", "availability": "UNAVAILABLE"},
        {"name": "weekly", "used_percentage": 20}])
    own = capacity.pool_from_observation(
        observation, pool_id="p1", kind=PoolKind.INDEPENDENT, window=WindowKind.ROLLING,
        window_name="rolling_5h")
    sibling = capacity.pool_from_observation(
        observation, pool_id="p1", kind=PoolKind.INDEPENDENT, window=WindowKind.WEEKLY,
        window_name="weekly")
    assert own.window_name == "rolling_5h"
    assert own.freshness(_NOW) == "UNAVAILABLE"
    assert sibling.freshness(_NOW) == "FRESH"
    # Stale does not outrank it: the source's statement about the window is
    # the first thing the verdict reports, as it is for a wholly unexposed source.
    assert own.freshness(_NOW + 10 ** 6) == "UNAVAILABLE"
    assert sibling.freshness(_NOW + 10 ** 6) == "STALE"


def test_a_pool_without_a_window_name_is_judged_by_its_observation_as_a_whole():
    observation = _quota_observation(_NOW - 60, windows=[
        {"name": "rolling_5h", "availability": "UNAVAILABLE"},
        {"name": "weekly", "used_percentage": 20}])
    unnamed = Pool(pool_id="p1", observation=observation.as_record())
    assert unnamed.window_name is None
    assert unnamed.freshness(_NOW) == "FRESH"


def test_a_window_name_the_observation_does_not_carry_reads_unavailable():
    carried = _quota_observation(_NOW - 60)
    elsewhere = Pool(pool_id="p1", observation=carried.as_record(), window_name="monthly")
    assert elsewhere.freshness(_NOW) == "UNAVAILABLE"


@pytest.mark.parametrize("bad", ["", "   ", 5, ["rolling_5h"]], ids=["empty", "blank", "int", "list"])
def test_a_window_name_is_a_non_blank_string_or_absent(bad):
    with pytest.raises(IntegrityError):
        Pool(pool_id="p1", window_name=bad)


def test_a_window_name_survives_the_round_trip_a_writer_and_a_reader_perform():
    pool = capacity.pool_from_observation(
        _quota_observation(_NOW - 60), pool_id="p1", kind=PoolKind.INDEPENDENT,
        window=WindowKind.ROLLING, window_name="rolling_5h")
    assert Pool(**dataclasses.asdict(pool)) == pool


def test_gate_treats_an_observation_moment_no_float_holds_as_unknown_not_a_traceback():
    record = _quota_observation(_NOW - 60).as_record()
    record["observed_at"] = int("1" + "0" * 400)
    pool = Pool(pool_id="p1", kind=PoolKind.INDEPENDENT, window=WindowKind.ROLLING,
                remaining=37.5, observed_at="2026-09-10T00:25:40Z", observation=record)
    assert pool.freshness(_NOW) == "UNKNOWN"
    decision = capacity.gate(
        _dispatch(estimated_cost=1, result_consumption_cost=1), pool,
        Reserve(coordinator=1, result_consumption=1, repair_and_audit=1), now=_NOW)
    assert decision.verdict == Verdict.DISPATCH_SERIALLY
    assert any("UNKNOWN" in unknown for unknown in decision.unknowns)


def test_gate_and_pool_agree_on_an_unavailable_own_window():
    """The gate judged the observation as a whole, so for a pool whose own
    window is UNAVAILABLE it named nothing about that window while the report
    and `check` said UNAVAILABLE."""
    observation = _quota_observation(_NOW - 60, windows=[
        {"name": "rolling_5h", "availability": "UNAVAILABLE"},
        {"name": "weekly", "used_percentage": 20}])
    pool = capacity.pool_from_observation(
        observation, pool_id="p1", kind=PoolKind.INDEPENDENT, window=WindowKind.ROLLING,
        window_name="rolling_5h")
    decision = capacity.gate(
        _dispatch(estimated_cost=1, result_consumption_cost=1), pool,
        Reserve(coordinator=1, result_consumption=1, repair_and_audit=1), now=_NOW)
    stated = [unknown for unknown in decision.unknowns if "observation is" in unknown]
    assert len(stated) == 1
    assert "is UNAVAILABLE at its source's horizon" in stated[0]
    assert "rolling_5h" in stated[0] and "is not exposed by this source" in stated[0]
    assert "no window is exposed" not in stated[0]
    # The sibling window of the same observation is an ordinary reading.
    sibling = capacity.pool_from_observation(
        observation, pool_id="p1", kind=PoolKind.INDEPENDENT, window=WindowKind.WEEKLY,
        window_name="weekly")
    clean = capacity.gate(
        _dispatch(estimated_cost=1, result_consumption_cost=1), sibling,
        Reserve(coordinator=1, result_consumption=1, repair_and_audit=1), now=_NOW)
    assert not any("observation is" in unknown for unknown in clean.unknowns)


@pytest.mark.parametrize("clock", [10 ** 5000, -(10 ** 5000)], ids=["huge int", "huge negative int"])
def test_a_clock_beyond_the_integer_text_limit_is_still_a_named_refusal(clock):
    """`repr` of an integer past 4300 digits raises `ValueError`, so the refusal
    that echoes a bounded `found` must not take a `repr` of the number."""
    pool = _pool(remaining=100, kind=PoolKind.INDEPENDENT,
                 observed_at=capacity._iso_utc(_NOW - 60))
    with pytest.raises(IntegrityError) as caught:
        capacity.gate(_dispatch(estimated_cost=1, result_consumption_cost=1), pool,
                      Reserve(coordinator=1, result_consumption=1, repair_and_audit=1), now=clock)
    rendered = caught.value.render()
    assert "finite number of epoch seconds" in rendered and len(rendered) < 1000
