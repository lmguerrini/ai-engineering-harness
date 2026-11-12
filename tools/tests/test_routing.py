"""Three questions that were one question, kept apart under attack.

Every test here is an attempt to route to something the evidence does not
support, or to be refused something the evidence does support. Both directions,
because a gate that refuses everything is as useless as one that refuses nothing
— and an independent reading of the design found the first version failing in
exactly that direction.
"""

import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

import capacity
import provider_manifest
import provider_state
import routing
from backend_contract import TaskClassGrade
from qualification import UNKNOWN, ConfigurationIdentity, Prior
from routing import (
    AVAILABLE,
    CRITICAL,
    PROBE,
    ROUTINE,
    UNAVAILABLE,
    AvailabilityObservation,
    Candidate,
    Derivation,
    Role,
    RoutingError,
    availability_for,
    design_audit_route,
    disposition_of,
    eligibility,
    independence_problems,
)

IDENTITY = ConfigurationIdentity(
    surface="a-surface", family="a-family", client="a-client", model_observed="a-model",
    effort="high", isolation="read-only", network="none",
    authentication_class="subscription", identity_method="execution_surface_turn_record",
    build="1.0.0",
)
OTHER = replace(IDENTITY, model_observed="another-model")


def _candidate(identity=IDENTITY, *, grade="confirmed", validated=2, availability=AVAILABLE,
               task_class="T", producer="p", session=None, provider="v", prior=None,
               contradicted=0):
    # THE SESSION DEFAULTS PER PRODUCER, not to one shared string. Every
    # candidate carried the same session IDENTIFIER, which says they all ran in
    # the same session — so once the router began comparing seated readers
    # against each other rather than only against the subject, two genuinely
    # independent candidates were correctly refused and the FIXTURE was what was
    # wrong. A fixture that says two readings share a session is testing that
    # case whether or not it meant to.
    return Candidate(
        identity=identity,
        task_class=task_class,
        grade=TaskClassGrade(task_class, grade, observations=validated + contradicted,
                             validated=validated, contradicted=contradicted),
        availability=availability,
        prior=prior,
        derivation=Derivation(producer=producer, session=session or f"session-of-{producer}",
                              provider=provider,
                              surface=identity.surface),
    )


def test_a_new_family_with_a_safe_billing_route_stays_unprobed_for_routine_work():
    """Billing safety does not qualify a newly registered configuration."""
    third_family = replace(IDENTITY, family="family-third")
    candidate = _candidate(third_family, grade="unprobed", validated=0)

    assert routing.disposition_with_routability(
        provider_manifest.ROUTABLE, candidate.availability, candidate.grade.grade,
    ) == "UNPROBED"
    assert not eligibility(
        candidate, purpose=ROUTINE, routability=provider_manifest.ROUTABLE,
    ).allowed
    assert eligibility(
        candidate, purpose=PROBE, routability=provider_manifest.ROUTABLE,
    ).allowed


def test_a_new_family_with_a_not_routable_billing_route_is_refused_for_every_purpose():
    """The same unprobed configuration cannot use an unsafe route, even for PROBE."""
    third_family = replace(IDENTITY, family="family-third")
    candidate = _candidate(third_family, grade="unprobed", validated=0)

    for purpose in routing.PURPOSES:
        assert routing.disposition_with_routability(
            routing.NOT_ROUTABLE_UNAUTHORISED, candidate.availability, candidate.grade.grade,
        ) == routing.NOT_ROUTABLE_UNAUTHORISED
        verdict = eligibility(
            candidate, purpose=purpose, routability=routing.NOT_ROUTABLE_UNAUTHORISED,
        )
        assert not verdict.allowed, purpose
        assert any("billing safety refuses this route" in r for r in verdict.reasons), (purpose, verdict.reasons)


def test_a_new_family_is_routine_eligible_only_with_confirmed_grade_and_availability():
    """A safe route, confirmed task grade and observed availability are all required."""
    third_family = replace(IDENTITY, family="family-third")
    candidate = _candidate(third_family, grade="confirmed", validated=2,
                           availability=AVAILABLE)

    assert routing.disposition_with_routability(
        provider_manifest.ROUTABLE, candidate.availability, candidate.grade.grade,
    ) == "QUALIFIED"
    assert eligibility(
        candidate, purpose=ROUTINE, routability=provider_manifest.ROUTABLE,
    ).allowed
    assert not eligibility(
        replace(candidate, availability=UNKNOWN), purpose=ROUTINE,
        routability=provider_manifest.ROUTABLE,
    ).allowed


SUBJECT = Derivation(producer="the-implementer", session="the-session", provider="vendor-a",
                     surface="a-surface")


# --- O5: discovery is not availability, in both directions -------------------


def test_discovery_is_not_availability_a_refused_dispatch_is_ineligible():
    refused = _candidate(availability=UNAVAILABLE)
    verdict = eligibility(refused, purpose=ROUTINE)
    assert not verdict.allowed
    assert any("observed to be refused" in reason for reason in verdict.reasons)
    assert refused.disposition == UNAVAILABLE, (
        "a configuration that cannot start must never read as qualified, however strong its "
        "evidence"
    )


def test_discovery_is_not_availability_absence_from_a_document_refuses_nothing():
    """The direction an independent reader found the first design failing.

    A configuration with a completed run is available. It stays available when
    it is missing from a discovery document, because the document is a client's
    catalogue and the run is what happened.
    """
    ran = AvailabilityObservation(
        identity=IDENTITY, preconditions=frozenset({"stdin=closed"}), state=AVAILABLE,
        observed_at="2026-09-05", build="1.0.0", detail="completed",
    )
    state, notes = availability_for(IDENTITY, {"stdin=closed"}, [ran], build="1.0.0")
    assert state == AVAILABLE
    candidate = Candidate(identity=IDENTITY, task_class="T",
                          grade=TaskClassGrade("T", "confirmed", 2, 2),
                          availability=state, discovered=False)
    assert eligibility(candidate, purpose=ROUTINE).allowed, (
        "a currently-running configuration was refused for being absent from a catalogue"
    )
    assert candidate.disposition == "QUALIFIED"


def test_discovery_membership_alone_leaves_availability_unknown():
    state, notes = availability_for(IDENTITY, set(), [], build="1.0.0")
    assert state == UNKNOWN
    assert any("Discovery membership is not an answer" in note for note in notes)


# --- preconditions: the pair the shipped log holds ---------------------------


def test_a_dispatch_that_never_started_is_not_answered_by_one_that_did():
    """Rows 37 and 38 of the shipped log: one configuration, two preconditions,
    one never started and the other validated."""
    started = AvailabilityObservation(
        identity=IDENTITY, preconditions=frozenset({"stdin=/dev/null"}), state=AVAILABLE,
        observed_at="2026-09-03", build="1.0.0")
    hung = AvailabilityObservation(
        identity=IDENTITY, preconditions=frozenset({"stdin=INHERITED"}), state=UNAVAILABLE,
        observed_at="2026-09-03", build="1.0.0", detail="never started")

    assert availability_for(IDENTITY, {"stdin=/dev/null"}, [started, hung],
                            build="1.0.0")[0] == AVAILABLE
    assert availability_for(IDENTITY, {"stdin=INHERITED"}, [started, hung],
                            build="1.0.0")[0] == UNAVAILABLE, (
        "the successful precondition answered for the one that hangs"
    )


def test_a_refusal_outranks_a_success_recorded_on_the_same_day():
    # BOTH observations name the client they ran on, because an observation that
    # does not is no longer an answer about any client. Written out here rather
    # than defaulted: the fixture's job is to isolate the tie-break, and a
    # fixture that also leaves the build unknown tests two things at once.
    good = AvailabilityObservation(identity=IDENTITY, state=AVAILABLE, observed_at="2026-09-05",
                                   build=IDENTITY.build)
    bad = AvailabilityObservation(identity=IDENTITY, state=UNAVAILABLE, observed_at="2026-09-05",
                                  build=IDENTITY.build)
    assert availability_for(IDENTITY, set(), [good, bad])[0] == UNAVAILABLE
    assert availability_for(IDENTITY, set(), [bad, good])[0] == UNAVAILABLE


def test_an_observation_on_a_different_client_is_reported_and_does_not_answer():
    """The measured case: one client ran a model the other refused."""
    elsewhere = AvailabilityObservation(
        identity=IDENTITY, state=AVAILABLE, observed_at="2026-09-05", build="0.149.0")
    state, notes = availability_for(IDENTITY, set(), [elsewhere], build="0.153.3")
    assert state == UNKNOWN
    assert any("does not answer" in note for note in notes)


def test_an_availability_state_outside_the_three_is_refused():
    with pytest.raises(RoutingError):
        AvailabilityObservation(identity=IDENTITY, state="PROBABLY")


# --- O6: independence is derivation, not configuration -----------------------


def test_independence_the_producer_is_refused_even_at_another_task_class():
    """Key equality is the wrong test in this direction: the producer's key
    changes the moment the task class does."""
    itself = Derivation(producer="the-implementer", session="another-session",
                        provider="vendor-a", surface="a-surface")
    problems = independence_problems(itself, SUBJECT)
    assert problems and any("never closes its own finding" in p for p in problems)


def test_independence_a_fresh_session_with_an_identical_configuration_is_not_refused():
    """And wrong in this direction too: two fresh blind sessions have the same
    key, which is exactly what a same-family primary audit is."""
    fresh = Derivation(producer="another-worker", session="a-fresh-session",
                       provider="vendor-a", surface="a-surface")
    assert independence_problems(fresh, SUBJECT) == ()


def test_independence_the_producers_own_session_is_refused():
    same_session = Derivation(producer="another-worker", session="the-session",
                              provider="vendor-a", surface="a-surface")
    problems = independence_problems(same_session, SUBJECT)
    assert any("fresh context, not a fresh instruction" in p for p in problems)


def test_independence_a_same_provider_pair_is_refused_for_a_cross_provider_leg():
    same_provider = Derivation(producer="another-worker", session="fresh",
                               provider="vendor-a", surface="a-surface")
    assert independence_problems(same_provider, SUBJECT) == ()
    problems = independence_problems(same_provider, SUBJECT, require_distinct_provider=True)
    # VENDOR, not provider (D30): `provider` is read only as `vendor`'s alias
    # when the latter was never recorded, which is exactly this fixture's shape.
    assert any("one vendor's reading" in p for p in problems)


def test_independence_fails_closed_when_a_producer_is_not_recorded():
    anonymous = Derivation(producer=UNKNOWN, session="fresh", provider="vendor-b")
    problems = independence_problems(anonymous, SUBJECT)
    assert any("not a different one" in p for p in problems)


# --- eligibility by purpose --------------------------------------------------


def test_a_critical_leg_needs_a_confirmed_configuration_and_names_its_hitl_rows():
    thin = _candidate(grade="provisional", validated=1)
    verdict = eligibility(thin, purpose=CRITICAL)
    assert not verdict.allowed
    assert any("rows 12 and 16" in reason for reason in verdict.reasons)
    assert any("never authorization" in reason for reason in verdict.reasons)


def test_an_unprobed_configuration_takes_work_only_as_a_declared_probe():
    unprobed = _candidate(grade="unprobed", validated=0)
    assert not eligibility(unprobed, purpose=ROUTINE).allowed
    assert not eligibility(unprobed, purpose=CRITICAL).allowed
    assert eligibility(unprobed, purpose=PROBE).allowed


def test_a_contradicted_configuration_is_refused_for_every_purpose():
    against = _candidate(grade="contradicted", validated=2, contradicted=1)
    for purpose in routing.PURPOSES:
        verdict = eligibility(against, purpose=purpose)
        assert not verdict.allowed, f"{purpose} accepted a contradicted configuration"
        assert any("not absence of evidence" in reason for reason in verdict.reasons)


def test_an_incomplete_identity_is_refused_for_every_purpose():
    blank = _candidate(identity=replace(IDENTITY, model_observed=UNKNOWN),
                       grade="unprobed", validated=0)
    for purpose in routing.PURPOSES:
        assert not eligibility(blank, purpose=purpose).allowed


def test_an_unrecognised_purpose_is_refused_rather_than_read_leniently():
    with pytest.raises(RoutingError) as caught:
        eligibility(_candidate(), purpose="probably-fine")
    assert "not a small one" in str(caught.value)


# --- O10: an advisory prior never ranks --------------------------------------


def test_advisory_never_ranks_a_candidate_or_breaks_a_tie():
    """Two candidates identical in their own evidence, one carrying a strong
    family prior. The prior must change nothing about the order."""
    strong_prior = Prior(family="a-family", task_class="T",
                         grade=TaskClassGrade("T", "confirmed", 15, 15),
                         because="family history")
    with_prior = _candidate(identity=IDENTITY, grade="provisional", validated=1,
                            prior=strong_prior, producer="w1")
    without = _candidate(identity=OTHER, grade="provisional", validated=1, producer="w2")

    assert routing._rank(with_prior) == routing._rank(without), (
        "the prior entered the ranking key"
    )

    # AND THE SELECTION ITSELF, in both orders. Asserting only that somebody was
    # selected passes against a sort that reads the prior — an independent reader
    # added `pair[0].prior.grade.validated` as a tiebreak, changed which model
    # the route picked, and all of the new tests still passed.
    def selected(pool):
        report = design_audit_route(pool, task_class="T", subject=SUBJECT,
                                    roles=(Role("SEAT"),))
        chosen = report.seats[0]["candidate"]
        return chosen.identity.model_observed if chosen else None

    for pool in ([with_prior, without], [without, with_prior]):
        stripped = [replace(candidate, prior=None) for candidate in pool]
        assert selected(pool) == selected(stripped), (
            "adding a family prior changed which candidate was selected"
        )
        louder = [replace(candidate, prior=Prior(
            family="a-family", task_class="T",
            grade=TaskClassGrade("T", "confirmed", 99, 99), because="louder"))
            if candidate is pool[0] else candidate for candidate in pool]
        assert selected(pool) == selected(louder), (
            "making a family prior louder changed which candidate was selected"
        )


def test_advisory_never_satisfies_eligibility():
    strong_prior = Prior(family="a-family", task_class="T",
                         grade=TaskClassGrade("T", "confirmed", 15, 15), because="family history")
    unprobed = _candidate(grade="unprobed", validated=0, prior=strong_prior)
    assert not eligibility(unprobed, purpose=ROUTINE).allowed
    assert not eligibility(unprobed, purpose=CRITICAL).allowed


def test_a_prior_is_printed_where_a_candidate_carries_one():
    prior = Prior(family="a-family", task_class="T",
                  grade=TaskClassGrade("T", "confirmed", 7, 7), because="family history")
    report = design_audit_route([_candidate(prior=prior)], task_class="T", subject=SUBJECT,
                                roles=(Role("SEAT"),))
    rendered = report.render()
    assert "PRIOR (advisory" in rendered
    assert "broke no tie" in rendered


# --- ranking is on evidence, never on novelty --------------------------------


def test_the_newest_model_does_not_outrank_a_better_evidenced_one():
    newcomer = _candidate(identity=replace(IDENTITY, model_observed="brand-new"),
                          grade="provisional", validated=1, producer="w-new")
    established = _candidate(identity=replace(IDENTITY, model_observed="older"),
                             grade="confirmed", validated=4, producer="w-old")
    report = design_audit_route([newcomer, established], task_class="T", subject=SUBJECT,
                                roles=(Role("SEAT"),))
    assert report.seats[0]["candidate"].identity.model_observed == "older"
    assert any("ranked lower" in entry for entry in report.considered)


def test_the_route_report_states_what_did_not_enter_the_order():
    report = design_audit_route([_candidate()], task_class="T", subject=SUBJECT,
                                roles=(Role("SEAT"),))
    assert any("No generation, priority, context window or family history" in note
               for note in report.notes)


# --- the design-audit route --------------------------------------------------


def test_a_design_audit_route_fills_its_seats_from_different_providers():
    primary = _candidate(identity=replace(IDENTITY, model_observed="m1"),
                         producer="w1", provider="vendor-b")
    falsifier = _candidate(identity=replace(IDENTITY, model_observed="m2"),
                           producer="w2", provider="vendor-c")
    report = design_audit_route([primary, falsifier], task_class="T", subject=SUBJECT)
    seats = {seat["role"].name: seat["candidate"] for seat in report.seats}
    assert seats["PRIMARY_DESIGN_READER"] is not None
    assert seats["INDEPENDENT_FALSIFIER"] is not None
    assert (seats["PRIMARY_DESIGN_READER"].identity.model_observed
            != seats["INDEPENDENT_FALSIFIER"].identity.model_observed)
    assert report.complete


def test_a_seat_nothing_can_fill_is_unfilled_and_says_the_work_waits():
    report = design_audit_route([], task_class="T", subject=SUBJECT)
    assert not report.complete
    reasons = " ".join(r for seat in report.seats for r in seat["reasons"])
    assert "Unavailability is never authorization" in reasons


def test_one_producer_cannot_hold_two_seats_and_still_be_two_readings():
    """Deduplication is by PRODUCER AND SESSION, not by model name.

    Names were the wrong key in both directions and an independent reader
    produced both: two readings by one producer in one session were seated
    because their models differed, and two genuinely independent sessions were
    refused because their model was the same.
    """
    only = _candidate(producer="w1", provider="vendor-b")
    report = design_audit_route([only], task_class="T", subject=SUBJECT)
    seated = [seat for seat in report.seats if seat["candidate"] is not None]
    assert len(seated) == 1
    reasons = " ".join(r for seat in report.seats for r in seat["reasons"])
    assert "this producer already holds a seat" in reasons


def test_two_independent_sessions_on_one_model_are_two_readings():
    """The other direction, which the name-based rule refused."""
    first = _candidate(identity=IDENTITY, producer="w1", session="s1", provider="vendor-b")
    second = _candidate(identity=IDENTITY, producer="w2", session="s2", provider="vendor-c")
    report = design_audit_route([first, second], task_class="T", subject=SUBJECT,
                                roles=(Role("ONE"), Role("TWO")))
    assert all(seat["candidate"] is not None for seat in report.seats), (
        "two independent producers were refused for sharing a model name"
    )


def test_two_readings_by_one_producer_are_refused_however_their_models_differ():
    same = Derivation(producer="w1", session="s1", provider="vendor-b")
    first = _candidate(identity=IDENTITY, producer="w1", session="s1", provider="vendor-b")
    second = replace(_candidate(identity=OTHER, producer="w1", session="s1",
                                provider="vendor-b"), derivation=same)
    report = design_audit_route([first, second], task_class="T", subject=SUBJECT,
                                roles=(Role("ONE"), Role("TWO")))
    filled = [seat for seat in report.seats if seat["candidate"] is not None]
    assert len(filled) == 1, "one producer in one session filled two seats"


def test_an_unprobed_candidate_can_take_a_seat_only_as_a_declared_probe():
    """The cold start: an empty table cannot acquire its first observation if
    qualification is required before every dispatch."""
    unprobed = _candidate(grade="unprobed", validated=0, producer="w1", provider="vendor-b")
    refused = design_audit_route([unprobed], task_class="T", subject=SUBJECT,
                                 roles=(Role("SEAT"),))
    assert refused.seats[0]["candidate"] is None

    allowed = design_audit_route([unprobed], task_class="T", subject=SUBJECT,
                                 roles=(Role("SEAT"),), allow_probe=True)
    assert allowed.seats[0]["candidate"] is not None
    assert any("DECLARED PROBE" in reason for reason in allowed.seats[0]["reasons"])


def test_a_probe_never_fills_a_critical_seat():
    unprobed = _candidate(grade="unprobed", validated=0, producer="w1", provider="vendor-b")
    report = design_audit_route([unprobed], task_class="T", subject=SUBJECT, allow_probe=True,
                                roles=(Role("MANDATORY", purpose=CRITICAL),))
    assert report.seats[0]["candidate"] is None, (
        "a declared probe filled a mandatory independent leg; HITL rows 12 and 16 keep their human"
    )


def test_the_implementer_is_never_seated_as_its_own_reader():
    """O6's end-to-end form: the producer of the work offered as its own auditor."""
    itself = _candidate(producer=SUBJECT.producer, session="a-fresh-one", provider="vendor-a")
    report = design_audit_route([itself], task_class="T", subject=SUBJECT, roles=(Role("SEAT"),))
    assert report.seats[0]["candidate"] is None
    assert any("not independent" in reason for reason in report.seats[0]["reasons"])


# --- O9: mutations -----------------------------------------------------------


def test_mutation_removing_the_availability_axis_from_eligibility_is_caught():
    """The mutant: eligibility that reads only the grade.

    Killed by a candidate whose grade is `confirmed` and whose dispatch has been
    observed to be refused — which the mutant would accept.
    """
    refused = _candidate(grade="confirmed", validated=5, availability=UNAVAILABLE)

    def mutant(candidate):
        return candidate.grade.grade == "confirmed"

    assert mutant(refused) is True
    assert eligibility(refused, purpose=ROUTINE).allowed is False


def test_mutation_substituting_discovery_membership_for_availability_is_caught():
    """The mutant: availability derived from a discovery document.

    Two candidates kill it in opposite directions, which is the point — a mutant
    that only over-refuses would survive a fixture that only over-accepts.
    """
    listed_but_refused = Candidate(identity=IDENTITY, task_class="T",
                                   grade=TaskClassGrade("T", "confirmed", 2, 2),
                                   availability=UNAVAILABLE, discovered=True)
    unlisted_but_running = Candidate(identity=IDENTITY, task_class="T",
                                     grade=TaskClassGrade("T", "confirmed", 2, 2),
                                     availability=AVAILABLE, discovered=False)

    def mutant(candidate):
        return bool(candidate.discovered)

    assert mutant(listed_but_refused) != eligibility(listed_but_refused, purpose=ROUTINE).allowed
    assert mutant(unlisted_but_running) != eligibility(unlisted_but_running,
                                                       purpose=ROUTINE).allowed


def test_mutation_ranking_on_a_family_prior_is_caught():
    """The mutant: a ranking key that reads the prior."""
    prior = Prior(family="f", task_class="T", grade=TaskClassGrade("T", "confirmed", 15, 15),
                  because="family")
    thin_with_prior = _candidate(identity=IDENTITY, grade="provisional", validated=1, prior=prior)
    strong_without = _candidate(identity=OTHER, grade="confirmed", validated=3)

    def mutant(candidate):
        return (candidate.prior.grade.validated if candidate.prior else 0,)

    assert mutant(thin_with_prior) > mutant(strong_without)
    assert routing._rank(thin_with_prior) < routing._rank(strong_without)


# --- the six dispositions the coordinator must be able to tell apart ---------


def test_every_disposition_the_coordinator_needs_is_reachable_and_distinct():
    seen = {
        disposition_of(UNAVAILABLE, "confirmed"): "UNAVAILABLE",
        disposition_of(UNKNOWN, "confirmed"): UNKNOWN,
        disposition_of(AVAILABLE, "confirmed"): "QUALIFIED",
        disposition_of(AVAILABLE, "provisional"): "PROVISIONAL",
        disposition_of(AVAILABLE, "unprobed"): "UNPROBED",
        disposition_of(AVAILABLE, "contradicted"): "CONTRADICTED",
        disposition_of(AVAILABLE, "environmental-unknown"): "ENVIRONMENTAL_UNKNOWN",
    }
    for produced, expected in seen.items():
        assert produced == expected
    for required in ("QUALIFIED", "PROVISIONAL", "UNPROBED", "UNAVAILABLE", UNKNOWN):
        assert required in routing.DISPOSITIONS
    assert "AVAILABLE" in routing.DISPOSITIONS
    assert set(seen) <= set(routing.DISPOSITIONS)


def test_an_unavailable_configuration_never_reads_as_qualified():
    for grade in ("confirmed", "provisional", "unprobed", "contradicted"):
        assert disposition_of(UNAVAILABLE, grade) == UNAVAILABLE


# --- an observation records who produced it, without naming a session --------


def test_a_derivation_is_read_off_an_observation_that_records_one():
    """Phase-3 requirement: a probe records independence-relevant attributes."""
    row = {"derivation": {"producer": "a-worker", "provider": "a-provider",
                          "session_class": "fresh-blind-dispatch", "role": "design falsifier"},
           "surface": "a-surface"}
    derivation = routing.derivation_from_observation(row)
    assert derivation.producer == "a-worker"
    assert derivation.provider == "a-provider"
    # NOT the session field: a class is not an identifier, and putting one where
    # equality is tested reported two independent readings as one session.
    assert derivation.session == UNKNOWN
    assert derivation.fresh is True


def test_an_observation_that_records_no_derivation_fails_independence_closed():
    """An observation that did not say who produced it cannot establish that
    somebody else did."""
    derivation = routing.derivation_from_observation({})
    assert derivation.producer == UNKNOWN
    problems = independence_problems(derivation, SUBJECT)
    assert any("not a different one" in problem for problem in problems)


def test_a_derivation_field_nothing_reads_is_refused():
    with pytest.raises(RoutingError) as caught:
        routing.derivation_from_observation({"derivation": {"vibes": "good"}})
    assert "nothing reads" in str(caught.value)


def test_no_observation_records_a_session_identifier():
    """A session id is a private identifier and this pack's own publication scan
    refuses UUID-shaped tokens in tracked content — correctly. Independence needs
    a session CLASS, which answers the same question without naming a session.
    """
    import json
    import pathlib
    import re

    log = pathlib.Path(__file__).resolve().parents[2] / "policy" / "observations.jsonl"
    uuid = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
                      re.IGNORECASE)
    for line in log.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        declared = row.get("derivation") or {}
        assert "session" not in declared, "a raw session field appeared; the field is session_class"
        assert not uuid.search(json.dumps(declared)), "a session identifier reached the log"


def test_the_two_readings_this_release_dispatched_are_not_independent_of_each_other():
    """The release's own bound, asserted rather than described.

    Both design readings came from one provider. They are independent of the
    coordinator and of each other's session; a leg declared cross-provider
    refuses the pair, and this is that refusal.
    """
    import json
    import pathlib

    log = pathlib.Path(__file__).resolve().parents[2] / "policy" / "observations.jsonl"
    readings = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()
                if line.strip() and json.loads(line).get("task_class")
                == "design_falsification_review"]
    assert len(readings) >= 2
    first, second = (routing.derivation_from_observation(row) for row in readings[:2])
    assert independence_problems(first, second) == (), (
        "different producers in fresh sessions are independent for an ordinary leg"
    )
    problems = independence_problems(first, second, require_distinct_provider=True)
    # VENDOR, not provider (D30): the log declares `provider`, which
    # `derivation_from_observation` reads as `vendor`'s alias (D30).
    assert any("one vendor's reading" in problem for problem in problems)


# --- a mandatory independent leg is not a place to find out ------------------


def test_a_probe_never_fills_the_mandatory_cross_provider_leg():
    """The seat an independent reader put a probe into.

    `INDEPENDENT_FALSIFIER` carries `require_distinct_provider`, which makes it
    the mandatory cross-vendor leg `policy/hitl-matrix.md` row 12 governs. It
    used to carry `purpose=ROUTINE`, and the probe fallback keyed on the purpose
    alone, so an unprobed configuration was seated in it and the route reported
    itself complete.
    """
    subject = Derivation(producer="implementer", session="s1", provider="vendor-a")
    confirmed = _candidate(identity=IDENTITY, grade="confirmed", validated=3,
                           producer="w1", provider="vendor-b")
    unprobed = _candidate(identity=OTHER, grade="unprobed", validated=0,
                          producer="w2", provider="vendor-c")

    report = design_audit_route([confirmed, unprobed], task_class="T", subject=subject,
                                allow_probe=True)
    seats = {seat["role"].name: seat["candidate"] for seat in report.seats}
    assert seats["INDEPENDENT_FALSIFIER"] is None, (
        "a declared probe filled the mandatory cross-provider leg"
    )
    assert not report.complete, "the route reported complete with its mandatory leg unfilled"


def test_the_probeability_of_a_seat_is_derived_from_what_the_seat_requires():
    """Derived, not typed: a flag somebody has to remember to set is a flag
    somebody eventually does not set."""
    assert Role("ORDINARY").accepts_a_probe is True
    assert Role("CROSS", require_distinct_provider=True).accepts_a_probe is False
    assert Role("MANDATORY", purpose=CRITICAL).accepts_a_probe is False
    assert Role("EXPLICIT", require_distinct_provider=True, probeable=True).accepts_a_probe is True
    assert all(
        role.accepts_a_probe is False
        for role in routing.DESIGN_AUDIT_ROLES if role.require_distinct_provider
    )


# --- a blank is not a value --------------------------------------------------


@pytest.mark.parametrize("blank", ["", " ", "   ", "\t", "\n"])
def test_a_blank_producer_is_not_a_different_producer(blank):
    """`" "` is not the UNKNOWN sentinel, so it compared unequal to every real
    producer and satisfied every independence check. An independent reader walked
    one into the mandatory cross-provider leg."""
    subject = Derivation(producer="implementer", session="s1", provider="vendor-a")
    parsed = routing.derivation_from_observation(
        {"derivation": {"producer": blank, "provider": blank,
                        "session_class": "fresh-blind-dispatch"}})
    assert parsed.producer == UNKNOWN and parsed.provider == UNKNOWN
    problems = independence_problems(parsed, subject, require_distinct_provider=True)
    assert problems, "a blank producer established independence"
    assert any("not a different one" in problem for problem in problems)


def test_the_predicate_normalises_even_when_the_reader_did_not():
    """Defence at the predicate as well as at the reader: a check that trusts its
    inputs to have been cleaned is one that will be handed an input that was
    not."""
    subject = Derivation(producer="implementer", session="s1", provider="vendor-a")
    raw = Derivation(producer="  ", session="  ", provider="  ")
    assert independence_problems(raw, subject, require_distinct_provider=True)


# =============================================================================
# D30 / O4 — independence is distinct VENDOR, not a provider string or gateway
# =============================================================================


def test_vendor_same_vendor_different_gateways_is_refused():
    one = Derivation(producer="w1", session="s1", vendor="vendor-a", gateway="gateway-a")
    two = Derivation(producer="w2", session="s2", vendor="vendor-a", gateway="gateway-b")
    problems = independence_problems(one, two, require_distinct_vendor=True)
    assert any("vendor-a" in p and "one vendor's reading" in p for p in problems)


def test_vendor_distinct_vendors_have_no_vendor_problem():
    one = Derivation(producer="w1", session="s1", vendor="vendor-a", gateway="gateway-a")
    two = Derivation(producer="w2", session="s2", vendor="vendor-b", gateway="gateway-a")
    assert independence_problems(one, two, require_distinct_vendor=True) == ()


def test_vendor_unknown_on_either_side_is_refused():
    known = Derivation(producer="w1", session="s1", vendor="vendor-a")
    unrecorded = Derivation(producer="w2", session="s2")
    problems = independence_problems(known, unrecorded, require_distinct_vendor=True)
    assert any("a vendor is not recorded on both sides" in p for p in problems)


def test_vendor_the_provider_alias_populates_vendor_when_absent():
    row = {"derivation": {"producer": "w", "provider": "vendor-z",
                          "session_class": "fresh-blind-dispatch"}}
    derivation = routing.derivation_from_observation(row)
    assert derivation.vendor == "vendor-z", "provider must alias vendor when vendor is absent (D30)"
    assert derivation.provider == "vendor-z"


def test_vendor_an_observation_declaring_gateway_and_vendor_keys_is_read():
    row = {"derivation": {"producer": "w", "vendor": "vendor-z", "gateway": "gateway-z",
                          "session_class": "fresh-blind-dispatch"}}
    derivation = routing.derivation_from_observation(row)
    assert derivation.vendor == "vendor-z"
    assert derivation.gateway == "gateway-z"


def test_vendor_an_unknown_derivation_key_still_raises():
    with pytest.raises(RoutingError) as caught:
        routing.derivation_from_observation(
            {"derivation": {"vendor": "vendor-z", "gateway": "gateway-z", "vibes": "good"}})
    assert "nothing reads" in str(caught.value)


# =============================================================================
# the eligibility report (S0-C5, O3): fixtures, then -k not_routable
# =============================================================================

_CONFIRMED_TOKENS = (
    "surface=surface-a family=vendor-a client=worker-a@gateway-a.example "
    "model=confirmed-model model_observed=confirmed-model "
    "identity_method=execution_surface_turn_record auth=subscription "
    "effort_observed=high isolation=read-only network=none build=1.0.0"
)


def _confirmed_configuration(family="vendor-a", client="worker-a@gateway-a.example",
                             model_observed="confirmed-model"):
    """The confirmed configuration string with one dimension replaced — the
    fixture for a row whose family, client or observed model is hostile."""
    return (
        f"surface=surface-a family={family} client={client} "
        f"model={model_observed} model_observed={model_observed} "
        "identity_method=execution_surface_turn_record auth=subscription "
        "effort_observed=high isolation=read-only network=none build=1.0.0"
    )


assert _confirmed_configuration() == _CONFIRMED_TOKENS  # the default IS the shipped fixture


def _confirmed_log(tmp_path, task_class="T", validations=2, family="vendor-a",
                   client="worker-a@gateway-a.example", model_observed="confirmed-model"):
    row = {"configuration": _confirmed_configuration(family=family, client=client,
                                                    model_observed=model_observed),
           "task_class": task_class, "outcome": "validated", "qualification_basis": "field"}
    path = tmp_path / "observations.jsonl"
    path.write_text("".join(json.dumps(row) + "\n" for _ in range(validations)), encoding="utf-8")
    return path


def _billing(**overrides):
    billing = dict(
        billing_mode="subscription", billing_pool_id="vendor-a-membership",
        windows=["rolling_5h"], authorised_by="decision-a-1",
        overage_enabled=False, auto_topup_enabled=False, metered_fallback_enabled=False,
    )
    billing.update(overrides)
    return billing


def _manifest_mapping(*, provider_id="vendor-a-plan", client="worker-a@gateway-a.example",
                      vendor="vendor-a", pool_id="vendor-a-membership", billing_overrides=None,
                      surfaces=None):
    """The manifest fixture as a mapping, so a CLI test can write the same
    manifest to a file that a library test loads in place."""
    overrides = dict(billing_overrides or {})
    overrides.setdefault("billing_pool_id", pool_id)
    return {
        "schema": "runtime-pack-provider-1",
        "provider_id": provider_id, "vendor": vendor, "gateway": "gateway-a.example",
        "surfaces": surfaces or [
            {"surface": "cli-a", "client": client, "protocol": "anthropic-compatible"}],
        "adapter": "anthropic-compatible-worker",
        "credential": {"kind": "subscription_key", "env_file_ref": "VENDOR_A_KEY_FILE",
                       "generic_env_forbidden": ["VENDOR_A_API_KEY"]},
        "billing": _billing(**overrides),
        "capacity_observer": {"source": "human-reading", "freshness_horizon_s": 3600, "command": None},
        "discovery": None, "private_terms": [],
    }


def _provider_manifest(*, provider_id="vendor-a-plan", client="worker-a@gateway-a.example",
                       vendor="vendor-a", pool_id="vendor-a-membership", billing_overrides=None,
                       surfaces=None):
    return provider_manifest.ProviderManifest.from_mapping(_manifest_mapping(
        provider_id=provider_id, client=client, vendor=vendor, pool_id=pool_id,
        billing_overrides=billing_overrides, surfaces=surfaces))


def test_not_routable_an_unauthorised_manifest_refuses_every_purpose(tmp_path):
    log = _confirmed_log(tmp_path)
    manifest = _provider_manifest(billing_overrides={"authorised_by": None})
    for purpose in routing.PURPOSES:
        report = routing.eligibility_report(log, task_class="T", purpose=purpose,
                                            manifests=[manifest], environment={})
        row = report.rows[0]
        assert row.routability == routing.NOT_ROUTABLE_UNAUTHORISED, purpose
        assert row.disposition == routing.NOT_ROUTABLE_UNAUTHORISED, purpose
        assert row.eligible is False, purpose


def test_not_routable_a_metered_manifest_refuses_every_purpose(tmp_path):
    log = _confirmed_log(tmp_path)
    manifest = _provider_manifest(billing_overrides={"billing_mode": "metered_api"})
    for purpose in routing.PURPOSES:
        report = routing.eligibility_report(log, task_class="T", purpose=purpose,
                                            manifests=[manifest], environment={})
        row = report.rows[0]
        assert row.routability == routing.NOT_ROUTABLE_BILLING, purpose
        assert row.eligible is False, purpose


def test_not_routable_no_manifest_matched_is_not_routable_unknown(tmp_path):
    log = _confirmed_log(tmp_path)
    report = routing.eligibility_report(log, task_class="T", purpose=ROUTINE,
                                        manifests=(), environment={})
    row = report.rows[0]
    assert row.routability == routing.NOT_ROUTABLE_UNKNOWN
    assert any("no declared provider manifest covers this configuration" in reason
               for reason in row.reasons)


def test_not_routable_availability_unknown_blocks_critical_but_not_routine(tmp_path):
    """NOTE: availability is UNKNOWN in every report (no dispatch), so a
    CRITICAL row is never eligible from a report alone — even fully
    authorised, credentialed, FRESH and confirmed."""
    log = _confirmed_log(tmp_path)
    manifest = _provider_manifest()
    now = datetime.now(timezone.utc).isoformat()
    pool = capacity.Pool(pool_id="vendor-a-membership", remaining=100, unit="req", observed_at=now)

    critical = routing.eligibility_report(
        log, task_class="T", purpose=CRITICAL, manifests=[manifest], capacity_pools=[pool],
        authorised_pools=["vendor-a-membership"], environment={},
    )
    routine = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[manifest], capacity_pools=[pool],
        authorised_pools=["vendor-a-membership"], environment={},
    )
    assert critical.rows[0].eligible is False
    assert routine.rows[0].eligible is True, (
        "a fully authorised, credentialed, FRESH, confirmed configuration was refused for "
        "ROUTINE by a report that can never itself supply availability"
    )


def test_not_routable_a_stale_pool_is_ineligible_with_the_stale_reason(tmp_path):
    log = _confirmed_log(tmp_path)
    manifest = _provider_manifest()
    old = (datetime.now(timezone.utc) - timedelta(hours=5)).isoformat()
    pool = capacity.Pool(pool_id="vendor-a-membership", remaining=100, unit="req", observed_at=old)
    report = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[manifest], capacity_pools=[pool],
        authorised_pools=["vendor-a-membership"], environment={},
    )
    row = report.rows[0]
    assert row.pool.freshness == "STALE"
    assert row.eligible is False
    assert any("STALE" in reason for reason in row.reasons)


def test_not_routable_an_exhausted_fresh_pool_never_offers_a_metered_alternative(tmp_path):
    rows = [
        {"configuration": _CONFIRMED_TOKENS, "task_class": "T",
         "outcome": "validated", "qualification_basis": "field"},
        {"configuration": (
            "surface=surface-a family=vendor-a client=worker-b@gateway-a.example "
            "model=metered-model model_observed=metered-model "
            "identity_method=execution_surface_turn_record auth=subscription "
            "effort_observed=high isolation=read-only network=none build=1.0.0"),
         "task_class": "T", "outcome": "validated", "qualification_basis": "field"},
    ]
    path = tmp_path / "observations.jsonl"
    path.write_text("".join((json.dumps(row) + "\n") * 2 for row in rows), encoding="utf-8")

    subscription = _provider_manifest()
    metered = _provider_manifest(
        provider_id="vendor-a-metered", client="worker-b@gateway-a.example",
        pool_id="vendor-a-metered-pool", billing_overrides={"billing_mode": "metered_api"},
    )
    now = datetime.now(timezone.utc).isoformat()
    pool = capacity.Pool(pool_id="vendor-a-membership", remaining=0, unit="req", observed_at=now)

    report = routing.eligibility_report(
        path, task_class="T", purpose=ROUTINE, manifests=[subscription, metered],
        capacity_pools=[pool], authorised_pools=["vendor-a-membership"], environment={},
    )
    assert len(report.rows) == 2, "fixture is inert: both configurations must have graded"
    subscription_row = next(row for row in report.rows if row.provider_id == "vendor-a-plan")
    metered_row = next(row for row in report.rows if row.provider_id == "vendor-a-metered")

    assert subscription_row.routability == provider_manifest.ROUTABLE, (
        "fixture is inert: exhaustion is a CAPACITY fact, not a billing refusal"
    )
    assert subscription_row.eligible is False
    assert any("REFUSE_UNTIL_RESET" in reason or "PARK" in reason
               for reason in subscription_row.reasons)
    assert metered_row.routability == routing.NOT_ROUTABLE_BILLING, (
        "an exhausted subscription pool must never make a metered alternative eligible (D29)"
    )
    assert metered_row.eligible is False


def test_not_routable_a_matched_manifest_with_no_capacity_observation_is_noted(tmp_path):
    log = _confirmed_log(tmp_path)
    manifest = _provider_manifest()
    report = routing.eligibility_report(log, task_class="T", purpose=ROUTINE,
                                        manifests=[manifest],
                                        authorised_pools=["vendor-a-membership"], environment={})
    row = report.rows[0]
    assert row.pool is None
    assert any("no capacity observation for pool" in reason for reason in row.reasons)


# =============================================================================
# rows are never sorted by grade or newness
# =============================================================================


def test_rows_are_in_identity_order_not_grade_order(tmp_path):
    stronger = {"configuration": (
        "surface=surface-a family=vendor-a client=worker-a@gateway-a.example "
        "model=z-model model_observed=z-model identity_method=execution_surface_turn_record "
        "auth=subscription effort_observed=high isolation=read-only network=none build=1.0.0"),
        "task_class": "T", "outcome": "validated", "qualification_basis": "field"}
    weaker = {"configuration": (
        "surface=surface-a family=vendor-a client=worker-a@gateway-a.example "
        "model=a-model model_observed=a-model identity_method=execution_surface_turn_record "
        "auth=subscription effort_observed=high isolation=read-only network=none build=1.0.0"),
        "task_class": "T", "outcome": "validated", "qualification_basis": "field"}
    path = tmp_path / "observations.jsonl"
    path.write_text(
        "\n".join([json.dumps(stronger)] * 2 + [json.dumps(weaker)]) + "\n", encoding="utf-8"
    )
    report = routing.eligibility_report(path, task_class="T", purpose=ROUTINE, environment={})
    grades = [row.grade for row in report.rows]
    assert grades == ["provisional", "confirmed"], (
        "fixture is inert unless the two configurations carry different grades"
    )
    identities = [row.identity for row in report.rows]
    assert identities == sorted(identities), (
        "rows must stay in identity order even though the weaker grade sorts first"
    )


# =============================================================================
# O12 / -k mutation
# =============================================================================


def test_mutation_disabling_the_vendor_comparison_fails_the_same_vendor_oracle(monkeypatch):
    one = Derivation(producer="w1", session="s1", vendor="vendor-a", gateway="gateway-a")
    two = Derivation(producer="w2", session="s2", vendor="vendor-a", gateway="gateway-b")
    honest = independence_problems(one, two, require_distinct_vendor=True)
    assert honest, "fixture is inert: two readings of one vendor were not refused"

    monkeypatch.setattr(routing, "_vendors_distinct", lambda reader, subject: True)
    mutated = independence_problems(one, two, require_distinct_vendor=True)
    with pytest.raises(AssertionError):
        assert mutated, "the same-vendor oracle must fail once the comparison is disabled"


def test_mutation_ignoring_routability_fails_the_not_routable_oracle(tmp_path, monkeypatch):
    log = _confirmed_log(tmp_path)
    manifest = _provider_manifest(billing_overrides={"authorised_by": None})
    honest = routing.eligibility_report(log, task_class="T", purpose=ROUTINE,
                                        manifests=[manifest], environment={})
    assert honest.rows[0].disposition == routing.NOT_ROUTABLE_UNAUTHORISED, (
        "fixture is inert: the unauthorised route did not read as NOT_ROUTABLE_UNAUTHORISED"
    )
    # The same mutation aimed one level deeper. The disposition
    # word is not the verdict — `eligible` is decided in `eligibility`, and a
    # mutant that ignores routability in BOTH places flips an unauthorised row
    # to eligible while every disposition-watching oracle still passes. The
    # un-mutated row must stay ineligible first, or the fixture says nothing.
    assert honest.rows[0].eligible is False, (
        "fixture is inert: the unauthorised route must also be ineligible before any mutation"
    )

    monkeypatch.setattr(
        routing, "disposition_with_routability",
        lambda routability_disposition, availability, grade: disposition_of(availability, grade),
    )
    real_eligibility = routing.eligibility
    monkeypatch.setattr(
        routing, "eligibility",
        lambda candidate, *, purpose, routability=None: real_eligibility(candidate, purpose=purpose),
    )
    mutated = routing.eligibility_report(log, task_class="T", purpose=ROUTINE,
                                         manifests=[manifest], environment={})
    with pytest.raises(AssertionError):
        assert mutated.rows[0].disposition == routing.NOT_ROUTABLE_UNAUTHORISED, (
            "the not_routable oracle must fail once disposition ignores routability"
        )
    with pytest.raises(AssertionError):
        assert mutated.rows[0].eligible is False, (
            "the eligibility oracle must fail once the verdict ignores routability too"
        )


# =============================================================================
# the CLI
# =============================================================================


def test_cli_eligibility_renders_and_exits_0(tmp_path, capsys):
    log = _confirmed_log(tmp_path)
    status = routing._cli(["--eligibility", "--observations", str(log), "--task-class", "T"])
    assert status == 0
    assert "eligibility report" in capsys.readouterr().out


def test_cli_eligibility_json_round_trips_as_dict(tmp_path, capsys):
    log = _confirmed_log(tmp_path)
    status = routing._cli(
        ["--eligibility", "--observations", str(log), "--task-class", "T", "--json"])
    assert status == 0
    payload = json.loads(capsys.readouterr().out)
    report = routing.eligibility_report(log, task_class="T")
    assert payload == report.as_dict()


def test_cli_eligibility_quarantines_an_unreadable_capacity_pool_element(tmp_path, capsys):
    log = _confirmed_log(tmp_path)
    capacity_doc = tmp_path / "capacity.json"
    capacity_doc.write_text(
        json.dumps({"pools": [{"pool_id": "bad", "remaining": -5}]}), encoding="utf-8")
    status = routing._cli(
        ["--eligibility", "--observations", str(log), "--task-class", "T",
         "--capacity", str(capacity_doc)])
    assert status == 0, "one unreadable pool element must not fail the whole report"
    printed = capsys.readouterr().out
    assert "pool bad could not be read" in printed


def test_cli_eligibility_environment_from_current_process_prints_no_value(
    tmp_path, capsys, monkeypatch
):
    log = _confirmed_log(tmp_path)
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps({
        "schema": "runtime-pack-provider-1", "provider_id": "vendor-a-plan", "vendor": "vendor-a",
        "gateway": "gateway-a.example",
        "surfaces": [{"surface": "cli-a", "client": "worker-a@gateway-a.example", "protocol": "anthropic-compatible"}],
        "adapter": "anthropic-compatible-worker",
        "credential": {"kind": "subscription_key", "env_file_ref": "VENDOR_A_KEY_FILE",
                       "generic_env_forbidden": ["VENDOR_A_TOKEN"]},
        "billing": _billing(), "capacity_observer": {"source": "human-reading", "freshness_horizon_s": 3600, "command": None},
        "discovery": None, "private_terms": []}))
    monkeypatch.setenv("VENDOR_A_TOKEN", "must-not-print")
    status = routing._cli(
        ["--eligibility", "--observations", str(log), "--task-class", "T",
         "--manifest", str(manifest_path), "--authorised-pool", "vendor-a-membership",
         "--environment-from-current-process", "--json"])
    printed = capsys.readouterr().out
    assert status == 0
    assert "must-not-print" not in printed
    payload = json.loads(printed)
    assert payload["rows"][0]["routability"] == routing.NOT_ROUTABLE_BILLING, (
        "the flag consulted nothing: a forbidden name in the process environment must poison the route"
    )


def test_not_routable_a_same_vendor_row_is_not_eligible_against_a_subject(tmp_path):
    """The independence join reaches `eligible`: a configuration at the
    subject's own vendor is listed and refused for a cross-vendor leg."""
    log = _confirmed_log(tmp_path)
    manifest = _provider_manifest()
    subject = routing.Derivation(producer="somebody-else", vendor="vendor-a")
    report = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, require_distinct_vendor=True, subject=subject,
        manifests=[manifest], authorised_pools=["vendor-a-membership"], environment={},
    )
    assert report.rows[0].independence and report.rows[0].eligible is False
    other = routing.Derivation(producer="somebody-else", vendor="vendor-b")
    report = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, require_distinct_vendor=True, subject=other,
        manifests=[manifest], authorised_pools=["vendor-a-membership"], environment={},
    )
    assert not report.rows[0].independence and report.rows[0].eligible is True


def test_not_routable_a_shared_client_is_narrowed_by_vendor_and_order_invariant(tmp_path):
    """Two manifests declaring the same client string — one gateway serving
    two vendors — resolve by the configuration's own vendor, in either order,
    and never by the order the project listed them in."""
    log = _confirmed_log(tmp_path)
    a = _provider_manifest(provider_id="plan-a", vendor="vendor-a", pool_id="pool-a")
    b = _provider_manifest(provider_id="plan-b", vendor="vendor-b", pool_id="pool-b")
    subject = routing.Derivation(producer="somebody-else", vendor="vendor-a")
    verdicts = []
    for order in ([a, b], [b, a]):
        report = routing.eligibility_report(
            log, task_class="T", purpose=ROUTINE, require_distinct_vendor=True, subject=subject,
            manifests=order, authorised_pools=["pool-a", "pool-b"], environment={},
        )
        verdicts.append((report.rows[0].vendor, report.rows[0].billing_pool_id, report.rows[0].eligible))
    assert verdicts[0] == verdicts[1] == ("vendor-a", "pool-a", False)


def test_not_routable_two_accounts_at_one_gateway_for_one_vendor_are_refused_as_ambiguous(tmp_path):
    log = _confirmed_log(tmp_path)
    one = _provider_manifest(provider_id="plan-one", pool_id="pool-one")
    two = _provider_manifest(provider_id="plan-two", pool_id="pool-two",
                             billing_overrides={"authorised_by": None})
    for order in ([one, two], [two, one]):
        report = routing.eligibility_report(
            log, task_class="T", purpose=ROUTINE, manifests=order,
            authorised_pools=["pool-one", "pool-two"], environment={},
        )
        row = report.rows[0]
        assert row.routability == routing.NOT_ROUTABLE_UNKNOWN and row.eligible is False
        assert any("ambiguous" in reason for reason in row.reasons)


def test_vendor_spellings_of_one_vendor_are_one_vendor():
    reader = routing.Derivation(producer="r", fresh=True, vendor="Vendor-A ")
    subject = routing.Derivation(producer="s", vendor="vendor-a")
    problems = routing.independence_problems(reader, subject, require_distinct_vendor=True)
    # The SPECIFIC sentence: a casing-and-padding variant of one vendor was
    # once read as a second vendor and satisfied the leg the comparison exists
    # to refuse.
    assert any("one vendor's reading" in problem for problem in problems)
    unknown = routing.Derivation(producer="r", fresh=True, vendor="unknown")
    problems = routing.independence_problems(unknown, subject, require_distinct_vendor=True)
    assert any("not recorded" in problem for problem in problems)


def test_cli_eligibility_refuses_a_vendor_requirement_without_a_subject(tmp_path, capsys):
    log = _confirmed_log(tmp_path)
    status = routing._cli(["--eligibility", "--observations", str(log), "--task-class", "T",
                           "--require-distinct-vendor"])
    assert status == 2


def test_cli_eligibility_renders_every_reason_including_the_supposition(tmp_path, capsys):
    log = _confirmed_log(tmp_path)
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps({
        "schema": "runtime-pack-provider-1", "provider_id": "vendor-a-plan", "vendor": "vendor-a",
        "gateway": "gateway-a.example",
        "surfaces": [{"surface": "cli-a", "client": "worker-a@gateway-a.example", "protocol": "anthropic-compatible"}],
        "adapter": "anthropic-compatible-worker",
        "credential": {"kind": "subscription_key", "env_file_ref": "VENDOR_A_KEY_FILE",
                       "generic_env_forbidden": ["VENDOR_A_TOKEN"]},
        "billing": _billing(), "capacity_observer": {"source": "human-reading", "freshness_horizon_s": 3600, "command": None},
        "discovery": None, "private_terms": []}))
    status = routing._cli(["--eligibility", "--observations", str(log), "--task-class", "T",
                           "--manifest", str(manifest_path), "--authorised-pool", "vendor-a-membership"])
    printed = capsys.readouterr().out
    assert status == 0 and "availability supposed" in printed


def test_cli_eligibility_notes_a_capacity_document_of_the_wrong_shape(tmp_path, capsys):
    log = _confirmed_log(tmp_path)
    bad = tmp_path / "CAPACITY.json"
    bad.write_text(json.dumps({"pools": "not-a-list"}))
    status = routing._cli(["--eligibility", "--observations", str(log), "--task-class", "T",
                           "--capacity", str(bad)])
    assert status == 0 and "not a list" in capsys.readouterr().out


def test_a_report_with_an_unknown_purpose_is_refused_before_any_row(tmp_path):
    log = _confirmed_log(tmp_path)
    with pytest.raises(routing.RoutingError):
        routing.eligibility_report(log, task_class="T", purpose="BOGUS")


# =============================================================================
# vendor canonicalisation is fail-closed
# =============================================================================


def test_vendor_a_misspelt_vendor_is_named_not_read_as_a_second_one():
    """`vendor_a` is a misspelling of a vendor, not a vendor: the leg is
    refused with the slug requirement named, never satisfied, and never
    established as a second vendor nothing validates."""
    reader = routing.Derivation(producer="r", fresh=True, vendor="vendor_a")
    subject = routing.Derivation(producer="s", vendor="vendor-b")
    problems = routing.independence_problems(reader, subject, require_distinct_vendor=True)
    assert problems, "a misspelt vendor satisfied the cross-vendor requirement"
    assert any("is not a vendor slug" in problem for problem in problems)


@pytest.mark.parametrize("spelling", [
    "vendor_a",       # an underscore is not a hyphen
    "vendor-a.",      # a trailing dot
    "vendor a",       # a space
    "vendora",        # the hyphen dropped entirely
    "vendor--a",      # a run of hyphens
    "vendor-a​",      # a zero-width space riding behind a clean slug
    "ｖendor-a",      # a full-width v that NFKC folds onto the real one
    "vendor-а",      # a Cyrillic look-alike а (U+0430), which NFKC does not fold
])
def test_vendor_a_variant_spelling_is_never_distinct_and_clean(spelling):
    """Every way a vendor name can be misspelt, against the vendor it
    misspells. Two of them fold onto the real slug through NFKC or drop a
    separator and are refused as ONE vendor; the rest fail the slug grammar
    and are refused as not slugs. None is ever read as a second vendor."""
    reader = routing.Derivation(producer="r", fresh=True, vendor=spelling)
    subject = routing.Derivation(producer="s", vendor="vendor-a")
    problems = routing.independence_problems(reader, subject, require_distinct_vendor=True)
    assert problems, f"{spelling!r} was read as a clean vendor distinct from vendor-a"
    assert any(
        "is not a vendor slug" in problem or "one vendor's reading" in problem
        for problem in problems
    )


def test_vendor_an_observation_with_a_non_slug_vendor_reads_as_unknown():
    """The same boundary at the observation reader: a derivation that names a
    non-slug vendor is `UNKNOWN` on the way in, so it refuses the leg instead
    of smuggling a spelling past the comparison. The refusal carries the plain
    not-recorded reason — the raw misspelling no longer exists to be named."""
    row = {"derivation": {"producer": "w", "provider": "vendor_a",
                          "session_class": "fresh-blind-dispatch"}}
    derivation = routing.derivation_from_observation(row)
    assert derivation.vendor == UNKNOWN and derivation.provider == UNKNOWN
    subject = routing.Derivation(producer="s", vendor="vendor-b")
    problems = routing.independence_problems(derivation, subject, require_distinct_vendor=True)
    assert any("a vendor is not recorded on both sides" in problem for problem in problems)


def test_cli_eligibility_refuses_a_non_slug_subject_vendor(tmp_path, capsys):
    """The CLI refuses a non-slug `--subject-vendor` outright — one sentence on
    stderr, exit 2, no traceback — before any report is read."""
    log = _confirmed_log(tmp_path)
    status = routing._cli(["--eligibility", "--observations", str(log), "--task-class", "T",
                           "--subject-producer", "someone", "--subject-vendor", "vendor_a"])
    captured = capsys.readouterr()
    assert status == 2
    assert captured.out == ""
    assert "vendor slug" in captured.err
    assert captured.err.count("\n") == 1, "the refusal is one sentence, not a traceback"
    assert "Traceback" not in captured.err


# =============================================================================
# a routability outside the vocabulary is not a route
# =============================================================================


@pytest.mark.parametrize("value", [UNKNOWN, "not_routable_billing", "NOT_ROUTABLE", "garbage"])
def test_not_routable_a_routability_outside_the_vocabulary_refuses_every_purpose(value):
    """`UNKNOWN`, a lower-case spelling, the shared prefix `NOT_ROUTABLE` and
    plain garbage were all read as an established route. None of them is one."""
    candidate = _candidate()
    for purpose in routing.PURPOSES:
        verdict = eligibility(candidate, purpose=purpose, routability=value)
        assert not verdict.allowed, f"{value!r} was read as an established route for {purpose}"
        assert any(f"routability {value} is not ROUTABLE" in reason
                   for reason in verdict.reasons), purpose


def test_not_routable_none_and_routable_still_mean_the_question_was_asked():
    candidate = _candidate()
    assert eligibility(candidate, purpose=ROUTINE, routability=None).allowed
    assert eligibility(candidate, purpose=ROUTINE,
                       routability=provider_manifest.ROUTABLE).allowed


def test_not_routable_a_disposition_value_outside_the_vocabulary_is_not_routable_unknown():
    for value in (UNKNOWN, "not_routable_billing", "NOT_ROUTABLE", "garbage"):
        assert routing.disposition_with_routability(value, AVAILABLE, "confirmed") == (
            routing.NOT_ROUTABLE_UNKNOWN), value
    assert routing.disposition_with_routability(
        provider_manifest.ROUTABLE, AVAILABLE, "confirmed") == "QUALIFIED"
    assert routing.disposition_with_routability(
        routing.NOT_ROUTABLE_BILLING, AVAILABLE, "confirmed") == routing.NOT_ROUTABLE_BILLING


# =============================================================================
# a verdict reached by supposing says so
# =============================================================================


def _fresh_pool():
    return capacity.Pool(pool_id="vendor-a-membership", remaining=100, unit="req",
                         observed_at=datetime.now(timezone.utc).isoformat())


def test_not_routable_a_row_that_supposed_availability_says_so_in_json_and_render(tmp_path):
    log = _confirmed_log(tmp_path)
    manifest = _provider_manifest()
    for purpose, supposed in ((PROBE, True), (ROUTINE, True), (CRITICAL, False)):
        report = routing.eligibility_report(
            log, task_class="T", purpose=purpose, manifests=[manifest], capacity_pools=[_fresh_pool()],
            authorised_pools=["vendor-a-membership"], environment={})
        row = report.rows[0]
        assert row.availability_supposed is supposed, purpose
        assert report.as_dict()["rows"][0]["availability_supposed"] is supposed, purpose

    routine = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[manifest], capacity_pools=[_fresh_pool()],
        authorised_pools=["vendor-a-membership"], environment={})
    critical = routing.eligibility_report(
        log, task_class="T", purpose=CRITICAL, manifests=[manifest], capacity_pools=[_fresh_pool()],
        authorised_pools=["vendor-a-membership"], environment={})
    assert routine.rows[0].eligible is True and critical.rows[0].eligible is False, (
        "fixture is inert: the routine row must be eligible and the critical row never"
    )
    assert "ELIGIBLE (availability supposed)" in routine.render()
    assert "ELIGIBLE (availability supposed)" not in critical.render()


# =============================================================================
# a quarantined pool is capacity UNKNOWN, with its sentence
# =============================================================================


def test_not_routable_a_quarantined_pool_is_capacity_unknown_with_the_sentence(tmp_path):
    log = _confirmed_log(tmp_path)
    manifest = _provider_manifest()
    sentence = "pool vendor-a-membership could not be read: remaining is a non-negative quantity"
    report = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[manifest],
        authorised_pools=["vendor-a-membership"], environment={},
        quarantined_pools={"vendor-a-membership": sentence})
    row = report.rows[0]
    assert row.pool is None
    assert any(f"the capacity observation for pool vendor-a-membership was quarantined: "
               f"{sentence}" in reason for reason in row.reasons)
    assert any(f"refusal class: {capacity.RefusalClass.BILLING_POLICY}" in reason
               for reason in row.reasons)


def test_not_routable_an_absent_pool_now_carries_the_serial_caution(tmp_path):
    log = _confirmed_log(tmp_path)
    manifest = _provider_manifest()
    report = routing.eligibility_report(log, task_class="T", purpose=ROUTINE,
                                        manifests=[manifest],
                                        authorised_pools=["vendor-a-membership"], environment={})
    row = report.rows[0]
    assert any("no capacity observation for pool vendor-a-membership" in reason
               for reason in row.reasons)
    assert any("capacity UNKNOWN: dispatch serially" in reason for reason in row.reasons), (
        "an absent pool is capacity UNKNOWN, and the coordinator was told to dispatch serially "
        "only where a pool existed"
    )


def test_not_routable_a_fresh_pool_carries_no_serial_caution(tmp_path):
    log = _confirmed_log(tmp_path)
    manifest = _provider_manifest()
    report = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[manifest], capacity_pools=[_fresh_pool()],
        authorised_pools=["vendor-a-membership"], environment={})
    assert not any("dispatch serially" in reason for reason in report.rows[0].reasons)


def test_cli_eligibility_a_quarantined_element_reaches_the_row_and_the_json(tmp_path, capsys):
    log = _confirmed_log(tmp_path)
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps({
        "schema": "runtime-pack-provider-1", "provider_id": "vendor-a-plan", "vendor": "vendor-a",
        "gateway": "gateway-a.example",
        "surfaces": [{"surface": "cli-a", "client": "worker-a@gateway-a.example", "protocol": "anthropic-compatible"}],
        "adapter": "anthropic-compatible-worker",
        "credential": {"kind": "subscription_key", "env_file_ref": "VENDOR_A_KEY_FILE",
                       "generic_env_forbidden": ["VENDOR_A_TOKEN"]},
        "billing": _billing(), "capacity_observer": {"source": "human-reading", "freshness_horizon_s": 3600, "command": None},
        "discovery": None, "private_terms": []}))
    capacity_doc = tmp_path / "capacity.json"
    capacity_doc.write_text(
        json.dumps({"pools": [{"pool_id": "vendor-a-membership", "remaining": -5}]}),
        encoding="utf-8")
    status = routing._cli(
        ["--eligibility", "--observations", str(log), "--task-class", "T",
         "--manifest", str(manifest_path), "--authorised-pool", "vendor-a-membership",
         "--capacity", str(capacity_doc), "--json"])
    assert status == 0
    payload = json.loads(capsys.readouterr().out)
    assert any("was quarantined" in reason for reason in payload["rows"][0]["reasons"]), (
        "the row still read its pool as merely absent"
    )
    assert any(f"refusal class: {capacity.RefusalClass.BILLING_POLICY}" in reason
               for reason in payload["rows"][0]["reasons"])
    # N1: the quarantined sentences are a field, not prose to re-derive.
    assert len(payload["quarantined"]) == 1
    assert "could not be read" in payload["quarantined"][0]


# =============================================================================
# the environment flag forwards NAMES only (test gap)
# =============================================================================


def test_not_routable_environment_from_current_process_forwards_names_only(
        tmp_path, capsys, monkeypatch):
    """The flag's contract, pinned at the boundary it could leak through: a
    spy on `provider_manifest.fingerprint` captures the `environment` mapping
    the CLI forwards, and every VALUE in it must be the empty string. The
    fixture poisons `os.environ` with a fixture-only name whose value must
    never reach the fingerprint, the report, or the output."""
    captured = []
    real_fingerprint = provider_manifest.fingerprint

    def spy(manifest, **kwargs):
        captured.append(kwargs.get("environment"))
        return real_fingerprint(manifest, **kwargs)

    monkeypatch.setattr(provider_manifest, "fingerprint", spy)
    monkeypatch.setenv("FIXTURE_ONLY_NAME", "fixture-only-value")

    log = _confirmed_log(tmp_path)
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps({
        "schema": "runtime-pack-provider-1", "provider_id": "vendor-a-plan", "vendor": "vendor-a",
        "gateway": "gateway-a.example",
        "surfaces": [{"surface": "cli-a", "client": "worker-a@gateway-a.example", "protocol": "anthropic-compatible"}],
        "adapter": "anthropic-compatible-worker",
        "credential": {"kind": "subscription_key", "env_file_ref": "VENDOR_A_KEY_FILE",
                       "generic_env_forbidden": ["VENDOR_A_TOKEN"]},
        "billing": _billing(), "capacity_observer": {"source": "human-reading", "freshness_horizon_s": 3600, "command": None},
        "discovery": None, "private_terms": []}))
    status = routing._cli(
        ["--eligibility", "--observations", str(log), "--task-class", "T",
         "--manifest", str(manifest_path), "--environment-from-current-process", "--json"])
    assert status == 0
    assert captured, "fixture is inert: the fingerprint was never consulted"
    for environment in captured:
        assert environment is None or all(value == "" for value in environment.values()), (
            "a value from the process environment reached the fingerprint"
        )
    assert "fixture-only-value" not in capsys.readouterr().out


# =============================================================================
# same-vendor ambiguity, and a fallback row that tells the truth
# =============================================================================


def test_not_routable_two_same_vendor_manifests_neither_declaring_the_client_are_ambiguous(
        tmp_path):
    """Two manifests at the row's own vendor, neither declaring its client:
    the vendor cannot choose between them, so the route is refused as
    ambiguous — identically in either list order, and never as mere absence."""
    log = _confirmed_log(tmp_path)
    one = _provider_manifest(provider_id="plan-one", vendor="vendor-a",
                             client="worker-x@gateway-a.example", pool_id="pool-one")
    two = _provider_manifest(provider_id="plan-two", vendor="vendor-a",
                             client="worker-y@gateway-a.example", pool_id="pool-two")
    rows_by_order = []
    for order in ([one, two], [two, one]):
        report = routing.eligibility_report(
            log, task_class="T", purpose=ROUTINE, manifests=order,
            authorised_pools=["pool-one", "pool-two"], environment={})
        row = report.rows[0]
        assert row.routability == routing.NOT_ROUTABLE_UNKNOWN and row.eligible is False
        assert any("declared manifests carry vendor vendor-a and none declares client "
                   "worker-a@gateway-a.example; an ambiguous route is refused"
                   in reason for reason in row.reasons)
        assert not any("no declared provider manifest covers" in reason
                       for reason in row.reasons), (
            "an ambiguity row must not also claim no manifest covers the configuration — "
            "two of them do"
        )
        rows_by_order.append(row)
    assert rows_by_order[0] == rows_by_order[1], "the answer depended on list order"


def test_not_routable_a_vendor_fallback_row_names_the_manifests_that_do_declare_the_client(
        tmp_path):
    """The row's own vendor has one manifest, which does not declare its
    client; two other vendors' manifests do. The row is matched by vendor and
    names the manifests that declare the client — the fact that repairs the
    route, rather than a bare id the coordinator must go and find."""
    log = _confirmed_log(tmp_path)
    home = _provider_manifest(provider_id="plan-a", vendor="vendor-a",
                              client="worker-x@gateway-a.example", pool_id="pool-a")
    other_b = _provider_manifest(provider_id="plan-b", vendor="vendor-b", pool_id="pool-b")
    other_c = _provider_manifest(provider_id="plan-c", vendor="vendor-c", pool_id="pool-c")
    report = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[home, other_b, other_c],
        authorised_pools=["pool-a", "pool-b", "pool-c"], environment={})
    row = report.rows[0]
    assert row.provider_id == "plan-a", "fixture is inert: the row must match its own vendor"
    reasons = " ".join(row.reasons)
    assert "the manifest was matched by vendor, not by client" in reasons
    assert "client worker-a@gateway-a.example is declared by other manifests: plan-b, plan-c" \
        in reasons


# =============================================================================
# a reading dated in the future cannot be aged
# =============================================================================


def test_not_routable_a_future_dated_capacity_reading_is_unknown_and_cannot_be_aged(tmp_path):
    log = _confirmed_log(tmp_path)
    manifest = _provider_manifest()
    ahead = (datetime.now(timezone.utc) + timedelta(seconds=90)).isoformat()
    pool = capacity.Pool(pool_id="vendor-a-membership", remaining=100, unit="req",
                         observed_at=ahead)
    report = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[manifest], capacity_pools=[pool],
        authorised_pools=["vendor-a-membership"], environment={})
    row = report.rows[0]
    assert row.pool.freshness == UNKNOWN, "a negative age was read as FRESH"
    assert row.pool.age_seconds is not None and row.pool.age_seconds < 0
    assert any("observed in the future by" in reason and "cannot be aged" in reason
               for reason in row.reasons)
    assert any("capacity UNKNOWN: dispatch serially" in reason for reason in row.reasons)


# =============================================================================
# echoed input renders as one bounded line
# =============================================================================


def test_bounded_renders_one_printable_bounded_line_however_hostile_the_text():
    newline = routing._bounded("pool-\nwith-a-line-break")
    huge = routing._bounded("x" * 10000)
    for rendered in (newline, huge):
        assert "\n" not in rendered
        assert len(rendered) <= 80
        assert rendered.startswith('"') and rendered.endswith('"')
    assert newline.startswith('"pool-')


def test_cli_eligibility_renders_hostile_pool_ids_as_one_bounded_line_each(tmp_path, capsys):
    """A pool id carrying a newline and one ten thousand characters long, each
    quarantined: every note is one line, bounded, and still names its pool."""
    log = _confirmed_log(tmp_path)
    capacity_doc = tmp_path / "capacity.json"
    capacity_doc.write_text(json.dumps({"pools": [
        {"pool_id": "pool-\nslash", "remaining": -5},
        {"pool_id": "z" * 10000, "remaining": -5},
    ]}), encoding="utf-8")
    status = routing._cli(["--eligibility", "--observations", str(log), "--task-class", "T",
                           "--capacity", str(capacity_doc)])
    assert status == 0
    quarantine_lines = [line for line in capsys.readouterr().out.splitlines()
                        if "could not be read" in line]
    assert len(quarantine_lines) == 2, (
        "a newline inside a pool id must not manufacture or swallow a note line"
    )
    for line in quarantine_lines:
        assert len(line) <= 200, "a hostile pool id made an unbounded line"
        assert line.lstrip().startswith("note: pool ")


# =============================================================================
# the dead CRITICAL line under UNKNOWN freshness, removed on proof
# =============================================================================


def test_not_routable_critical_over_an_unknowable_pool_is_refused_on_availability(tmp_path):
    """The pin for removing the unreachable `if purpose == CRITICAL: eligible
    = False` under UNKNOWN freshness: a CRITICAL row over a pool whose
    remaining is UNKNOWN is ALREADY refused — by availability, which a report
    cannot establish — so that line decided nothing, and the caution it guarded
    now belongs to the purposes that can still act on it."""
    log = _confirmed_log(tmp_path)
    manifest = _provider_manifest()
    pool = capacity.Pool(pool_id="vendor-a-membership", unit="req")
    report = routing.eligibility_report(
        log, task_class="T", purpose=CRITICAL, manifests=[manifest], capacity_pools=[pool],
        authorised_pools=["vendor-a-membership"], environment={})
    row = report.rows[0]
    assert row.eligible is False
    assert any("not established by a dispatch" in reason for reason in row.reasons)
    assert not any("dispatch serially" in reason for reason in row.reasons), (
        "a CRITICAL row is refused, not advised"
    )


# =============================================================================
# the OBSERVED family decides the vendor, never a declaration
# =============================================================================


def test_vendor_a_manifest_declaring_another_vendor_never_establishes_independence(tmp_path):
    """The reproduction: a manifest declaring the row's client under ANOTHER
    vendor used to supply that vendor to the independence comparison, and the
    leg read as cross-vendor on a declaration alone. The observed family is
    what was observed; where the declaration disagrees, the vendor is UNKNOWN,
    the disagreement is said, and the route is not established."""
    log = _confirmed_log(tmp_path)
    manifest = _provider_manifest(provider_id="plan-b", vendor="vendor-b", pool_id="pool-b")
    subject = routing.Derivation(producer="someone", vendor="vendor-a")
    report = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, require_distinct_vendor=True, subject=subject,
        manifests=[manifest], authorised_pools=["pool-b"], environment={})
    row = report.rows[0]
    assert row.eligible is False, (
        "a manifest declaring another vendor made the leg read as cross-vendor"
    )
    assert row.vendor == UNKNOWN
    assert row.routability == routing.NOT_ROUTABLE_UNKNOWN
    assert row.disposition == routing.NOT_ROUTABLE_UNKNOWN
    assert any(
        "the observed family vendor-a and the declared manifest vendor vendor-b disagree; "
        "independence cannot be established on a declaration"
        in reason for reason in row.reasons
    )


def test_vendor_an_agreeing_manifest_still_supplies_the_observed_family_as_vendor(tmp_path):
    """The agreeing case is unchanged: a manifest whose canonical vendor IS the
    canonicalised observed family supplies that vendor, routes when authorised,
    and stays eligible for a genuinely cross-vendor subject."""
    log = _confirmed_log(tmp_path)
    manifest = _provider_manifest()
    subject = routing.Derivation(producer="somebody-else", vendor="vendor-b")
    report = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, require_distinct_vendor=True, subject=subject,
        manifests=[manifest], authorised_pools=["vendor-a-membership"], environment={})
    row = report.rows[0]
    assert row.vendor == "vendor-a"
    assert row.routability == provider_manifest.ROUTABLE
    assert not any("disagree" in reason for reason in row.reasons)
    assert row.eligible is True


def test_vendor_a_cased_family_matches_a_manifest_declared_in_lowercase(tmp_path):
    """N4: the manifest comparison is CANONICAL. `Vendor-A` observed and
    `vendor-a` declared are one vendor — the raw comparison refused a route
    that existed because two honest writers disagreed about a capital letter."""
    log = _confirmed_log(tmp_path, family="Vendor-A")
    # The manifest does NOT declare the row's client, so the match has to come
    # from the vendor side of the comparison — the exact comparison under test.
    manifest = _provider_manifest(client="worker-x@gateway-a.example")
    report = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[manifest],
        authorised_pools=["vendor-a-membership"], environment={})
    row = report.rows[0]
    assert row.provider_id == "vendor-a-plan", (
        "the cased family never matched the lowercase declaration"
    )
    assert row.vendor == "vendor-a", "the row carries the canonicalised observed family"
    assert any("matched by vendor, not by client" in reason for reason in row.reasons)


# =============================================================================
# every echoed field is bounded, however hostile the input
# =============================================================================


def _assert_nothing_unbounded_or_injected(rendered: str) -> None:
    """The B2 criteria, one place: no line over 200 characters, no control
    character a terminal would act on, no invisible character, and no line
    that starts a verdict it did not reach."""
    lines = rendered.splitlines()
    assert all(len(line) <= 200 for line in lines), (
        next((line for line in lines if len(line) > 200), "")[:220]
    )
    assert all(character == "\n" or ord(character) >= 32 for character in rendered), (
        "a control character reached the human render"
    )
    assert "\u202e" not in rendered and "\u200b" not in rendered, (
        "an invisible character reached the human render"
    )
    assert not any(line.startswith(("ELIGIBLE", "NOT ELIGIBLE")) for line in lines), (
        "an injected line read as a verdict"
    )


def test_cli_eligibility_bounds_every_field_a_hostile_log_can_carry(tmp_path, capsys):
    """Untrusted text reaches the human render through every echoed field: the
    identity dimensions off the log, a structured-identity client, the task
    class, a capacity unit nobody validates, and vendor names inside the
    independence sentences. Each fixture makes one field as hostile as it can
    be — a live escape, an OSC that retitles a terminal, a bidi override, a
    zero-width space, ten thousand characters — and the whole render stays
    bounded, printable and unable to forge a verdict line."""
    hostile_class = "T\nELIGIBLE by injection\x1b[31m"
    rows = [
        # an ANSI OSC riding inside the family token
        {"configuration": _confirmed_configuration(
            family="vendor-a\x1b]0;pwned\x07", model_observed="model-osc"),
         "task_class": hostile_class, "outcome": "validated", "qualification_basis": "field"},
        # a right-to-left override and a zero-width space inside the observed model
        {"configuration": _confirmed_configuration(model_observed="model-\u202erlo\u200btail"),
         "task_class": hostile_class, "outcome": "validated", "qualification_basis": "field"},
        # an observed model ten thousand characters long
        {"configuration": _confirmed_configuration(model_observed="m" * 10000),
         "task_class": hostile_class, "outcome": "validated", "qualification_basis": "field"},
        # a client carrying a newline and an OSC, through the structured identity
        {"configuration": _confirmed_configuration(),
         "identity": {"client": "worker-a@gateway-a.example\n\x1b]0;x\x07 ELIGIBLE"},
         "task_class": hostile_class, "outcome": "validated", "qualification_basis": "field"},
    ]
    hostile_log = tmp_path / "hostile.jsonl"
    hostile_log.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

    status = routing._cli(["--eligibility", "--observations", str(hostile_log),
                           "--task-class", hostile_class])
    assert status == 0
    _assert_nothing_unbounded_or_injected(capsys.readouterr().out)

    # JSON mode is unchanged: it escapes by construction, so the raw values are
    # carried intact rather than replaced — a different promise, kept by json.
    status = routing._cli(["--eligibility", "--observations", str(hostile_log),
                           "--task-class", hostile_class, "--json"])
    raw = capsys.readouterr().out
    assert status == 0
    payload = json.loads(raw)
    assert payload["task_class"] == hostile_class
    dimensions = [dimension for row in payload["rows"] for dimension in row["identity"][:4]]
    assert any("\x1b" in dimension for dimension in dimensions), (
        "JSON mode began trimming values it exists to carry intact"
    )
    assert any("\u202e" in dimension for dimension in dimensions)
    assert "\\u001b" in raw and "\\u202e" in raw  # escaped by json, never raw


def test_cli_eligibility_bounds_a_ten_thousand_character_manifest_vendor(tmp_path, capsys):
    """A manifest may declare a vendor as long as it likes; where it disagrees
    with the observed family, the disagreement sentence a human reads carries
    both names bounded while the comparison reads them in full."""
    long_vendor = "z" * 10000
    manifest_path = tmp_path / "manifest-long.json"
    manifest_path.write_text(json.dumps(_manifest_mapping(
        provider_id="plan-z", vendor=long_vendor, pool_id="pool-z")), encoding="utf-8")
    log = _confirmed_log(tmp_path)
    status = routing._cli(["--eligibility", "--observations", str(log), "--task-class", "T",
                           "--manifest", str(manifest_path), "--authorised-pool", "pool-z",
                           "--subject-producer", "someone", "--subject-vendor", "vendor-a",
                           "--require-distinct-vendor"])
    assert status == 0
    printed = capsys.readouterr().out
    assert any("the observed family vendor-a and the declared manifest vendor" in line
               and "disagree; independence cannot be established on a declaration" in line
               for line in printed.splitlines()), "fixture is inert: the disagreement never rendered"
    _assert_nothing_unbounded_or_injected(printed)


def test_cli_eligibility_bounds_a_long_vendor_an_independence_sentence_and_a_unit_carry(
        tmp_path, capsys):
    """The same-vendor independence sentence names the vendor twice (reader and
    subject) and the pool line carries a unit `capacity.Pool` does not
    validate; a vendor ten thousand characters long and a unit carrying a
    newline and a live escape must each render as one bounded line."""
    long_vendor = "z" * 10000
    hostile_family_log = tmp_path / "long-family.jsonl"
    hostile_family_log.write_text(json.dumps({
        "configuration": _confirmed_configuration(family=long_vendor),
        "task_class": "T", "outcome": "validated", "qualification_basis": "field",
    }) + "\n", encoding="utf-8")
    manifest_path = tmp_path / "manifest-long.json"
    manifest_path.write_text(json.dumps(_manifest_mapping(
        provider_id="plan-z", vendor=long_vendor, pool_id="pool-z")), encoding="utf-8")
    capacity_doc = tmp_path / "capacity.json"
    capacity_doc.write_text(json.dumps({"pools": [{
        "pool_id": "pool-z", "remaining": 100, "unit": "req\n\x1b[31mred\x1b[0m",
        "observed_at": "2026-09-19T09:00:00+00:00",
    }]}), encoding="utf-8")

    status = routing._cli(["--eligibility", "--observations", str(hostile_family_log),
                           "--task-class", "T", "--manifest", str(manifest_path),
                           "--authorised-pool", "pool-z", "--capacity", str(capacity_doc),
                           "--now", "1789870000",
                           "--subject-producer", "someone", "--subject-vendor", long_vendor,
                           "--require-distinct-vendor"])
    assert status == 0
    printed = capsys.readouterr().out
    assert any("one vendor's reading" in line for line in printed.splitlines()), (
        "fixture is inert: the same-vendor sentence never rendered"
    )
    assert any(line.lstrip().startswith("pool pool-z:") for line in printed.splitlines()), (
        "fixture is inert: the pool line never rendered"
    )
    _assert_nothing_unbounded_or_injected(printed)


# =============================================================================
# the slug grammar and NFKC are pinned, not incidental
# =============================================================================


@pytest.mark.parametrize("spelling", ["vendor--a", "vendor-a-", "-vendor-a"])
def test_vendor_a_degenerate_hyphen_spelling_is_refused_as_not_a_slug(spelling):
    """A grammar that accepts a run of hyphens or a trailing one reads
    `vendor--a` as a clean vendor DISTINCT from `vendor-b`, and the leg passes.
    The refusal must say the slug requirement, not merely that independence
    failed."""
    reader = routing.Derivation(producer="r", fresh=True, vendor=spelling)
    subject = routing.Derivation(producer="s", vendor="vendor-b")
    problems = routing.independence_problems(reader, subject, require_distinct_vendor=True)
    assert problems, f"{spelling!r} was read as a clean vendor distinct from vendor-b"
    assert any("is not a vendor slug" in problem for problem in problems), (
        f"{spelling!r} was refused without naming the slug requirement"
    )


@pytest.mark.parametrize("spelling", ["ｖendor-a", "ｖｅｎｄｏｒ－ａ"])
def test_vendor_full_width_spellings_fold_onto_the_one_vendor(spelling):
    """Without NFKC a full-width spelling fails the slug grammar and reads
    as a misspelling, silently passing `vendor-a` by as a non-slug instead of
    recognising it. Two spellings of one vendor are one vendor, and the
    refusal says exactly that."""
    reader = routing.Derivation(producer="r", fresh=True, vendor=spelling)
    subject = routing.Derivation(producer="s", vendor="vendor-a")
    problems = routing.independence_problems(reader, subject, require_distinct_vendor=True)
    assert problems, f"{spelling!r} established independence from vendor-a"
    assert any("one vendor's reading" in problem for problem in problems), (
        f"{spelling!r} was not recognised as a spelling of vendor-a"
    )


# =============================================================================
# a duplicate pool id is an ambiguous reading, never list order
# =============================================================================


def test_not_routable_duplicate_pool_ids_are_an_ambiguous_reading_in_either_order(tmp_path):
    """Two capacity elements carrying one id — one fresh, one stale — are two
    answers to one question. The first used to win, so the row's capacity
    depended on the order the document happened to list them in; the reading
    is refused, identically in either order."""
    log = _confirmed_log(tmp_path)
    manifest = _provider_manifest(pool_id="pool-a")
    fresh = datetime.now(timezone.utc).isoformat()
    stale = (datetime.now(timezone.utc) - timedelta(hours=5)).isoformat()
    readings = [
        capacity.Pool(pool_id="pool-a", remaining=100, unit="req", observed_at=fresh),
        capacity.Pool(pool_id="pool-a", remaining=7, unit="req", observed_at=stale),
    ]
    rows_by_order = []
    for pools in (readings, list(reversed(readings))):
        report = routing.eligibility_report(
            log, task_class="T", purpose=ROUTINE, manifests=[manifest], capacity_pools=pools,
            authorised_pools=["pool-a"], environment={})
        row = report.rows[0]
        assert row.pool is None, "one of two readings was silently chosen"
        assert row.eligible is False
        assert any(f"refusal class: {capacity.RefusalClass.ADMISSION}" in reason
                   for reason in row.reasons)
        assert not any("dispatch serially" in reason for reason in row.reasons)
        assert any("2 capacity pools carry id pool-a; an ambiguous reading is refused, never "
                   "resolved by list order" in reason for reason in row.reasons)
        rows_by_order.append(row)
    assert rows_by_order[0] == rows_by_order[1], "the reading was resolved by list order"


def test_cli_eligibility_treats_a_quarantine_with_a_surviving_duplicate_as_ambiguous(
        tmp_path, capsys):
    """The half-alive shape: one element carrying the id was quarantined and
    one survived. That is still two capacity documents for one pool, and the
    row and the reader each say so — the row with the count, the reader with
    its own note, so the ambiguity is named even where no row joins the id."""
    log = _confirmed_log(tmp_path)
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(_manifest_mapping(pool_id="pool-a")), encoding="utf-8")
    fresh = datetime.now(timezone.utc).isoformat()
    capacity_doc = tmp_path / "capacity.json"
    capacity_doc.write_text(json.dumps({"pools": [
        {"pool_id": "pool-a", "remaining": 100, "unit": "req", "observed_at": fresh},
        {"pool_id": "pool-a", "remaining": -5},
    ]}), encoding="utf-8")
    status = routing._cli(["--eligibility", "--observations", str(log), "--task-class", "T",
                           "--manifest", str(manifest_path), "--authorised-pool", "pool-a",
                           "--capacity", str(capacity_doc), "--json"])
    assert status == 0
    payload = json.loads(capsys.readouterr().out)
    row = payload["rows"][0]
    assert row["pool"] is None, "a quarantined duplicate left a reading standing"
    assert row["eligible"] is False
    assert any(f"refusal class: {capacity.RefusalClass.ADMISSION}" in reason
               for reason in row["reasons"])
    assert not any("dispatch serially" in reason for reason in row["reasons"])
    assert any("2 capacity pools carry id pool-a; an ambiguous reading is refused, never "
               "resolved by list order" in reason for reason in row["reasons"])
    assert any("capacity pool id pool-a is carried by 2 elements; an ambiguous reading is "
               "refused, never resolved by list order" in note for note in payload["notes"])


# =============================================================================
# the pool reader drops nothing silently
# =============================================================================


def test_cli_eligibility_quarantines_an_unknown_key_and_names_it(tmp_path, capsys):
    """An element declaring a key this reader does not implement used to be
    silently trimmed to the keys it knows and read as a pool. A project's own
    extension is a declaration to report: the element is quarantined with the
    key NAMED, and the row that joins it inherits the sentence."""
    log = _confirmed_log(tmp_path)
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(_manifest_mapping()), encoding="utf-8")
    capacity_doc = tmp_path / "capacity.json"
    capacity_doc.write_text(json.dumps({"pools": [
        {"pool_id": "vendor-a-membership", "remaining": 100, "observed_at": "2026-09-19T09:00:00+00:00",
         "surprise": "a project extension this reader never implemented"},
    ]}), encoding="utf-8")
    status = routing._cli(["--eligibility", "--observations", str(log), "--task-class", "T",
                           "--manifest", str(manifest_path),
                           "--authorised-pool", "vendor-a-membership",
                           "--capacity", str(capacity_doc), "--json"])
    assert status == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["quarantined"], "an unknown key was dropped without a sentence"
    assert all("declares key(s) surprise" in sentence for sentence in payload["quarantined"])
    assert any("was quarantined" in reason and "surprise" in reason
               for reason in payload["rows"][0]["reasons"]), (
        "the row that joins the id read a trimmed pool as a reading"
    )


def test_cli_eligibility_refuses_a_capacity_document_that_repeats_a_key(tmp_path, capsys):
    """A repeated key anywhere in the document resolves last-wins under a plain
    `json.loads`, so a person reading the file sees one `pool_id` while the
    reader dispatched against another. Refused at read, one sentence, exit 2 —
    the same rule `provider_manifest.load` applies, by the same means."""
    log = _confirmed_log(tmp_path)
    capacity_doc = tmp_path / "capacity.json"
    capacity_doc.write_text(
        '{"pools": [{"pool_id": "pool-a", "pool_id": "pool-b", "remaining": 100}]}',
        encoding="utf-8")
    status = routing._cli(["--eligibility", "--observations", str(log), "--task-class", "T",
                           "--capacity", str(capacity_doc)])
    captured = capsys.readouterr()
    assert status == 2, "a document with two answers to one question was read"
    assert captured.out == ""
    assert "repeats key pool_id" in captured.err
    assert captured.err.count("\n") == 1, "the refusal is one sentence, not a traceback"
    assert "Traceback" not in captured.err


# =============================================================================
# one manifest declaring a client twice is ONE manifest
# =============================================================================


def test_not_routable_one_manifest_declaring_the_client_on_two_surfaces_is_refused(tmp_path):
    """(manifest, surface) pairs were counted, so one manifest declaring its
    client on two surfaces read as "2 declared manifests" — a falsehood about
    the project's own declarations. The refusal says what is actually
    ambiguous: one manifest, two surfaces."""
    log = _confirmed_log(tmp_path)
    client = "worker-a@gateway-a.example"
    manifest = _provider_manifest(surfaces=[
        {"surface": "cli-a", "client": client, "protocol": "anthropic-compatible"},
        {"surface": "cli-b", "client": client, "protocol": "anthropic-compatible"},
    ])
    report = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[manifest],
        authorised_pools=["vendor-a-membership"], environment={})
    row = report.rows[0]
    assert row.routability == routing.NOT_ROUTABLE_UNKNOWN and row.eligible is False
    assert any("manifest vendor-a-plan declares client worker-a@gateway-a.example on 2 surfaces; "
               "an ambiguous route is refused" in reason for reason in row.reasons)


# =============================================================================
# a refusal names what the element lacked or was, never Python's words
# =============================================================================


def test_cli_eligibility_says_what_an_unreadable_pool_element_lacked_or_was(tmp_path, capsys):
    """A list for an element, a mapping with no pool_id, a non-string field:
    each used to surface as `Pool.__init__() missing 1 required positional
    argument` or `'int' object has no attribute 'strip'`. A quarantine is for
    a coordinator, so each says the field, the type found, and the type
    expected — and no interpreter text rides out with it."""
    log = _confirmed_log(tmp_path)
    capacity_doc = tmp_path / "capacity.json"
    capacity_doc.write_text(json.dumps({"pools": [
        ["not", "a", "mapping"],
        {"remaining": 5},
        {"pool_id": "pool-a", "observed_at": 5},
    ]}), encoding="utf-8")
    status = routing._cli(["--eligibility", "--observations", str(log), "--task-class", "T",
                           "--capacity", str(capacity_doc), "--json"])
    captured = capsys.readouterr()
    assert status == 0, "unreadable elements quarantine; the report still renders"
    payload = json.loads(captured.out)
    assert len(payload["quarantined"]) == 3
    sentences = " | ".join(payload["quarantined"])
    assert "a pool element is a list, not a mapping" in sentences
    assert "a pool element declares no pool_id" in sentences
    assert "field observed_at of pool pool-a is a int, not a string" in sentences
    joined = captured.out + captured.err
    assert "__init__()" not in joined and "has no attribute" not in joined, (
        "an interpreter's own words reached a refusal"
    )
    assert "Traceback" not in joined


def test_an_observation_line_that_is_not_an_object_is_refused_in_routing_words(
        tmp_path, capsys):
    """A JSON line that parses to a list used to die inside `qualification`
    with `'list' object has no attribute 'get'`. The log is read for shape
    first, so the refusal names the line and says what it is."""
    log = tmp_path / "observations.jsonl"
    log.write_text("[1, 2, 3]\n", encoding="utf-8")
    with pytest.raises(routing.RoutingError) as caught:
        routing.eligibility_report(str(log), task_class="T")
    assert "observation line 1 is a list, not an object" in str(caught.value)

    status = routing._cli(["--eligibility", "--observations", str(log), "--task-class", "T"])
    captured = capsys.readouterr()
    assert status == 2
    assert "observation line 1 is a list, not an object" in captured.err
    assert captured.err.count("\n") == 1, "the refusal is one sentence, not a traceback"
    assert "Traceback" not in captured.err and "has no attribute" not in captured.err


# =============================================================================
# a pinned `now` makes a report byte-reproducible
# =============================================================================


def test_cli_eligibility_a_pinned_now_renders_byte_identical_reports(tmp_path, capsys):
    """`--now` fixes the instant capacity readings are aged against. Two runs
    over the same documents at the same pinned instant are byte-identical, and
    a one-second move of the pin shows in the age — so the flag reaches the
    arithmetic and is not merely accepted."""
    log = _confirmed_log(tmp_path)
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(_manifest_mapping()), encoding="utf-8")
    capacity_doc = tmp_path / "capacity.json"
    capacity_doc.write_text(json.dumps({"pools": [
        {"pool_id": "vendor-a-membership", "remaining": 100, "unit": "req",
         "observed_at": "2026-09-19T09:00:00+00:00"},
    ]}), encoding="utf-8")
    argv = ["--eligibility", "--observations", str(log), "--task-class", "T",
            "--manifest", str(manifest_path), "--authorised-pool", "vendor-a-membership",
            "--capacity", str(capacity_doc)]

    assert routing._cli(argv + ["--now", "1789870000"]) == 0
    first = capsys.readouterr().out
    assert "age" in first, "fixture is inert: no capacity reading was ever aged"
    assert routing._cli(argv + ["--now", "1789870000"]) == 0
    assert capsys.readouterr().out == first, "the same pin rendered two different reports"

    assert routing._cli(argv + ["--now", "1789870001"]) == 0
    assert capsys.readouterr().out != first, "fixture is inert: --now never moved the age"


def _stale_capacity_documents(tmp_path):
    """The routable pool of the original finding, on disk: a readable manifest
    whose billing pool is authorised, and a capacity document observing that
    pool at 2026-09-19T09:00:00Z — a reading every finite pin after it ages
    STALE, so anything that reports it FRESH aged it against no moment at all."""
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(_manifest_mapping()), encoding="utf-8")
    capacity_doc = tmp_path / "capacity.json"
    capacity_doc.write_text(json.dumps({"pools": [
        {"pool_id": "vendor-a-membership", "remaining": 100, "unit": "req",
         "observed_at": "2026-09-19T09:00:00+00:00"},
    ]}), encoding="utf-8")
    return manifest_path, capacity_doc


_STALE_POOL = dict(pool_id="vendor-a-membership", remaining=100, unit="req",
                   observed_at="2026-09-19T09:00:00+00:00")


@pytest.mark.parametrize("clock", [
    pytest.param(float("nan"), id="nan"),
    pytest.param(float("inf"), id="positive-infinity"),
    pytest.param(float("-inf"), id="negative-infinity"),
])
def test_eligibility_refuses_a_non_finite_clock_before_a_stale_reading_passes(
        tmp_path, clock):
    """A clock of NaN read the pool observed 2026-09-19 as FRESH — `nan < 0`
    and `nan > 3600` are both false, so no comparison refused anything —
    infinity aged it by a number no moment could produce, and negative infinity
    died inside the row on an integer conversion. None of them is a moment, so
    the report refuses the clock itself and returns no report at all: nothing
    stale is returned as fresh, because nothing is returned."""
    log = _confirmed_log(tmp_path)
    manifest = _provider_manifest()
    with pytest.raises(RoutingError) as caught:
        routing.eligibility_report(
            log, task_class="T", purpose=ROUTINE, manifests=[manifest],
            capacity_pools=[capacity.Pool(**_STALE_POOL)],
            authorised_pools=["vendor-a-membership"], environment={}, now=clock,
        )
    assert "not a finite instant" in str(caught.value), (
        "the refusal did not name the clock that is not a moment"
    )


@pytest.mark.parametrize("clock", [
    pytest.param(True, id="boolean-true"),
    pytest.param(False, id="boolean-false"),
    pytest.param("1789870000", id="epoch-as-a-string"),
    pytest.param("nan", id="nan-as-a-string"),
])
def test_eligibility_refuses_a_clock_that_is_not_an_epoch_second(tmp_path, clock):
    """A boolean is an int in Python and was silently aged against epoch 1 or
    0; a string clock died in the subtraction with the interpreter's own words.
    A value the report cannot read as a moment is refused as what it is, never
    coerced into a clock."""
    log = _confirmed_log(tmp_path)
    manifest = _provider_manifest()
    with pytest.raises(RoutingError) as caught:
        routing.eligibility_report(log, task_class="T", purpose=ROUTINE,
                                   manifests=[manifest], environment={},
                                   now=clock)
    assert "not an epoch second" in str(caught.value)
    assert type(clock).__name__ in str(caught.value), (
        "the refusal did not say what the clock was instead"
    )


def test_eligibility_refuses_a_non_finite_clock_before_reading_the_log(tmp_path):
    """The refusal is the report's first act on its inputs: a log whose shape
    would itself be refused is not read first, because the clock supplied
    against it was not a moment at all."""
    log = tmp_path / "observations.jsonl"
    log.write_text("[1, 2, 3]\n", encoding="utf-8")
    with pytest.raises(RoutingError) as caught:
        routing.eligibility_report(str(log), task_class="T", now=float("nan"))
    assert "not a finite instant" in str(caught.value)
    assert "observation line" not in str(caught.value), (
        "the log was read before the clock that could not age it was refused"
    )


@pytest.mark.parametrize("clock,expect_stale", [
    pytest.param(None, None, id="absent-clock-is-the-real-clock"),
    pytest.param(1789870000, True, id="finite-pin"),
    pytest.param(1789870000.5, True, id="finite-pin-float"),
    pytest.param(0, False, id="finite-zero"),
    pytest.param(-1, False, id="finite-negative"),
])
def test_eligibility_keeps_the_real_clock_and_every_finite_epoch(tmp_path, clock,
                                                                 expect_stale):
    """The refusal takes only clocks that are not moments. `now=None` still
    ages against the real clock; a finite pin still ages the 2026-09-19 reading
    STALE (the original oracle: pinned 1789870000 does not read it FRESH and
    does not permit eligibility); and a finite zero or negative pin still says
    the reading is observed in the future — ordinary epochs the arithmetic
    already knew how to age."""
    log = _confirmed_log(tmp_path)
    manifest = _provider_manifest()
    report = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[manifest],
        capacity_pools=[capacity.Pool(**_STALE_POOL)],
        authorised_pools=["vendor-a-membership"], environment={}, now=clock,
    )
    row = report.rows[0]
    if expect_stale is None:
        assert row.pool is not None and row.pool.age_seconds is not None, (
            "the real clock never aged the reading"
        )
        return
    if expect_stale:
        assert row.pool.freshness == "STALE" and row.eligible is False
        assert any("capacity reading is STALE" in reason for reason in row.reasons)
    else:
        assert row.pool.freshness == UNKNOWN and row.pool.age_seconds < 0
        assert any("observed in the future" in reason for reason in row.reasons)


@pytest.mark.parametrize("pin", ["nan", "inf", "-inf", "infinity", "1e999"])
@pytest.mark.parametrize("mode", ["human", "json"])
def test_cli_eligibility_refuses_a_now_that_is_not_a_finite_instant(
        tmp_path, capsys, pin, mode):
    """The CLI took `--now` with `type=float`, so `nan` and `inf` parsed as
    clocks and the report rendered exit 0 — `nan` printing the 2026-09-19 pool
    FRESH and ELIGIBLE — while `-inf` surfaced as an integer-conversion
    refusal from inside the row. Every non-finite spelling is refused at the
    boundary instead: exit 2, one sentence naming the clock, no report on
    stdout in either mode."""
    log = _confirmed_log(tmp_path)
    manifest_path, capacity_doc = _stale_capacity_documents(tmp_path)
    argv = ["--eligibility", "--observations", str(log), "--task-class", "T",
            "--manifest", str(manifest_path), "--authorised-pool",
            "vendor-a-membership", "--capacity", str(capacity_doc),
            f"--now={pin}"]
    if mode == "json":
        argv.append("--json")
    status = routing._cli(argv)
    captured = capsys.readouterr()
    assert status == 2, f"--now {pin} was accepted as a clock"
    assert captured.out == "", "a refused clock still rendered a report"
    assert "not a finite instant" in captured.err
    assert "FRESH" not in captured.out, "a stale reading was reported fresh"
    assert captured.err.count("\n") == 1, "the refusal is one sentence, not a traceback"
    assert "Traceback" not in captured.err and "infinity to integer" not in captured.err


def test_cli_eligibility_refuses_a_non_finite_now_before_reading_capacity(
        tmp_path, capsys):
    """The refusal precedes the reads: a capacity document that cannot be
    parsed is not even opened when the clock pinned against it is not a moment,
    so the diagnostic names the clock and not the document."""
    log = _confirmed_log(tmp_path)
    broken = tmp_path / "capacity.json"
    broken.write_text("not a json document", encoding="utf-8")
    status = routing._cli(["--eligibility", "--observations", str(log),
                           "--task-class", "T", "--capacity", str(broken),
                           "--now=nan"])
    captured = capsys.readouterr()
    assert status == 2
    assert "not a finite instant" in captured.err
    assert "the capacity document could not be read" not in captured.err, (
        "the capacity document was read before the clock was refused"
    )


def test_cli_eligibility_keeps_the_real_clock_and_a_finite_pin(tmp_path, capsys):
    """Controls, so the refusal took only what it should: with no `--now` the
    report renders against the real clock, and the finite pin from the original
    finding renders STALE, byte-identically on a second run."""
    log = _confirmed_log(tmp_path)
    manifest_path, capacity_doc = _stale_capacity_documents(tmp_path)
    argv = ["--eligibility", "--observations", str(log), "--task-class", "T",
            "--manifest", str(manifest_path), "--authorised-pool",
            "vendor-a-membership", "--capacity", str(capacity_doc)]
    assert routing._cli(argv) == 0
    assert "age" in capsys.readouterr().out, "the real clock never aged anything"

    assert routing._cli(argv + ["--now=1789870000"]) == 0
    pinned = capsys.readouterr().out
    assert "STALE" in pinned and "FRESH" not in pinned, (
        "a finite pin read the 2026-09-19 pool fresh"
    )
    assert "NOT ELIGIBLE" in pinned
    assert routing._cli(argv + ["--now=1789870000"]) == 0
    assert capsys.readouterr().out == pinned, "the same pin rendered two different reports"


# =============================================================================
# where the client IS declared, at other vendors, say so
# =============================================================================


def test_not_routable_a_client_declared_at_other_vendors_is_named_in_the_row(tmp_path):
    """A row whose family matches no declared vendor used to stop at "no
    declared provider manifest covers this configuration" even while manifests
    at OTHER vendors declared its client — the exact fact a coordinator needs,
    because it says the client string is right and the family join is what is
    missing."""
    log = _confirmed_log(tmp_path)
    other_b = _provider_manifest(provider_id="plan-b", vendor="vendor-b", pool_id="pool-b")
    other_c = _provider_manifest(provider_id="plan-c", vendor="vendor-c", pool_id="pool-c")
    report = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[other_b, other_c],
        authorised_pools=["pool-b", "pool-c"], environment={})
    row = report.rows[0]
    assert row.routability == routing.NOT_ROUTABLE_UNKNOWN and row.eligible is False
    assert any("no declared provider manifest covers this configuration"
               in reason for reason in row.reasons)
    assert any("client worker-a@gateway-a.example is declared by manifests at other vendors: "
               "plan-b, plan-c" in reason for reason in row.reasons)


# =============================================================================
# a quantity no float can represent is a quarantine,
# not a traceback
# =============================================================================


def test_the_reader_quarantines_a_remaining_no_float_can_represent():
    """`10**309` is 310 digits: it parses as a Python int under the 4,300-digit
    limit, passes the reader's type and sign checks, and then dies inside
    `capacity.Pool` when `_quantity` converts it to a float — an `OverflowError`
    the reader's except clause never named, so it escaped
    `_read_capacity_pool_entry` and reached a coordinator as an interpreter
    traceback. A quantity whose conversion cannot be represented is quarantined
    like every other unreadable element: a sentence naming `remaining`, echoing
    none of its digits."""
    pool, refusal = routing._read_capacity_pool_entry(
        {"pool_id": "bounded-pool", "remaining": 10 ** 309,
         "observed_at": "2026-09-19T09:00:00Z"})
    assert pool is None, "an unrepresentable quantity was read as a pool"
    assert refusal is not None, "an unrepresentable quantity raised instead of refusing"
    assert "field remaining of pool bounded-pool" in refusal, (
        "the sentence did not name the field that could not be converted"
    )
    assert "cannot represent" in refusal, "the sentence did not say why it was refused"
    assert "0" * 40 not in refusal, "the 310-digit quantity was echoed into the note"
    assert len(refusal) <= 200, "the quarantine sentence is not bounded"


def test_a_huge_negative_quantity_keeps_the_negative_refusal():
    """Control for the order of the checks: `-10**309` was refused as a negative
    number before any conversion ran, and the representability refusal must not
    shadow the sentence the sign rule already gave it."""
    pool, refusal = routing._read_capacity_pool_entry(
        {"pool_id": "bounded-pool", "remaining": -(10 ** 309),
         "observed_at": "2026-09-19T09:00:00Z"})
    assert pool is None and refusal is not None
    assert "field remaining of pool bounded-pool is a negative number, not a quantity" in refusal
    assert "cannot represent" not in refusal, (
        "the sign rule no longer fires first for a huge negative quantity"
    )


@pytest.mark.parametrize("remaining,expected", [
    pytest.param(10 ** 308, float(10 ** 308), id="largest-representable-int"),
    pytest.param(100, 100.0, id="ordinary-int"),
    pytest.param(37.5, 37.5, id="ordinary-float"),
    pytest.param(0, 0.0, id="zero"),
    pytest.param(capacity.UNKNOWN, capacity.UNKNOWN, id="unknown"),
])
def test_the_reader_keeps_every_representable_quantity_and_unknown(remaining, expected):
    """Controls, so the refusal took only what it must: the largest int a float
    can still represent, an ordinary int, an ordinary float, zero and UNKNOWN
    all still read as pools with their value intact — UNKNOWN stays UNKNOWN, it
    is not the refuge of a quantity somebody could not convert."""
    pool, refusal = routing._read_capacity_pool_entry(
        {"pool_id": "bounded-pool", "remaining": remaining,
         "observed_at": "2026-09-19T09:00:00Z"})
    assert refusal is None, f"a representable quantity was refused: {refusal}"
    assert pool is not None and pool.remaining == expected, (
        "the reading did not survive the reader with its value"
    )


def _eligibility_subprocess(tmp_path, pools):
    """`routing.py --eligibility` as its own interpreter, so what is tested is
    the process a coordinator actually runs — `run_cli` included — and not the
    in-process call whose exception a test could catch by accident.

    The environment is inherited MINUS `PYTHONINTMAXSTRDIGITS`: the refusal has
    to come from the reader, not from a caller raising or lowering an
    interpreter limit, and no argument below asks for one either."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    log = _confirmed_log(tmp_path)
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(_manifest_mapping()), encoding="utf-8")
    capacity_doc = tmp_path / "capacity.json"
    capacity_doc.write_text(json.dumps({"pools": pools}), encoding="utf-8")
    tool = Path(routing.__file__).resolve()
    env = {name: value for name, value in os.environ.items() if name != "PYTHONINTMAXSTRDIGITS"}
    return subprocess.run(
        [sys.executable, str(tool), "--eligibility", "--observations", str(log),
         "--task-class", "T", "--manifest", str(manifest_path), "--authorised-pool",
         "vendor-a-membership", "--capacity", str(capacity_doc), "--now", "1789870000",
         "--json"],
        capture_output=True, text=True, timeout=120, env=env)


def test_the_cli_quarantines_an_unrepresentable_quantity_without_a_traceback(tmp_path):
    """The same 310-digit `remaining` through the real command: before the fix
    the process died on the uncaught `OverflowError` (`run_cli` catches only
    `HxError`), printing a traceback. After it, the element is quarantined, the
    ordinary pool in the SAME document still reads with its value, and no digit
    of the huge quantity reaches the output."""
    process = _eligibility_subprocess(tmp_path, [
        {"pool_id": "pool-huge", "remaining": 10 ** 309,
         "observed_at": "2026-09-19T09:00:00+00:00"},
        {"pool_id": "vendor-a-membership", "remaining": 100, "unit": "req",
         "observed_at": "2026-09-19T09:00:00+00:00"},
    ])
    assert process.returncode == 0, (
        "the CLI died instead of quarantining one unreadable element:\n"
        f"{process.stderr[-600:]}"
    )
    assert "Traceback" not in process.stderr and "OverflowError" not in process.stderr
    payload = json.loads(process.stdout)
    assert len(payload["quarantined"]) == 1, "the unreadable element left no quarantine sentence"
    (sentence,) = payload["quarantined"]
    assert "field remaining of pool pool-huge" in sentence and "cannot represent" in sentence
    assert "0" * 40 not in process.stdout + process.stderr, (
        "the 310-digit quantity was echoed into the CLI output"
    )
    row = payload["rows"][0]
    assert row["pool"] is not None and row["pool"]["pool_id"] == "vendor-a-membership"
    assert row["pool"]["remaining"] == 100, "an ordinary pool lost its reading"


def test_the_cli_still_refuses_a_huge_negative_quantity_in_words(tmp_path):
    """Subprocess control: the huge NEGATIVE quantity keeps the ordinary
    negative-quantity quarantine, exit 0 and a rendered report — the sentence a
    coordinator already had, not a traceback and not the new one."""
    process = _eligibility_subprocess(tmp_path, [
        {"pool_id": "pool-huge", "remaining": -(10 ** 309),
         "observed_at": "2026-09-19T09:00:00+00:00"},
    ])
    assert process.returncode == 0, (
        "the CLI died on a quantity whose refusal already existed:\n"
        f"{process.stderr[-600:]}"
    )
    assert "Traceback" not in process.stderr and "OverflowError" not in process.stderr
    payload = json.loads(process.stdout)
    (sentence,) = payload["quarantined"]
    assert "field remaining of pool pool-huge is a negative number, not a quantity" in sentence
    assert "cannot represent" not in sentence


# =============================================================================
# the capacity reader consumes the record its own pack writes
#
# `capacity_record.write` serializes `dataclasses.asdict(pool)`, and the
# current `capacity.Pool` carries billing_mode, provider_id and the whole
# observation it was read from. The routing reader's key set stopped at the
# 2.5.0 shape, so it quarantined every element its own pack's writer produces —
# and freshness was aged against this module's reporting ceiling instead of the
# source's own horizon (D33). Both are losses of source truth, and the tests
# below fail on the reader as it stood.
# =============================================================================


#: A pinned epoch moment, so every verdict below is about the reading and never
#: about when the suite happened to run.
_PINNED_NOW = 1789000000.0


def _pinned_iso(seconds_before=_PINNED_NOW):
    """The pinned clock as the ISO text a pool's observed_at carries."""
    return datetime.fromtimestamp(seconds_before, tz=timezone.utc).isoformat()


def _native_pool(*, pool_id="vendor-a-membership", horizon_s=900.0, age_s=60.0,
                 windows=None, observed_at=None):
    """One pool exactly as the pack's own writer serializes it: built by
    `capacity.pool_from_observation` from a real quota document, so billing_mode,
    provider_id and the observation travel on it (D33)."""
    import resource_observation

    moment = _PINNED_NOW - age_s if observed_at is None else observed_at
    document = {
        "schema": "runtime-pack-quota-1",
        "provider_id": "vendor-a-plan", "billing_pool_id": pool_id,
        "observed_at": moment,
        "windows": windows if windows is not None else [
            {"name": "rolling_5h", "used_percentage": 62.5,
             "remaining_percentage": 37.5, "resets_at": moment + 3600}],
    }
    return capacity.pool_from_observation(
        resource_observation.from_provider_quota(document, horizon_s=horizon_s),
        pool_id=pool_id, kind="independent", window="rolling", window_name="rolling_5h",
        billing_mode="subscription", provider_id="vendor-a-plan")


def _written_capacity(tmp_path, pools):
    """A CAPACITY.json written by the one writer of that file, not by a test's
    own hand — so what the reader is asked to read is the document shape the
    pack itself vouches for."""
    import capacity_record

    record = tmp_path / "CAPACITY.json"
    capacity_record.write(record, pools=pools, reserve=None,
                          written_by="the coordinator", now=_PINNED_NOW)
    return record


def _eligibility_json(tmp_path, capsys, capacity_document, *, pool_id="vendor-a-membership",
                      manifest_mapping=None):
    """`routing.py --eligibility` over one capacity document, at the pinned
    moment, as the JSON a coordinator consumes. The environment flag forwards
    this process's variable NAMES only, which is what a manifest's billing
    safety needs to be established; without it every route reads
    NOT_ROUTABLE_UNKNOWN regardless of capacity."""
    log = _confirmed_log(tmp_path)
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest_mapping or _manifest_mapping()), encoding="utf-8")
    status = routing._cli(["--eligibility", "--observations", str(log), "--task-class", "T",
                           "--manifest", str(manifest_path), "--authorised-pool", pool_id,
                           "--environment-from-current-process",
                           "--capacity", str(capacity_document), "--now", str(_PINNED_NOW),
                           "--json"])
    captured = capsys.readouterr()
    assert status == 0, "the report refused to render:\n" + captured.out + captured.err
    return json.loads(captured.out)


def test_a_record_the_packs_own_writer_wrote_reads_through_the_cli(tmp_path, capsys):
    """The round trip the reader broke: `capacity_record.write` puts
    billing_mode, provider_id and the observation on every element it writes,
    and the eligibility CLI quarantined each of them as keys "this capacity
    reader does not implement" — rejecting its own pack's writer. After the
    fix the row reads the pool, its verdict is the observation's own, and no
    quarantine sentence exists."""
    payload = _eligibility_json(tmp_path, capsys,
                                _written_capacity(tmp_path, [_native_pool(age_s=60)]))
    assert payload["quarantined"] == [], "the reader quarantined its own pack's record"
    row = payload["rows"][0]
    assert row["pool"] is not None, "the row read its own pack's record as unreadable"
    assert row["pool"]["freshness"] == "FRESH"
    assert row["pool"]["remaining"] == 37.5, "the reading did not survive the reader"
    assert row["eligible"] is True
    assert not any("dispatch serially" in reason for reason in row["reasons"])


def test_a_record_the_packs_own_writer_wrote_reads_in_the_process_a_coordinator_runs(tmp_path):
    """The same round trip through the real interpreter — `run_cli` included —
    so what is tested is the process a coordinator runs, not the in-process
    call whose exception a test could catch by accident."""
    import subprocess
    import sys
    from pathlib import Path

    log = _confirmed_log(tmp_path)
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(_manifest_mapping()), encoding="utf-8")
    record = _written_capacity(tmp_path, [_native_pool(age_s=60)])
    process = subprocess.run(
        [sys.executable, str(Path(routing.__file__).resolve()), "--eligibility",
         "--observations", str(log), "--task-class", "T", "--manifest", str(manifest_path),
         "--authorised-pool", "vendor-a-membership", "--environment-from-current-process",
         "--capacity", str(record), "--now", str(_PINNED_NOW), "--json"],
        capture_output=True, text=True, timeout=120)
    assert process.returncode == 0, (
        "the CLI died on its own pack's capacity record:\n" + process.stderr[-600:]
    )
    assert "Traceback" not in process.stderr
    payload = json.loads(process.stdout)
    assert payload["quarantined"] == []
    assert payload["rows"][0]["pool"] is not None
    assert payload["rows"][0]["pool"]["freshness"] == "FRESH"


def test_a_source_horizon_shorter_than_the_reporting_ceiling_reads_stale(tmp_path, capsys):
    """The coordinator's own example: an observation read with `horizon_s=60`
    and aged 120 s is STALE at its source's horizon, while this module's
    reporting ceiling is an hour. The reader must adopt the source's verdict —
    and the two readers of one file must agree, or the record says one thing to
    `capacity_record check` and another to the report a coordinator routes on."""
    import capacity_record

    record = _written_capacity(tmp_path, [_native_pool(horizon_s=60.0, age_s=120.0)])
    checked = capacity_record.check(record, now=_PINNED_NOW)
    assert checked.quarantined == () and checked.pools_ok == 1
    assert checked.freshness == {"vendor-a-membership": "STALE"}, (
        "fixture is inert: the owning reader must judge this reading STALE"
    )
    payload = _eligibility_json(tmp_path, capsys, record)
    assert payload["quarantined"] == []
    row = payload["rows"][0]
    assert row["pool"]["freshness"] == "STALE", (
        "a reading 120 s past a 60 s horizon read as FRESH under the generic ceiling"
    )
    assert row["eligible"] is False, "a STALE reading became ELIGIBLE"
    assert any("capacity reading is STALE" in reason for reason in row["reasons"])


def test_a_source_horizon_longer_than_the_reporting_ceiling_still_reads_fresh(tmp_path, capsys):
    """The horizon travels WITH the reading (D33), so it also travels upward:
    a source that vouches for two hours is not made stale by this module's own
    one-hour ceiling. Aged 5000 s against a 7200 s horizon the reading is
    FRESH — the generic ceiling would have refused a reading its source stands
    behind."""
    payload = _eligibility_json(
        tmp_path, capsys, _written_capacity(tmp_path, [_native_pool(horizon_s=7200.0,
                                                                    age_s=5000.0)]))
    assert payload["quarantined"] == []
    row = payload["rows"][0]
    assert row["pool"]["age_seconds"] == 5000.0, "the age is no longer disclosed"
    assert row["pool"]["freshness"] == "FRESH", (
        "the reporting ceiling overrode the source's own horizon"
    )
    assert row["eligible"] is True
    assert not any("STALE" in reason for reason in row["reasons"])


def test_a_native_reading_with_no_horizon_is_unknown_and_advises_serially(tmp_path, capsys):
    """A source that records no freshness horizon cannot be judged stale or
    fresh by anyone, and the report says UNKNOWN and advises one at a time —
    the same posture as a legacy reading it cannot age."""
    pool = replace(_native_pool(age_s=60),
                   observation={**_native_pool(age_s=60).observation,
                                "freshness_horizon_s": UNKNOWN})
    payload = _eligibility_json(tmp_path, capsys, _written_capacity(tmp_path, [pool]))
    assert payload["quarantined"] == []
    row = payload["rows"][0]
    assert row["pool"]["freshness"] == UNKNOWN
    assert row["pool"]["age_seconds"] == 60.0, "the age is no longer disclosed"
    assert any("capacity UNKNOWN: dispatch serially" in reason for reason in row["reasons"])


def test_an_observation_no_window_exposes_is_unavailable_and_never_eligible(tmp_path, capsys):
    """UNAVAILABLE is the source saying it exposes no window at all. Two
    failures in one before the fix: the element was quarantined, and even a
    readable one would have had its verdict erased — the pool's own `remaining`
    never left UNKNOWN, and the UNKNOWN shortcut reads freshness UNKNOWN, which
    does not make a row ineligible. The native verdict outranks the absent
    figure, and no stale/unavailable/unknown reading becomes ELIGIBLE."""
    payload = _eligibility_json(tmp_path, capsys, _written_capacity(tmp_path, [
        _native_pool(age_s=60, windows=[{"name": "rolling_5h", "availability": "UNAVAILABLE"}]),
    ]))
    assert payload["quarantined"] == []
    row = payload["rows"][0]
    assert row["pool"]["remaining"] == UNKNOWN
    assert row["pool"]["freshness"] == "UNAVAILABLE", (
        "an absent remaining erased the source's own UNAVAILABLE verdict"
    )
    assert row["eligible"] is False, "an UNAVAILABLE reading became ELIGIBLE"
    assert any("UNAVAILABLE" in reason for reason in row["reasons"])


def test_a_native_reading_dated_in_the_future_is_unknown_and_cannot_be_aged(tmp_path, capsys):
    """The legacy future rule, held for a pool that carries an observation: a
    reading dated ahead of the question asked of it is UNKNOWN with the size of
    the future it claims, carried by the row — the source's own reader refuses
    to age it and so must the report."""
    payload = _eligibility_json(tmp_path, capsys, _written_capacity(
        tmp_path, [_native_pool(age_s=-90.0)]))
    assert payload["quarantined"] == []
    row = payload["rows"][0]
    assert row["pool"]["freshness"] == UNKNOWN, "a negative age was read as FRESH"
    assert row["pool"]["age_seconds"] is not None and row["pool"]["age_seconds"] < 0
    assert any("observed in the future by" in reason and "cannot be aged" in reason
               for reason in row["reasons"])
    assert any("capacity UNKNOWN: dispatch serially" in reason for reason in row["reasons"])


def test_an_ordinary_legacy_pool_keeps_the_reporting_ceiling(tmp_path, capsys):
    """A 2.5.0-shaped pool — no observation, a figure and its moment — behaves
    exactly as before inside a record the new writer wrote: aged against the
    reporting ceiling, STALE past an hour, FRESH inside it."""
    stale = capacity.Pool(pool_id="vendor-a-membership", remaining=100, unit="req",
                          observed_at=_pinned_iso(_PINNED_NOW - 5000))
    fresh = capacity.Pool(pool_id="vendor-a-membership", remaining=100, unit="req",
                          observed_at=_pinned_iso(_PINNED_NOW - 1000))
    stale_row = _eligibility_json(tmp_path, capsys,
                                  _written_capacity(tmp_path, [stale]))["rows"][0]
    assert stale_row["pool"] is not None, (
        "the writer puts billing_mode, provider_id and observation on every element "
        "it serializes, so a 2.5.0-shaped figure inside a written record must still read"
    )
    assert stale_row["pool"]["freshness"] == "STALE"
    assert stale_row["eligible"] is False
    assert any("capacity reading is STALE" in reason for reason in stale_row["reasons"])

    fresh_dir = tmp_path / "fresh"
    fresh_dir.mkdir()
    fresh_row = _eligibility_json(fresh_dir, capsys,
                                  _written_capacity(fresh_dir, [fresh]))["rows"][0]
    assert fresh_row["pool"]["freshness"] == "FRESH"
    assert fresh_row["eligible"] is True


def test_a_malformed_observation_quarantines_its_element_and_not_its_siblings(
        tmp_path, capsys):
    """One broken observation in a document of three pools: the element is
    quarantined with a sentence naming the field, the report still renders, and
    both siblings — one native, one 2.5.0-shaped — keep their readings."""
    from dataclasses import asdict

    capacity_doc = tmp_path / "capacity.json"
    capacity_doc.write_text(json.dumps({"pools": [
        asdict(_native_pool(age_s=60)),
        {"pool_id": "pool-broken", "kind": "independent", "window": "rolling",
         "remaining": 40.0, "unit": "percent of the window remaining",
         "observed_at": _pinned_iso(_PINNED_NOW - 60),
         "observation": {"source": "provider-quota-json", "nonsense": True}},
        {"pool_id": "pool-plain", "remaining": 340, "unit": "requests",
         "observed_at": _pinned_iso(_PINNED_NOW - 60)},
    ]}), encoding="utf-8")
    payload = _eligibility_json(tmp_path, capsys, capacity_doc)
    sentences = payload["quarantined"]
    assert len(sentences) == 1, "the readable siblings were quarantined too"
    sentence = sentences[0]
    assert "field observation of pool pool-broken" in sentence, (
        "the quarantine did not name the field the element broke"
    )
    assert "Traceback" not in sentence
    row = payload["rows"][0]
    assert row["pool"] is not None and row["pool"]["freshness"] == "FRESH", (
        "a native pool lost its reading beside a broken sibling"
    )


def test_the_new_fields_are_type_checked_and_named_in_the_quarantine(tmp_path, capsys):
    """billing_mode, provider_id and observation are fields this reader now
    implements, so a value of the wrong type is a sentence naming the field —
    not the unknown-key refusal that stood in for it, and not Python's words."""
    for field, value, found in (
            ("billing_mode", 5, "int"), ("provider_id", [], "list"),
            ("provider_id", float("nan"), "float"),
            ("observation", "not-a-mapping", "str")):
        document = tmp_path / f"capacity-{field}.json"
        document.write_text(json.dumps({"pools": [{
            "pool_id": "pool-a", "remaining": 100, "unit": "req",
            "observed_at": _pinned_iso(_PINNED_NOW - 60), field: value,
        }]}), encoding="utf-8")
        payload = _eligibility_json(tmp_path, capsys, document)
        (sentence,) = payload["quarantined"]
        assert f"field {field} of pool pool-a is a {found}" in sentence, (
            f"the wrong type in {field} was not named: {sentence}"
        )
        assert "declares key(s)" not in sentence


@pytest.mark.parametrize("provider_id", [None, "", "   ", "\u200b", 42, False, [], float("nan")])
def test_unusable_provider_identity_refuses_eligibility_without_a_readable_pool(
        tmp_path, capsys, provider_id):
    capacity_doc = tmp_path / "capacity.json"
    capacity_doc.write_text(json.dumps({"pools": [{
        "pool_id": "vendor-a-membership", "remaining": 100, "unit": "req",
        "observed_at": _pinned_iso(_PINNED_NOW - 60),
        "billing_mode": "subscription", "provider_id": provider_id,
    }]}), encoding="utf-8")
    payload = _eligibility_json(tmp_path, capsys, capacity_doc)
    row = payload["rows"][0]
    assert row["routability"] == provider_manifest.ROUTABLE
    assert row["pool"] is None and row["eligible"] is False
    assert any(f"refusal class: {capacity.RefusalClass.BILLING_POLICY}" in reason
               for reason in row["reasons"])
    assert not any("dispatch serially" in reason for reason in row["reasons"])
    assert len(payload["quarantined"]) == 1
    assert payload["quarantined"][0] in payload["notes"]
    assert "was quarantined" in " ".join(row["reasons"])


@pytest.mark.parametrize("pool_id", ["another-pool", None])
def test_unusable_provider_identity_cannot_be_ruled_out_without_a_matching_pool_id(
        tmp_path, capsys, pool_id):
    capacity_doc = tmp_path / "capacity.json"
    capacity_doc.write_text(json.dumps({"pools": [{
        "pool_id": pool_id, "provider_id": "\u200b",
    }]}), encoding="utf-8")
    payload = _eligibility_json(tmp_path, capsys, capacity_doc)
    row = payload["rows"][0]
    assert row["eligible"] is False
    assert any(f"refusal class: {capacity.RefusalClass.BILLING_POLICY}" in reason
               for reason in row["reasons"])
    assert len(payload["quarantined"]) == 1


@pytest.mark.parametrize("provider_id", [None, "", "   ", "\u200b", 42, False, [], float("nan")])
@pytest.mark.parametrize("source", ["mapping", "capacity_list"])
def test_api_refuses_unusable_provider_identity_in_plain_capacity_inputs(
        tmp_path, provider_id, source):
    log = _confirmed_log(tmp_path)
    entry = {"pool_id": "vendor-a-membership", "provider_id": provider_id}
    kwargs = ({"capacity_pools": [entry]} if source == "capacity_list" else
              {"quarantined_pools": {"vendor-a-membership": entry}})
    report = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[_provider_manifest()],
        authorised_pools=["vendor-a-membership"], environment={}, **kwargs)
    row = report.rows[0]
    assert row.routability == provider_manifest.ROUTABLE
    assert row.pool is None and row.eligible is False
    assert any(f"refusal class: {capacity.RefusalClass.BILLING_POLICY}" in reason
               for reason in row.reasons)
    assert not any("dispatch serially" in reason for reason in row.reasons)


def test_api_plain_capacity_inputs_keep_valid_and_legacy_identity_outcomes(tmp_path):
    log = _confirmed_log(tmp_path)
    common = dict(task_class="T", purpose=ROUTINE, manifests=[_provider_manifest()],
                  authorised_pools=["vendor-a-membership"], environment={})
    valid_quarantine = routing.eligibility_report(
        log, quarantined_pools={"vendor-a-membership": {
            "pool_id": "vendor-a-membership", "provider_id": "vendor-a-plan",
            "remaining": -1}}, **common)
    assert valid_quarantine.rows[0].eligible is False
    assert valid_quarantine.rows[0].pool is None
    assert any(f"refusal class: {capacity.RefusalClass.ADMISSION}" in reason
               for reason in valid_quarantine.rows[0].reasons)
    assert not any("dispatch serially" in reason for reason in valid_quarantine.rows[0].reasons)
    legacy = routing.eligibility_report(
        log, capacity_pools=[{"pool_id": "vendor-a-membership",
                              "remaining": 100, "observed_at": _pinned_iso(_PINNED_NOW - 60)}],
        now=_PINNED_NOW, **common)
    assert legacy.rows[0].eligible is True
    assert legacy.rows[0].pool is not None


@pytest.mark.parametrize("form", ["dict", "quarantine_object"])
def test_api_quarantine_indexes_mapping_key_and_readable_own_pool_id(tmp_path, form):
    log = _confirmed_log(tmp_path)
    raw_entry = {"pool_id": "vendor-a-membership", "provider_id": "vendor-a-plan",
                 "remaining": -1}
    if form == "dict":
        quarantine = raw_entry
    else:
        class Quarantine(str):
            pass

        quarantine = Quarantine("pool vendor-a-membership has negative remaining")
        quarantine.entry = raw_entry

    common = dict(task_class="T", purpose=ROUTINE, environment={},
                  authorised_pools=["vendor-a-membership", "other-pool",
                                    "unrelated-membership"])
    for pool_id in ("vendor-a-membership", "other-pool"):
        report = routing.eligibility_report(
            log, manifests=[_provider_manifest(pool_id=pool_id)],
            quarantined_pools={"other-pool": quarantine}, **common)
        row = report.rows[0]
        assert row.routability == provider_manifest.ROUTABLE
        assert row.pool is None and row.eligible is False
        assert any(f"refusal class: {capacity.RefusalClass.ADMISSION}" in reason
                   for reason in row.reasons)
        assert not any("dispatch serially" in reason for reason in row.reasons)
        assert len(report.quarantined) == 1

    unrelated_manifest = _provider_manifest(pool_id="unrelated-membership")
    baseline = routing.eligibility_report(log, manifests=[unrelated_manifest], **common)
    unaffected = routing.eligibility_report(
        log, manifests=[unrelated_manifest],
        quarantined_pools={"other-pool": quarantine}, **common)
    assert baseline.rows[0].eligible is True
    assert unaffected.rows[0].eligible is True
    assert unaffected.rows[0].reasons == baseline.rows[0].reasons

    same_key = routing.eligibility_report(
        log, manifests=[_provider_manifest()],
        quarantined_pools={"vendor-a-membership": quarantine}, **common)
    assert len(same_key.quarantined) == 1
    assert not any("ambiguous reading" in reason for reason in same_key.rows[0].reasons)

    repeated_reference = routing.eligibility_report(
        log, manifests=[_provider_manifest()], capacity_pools=[raw_entry],
        quarantined_pools={"other-pool": quarantine}, **common)
    assert len(repeated_reference.quarantined) == 1
    assert not any("ambiguous reading" in reason
                   for reason in repeated_reference.rows[0].reasons)


@pytest.mark.parametrize("bad_field", [
    {"remaining": -1}, {"remaining": float("inf")},
    {"remaining": 10, "observed_at": "not-a-clock"},
])
def test_matching_quarantined_capacity_refuses_api_and_cli(tmp_path, capsys, bad_field):
    log = _confirmed_log(tmp_path)
    entry = {"pool_id": "vendor-a-membership", "provider_id": "vendor-a-plan", **bad_field}
    report = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[_provider_manifest()],
        authorised_pools=["vendor-a-membership"], environment={}, capacity_pools=[entry])
    row = report.rows[0]
    assert row.pool is None and row.eligible is False
    assert any(f"refusal class: {capacity.RefusalClass.ADMISSION}" in reason
               for reason in row.reasons)
    assert not any("dispatch serially" in reason for reason in row.reasons)
    document = tmp_path / "capacity.json"
    document.write_text(json.dumps({"pools": [entry]}), encoding="utf-8")
    cli_row = _eligibility_json(tmp_path, capsys, document)["rows"][0]
    assert cli_row["eligible"] is False and cli_row["pool"] is None
    assert any(f"refusal class: {capacity.RefusalClass.ADMISSION}" in reason
               for reason in cli_row["reasons"])
    assert not any("dispatch serially" in reason for reason in cli_row["reasons"])


@pytest.mark.parametrize("document", [None, [], {"pools": None}, {"pools": {}}])
def test_structurally_unreadable_capacity_refuses_api_and_cli(tmp_path, capsys, document):
    log = _confirmed_log(tmp_path)
    report = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[_provider_manifest()],
        authorised_pools=["vendor-a-membership"], environment={},
        capacity_document=document)
    row = report.rows[0]
    assert row.eligible is False
    assert any(f"refusal class: {capacity.RefusalClass.ADMISSION}" in reason
               for reason in row.reasons)
    assert not any("dispatch serially" in reason for reason in row.reasons)
    path = tmp_path / "capacity.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    cli_row = _eligibility_json(tmp_path, capsys, path)["rows"][0]
    assert cli_row["eligible"] is False
    assert any(f"refusal class: {capacity.RefusalClass.ADMISSION}" in reason
               for reason in cli_row["reasons"])


def test_unaffected_row_keeps_eligibility_beside_other_pool_quarantine(tmp_path):
    log = _confirmed_log(tmp_path)
    report = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[_provider_manifest()],
        authorised_pools=["vendor-a-membership"], environment={},
        capacity_pools=[{"pool_id": "vendor-a-membership", "remaining": 100,
                         "observed_at": _pinned_iso(_PINNED_NOW - 60)},
                        {"pool_id": "other-pool", "provider_id": "vendor-a-plan",
                         "remaining": -1}], now=_PINNED_NOW)
    row = report.rows[0]
    assert row.eligible is True and row.pool is not None
    assert not any(f"refusal class: {capacity.RefusalClass.ADMISSION}" in reason
                   for reason in row.reasons)


def test_valid_explicit_capacity_document_uses_its_pool(tmp_path):
    log = _confirmed_log(tmp_path)
    row = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[_provider_manifest()],
        authorised_pools=["vendor-a-membership"], environment={}, now=_PINNED_NOW,
        capacity_document={"pools": [{"pool_id": "vendor-a-membership",
                                      "remaining": 100,
                                      "observed_at": _pinned_iso(_PINNED_NOW - 60)}]},
    ).rows[0]
    assert row.eligible is True and row.pool is not None


def test_cli_duplicate_readable_pool_ids_are_ineligible(tmp_path, capsys):
    path = tmp_path / "capacity.json"
    entry = {"pool_id": "vendor-a-membership", "remaining": 100,
             "observed_at": _pinned_iso(_PINNED_NOW - 60)}
    path.write_text(json.dumps({"pools": [entry, entry]}), encoding="utf-8")
    row = _eligibility_json(tmp_path, capsys, path)["rows"][0]
    assert row["eligible"] is False and row["pool"] is None
    assert any(f"refusal class: {capacity.RefusalClass.ADMISSION}" in reason
               for reason in row["reasons"])
    assert not any("dispatch serially" in reason for reason in row["reasons"])


@pytest.mark.parametrize("provider_id", ["\u0301", "\u115f", "\u1160", "\u3164", "\uffa0", "\u2800"])
def test_invisible_only_provider_identity_refuses_a_matching_quarantine(
        tmp_path, provider_id):
    log = _confirmed_log(tmp_path)
    row = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[_provider_manifest()],
        authorised_pools=["vendor-a-membership"], environment={},
        capacity_pools=[{"pool_id": "vendor-a-membership", "provider_id": provider_id}]
    ).rows[0]
    assert row.eligible is False and row.pool is None
    assert any(f"refusal class: {capacity.RefusalClass.BILLING_POLICY}" in reason
               for reason in row.reasons)
    assert not any("dispatch serially" in reason for reason in row.reasons)


def test_api_readable_own_pool_keeps_verdict_beside_plain_unusable_element(tmp_path):
    log = _confirmed_log(tmp_path)
    report = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[_provider_manifest()],
        authorised_pools=["vendor-a-membership"], environment={}, now=_PINNED_NOW,
        capacity_pools=[_native_pool(age_s=60),
                        {"pool_id": "another-pool", "provider_id": None}])
    assert report.rows[0].eligible is True
    assert report.rows[0].pool is not None


def test_api_refuses_unusable_identity_from_capacity_record_quarantine(tmp_path):
    import capacity_record

    log = _confirmed_log(tmp_path)
    record = tmp_path / "CAPACITY.json"
    record.write_text(json.dumps({"pools": [
        {"pool_id": "vendor-a-membership", "provider_id": None}]}), encoding="utf-8")
    pools, quarantined = capacity_record.read_pools(record, now=_PINNED_NOW)
    report = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[_provider_manifest()],
        authorised_pools=["vendor-a-membership"], environment={},
        capacity_pools=pools, quarantined_pools={"vendor-a-membership": quarantined[0]})
    assert report.rows[0].eligible is False
    assert any(f"refusal class: {capacity.RefusalClass.BILLING_POLICY}" in reason
               for reason in report.rows[0].reasons)


@pytest.mark.parametrize("pool_id", ["provider_id", "pool_id", "remaining"])
def test_api_capacity_record_quarantine_with_field_named_pool_id_refuses_unusable_identity(
        tmp_path, pool_id):
    import capacity_record

    log = _confirmed_log(tmp_path)
    record = tmp_path / "CAPACITY.json"
    record.write_text(json.dumps({"pools": [
        {"pool_id": pool_id, "provider_id": None}]}), encoding="utf-8")
    pools, quarantined = capacity_record.read_pools(record, now=_PINNED_NOW)
    assert pools == [] and len(quarantined) == 1
    report = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[_provider_manifest()],
        authorised_pools=["vendor-a-membership"], environment={},
        capacity_pools=pools, quarantined_pools={pool_id: quarantined[0]})
    row = report.rows[0]
    assert row.routability == provider_manifest.ROUTABLE
    assert row.pool is None and row.eligible is False
    assert any(f"refusal class: {capacity.RefusalClass.BILLING_POLICY}" in reason
               for reason in row.reasons)
    assert report.quarantined == (quarantined[0],)


@pytest.mark.parametrize("pool_id", ["provider_id", "pool_id", "remaining"])
def test_api_field_named_pool_id_with_valid_identity_keeps_eligible_outcome(
        tmp_path, pool_id):
    import capacity_record

    log = _confirmed_log(tmp_path)
    record = tmp_path / "CAPACITY.json"
    record.write_text(json.dumps({"pools": [
        {"pool_id": pool_id, "provider_id": "vendor-a-plan", "remaining": -1}]}),
        encoding="utf-8")
    pools, quarantined = capacity_record.read_pools(record, now=_PINNED_NOW)
    assert pools == [] and len(quarantined) == 1
    report = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[_provider_manifest()],
        authorised_pools=["vendor-a-membership"], environment={},
        capacity_pools=pools, quarantined_pools={pool_id: quarantined[0]})
    assert report.rows[0].eligible is True
    assert report.quarantined == (quarantined[0],)


def test_api_refuses_unusable_identity_without_a_pool_id(tmp_path):
    log = _confirmed_log(tmp_path)
    report = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[_provider_manifest()],
        authorised_pools=["vendor-a-membership"], environment={},
        quarantined_pools={"provider_id": None})
    assert report.rows[0].eligible is False
    assert any(f"refusal class: {capacity.RefusalClass.BILLING_POLICY}" in reason
               for reason in report.rows[0].reasons)


def test_api_sentence_only_quarantine_without_raw_identity_refuses_unrelated_row(tmp_path):
    log = _confirmed_log(tmp_path)
    sentence = "pool another-pool could not be read: remaining is negative"
    report = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[_provider_manifest()],
        authorised_pools=["vendor-a-membership"], environment={},
        quarantined_pools={"another-pool": sentence})
    assert report.rows[0].eligible is False
    assert any(f"refusal class: {capacity.RefusalClass.BILLING_POLICY}" in reason
               for reason in report.rows[0].reasons)
    assert report.quarantined == (sentence,)


def test_api_unreadable_quarantined_raw_element_without_provider_id_refuses(tmp_path):
    log = _confirmed_log(tmp_path)
    report = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[_provider_manifest()],
        authorised_pools=["vendor-a-membership"], environment={},
        quarantined_pools={"another-pool": {"pool_id": "another-pool", "remaining": -1}})
    assert report.rows[0].eligible is False
    assert any(f"refusal class: {capacity.RefusalClass.BILLING_POLICY}" in reason
               for reason in report.rows[0].reasons)
    assert len(report.quarantined) == 1


def test_readable_own_pool_keeps_its_verdict_beside_an_unusable_identity(tmp_path, capsys):
    from dataclasses import asdict

    good = asdict(_native_pool(age_s=60))
    capacity_doc = tmp_path / "capacity.json"
    capacity_doc.write_text(json.dumps({"pools": [good]}), encoding="utf-8")
    baseline = _eligibility_json(tmp_path, capsys, capacity_doc)["rows"][0]
    capacity_doc.write_text(json.dumps({"pools": [good, {
        "pool_id": "another-pool", "provider_id": None,
    }]}), encoding="utf-8")
    payload = _eligibility_json(tmp_path, capsys, capacity_doc)
    assert payload["rows"][0] == baseline
    assert len(payload["quarantined"]) == 1


def test_legacy_pool_without_provider_id_keeps_its_readable_eligible_verdict(
        tmp_path, capsys):
    capacity_doc = tmp_path / "capacity.json"
    capacity_doc.write_text(json.dumps({"pools": [{
        "pool_id": "vendor-a-membership", "remaining": 100, "unit": "req",
        "observed_at": _pinned_iso(_PINNED_NOW - 60),
    }]}), encoding="utf-8")
    payload = _eligibility_json(tmp_path, capsys, capacity_doc)
    assert payload["quarantined"] == []
    row = payload["rows"][0]
    assert row["pool"]["freshness"] == "FRESH" and row["eligible"] is True


@pytest.mark.parametrize("unusable", [False, True])
def test_metered_route_stays_billing_refused_with_or_without_unusable_identity(
        tmp_path, capsys, unusable):
    capacity_doc = tmp_path / "capacity.json"
    pools = [{"pool_id": "another-pool", "provider_id": None}] if unusable else []
    capacity_doc.write_text(json.dumps({"pools": pools}), encoding="utf-8")
    payload = _eligibility_json(
        tmp_path, capsys, capacity_doc,
        manifest_mapping=_manifest_mapping(billing_overrides={"billing_mode": "metered_api"}))
    row = payload["rows"][0]
    assert row["routability"] == routing.NOT_ROUTABLE_BILLING
    assert row["eligible"] is False
    assert len(payload["quarantined"]) == int(unusable)


def test_an_element_still_quarantines_a_key_no_reader_implements(tmp_path, capsys):
    """Additive, not open: an element carrying the declared fields AND a key
    nothing implements is quarantined for that key alone (D36) — the new fields
    did not open the schema to whatever lands beside them."""
    capacity_doc = tmp_path / "capacity.json"
    capacity_doc.write_text(json.dumps({"pools": [{
        "pool_id": "vendor-a-membership", "remaining": 100, "unit": "req",
        "observed_at": _pinned_iso(_PINNED_NOW - 60), "billing_mode": "subscription",
        "provider_id": "vendor-a-plan", "observation": None,
        "surprise": "a project extension this reader never implemented",
    }]}), encoding="utf-8")
    payload = _eligibility_json(tmp_path, capsys, capacity_doc)
    (sentence,) = payload["quarantined"]
    assert "declares key(s) surprise, which this capacity reader does not implement" in sentence
    assert "billing_mode" not in sentence and "observation" not in sentence
    assert any("was quarantined" in reason for reason in payload["rows"][0]["reasons"])


def test_an_observation_moment_no_float_can_hold_is_quarantined_not_a_traceback(
        tmp_path, capsys):
    """The same rule carried to the observation's own moment: an int of 310
    digits parses, passes the owning reader — which stores moments without
    converting them — and would blow up as an OverflowError inside the verdict
    a report asks for. Quarantined here as a field of the element, never
    echoed, and the sibling native pool keeps its reading."""
    pool = replace(_native_pool(pool_id="pool-huge-moment", age_s=60),
                   observation={**_native_pool(pool_id="pool-huge-moment",
                                               age_s=60).observation,
                                "observed_at": 10 ** 309})
    payload = _eligibility_json(
        tmp_path, capsys,
        _written_capacity(tmp_path, [pool, _native_pool(age_s=60)]))
    sentences = payload["quarantined"]
    assert len(sentences) == 1, "the readable sibling was quarantined too: " + "; ".join(sentences)
    sentence = sentences[0]
    assert "field observation of pool pool-huge-moment" in sentence
    assert "cannot represent" in sentence
    assert "0" * 40 not in sentence, "the 310-digit moment was echoed into the sentence"
    row = payload["rows"][0]
    assert row["pool"] is not None and row["pool"]["freshness"] == "FRESH", (
        "a sibling native pool lost its reading beside a huge moment"
    )


def test_two_elements_of_one_pool_id_still_refuse_the_reading(tmp_path, capsys):
    """The duplicate-id rule, now with two READABLE elements: one native and
    one 2.5.0-shaped, both carrying the id the row joins. (Hand-placed, because
    the one writer refuses duplicate ids itself.) The reading is refused as
    ambiguous — never resolved by list order — and the row's capacity is
    UNKNOWN with an admission refusal, not the quarantined sentence it was
    when the native element could not be read at all."""
    from dataclasses import asdict

    capacity_doc = tmp_path / "capacity.json"
    capacity_doc.write_text(json.dumps({"pools": [
        asdict(_native_pool(age_s=60)),
        {"pool_id": "vendor-a-membership", "remaining": 50, "unit": "req",
         "observed_at": _pinned_iso(_PINNED_NOW - 60)},
    ]}), encoding="utf-8")
    payload = _eligibility_json(tmp_path, capsys, capacity_doc)
    assert payload["quarantined"] == []
    row = payload["rows"][0]
    assert row["pool"] is None
    assert row["eligible"] is False
    assert any("capacity pools carry id vendor-a-membership; an ambiguous reading is refused"
               in reason for reason in row["reasons"])
    assert any(f"refusal class: {capacity.RefusalClass.ADMISSION}" in reason
               for reason in row["reasons"])
    assert not any("dispatch serially" in reason for reason in row["reasons"])
    assert not any("was quarantined" in reason for reason in row["reasons"])


# =============================================================================
# `--eligibility --project`: the declared CLI join (D31/D32)
#
# The project contract is the single source of the manifests (pinned by digest
# and provider identity, verified by `provider_bindings`) and of billing
# authorisation (`cost_policy:` authorised pools and mode dispositions). Every
# case below is the join a coordinator runs: a synthetic PROJECT.yaml, a
# digest-pinned manifest, a confirmed log and an explicit capacity document.
# =============================================================================


def _write_project_manifest(root, document=None, name="providers/vendor-a-plan.json"):
    """One provider manifest on disk where a `providers:` declaration pins it."""
    from pathlib import Path

    path = Path(root) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document if document is not None else _manifest_mapping()),
                    encoding="utf-8")
    return path


def _providers_block(digest, locator="providers/vendor-a-plan.json"):
    return (
        "providers:\n"
        "  - id: vendor-a-plan\n"
        f"    locator: {locator}\n"
        f"    digest: {digest}\n"
        '    note: "authorised by decision-a-1"\n'
    )


def _cost_policy_block(pools=("vendor-a-membership",), modes=None):
    """A `cost_policy:` block in the parser's subset. Modes default to the
    template's own stance; every mode the block does not name is refused by
    `cost_policy_from` itself, which is the fixture's own fail-closed rule."""
    if modes is None:
        modes = {"subscription": "allow", "local": "allow",
                 "prepaid_existing": "refuse", "metered_api": "refuse"}
    lines = ["cost_policy:", "  authorised_pools:"]
    lines += [f"    - {pool}" for pool in pools] or ["    []"]
    lines.append("  modes:")
    lines += [f"    {mode}: {disposition}" for mode, disposition in modes.items()]
    return "\n".join(lines) + "\n"


def _project_contract(root, body):
    from pathlib import Path

    path = Path(root) / "PROJECT.yaml"
    path.write_text("project:\n  name: eligibility-fixture\n" + body, encoding="utf-8")
    return path


def _capacity_document(root, *, age_s=60.0, remaining=100):
    """The explicit capacity input: a 2.5-shaped readable element, exactly the
    document a coordinator hands `--capacity`. `--project` never supplies it."""
    document = root / "CAPACITY.json"
    document.write_text(json.dumps({"pools": [{
        "pool_id": "vendor-a-membership", "remaining": remaining, "unit": "req",
        "observed_at": _pinned_iso(_PINNED_NOW - age_s),
    }]}), encoding="utf-8")
    return document


def _project_argv(root, log, capacity_doc=None, *, extra=()):
    argv = ["--eligibility", "--observations", str(log), "--task-class", "T",
            "--project", str(root / "PROJECT.yaml")]
    if capacity_doc is not None:
        argv += ["--capacity", str(capacity_doc), "--now", str(_PINNED_NOW)]
    return argv + list(extra)


def test_project_mode_reports_the_established_route(tmp_path, capsys, monkeypatch):
    """The join the scope declared: a synthetic project, a digest-pinned
    provider and an allowed pool produce the established-route report —
    ROUTABLE, eligible, availability SUPPOSED because a report dispatches
    nothing."""
    import os

    manifest_path = _write_project_manifest(tmp_path)
    digest = provider_manifest.manifest_digest(manifest_path)
    _project_contract(tmp_path, _providers_block(digest) + _cost_policy_block())
    log = _confirmed_log(tmp_path)

    # Names only, and only the names a controlled environment carries: the
    # process running the suite cannot be trusted to be free of *_API_KEY.
    monkeypatch.setattr(os, "environ", {"PATH": "/usr/bin:/bin"})
    status = routing._cli(_project_argv(
        tmp_path, log, _capacity_document(tmp_path),
        extra=["--environment-from-current-process", "--json"]))
    captured = capsys.readouterr()
    assert status == 0, "the report refused to render:\n" + captured.out + captured.err
    payload = json.loads(captured.out)
    row = payload["rows"][0]
    assert row["routability"] == provider_manifest.ROUTABLE
    assert row["eligible"] is True
    assert row["availability_supposed"] is True
    assert row["provider_id"] == "vendor-a-plan"
    notes = " ".join(payload["notes"])
    assert "registration alone routes nothing" in notes
    assert "no project observations file is read" in notes, (
        "the report must document that --project supplies neither the log nor the capacity "
        "document"
    )


def test_project_mode_local_route_needs_no_environment_flag(tmp_path, capsys):
    """A `local` route is judged on its pool alone (`routability`'s own rule),
    so the established-route report renders without the environment flag — the
    same disposition vocabulary, no second parser."""
    manifest_path = _write_project_manifest(
        tmp_path, _manifest_mapping(billing_overrides={"billing_mode": "local"}))
    digest = provider_manifest.manifest_digest(manifest_path)
    _project_contract(tmp_path, _providers_block(digest) + _cost_policy_block())
    log = _confirmed_log(tmp_path)

    status = routing._cli(_project_argv(tmp_path, log, _capacity_document(tmp_path),
                                        extra=["--json"]))
    captured = capsys.readouterr()
    assert status == 0, captured.err
    row = json.loads(captured.out)["rows"][0]
    assert row["routability"] == provider_manifest.ROUTABLE
    assert row["eligible"] is True


def test_project_mode_refuses_a_manifest_override(tmp_path, capsys):
    manifest_path = _write_project_manifest(tmp_path)
    digest = provider_manifest.manifest_digest(manifest_path)
    _project_contract(tmp_path, _providers_block(digest) + _cost_policy_block())
    log = _confirmed_log(tmp_path)
    status = routing._cli(_project_argv(tmp_path, log, extra=["--manifest", str(manifest_path)]))
    captured = capsys.readouterr()
    assert status == 2
    assert "--project and --manifest cannot be combined" in captured.err
    assert "silently replace pinned project policy" in captured.err


def test_project_mode_refuses_an_authorised_pool_override(tmp_path, capsys):
    manifest_path = _write_project_manifest(tmp_path)
    digest = provider_manifest.manifest_digest(manifest_path)
    _project_contract(tmp_path, _providers_block(digest) + _cost_policy_block())
    log = _confirmed_log(tmp_path)
    status = routing._cli(_project_argv(
        tmp_path, log, extra=["--authorised-pool", "vendor-a-membership"]))
    captured = capsys.readouterr()
    assert status == 2
    assert "--project and --authorised-pool cannot be combined" in captured.err


def test_project_mode_without_a_providers_declaration_refuses_to_guess(tmp_path, capsys):
    """A contract with no `providers:` block is 'nobody said', not 'none
    declared': `provider_bindings` refuses, and project mode does not quietly
    fall back to the legacy flags this invocation never supplied."""
    _project_contract(tmp_path, _cost_policy_block())
    log = _confirmed_log(tmp_path)
    status = routing._cli(_project_argv(tmp_path, log))
    captured = capsys.readouterr()
    assert status == 2
    assert "not the same as declaring none" in captured.err


def test_project_mode_with_no_cost_policy_authorises_nothing(tmp_path, capsys):
    """Explicit project mode does not inherit the legacy exemption: a contract
    that declares no cost policy leaves every pool unauthorised and every mode
    refused — the fail-closed default, stated as a note, never a silent
    fallback to judging billing by flags nobody passed."""
    manifest_path = _write_project_manifest(tmp_path)
    digest = provider_manifest.manifest_digest(manifest_path)
    _project_contract(tmp_path, _providers_block(digest))
    log = _confirmed_log(tmp_path)

    status = routing._cli(_project_argv(
        tmp_path, log, _capacity_document(tmp_path),
        extra=["--environment-from-current-process", "--json"]))
    captured = capsys.readouterr()
    assert status == 0, "the report still renders: it reports, it does not refuse to look"
    payload = json.loads(captured.out)
    row = payload["rows"][0]
    assert row["routability"] == routing.NOT_ROUTABLE_UNAUTHORISED
    assert row["eligible"] is False
    notes = " ".join(payload["notes"])
    assert "declares no cost_policy" in notes
    assert "never the legacy --authorised-pool behaviour" in notes


def test_project_mode_refuses_a_digest_drift(tmp_path, capsys):
    """The pin has teeth at the eligibility join too: a manifest whose bytes
    changed after the digest was recorded is a refusal, never an update."""
    manifest_path = _write_project_manifest(tmp_path)
    _project_contract(tmp_path, _providers_block("d" * 64) + _cost_policy_block())
    log = _confirmed_log(tmp_path)
    status = routing._cli(_project_argv(tmp_path, log))
    captured = capsys.readouterr()
    assert status == 2
    assert "does not match the declared digest" in captured.err


def test_project_mode_refuses_an_identity_mismatch(tmp_path, capsys):
    """A locator is not an identity: the manifest at the pinned bytes declares
    another provider, and the join refuses rather than read generously."""
    document = _manifest_mapping()
    document["provider_id"] = "somebody-else"
    manifest_path = _write_project_manifest(tmp_path, document)
    digest = provider_manifest.manifest_digest(manifest_path)
    _project_contract(tmp_path, _providers_block(digest) + _cost_policy_block())
    log = _confirmed_log(tmp_path)
    status = routing._cli(_project_argv(tmp_path, log))
    captured = capsys.readouterr()
    assert status == 2
    assert "not an identity" in captured.err


def test_project_mode_refuses_a_missing_required_manifest(tmp_path, capsys):
    """`required` governs absence only, and the default is required: a declared
    locator with nothing installed blocks the report rather than exempting it."""
    _project_contract(tmp_path, _providers_block("e" * 64) + _cost_policy_block())
    log = _confirmed_log(tmp_path)
    status = routing._cli(_project_argv(tmp_path, log))
    captured = capsys.readouterr()
    assert status == 2
    assert "is not installed there" in captured.err


def test_project_mode_refuses_an_unreadable_contract(tmp_path, capsys):
    """An unreadable contract is a stated refusal (exit 2, a sentence), never
    a traceback and never an empty report."""
    from pathlib import Path

    (tmp_path / "PROJECT.yaml").write_text("project:\n\tname: tabbed\n", encoding="utf-8")
    log = _confirmed_log(tmp_path)
    status = routing._cli(_project_argv(tmp_path, log))
    captured = capsys.readouterr()
    assert status == 2
    assert "could not be read" in captured.err
    assert "Traceback" not in captured.err


def test_project_mode_a_metered_target_is_refused_whatever_it_costs(tmp_path, capsys):
    """Registration routes nothing (D31/D34): the metered manifest is declared,
    pinned and bound, and the report still refuses it — by routability's own
    hard deny and by the policy, which may never allow metered (D32)."""
    manifest_path = _write_project_manifest(
        tmp_path, _manifest_mapping(billing_overrides={"billing_mode": "metered_api"}))
    digest = provider_manifest.manifest_digest(manifest_path)
    _project_contract(tmp_path, _providers_block(digest) + _cost_policy_block())
    log = _confirmed_log(tmp_path)
    status = routing._cli(_project_argv(tmp_path, log, _capacity_document(tmp_path),
                                        extra=["--json"]))
    captured = capsys.readouterr()
    assert status == 0
    row = json.loads(captured.out)["rows"][0]
    assert row["routability"] == routing.NOT_ROUTABLE_BILLING
    assert row["eligible"] is False
    assert any("cost policy does not allow billing mode 'metered_api'" in reason
               for reason in row["reasons"])


def test_project_mode_a_policy_refused_mode_outranks_a_routable_route(
        tmp_path, capsys, monkeypatch):
    """THE order the task states: the project's billing policy is applied
    BEFORE any favourable eligibility or capacity conclusion. Here the route is
    fully established — pinned, authorised-by, credentialed, pool authorised,
    FRESH — and the policy still refuses the mode, so the row is not eligible
    and says so in the policy's own words."""
    import os

    manifest_path = _write_project_manifest(tmp_path)
    digest = provider_manifest.manifest_digest(manifest_path)
    _project_contract(tmp_path, _providers_block(digest) + _cost_policy_block(
        modes={"subscription": "refuse", "local": "allow",
               "prepaid_existing": "refuse", "metered_api": "refuse"}))
    log = _confirmed_log(tmp_path)

    monkeypatch.setattr(os, "environ", {"PATH": "/usr/bin:/bin"})
    status = routing._cli(_project_argv(
        tmp_path, log, _capacity_document(tmp_path),
        extra=["--environment-from-current-process", "--json"]))
    captured = capsys.readouterr()
    assert status == 0
    row = json.loads(captured.out)["rows"][0]
    assert row["routability"] == routing.NOT_ROUTABLE_BILLING, (
        "a mode the project's policy refuses is not ROUTABLE, whatever the route's own proof says"
    )
    assert _AUTHORIZED in row["reasons"], (
        "fixture is inert unless the route itself is established: the policy, not the route, "
        "must be the thing that refuses"
    )
    assert row["eligible"] is False
    assert any("cost policy does not allow billing mode 'subscription'" in reason
               for reason in row["reasons"])


def test_project_mode_an_unknown_target_is_not_routable_unknown(tmp_path, capsys):
    """`providers: []` states the project routes through no declared provider:
    the report renders and every row is NOT_ROUTABLE_UNKNOWN — a claim bound
    and honoured, never a guess and never a legacy exemption."""
    _project_contract(tmp_path, "providers: []\n" + _cost_policy_block())
    log = _confirmed_log(tmp_path)
    status = routing._cli(_project_argv(tmp_path, log, _capacity_document(tmp_path),
                                        extra=["--json"]))
    captured = capsys.readouterr()
    assert status == 0
    row = json.loads(captured.out)["rows"][0]
    assert row["routability"] == routing.NOT_ROUTABLE_UNKNOWN
    assert row["eligible"] is False
    assert any("no declared provider manifest covers this configuration" in reason
               for reason in row["reasons"])


def test_project_mode_a_poisoned_environment_name_refuses_the_route(
        tmp_path, capsys, monkeypatch):
    """Names only: a forbidden environment variable NAME poisons the route
    exactly as it does on the legacy path, and its VALUE never prints."""
    import os

    manifest_path = _write_project_manifest(tmp_path)
    digest = provider_manifest.manifest_digest(manifest_path)
    _project_contract(tmp_path, _providers_block(digest) + _cost_policy_block())
    log = _confirmed_log(tmp_path)

    monkeypatch.setattr(os, "environ", {"PATH": "/usr/bin:/bin",
                                        "VENDOR_A_API_KEY": "must-not-print"})
    status = routing._cli(_project_argv(
        tmp_path, log, _capacity_document(tmp_path),
        extra=["--environment-from-current-process", "--json"]))
    captured = capsys.readouterr()
    assert status == 0
    assert "must-not-print" not in captured.out
    row = json.loads(captured.out)["rows"][0]
    assert row["routability"] == routing.NOT_ROUTABLE_BILLING
    assert row["eligible"] is False


def test_project_mode_keeps_the_capacity_sources_own_freshness(tmp_path, capsys):
    """A STALE explicit capacity reading still refuses eligibility in project
    mode, at the same horizon the legacy path ages it against: the policy join
    changed the billing question, not the capacity question."""
    manifest_path = _write_project_manifest(tmp_path)
    digest = provider_manifest.manifest_digest(manifest_path)
    _project_contract(tmp_path, _providers_block(digest) + _cost_policy_block())
    log = _confirmed_log(tmp_path)

    status = routing._cli(_project_argv(
        tmp_path, log, _capacity_document(tmp_path, age_s=5 * 3600),
        extra=["--json"]))
    captured = capsys.readouterr()
    assert status == 0
    row = json.loads(captured.out)["rows"][0]
    assert row["pool"]["freshness"] == "STALE"
    assert row["eligible"] is False
    assert any("capacity reading is STALE" in reason for reason in row["reasons"])


def test_project_mode_refuses_a_clock_that_is_not_a_moment(tmp_path, capsys):
    manifest_path = _write_project_manifest(tmp_path)
    digest = provider_manifest.manifest_digest(manifest_path)
    _project_contract(tmp_path, _providers_block(digest) + _cost_policy_block())
    log = _confirmed_log(tmp_path)
    status = routing._cli(_project_argv(
        tmp_path, log, _capacity_document(tmp_path), extra=["--now", "nan"]))
    captured = capsys.readouterr()
    assert status == 2
    assert "not a finite instant" in captured.err


def test_project_is_refused_without_eligibility(tmp_path, capsys):
    """The routing-state path reads no project declarations: a `--project` it
    accepted there would be a flag that changed nothing while appearing to
    change everything. Refused, stated, never ignored."""
    log = _confirmed_log(tmp_path)
    _project_contract(tmp_path, "")
    status = routing._cli([str(log), "--project", str(tmp_path / "PROJECT.yaml")])
    captured = capsys.readouterr()
    assert status == 2
    assert "only with --eligibility" in captured.err


def test_project_mode_is_read_only_over_the_project_it_reads(tmp_path, capsys):
    """Eligibility reports and stores nothing: a real subprocess invocation
    over a synthetic project must leave every file byte-identical — contract,
    manifest, log and capacity document alike."""
    import hashlib
    import subprocess
    import sys
    from pathlib import Path

    root = Path(tmp_path)
    manifest_path = _write_project_manifest(root)
    digest = provider_manifest.manifest_digest(manifest_path)
    contract = _project_contract(root, _providers_block(digest) + _cost_policy_block())
    log = _confirmed_log(root)
    capacity_doc = _capacity_document(root)

    def snapshot():
        return {
            str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(root.rglob("*")) if path.is_file()
        }

    before = snapshot()
    result = subprocess.run(
        [sys.executable, str(Path(routing.__file__).parent / "routing.py"),
         "--eligibility", "--observations", str(log), "--task-class", "T",
         "--project", str(contract), "--capacity", str(capacity_doc),
         "--now", str(_PINNED_NOW)],
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert "Traceback" not in result.stderr
    assert snapshot() == before, "the eligibility report wrote something"


def test_the_legacy_manifest_and_pool_invocation_is_unchanged(tmp_path, capsys, monkeypatch):
    """The 2.5/2.6 explicit invocation keeps its own report semantics: no
    project, no policy, the caller's manifest and pools governing as before."""
    import os

    log = _confirmed_log(tmp_path)
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(_manifest_mapping()), encoding="utf-8")
    monkeypatch.setattr(os, "environ", {"PATH": "/usr/bin:/bin"})
    status = routing._cli(
        ["--eligibility", "--observations", str(log), "--task-class", "T",
         "--manifest", str(manifest_path), "--authorised-pool", "vendor-a-membership",
         "--environment-from-current-process", "--capacity",
         str(_capacity_document(tmp_path)), "--now", str(_PINNED_NOW), "--json"])
    captured = capsys.readouterr()
    assert status == 0, captured.err
    payload = json.loads(captured.out)
    row = payload["rows"][0]
    assert row["routability"] == provider_manifest.ROUTABLE
    assert row["eligible"] is True
    assert "project mode" not in " ".join(payload["notes"]), (
        "a report with no --project must not carry project-mode disclosures"
    )


# --- the API control: `eligibility_report(cost_policy=...)` --------------------


def _policy(pools=("vendor-a-membership",), allowed=("subscription", "local"), pool_modes=None):
    """A CostPolicy over the whole declared vocabulary, so a case can vary one
    disposition and be refused for that alone."""
    return capacity.CostPolicy(
        authorised_pools=tuple(pools),
        mode_dispositions={
            mode: (capacity.ALLOW if mode in allowed else capacity.REFUSE_MODE)
            for mode in provider_manifest.BILLING_MODES
        },
        pool_modes={} if pool_modes is None else pool_modes,
    )


def test_the_report_applies_the_cost_policy_before_a_favourable_conclusion(tmp_path):
    log = _confirmed_log(tmp_path)
    manifest = _provider_manifest()
    pool = capacity.Pool(pool_id="vendor-a-membership", remaining=100, unit="req",
                         observed_at=_pinned_iso(_PINNED_NOW - 60))
    refused = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[manifest], capacity_pools=[pool],
        environment={}, now=_PINNED_NOW, cost_policy=_policy(allowed=("local",)))
    row = refused.rows[0]
    assert row.routability == routing.NOT_ROUTABLE_BILLING, (
        "a mode the project's policy refuses is not ROUTABLE, whatever the route's own proof says"
    )
    assert _AUTHORIZED in row.reasons, (
        "fixture is inert: the route itself must be established so the POLICY refuses it"
    )
    assert row.eligible is False
    assert any("cost policy does not allow billing mode 'subscription'" in reason
               for reason in row.reasons)

    allowed = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[manifest], capacity_pools=[pool],
        environment={}, now=_PINNED_NOW, cost_policy=_policy())
    assert allowed.rows[0].eligible is True


def test_eligibility_refuses_pool_modes_mismatch_as_billing_disposition(tmp_path):
    log = _confirmed_log(tmp_path)
    # Exercise the mismatch override when the underlying fingerprint already
    # has another refusal disposition.
    manifest = _provider_manifest(billing_overrides={"authorised_by": None})
    pool = _native_pool()
    policy = _policy(pool_modes={"vendor-a-membership": "local"})
    report = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[manifest], capacity_pools=[pool],
        environment={}, now=_PINNED_NOW, cost_policy=policy)
    row = report.rows[0]
    reason = next(reason for reason in row.reasons if "billing_mode mismatch" in reason)
    assert row.routability == routing.NOT_ROUTABLE_BILLING
    assert row.disposition == routing.NOT_ROUTABLE_BILLING
    assert row.eligible is False
    assert reason in row.reasons
    assert reason in next(line for line in report.render().splitlines()
                          if line.strip().startswith("billing:"))


def test_the_cost_policies_pools_are_authoritative_not_merged(tmp_path):
    """A caller's `authorised_pools` are not unioned with the policy's: the
    pinned policy is replaced-with never added-to, so a pool it does not name
    stays unauthorised however the caller spells it."""
    log = _confirmed_log(tmp_path)
    manifest = _provider_manifest()
    report = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[manifest],
        authorised_pools=["vendor-a-membership"], environment={},
        cost_policy=_policy(pools=(), allowed=("subscription", "local")))
    row = report.rows[0]
    assert row.routability == routing.NOT_ROUTABLE_UNAUTHORISED
    assert row.eligible is False


def test_without_a_cost_policy_the_callers_pools_still_govern(tmp_path):
    """The regression guard for every existing caller: `cost_policy=None` (the
    default) keeps the caller's authorised pools and the legacy verdict."""
    log = _confirmed_log(tmp_path)
    manifest = _provider_manifest()
    report = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[manifest],
        authorised_pools=["vendor-a-membership"], environment={})
    assert report.rows[0].routability == provider_manifest.ROUTABLE


def test_a_policy_object_nobody_can_read_is_refused(tmp_path):
    log = _confirmed_log(tmp_path)
    with pytest.raises(routing.RoutingError, match="not a capacity.CostPolicy"):
        routing.eligibility_report(log, task_class="T", cost_policy=object())


# =============================================================================
# Routing edge cases recorded against the
# accepted project-CLI baseline. Every test names the baseline behaviour it
# refuses, and every control keeps a refusal the repairs must not soften.
# =============================================================================


# --- An exact repeated manifest is one declaration ------------------------


def test_an_exact_repeated_manifest_is_one_declaration_not_two_surfaces(tmp_path):
    """The same manifest instance supplied twice put two (manifest,
    surface) pairs off ONE declaration in front of the ambiguity count, so a
    valid single route was refused as NOT_ROUTABLE_UNKNOWN with the falsehood
    that its client "occurs on 2 surfaces". A repeat is one declaration: the
    report over the repeated list is the report over the single one."""
    log = _confirmed_log(tmp_path)
    manifest = _provider_manifest()
    single = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[manifest],
        authorised_pools=["vendor-a-membership"], environment={})
    assert single.rows[0].provider_id == "vendor-a-plan", (
        "fixture is inert: the single manifest never matched"
    )
    assert single.rows[0].routability == provider_manifest.ROUTABLE, (
        "fixture is inert: the single route must be established"
    )
    repeated = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[manifest, manifest],
        authorised_pools=["vendor-a-membership"], environment={})
    assert repeated.rows == single.rows, "one declaration supplied twice changed the route"
    assert repeated.rows[0].provider_id == "vendor-a-plan"
    joined = " ".join(repeated.rows[0].reasons)
    assert "surfaces" not in joined and "ambiguous" not in joined


def test_an_equal_manifest_value_supplied_twice_is_still_one_declaration(tmp_path):
    """The same rule on VALUES, not only instances: two loads of one manifest
    document are equal as whole manifests, and equality of the entire
    declaration — never of a provider id, client or vendor alone — is what
    makes a repeat a repeat."""
    log = _confirmed_log(tmp_path)
    one = _provider_manifest()
    two = provider_manifest.ProviderManifest.from_mapping(_manifest_mapping())
    assert one is not two and one == two, "fixture is inert: the values differ"
    report = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[one, two],
        authorised_pools=["vendor-a-membership"], environment={})
    row = report.rows[0]
    assert row.provider_id == "vendor-a-plan"
    assert row.routability == provider_manifest.ROUTABLE
    assert not any("ambiguous" in reason for reason in row.reasons)


def test_genuinely_distinct_manifests_still_refuse_whatever_the_permutation(tmp_path):
    """Controls on the other side of the repair: distinct manifests sharing a
    client at one vendor are an ambiguity in every permutation, with repeats
    beside them or without, and the refusal counts DECLARED MANIFESTS (2),
    never supplied list entries."""
    log = _confirmed_log(tmp_path)
    one = _provider_manifest(provider_id="plan-one", pool_id="pool-one")
    two = _provider_manifest(provider_id="plan-two", pool_id="pool-two",
                             billing_overrides={"authorised_by": None})
    for order in ([one, two], [two, one], [one, one, two], [one, two, two],
                  [two, one, one], [two, two, one]):
        report = routing.eligibility_report(
            log, task_class="T", purpose=ROUTINE, manifests=order,
            authorised_pools=["pool-one", "pool-two"], environment={})
        row = report.rows[0]
        assert row.routability == routing.NOT_ROUTABLE_UNKNOWN and row.eligible is False
        assert any(
            "2 declared manifests match client worker-a@gateway-a.example at vendor "
            "vendor-a; an ambiguous route is refused rather than resolved by list order"
            in reason for reason in row.reasons
        ), f"a distinct conflict was resolved, miscounted or made order-dependent: {order}"


def test_a_repeated_two_surface_manifest_still_refuses_on_two_surfaces(tmp_path):
    """One manifest declaring its client on two surfaces is ONE manifest with
    an ambiguous surface. Repeated or not, the refusal says 2 surfaces — never
    the 4 a repeated list entry used to manufacture."""
    log = _confirmed_log(tmp_path)
    client = "worker-a@gateway-a.example"
    manifest = _provider_manifest(surfaces=[
        {"surface": "cli-a", "client": client, "protocol": "anthropic-compatible"},
        {"surface": "cli-b", "client": client, "protocol": "anthropic-compatible"},
    ])
    for order in ([manifest], [manifest, manifest]):
        report = routing.eligibility_report(
            log, task_class="T", purpose=ROUTINE, manifests=order,
            authorised_pools=["vendor-a-membership"], environment={})
        assert any(f"manifest vendor-a-plan declares client {client} on 2 surfaces; "
                   "an ambiguous route is refused" in reason
                   for reason in report.rows[0].reasons), (
            f"a genuine two-surface declaration was miscounted over {len(order)} entries"
        )


def test_a_repeated_vendor_fallback_manifest_matches_once(tmp_path):
    """The vendor-fallback branch miscounted repeats the same way: one manifest
    at the row's vendor that does not declare its client, supplied twice, read
    as "2 declared manifests carry vendor". One declaration, one match."""
    log = _confirmed_log(tmp_path)
    manifest = _provider_manifest(client="worker-x@gateway-a.example")
    single = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[manifest],
        authorised_pools=["vendor-a-membership"], environment={})
    assert single.rows[0].provider_id == "vendor-a-plan", (
        "fixture is inert: the vendor match never happened"
    )
    repeated = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[manifest, manifest],
        authorised_pools=["vendor-a-membership"], environment={})
    assert repeated.rows == single.rows
    assert not any("ambiguous" in reason for reason in repeated.rows[0].reasons)


def test_a_repeated_manifest_is_named_once_where_the_row_names_declarers(tmp_path):
    """The row that names which other manifests declare its client counts
    declarations too: a repeated one is named once, never
    `plan-b, plan-b, plan-c`. (The fixture needs the vendor-fallback shape —
    the row's own vendor undeclares its client while two OTHER vendors declare
    it — because that is the row that names its declarers.)"""
    log = _confirmed_log(tmp_path)
    home = _provider_manifest(provider_id="plan-a", vendor="vendor-a",
                              client="worker-x@gateway-a.example", pool_id="pool-a")
    other_b = _provider_manifest(provider_id="plan-b", vendor="vendor-b", pool_id="pool-b")
    other_c = _provider_manifest(provider_id="plan-c", vendor="vendor-c", pool_id="pool-c")
    report = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[home, other_b, other_c, other_b],
        authorised_pools=["pool-a", "pool-b", "pool-c"], environment={})
    row = report.rows[0]
    assert row.provider_id == "plan-a", "fixture is inert: the row must match its own vendor"
    reasons = " ".join(row.reasons)
    assert ("client worker-a@gateway-a.example is declared by other manifests: "
            "plan-b, plan-c") in reasons
    assert "plan-b, plan-b" not in reasons, "one declaration was named as two"


def test_the_cli_joins_one_manifest_file_declared_twice(tmp_path):
    """The repeated `--manifest` case as the process a coordinator runs: one
    file named by two flags loads one declaration twice, and the report joins
    it rather than refusing an ambiguity that does not exist."""
    import subprocess
    import sys
    from pathlib import Path

    log = _confirmed_log(tmp_path)
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(_manifest_mapping()), encoding="utf-8")
    process = subprocess.run(
        [sys.executable, str(Path(routing.__file__).resolve()), "--eligibility",
         "--observations", str(log), "--task-class", "T",
         "--manifest", str(manifest_path), "--manifest", str(manifest_path),
         "--authorised-pool", "vendor-a-membership", "--json"],
        capture_output=True, text=True, timeout=120)
    assert process.returncode == 0, (
        "the CLI refused a report over one manifest file:\n" + process.stderr[-600:]
    )
    assert "Traceback" not in process.stderr
    payload = json.loads(process.stdout)
    row = payload["rows"][0]
    assert row["provider_id"] == "vendor-a-plan", "one file named twice read as an ambiguity"
    assert row["billing_pool_id"] == "vendor-a-membership"
    assert not any("ambiguous" in reason or "surfaces" in reason
                   for reason in row["reasons"])


# --- Calculated human diagnostics are bounded -----------------------------


def test_a_ten_thousand_character_pool_id_bounds_the_reason_and_the_render(tmp_path):
    """A 10005-character billing pool id — a legal slug, whose shape
    `provider_manifest` validates and whose length nothing bounds — rode
    `routability`'s own ROUTABLE sentence out as a ten-thousand-character
    reason and a twenty-thousand-character single-row human render. The
    sentence a human reads is bounded, visibly where cut; the identity the row
    joins on is not truncated at all."""
    log = _confirmed_log(tmp_path)
    pool_id = "p" * 10005
    manifest = _provider_manifest(pool_id=pool_id)
    report = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[manifest],
        authorised_pools=[pool_id], environment={})
    row = report.rows[0]
    assert row.routability == provider_manifest.ROUTABLE, (
        "fixture is inert: the long pool id must ride an ESTABLISHED route's own sentence"
    )
    # MACHINE IDENTITY IS EXACT: the join key is never truncated.
    assert row.billing_pool_id == pool_id and len(row.billing_pool_id) == 10005
    assert report.as_dict()["rows"][0]["billing_pool_id"] == pool_id
    # ... while every reason a human reads is bounded, visibly where cut.
    assert all(len(reason) < 512 for reason in row.reasons)
    assert any(reason.endswith("…") for reason in row.reasons), (
        "the long reason was cut without showing the cut"
    )
    rendered = report.render()
    assert len(rendered) < 6000, f"a single-row human render ran to {len(rendered)} characters"
    assert pool_id not in rendered
    # The head of the explanation survives the cut — truncation keeps what the
    # sentence opened with and shows the cut, rather than dropping the reason.
    assert "subscription route to" in rendered, "the explanation lost its meaning"
    assert "ROUTABLE" in rendered and "(2 observation(s))" in rendered, (
        "facts or counts were dropped rather than bounded"
    )


def test_an_ordinary_pool_ids_reason_is_carried_unchanged(tmp_path):
    """The control beside the bound: under it, nothing changes. The established
    route's sentence — the one a coordinator reads every day — is carried word
    for word, in the row and in the render."""
    log = _confirmed_log(tmp_path)
    manifest = _provider_manifest()
    report = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[manifest],
        authorised_pools=["vendor-a-membership"], environment={})
    expected = ("vendor-a-plan: subscription route to 'vendor-a-membership' is authorised, "
                "credentialed and carries no metered fallback")
    assert expected in report.rows[0].reasons
    assert expected in report.render()
    assert all(len(reason) < 512 for reason in report.rows[0].reasons)


def test_a_long_quarantine_sentence_is_bounded_where_a_row_echoes_it(tmp_path):
    """A caller's quarantine sentence rides a row's reason verbatim; a
    four-thousand-character one must read bounded — cut visibly, never
    stripped — while the quarantine EVIDENCE keeps the whole sentence and the
    refusal beside it keeps its meaning."""
    log = _confirmed_log(tmp_path)
    manifest = _provider_manifest()
    sentence = "s" * 4000
    report = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[manifest],
        authorised_pools=["vendor-a-membership"], environment={},
        quarantined_pools={"vendor-a-membership": sentence})
    row = report.rows[0]
    echo = next(reason for reason in row.reasons if "was quarantined" in reason)
    assert echo.startswith(
        "the capacity observation for pool vendor-a-membership was quarantined: ")
    assert len(echo) < 512 and echo.endswith("…")
    assert len(report.render()) < 6000
    assert report.quarantined == (sentence,), "the evidence sentence itself was trimmed"
    assert any(f"refusal class: {capacity.RefusalClass.BILLING_POLICY}" in reason
               for reason in row.reasons)


def test_the_cli_bounds_a_huge_pool_id_in_the_human_render_and_keeps_the_join_key(
        tmp_path, capsys, monkeypatch):
    """The 21118-character single-row human render of the finding, through the
    real command: bounded under 6000 characters with the truncation visible,
    while `--json` carries the 10005-character billing pool id exactly — the
    machine identity a join needs is never the sentence a human reads."""
    import os

    pool_id = "p" * 10005
    manifest_path = tmp_path / "manifest-huge.json"
    manifest_path.write_text(json.dumps(_manifest_mapping(pool_id=pool_id)), encoding="utf-8")
    log = _confirmed_log(tmp_path)
    monkeypatch.setattr(os, "environ", {"PATH": "/usr/bin:/bin"})
    argv = ["--eligibility", "--observations", str(log), "--task-class", "T",
            "--manifest", str(manifest_path), "--authorised-pool", pool_id,
            "--environment-from-current-process"]
    assert routing._cli(argv) == 0
    printed = capsys.readouterr().out
    assert len(printed) < 6000, f"the human render ran to {len(printed)} characters"
    assert pool_id not in printed
    assert any(line.endswith("…") for line in printed.splitlines()), (
        "the truncation was not visible"
    )
    assert all(len(line) < 600 for line in printed.splitlines())

    assert routing._cli(argv + ["--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    row = payload["rows"][0]
    assert row["billing_pool_id"] == pool_id, "the join key was truncated in machine output"
    assert row["routability"] == provider_manifest.ROUTABLE
    assert all(len(reason) < 512 for reason in row["reasons"])
    assert not any(pool_id in reason for reason in row["reasons"])


def test_the_cli_bounds_a_long_quarantined_pool_id_and_its_sentences(
        tmp_path, capsys, monkeypatch):
    """Long quarantined identifiers as well as long reasons: an established
    route with a 10005-character pool id AND a quarantined capacity element
    carrying that id — so the id reaches the report through two sentences at
    once — renders bounded, and the id itself never appears in full."""
    import os

    pool_id = "p" * 10005
    manifest_path = tmp_path / "manifest-huge.json"
    manifest_path.write_text(json.dumps(_manifest_mapping(pool_id=pool_id)), encoding="utf-8")
    capacity_doc = tmp_path / "capacity.json"
    capacity_doc.write_text(json.dumps({"pools": [
        {"pool_id": pool_id, "remaining": -5}]}), encoding="utf-8")
    log = _confirmed_log(tmp_path)
    monkeypatch.setattr(os, "environ", {"PATH": "/usr/bin:/bin"})
    status = routing._cli(
        ["--eligibility", "--observations", str(log), "--task-class", "T",
         "--manifest", str(manifest_path), "--authorised-pool", pool_id,
         "--environment-from-current-process", "--capacity", str(capacity_doc), "--json"])
    assert status == 0
    payload = json.loads(capsys.readouterr().out)
    row = payload["rows"][0]
    assert row["billing_pool_id"] == pool_id
    assert row["routability"] == provider_manifest.ROUTABLE, (
        "fixture is inert: the established route's own long sentence must be present"
    )
    assert len(payload["quarantined"]) == 1
    assert all(len(reason) < 512 for reason in row["reasons"])
    assert all(len(sentence) < 512 for sentence in payload["quarantined"]), (
        "a quarantine sentence the CLI renders as a note was not bounded"
    )
    assert not any(pool_id in reason for reason in row["reasons"])
    assert not any(pool_id in sentence for sentence in payload["quarantined"])
    assert not any(pool_id in note for note in payload["notes"])
    assert any("was quarantined" in reason for reason in row["reasons"]), (
        "the quarantine fact was dropped rather than bounded"
    )


# --- The API's global quarantine evidence ---------------------------------


def test_the_report_counts_a_supplied_quarantine_even_where_no_row_joins_it(tmp_path):
    """`eligibility_report(quarantined_pools={'broken': ...})` over a valid
    EMPTY observation log reported `quarantined=()`. One supplied named entry
    is one counted sentence whether or not any row joins it — a quarantine is
    a fact about the capacity document, not about the rows that happened to
    match it."""
    log = tmp_path / "observations.jsonl"
    log.write_text("", encoding="utf-8")  # a valid log with no observation at all
    sentence = "pool broken could not be read: synthetic unreadable capacity"
    report = routing.eligibility_report(
        str(log), task_class="T", purpose=ROUTINE, quarantined_pools={"broken": sentence})
    assert report.rows == ()
    assert report.quarantined == (sentence,)
    assert report.as_dict()["quarantined"] == [sentence]


def test_quarantine_counts_are_zero_one_and_many_as_supplied(tmp_path):
    """Zero, one and many, in the order supplied: nothing is counted that was
    not named, and nothing named goes uncounted."""
    log = _confirmed_log(tmp_path)
    assert routing.eligibility_report(log, task_class="T").quarantined == ()
    assert routing.eligibility_report(
        log, task_class="T", quarantined_pools={}).quarantined == ()
    one = routing.eligibility_report(log, task_class="T",
                                     quarantined_pools={"broken": "sentence one"})
    assert one.quarantined == ("sentence one",)
    many = routing.eligibility_report(log, task_class="T", quarantined_pools={
        "broken": "sentence one", "also-broken": "sentence two", "third": "sentence three"})
    assert many.quarantined == ("sentence one", "sentence two", "sentence three")


def test_a_row_level_quarantine_keeps_its_sentence_and_is_counted_once(tmp_path):
    """Row-level association is unchanged and the global count does not double
    it: one named quarantine joined by one row is ONE sentence in
    `quarantined` and one quarantine reason on the row."""
    log = _confirmed_log(tmp_path)
    manifest = _provider_manifest()
    sentence = "pool vendor-a-membership could not be read: remaining is a negative number"
    report = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[manifest],
        authorised_pools=["vendor-a-membership"], environment={},
        quarantined_pools={"vendor-a-membership": sentence})
    row = report.rows[0]
    assert row.pool is None
    assert any(f"the capacity observation for pool vendor-a-membership was quarantined: "
               f"{sentence}" in reason for reason in row.reasons)
    assert report.quarantined == (sentence,), "the row's echo was counted a second time"


def test_the_cli_keeps_per_element_quarantine_counts_over_the_api_named_entries(
        tmp_path, capsys):
    """CLI parity: the CLI's per-element sentences — unnamed rows included —
    still REPLACE the API's named-entry evidence rather than joining it, so
    three quarantined elements are three sentences, not the two named entries
    and never five."""
    log = _confirmed_log(tmp_path)
    capacity_doc = tmp_path / "capacity.json"
    capacity_doc.write_text(json.dumps({"pools": [
        ["not", "a", "mapping"],
        {"pool_id": "vendor-a-membership", "remaining": -5},
        {"pool_id": "pool-other", "remaining": -5},
    ]}), encoding="utf-8")
    status = routing._cli(["--eligibility", "--observations", str(log), "--task-class", "T",
                           "--capacity", str(capacity_doc), "--json"])
    assert status == 0
    payload = json.loads(capsys.readouterr().out)
    assert len(payload["quarantined"]) == 3, "the CLI's per-element counts changed"
    assert payload["quarantined"][0] == "a pool element is a list, not a mapping"
    _pool, named = routing._read_capacity_pool_entry(
        {"pool_id": "vendor-a-membership", "remaining": -5})
    _other, named_other = routing._read_capacity_pool_entry(
        {"pool_id": "pool-other", "remaining": -5})
    assert payload["quarantined"][1] == named and payload["quarantined"][2] == named_other
    api = routing.eligibility_report(log, task_class="T", quarantined_pools={
        "vendor-a-membership": named, "pool-other": named_other})
    assert list(api.quarantined) == [named, named_other], (
        "the API's named-entry evidence is the named subset, one sentence each"
    )


def test_the_cli_counts_a_quarantine_that_no_row_joins(tmp_path, capsys):
    """The empty-log case through the command: a capacity document with one
    named quarantined element and a log with no row still reports one
    quarantine sentence and zero rows."""
    log = tmp_path / "observations.jsonl"
    log.write_text("", encoding="utf-8")
    capacity_doc = tmp_path / "capacity.json"
    capacity_doc.write_text(json.dumps({"pools": [
        {"pool_id": "broken", "remaining": -5}]}), encoding="utf-8")
    status = routing._cli(["--eligibility", "--observations", str(log), "--task-class", "T",
                           "--capacity", str(capacity_doc), "--json"])
    assert status == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["rows"] == []
    assert len(payload["quarantined"]) == 1
    assert "pool broken could not be read" in payload["quarantined"][0]


# =============================================================================
# the billing line explains the billing verdict
# with billing evidence, never with whichever general reason sits first
#
# `reasons` leads with the eligibility predicate's own sentences, so the render
# quoting `reasons[0]` after the disposition printed a CRITICAL row's
# availability refusal on a `billing: ROUTABLE` line while the authorized
# subscription sentence — separately sourced from the owner `routability` and
# the policy join — sat later in the same tuple. Every test below pins the
# provenance of that one line.
# =============================================================================


def _billing_line(rendered: str) -> str:
    """The one `billing:` line of a render, alone — so an assertion on it
    cannot pass because the same sentence appeared on some other line."""
    lines = [line for line in rendered.splitlines() if line.lstrip().startswith("billing:")]
    assert len(lines) == 1, f"expected exactly one billing line, found {len(lines)}"
    return lines[0]


_AUTHORIZED = ("vendor-a-plan: subscription route to 'vendor-a-membership' is authorised, "
               "credentialed and carries no metered fallback")


def test_the_billing_line_of_a_critical_row_carries_the_billing_evidence(tmp_path):
    """The finding itself: a CRITICAL row over a fully authorized, credentialed
    subscription route is refused — availability is UNKNOWN in every report —
    and its billing line must explain the ROUTABLE verdict with the authorized
    subscription sentence, not with the availability refusal that happens to
    sit first among the row's general reasons."""
    log = _confirmed_log(tmp_path)
    manifest = _provider_manifest()
    report = routing.eligibility_report(
        log, task_class="T", purpose=CRITICAL, manifests=[manifest], capacity_pools=[_fresh_pool()],
        authorised_pools=["vendor-a-membership"], environment={})
    row = report.rows[0]
    assert row.routability == provider_manifest.ROUTABLE, "fixture is inert: the route must be established"
    assert row.eligible is False, "fixture is inert: a CRITICAL row is never eligible from a report"
    # The verdict and its reasons are unchanged: availability still refuses the
    # row, first among the general reasons, and the authorized sentence is there.
    assert row.reasons[0].startswith("availability at this configuration is not established")
    assert _AUTHORIZED in row.reasons
    # THE LINE: billing evidence beside the billing verdict.
    line = _billing_line(report.render())
    assert line == f"    billing: {provider_manifest.ROUTABLE} — {_AUTHORIZED}"
    assert "not established by a dispatch" not in line, (
        "the billing line explained a billing verdict with the availability refusal"
    )
    # The availability refusal still renders, on its own reason line.
    assert any(rendered_line.lstrip().startswith("reason:")
               and "not established by a dispatch" in rendered_line
               for rendered_line in report.render().splitlines())
    # Structured provenance and exact machine identity.
    assert row.billing_reasons[0] == _AUTHORIZED
    payload = report.as_dict()
    assert payload["rows"][0]["billing_reasons"][0] == _AUTHORIZED
    assert payload["rows"][0]["billing_pool_id"] == "vendor-a-membership"
    assert payload["rows"][0]["routability"] == provider_manifest.ROUTABLE


def test_the_billing_line_of_an_eligible_routine_row_keeps_the_authorized_sentence(tmp_path):
    """The control that worked only by accident: an eligible ROUTINE row has no
    predicate refusal, so reasons[0] happened to be the authorized sentence.
    Provenance now says so on purpose, and the sentence is unchanged."""
    log = _confirmed_log(tmp_path)
    manifest = _provider_manifest()
    report = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[manifest], capacity_pools=[_fresh_pool()],
        authorised_pools=["vendor-a-membership"], environment={})
    assert report.rows[0].eligible is True, "fixture is inert: the routine row must be eligible"
    assert _billing_line(report.render()) == f"    billing: {provider_manifest.ROUTABLE} — {_AUTHORIZED}"
    assert report.rows[0].billing_reasons == (_AUTHORIZED,)


@pytest.mark.parametrize("purpose", routing.PURPOSES)
def test_the_billing_line_names_the_owners_refusal_not_the_predicates_restatement(
        tmp_path, purpose):
    """An unauthorized subscription route: `routability`'s own sentence names
    what is missing (authorised_by, the pool), while the predicate's restatement
    (`billing safety refuses this route: …`) only repeats the disposition word.
    The line carries the owner's sentence; the restatement stays a reason."""
    log = _confirmed_log(tmp_path)
    manifest = _provider_manifest(billing_overrides={"authorised_by": None})
    report = routing.eligibility_report(log, task_class="T", purpose=purpose,
                                        manifests=[manifest], environment={})
    row = report.rows[0]
    assert row.routability == routing.NOT_ROUTABLE_UNAUTHORISED, (
        "fixture is inert: the route must be unauthorized"
    )
    line = _billing_line(report.render())
    assert "vendor-a-plan: a subscription route needs authorised_by set and its pool" in line
    assert "an ambiguous reading" not in line
    assert "billing safety refuses this route" not in line, (
        "the line quoted the predicate's restatement instead of the owner's evidence"
    )
    assert any("billing safety refuses this route" in reason for reason in row.reasons), (
        "the predicate's own sentences must stay among the row's reasons"
    )
    assert row.billing_reasons[0].startswith("vendor-a-plan: a subscription route needs")


def test_the_billing_line_of_a_metered_route_carries_the_hard_deny_sentence(tmp_path):
    log = _confirmed_log(tmp_path)
    manifest = _provider_manifest(billing_overrides={"billing_mode": "metered_api"})
    report = routing.eligibility_report(log, task_class="T", purpose=CRITICAL,
                                        manifests=[manifest], environment={})
    assert report.rows[0].routability == routing.NOT_ROUTABLE_BILLING
    line = _billing_line(report.render())
    assert "billing_mode is 'metered_api'; a metered route is hard-denied" in line
    assert "metered_api" in report.rows[0].billing_reasons[0]


def test_the_billing_line_of_a_poisoned_route_carries_the_poison_sentence(tmp_path):
    """A forbidden environment NAME poisons the route (names only, never a
    value): the owner's sentence says which billing flag went true, and that —
    not the CRITICAL availability refusal in front of it — is the line."""
    log = _confirmed_log(tmp_path)
    manifest = _provider_manifest()
    report = routing.eligibility_report(
        log, task_class="T", purpose=CRITICAL, manifests=[manifest],
        authorised_pools=["vendor-a-membership"], environment={"VENDOR_A_API_KEY": ""})
    assert report.rows[0].routability == routing.NOT_ROUTABLE_BILLING
    line = _billing_line(report.render())
    assert "metered_fallback_enabled is true; a route with a live metered fallback" in line
    assert "not established by a dispatch" not in line


@pytest.mark.parametrize("purpose", (ROUTINE, CRITICAL))
def test_the_billing_line_of_a_missing_route_names_the_missing_manifest(tmp_path, purpose):
    """No manifest covers the configuration: the route verdict is this module's
    own join sentence, and the line must carry it — including for CRITICAL,
    where the predicate's billing-safety restatement sits first in `reasons`."""
    log = _confirmed_log(tmp_path)
    report = routing.eligibility_report(log, task_class="T", purpose=purpose, manifests=())
    row = report.rows[0]
    assert row.routability == routing.NOT_ROUTABLE_UNKNOWN, purpose
    line = _billing_line(report.render())
    assert "no declared provider manifest covers this configuration" in line, purpose
    assert row.billing_reasons[0] == "no declared provider manifest covers this configuration", purpose


def test_the_billing_line_of_an_ambiguous_match_carries_the_ambiguity(tmp_path):
    """A matching failure is route evidence: two manifests declaring one client
    at one vendor refuse the route in the matcher's own words, and the billing
    line says so rather than quoting the CRITICAL refusal in front of it."""
    log = _confirmed_log(tmp_path)
    one = _provider_manifest(provider_id="plan-one", pool_id="pool-one")
    two = _provider_manifest(provider_id="plan-two", pool_id="pool-two",
                             billing_overrides={"authorised_by": None})
    report = routing.eligibility_report(
        log, task_class="T", purpose=CRITICAL, manifests=[one, two],
        authorised_pools=["pool-one", "pool-two"], environment={})
    row = report.rows[0]
    assert row.routability == routing.NOT_ROUTABLE_UNKNOWN and row.eligible is False
    line = _billing_line(report.render())
    assert "2 declared manifests match client worker-a@gateway-a.example" in line
    assert "an ambiguous route is refused rather than resolved by list order" in line
    assert "not established by a dispatch" not in line


def test_a_policy_refused_route_states_the_refusal_first_and_keeps_the_owners_sentence_after_it(
        tmp_path):
    """A project policy denial (D32): the route itself is established, but the
    project refuses its mode, so the line states the refusal first beside
    NOT_ROUTABLE_BILLING — never the owner's authorized sentence beside a
    ROUTABLE word — while the owner's sentence stays in the row's reasons and
    in the machine's `billing_reasons`, after the refusal."""
    log = _confirmed_log(tmp_path)
    manifest = _provider_manifest()
    pool = capacity.Pool(pool_id="vendor-a-membership", remaining=100, unit="req",
                         observed_at=_pinned_iso(_PINNED_NOW - 60))
    report = routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[manifest], capacity_pools=[pool],
        environment={}, now=_PINNED_NOW, cost_policy=_policy(allowed=("local",)))
    row = report.rows[0]
    assert row.routability == routing.NOT_ROUTABLE_BILLING and row.eligible is False
    assert _AUTHORIZED in row.reasons, (
        "fixture is inert: the route must be established so the POLICY refuses it"
    )
    refusal = ("the project's cost policy does not allow billing mode 'subscription'; a mode it "
               "does not positively name 'allow' is refused, never presumed (D29)")
    assert refusal in row.reasons
    assert refusal in row.billing_reasons, "the policy refusal is billing evidence of the row"
    line = _billing_line(report.render())
    assert line == f"    billing: {routing.NOT_ROUTABLE_BILLING} — {refusal}"
    assert any(rendered_line.lstrip().startswith("reason:") and refusal in rendered_line
               for rendered_line in report.render().splitlines())
    assert report.as_dict()["rows"][0]["billing_reasons"] == [refusal, _AUTHORIZED]


# =============================================================================
# the ranked route's own render is bounded, source or not
# =============================================================================


def _assert_route_render_is_bounded(rendered: str) -> None:
    """The rendering criteria, in one place: no line a terminal cannot show, no control
    character or invisible character it would act on, and no line the source
    text tried to start."""
    lines = rendered.splitlines()
    assert all(len(line) < 600 for line in lines), (
        next((line for line in lines if len(line) >= 600), "")[:640]
    )
    assert all(character == "\n" or ord(character) >= 32 for character in rendered), (
        "a control character reached the route's human render"
    )
    assert chr(0x202E) not in rendered and chr(0x200B) not in rendered, (
        "an invisible character reached the route's human render"
    )


def test_the_route_report_bounds_a_hostile_subject_reason_considered_and_note():
    """A report whose subject carried a
    ten-thousand-character producer with a newline and a forged status line
    inside it rendered 10102 characters and preserved the injected line as a
    line of its own. Every human field the render echoes is now bounded, with
    the cut visible, while the report's own fields — and `as_dict` — keep the
    exact values a machine joins on."""
    hostile_producer = "x" * 10000 + "\nFAKE STATUS"
    forged_note = "n" * 4000 + "\nFORGED NOTE"
    forged_reason = "r" * 4000 + "\nINJECTED REASON"
    forged_considered = "m" * 4000 + " for SEAT: eligible, ranked lower"
    report = routing.RouteReport(
        task_class="synthetic\n\x1b]0;pwned\x07",
        subject=routing.Derivation(producer=hostile_producer, session="s" * 4000,
                                   provider="p" * 4000),
        seats=[{"role": Role("SEAT"), "candidate": None,
                "reasons": [forged_reason]}],
        considered=[forged_considered],
        notes=[forged_note],
    )
    rendered = report.render()
    assert len(rendered) < 2000, (
        f"a report whose every field is hostile rendered to {len(rendered)} characters"
    )
    _assert_route_render_is_bounded(rendered)
    lines = rendered.splitlines()
    # NO FORGED LINE: none of the injected sentences survived as a line, and
    # the huge fields show as bounded echoes rather than as themselves.
    assert not any(line.startswith(("FAKE STATUS", "INJECTED REASON", "FORGED NOTE"))
                   for line in lines), "an injected newline started a report line"
    assert "x" * 100 not in rendered and "n" * 600 not in rendered
    assert "r" * 600 not in rendered and "s" * 100 not in rendered
    assert "m" * 600 not in rendered
    # VISIBLE TRUNCATION, one per field that outgrew the bound.
    assert sum("…" in line for line in lines) >= 4, (
        "a bounded field was cut without showing the cut"
    )
    assert any(line.rstrip().endswith("…") for line in lines), (
        "a bounded reason was cut without showing the cut"
    )
    # NOTHING ON THE REPORT ITSELF WAS TRIMMED, and nor was `as_dict`.
    assert report.subject.producer == hostile_producer
    assert report.task_class == "synthetic\n\x1b]0;pwned\x07"
    assert report.seats[0]["reasons"] == [forged_reason]
    payload = report.as_dict()
    assert payload["task_class"] == "synthetic\n\x1b]0;pwned\x07"
    assert payload["notes"] == [forged_note]
    assert payload["considered"] == [forged_considered]
    assert payload["seats"][0]["reasons"] == [forged_reason]


def test_a_route_over_hostile_sources_renders_bounded_and_selects_unchanged():
    """Real route generation, not a helper copy: a task class, a subject and
    two candidates as hostile as an observation log can make them. The render
    is bounded, the selection, the ranking and the exact machine identities
    are the ones the evidence chose, and the considered entry keeps its fact
    while its echo is bounded."""
    hostile_class = "T\n\x1b]0;pwned\x07 INDEPENDENT_FALSIFIER"
    subject = Derivation(producer="p" * 9000 + "\nSUBJECT LINE FORGE", session="s1",
                         provider="vendor-a")
    winner = _candidate(identity=replace(IDENTITY, model_observed="m" * 9000,
                                         surface="a-surface\n\x1b[31mred\x1b[0m"),
                        task_class=hostile_class, producer="w1", provider="vendor-b",
                        validated=4)
    loser = _candidate(identity=replace(IDENTITY, model_observed="model-lower‮"),
                       task_class=hostile_class, producer="w2", provider="vendor-c",
                       validated=1)
    report = design_audit_route([winner, loser], task_class=hostile_class, subject=subject,
                                roles=(Role("SEAT"),))
    # THE ROUTE ITSELF IS UNCHANGED: same seat filled, same identity, same
    # fact carried in `considered`.
    assert report.complete
    assert report.seats[0]["candidate"].identity.model_observed == "m" * 9000
    assert any("ranked lower" in entry for entry in report.considered)
    rendered = report.render()
    _assert_route_render_is_bounded(rendered)
    lines = rendered.splitlines()
    assert not any(line.startswith(("INDEPENDENT_FALSIFIER", "SUBJECT LINE FORGE"))
                   for line in lines), "an injected newline started a report line"
    assert "m" * 9000 not in rendered, "the machine identity printed in full to a human"
    assert any("…" in line for line in lines), "the truncation was not visible"
    # The bounded echo still names what it echoes, so the source fact is not
    # dropped — the head of the model survives the cut.
    assert any("m" * 70 in line for line in lines), (
        "the bounded seat line lost the head of the model it echoes"
    )
    payload = report.as_dict()
    assert payload["seats"][0]["chosen"]["model_observed"] == "m" * 9000
    assert payload["seats"][0]["chosen"]["surface"] == "a-surface\n\x1b[31mred\x1b[0m"
    assert payload["task_class"] == hostile_class


#: The ordinary route's whole render, pinned: the control beside the bounds.
#: An ordinary task class, subject and candidate render exactly as they always
#: did — the task class AS ITS OWN REPR (`'T'`, the original contract, not the
#: bare `T` the first round's bound produced), the same reason sentences, the
#: same note — so a bound only ever becomes visible where a field outgrew it.
_ORDINARY_ROUTE_RENDER = (
    "design-audit route for 'T'\n"
    "  subject produced by the-implementer in session the-session (vendor-a)\n"
    "   SEAT                       a-model [QUALIFIED] on a-surface\n"
    "       why this seat: \n"
    "       chosen on its own evidence at 'T': confirmed on 2 observation(s) "
    "(2 validated, 0 contradicted)\n"
    "  note: ranked on per-configuration evidence at this task class only. "
    "No generation, priority, context window or family history entered the order"
)


def test_an_ordinary_route_renders_exactly_as_it_always_did():
    report = design_audit_route([_candidate(producer="w1", provider="vendor-b")],
                                task_class="T", subject=SUBJECT, roles=(Role("SEAT"),))
    assert report.render() == _ORDINARY_ROUTE_RENDER, report.render()


#: The header's ORIGINAL contract, stated as literals: the task class was
#: echoed as its own `repr` — `{self.task_class!r}` — so an ordinary class
#: arrived quoted, whitespace stayed INSIDE the quotes, a quote flipped the
#: quote character by repr's own rule, printable Unicode (accented or not)
#: rendered raw, and a control or invisible character arrived as visible
#: escape text, never as a live character. None of these is computed from the
#: render or its helpers; each is what plain `repr` has always produced.
_ORDINARY_HEADER_CASES = (
    ("T", "design-audit route for 'T'"),
    ("a b", "design-audit route for 'a b'"),
    ("it's", "design-audit route for \"it's\""),
    ('say "hi"', "design-audit route for 'say \"hi\"'"),
    ("café", "design-audit route for 'café'"),
    ("東京", "design-audit route for '東京'"),
    ("", "design-audit route for ''"),
    ("synthetic\n\x1b]0;pwned\x07",
     "design-audit route for 'synthetic\\n\\x1b]0;pwned\\x07'"),
    (chr(0x202E), "design-audit route for '\\u202e'"),
    (chr(0x200B), "design-audit route for '\\u200b'"),
)


@pytest.mark.parametrize("task_class, expected_header", _ORDINARY_HEADER_CASES)
def test_the_ordinary_header_keeps_the_original_repr(task_class, expected_header):
    """The route header preserves repr. A blanket quoting rule used its own
    vocabulary and left a clean short token bare, so `design-audit route for T`
    replaced the original `design-audit route for 'T'` — a regression its own
    test literal mirrored. The header states the class as its own repr again,
    and because `repr` escapes every non-printable itself, the hostile
    spellings stay safe without a second vocabulary."""
    header = routing.RouteReport(
        task_class=task_class, subject=Derivation()).render().splitlines()[0]
    assert header == expected_header, header


def test_the_coordinators_baseline_control_holds_word_for_word():
    """The exact original-versus-candidate comparison this round was opened
    for, re-executed as a control: an ordinary report's first line names the
    task class as its repr."""
    assert routing.RouteReport(
        task_class='T', subject=Derivation()).render().splitlines()[0] == (
        "design-audit route for 'T'")


def test_an_overlong_task_class_header_is_bounded_and_visibly_cut():
    """The original repr carried no bound, so a ten-thousand-character task
    class made a ten-thousand-character header line. The representation is
    kept where it is short; where it outgrows the bound the cut is VISIBLE,
    no forged line, control character or invisible character survives, and
    nothing on the report itself — or in `as_dict` — is trimmed."""
    hostile_class = "x" * 10000 + "\nFAKE STATUS"
    report = routing.RouteReport(task_class=hostile_class, subject=Derivation())
    rendered = report.render()
    _assert_route_render_is_bounded(rendered)
    header = rendered.splitlines()[0]
    assert header.startswith("design-audit route for '"), header
    assert header.endswith("…"), "the cut in the header was not visible"
    assert "FAKE STATUS" not in header, "a forged status line reached the header"
    assert "x" * 100 not in header, "the header was not bounded"
    assert report.task_class == hostile_class
    assert report.as_dict()["task_class"] == hostile_class


def test_the_billing_line_is_bounded_while_the_machine_ids_stay_exact(tmp_path):
    """A 10005-character billing pool id on an ESTABLISHED route under CRITICAL:
    the line a human reads is bounded with the cut visible, the explanation
    keeps its head, and the machine identity the join needs is never truncated."""
    log = _confirmed_log(tmp_path)
    pool_id = "p" * 10005
    manifest = _provider_manifest(pool_id=pool_id)
    report = routing.eligibility_report(
        log, task_class="T", purpose=CRITICAL, manifests=[manifest],
        authorised_pools=[pool_id], environment={})
    row = report.rows[0]
    assert row.routability == provider_manifest.ROUTABLE, (
        "fixture is inert: the long pool id must ride an established route's own sentence"
    )
    line = _billing_line(report.render())
    assert len(line) < 600 and line.endswith("…"), "the billing line was not bounded visibly"
    assert pool_id not in line
    assert "subscription route to" in line, "the explanation lost its meaning to the cut"
    assert all(len(reason) < 512 for reason in row.billing_reasons)
    payload = report.as_dict()
    assert payload["rows"][0]["billing_pool_id"] == pool_id and len(pool_id) == 10005
    assert payload["rows"][0]["billing_reasons"][0].startswith("vendor-a-plan: subscription route")
    assert not any(pool_id in reason for reason in payload["rows"][0]["reasons"])


def test_a_row_constructed_without_billing_reasons_keeps_the_legacy_render():
    """The structured field is APPENDED with a safe default: a row built by an
    existing constructor carries no billing reasons, and the render falls back
    to the first general reason exactly as it always did."""
    legacy = routing.EligibilityRow(
        identity=("surface-a", "vendor-a", "worker-a@gateway-a.example", "confirmed-model"),
        task_class="T", grade="confirmed", observations=2, availability=routing.UNKNOWN,
        vendor="vendor-a", gateway="gateway-a.example", provider_id="vendor-a-plan",
        billing_pool_id="vendor-a-membership", routability=provider_manifest.ROUTABLE,
        pool=None, independence=(), disposition=UNKNOWN, eligible=False,
        reasons=("availability at this configuration is not established by a dispatch",))
    assert legacy.billing_reasons == ()
    report = routing.EligibilityReport(task_class="T", purpose=CRITICAL,
                                       require_distinct_vendor=False, subject=None,
                                       rows=(legacy,))
    assert _billing_line(report.render()) == (
        "    billing: " + provider_manifest.ROUTABLE
        + " — availability at this configuration is not established by a dispatch")
    assert report.as_dict()["rows"][0]["billing_reasons"] == []


def test_the_cli_billing_line_carries_the_authorized_sentence(tmp_path):
    """The real command a coordinator runs, over a synthetic project of files:
    a CRITICAL report whose route is established prints the authorized
    subscription sentence on its billing line, and the availability refusal
    nowhere on that line."""
    import subprocess
    import sys
    from pathlib import Path

    log = _confirmed_log(tmp_path)
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(_manifest_mapping()), encoding="utf-8")
    process = subprocess.run(
        [sys.executable, str(Path(routing.__file__).resolve()), "--eligibility",
         "--observations", str(log), "--task-class", "T", "--purpose", "CRITICAL",
         "--manifest", str(manifest_path), "--authorised-pool", "vendor-a-membership",
         "--environment-from-current-process"],
        capture_output=True, text=True, timeout=120, env={"PATH": "/usr/bin:/bin"})
    assert process.returncode == 0, (
        "the CLI refused to render:\n" + process.stderr[-600:]
    )
    assert "Traceback" not in process.stderr
    billing = [line for line in process.stdout.splitlines()
               if line.lstrip().startswith("billing:")]
    assert len(billing) == 1
    assert "subscription route to 'vendor-a-membership' is authorised" in billing[0]
    assert "not established by a dispatch" not in billing[0]
    assert any(line.lstrip().startswith("reason:")
               and "not established by a dispatch" in line
               for line in process.stdout.splitlines())


# --- a record ends at a line feed: the pre-read and the owner agree ------------
#
# The pre-read that refuses nonobject lines split the log with
# `str.splitlines()`, which cuts one physical line at a literal U+2028 or
# U+2029 inside a JSON string — so content of a string arrived as a "record"
# and was refused in this module's words for a line the file never wrote. Every
# test here reads the log through the public report, because the defect was in
# what the reader did with the file, not in what a splitter returned.


#: Built with `chr()` so the code point cannot be silently stripped from this
#: file the way a pasted literal can be: the fixture must carry the real thing.
LINE_SEPARATOR = chr(0x2028)
PARAGRAPH_SEPARATOR = chr(0x2029)


def _confirmed_row(detail="fixture"):
    """The `_confirmed_log` row with the `detail` stated, so a fixture can put
    a separator inside the string a writer is allowed to carry one in."""
    return {"configuration": _confirmed_configuration(),
            "task_class": "T", "outcome": "validated", "qualification_basis": "field",
            "detail": detail}


@pytest.mark.parametrize("separator", [LINE_SEPARATOR, PARAGRAPH_SEPARATOR],
                         ids=["line-separator-U+2028", "paragraph-separator-U+2029"])
def test_string_content_between_unicode_separators_is_not_a_nonobject_record(
        tmp_path, capsys, separator):
    """The reproduced misdiagnosis. A detail carrying `U+2028 123 U+2028` was
    cut at both separators by the pre-read, and the middle fragment — the
    number 123, content of a string — arrived as a record of its own and was
    refused as "observation line 2 is a int, not an object". A record ends at a
    line feed; the number is inside a string, and the report must render over
    the two real records the file holds."""
    log = tmp_path / "observations.jsonl"
    log.write_text("\n".join(json.dumps(
        _confirmed_row(f"synthetic before{separator}123{separator}after"),
        ensure_ascii=False) for _ in range(2)) + "\n", encoding="utf-8")

    report = routing.eligibility_report(str(log), task_class="T")
    assert [row.grade for row in report.rows] == ["confirmed"], (
        "the two physical records did not reach the report as one configuration"
    )
    assert report.rows[0].observations == 2

    status = routing._cli(["--eligibility", "--observations", str(log),
                           "--task-class", "T", "--json"])
    captured = capsys.readouterr()
    assert status == 0, captured.err
    assert "is a int, not an object" not in captured.err
    assert "is a int" not in captured.err


def test_a_nonobject_record_at_physical_line_2_is_still_refused(tmp_path):
    """The refusal the pre-read exists for, kept and correctly numbered. Line 1
    is a valid record carrying a literal separator in its detail; line 2 is a
    list. The refusal names physical line 2 — which is only the right number
    once line 1 stops being split into three."""
    log = tmp_path / "observations.jsonl"
    log.write_text(
        json.dumps(_confirmed_row(f"synthetic{LINE_SEPARATOR}detail"), ensure_ascii=False)
        + "\n[1, 2, 3]\n", encoding="utf-8")
    with pytest.raises(routing.RoutingError) as caught:
        routing.eligibility_report(str(log), task_class="T")
    assert "observation line 2 is a list, not an object" in str(caught.value)


def test_crlf_and_blank_lines_are_accepted_by_the_preread(tmp_path):
    """The tolerance the pre-read already had, kept: a CRLF spelling ends the
    record, a line with no content is not one, and neither is a refusal — the
    report still renders the records the file holds."""
    log = tmp_path / "observations.jsonl"
    row = json.dumps(_confirmed_row(f"synthetic{PARAGRAPH_SEPARATOR}detail"),
                     ensure_ascii=False)
    log.write_text("\r\n\r\n" + "\r\n".join([row, row]) + "\r\n", encoding="utf-8")

    report = routing.eligibility_report(str(log), task_class="T")
    assert [row.grade for row in report.rows] == ["confirmed"]
    assert report.rows[0].observations == 2, (
        "a CRLF or blank line was counted as a record, or a real one was lost"
    )


# =============================================================================
# A FRESH reading that establishes no quantity is capacity UNKNOWN (D33)
#
# A source can expose a pool's window and still state no figure the pool can be
# measured by — a native count with no limit, a limit with no count, nothing at
# all — or mark the pool's own window UNAVAILABLE beside a sibling that reads.
# The observation is FRESH in each case, and the row read ELIGIBLE with no
# "dispatch serially" caution, where a legacy pool with the same unestablished
# `remaining` has always carried it and `capacity.gate` answers DISPATCH_SERIALLY.
# =============================================================================


def _status_line_pool(window_name, *, payload_windows):
    """A pool measured on `window_name` of a status-line observation that
    exposes only `payload_windows`."""
    import resource_observation

    payload = {"version": "2.1.0", "model": {"id": "model-a"}, "rate_limits": {
        name: {"used_percentage": 30, "resets_at": _PINNED_NOW + 3600}
        for name in payload_windows}}
    observation = resource_observation.from_status_line(
        json.dumps(payload), observed_at=_PINNED_NOW - 10)
    return capacity.pool_from_observation(
        observation, pool_id="vendor-a-membership", kind="shared_with_coordinator",
        window="rolling", window_name=window_name, billing_mode="subscription",
        provider_id="vendor-a-plan")


def _unestablished_quantity_pools():
    """The five inputs, each a pool built the way the pack's own writer builds
    one, paired with the freshness its row must report and whether the row is
    then capacity UNKNOWN (cautioned) or UNAVAILABLE (refused)."""
    return {
        "native remaining only": (_native_pool(windows=[
            {"name": "rolling_5h", "native_remaining": 0, "native_unit": "prompts"}]),
            "FRESH"),
        "no figures": (_native_pool(windows=[{"name": "rolling_5h"}]), "FRESH"),
        "native limit only": (_native_pool(windows=[
            {"name": "rolling_5h", "native_limit": 100, "native_unit": "prompts"}]), "FRESH"),
        "own window unavailable": (_native_pool(windows=[
            {"name": "rolling_5h", "availability": "UNAVAILABLE"},
            {"name": "weekly", "used_percentage": 20}]), "UNAVAILABLE"),
        "status line without the pool's window": (
            _status_line_pool("five_hour", payload_windows=["seven_day"]), "UNAVAILABLE"),
    }


_UNESTABLISHED = _unestablished_quantity_pools()


def _assert_unestablished_row(row, expected_freshness):
    assert row["pool"]["remaining"] == UNKNOWN
    assert row["pool"]["freshness"] == expected_freshness
    cautioned = any("capacity UNKNOWN: dispatch serially" in reason for reason in row["reasons"])
    if expected_freshness == "FRESH":
        assert cautioned, "a reading that states no quantity read as ordinary capacity"
        assert row["eligible"] is True, "the caution advises serial dispatch; it does not refuse"
    else:
        assert row["eligible"] is False, "the pool's own window is unavailable: nothing was read"
        assert any("capacity reading is UNAVAILABLE" in reason for reason in row["reasons"])
        assert not cautioned, "serial dispatch is not advice on a refused row"


@pytest.mark.parametrize("case", list(_UNESTABLISHED), ids=list(_UNESTABLISHED))
def test_a_reading_that_states_no_quantity_is_capacity_unknown_in_the_report(tmp_path, case):
    pool, expected = _UNESTABLISHED[case]
    assert pool.freshness(_PINNED_NOW) == expected, "fixture is inert: the pool must read as expected"
    report = routing.eligibility_report(
        _confirmed_log(tmp_path), task_class="T", purpose=ROUTINE,
        manifests=[_provider_manifest()], capacity_pools=[pool],
        authorised_pools=["vendor-a-membership"], environment={}, now=_PINNED_NOW)
    _assert_unestablished_row(report.as_dict()["rows"][0], expected)


@pytest.mark.parametrize("case", list(_UNESTABLISHED), ids=list(_UNESTABLISHED))
def test_a_reading_that_states_no_quantity_is_capacity_unknown_through_the_cli(
        tmp_path, capsys, case):
    pool, expected = _UNESTABLISHED[case]
    payload = _eligibility_json(tmp_path, capsys, _written_capacity(tmp_path, [pool]))
    assert payload["quarantined"] == []
    _assert_unestablished_row(payload["rows"][0], expected)


def test_a_pool_is_unavailable_only_for_its_own_window(tmp_path):
    """The bound on the window rule: the same observation measured on the window
    it DOES expose stays an ordinary FRESH reading with no caution."""
    sibling = _status_line_pool("seven_day", payload_windows=["seven_day"])
    report = routing.eligibility_report(
        _confirmed_log(tmp_path), task_class="T", purpose=ROUTINE,
        manifests=[_provider_manifest()], capacity_pools=[sibling],
        authorised_pools=["vendor-a-membership"], environment={}, now=_PINNED_NOW)
    row = report.rows[0]
    assert row.pool.freshness == "FRESH" and row.pool.remaining == 70.0
    assert row.eligible is True
    assert not any("dispatch serially" in reason for reason in row.reasons)


@pytest.mark.parametrize("field,value", [("billing_mode", "local"), ("provider_id", "other-plan")])
def test_eligibility_identity_mismatch_leads_billing_row_and_json_reason(tmp_path, field, value):
    pool = _native_pool()
    pool = replace(pool, **{field: value})
    report = routing.eligibility_report(
        _confirmed_log(tmp_path), task_class="T", purpose=ROUTINE,
        manifests=[_provider_manifest()], capacity_pools=[pool],
        authorised_pools=["vendor-a-membership"], environment={}, now=_PINNED_NOW)
    row = report.as_dict()["rows"][0]
    reason = next(reason for reason in row["reasons"] if f"{field} mismatch" in reason)
    assert row["eligible"] is False
    assert row["routability"] == routing.NOT_ROUTABLE_BILLING
    assert row["disposition"] == routing.NOT_ROUTABLE_BILLING
    assert row["reasons"].index(reason) < next(i for i, r in enumerate(row["reasons"])
                                               if "availability supposed" in r)
    billing_line = next(line for line in report.render().splitlines() if line.strip().startswith("billing:"))
    assert reason in billing_line


def test_eligibility_asks_the_shared_billing_comparison(tmp_path, monkeypatch):
    """The report holds no comparison of its own: a mismatch reported by
    `capacity.billing_mismatch` alone refuses the row, whatever the records say."""
    asked = []

    def sentinel(pool=None, **kwargs):
        asked.append((pool, kwargs))
        return capacity.BillingMismatch("billing_mode", "sentinel-a", "capacity pool",
                                        "sentinel-b", "manifest")

    monkeypatch.setattr(capacity, "billing_mismatch", sentinel)
    report = routing.eligibility_report(
        _confirmed_log(tmp_path), task_class="T", purpose=ROUTINE,
        manifests=[_provider_manifest()], capacity_pools=[_native_pool()],
        authorised_pools=["vendor-a-membership"], environment={}, now=_PINNED_NOW)
    row = report.as_dict()["rows"][0]
    assert asked and asked[0][0].pool_id == "vendor-a-membership"
    assert row["eligible"] is False and row["routability"] == routing.NOT_ROUTABLE_BILLING
    assert any("capacity pool states 'sentinel-a'" in reason for reason in row["reasons"])


def test_eligibility_pool_modes_mismatch_refuses_a_row_that_carries_no_pool(tmp_path):
    report = routing.eligibility_report(
        _confirmed_log(tmp_path), task_class="T", purpose=ROUTINE,
        manifests=[_provider_manifest()], capacity_pools=[], environment={}, now=_PINNED_NOW,
        cost_policy=_policy(pool_modes={"vendor-a-membership": "local"}))
    row = report.as_dict()["rows"][0]
    assert row["eligible"] is False and row["routability"] == routing.NOT_ROUTABLE_BILLING
    assert any("cost policy declares 'local'" in reason for reason in row["reasons"])


def test_a_stale_reading_with_no_quantity_is_refused_not_cautioned(tmp_path):
    """STALE keeps its own refusal; the new caution rides only a reading that is
    otherwise usable."""
    pool = _native_pool(windows=[{"name": "rolling_5h"}], age_s=7200.0)
    report = routing.eligibility_report(
        _confirmed_log(tmp_path), task_class="T", purpose=ROUTINE,
        manifests=[_provider_manifest()], capacity_pools=[pool],
        authorised_pools=["vendor-a-membership"], environment={}, now=_PINNED_NOW)
    row = report.rows[0]
    assert row.pool.freshness == "STALE" and row.eligible is False
    assert not any("dispatch serially" in reason for reason in row.reasons)


# =============================================================================
# A clock no calendar holds is the named clock refusal
# =============================================================================


@pytest.mark.parametrize("clock", [10 ** 400, -(10 ** 400), 1e20, -1e20],
                         ids=["huge int", "huge negative int", "1e20", "-1e20"])
def test_a_clock_past_every_calendar_is_the_named_refusal_in_the_report(tmp_path, clock):
    legacy = capacity.Pool(pool_id="vendor-a-membership", remaining=100, unit="req",
                           observed_at=_pinned_iso(_PINNED_NOW - 60))
    for pool in (legacy, _native_pool()):
        with pytest.raises(routing.RoutingError) as caught:
            routing.eligibility_report(
                _confirmed_log(tmp_path), task_class="T", manifests=[_provider_manifest()],
                capacity_pools=[pool], authorised_pools=["vendor-a-membership"],
                environment={}, now=clock)
        assert "not an epoch second this report can use" in str(caught.value)
        assert len(str(caught.value)) < 500, "the refusal echoed the number it refused"


def test_a_clock_past_every_calendar_is_refused_by_the_cli(tmp_path, capsys):
    log = _confirmed_log(tmp_path)
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(_manifest_mapping()), encoding="utf-8")
    status = routing._cli(["--eligibility", "--observations", str(log), "--task-class", "T",
                           "--manifest", str(manifest_path), "--now", "1e20", "--json"])
    captured = capsys.readouterr()
    assert status == 2
    assert "not an epoch second this report can use" in captured.err
    assert "Traceback" not in captured.err


# =============================================================================
# A mode the project's policy refuses is stated first, and is not ROUTABLE
# =============================================================================


def test_a_policy_refused_mode_leads_the_billing_line_and_is_not_routable(tmp_path):
    pool = capacity.Pool(pool_id="vendor-a-membership", remaining=100, unit="req",
                         observed_at=_pinned_iso(_PINNED_NOW - 60))
    report = routing.eligibility_report(
        _confirmed_log(tmp_path), task_class="T", purpose=ROUTINE,
        manifests=[_provider_manifest()], capacity_pools=[pool], environment={},
        now=_PINNED_NOW, cost_policy=_policy(allowed=("local",)))
    row = report.as_dict()["rows"][0]
    assert row["routability"] == routing.NOT_ROUTABLE_BILLING
    assert row["billing_reasons"][0].startswith("the project's cost policy does not allow billing mode")
    line = _billing_line(report.render())
    assert line.startswith(f"    billing: {routing.NOT_ROUTABLE_BILLING} — the project's cost policy "
                           "does not allow billing mode 'subscription'")
    assert _AUTHORIZED not in line


def test_a_policy_refused_mode_keeps_a_more_specific_not_routable_word(tmp_path):
    """The policy overrides only a route that would otherwise read ROUTABLE: a
    pool the policy does not authorise is already NOT_ROUTABLE_UNAUTHORISED, and
    keeps that word, with the policy's refusal still first on the line."""
    report = routing.eligibility_report(
        _confirmed_log(tmp_path), task_class="T", purpose=ROUTINE,
        manifests=[_provider_manifest()], environment={}, now=_PINNED_NOW,
        cost_policy=_policy(pools=(), allowed=("local",)))
    row = report.rows[0]
    assert row.routability == routing.NOT_ROUTABLE_UNAUTHORISED
    assert row.billing_reasons[0].startswith("the project's cost policy does not allow billing mode")
    assert _billing_line(report.render()).startswith(
        f"    billing: {routing.NOT_ROUTABLE_UNAUTHORISED} — the project's cost policy")


def test_an_allowed_mode_is_still_routable_with_the_route_s_own_sentence(tmp_path):
    pool = capacity.Pool(pool_id="vendor-a-membership", remaining=100, unit="req",
                         observed_at=_pinned_iso(_PINNED_NOW - 60))
    report = routing.eligibility_report(
        _confirmed_log(tmp_path), task_class="T", purpose=ROUTINE,
        manifests=[_provider_manifest()], capacity_pools=[pool], environment={},
        now=_PINNED_NOW, cost_policy=_policy())
    assert report.rows[0].routability == provider_manifest.ROUTABLE
    assert _billing_line(report.render()) == f"    billing: ROUTABLE — {_AUTHORIZED}"


def test_an_unavailable_own_window_says_which_window_is_not_exposed(tmp_path):
    """The source exposes `weekly`, so "the pool's own observation exposes no
    window" would be false of it; the reason names the window the pool is
    measured against. A source that exposes nothing keeps the original sentence."""
    own, _ = _UNESTABLISHED["own window unavailable"]
    status_line, _ = _UNESTABLISHED["status line without the pool's window"]
    nothing = _native_pool(windows=[{"name": "rolling_5h", "availability": "UNAVAILABLE"}])
    sentences = {}
    for label, pool in (("own", own), ("status", status_line), ("nothing", nothing)):
        report = routing.eligibility_report(
            _confirmed_log(tmp_path), task_class="T", purpose=ROUTINE,
            manifests=[_provider_manifest()], capacity_pools=[pool],
            authorised_pools=["vendor-a-membership"], environment={}, now=_PINNED_NOW)
        sentences[label] = [reason for reason in report.rows[0].reasons
                            if reason.startswith("capacity reading is UNAVAILABLE")]
        assert len(sentences[label]) == 1
    assert "window this pool is measured against (rolling_5h) is not exposed" in sentences["own"][0]
    assert "window this pool is measured against (five_hour) is not exposed" in sentences["status"][0]
    assert "exposes no window" not in sentences["own"][0] + sentences["status"][0]
    assert "exposes no window" in sentences["nothing"][0]


def _runtime_for(identity, state):
    return provider_state.RuntimeState(tuple(identity), state, 100.0, "adapter-x", "observed")


@pytest.mark.parametrize("purpose", [PROBE, ROUTINE, CRITICAL])
@pytest.mark.parametrize("state", ["NOT_INSTALLED", "UNAVAILABLE", "QUOTA_EXHAUSTED", "REFUSED"])
@pytest.mark.parametrize("inventory_only", [False, True])
def test_runtime_inventory_safe_skips_and_legacy_output(tmp_path, purpose, state, inventory_only):
    log = _confirmed_log(tmp_path)
    old = routing.eligibility_report(log, task_class="T", purpose=ROUTINE)
    assert old.rows[0].runtime_state == "UNKNOWN"
    assert "runtime_state" not in old.as_dict()["rows"][0]
    assert "runtime state:" not in old.render()
    identity = old.rows[0].identity
    if inventory_only:
        identity = (*identity[:3], "other-model", *identity[4:])
    report = routing.eligibility_report(
        log, task_class="T", purpose=purpose,
        manifests=[_provider_manifest()], capacity_pools=[_fresh_pool()],
        authorised_pools=["vendor-a-membership"], environment={},
        runtime_states=[_runtime_for(identity, state)])
    row = next(row for row in report.rows if row.identity == identity)
    assert row.eligible is False
    assert row.availability == UNKNOWN
    assert row.runtime_state == state
    assert any(f"runtime state {state}" in reason for reason in row.reasons)
    assert not any("a dispatch at this configuration has been observed to be refused" in reason
                   for reason in row.reasons)
    assert next(item for item in report.as_dict()["rows"]
                if tuple(item["identity"]) == identity)["runtime_state"] == state
    absent = routing.eligibility_report(log, task_class="T", runtime_states=[])
    assert absent.rows[0].runtime_state == "UNKNOWN"
    assert absent.as_dict()["rows"][0]["runtime_state"] == "UNKNOWN"


def test_runtime_restoration_requires_own_qualification_and_never_family_prior(tmp_path):
    confirmed = _confirmed_log(tmp_path)
    original = routing.eligibility_report(confirmed, task_class="T")
    identity = original.rows[0].identity
    state = _runtime_for(identity, "AVAILABLE")
    manifest = _provider_manifest()
    qualified = routing.eligibility_report(
        confirmed, task_class="T", purpose=ROUTINE, manifests=[manifest],
        authorised_pools=["vendor-a-membership"], environment={}, runtime_states=[state])
    assert qualified.rows[0].eligible is True
    assert qualified.rows[0].availability_supposed is False
    assert qualified.rows[0].availability == UNKNOWN
    assert not any("availability supposed" in reason for reason in qualified.rows[0].reasons)
    empty = tmp_path / "empty.jsonl"
    empty.write_text("", encoding="utf-8")
    ungraded = routing.eligibility_report(
        empty, task_class="T", purpose=ROUTINE, manifests=[manifest],
        authorised_pools=["vendor-a-membership"], environment={}, runtime_states=[state])
    assert len(ungraded.rows) == 1
    assert ungraded.rows[0].grade == "unprobed"
    assert ungraded.rows[0].runtime_state == "UNQUALIFIED"
    assert ungraded.rows[0].eligible is False


def test_inventory_available_never_establishes_critical_dispatch_availability(tmp_path):
    log = _confirmed_log(tmp_path)
    identity = routing.eligibility_report(log, task_class="T").rows[0].identity
    report = routing.eligibility_report(
        log, task_class="T", purpose=CRITICAL, manifests=[_provider_manifest()],
        capacity_pools=[_fresh_pool()], authorised_pools=["vendor-a-membership"],
        environment={}, runtime_states=[_runtime_for(identity, "AVAILABLE")])
    row = report.rows[0]
    assert (row.grade, row.routability, row.pool.freshness) == (
        "confirmed", provider_manifest.ROUTABLE, "FRESH")
    assert row.availability == UNKNOWN and row.eligible is False
    assert row.availability_supposed is False
    assert any("availability at this configuration is not established" in reason
               for reason in row.reasons)


@pytest.mark.parametrize("purpose", [ROUTINE, CRITICAL])
def test_inventory_only_sibling_never_inherits_family_grade(tmp_path, purpose):
    log = _confirmed_log(tmp_path)
    confirmed_identity = routing.eligibility_report(log, task_class="T").rows[0].identity
    sibling = (*confirmed_identity[:3], "different-model", *confirmed_identity[4:])
    report = routing.eligibility_report(
        log, task_class="T", purpose=purpose, manifests=[_provider_manifest()],
        capacity_pools=[_fresh_pool()], authorised_pools=["vendor-a-membership"],
        environment={}, runtime_states=[_runtime_for(sibling, "AVAILABLE")])
    row = next(row for row in report.rows if row.identity == sibling)
    assert (row.grade, row.observations, row.runtime_state, row.eligible) == (
        "unprobed", 0, "UNQUALIFIED", False)


def test_runtime_api_refuses_ambiguous_identities(tmp_path):
    log = _confirmed_log(tmp_path)
    identity = routing.eligibility_report(log, task_class="T").rows[0].identity
    state = _runtime_for(identity, "AVAILABLE")
    with pytest.raises(RoutingError, match="duplicate identities"):
        routing.eligibility_report(log, task_class="T", runtime_states=[state, state])
    with pytest.raises(RoutingError, match="key differs"):
        routing.eligibility_report(log, task_class="T", runtime_states={"other": state})


def test_stale_runtime_cli_inventory_names_staleness_in_stdout_notes(tmp_path, capsys):
    log = _confirmed_log(tmp_path)
    identity = routing.eligibility_report(log, task_class="T").rows[0].identity
    path = tmp_path / "inventory.json"
    path.write_text(json.dumps({"schema": provider_state.SCHEMA, "observed_at": 100,
                                "source": "adapter-x", "entries": [
                                    {"identity": list(identity), "state": "AVAILABLE",
                                     "reason": "observed"}]}), encoding="utf-8")
    assert routing._cli([str(log), "--eligibility", "--task-class", "T",
                         "--now", "500", "--runtime-states", str(path)]) == 0
    captured = capsys.readouterr()
    assert "note: runtime inventory entries are stale" in captured.out
    assert captured.err == ""


def _inventory(tmp_path, identity, *, observed_at, state, reason):
    path = tmp_path / "inventory.json"
    path.write_text(json.dumps({"schema": provider_state.SCHEMA, "observed_at": observed_at,
                                "source": "adapter-x", "entries": [
                                    {"identity": list(identity), "state": state,
                                     "reason": reason}]}), encoding="utf-8")
    return path


@pytest.mark.parametrize("eligibility", [True, False])
def test_stale_note_is_decided_by_staleness_not_by_adapter_reason_text(tmp_path, capsys, eligibility):
    log = _confirmed_log(tmp_path)
    identity = routing.eligibility_report(log, task_class="T").rows[0].identity
    mode = ["--eligibility"] if eligibility else []
    fresh = _inventory(tmp_path, identity, observed_at=490, state="NOT_INSTALLED", reason="stale")
    assert routing._cli([str(log), *mode, "--task-class", "T", "--now", "500",
                         "--runtime-states", str(fresh)]) == 0
    assert "runtime inventory entries are stale" not in capsys.readouterr().out
    old = _inventory(tmp_path, identity, observed_at=100, state="AVAILABLE", reason="observed")
    assert routing._cli([str(log), *mode, "--task-class", "T", "--now", "500",
                         "--runtime-states", str(old)]) == 0
    assert "runtime inventory entries are stale" in capsys.readouterr().out


@pytest.mark.parametrize("first,last", [("AVAILABLE", "REFUSED"), ("REFUSED", "AVAILABLE")])
def test_runtime_report_uses_later_read(tmp_path, first, last):
    log = _confirmed_log(tmp_path)
    identity = routing.eligibility_report(log, task_class="T").rows[0].identity
    report = lambda state: routing.eligibility_report(
        log, task_class="T", purpose=ROUTINE, manifests=[_provider_manifest()],
        authorised_pools=["vendor-a-membership"], environment={},
        runtime_states=[_runtime_for(identity, state)])
    assert report(first).rows[0].runtime_state == first
    assert report(last).rows[0].runtime_state == last
    assert report(last).rows[0].eligible is (last == "AVAILABLE")


def test_missing_runtime_cli_inventory_is_named_refusal_and_unknown(tmp_path, capsys):
    log = _confirmed_log(tmp_path)
    exit_code = routing._cli([str(log), "--eligibility", "--task-class", "T",
                              "--runtime-states", str(tmp_path / "missing.json")])
    captured = capsys.readouterr()
    assert exit_code == 2
    assert "REFUSED MISSING_INVENTORY: missing_inventory" in captured.err
    assert captured.out == ""


def test_malformed_runtime_inventory_refuses_before_an_eligible_row_is_reported(
        tmp_path, capsys, monkeypatch):
    import os

    monkeypatch.setattr(os, "environ", {"PATH": "/usr/bin:/bin"})
    log = _confirmed_log(tmp_path)
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(_manifest_mapping()), encoding="utf-8")
    capacity_path = tmp_path / "capacity.json"
    capacity_path.write_text(json.dumps({"pools": [
        {"pool_id": "vendor-a-membership", "remaining": 100, "unit": "req",
         "observed_at": "2026-09-20T02:00:00+00:00",
         "billing_mode": "subscription", "provider_id": "vendor-a-plan"},
    ]}), encoding="utf-8")
    inventory_path = tmp_path / "inventory.json"
    inventory_path.write_text("{malformed", encoding="utf-8")

    argv = [
        str(log), "--eligibility", "--task-class", "T", "--purpose", ROUTINE,
        "--manifest", str(manifest_path), "--authorised-pool", "vendor-a-membership",
        "--capacity", str(capacity_path), "--environment-from-current-process",
        "--now", "1789870000",
    ]
    assert routing._cli(argv) == 0
    baseline_lines = capsys.readouterr().out.splitlines()
    assert "    ELIGIBLE (availability supposed)" in baseline_lines
    assert "    NOT ELIGIBLE" not in baseline_lines

    exit_code = routing._cli([*argv, "--runtime-states", str(inventory_path)])
    captured = capsys.readouterr()
    assert exit_code == 2
    assert captured.err.startswith("REFUSED ")
    assert captured.out == ""


# =============================================================================
# observation-row quarantine in the eligibility report (D36)
#
# `eligibility_report` and everything it prints are unchanged. The additive
# `eligibility_report_with_quarantine` is the same report over the log with the
# quarantined rows removed, plus their findings; `quarantine_closure_blockers`
# answers whether closure is blocked, from capacity quarantine and from those
# findings, and from nothing else. The new names are reached inside each test,
# so their absence fails that test and not the import of this file.
# =============================================================================


def _new_routing_name(name):
    found = getattr(routing, name, None)
    assert found is not None, f"routing.{name} does not exist"
    return found


def _quarantine_log(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    return path


def _quarantine_confirmed_row():
    return {"configuration": _CONFIRMED_TOKENS, "task_class": "T", "outcome": "validated",
            "qualification_basis": "field"}


def test_routing_keeps_good_row_and_blocks_on_bad_qualification_row(tmp_path):
    """One configuration with two validations, and a row naming an identity
    field nothing reads for ANOTHER model, so it matches no route. The valid
    configuration stays eligible — and closure is still blocked, because an
    eligible row is not evidence that nothing was set aside."""
    import inspect

    from qualification import QualificationError

    bad = dict(_quarantine_confirmed_row(), configuration=_confirmed_configuration(
        model_observed="another-model"), identity={"bogus": "x"})
    log = _quarantine_log(tmp_path / "observations.jsonl",
                          [_quarantine_confirmed_row(), _quarantine_confirmed_row(), bad])
    valid_only = _quarantine_log(tmp_path / "valid-only.jsonl",
                                 [_quarantine_confirmed_row(), _quarantine_confirmed_row()])
    identity = routing.eligibility_report(valid_only, task_class="T").rows[0].identity
    keywords = dict(task_class="T", purpose=ROUTINE, manifests=[_provider_manifest()],
                    authorised_pools=["vendor-a-membership"], environment={},
                    runtime_states=[_runtime_for(identity, "AVAILABLE")])
    expected = routing.eligibility_report(valid_only, **keywords)
    assert [row.eligible for row in expected.rows] == [True]
    # The default report refuses the mixed log exactly as 2.6.0 does.
    with pytest.raises(QualificationError):
        routing.eligibility_report(log, **keywords)

    with_quarantine = _new_routing_name("eligibility_report_with_quarantine")
    closure_blockers = _new_routing_name("quarantine_closure_blockers")

    report, findings = with_quarantine(log, **keywords)
    assert report == expected
    assert [row.identity for row in report.rows] == [identity]
    assert report.rows[0].eligible is True
    assert findings == ("line 3: P2 identity names a field nothing reads",)
    assert report.quarantined == (), "an observation finding was filed as capacity quarantine"
    assert closure_blockers(report, findings) == (
        "observation log: 1 row(s) quarantined; closure blocked",)

    # The same parameters, in the same order, kinds, defaults and annotation text.
    new = list(inspect.signature(with_quarantine).parameters.values())
    old = list(inspect.signature(routing.eligibility_report).parameters.values())
    assert [p.name for p in new] == [p.name for p in old]
    for mine, theirs in zip(new, old):
        assert mine.kind == theirs.kind, mine.name
        assert mine.annotation == theirs.annotation, mine.name
        assert mine.default is theirs.default or mine.default == theirs.default, mine.name
    supplied = inspect.signature(with_quarantine).parameters["capacity_document"]
    assert supplied.default is routing._CAPACITY_NOT_SUPPLIED
    assert inspect.signature(with_quarantine).return_annotation == (
        "'tuple[EligibilityReport, tuple[str, ...]]'")
    assert "eligibility_report_with_quarantine" in routing.__all__


def _bare_report(*, rows=(), quarantined=()):
    return routing.EligibilityReport(task_class="T", purpose=ROUTINE,
                                     require_distinct_vendor=False, subject=None,
                                     rows=tuple(rows), quarantined=tuple(quarantined))


def _bare_row(*, eligible):
    return routing.EligibilityRow(
        identity=tuple(IDENTITY.key("T")[:-1]), task_class="T", grade="confirmed",
        observations=2, availability=AVAILABLE, vendor="vendor-a", gateway="gateway-a.example",
        provider_id="vendor-a-plan", billing_pool_id="vendor-a-membership",
        routability="ROUTABLE", pool=None, independence=(), disposition="DISPATCH",
        eligible=eligible, reasons=())


def test_quarantine_closure_blockers_ignores_eligible_rows():
    """Four reports built directly, no I/O. The answer is sentences, capacity
    first, from the two counts alone — whatever the rows say."""
    import inspect

    closure_blockers = _new_routing_name("quarantine_closure_blockers")
    # The frozen signature and export (SB §3).
    signature = inspect.signature(closure_blockers)
    assert [(p.name, p.kind.name, p.annotation) for p in signature.parameters.values()] == [
        ("report", "POSITIONAL_OR_KEYWORD", "EligibilityReport"),
        ("observation_findings", "POSITIONAL_OR_KEYWORD", "'tuple[str, ...]'")]
    assert signature.parameters["report"].default is inspect.Parameter.empty
    assert signature.parameters["observation_findings"].default == ()
    assert signature.return_annotation == "'tuple[str, ...]'"
    assert "quarantine_closure_blockers" in routing.__all__
    capacity_sentence = "capacity: 2 pool element(s) quarantined; closure blocked"
    rows_sentence = "observation log: 3 row(s) quarantined; closure blocked"
    findings = ("line 1: P1 configuration is not text",
                "line 4: P2 identity names a field nothing reads",
                "line 9: P7 outcome is not validated, contradicted or environmental_failure")
    for rows in ((), (_bare_row(eligible=True),), (_bare_row(eligible=False),),
                 (_bare_row(eligible=True), _bare_row(eligible=False))):
        capacity_only = _bare_report(rows=rows, quarantined=("pool a", "pool b"))
        neither = _bare_report(rows=rows)
        assert closure_blockers(capacity_only, ()) == (capacity_sentence,)
        assert closure_blockers(neither, findings) == (rows_sentence,)
        assert closure_blockers(capacity_only, findings) == (capacity_sentence, rows_sentence)
        assert closure_blockers(neither, ()) == ()
        # The default report's call: no second argument, capacity alone.
        assert closure_blockers(capacity_only) == (capacity_sentence,)
        assert closure_blockers(neither) == ()
    one = _bare_report(quarantined=("pool a",))
    assert closure_blockers(one, findings[:1]) == (
        "capacity: 1 pool element(s) quarantined; closure blocked",
        "observation log: 1 row(s) quarantined; closure blocked")


# --- the 2.6.0 answer differential (the baseline trees) -------------------------------
#
# Defined here rather than shared, because the shared fixture module is not this
# file's to edit. Both trees are `git archive` of the manifest's
# `baseline_revision`; the candidate takes this working tree's `tools/*.py`.
# Both sides run with one hash seed, so a set-ordered message cannot differ by
# process; the only text normalisation is each tree's own root -> `<ROOT>`.

_PINNED_PACK = __import__("pathlib").Path(__file__).resolve().parents[2]


def _baseline_revision() -> str:
    import re

    stated = str(json.loads((_PINNED_PACK / "PACK_MANIFEST.json").read_text(encoding="utf-8"))
                 .get("baseline_revision") or "")
    found = re.match(r"[0-9a-f]{40}", stated)
    assert found, "PACK_MANIFEST.json baseline_revision does not begin with a full revision"
    return found.group(0)


def _quiet_env():
    import os

    return dict(os.environ, PYTHONDONTWRITEBYTECODE="1", GIT_OPTIONAL_LOCKS="0",
                PYTHONHASHSEED="0")


@pytest.fixture(scope="module")
def baseline_trees(tmp_path_factory):
    import io
    import shutil
    import subprocess
    import tarfile

    archive = subprocess.run(
        ["git", "archive", "--format=tar", _baseline_revision()], cwd=str(_PINNED_PACK),
        capture_output=True, check=True, timeout=600, env=_quiet_env()).stdout
    trees = {}
    for side in ("baseline", "candidate"):
        root = tmp_path_factory.mktemp(side)
        with tarfile.open(fileobj=io.BytesIO(archive)) as bundle:
            bundle.extractall(root, filter="data")
        trees[side] = root
    for source in sorted((_PINNED_PACK / "tools").glob("*.py")):
        shutil.copyfile(source, trees["candidate"] / "tools" / source.name)
    return trees


def _run_on_both(trees, command, *, cwd):
    """`command(tools)` -> argv, run on each tree as its own interpreter."""
    import subprocess
    import sys

    answers = {}
    for side, root in trees.items():
        argv = command(root / "tools")
        done = subprocess.run([sys.executable, "-B", *argv], cwd=str(cwd),
                              capture_output=True, timeout=600, env=_quiet_env())
        # A real CLI process is a tool file run directly; a `-c` script is not.
        answers[side] = _answer_text(done, root, cli=argv[0] != "-c")
    return answers


def _frame_lines_normalised(stderr):
    """The one further normalisation SB §11 allows, for a real CLI process
    only and for STDERR only: inside an uncaught-exception traceback (a
    `Traceback (most recent call last):` block and its indented lines), the line
    number of a FRAME line of a pack tool — a line that starts with exactly two
    spaces, `File "<ROOT>/tools/<name>.py", line <digits>, in <name>` — reads
    `line <LINE>`. Frame paths, quoted source lines (indented further, even when
    they contain such text), the exception line, every stderr line outside a
    traceback block, all of stdout and the exit status are compared as they are."""
    import re

    frame = re.compile(r'^(  File "<ROOT>/tools/[A-Za-z0-9_]+\.py", line )[0-9]+(, in .*)$', re.M)
    block = re.compile(r"^Traceback \(most recent call last\):\n(?: .*(?:\n|\Z))*", re.M)
    return block.sub(lambda found: frame.sub(r"\1<LINE>\2", found.group(0)), stderr)


def _answer_text(done, root, *, cli=False):
    """A process's answer, LOSSLESSLY: its bytes decoded with no newline
    translation (a CRLF stays a CRLF), each tree's root replaced by `<ROOT>`,
    and — for a real CLI process — the traceback frame line numbers in STDERR
    by `<LINE>` (stdout is never normalised)."""
    def rooted(data):
        return (data.decode("utf-8", "surrogateescape")
                .replace(str(root.resolve()), "<ROOT>").replace(str(root), "<ROOT>"))

    stdout, stderr = rooted(done.stdout), rooted(done.stderr)
    if cli:
        stderr = _frame_lines_normalised(stderr)
    return f"exit {done.returncode}\n--- stdout\n{stdout}--- stderr\n{stderr}"


def _assert_the_frame_line_normalisation_is_narrow():
    """Its control: two tracebacks that differ only in a tool frame's line
    number read the same; a different exception line, a different quoted
    source line, or a line number outside a tool frame do not; and the same
    frame text in STDOUT, or outside a traceback block in stderr, is never
    normalised."""
    import pathlib
    import types

    def traceback(line, source="print(x[:48])", last="TypeError: 'int' object is not subscriptable",
                  where='"<ROOT>/tools/qualification.py"'):
        return (f"Traceback (most recent call last):\n"
                f"  File {where}, line {line}, in _cli\n    {source}\n{last}\n")

    assert _frame_lines_normalised(traceback(923)) == _frame_lines_normalised(traceback(930))
    assert "line <LINE>, in _cli" in _frame_lines_normalised(traceback(923))
    assert _frame_lines_normalised(traceback(923)) != _frame_lines_normalised(
        traceback(923, last="ValueError: 'int' object is not subscriptable"))
    assert _frame_lines_normalised(traceback(923)) != _frame_lines_normalised(
        traceback(923, source="print(x[:49])"))
    assert _frame_lines_normalised(traceback(5, where='"<ROOT>/other.py"')) != (
        _frame_lines_normalised(traceback(6, where='"<ROOT>/other.py"')))
    assert _frame_lines_normalised("line 923\n") == "line 923\n"
    # A quoted SOURCE line that contains frame-looking text is not a frame.
    quoted = lambda number: traceback(  # noqa: E731
        5, source=f'File "<ROOT>/tools/x.py", line {number}', where='"<ROOT>/tools/qualification.py"')
    assert _frame_lines_normalised(quoted(10)) != _frame_lines_normalised(quoted(11))
    assert f'    File "<ROOT>/tools/x.py", line 10\n' in _frame_lines_normalised(quoted(10))

    # NEGATIVE CONTROLS: through the real composition, a real CLI process's
    # stdout, and a location line in stderr outside a traceback block, keep
    # their line numbers; only a stderr traceback frame is relaxed.
    root = pathlib.Path("/nonexistent-root-for-the-control")

    def answer(stdout, stderr):
        done = types.SimpleNamespace(returncode=1, stdout=stdout.encode(), stderr=stderr.encode())
        return _answer_text(done, root, cli=True)

    def located(line):
        return f'File "{root}/tools/x.py", line {line}\n'

    assert answer(located(10), "") != answer(located(11), "")
    assert answer(traceback(5, where='"<ROOT>/tools/x.py"'), "") != answer(
        traceback(6, where='"<ROOT>/tools/x.py"'), "")
    assert answer("", located(10)) != answer("", located(11))
    assert answer("", traceback(5, where='"<ROOT>/tools/x.py"')) == answer(
        "", traceback(6, where='"<ROOT>/tools/x.py"'))
    assert answer("", "note\n" + located(10)) != answer("", "note\n" + located(11))


def _difference(answers) -> str:
    import difflib

    return "".join(difflib.unified_diff(
        answers["baseline"].splitlines(keepends=True),
        answers["candidate"].splitlines(keepends=True), "2.6.0", "candidate", n=1))[:3000]


_ELIGIBILITY_LIBRARY = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
import provider_manifest, provider_state, routing

spec = json.loads(open(sys.argv[2], encoding="utf-8").read())
manifest = provider_manifest.ProviderManifest.from_mapping(spec["manifest"])
base = dict(task_class="T", manifests=[manifest], authorised_pools=["vendor-a-membership"],
            environment={}, now=spec["now"])
cases = {
    "clean": dict(base),
    "default": dict(task_class="T"),
    "capacity quarantine": dict(base, capacity_document=spec["capacity"]),
    "quarantined pools": dict(base, quarantined_pools={"vendor-a-membership": "unreadable"}),
    "runtime states": dict(base, runtime_states=[provider_state.RuntimeState(
        tuple(spec["identity"]), "AVAILABLE", 100.0, "adapter-x", "observed")]),
}
for name, keywords in cases.items():
    for log in (spec["log"], spec["mixed"]):
        print(f"=== {name} over {log}")
        try:
            report = routing.eligibility_report(log, **keywords)
        except Exception as exc:
            print({"raised": type(exc).__name__, "cause": str(exc)})
            continue
        print(json.dumps(report.as_dict(), indent=1))
        print(report.render())
"""


def test_default_eligibility_payload_and_cli_are_unchanged_from_the_baseline(
        tmp_path, baseline_trees):
    """Every routing CLI mode, the default no-argument read of each tree's own
    shipped log included, and the default report's `as_dict()` and `render()`
    over clean, capacity-quarantine and runtime-state inputs: byte for byte
    what 2.6.0 answers, after the one `<ROOT>` normalisation."""
    _assert_the_frame_line_normalisation_is_narrow()
    fixture = tmp_path / "fixture"
    fixture.mkdir()
    log = _confirmed_log(fixture)
    mixed = _quarantine_log(fixture / "mixed.jsonl", [
        _quarantine_confirmed_row(), dict(_quarantine_confirmed_row(), identity={"bogus": "x"})])
    identity = routing.eligibility_report(log, task_class="T").rows[0].identity
    (fixture / "discovery.json").write_text(json.dumps({
        "schema": "runtime-pack-discovery-1", "producer": "worker-a@gateway-a.example",
        "models": [{"identifier": "confirmed-model"}, {"identifier": "another-model"}]}),
        encoding="utf-8")
    _inventory(fixture, identity, observed_at=_PINNED_NOW - 30, state="AVAILABLE",
               reason="observed").rename(fixture / "runtime-states.json")
    manifest_path = _write_project_manifest(fixture)
    _project_contract(fixture, _providers_block(provider_manifest.manifest_digest(manifest_path))
                      + _cost_policy_block())
    capacity_document = {"pools": [
        {"pool_id": "vendor-a-membership", "remaining": 100, "unit": "req",
         "observed_at": _pinned_iso(_PINNED_NOW - 60)},
        {"pool_id": "pool-unreadable", "remaining": -1, "unit": "req",
         "observed_at": _pinned_iso(_PINNED_NOW - 60)},
    ]}
    (fixture / "CAPACITY.json").write_text(json.dumps(capacity_document), encoding="utf-8")

    now = str(_PINNED_NOW)
    eligibility = ["--eligibility", "--observations", "observations.jsonl", "--task-class", "T",
                   "--now", now]
    modes = {
        "RT-H": ["--help"],
        "RT-X": ["--no-such-flag-9f"],
        "RT-0": [],
        "RT-1": ["observations.jsonl"],
        "RT-2": ["observations.jsonl", "--json"],
        "RT-3": ["observations.jsonl", "--task-class", "T"],
        "RT-4": ["observations.jsonl", "--discovery", "discovery.json"],
        "RT-5": ["observations.jsonl", "--runtime-states", "runtime-states.json", "--now", now],
        "RT-6": eligibility,
        "RT-7": eligibility + ["--json"],
        "RT-8": eligibility + ["--manifest", "providers/vendor-a-plan.json",
                               "--authorised-pool", "vendor-a-membership"],
        "RT-9": eligibility + ["--capacity", "CAPACITY.json"],
        "RT-10": eligibility + ["--project", "PROJECT.yaml"],
        "RT-11": eligibility + ["--runtime-states", "runtime-states.json"],
        "RT-12": eligibility + ["--purpose", CRITICAL, "--require-distinct-vendor",
                                "--subject-producer", "X", "--subject-vendor", "V"],
        "RT-13": eligibility + ["--environment-from-current-process"],
        "RT-14": ["observations.jsonl", "--project", "PROJECT.yaml"],
        "RT-15": ["--eligibility", "--observations", "observations.jsonl"],
        "mixed log": ["mixed.jsonl"],
        "mixed log, eligibility": ["--eligibility", "--observations", "mixed.jsonl",
                                   "--task-class", "T", "--now", now],
    }
    for mode, argv in modes.items():
        answers = _run_on_both(baseline_trees, lambda tools: [str(tools / "routing.py"), *argv],
                               cwd=fixture)
        assert answers["candidate"] == answers["baseline"], f"{mode}:\n{_difference(answers)}"
        if mode == "RT-0":
            assert "<ROOT>/policy/observations.jsonl" in answers["baseline"]

    spec = fixture / "library.json"
    spec.write_text(json.dumps({"manifest": _manifest_mapping(), "now": _PINNED_NOW,
                                "capacity": capacity_document, "identity": list(identity),
                                "log": str(log), "mixed": str(mixed)}), encoding="utf-8")
    answers = _run_on_both(baseline_trees, lambda tools: [
        "-c", _ELIGIBILITY_LIBRARY, str(tools), str(spec)], cwd=fixture)
    assert answers["baseline"].startswith("exit 0\n"), answers["baseline"][-2000:]
    assert '"quarantined": [' in answers["baseline"]
    assert "runtime_state" in answers["baseline"]
    assert answers["candidate"] == answers["baseline"], _difference(answers)


_DATACLASS_SHAPES = r"""
import dataclasses, json, sys
sys.path.insert(0, sys.argv[1])
import activity, backend_contract, capability_open, continuation, live_dashboard
import projection, qualification, routing

def stable(field):
    if field.default is not dataclasses.MISSING:
        value = field.default
        plain = (type(None), bool, int, float, str)
        if isinstance(value, plain) or (isinstance(value, tuple)
                                        and all(isinstance(item, plain) for item in value)):
            return repr(value)
        return "object:" + f"{type(value).__module__}.{type(value).__qualname__}"
    if field.default_factory is not dataclasses.MISSING:
        factory = field.default_factory
        return "factory:" + f"{factory.__module__}.{factory.__qualname__}"
    return "MISSING"

shapes = {}
for module in (activity, backend_contract, capability_open, continuation, live_dashboard,
               projection, qualification, routing):
    for name, value in sorted(vars(module).items()):
        if name.startswith("_") or not isinstance(value, type):
            continue
        if not dataclasses.is_dataclass(value) or value.__module__ != module.__name__:
            continue
        shapes[f"{module.__name__}.{name}"] = [
            [field.name, field.type if isinstance(field.type, str) else repr(field.type),
             stable(field)] for field in dataclasses.fields(value)]
print(json.dumps(shapes, indent=1, sort_keys=True))
"""


def test_no_public_dataclass_changed_shape(tmp_path, baseline_trees):
    """Every public dataclass the eight changed modules define — found by
    asking each module on each tree, not from a hand list — has the field
    names, the annotation text and the defaults it had in 2.6.0. A count is
    carried in a return value, never in a new field."""
    answers = _run_on_both(baseline_trees, lambda tools: [
        "-c", _DATACLASS_SHAPES, str(tools)], cwd=tmp_path)
    assert answers["baseline"].startswith("exit 0\n"), answers["baseline"][-2000:]
    shapes = json.loads(answers["baseline"].split("--- stdout\n", 1)[1]
                        .split("--- stderr\n")[0])
    for name in ("routing.EligibilityReport", "continuation.LivenessReport",
                 "projection.Projection", "projection.Panel", "projection.Cell",
                 "activity.Event", "capability_open.ComponentResult",
                 "backend_contract.TaskClassGrade", "live_dashboard.RegistryEntry"):
        assert name in shapes, f"the sweep did not find {name}, so it reads less than it claims"
    assert answers["candidate"] == answers["baseline"], _difference(answers)


# --- one reading of the observation log (SB §8.2/§8.3) --------------------------------
#
# A reader that shows figures AND findings must take both from ONE read of the
# log: a second read could see a row the partition never saw, and that row would
# then be counted with no finding beside it. The reads are counted at the
# file-reading boundary (`Path.read_text`, `Path.read_bytes`, `Path.open`,
# `open`, `os.open`), so the count does not depend on which private helper a
# reader uses. The read COUNT is what pins the property; every read after the
# first is answered from different content only so that the fixture can show a
# different answer. Each target is read once BEFORE the probe is installed, so
# a reader that caches by path and reads nothing fails the count.

def _single_read_probe(monkeypatch, log, later_log):
    """Count reads of `log`; the first sees `log`, every later one sees `later_log`."""
    import builtins
    import io
    import os
    import pathlib

    target = os.path.realpath(log)
    reads = []
    inside = [0]

    def watching(original, kind):
        def wrapper(first, *args, **kwargs):
            if (inside[0] or not isinstance(first, (str, bytes, os.PathLike))
                    or os.path.realpath(first) != target):
                return original(first, *args, **kwargs)
            reads.append(kind)
            inside[0] += 1
            try:
                return original(first if len(reads) == 1 else later_log, *args, **kwargs)
            finally:
                inside[0] -= 1
        return wrapper

    for owner, name in ((pathlib.Path, "read_text"), (pathlib.Path, "read_bytes"),
                        (pathlib.Path, "open"), (builtins, "open"), (io, "open"),
                        (os, "open")):
        monkeypatch.setattr(owner, name, watching(getattr(owner, name), name))
    return reads


def test_quarantine_eligibility_report_reads_the_log_once(tmp_path, monkeypatch):
    """The report and its findings come from ONE read of the log. On any read
    after the first the log gains a P2 row, a P4 row and a valid row; a report
    that read twice would grade a row the partition never saw."""
    with_quarantine = _new_routing_name("eligibility_report_with_quarantine")
    first_rows = [_quarantine_confirmed_row(), _quarantine_confirmed_row()]
    later_rows = first_rows + [
        dict(_quarantine_confirmed_row(), identity={"bogus": "x"}),
        dict(_quarantine_confirmed_row(), pool_id=["x"]),
        _quarantine_confirmed_row(),
    ]
    first = _quarantine_log(tmp_path / "first.jsonl", first_rows)
    later = _quarantine_log(tmp_path / "later.jsonl", later_rows)
    identity = routing.eligibility_report(first, task_class="T").rows[0].identity
    keywords = dict(task_class="T", purpose=ROUTINE, manifests=[_provider_manifest()],
                    authorised_pools=["vendor-a-membership"], environment={},
                    runtime_states=[_runtime_for(identity, "AVAILABLE")])
    expected = with_quarantine(first, **keywords)
    assert expected[1] == ()
    assert [row.eligible for row in expected[0].rows] == [True]
    # The later content can answer differently (the fixture), though the count is what pins it.
    assert with_quarantine(later, **keywords) != expected

    log = _quarantine_log(tmp_path / "observations.jsonl", first_rows)
    with_quarantine(log, **keywords)  # warm-up on the same path
    reads = _single_read_probe(monkeypatch, log, later)
    answer = with_quarantine(log, **keywords)
    monkeypatch.undo()
    assert len(reads) == 1, f"the report read the log {len(reads)} times: {reads}"
    assert answer == expected
    assert answer[1] == (), "a finding named a row from the later content"


def test_legacy_eligibility_report_looks_its_reader_up_when_it_grades(tmp_path, monkeypatch):
    """`eligibility_report` is the 2.6.0 function, and 2.6.0 looked
    `qualification.qualifications_from_observations` up when the report reached
    its grades — after the manifests were consumed — not when the call began.
    Consuming `manifests` replaces that name; the replacement must be the one
    called. The identical logic holds for the 2.6.0 tree's `routing.py`, whose
    `eligibility_report` calls `qualification.qualifications_from_observations`
    at the same point, after `_distinct_manifests(tuple(manifests))`."""
    import qualification

    log = _quarantine_log(tmp_path / "observations.jsonl", [_quarantine_confirmed_row()])
    original = qualification.qualifications_from_observations
    called = []

    def replacement(*args, **kwargs):
        called.append("replacement")
        return {}

    def manifests_that_replace_the_reader():
        monkeypatch.setattr(qualification, "qualifications_from_observations", replacement)
        return
        yield  # a generator yielding nothing: the replacement is made while it is consumed

    try:
        report = routing.eligibility_report(
            log, task_class="T", manifests=manifests_that_replace_the_reader())
    finally:
        monkeypatch.setattr(qualification, "qualifications_from_observations", original)
    assert called == ["replacement"], "the reader looked up before the manifests were consumed"
    assert report.rows == ()
