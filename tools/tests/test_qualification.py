"""Every attempt to obtain a qualification from something that is not evidence of one.

These are the oracles frozen in `docs/RP2.4-DESIGN-C40-qualification-identity.md`
before the module existed, so the implementation could not choose them. Two are
there because independent readers of the design found that the first versions
would have passed against an implementation doing the wrong thing.

Not shape tests. A shape test passes against a structure that lets a reader
conclude anything.
"""

import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
from dataclasses import replace
from pathlib import Path

import pytest

import backend_contract
import qualification as q
from qualification import (
    CONFIGURATION_DIMENSIONS,
    KEYED_DIMENSIONS,
    UNKNOWN,
    ConfigurationIdentity,
    Equivalence,
    Invalidation,
    QualificationError,
)

#: THE CONTRACT, WRITTEN OUT HERE AND NOT IMPORTED. The parametrised cases below
#: used to take their dimensions from `qualification.CONFIGURATION_DIMENSIONS`,
#: so deleting a dimension from the implementation deleted its own tests: an
#: independent reader dropped `client` from the tuple, its cases simply stopped
#: being collected, every remaining test passed, and a configuration differing
#: only in its client then inherited `confirmed`.
#:
#: A test that derives its expectation from the implementation under test is not
#: evidence. This is the expectation.
REQUIRED_CONFIGURATION_DIMENSIONS = (
    "surface",
    "family",
    "client",
    "model_observed",
    "effort",
    "isolation",
    "network",
    "authentication_class",
)
REQUIRED_KEYED_DIMENSIONS = REQUIRED_CONFIGURATION_DIMENSIONS + ("task_class",)

#: The shipped observation log, anchored to THIS FILE — three levels up is the
#: pack root that owns `policy/` — and not to whatever directory the caller
#: happened to invoke pytest from. Several oracles below read the pack's own
#: history, and a caller-relative name made the same command pass in the pack
#: root and fail everywhere else, which is a property of the caller, not of the
#: evidence. The bytes read are the shipped bytes either way; nothing here is
#: copied, patched or redirected.
SHIPPED_OBSERVATIONS = Path(__file__).resolve().parents[2] / "policy" / "observations.jsonl"


def test_the_key_is_the_nine_dimensions_this_release_promised():
    """Stated independently, in this file, and compared — not imported."""
    assert tuple(CONFIGURATION_DIMENSIONS) == REQUIRED_CONFIGURATION_DIMENSIONS
    assert tuple(KEYED_DIMENSIONS) == REQUIRED_KEYED_DIMENSIONS
    assert len(REQUIRED_KEYED_DIMENSIONS) == 9
    # And the key really has nine slots, so a dimension cannot be dropped from
    # the tuple while the key keeps answering as if it were there.
    assert len(COMPLETE.key("T")) == 9


COMPLETE = ConfigurationIdentity(
    surface="a-surface",
    family="a-family",
    client="a-client",
    model_observed="a-model",
    effort="high",
    isolation="read-only",
    network="none",
    authentication_class="subscription",
    identity_method="execution_surface_turn_record",
    build="1.2.3",
)


def _row(identity: ConfigurationIdentity, task_class: str, outcome: str, **extra) -> dict:
    """One observation in the log's own shape, built from an identity."""
    tokens = [
        f"surface={identity.surface}",
        f"family={identity.family}",
        f"agent={identity.client}",
        f"model={identity.model_requested if identity.model_requested != UNKNOWN else identity.model_observed}",
        f"model_observed={identity.model_observed}",
        f"identity_method={identity.identity_method}",
        f"auth={identity.authentication_class}",
        f"effort_observed={identity.effort}",
        f"isolation={identity.isolation}",
        f"network={identity.network}",
        f"build={identity.build}",
    ]
    row = {
        "recorded_at": "2026-09-05",
        "dispatch_date": "2026-09-05",
        "configuration": " ".join(tokens),
        "task_class": task_class,
        "outcome": outcome,
        "detail": "fixture",
        "evidence": "fixture",
        "provenance": "fixture",
    }
    row.update(extra)
    return row


def _log(tmp_path, rows, name="observations.jsonl"):
    path = tmp_path / name
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
    return path


# --- O1: the grades, and that they stay at the class they were observed at ----


def test_grades_and_stays_at_its_own_class(tmp_path):
    """One validation is provisional, two are confirmed, and a contradiction at
    the same key outranks both — and none of it reaches another task class."""
    one = _log(tmp_path, [_row(COMPLETE, "T", "validated")], "one.jsonl")
    assert q.qualifications_from_observations(one)[COMPLETE.key("T")].grade == "provisional"

    two = _log(tmp_path, [_row(COMPLETE, "T", "validated")] * 2, "two.jsonl")
    assert q.qualifications_from_observations(two)[COMPLETE.key("T")].grade == "confirmed"

    against = _log(
        tmp_path,
        [_row(COMPLETE, "T", "validated"), _row(COMPLETE, "T", "validated"),
         _row(COMPLETE, "T", "contradicted")],
        "against.jsonl",
    )
    graded = q.qualifications_from_observations(against)
    assert graded[COMPLETE.key("T")].grade == "contradicted", (
        "two validations must not outvote a contradiction; adverse evidence is not averaged away"
    )

    # And nothing reached the other class.
    grade, prior = q.grade_for(COMPLETE, "ANOTHER-T", graded, {})
    assert grade.grade == "unprobed" and grade.observations == 0
    assert prior is None


# --- O3: no inheritance across ANY keyed dimension ----------------------------


@pytest.mark.parametrize("dimension", REQUIRED_CONFIGURATION_DIMENSIONS)
def test_does_not_inherit_across_one_changed_dimension(tmp_path, dimension):
    """Change exactly one keyed dimension away from a twice-validated identity
    and the result is `unprobed`.

    Parametrised over every dimension rather than over the one that motivated
    the release: an independent reader pointed out that a fixture naming only the
    model would be satisfied by an implementation that keyed on the model alone.
    """
    log = _log(tmp_path, [_row(COMPLETE, "T", "validated")] * 2)
    graded = q.qualifications_from_observations(log)
    assert graded[COMPLETE.key("T")].grade == "confirmed"

    other = replace(COMPLETE, **{dimension: "something-else"})
    assert other.complete, "the collision fixture must itself be complete, or it proves nothing"
    grade, _prior = q.grade_for(other, "T", graded, {})
    assert grade.grade == "unprobed", (
        f"changing {dimension} left the grade at {grade.grade!r}; that dimension is not in the key"
    )
    assert grade.observations == 0


def test_a_brand_new_model_in_a_confirmed_family_does_not_inherit(tmp_path):
    """The release's motivating case, against the shipped log rather than a fixture."""
    shipped = q.qualifications_from_observations(SHIPPED_OBSERVATIONS)
    priors = q.priors_from_observations(SHIPPED_OBSERVATIONS)
    never_run = replace(COMPLETE, family="codex-cli", model_observed="a-model-nobody-ran")

    grade, prior = q.grade_for(never_run, "blind_closure_audit_cross_vendor", shipped, priors)
    assert grade.grade == "unprobed"
    assert prior is not None and prior.advisory
    assert prior.grade.grade == "confirmed", (
        "the family history must still be REPORTED; hiding it would be a different defect"
    )
    assert "not this configuration's track record" in prior.sentence()


# --- O4: incompleteness, per dimension and by provenance ---------------------


@pytest.mark.parametrize("dimension", REQUIRED_CONFIGURATION_DIMENSIONS)
def test_incomplete_in_one_dimension_answers_nothing(tmp_path, dimension):
    log = _log(tmp_path, [_row(COMPLETE, "T", "validated")] * 2)
    graded = q.qualifications_from_observations(log)
    blank = replace(COMPLETE, **{dimension: UNKNOWN})
    assert not blank.complete
    assert any(dimension in reason for reason in blank.incompleteness())
    grade, _ = q.grade_for(blank, "T", graded, {})
    assert grade.grade == "unprobed"


def test_incomplete_when_the_observed_field_holds_a_requested_value(tmp_path):
    """The shape an independent reader found getting past the first design.

    An adapter that copies the requested slug into the observed field and labels
    the provenance honestly produces a row whose observed model is PRESENT. A
    check that only looked for an absent observed model would qualify it.
    """
    copied = replace(COMPLETE, identity_method="requested_only")
    assert not copied.complete
    assert any("not observed" in reason for reason in copied.incompleteness())

    log = _log(tmp_path, [_row(copied, "T", "validated")] * 2)
    graded = q.qualifications_from_observations(log)
    assert graded == {}, "a requested-only provenance produced a per-configuration grade"
    grade, _ = q.grade_for(copied, "T", graded, {})
    assert grade.grade == "unprobed"


def test_every_shipped_observation_predating_this_release_is_prior_only():
    """The migration, asserted rather than described.

    No historical row records an observed model, an authentication class or a
    surface, so none can become a track record without inventing one. This is
    what "conservative migration" has to mean if it means anything.
    """
    rows = [json.loads(line) for line
            in open(SHIPPED_OBSERVATIONS, encoding="utf-8") if line.strip()]
    historical = [row for row in rows if row.get("recorded_at", "") < "2026-09-05"]
    assert len(historical) >= 41
    assert not any(q.identity_from_observation(row).complete for row in historical), (
        "a pre-2.4.0 observation was read as a complete identity; the migration invented a fact"
    )


# --- O7: equivalence never moves a grade -------------------------------------


def test_equivalence_moves_no_grade_and_only_offers_prior(tmp_path):
    log = _log(tmp_path, [_row(COMPLETE, "T", "validated")] * 2)
    graded = q.qualifications_from_observations(log)
    target = replace(COMPLETE, model_observed="renamed-model")
    alias = Equivalence(
        surface=COMPLETE.surface, family=COMPLETE.family, client=COMPLETE.client,
        from_model=COMPLETE.model_observed, to_model="renamed-model",
        reason="the vendor renamed the slug and said so",
    )
    assert q.equivalence_problems(alias) == ()

    grade, _ = q.grade_for(target, "T", graded, {})
    assert grade.grade == "unprobed", "a declared alias moved a grade"

    prior = q.prior_via_equivalence(target, "T", (alias,), graded)
    assert prior is not None and prior.advisory
    assert "DECLARED ALIAS" in prior.sentence()
    assert "stays unprobed" in prior.sentence()


@pytest.mark.parametrize("dimension", ("surface", "family", "client"))
def test_equivalence_may_not_cross_an_execution_context(tmp_path, dimension):
    log = _log(tmp_path, [_row(COMPLETE, "T", "validated")] * 2)
    graded = q.qualifications_from_observations(log)
    target = replace(COMPLETE, model_observed="renamed-model", **{dimension: "elsewhere"})
    alias = Equivalence(
        surface=COMPLETE.surface, family=COMPLETE.family, client=COMPLETE.client,
        from_model=COMPLETE.model_observed, to_model="renamed-model", reason="stated",
    )
    assert q.prior_via_equivalence(target, "T", (alias,), graded) is None, (
        f"an equivalence reached across {dimension}"
    )


def test_an_equivalence_with_no_reason_is_not_a_declaration():
    problems = q.equivalence_problems(
        Equivalence(surface="s", family="f", client="c", from_model="a", to_model="b", reason="  ")
    )
    assert any("not a declaration" in problem for problem in problems)


def test_an_undeclared_alias_merges_nothing(tmp_path):
    log = _log(tmp_path, [_row(COMPLETE, "T", "validated")] * 2)
    graded = q.qualifications_from_observations(log)
    target = replace(COMPLETE, model_observed="renamed-model")
    assert q.prior_via_equivalence(target, "T", (), graded) is None
    assert q.grade_for(target, "T", graded, {})[0].grade == "unprobed"


# --- invalidation: recovers, and cannot launder ------------------------------


def test_an_invalidation_drops_history_and_caps_the_result(tmp_path):
    """A client defect must not contradict a configuration forever, and removing
    history must not be a way to reach `confirmed`."""
    old = replace(COMPLETE, build="1.0.0")
    log = _log(tmp_path, [
        _row(old, "T", "validated"), _row(old, "T", "validated"), _row(old, "T", "contradicted"),
    ])
    assert q.qualifications_from_observations(log)[old.key("T")].grade == "contradicted"

    invalidation = Invalidation(
        surface=old.surface, family=old.family, client=old.client,
        model_observed=old.model_observed, before_build="2.0.0",
        reason="the client truncated repository reads; repaired in 2.0.0",
    )
    graded = q.qualifications_from_observations(log, invalidations=(invalidation,))
    assert graded[old.key("T")].grade == "unprobed", (
        "every observation before the boundary must be dropped, favourable and adverse alike"
    )

    # Drop ONE adverse row and leave two validations standing. Without the cap
    # this reads `confirmed`, which is a qualification obtained by deleting the
    # evidence against it.
    boundary = replace(invalidation, before_build="1.1.0")
    mixed = _log(tmp_path, [
        _row(replace(COMPLETE, build="1.0.0"), "T", "contradicted"),
        _row(COMPLETE, "T", "validated"),
        _row(COMPLETE, "T", "validated"),
    ], "mixed.jsonl")
    assert q.qualifications_from_observations(mixed)[COMPLETE.key("T")].grade == "contradicted"
    capped = q.qualifications_from_observations(mixed, invalidations=(boundary,))
    assert capped[COMPLETE.key("T")].grade == "provisional", (
        "an identity whose adverse history was invalidated must not reach `confirmed`; the cap "
        "is what stops evidence against a configuration being deleted into a qualification"
    )

    # Dropping only FAVOURABLE rows launders nothing, so the cap must not fire.
    favourable = _log(tmp_path, [
        _row(replace(COMPLETE, build="1.0.0"), "T", "validated"),
        _row(COMPLETE, "T", "validated"),
        _row(COMPLETE, "T", "validated"),
    ], "favourable.jsonl")
    uncapped = q.qualifications_from_observations(favourable, invalidations=(boundary,))
    assert uncapped[COMPLETE.key("T")].grade == "confirmed", (
        "capping an invalidation that dropped nothing adverse punishes an honest declaration"
    )


def test_an_observation_whose_build_cannot_be_ordered_is_kept(tmp_path):
    odd = replace(COMPLETE, build="nightly")
    log = _log(tmp_path, [_row(odd, "T", "contradicted")])
    invalidation = Invalidation(
        surface=odd.surface, family=odd.family, client=odd.client,
        model_observed=odd.model_observed, before_build="2.0.0", reason="stated",
    )
    graded = q.qualifications_from_observations(log, invalidations=(invalidation,))
    assert graded[odd.key("T")].grade == "contradicted", (
        "an unorderable build must not be treated as older; that is how adverse evidence "
        "disappears"
    )


def test_an_invalidation_with_no_reason_is_refused(tmp_path):
    log = _log(tmp_path, [_row(COMPLETE, "T", "validated")])
    with pytest.raises(QualificationError) as caught:
        q.qualifications_from_observations(log, invalidations=(Invalidation(
            surface="s", family="f", client="c", model_observed="m",
            before_build="2.0.0", reason="",
        ),))
    assert "deletion" in str(caught.value)


# --- O8: one mutation per keyed dimension ------------------------------------


@pytest.mark.parametrize("dropped", REQUIRED_KEYED_DIMENSIONS)
def test_mutation_per_dimension_dropping_it_from_the_key_is_caught(tmp_path, dropped):
    """Break the key one dimension at a time and show the collision fixture kills it.

    The mutant is the key with `dropped` removed. If the surviving key still
    separates the two identities, the fixture is not discriminating for that
    dimension and this test says so — which is the failure mode an independent
    reader named: *a fixture whose values make the mutant observationally
    equivalent is not evidence*.
    """
    if dropped == "task_class":
        left, right = ("T", "OTHER-T")
        first, second = COMPLETE, COMPLETE
    else:
        left = right = "T"
        first, second = COMPLETE, replace(COMPLETE, **{dropped: "something-else"})

    def key(identity, task_class):
        full = dict(zip(REQUIRED_KEYED_DIMENSIONS, identity.key(task_class)))
        return tuple(v for k, v in full.items() if k != dropped)

    assert first.key(left) != second.key(right), "the fixture does not differ under the real key"
    assert key(first, left) == key(second, right), (
        f"dropping {dropped} still distinguishes these two identities, so this fixture cannot "
        f"kill that mutant"
    )

    log = _log(tmp_path, [_row(first, left, "validated")] * 2)
    graded = q.qualifications_from_observations(log)
    grade, _ = q.grade_for(second, right, graded, {})
    assert grade.grade == "unprobed", (
        f"the real key does not separate identities differing only in {dropped}"
    )


def test_a_key_without_a_task_class_is_refused():
    with pytest.raises(QualificationError) as caught:
        COMPLETE.key(UNKNOWN)
    assert "unprobed at every other" in str(caught.value)


# --- the vocabulary is the existing one, not a second one --------------------


def test_the_grades_are_the_packs_own_grades():
    """No duplicate semantics: this module grades with `backend_contract`'s words."""
    log = SHIPPED_OBSERVATIONS
    for grade in q.qualifications_from_observations(log).values():
        assert grade.grade in backend_contract.QUALIFICATION_GRADES


def test_the_family_prior_is_the_family_keyed_derivation_itself():
    """Not a reimplementation that could drift from the routing table."""
    log = SHIPPED_OBSERVATIONS
    assert q.priors_from_observations(log) == backend_contract.grades_from_observations(log)


# --- the denylist was a list of spellings, not a rule about meaning ----------


@pytest.mark.parametrize("marker", [
    "unobserved", "not_observed", "NOT-OBSERVED", "not observed",
    "requested_only", "Requested Only", "REQUESTED-ONLY", "requested",
    "assumed", "inferred", "declared", "guessed", "presumed", "n/a", "N / A",
    "  unknown  ", "from the brief", "as requested", "default", "",
])
def test_incomplete_for_every_spelling_of_a_provenance_that_says_unobserved(marker):
    """One claim, many spellings, and the exact-string list held only some.

    An independent reader walked a COMPLETE identity carrying `unobserved` — a
    word plainly saying the identity was not observed — all the way to
    `confirmed`, because the denylist held `not_observed` and not that. Compared
    by word now, so punctuation and case cannot evade the rule.
    """
    identity = replace(COMPLETE, identity_method=marker)
    assert not identity.complete, f"{marker!r} was read as an observation of identity"
    assert any("not observed" in reason for reason in identity.incompleteness())


@pytest.mark.parametrize("marker", [
    "rollout_turn_context", "execution_surface_turn_record", "provider_response_header",
    "a-surface-nobody-has-written-yet", "turn_context",
])
def test_a_method_that_names_a_surface_is_still_admissible(marker):
    """The bound in the other direction: an ALLOWLIST of surfaces would age the
    way the model vocabulary this release replaced aged, so a surface nobody has
    heard of must still be admissible."""
    assert replace(COMPLETE, identity_method=marker).complete


def test_the_unobserved_marker_that_got_past_the_first_denylist_grades_nothing(tmp_path):
    """End to end, on the exact input an independent reader used."""
    unobserved = replace(COMPLETE, identity_method="unobserved")
    log = _log(tmp_path, [_row(unobserved, "T", "validated")] * 2)
    assert q.qualifications_from_observations(log) == {}


# --- a key stated twice is the same ambiguity with better punctuation --------


def test_a_repeated_key_makes_the_identity_incomplete(tmp_path):
    """The parser builds a mapping, so the last occurrence silently wins.

    Appending `model_observed=` to a string that already carries one changes
    which configuration the observation is filed under, and nothing says a
    choice was made. Found by attacking configuration serialisation against
    qualification rather than either alone.
    """
    row = _row(COMPLETE, "T", "validated")
    row["configuration"] += " model_observed=SOMETHING-ELSE"
    identity = q.identity_from_observation(row)
    assert not identity.complete
    assert any("appears 2 times" in reason for reason in identity.incompleteness())

    log = _log(tmp_path, [row, dict(row)])
    assert q.qualifications_from_observations(log) == {}, (
        "an ambiguous configuration string produced a per-configuration grade"
    )


def test_a_repeated_key_is_refused_even_when_both_values_agree():
    """Refusing only on disagreement was considered and rejected: a writer that
    emits a key twice is defective either way, and a rule that tolerates the
    harmless case has to decide which case it is."""
    row = _row(COMPLETE, "T", "validated")
    row["configuration"] += f" model_observed={COMPLETE.model_observed}"
    assert not q.identity_from_observation(row).complete


def test_a_clean_configuration_string_is_still_read():
    """The bound in the other direction: the guard must not refuse every row."""
    assert q.identity_from_observation(_row(COMPLETE, "T", "validated")).complete
    for line in open(SHIPPED_OBSERVATIONS, encoding="utf-8"):
        if line.strip():
            q.identity_from_observation(json.loads(line))  # must not raise


def test_the_structured_identity_carries_what_the_string_cannot(tmp_path):
    """An identifier containing a space, round-tripped through an observation."""
    spaced = replace(COMPLETE, model_observed="MODEL WITH SPACES")
    row = _row(COMPLETE, "T", "validated")
    row["identity"] = {"model_observed": "MODEL WITH SPACES"}
    identity = q.identity_from_observation(row)
    assert identity.model_observed == "MODEL WITH SPACES"
    assert identity.complete

    log = _log(tmp_path, [row, dict(row)])
    graded = q.qualifications_from_observations(log)
    assert graded[spaced.key("T")].grade == "confirmed"
    # And the prefix gets nothing.
    assert q.grade_for(replace(COMPLETE, model_observed="MODEL"), "T", graded, {})[0].grade == \
        "unprobed"


def test_a_structured_identity_field_nothing_reads_is_refused(tmp_path):
    row = _row(COMPLETE, "T", "validated")
    row["identity"] = {"vibes": "good"}
    with pytest.raises(QualificationError) as caught:
        q.identity_from_observation(row)
    assert "nothing reads" in str(caught.value)


# --- One normalisation boundary for every identity ingestion path ---

@pytest.mark.parametrize("spelling", [
    "unknown", "UNKNOWN", "Unknown", "  unknown  ", "un_known", "un-known", "UN KNOWN", "",
])
@pytest.mark.parametrize("dimension", [
    "effort", "model_observed", "surface", "family", "client",
    "isolation", "network", "authentication_class",
])
def test_unknown_reads_the_same_through_both_identity_paths(spelling, dimension):
    """A dimension nobody established cannot become established by its spelling.

    2.4.0 normalised `unknown` in the packed configuration string and did not
    normalise it in the structured mapping, so the same honest answer completed
    an identity through one supported path and refused through the other.
    """
    complete = dict(surface="codex-cli", family="gpt-6", client="0.153.3",
                    model_observed="a-model", effort="high", isolation="workspace-write",
                    network="denied", authentication_class="subscription",
                    identity_method="turn_context")
    declared = dict(complete, **{dimension: spelling})
    structured = q.identity_from_observation({"identity": declared})
    assert not structured.complete, (
        f"{dimension}={spelling!r} completed an identity through the structured path")
    assert any(dimension in reason for reason in structured.incompleteness())

    # THE PACKED PATH TOO, which this test's name claims and did not do. An
    # independent reader restored the old packed normalisation and all of these
    # cases still passed, because only the mapping was exercised — and the
    # defect that survived in `surface` was on the packed side. Named keys
    # differ between the two spellings, which is why the mapping is built here
    # rather than reusing the one above.
    packed_key = {"effort": "effort_observed", "client": "agent",
                  "authentication_class": "auth"}.get(dimension, dimension)
    tokens = {"surface": "codex-cli", "family": "gpt-6", "agent": "0.153.3",
              "model_observed": "a-model", "effort_observed": "high",
              "isolation": "workspace-write", "network": "denied",
              "auth": "subscription", "identity_method": "turn_context"}
    tokens[packed_key] = spelling if spelling.strip() else "unknown"
    packed = q.identity_from_configuration(
        " ".join(f"{key}={value}" for key, value in tokens.items()))
    assert not packed.complete, (
        f"{dimension}={spelling!r} completed an identity through the packed string")


def test_the_structured_path_still_carries_a_real_value():
    """The repair must not swallow values that ARE established."""
    declared = dict(surface="codex-cli", family="gpt-6", client="0.153.3",
                    model_observed="a model with spaces", effort="xhigh",
                    isolation="workspace-write", network="denied",
                    authentication_class="subscription", identity_method="turn_context")
    identity = q.identity_from_observation({"identity": declared})
    assert identity.complete
    assert identity.model_observed == "a model with spaces"
    assert identity.effort == "xhigh"


def test_a_structured_unknown_effort_cannot_reach_a_grade(tmp_path):
    """The consumer-visible consequence: no affirmative qualification."""
    declared = dict(surface="codex-cli", family="gpt-6", client="0.153.3",
                    model_observed="gpt-6-nova", effort="unknown",
                    isolation="workspace-write", network="denied",
                    authentication_class="subscription", identity_method="turn_context")
    log = tmp_path / "observations.jsonl"
    log.write_text("".join(
        json.dumps({"recorded_at": "2026-09-05", "configuration": "", "identity": declared,
                    "task_class": "implementation", "outcome": "validated",
                    "detail": f"row {n}", "evidence": "fixture", "provenance": "fixture"}) + "\n"
        for n in (1, 2)))
    graded = q.qualifications_from_observations(log)
    assert not graded, "a configuration whose effort is unknown reached a per-configuration grade"


def test_pool_id_is_normalised_through_the_same_boundary():
    """`surface` and `pool_id` are the two keys `identity_from_configuration`
    reads for itself. `surface` was found carrying its own copy of the rule by
    an independent reader; `pool_id` sits on the same line and is pinned here so
    the next reader does not have to find it too."""
    base = ("surface=codex-cli family=gpt-6 agent=0.153.3 model_observed=a-model "
            "effort_observed=high isolation=workspace-write network=denied "
            "auth=subscription identity_method=turn_context")
    for spelling in ("unknown", "UNKNOWN", "un_known", "Unknown", ""):
        identity = q.identity_from_configuration(f"{base} pool_id={spelling}")
        assert identity.pool_id == q.UNKNOWN, (
            f"pool_id={spelling!r} was carried as an established pool")
    assert q.identity_from_configuration(f"{base} pool_id=real-pool").pool_id == "real-pool"

    # A SPACED SPELLING IS NOT A NORMALISATION CASE HERE. The packed string is
    # space-separated, so `pool_id=UN KNOWN` truncates at the space and leaves a
    # bare token — which the parser already refuses as an ambiguity, marking the
    # whole identity incomplete. That is the documented tokenisation bound, and
    # the safe answer; a value with a space travels in the structured mapping.
    spaced = q.identity_from_configuration(f"{base} pool_id=UN KNOWN")
    assert spaced.ambiguous_tokens and not spaced.complete


@pytest.mark.parametrize("absent", [None, "", False, True, "unknown", "UNKNOWN",
                                    "un_known", "UN KNOWN", "   "])
@pytest.mark.parametrize("dimension", ["effort", "model_observed", "surface", "family",
                                       "client", "isolation", "network",
                                       "authentication_class"])
def test_explicit_absence_never_inherits_a_packed_value(dimension, absent):
    """O7. A key the writer bothered to include is a statement about that
    dimension. If it says nothing, the dimension is UNKNOWN — never whatever an
    earlier source happened to say.

    A row carrying `identity: {"effort": null}` — the natural JSON for *the
    surface did not report it* — had that key DROPPED before the overlay, so the
    packed string's `effort=high` survived, the identity came out COMPLETE, and
    two such rows graded `confirmed` for a configuration nothing had
    established. The string `"unknown"` refused correctly on the same path,
    which is what made it look covered.
    """
    packed = ("surface=codex-cli family=gpt-6 agent=0.153.3 model_observed=a-model "
              "model=a-model effort_observed=high isolation=workspace-write "
              "network=denied auth=subscription identity_method=turn_context")
    identity = q.identity_from_observation(
        {"configuration": packed, "identity": {dimension: absent}})
    assert not identity.complete, (
        f"{dimension}={absent!r} inherited a packed value and completed an identity")
    assert any(dimension in reason for reason in identity.incompleteness()), (
        identity.incompleteness())


def test_a_real_structured_value_still_overrides_the_packed_one():
    """The other direction: the overlay exists so a row can say what the packed
    string cannot hold."""
    packed = ("surface=codex-cli family=gpt-6 agent=0.153.3 model_observed=a-model "
              "model=a-model effort_observed=high isolation=workspace-write "
              "network=denied auth=subscription identity_method=turn_context")
    identity = q.identity_from_observation(
        {"configuration": packed, "identity": {"model_observed": "a model with spaces"}})
    assert identity.complete
    assert identity.model_observed == "a model with spaces"
    assert identity.effort == "high"


def test_the_word_unknown_is_unestablished_in_the_identity_itself(tmp_path):
    """The persisted path already read the WORD "unknown" as unestablished,
    through `normalised_identity_value`. The identity's own completeness check
    compared against the sentinel instead, so the same dimension was incomplete
    on one path and complete on the other — this pack's recurrence class inside
    the boundary built to end it. Found as a non-blocking observation by an
    independent certification and folded in deliberately, because the direction
    of the error is over-claiming qualification.
    """
    def identity(effort):
        return q.ConfigurationIdentity(
            surface="s", family="f", client="c", model_observed="m", effort=effort,
            isolation="i", network="none", authentication_class="subscription",
            identity_method="turn_record")

    for spelling in ("unknown", "UNKNOWN", " Unknown ", ""):
        assert not identity(spelling).complete, f"{spelling!r} counted as established"
        assert any("effort" in reason for reason in identity(spelling).incompleteness())
    assert identity("xhigh").complete


# --- a record ends at a line feed, and at nothing else ------------------------
#
# `str.splitlines()` splits on U+2028 LINE SEPARATOR and U+2029 PARAGRAPH
# SEPARATOR, and JSON Lines does not: a record ends at a line feed, and a
# separator inside a JSON string is content the string is allowed to carry.
# Every test in this section goes through the public derivation, because the
# defect was in what a reader did with the file, not in what a splitter
# returned.


#: Built with `chr()` so the code point cannot be silently stripped from this
#: file the way a pasted literal can be: the fixture must carry the real thing.
LINE_SEPARATOR = chr(0x2028)
PARAGRAPH_SEPARATOR = chr(0x2029)


def _raw_log(tmp_path, text, name="observations.jsonl"):
    """A log written as exact text, so a test states where its lines are."""
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


@pytest.mark.parametrize("separator", [LINE_SEPARATOR, PARAGRAPH_SEPARATOR],
                         ids=["line-separator-U+2028", "paragraph-separator-U+2029"])
@pytest.mark.parametrize("escaped", [False, True], ids=["literal", "escaped"])
def test_a_unicode_separator_inside_a_string_is_not_a_record_delimiter(
        tmp_path, separator, escaped):
    """The reproduced defect. Two valid observations on two physical LF lines,
    each carrying a separator inside `detail`, were refused as *unterminated*
    JSON on line 1 — because the reader split each physical line at the
    separator. A separator inside a JSON string is content, and both spellings
    of it — the literal code point and the `\\u2028` escape — are one record
    that grades exactly as it always did.
    """
    rows = [_row(COMPLETE, "T", "validated",
                 detail=f"synthetic before{separator}after")] * 2
    path = _raw_log(tmp_path, "\n".join(
        json.dumps(row, ensure_ascii=escaped) for row in rows) + "\n")

    # The file IS valid JSON Lines: each physical LF line parses on its own.
    physical = [line for line in path.read_text(encoding="utf-8").split("\n") if line.strip()]
    assert len(physical) == 2
    assert all(json.loads(line)["detail"] == f"synthetic before{separator}after"
               for line in physical)

    graded = q.qualifications_from_observations(path)
    grade = graded[COMPLETE.key("T")]
    assert grade.grade == "confirmed"
    assert grade.observations == 2 and grade.validated == 2, (
        "a physical record was lost or merged on its way to the grade"
    )


def test_each_physical_lf_line_is_one_record(tmp_path):
    """Three observations on three physical LF lines are three records, counted
    as three, and none of them reaches a task class it does not name — the
    boundary rule neither merges lines nor drops the ones whose content carries
    a separator."""
    rows = [
        _row(COMPLETE, "T", "validated", detail=f"first{LINE_SEPARATOR}record"),
        _row(COMPLETE, "T", "validated", detail="second record"),
        _row(COMPLETE, "T", "validated", detail=f"third{PARAGRAPH_SEPARATOR}record"),
    ]
    graded = q.qualifications_from_observations(_raw_log(tmp_path, "\n".join(
        json.dumps(row, ensure_ascii=False) for row in rows) + "\n"))
    grade = graded[COMPLETE.key("T")]
    assert grade.grade == "confirmed"
    assert grade.observations == 3 and grade.validated == 3
    assert q.grade_for(COMPLETE, "ANOTHER-T", graded, {})[0].grade == "unprobed"


def test_crlf_and_blank_lines_are_still_accepted(tmp_path):
    """The tolerance the reader already had, kept: a CRLF spelling ends the
    record as well as a bare LF does, and a line with no content is not a
    record — separators in the content notwithstanding."""
    row = json.dumps(
        _row(COMPLETE, "T", "validated", detail=f"synthetic{LINE_SEPARATOR}detail"),
        ensure_ascii=False)

    crlf = _raw_log(tmp_path, "\r\n\r\n" + "\r\n".join([row, row]) + "\r\n", "crlf.jsonl")
    assert q.qualifications_from_observations(crlf)[COMPLETE.key("T")].grade == "confirmed"

    blank = _raw_log(tmp_path, "\n\n\n".join([row, row]) + "\n\n", "blank.jsonl")
    graded = q.qualifications_from_observations(blank)
    assert graded[COMPLETE.key("T")].grade == "confirmed"
    assert graded[COMPLETE.key("T")].observations == 2, (
        "a blank line was counted as a record, or a real one was swallowed by it"
    )


def test_malformed_json_is_refused_at_its_actual_physical_line(tmp_path):
    """The refusal keeps naming the physical line — and it is only the RIGHT
    number once a separator inside a string stops splitting the line above it.
    Line 1 is a valid record carrying a literal separator; line 2 is blank;
    line 3 is an unterminated object. The refusal names line 3, and no line is
    repaired, skipped or renumbered to get there."""
    good = json.dumps(
        _row(COMPLETE, "T", "validated", detail=f"synthetic{LINE_SEPARATOR}detail"),
        ensure_ascii=False)
    broken = json.dumps(_row(COMPLETE, "T", "validated"), ensure_ascii=False)[:-1]
    path = _raw_log(tmp_path, f"{good}\n\n{broken}\n")

    with pytest.raises(QualificationError) as caught:
        q.qualifications_from_observations(path)
    assert "line 3 is not readable as an observation" in str(caught.value), (
        "the refusal must name the physical line, and only the physical line"
    )


def test_a_contradiction_carrying_a_separator_does_not_vanish(tmp_path):
    """The control on the repair itself. A reader that "fixed" the boundary by
    dropping every line whose content carries a separator would make this
    contradiction disappear and grade the configuration `confirmed` on the two
    validations that remained. Adverse evidence is not averaged away, and it is
    not dropped either."""
    rows = [
        _row(COMPLETE, "T", "validated", detail=f"first{LINE_SEPARATOR}record"),
        _row(COMPLETE, "T", "validated", detail=f"second{PARAGRAPH_SEPARATOR}record"),
        _row(COMPLETE, "T", "contradicted", detail=f"adverse{LINE_SEPARATOR}record"),
    ]
    grade = q.qualifications_from_observations(_raw_log(tmp_path, "\n".join(
        json.dumps(row, ensure_ascii=False) for row in rows) + "\n"))[COMPLETE.key("T")]
    assert grade.grade == "contradicted"
    assert grade.contradicted == 1 and grade.validated == 2, (
        "the adverse record did not reach the grade with the favourable ones"
    )


def test_bare_cr_record_separators_load_as_records(tmp_path):
    """THE LOADING CONVENTION, PINNED. `Path.read_text` translates CR and CRLF
    to LF before any line rule runs, so a file whose records are separated by
    a bare CR is read exactly as an LF file is — and always was. An earlier
    revision of `_physical_lines`' doc claimed such a file was refused with
    the record; an independent read of a real CR-separated file on disk
    disagreed, and the doc now states the loading convention instead of a
    byte-delimiter rule no code here performs. This pins the behaviour, so the
    next reader does not have to re-derive it."""
    rows = [_row(COMPLETE, "T", "validated", detail=f"synthetic{LINE_SEPARATOR}detail")] * 2
    path = _raw_log(tmp_path, "\r".join(json.dumps(row) for row in rows) + "\r",
                    "bare-cr.jsonl")
    raw = path.read_bytes()
    assert b"\r" in raw and b"\n" not in raw, "the fixture must actually be CR-separated"
    graded = q.qualifications_from_observations(path)
    assert graded[COMPLETE.key("T")].grade == "confirmed"
    assert graded[COMPLETE.key("T")].observations == 2, (
        "a CR-separated record was lost on its way through the loader"
    )


# --- the priors path reads the same records, or refuses them the same way -------
#
# `priors_from_observations` IS `backend_contract.grades_from_observations`, so
# a defect in that owner reader is a defect in the priors API. Two were open at
# once: its `str.splitlines()` cut a physical line at a literal U+2028/U+2029
# inside a JSON string, so the very log the section above grades `confirmed`
# killed the priors path with a raw `JSONDecodeError`; and a parsed non-object
# record reached `row.get(...)` and died with `AttributeError` words. Both are
# the OWNER reader's to refuse, and the priors API propagates its owner's error
# unchanged — never a translation, never a wrapper.


@pytest.mark.parametrize("separator", [LINE_SEPARATOR, PARAGRAPH_SEPARATOR],
                         ids=["line-separator-U+2028", "paragraph-separator-U+2029"])
@pytest.mark.parametrize("escaped", [False, True], ids=["literal", "escaped"])
def test_family_priors_read_the_records_the_qualification_reader_read(
        tmp_path, separator, escaped):
    """Literal and escaped spellings of a separator inside a string agree on
    the priors path too: the same log, the same records, the same grade —
    not a `JSONDecodeError` on content a JSON string is allowed to carry."""
    rows = [_row(COMPLETE, "T", "validated",
                 detail=f"synthetic before{separator}after")] * 2
    path = _raw_log(tmp_path, "\n".join(
        json.dumps(row, ensure_ascii=escaped) for row in rows) + "\n")
    priors = q.priors_from_observations(path)
    assert priors == backend_contract.grades_from_observations(path)
    prior = priors[(COMPLETE.family, "T")]
    assert prior.grade == "confirmed"
    assert prior.validated == 2 and prior.observations == 2


def test_a_contradiction_carrying_a_separator_survives_the_priors_path(tmp_path):
    """The adverse-evidence control, on the family-keyed derivation as well:
    a repair that lost the record would grade this family `confirmed` on the
    two validations that remained."""
    rows = [
        _row(COMPLETE, "T", "validated", detail=f"first{LINE_SEPARATOR}record"),
        _row(COMPLETE, "T", "validated", detail=f"second{PARAGRAPH_SEPARATOR}record"),
        _row(COMPLETE, "T", "contradicted", detail=f"adverse{LINE_SEPARATOR}record"),
    ]
    prior = q.priors_from_observations(_raw_log(tmp_path, "\n".join(
        json.dumps(row, ensure_ascii=False) for row in rows) + "\n"))[(COMPLETE.family, "T")]
    assert prior.grade == "contradicted"
    assert prior.contradicted == 1 and prior.validated == 2


def test_malformed_json_through_the_priors_path_names_the_physical_line(tmp_path):
    """The owner's refusal arrives as the owner's own error, naming the
    physical line — not as the raw `JSONDecodeError` this path used to die
    with while the per-configuration reader refused the same line in a
    sentence."""
    good = json.dumps(
        _row(COMPLETE, "T", "validated", detail=f"synthetic{LINE_SEPARATOR}detail"),
        ensure_ascii=False)
    broken = json.dumps(_row(COMPLETE, "T", "validated"), ensure_ascii=False)[:-1]
    path = _raw_log(tmp_path, f"{good}\n\n{broken}\n")
    with pytest.raises(backend_contract.BackendContractError) as caught:
        q.priors_from_observations(path)
    assert "line 3 is not readable as an observation" in str(caught.value)


#: The payload, and the bounded type name the refusal may state instead of it.
NONOBJECT_RECORDS = [
    ("[]", "list"),
    ("null", "NoneType"),
    ("4", "int"),
    ('"a string"', "str"),
    ("true", "bool"),
]


@pytest.mark.parametrize("blank", [False, True],
                         ids=["at-line-2", "at-line-3-after-a-blank"])
@pytest.mark.parametrize("payload, kind", NONOBJECT_RECORDS,
                         ids=["array", "null", "number", "string", "boolean"])
def test_a_nonobject_record_is_refused_at_the_owning_reader(
        tmp_path, payload, kind, blank):
    """`[]`, `null` and `4` each parsed cleanly and reached
    `identity_from_observation`, which died on `row.get(...)` with the
    interpreter's own words. The owning reader refuses them itself: a
    `QualificationError` naming the physical line and the bounded type, with
    nothing of the payload in it — no coercion toward the nearest mapping, no
    skip so the remaining rows grade without it, no downgrade to prior
    evidence the record never supported."""
    good = json.dumps(
        _row(COMPLETE, "T", "validated", detail=f"synthetic{LINE_SEPARATOR}detail"),
        ensure_ascii=False)
    path = _raw_log(tmp_path, good + "\n" + ("\n" if blank else "") + payload + "\n")
    with pytest.raises(QualificationError) as caught:
        q.qualifications_from_observations(path)
    assert str(caught.value) == (
        f"{path} line {3 if blank else 2} is a {kind}, not an object"), (
        "the refusal names the physical line and the bounded type, and nothing else"
    )


@pytest.mark.parametrize("payload, kind", NONOBJECT_RECORDS,
                         ids=["array", "null", "number", "string", "boolean"])
def test_the_priors_path_propagates_its_owner_readers_refusal(
        tmp_path, payload, kind):
    """The priors API does not translate its owner's error. A non-object
    record surfaces as the backend owner's `BackendContractError` — the same
    sentence that reader raises — and not as `AttributeError` words, a raw
    `JSONDecodeError`, or a `QualificationError` wrapper bolted on here: a
    broad catch-and-rethrow would be a second owner of one refusal."""
    path = _raw_log(tmp_path, json.dumps(_row(COMPLETE, "T", "validated"))
                    + "\n\n" + payload + "\n")
    with pytest.raises(backend_contract.BackendContractError) as caught:
        q.priors_from_observations(path)
    assert str(caught.value) == f"{path} line 3 is a {kind}, not an object"


def test_an_incomplete_object_is_still_a_valid_prior_input(tmp_path):
    """An object is a valid record even when the identity it carries is not:
    the per-configuration derivation refuses to grade it (the oracles above)
    and the family prior still counts it. The non-object refusal must not
    blur that line — records that ARE objects stay evidence, complete or
    not."""
    row = _row(COMPLETE, "T", "validated")
    row["configuration"] = f"family={COMPLETE.family}"
    path = _raw_log(tmp_path, json.dumps(row) + "\n" + json.dumps(dict(row)) + "\n")
    assert q.qualifications_from_observations(path) == {}
    prior = q.priors_from_observations(path)[(COMPLETE.family, "T")]
    assert prior.grade == "confirmed"
    assert prior.validated == 2


def test_an_empty_or_blank_log_is_still_valid(tmp_path):
    """Nothing in the log is not a refusal of the log."""
    assert q.qualifications_from_observations(_raw_log(tmp_path, "", "empty.jsonl")) == {}
    assert q.priors_from_observations(_raw_log(tmp_path, "\n\n\n", "blank.jsonl")) == {}


def test_the_cli_reads_a_log_whose_strings_carry_separators(tmp_path, capsys):
    """The qualification CLI asks for the family priors beside the grades, so
    a separator inside a string used to exit 2 with `Unterminated string`
    through that path even while the per-configuration derivation succeeded.
    Both readings now come from the same records."""
    rows = [_row(COMPLETE, "T", "validated", detail=f"synthetic{LINE_SEPARATOR}detail")] * 2
    path = _raw_log(tmp_path, "\n".join(
        json.dumps(row, ensure_ascii=False) for row in rows) + "\n")
    status = q._cli([str(path)])
    captured = capsys.readouterr()
    assert status == 0, captured.err
    assert "2 observation(s), 2 with a COMPLETE configuration identity" in captured.out
    assert "confirmed" in captured.out
    assert "FAMILY PRIOR" in captured.out


def test_the_cli_exits_two_on_a_nonobject_log_without_a_traceback(tmp_path, capsys):
    """A coordinator running the tool reads one sentence naming the line and
    the type — not `'list' object has no attribute 'get'`, and not a
    traceback."""
    path = _raw_log(tmp_path, json.dumps(_row(COMPLETE, "T", "validated"))
                    + "\n[1, 2, 3]\n")
    status = q._cli([str(path)])
    captured = capsys.readouterr()
    assert status == 2
    assert "line 2 is a list, not an object" in captured.err
    assert "has no attribute" not in captured.err
    assert "Traceback" not in captured.err
    assert captured.err.count("\n") == 1, "the refusal is one sentence, not a traceback"



# =============================================================================
# per-row quarantine of observation rows (D36)
#
# A row a reader cannot use is set aside with a finding naming its physical
# line, and the valid rows beside it still grade. One partition decides which
# rows those are, `backend_contract.observation_row_conditions`, and every new
# reader is the legacy reader of its view over the log with exactly those lines
# removed. The legacy readers keep every answer and every refusal they had.
#
# This is not the whole of D36: the checker and the validated append offered
# to writers are deferred, so `test_observation_check_and_append_reject_invalid_
# before_write` is frozen by name and not written here.
#
# The names below are reached inside each test, never imported at the top, so
# a missing name fails the test that needs it and not every test in this file.
# =============================================================================

QUARANTINE_COMPLETE = (
    "surface=a-surface family=a-family agent=a-client model=a-model model_observed=a-model "
    "identity_method=execution_surface_turn_record auth=subscription effort_observed=high "
    "isolation=read-only network=none build=1.2.3"
)
QUARANTINE_INCOMPLETE = "family=a-family"

#: The fixed reason each condition's finding carries, written out here and not
#: read from the implementation: a test that takes its expectation from the
#: code under test is not evidence.
QUARANTINE_REASONS = {
    "P1": "configuration is not text",
    "P2": "identity names a field nothing reads",
    "P3": "task_class is a list or an object",
    "P4": "pool_id is a non-empty list or object",
    "P5": "pool_id is not text beside a text pool_id of the same family and task class",
    "P6": "qualification_basis is not field, synthetic or null",
    "P7": "outcome is not validated, contradicted or environmental_failure",
}

#: The six fields a qualification observation can carry. A row with none of
#: them is an activity record, and activity shows it as it always did.
QUALIFICATION_FIELDS = ("configuration", "identity", "task_class", "pool_id",
                        "qualification_basis", "outcome")

_DROP = object()


def _qrow(complete=True, **changes):
    """The base row with one field replaced or deleted."""
    row = {"configuration": QUARANTINE_COMPLETE if complete else QUARANTINE_INCOMPLETE,
           "task_class": "T", "outcome": "validated"}
    for name, value in changes.items():
        if value is _DROP:
            row.pop(name, None)
        else:
            row[name] = value
    return row


ACCEPT, AE, QE, TE, BCE = ("ACCEPT", "AttributeError", "QualificationError", "TypeError",
                           "BackendContractError")

#: Every fixture of the per-reader table: rows, the configuration view's 2.6.0
#: outcome, the family view's 2.6.0 outcome, and the partition's verdict as
#: `{physical line: condition}`. A row both views accept is never quarantined.
PARTITION_TABLE = {
    "C0": ([_qrow()], ACCEPT, ACCEPT, {}),
    "C1": ([_qrow(configuration=5)], AE, AE, {1: "P1"}),
    "C2": ([_qrow(configuration=None)], AE, AE, {1: "P1"}),
    "C3": ([_qrow(configuration=["x"])], AE, AE, {1: "P1"}),
    "C4": ([_qrow(configuration={})], AE, AE, {1: "P1"}),
    "C5": ([_qrow(identity={"bogus": "x"})], QE, ACCEPT, {1: "P2"}),
    "C5i": ([_qrow(False, identity={"bogus": "x"})], QE, ACCEPT, {1: "P2"}),
    "C6": ([_qrow(identity="x")], ACCEPT, ACCEPT, {}),
    "C7": ([_qrow(identity={"effort": ["x"]})], ACCEPT, ACCEPT, {}),
    "C8": ([_qrow(task_class=["x"])], TE, TE, {1: "P3"}),
    "C8i": ([_qrow(False, task_class=["x"])], ACCEPT, TE, {1: "P3"}),
    "C9": ([_qrow(task_class=5)], ACCEPT, ACCEPT, {}),
    "C10": ([_qrow(task_class=None)], ACCEPT, ACCEPT, {}),
    "C11": ([_qrow(task_class={"a": 1})], TE, TE, {1: "P3"}),
    "C12": ([_qrow(task_class=True)], ACCEPT, ACCEPT, {}),
    "C13": ([_qrow(pool_id=5)], ACCEPT, ACCEPT, {}),
    "C14": ([_qrow(pool_id=["x"])], ACCEPT, TE, {1: "P4"}),
    "C15": ([_qrow(pool_id={"a": 1})], ACCEPT, TE, {1: "P4"}),
    "C16": ([_qrow(pool_id=5), _qrow(pool_id="p")], ACCEPT, TE, {1: "P5"}),
    "C17": ([_qrow(qualification_basis="other")], QE, BCE, {1: "P6"}),
    "C17i": ([_qrow(False, qualification_basis="other")], ACCEPT, BCE, {1: "P6"}),
    "C18": ([_qrow(qualification_basis=["x"])], QE, BCE, {1: "P6"}),
    "C19": ([_qrow(outcome="VALIDATED")], QE, BCE, {1: "P7"}),
    "C19i": ([_qrow(False, outcome="VALIDATED")], ACCEPT, BCE, {1: "P7"}),
    "C20": ([_qrow(outcome=_DROP)], QE, BCE, {1: "P7"}),
    "C21": ([_qrow(outcome=["x"])], QE, BCE, {1: "P7"}),
    "C22": ([_qrow(task_class="")], ACCEPT, ACCEPT, {}),
    "C23": ([_qrow(configuration=_DROP)], ACCEPT, ACCEPT, {}),
    "C24": ([_qrow(configuration=True)], AE, AE, {1: "P1"}),
    "C25": ([{"recorded_at": "2026-05-01", "subject": "a real row"}], ACCEPT, BCE, {1: "P7"}),
    "E1": ([_qrow(pool_id=[])], ACCEPT, ACCEPT, {}),
    "E2": ([_qrow(pool_id={})], ACCEPT, ACCEPT, {}),
    "E3": ([_qrow(pool_id=5), _qrow()], ACCEPT, TE, {1: "P5"}),
    "E4": ([_qrow(pool_id=5), _qrow(pool_id=True)], ACCEPT, ACCEPT, {}),
    "E5": ([_qrow(pool_id=5.5), _qrow(pool_id="p")], ACCEPT, TE, {1: "P5"}),
    "E6": ([_qrow(task_class=[])], ACCEPT, TE, {1: "P3"}),
    "E7": ([_qrow(False, task_class={})], ACCEPT, TE, {1: "P3"}),
    "E8": ([_qrow(pool_id=0)], ACCEPT, ACCEPT, {}),
    "E9": ([_qrow(pool_id=5), _qrow(pool_id="p", task_class="U")], ACCEPT, ACCEPT, {}),
    "E10": ([_qrow(pool_id=5, identity={"bogus": "x"}), _qrow(pool_id="p")], QE, TE,
            {1: "P2"}),
    "E11": ([_qrow(pool_id=5, outcome=_DROP), _qrow(pool_id="p")], QE, BCE, {1: "P7"}),
    "E12": ([_qrow(pool_id=5, configuration=_DROP, task_class=_DROP), {"recorded_at": "x"}],
            ACCEPT, BCE, {2: "P7"}),
    "E13": ([_qrow(), _qrow(configuration=5), _qrow(identity={"bogus": "x"}),
             _qrow(pool_id=["x"])], AE, AE, {2: "P1", 3: "P2", 4: "P4"}),
    "E14": ([_qrow(outcome=True)], QE, BCE, {1: "P7"}),
    "E15": ([_qrow(qualification_basis=["field"])], QE, BCE, {1: "P6"}),
    "E16": ([_qrow(task_class=1, pool_id=5), _qrow(task_class=True, pool_id="p")], ACCEPT, TE,
            {1: "P5"}),
    "R1": ([_qrow(task_class=_DROP, pool_id=5), _qrow(task_class="unknown", pool_id="p")],
           ACCEPT, ACCEPT, {}),
    "R2": ([_qrow(task_class=_DROP, pool_id=5), _qrow(task_class="UNKNOWN", pool_id="p")],
           ACCEPT, TE, {1: "P5"}),
    "R3": ([_qrow(pool_id=5), _qrow(pool_id="UNKNOWN")], ACCEPT, TE, {1: "P5"}),
    "R4": ([_qrow(pool_id=5), _qrow(pool_id="unknown")], ACCEPT, TE, {1: "P5"}),
    "R5": ([_qrow(task_class=_DROP, pool_id=5), _qrow(task_class="U")], ACCEPT, ACCEPT, {}),
    "R6": ([_qrow(configuration=_DROP, pool_id=5),
            _qrow(configuration="family=unknown", pool_id="p")], ACCEPT, TE, {1: "P5"}),
    "R7": ([_qrow(task_class=_DROP, pool_id=5), _qrow(task_class="Unknown", pool_id="p")],
           ACCEPT, ACCEPT, {}),
    "R8": ([_qrow(task_class=_DROP, pool_id=5), _qrow(task_class=_DROP)], ACCEPT, TE,
           {1: "P5"}),
    "R9": ([_qrow(task_class="UNKNOWN")], ACCEPT, ACCEPT, {}),
    "R10": ([_qrow(task_class="unknown")], ACCEPT, ACCEPT, {}),
    "R11": ([_qrow(pool_id="UNKNOWN")], ACCEPT, ACCEPT, {}),
}

#: The rows both legacy readers accept (G-S6), which no new reader may set aside.
BOTH_ACCEPT = ("C6", "C7", "C9", "C10", "C12", "C13", "C22", "C23", "E1", "E2", "E4", "E8",
               "E9", "R1", "R5", "R7", "R9", "R10", "R11")


def _new_name(module, name):
    """A name this release adds, reached inside the test that needs it, so its
    absence fails that test and not the import of this whole file."""
    found = getattr(module, name, None)
    assert found is not None, f"{module.__name__}.{name} does not exist"
    return found


def _signature_of(function):
    """Each parameter as (name, kind, default, annotation source text), and the
    return annotation's source text. The modules postpone annotations, so an
    annotation IS its source text, quotes included where the source has them."""
    import inspect

    signature = inspect.signature(function)
    return ([(p.name, p.kind.name,
              "MISSING" if p.default is inspect.Parameter.empty else repr(p.default),
              p.annotation) for p in signature.parameters.values()],
            signature.return_annotation)


def _rows_log(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    return path


def _findings_for(conditions):
    return tuple(f"line {number}: {condition} {QUARANTINE_REASONS[condition]}"
                 for number, condition in sorted(conditions.items()))


def _admitted_log(path, rows, conditions):
    """The same log with the quarantined physical lines deleted (`L−Q`)."""
    return _rows_log(path, [row for number, row in enumerate(rows, start=1)
                            if number not in conditions])


def _raised(call):
    try:
        call()
    except Exception as exc:  # the legacy refusal, whatever its type, is the expectation
        return exc
    raise AssertionError("the legacy reader accepted what this case needs it to refuse")


def _same_refusal(new_call, legacy_call):
    """The new reader refuses exactly as the legacy reader of its view does:
    the same type and the same message."""
    expected = _raised(legacy_call)
    with pytest.raises(type(expected)) as caught:
        new_call()
    assert type(caught.value) is type(expected)
    assert str(caught.value) == str(expected)


def _quarantine_readers():
    return {
        "read": _new_name(q, "read_observations_with_quarantine"),
        "qualifications": _new_name(q, "qualifications_with_quarantine"),
        "priors": _new_name(q, "priors_with_quarantine"),
        "grades": _new_name(backend_contract, "grades_with_quarantine"),
    }


def _assert_readers_equal_legacy_over(log, admitted, findings, *, invalidations=()):
    """SB §5, the definition of every new reader: the legacy answer of its view
    over `L−Q`, and one finding per quarantined row in line order."""
    readers = _quarantine_readers()
    assert readers["read"](log) == (q._read_rows(admitted), findings)
    assert readers["qualifications"](log, invalidations=invalidations) == (
        q.qualifications_from_observations(admitted, invalidations=invalidations), findings)
    assert readers["priors"](log) == (backend_contract.grades_from_observations(admitted),
                                      findings)
    assert readers["grades"](log) == (backend_contract.grades_from_observations(admitted),
                                      findings)
    for answer in (readers["read"](log), readers["priors"](log)):
        assert type(answer[1]) is tuple
        assert all(type(finding) is str and len(finding) <= 200 for finding in answer[1])


QUARANTINE_IDENTITY = {
    "surface": "a-surface", "family": "a-family", "client": "a-client",
    "model_observed": "a-model", "effort": "high", "isolation": "read-only", "network": "none",
    "authentication_class": "subscription", "identity_method": "execution_surface_turn_record",
    "build": "1.2.3", "model_requested": "a-model",
}


def test_bad_observation_row_quarantines_once_and_good_row_grades(tmp_path):
    """One valid row, one row whose configuration is not text, one more valid
    row. The bad row carries a structured identity naming EXACTLY the valid
    rows' configuration, so a reader that graded it would move `validated` from
    2 to 3 — the count is exact, not a lower bound."""
    valid = _qrow()
    bad = _qrow(configuration=5, identity=dict(QUARANTINE_IDENTITY))
    log = _rows_log(tmp_path / "observations.jsonl", [valid, bad, valid])
    valid_only = _rows_log(tmp_path / "valid-only.jsonl", [valid, valid])

    # The legacy readers keep their 2.6.0 refusal of the mixed log, in both views.
    for legacy in (q.qualifications_from_observations, q.priors_from_observations,
                   backend_contract.grades_from_observations):
        with pytest.raises(AttributeError):
            legacy(log)

    # How a postponed annotation reads, shown on a legacy reader first.
    assert _signature_of(q.qualifications_from_observations)[0] == [
        ("source", "POSITIONAL_OR_KEYWORD", "MISSING", "str | Path"),
        ("invalidations", "KEYWORD_ONLY", "()", "'tuple[Invalidation, ...]'")]

    readers = _quarantine_readers()
    # The frozen signatures and exports of the three additive names (SB §3).
    assert _signature_of(readers["read"]) == (
        [("source", "POSITIONAL_OR_KEYWORD", "MISSING", "str | Path")],
        "'tuple[list[dict], tuple[str, ...]]'")
    assert _signature_of(readers["qualifications"]) == (
        [("source", "POSITIONAL_OR_KEYWORD", "MISSING", "str | Path"),
         ("invalidations", "KEYWORD_ONLY", "()", "'tuple[Invalidation, ...]'")],
        "'tuple[dict, tuple[str, ...]]'")
    assert _signature_of(readers["priors"]) == (
        [("source", "POSITIONAL_OR_KEYWORD", "MISSING", "str | Path")],
        "'tuple[dict, tuple[str, ...]]'")
    for name in ("read_observations_with_quarantine", "qualifications_with_quarantine",
                 "priors_with_quarantine"):
        assert name in q.__all__, name

    graded, findings = readers["qualifications"](log)
    assert findings == ("line 2: P1 configuration is not text",)
    assert graded == q.qualifications_from_observations(valid_only)
    (grade,) = graded.values()
    assert (grade.validated, grade.observations, grade.grade) == (2, 2, "confirmed")

    # The bad row reaches no figure any new reader returns.
    assert readers["priors"](log) == (backend_contract.grades_from_observations(valid_only),
                                      findings)
    assert readers["grades"](log) == readers["priors"](log)
    assert readers["read"](log) == ([valid, valid], findings)


def test_document_level_refusals_are_unchanged_by_the_row_quarantine_readers(tmp_path):
    """What cannot be parsed at all still refuses the whole document, in exactly
    the words the legacy reader of each view uses — never a skipped line."""
    readers = _quarantine_readers()
    valid = json.dumps(_qrow())
    defects = {
        "unparseable": valid + "\n{ not json\n" + valid + "\n",
        "non-object": valid + "\n[1, 2]\n" + valid + "\n",
        "null": valid + "\nnull\n",
    }
    for name, text in defects.items():
        log = tmp_path / f"{name}.jsonl"
        log.write_text(text, encoding="utf-8")
        _same_refusal(lambda: readers["read"](log), lambda: q._read_rows(log))
        _same_refusal(lambda: readers["qualifications"](log),
                      lambda: q.qualifications_from_observations(log))
        _same_refusal(lambda: readers["priors"](log), lambda: q.priors_from_observations(log))

    missing = tmp_path / "absent.jsonl"
    _same_refusal(lambda: readers["read"](missing), lambda: q._read_rows(missing))
    _same_refusal(lambda: readers["qualifications"](missing),
                  lambda: q.qualifications_from_observations(missing))
    _same_refusal(lambda: readers["priors"](missing), lambda: q.priors_from_observations(missing))

    # An invalidation nobody can act on is refused before the log is read, so
    # the refusal is the same whether the log is clean, broken or absent.
    unusable = (Invalidation(surface="a-surface", family="a-family", client="a-client",
                             model_observed="a-model", before_build="2.0.0", reason=""),)
    clean = _rows_log(tmp_path / "clean.jsonl", [_qrow()])
    for log in (clean, missing, tmp_path / "unparseable.jsonl"):
        _same_refusal(lambda: readers["qualifications"](log, invalidations=unusable),
                      lambda: q.qualifications_from_observations(log, invalidations=unusable))

    # A partition row BEFORE the bad line. The configuration view reads every
    # line before any field and raises the line refusal; the family view reads
    # as it goes and raises the earlier row's error. Each new reader keeps its
    # own view's answer, so a consumer's text is 2.6.0's.
    mixed = tmp_path / "mixed.jsonl"
    mixed.write_text(json.dumps(_qrow(configuration=5)) + "\n{ not json\n", encoding="utf-8")
    with pytest.raises(QualificationError):
        q.qualifications_from_observations(mixed)
    with pytest.raises(AttributeError):
        q.priors_from_observations(mixed)
    _same_refusal(lambda: readers["qualifications"](mixed),
                  lambda: q.qualifications_from_observations(mixed))
    _same_refusal(lambda: readers["priors"](mixed), lambda: q.priors_from_observations(mixed))
    _same_refusal(lambda: readers["read"](mixed), lambda: q._read_rows(mixed))


def test_quarantine_readers_equal_legacy_on_clean_logs(tmp_path):
    """With nothing quarantined, every new reader IS the legacy reader: the
    rows the legacy readers skip or drop stay skipped or dropped, and nothing
    odd-looking that both views accept is set aside."""
    dropped_by = (Invalidation(surface="a-surface", family="a-family", client="a-client",
                               model_observed="a-model", before_build="2.0.0",
                               reason="the client changed what a dispatch means"),)
    cases = {name: PARTITION_TABLE[name][0]
             for name in ("C6", "C7", "C9", "C10", "C12", "C13", "C22", "C23")}
    cases["incomplete identity"] = [_qrow(False)]
    cases["invalidation-dropped"] = [_qrow(outcome="contradicted"), _qrow()]
    # Together, less the number pool: beside a row with no pool in the same
    # family and task class, a number pool is P5 and the log is no longer clean.
    cases["all of them together"] = [row for name, rows in list(cases.items())
                                     for row in rows if name != "C13"]
    logs = {name: _rows_log(tmp_path / f"clean-{index}.jsonl", rows)
            for index, (name, rows) in enumerate(cases.items())}
    # The legacy answers first: every one of these logs is one 2.6.0 reads.
    for name, log in logs.items():
        for invalidations in ((), dropped_by):
            q.qualifications_from_observations(log, invalidations=invalidations)
        backend_contract.grades_from_observations(log)

    for name, log in logs.items():
        for invalidations in ((), dropped_by):
            _assert_readers_equal_legacy_over(log, log, (), invalidations=invalidations)
    # The invalidation really dropped something, so the case is what it says.
    dropped = q.qualifications_from_observations(
        _rows_log(tmp_path / "dropped.jsonl", cases["invalidation-dropped"]),
        invalidations=dropped_by)
    assert [grade.observations for grade in dropped.values()] == [0]


def _routing_project(root, log_name="observations.jsonl"):
    root.mkdir(parents=True, exist_ok=True)
    (root / "PROJECT.yaml").write_text(
        "project:\n  name: example\n  repo_path: .\npublication:\n  intent: internal\n"
        f"routing:\n  observations: {log_name}\n", encoding="utf-8")
    return root


def test_one_partition_feeds_every_figure_a_consumer_shows(tmp_path):
    """The reverse of D36's condition: a quarantined row contributes to no
    figure anywhere. A P2 row (the configuration view refuses it, the family
    view would count it) and a P4 row (the family view refuses it, the
    configuration view would grade it) sit beside one valid row and two
    schema-free activity rows."""
    import activity
    import capability_open
    import projection
    from project_contract import ProjectContract

    rows = [
        dict(_qrow(), recorded_at="2026-05-01T00:00:00+00:00"),
        dict(_qrow(identity={"bogus": "x"}), recorded_at="2026-05-02T00:00:00+00:00"),
        dict(_qrow(pool_id=["x"]), recorded_at="2026-05-03T00:00:00+00:00"),
        {"recorded_at": "2026-05-04T00:00:00+00:00", "subject": "an activity record"},
        {"subject": "an activity record with no time"},
    ]
    root = _routing_project(tmp_path / "project")
    log = _rows_log(root / "observations.jsonl", rows)
    valid_only = _rows_log(tmp_path / "valid-only.jsonl", rows[:1])

    # ONE partition, and no second public name for it.
    assert not hasattr(q, "quarantined_row_conditions")
    conditions = _new_name(backend_contract, "observation_row_conditions")(
        list(enumerate(rows, start=1)))
    assert conditions == {2: "P2", 3: "P4", 4: "P7", 5: "P7"}

    readers = _quarantine_readers()
    family = backend_contract.grades_from_observations(valid_only)
    assert readers["priors"](log)[0] == family
    assert readers["grades"](log)[0] == family
    (prior,) = family.values()
    assert prior.validated == 1, "the P2 row was counted in the family view"
    graded = readers["qualifications"](log)[0]
    assert graded == q.qualifications_from_observations(valid_only)
    assert [grade.validated for grade in graded.values()] == [1], (
        "the P4 row was graded in the configuration view")

    # Projection's routing figures and capability open's notes: admitted rows only.
    view = projection.project(root)
    panel = next(p for p in view.panels
                 if p.title == "model routing and what its evidence supports")
    assert [c.value for c in panel.cells if c.label == "observations"] == ["1"]
    assert [line.text for line in panel.rows() if line.label == "complete identities"] == [
        "1 of 1"]
    component = capability_open._routing_component(ProjectContract.load(root / "PROJECT.yaml"),
                                                   False)
    assert component.notes[:2] == (
        "1 observation(s); 1 carry a complete configuration identity",
        "1 per-configuration qualification(s); 1 family prior(s), which are advisory and "
        "rank nothing",
    )

    # Activity names the same lines the partition names, less the rows that
    # carry none of the six qualification fields (an activity record, G-ACT).
    exempt = {number for number, row in enumerate(rows, start=1)
              if not any(name in row for name in QUALIFICATION_FIELDS)}
    named = {number: condition for number, condition in conditions.items()
             if number not in exempt}
    counted = [e for e in activity.pack_events(root)
               if e.kind == "unreadable" and e.subject == "observations.jsonl"
               and "quarantined" in e.detail]
    assert [e.detail for e in counted] == [
        f"{len(named)} row(s) quarantined; closure blocked: "
        + ", ".join(f"line {number} ({condition})" for number, condition in sorted(named.items()))
    ]


# --- the 2.6.0 answer differential (the baseline trees) -------------------------------
#
# Defined in this file rather than shared, because the shared fixture module is
# not this file's to edit. Both trees are `git archive` of the revision
# `PACK_MANIFEST.json` names as `baseline_revision`, read the way the release
# integrity test reads it; the candidate tree then takes this working tree's
# `tools/*.py`. Everything else — policy, templates, the manifest — is the same
# bytes on both sides, so a difference in an answer is a difference in the code.

PACK_ROOT = Path(__file__).resolve().parents[2]


def _baseline_revision() -> str:
    stated = str(json.loads((PACK_ROOT / "PACK_MANIFEST.json").read_text(encoding="utf-8"))
                 .get("baseline_revision") or "")
    found = re.match(r"[0-9a-f]{40}", stated)
    assert found, "PACK_MANIFEST.json baseline_revision does not begin with a full revision"
    return found.group(0)


def _quiet_env():
    # ONE HASH SEED FOR BOTH SIDES. The family view's 2.6.0 refusal of a mixed
    # pool set is `sorted()` over a set, and its message names the two types in
    # set-iteration order, which string hashing randomises per process. Without
    # a shared seed the same code gives two messages; with one, a difference
    # between the trees is a difference in the code.
    return dict(os.environ, PYTHONDONTWRITEBYTECODE="1", GIT_OPTIONAL_LOCKS="0",
                PYTHONHASHSEED="0")


@pytest.fixture(scope="module")
def baseline_trees(tmp_path_factory):
    archive = subprocess.run(
        ["git", "archive", "--format=tar", _baseline_revision()], cwd=str(PACK_ROOT),
        capture_output=True, check=True, timeout=600, env=_quiet_env()).stdout
    trees = {}
    for side in ("baseline", "candidate"):
        root = tmp_path_factory.mktemp(side)
        with tarfile.open(fileobj=io.BytesIO(archive)) as bundle:
            bundle.extractall(root, filter="data")
        trees[side] = root
    for source in sorted((PACK_ROOT / "tools").glob("*.py")):
        shutil.copyfile(source, trees["candidate"] / "tools" / source.name)
    return trees


def _on_both(trees, script, *args, cwd):
    """One script on each tree, as its own interpreter, with each tree's own
    root replaced by `<ROOT>` — the single normalisation."""
    answers = {}
    for side, root in trees.items():
        done = subprocess.run(
            [sys.executable, "-B", "-c", script, str(root / "tools"), *map(str, args)],
            cwd=str(cwd), capture_output=True, timeout=600, env=_quiet_env())
        answers[side] = _answer_text(done, root)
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


_LEGACY_VIEWS = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
import backend_contract, qualification

UNUSABLE = (qualification.Invalidation(surface="a-surface", family="a-family", client="a-client",
                                       model_observed="a-model", before_build="2.0.0", reason=""),)
DROPPING = (qualification.Invalidation(surface="a-surface", family="a-family", client="a-client",
                                       model_observed="a-model", before_build="2.0.0",
                                       reason="the client changed"),)

def answer(call):
    try:
        result = call()
    except Exception as exc:
        return {"raised": type(exc).__name__, "cause": str(exc)}
    if isinstance(result, dict):
        result = sorted(result.items(), key=repr)
    return {"value": repr(result)}

out = {}
for name, log in json.loads(open(sys.argv[2], encoding="utf-8").read()).items():
    out[name] = {
        "configuration": answer(lambda: qualification.qualifications_from_observations(log)),
        "family": answer(lambda: backend_contract.grades_from_observations(log)),
        "priors": answer(lambda: qualification.priors_from_observations(log)),
        "rows": answer(lambda: qualification._read_rows(log)),
        "unusable invalidation": answer(lambda: qualification.qualifications_from_observations(
            log, invalidations=UNUSABLE)),
        "dropping invalidation": answer(lambda: qualification.qualifications_from_observations(
            log, invalidations=DROPPING)),
    }
print(json.dumps(out, indent=1, sort_keys=True))
"""

#: The logs a legacy reader refuses as a whole document, or reads with no row
#: at all, beside the per-row table: the refusals are pinned against 2.6.0 too.
DOCUMENT_LEVEL_LOGS = {
    "unparseable": json.dumps(_qrow()) + "\n{ not json\n" + json.dumps(_qrow()) + "\n",
    "non-object": json.dumps(_qrow()) + "\n[1, 2]\n",
    "null": json.dumps(_qrow()) + "\nnull\n",
    "P1 before a bad line": json.dumps(_qrow(configuration=5)) + "\n{ not json\n",
    "empty": "",
    "blank lines and CRLF": json.dumps(_qrow()) + "\r\n\r\n" + json.dumps(_qrow()) + "\r\n",
}


def _tool_on_both(trees, tool, argv, *, cwd):
    """`python -B tools/<tool> ARGV` on each tree, as the process a coordinator runs."""
    answers = {}
    for side, root in trees.items():
        done = subprocess.run([sys.executable, "-B", str(root / "tools" / tool), *argv],
                              cwd=str(cwd), capture_output=True, timeout=600,
                              env=_quiet_env())
        answers[side] = _answer_text(done, root, cli=True)
    return answers


def test_each_partition_condition_matches_the_per_reader_legacy_table(tmp_path, baseline_trees):
    """Every fixture of the table, both legacy views on the 2.6.0 tree and on
    this tree (identical answers, raised type and message included), each view's
    outcome as the table states it — and then the partition's verdict and every
    finding text."""
    _assert_the_frame_line_normalisation_is_narrow()
    logs = {name: str(_rows_log(tmp_path / f"{name}.jsonl", rows))
            for name, (rows, _c, _f, _q) in PARTITION_TABLE.items()}
    for index, (name, text) in enumerate(DOCUMENT_LEVEL_LOGS.items()):
        path = tmp_path / f"document-{index}.jsonl"
        path.write_text(text, encoding="utf-8")
        logs[name] = str(path)
    logs["absent"] = str(tmp_path / "absent.jsonl")
    manifest = tmp_path / "logs.json"
    manifest.write_text(json.dumps(logs), encoding="utf-8")
    answers = _on_both(baseline_trees, _LEGACY_VIEWS, manifest, cwd=tmp_path)
    assert answers["candidate"] == answers["baseline"], _difference(answers)
    assert answers["baseline"].startswith("exit 0\n"), answers["baseline"][-2000:]
    legacy = json.loads(answers["baseline"].split("--- stdout\n", 1)[1].split("--- stderr\n")[0])
    for name in ("unparseable", "non-object", "null", "absent"):
        assert "raised" in legacy[name]["configuration"], name

    # THE COMMAND LINES AS THE REAL PROCESSES: each tool file run by the
    # interpreter, its own stdout, stderr and exit status captured — whatever
    # 2.6.0 does there, an uncaught traceback included, is the pinned answer.
    # QF-0 and BC-0 read each tree's own shipped log (the same bytes on both
    # sides); QF-1 and BC-1 read every fixture log.
    modes = {"QF-0": ("qualification.py", []), "BC-0": ("backend_contract.py", [])}
    for name, log in logs.items():
        modes[f"QF-1 {name}"] = ("qualification.py", [log])
        modes[f"BC-1 {name}"] = ("backend_contract.py", [log])
    exits = {}
    for mode, (tool, argv) in modes.items():
        cli = _tool_on_both(baseline_trees, tool, argv, cwd=tmp_path)
        assert cli["candidate"] == cli["baseline"], f"{mode}:\n{_difference(cli)}"
        exits[mode] = cli["baseline"].split("\n", 1)[0]
        if mode.endswith("-0"):
            assert "<ROOT>/policy/observations.jsonl" in cli["baseline"], mode
    for name in ("unparseable", "non-object", "null", "absent"):
        assert exits[f"QF-1 {name}"] == exits[f"BC-1 {name}"] == "exit 2", name
    assert exits["QF-1 C0"] == exits["BC-1 C0"] == "exit 0"

    def outcome(entry):
        return entry.get("raised", ACCEPT)

    for name, (rows, configuration_view, family_view, _conditions) in PARTITION_TABLE.items():
        assert outcome(legacy[name]["configuration"]) == configuration_view, name
        assert outcome(legacy[name]["family"]) == family_view, name
        assert legacy[name]["priors"] == legacy[name]["family"], name

    # The table's own consequences, on these fixtures (SB §4.5): a log both views
    # accept has no quarantined row, a log with one is refused by at least one
    # view, and deleting the quarantined lines leaves a log both views accept.
    for name, (rows, configuration_view, family_view, conditions) in PARTITION_TABLE.items():
        both_accept = configuration_view == family_view == ACCEPT
        assert both_accept == (not conditions), name
        admitted = _admitted_log(tmp_path / f"{name}-admitted.jsonl", rows, conditions)
        q.qualifications_from_observations(admitted)
        backend_contract.grades_from_observations(admitted)

    partition = _new_name(backend_contract, "observation_row_conditions")
    # A caller hands parsed objects only; an element that is not one is the
    # caller's defect, refused in the owner's words with its line and type.
    for number, element in ((2, [1, 2]), (7, None), (3, "row")):
        with pytest.raises(backend_contract.BackendContractError) as refusal:
            partition([(1, _qrow()), (number, element)])
        assert type(refusal.value) is backend_contract.BackendContractError
        assert str(refusal.value) == (
            f"line {number} is a {type(element).__name__}, not an object")
    for name, (rows, _c, _f, conditions) in PARTITION_TABLE.items():
        found = partition(list(enumerate(rows, start=1)))
        assert found == conditions, name
        assert list(found) == sorted(found), f"{name}: keys are not in line order"
        _assert_readers_equal_legacy_over(Path(logs[name]), tmp_path / f"{name}-admitted.jsonl",
                                          _findings_for(conditions))


def test_rows_both_legacy_readers_accept_are_never_quarantined(tmp_path):
    """G-S6, the negative half: odd-looking rows that both legacy views accept
    keep their 2.6.0 answers in both views, give no finding from any new reader,
    and are ordinary dated events in activity."""
    import activity

    logs = {}
    for name in BOTH_ACCEPT:
        rows, configuration_view, family_view, conditions = PARTITION_TABLE[name]
        assert (configuration_view, family_view, conditions) == (ACCEPT, ACCEPT, {}), name
        log = logs[name] = _rows_log(tmp_path / f"{name}.jsonl", rows)
        q.qualifications_from_observations(log)
        backend_contract.grades_from_observations(log)

        # In activity each is an ordinary dated event and nothing is counted.
        root = tmp_path / f"activity-{name}"
        root.mkdir()
        _rows_log(root / "observations.jsonl",
                  [dict(row, recorded_at=f"2026-05-0{n}T00:00:00+00:00")
                   for n, row in enumerate(rows, start=1)])
        events = activity.pack_events(root)
        assert [e.kind for e in events] == ["observation recorded"] * len(rows), name

    partition = _new_name(backend_contract, "observation_row_conditions")
    for name, log in logs.items():
        assert partition(list(enumerate(PARTITION_TABLE[name][0], start=1))) == {}, name
        _assert_readers_equal_legacy_over(log, log, ())


def test_an_invalidation_never_revives_a_quarantined_row(tmp_path):
    """An invalidation is applied to the admitted rows only. A parseable row the
    partition holds out (P4: a pool_id that is a list) is never
    graded, never dropped BY the invalidation, and never counted toward its cap:
    a log with that row grades exactly as the log with its line deleted."""
    readers = _quarantine_readers()
    older = QUARANTINE_COMPLETE.replace("build=1.2.3", "build=1.0.0")
    unreadable = ["x"]

    def invalidation(before):
        return (Invalidation(surface="a-surface", family="a-family", client="a-client",
                             model_observed="a-model", before_build=before,
                             reason="the client changed what a dispatch means"),)

    cases = {
        # The quarantined row names the configuration the invalidation targets
        # and survives it by build: counted, it would be a third observation.
        "graded figure": ([_qrow(), _qrow(pool_id=unreadable), _qrow()],
                          invalidation("1.0.0")),
        # The quarantined row is the ADVERSE one the invalidation would drop:
        # counted, it would cap `confirmed` at `provisional`.
        "adverse cap": ([_qrow(), _qrow(configuration=older, outcome="contradicted",
                                        pool_id=unreadable), _qrow()],
                        invalidation("1.1.0")),
    }
    for name, (rows, invalidations) in cases.items():
        log = _rows_log(tmp_path / f"{name}.jsonl", rows)
        without = _admitted_log(tmp_path / f"{name}-without.jsonl", rows, {2: "P4"})

        graded, findings = readers["qualifications"](log, invalidations=invalidations)
        assert findings == _findings_for({2: "P4"}), name
        assert len(findings) == 1, name
        expected = q.qualifications_from_observations(without, invalidations=invalidations)
        assert graded == expected, name
        assert readers["qualifications"](without, invalidations=invalidations) == (expected, ()), name
        assert set(graded) == set(expected), name
        (grade,) = graded.values()
        assert (grade.observations, grade.grade) == (2, "confirmed"), name

        # The fixture matters: the legacy reader ACCEPTS this row (the family view
        # is the one that refuses it), so over the full log it grades the row and
        # answers differently.
        assert q.qualifications_from_observations(log, invalidations=invalidations) != expected, name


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


def test_each_quarantine_reader_reads_the_log_once(tmp_path, monkeypatch):
    """Figures and findings come from ONE read of the log, for every reader that
    returns both. The log gains a P2 row, a P4 row and a valid row on any read
    after the first: a reader that reads twice would grade a row the partition
    never saw, or name a row it never graded, and the answer would differ from
    the answer over the first content."""
    first_rows = [_qrow(), _qrow()]
    later_rows = first_rows + [_qrow(identity={"bogus": "x"}), _qrow(pool_id=["x"]), _qrow()]
    first = _rows_log(tmp_path / "first.jsonl", first_rows)
    later = _rows_log(tmp_path / "later.jsonl", later_rows)
    unaffecting = (Invalidation(surface="a-surface", family="a-family", client="a-client",
                                model_observed="a-model", before_build="1.0.0",
                                reason="the client changed what a dispatch means"),)
    readers = _quarantine_readers()
    cases = {
        "read_observations_with_quarantine": readers["read"],
        "qualifications_with_quarantine": readers["qualifications"],
        "qualifications_with_quarantine (invalidations)":
            lambda path: readers["qualifications"](path, invalidations=unaffecting),
        "priors_with_quarantine": readers["priors"],
        "backend_contract.grades_with_quarantine": readers["grades"],
        "_observation_reading": _new_name(q, "_observation_reading"),
    }
    for name, reader in cases.items():
        expected = reader(first)
        assert expected[-1] == (), name
        # The later content can answer differently (the fixture), though the count is what pins it.
        assert reader(later) != expected, name
        log = _rows_log(tmp_path / "observations.jsonl", first_rows)
        reader(log)  # warm-up on the same path: a cache by path must not stand in for the read
        with monkeypatch.context() as patched:
            reads = _single_read_probe(patched, log, later)
            answer = reader(log)
        assert len(reads) == 1, f"{name} read the log {len(reads)} times: {reads}"
        assert answer == expected, name
        assert answer[-1] == (), f"{name} named a row from the later content"

    # The probe sees the os-level route too: one read through Path.read_text and
    # one through os.open/os.read during a probed call count as two.
    def stand_in(path):
        Path(path).read_text(encoding="utf-8")
        descriptor = os.open(path, os.O_RDONLY)
        try:
            os.read(descriptor, 1)
        finally:
            os.close(descriptor)

    with monkeypatch.context() as patched:
        reads = _single_read_probe(patched, log, later)
        stand_in(log)
    assert len(reads) == 2, reads
