"""Focused offline tests for Mission Control's additive evidence readings.

Everything here is synthetic: the records are plain objects shaped like a
continuation record's `evidence`, no file is read, no clock is consulted —
every moment is handed in. What these tests hold the implementation to:

*   an absent optional evidence object is `UNAVAILABLE` with no warning noise;
    a present invalid one is an explicit `REFUSED` with the reason named —
    never a guess, never zero, never a half-empty object that looks counted;
*   acceptance is counted only over a complete population whose observed task
    count matches its own `declared_tasks`, only for `accepted is True` AND a
    state compatible with acceptance — unknown execution stays null, never
    zero, and no percentage exists anywhere;
*   ids are validated and unique across the population, dependencies must
    name declared ids, states must be the declared vocabulary, timestamps
    must be timezone-bearing, and bounds that bind make the reading PARTIAL
    rather than silently complete;
*   roles are read ONLY from `evidence.coordination` — never inferred from
    worker labels, models or usage;
*   cross-project totals are withheld entirely when ANY included population
    is unknown, partial or refused — a subset sum presented as the
    population's total is the partial-sum defect, and it is refused here.
"""

from datetime import datetime, timezone

import pytest

import mission_control_projection as mcp

UTC = timezone.utc
T0 = datetime(2026, 10, 20, 12, 0, 0, tzinfo=UTC).timestamp()
FRESH_AT = "2026-10-20T11:30:00+00:00"
STALE_AT = "2026-10-01T11:30:00+00:00"


class _Record:
    """A continuation record stand-in: this projector reads `evidence` only."""

    def __init__(self, evidence):
        self.evidence = evidence


def _mission(**overrides) -> dict:
    """One complete, valid, minimal mission population — every field the
    frozen `rp-mission-1` shape requires, correct by construction."""
    mission = {
        "schema": "rp-mission-1",
        "scope": "workstream A",
        "population_id": "ns/ui",
        "complete": True,
        "declared_tasks": 2,
        "observed_at": FRESH_AT,
        "capabilities": [{
            "id": "cap-1", "title": "one capability", "dependencies": [],
            "tasks": [
                {"id": "t-1", "title": "first", "state": "verified", "accepted": True,
                 "execution": {"completed": 3, "required": 3}, "workers": ["w-1"],
                 "reviews": [{"id": "r-1", "state": "approved"}], "gates": [],
                 "dependencies": []},
                {"id": "t-2", "title": "second", "state": "paused", "accepted": False,
                 "execution": None, "workers": [], "reviews": [], "gates": [],
                 "dependencies": ["t-1"]},
            ]}],
    }
    mission.update(overrides)
    return mission


def _coordination(**overrides) -> dict:
    coordination = {
        "schema": "rp-coordination-1",
        "mode": "adaptive hierarchical",
        "observed_at": FRESH_AT,
        "assignments": [{
            "id": "asg-1", "role": "operational_coordinator", "provider": "provider-a",
            "model": "model-x", "client": "client-1", "route": "route-1",
            "state": "active", "task": "t-1"}],
    }
    coordination.update(overrides)
    return coordination


def _mission_reading(mission, *, now=T0, stale_after=3600.0):
    """`mission` is a mission object, or `None` for an absent declaration."""
    warnings: list = []
    reading = mcp.mission_reading(
        _Record({"mission": mission} if mission is not None else {}),
        stale_after=stale_after, now_epoch=now, warnings=warnings)
    return reading, warnings


def _coordination_reading(coordination, *, now=T0, stale_after=3600.0):
    warnings: list = []
    reading = mcp.coordination_reading(
        _Record({"coordination": coordination} if coordination is not None else {}),
        stale_after=stale_after, now_epoch=now, warnings=warnings)
    return reading, warnings


# --- the mission reading: availability -------------------------------------------------


def test_absent_mission_evidence_is_unavailable_with_no_warning_noise():
    reading, warnings = _mission_reading(None)
    assert reading["availability"] == "UNAVAILABLE"
    assert reading["reason"]
    assert reading["capabilities"] is None and reading["accepted_tasks"] is None
    assert reading["classification"] == "private"
    assert warnings == []


def test_an_owner_refused_record_establishes_no_mission():
    warnings: list = []
    reading = mcp.mission_reading(None, stale_after=3600, now_epoch=T0,
                                  warnings=warnings)
    assert reading["availability"] == "UNAVAILABLE"
    assert "could not be read" in reading["reason"]
    assert warnings == []


def test_a_complete_valid_population_is_available_and_measured():
    reading, warnings = _mission_reading(_mission())
    assert reading["availability"] == "AVAILABLE"
    assert reading["schema"] == "rp-mission-1"
    assert reading["scope"] == "workstream A"
    assert reading["population_id"] == "ns/ui"
    assert reading["observed_tasks"] == 2 == reading["declared_tasks"]
    assert reading["accepted_tasks"] == 1
    assert reading["acceptance_measured"] is True
    assert reading["freshness"] == "FRESH"
    assert reading["classification"] == "private"
    assert reading["provenance"] == "continuation.evidence.mission"
    (capability,) = reading["capabilities"]
    assert capability["id"] == "cap-1"
    assert [task["id"] for task in capability["tasks"]] == ["t-1", "t-2"]
    assert warnings == []


@pytest.mark.parametrize("state,accepted,expected", [
    ("verified", True, 1), ("completed", True, 1),
    ("queued", True, 0),          # accepted but not in an acceptance-compatible state
    ("running", True, 0), ("failed", True, 0), ("retry", True, 0),
    ("waiting", True, 0), ("paused", True, 0), ("review", True, 0),
    ("blocked", True, 0), ("unknown", True, 0),
    ("completed", False, 0),      # state compatible, acceptance not declared
])
def test_acceptance_needs_both_the_declaration_and_the_state(state, accepted, expected):
    mission = _mission()
    mission["capabilities"][0]["tasks"][0]["state"] = state
    mission["capabilities"][0]["tasks"][0]["accepted"] = accepted
    reading, _ = _mission_reading(mission)
    assert reading["availability"] == "AVAILABLE"
    assert reading["accepted_tasks"] == expected
    assert reading["acceptance_measured"] is True


def test_a_known_zero_population_is_zero_and_measured():
    reading, _ = _mission_reading(_mission(complete=True, declared_tasks=0,
                                           capabilities=[{"id": "cap-1", "title": "c",
                                                          "dependencies": [], "tasks": []}]))
    assert reading["availability"] == "AVAILABLE"
    assert reading["observed_tasks"] == 0
    assert reading["accepted_tasks"] == 0
    assert reading["acceptance_measured"] is True


def test_an_incomplete_population_is_available_but_not_measured():
    reading, warnings = _mission_reading(_mission(complete=False))
    assert reading["availability"] == "AVAILABLE"
    assert reading["complete"] is False
    assert reading["accepted_tasks"] is None
    assert reading["acceptance_measured"] is False
    assert warnings == []


def test_a_declared_count_that_disagrees_with_the_population_is_partial():
    reading, _ = _mission_reading(_mission(declared_tasks=3))
    assert reading["availability"] == "PARTIAL"
    assert "declared_tasks" in reading["reason"]
    assert reading["accepted_tasks"] is None and reading["acceptance_measured"] is False
    assert reading["capabilities"] is not None  # rows shown, aggregates withheld


def test_unknown_execution_stays_null_and_never_becomes_zero():
    reading, _ = _mission_reading(_mission())
    (capability,) = reading["capabilities"]
    assert capability["tasks"][1]["execution"] is None


# --- the mission reading: refusals -----------------------------------------------------


@pytest.mark.parametrize("mutate, fragment", [
    (lambda m: m.update(schema="rp-mission-2"), "schema"),
    (lambda m: m.update(scope=""), "scope"),
    (lambda m: m.update(population_id="not an id!"), "population_id"),
    (lambda m: m.update(complete="yes"), "complete"),
    (lambda m: m.update(declared_tasks=1.5), "declared_tasks"),
    (lambda m: m.update(declared_tasks=True), "declared_tasks"),
    (lambda m: m.update(observed_at="2026-10-20T11:30:00"), "timezone-bearing"),
    (lambda m: m.update(observed_at="not a timestamp"), "timezone-bearing"),
    (lambda m: m.update(classification="SECRET"), "classification"),
    (lambda m: m.update(capabilities={"id": "cap-1"}), "capabilities"),
    (lambda m: m["capabilities"][0]["tasks"][0].update(state="in-progress"), "state"),
    (lambda m: m["capabilities"][0]["tasks"][0].update(accepted="true"), "accepted"),
    (lambda m: m["capabilities"][0]["tasks"][0].pop("accepted"), "accepted"),
    (lambda m: m["capabilities"][0]["tasks"][0].update(
        execution={"completed": 4, "required": 3}), "denominator"),
    (lambda m: m["capabilities"][0]["tasks"][0].update(
        execution={"completed": 1, "required": 0}), "zero"),
    (lambda m: m["capabilities"][0]["tasks"][0].update(dependencies=["t-99"]),
     "dependency"),
    (lambda m: m["capabilities"][0].update(dependencies=["cap-99"]), "dependency"),
    (lambda m: m["capabilities"][0]["tasks"].append(
        dict(m["capabilities"][0]["tasks"][0], id="t-1")), "declared twice"),
    (lambda m: m["capabilities"][0]["tasks"][1].update(workers=["w-1", "w-1"]),
     "twice"),
    (lambda m: m["capabilities"][0]["tasks"][1].update(
        reviews=[{"id": "r-9", "state": ""}]), "state"),
])
def test_invalid_mission_evidence_is_an_explicit_refusal(mutate, fragment):
    mission = _mission()
    mutate(mission)
    reading, _ = _mission_reading(mission)
    assert reading["availability"] == "REFUSED"
    assert fragment in reading["reason"]
    assert reading["capabilities"] is None
    assert reading["accepted_tasks"] is None


def test_a_duplicate_capability_id_is_refused():
    mission = _mission()
    mission["capabilities"].append(dict(mission["capabilities"][0]))
    reading, _ = _mission_reading(mission)
    assert reading["availability"] == "REFUSED"
    assert reading["capabilities"] is None


def test_non_object_mission_evidence_is_refused():
    reading, _ = _mission_reading(["not", "an", "object"])
    assert reading["availability"] == "REFUSED"
    assert "not an object" in reading["reason"]


def test_an_eta_is_optional_and_validated_separately():
    good = {"kind": "conditional", "low_seconds": 60, "high_seconds": 600,
            "basis": "declared by the coordinator"}
    reading, _ = _mission_reading(_mission(eta=good))
    assert reading["eta"] == {"kind": "conditional", "low_seconds": 60.0,
                              "high_seconds": 600.0,
                              "basis": "declared by the coordinator"}
    bad_kind = dict(good, kind="absolute")
    reading, warnings = _mission_reading(_mission(eta=bad_kind))
    assert reading["availability"] == "AVAILABLE"  # the rows stand
    assert reading["eta"] is None
    assert any("eta" in warning for warning in warnings)
    reading, _ = _mission_reading(_mission(eta=dict(good, low_seconds=700)))
    assert reading["eta"] is None
    reading, _ = _mission_reading(_mission(eta=dict(good, basis=" ")))
    assert reading["eta"] is None


# --- the mission reading: bounds, freshness, classification ----------------------------


def test_a_population_past_the_capability_bound_is_partial_not_complete():
    mission = _mission(declared_tasks=mcp.MAX_CAPABILITIES)
    mission["capabilities"] = [
        {"id": f"cap-{index}", "title": "c", "dependencies": [], "tasks": []}
        for index in range(mcp.MAX_CAPABILITIES + 3)]
    reading, warnings = _mission_reading(mission)
    assert reading["availability"] == "PARTIAL"
    assert len(reading["capabilities"]) == mcp.MAX_CAPABILITIES
    assert reading["accepted_tasks"] is None
    assert any("bound" in warning or "partial" in warning for warning in warnings)


def test_a_population_past_the_hard_row_bound_is_refused_not_walked():
    mission = _mission(declared_tasks=0)
    mission["capabilities"] = [
        {"id": f"cap-{index}", "title": "c", "dependencies": [], "tasks": [
            {"id": f"t-{index}-{task}", "title": "t", "state": "queued",
             "accepted": False, "execution": None, "workers": [], "reviews": [],
             "gates": [], "dependencies": []}
            for task in range(10)]}
        for index in range(mcp.HARD_POPULATION_ROWS + 1)]
    reading, _ = _mission_reading(mission)
    assert reading["availability"] == "REFUSED"
    assert "hard population bound" in reading["reason"]


def test_freshness_is_verdict_not_state_and_ages_with_the_clock():
    reading, _ = _mission_reading(_mission(), now=T0)
    assert reading["freshness"] == "FRESH" and reading["age_seconds"] == 1800
    reading, _ = _mission_reading(_mission(), now=T0 + 7200)
    assert reading["freshness"] == "STALE" and reading["age_seconds"] == 9000
    assert reading["availability"] == "AVAILABLE"  # staleness never refuses the rows
    reading, _ = _mission_reading(_mission(observed_at="2026-10-20T13:00:00+00:00"))
    assert reading["freshness"] == "UNKNOWN" and reading["age_seconds"] is None


def test_a_demo_classification_is_carried_and_everything_else_stays_private():
    reading, _ = _mission_reading(_mission(classification="DEMO"))
    assert reading["classification"] == "DEMO"
    reading, _ = _mission_reading(_mission(classification="private"))
    assert reading["classification"] == "private"


# --- the coordination reading ----------------------------------------------------------


def test_absent_coordination_evidence_is_unavailable():
    reading, warnings = _coordination_reading(None)
    assert reading["availability"] == "UNAVAILABLE"
    assert reading["assignments"] is None
    assert all(count is None for count in reading["counts"].values())
    assert warnings == []


def test_a_valid_coordination_declaration_is_available_with_role_counts():
    coordination = _coordination()
    coordination["assignments"].append({
        "id": "asg-2", "role": "implementation_worker", "provider": "provider-b",
        "model": "model-y", "model_version": "2026-10-01", "client": "client-2",
        "route": "route-2", "state": "queued"})
    reading, warnings = _coordination_reading(coordination)
    assert reading["availability"] == "AVAILABLE"
    assert reading["mode"] == "adaptive hierarchical"
    assert reading["counts"]["operational_coordinator"] == 1
    assert reading["counts"]["implementation_worker"] == 1
    assert reading["counts"]["strategic_meta_coordinator"] == 0
    assert reading["assignments"][1]["model_version"] == "2026-10-01"
    assert reading["assignments"][0]["task"] == "t-1"
    assert warnings == []


@pytest.mark.parametrize("mutate, fragment", [
    (lambda c: c.update(schema="rp-coordination-2"), "schema"),
    (lambda c: c.update(mode=""), "mode"),
    (lambda c: c.update(observed_at="2026-10-20T11:30:00"), "timezone-bearing"),
    (lambda c: c.update(assignments={"id": "asg-1"}), "assignments"),
])
def test_invalid_coordination_evidence_is_refused(mutate, fragment):
    coordination = _coordination()
    mutate(coordination)
    reading, _ = _coordination_reading(coordination)
    assert reading["availability"] == "REFUSED"
    assert fragment in reading["reason"]
    assert reading["assignments"] is None


def test_a_row_without_an_explicit_role_is_dropped_and_never_inferred():
    coordination = _coordination()
    coordination["assignments"].append({
        "id": "asg-2", "provider": "provider-b", "model": "model-y",
        "client": "client-2", "route": "route-2", "state": "idle"})  # no role
    reading, warnings = _coordination_reading(coordination)
    assert reading["availability"] == "PARTIAL"
    assert len(reading["assignments"]) == 1
    assert all(count is None for count in reading["counts"].values())
    assert any("no role is inferred" in warning for warning in warnings)


def test_an_unknown_role_is_refused_for_the_row_and_never_mapped():
    coordination = _coordination()
    coordination["assignments"].append({
        "id": "asg-2", "role": "glue", "provider": "p", "model": "m",
        "client": "c", "route": "r", "state": "idle"})
    reading, warnings = _coordination_reading(coordination)
    assert reading["availability"] == "PARTIAL"
    assert any("role" in warning for warning in warnings)


def test_a_row_missing_a_declared_field_is_dropped():
    coordination = _coordination()
    coordination["assignments"].append({
        "id": "asg-2", "role": "transport_client", "provider": "p",
        "client": "c", "route": "r", "state": "idle"})  # no model
    reading, _ = _coordination_reading(coordination)
    assert reading["availability"] == "PARTIAL"
    assert reading["counts"]["transport_client"] is None


def test_a_repeated_assignment_id_keeps_the_first_row():
    coordination = _coordination()
    coordination["assignments"].append({
        "id": "asg-1", "role": "independent_reviewer", "provider": "p",
        "model": "m", "client": "c", "route": "r", "state": "idle"})
    reading, _ = _coordination_reading(coordination)
    assert reading["availability"] == "PARTIAL"
    assert [row["role"] for row in reading["assignments"]] == [
        "operational_coordinator"]


def test_handoffs_are_carried_bounded_and_never_invented():
    coordination = _coordination()
    coordination["handoffs"] = [{"id": "h-1", "from": "asg-1", "to": "asg-2"}]
    reading, _ = _coordination_reading(coordination)
    assert reading["availability"] == "AVAILABLE"
    (handoff,) = reading["handoffs"]
    assert handoff["id"] == "h-1" and "from" in handoff["declared"]


def test_worker_labels_are_never_a_role_source():
    """The frozen rule: never infer role or model-observed from legacy worker
    labels or historical usage. A record full of `evidence.workers` rows and
    no coordination evidence has NO coordination reading — not one built from
    the workers."""
    warnings: list = []
    record = _Record({"workers": [{"id": "w-1", "state": "running",
                                   "model_requested": "model-x"}]})
    reading = mcp.coordination_reading(record, stale_after=3600, now_epoch=T0,
                                       warnings=warnings)
    assert reading["availability"] == "UNAVAILABLE"
    assert warnings == []


# --- cross-project totals ---------------------------------------------------------------


def _measured_reading(task_id="t-1", population_id="ns/ui"):
    """One complete measured population whose task ids are all under the
    caller's namespace, so two of them never overlap unless asked to."""
    mission = _mission(population_id=population_id)
    tasks = mission["capabilities"][0]["tasks"]
    tasks[0]["id"] = task_id
    tasks[1]["id"] = task_id + "-second"
    tasks[1]["dependencies"] = [task_id]
    reading, _ = _mission_reading(mission)
    assert reading["availability"] == "AVAILABLE"
    return reading


def test_comparable_complete_populations_total():
    first = _measured_reading()
    second = _measured_reading(task_id="u-1")
    totals = mcp.mission_totals([("a", first), ("b", second)])
    assert totals["availability"] == "AVAILABLE"
    assert totals["tasks"] == 4 and totals["accepted"] == 2
    assert totals["projects_included"] == 2
    assert totals["population_id"] == "ns/ui"


def test_one_unknown_population_withholds_the_whole_aggregate():
    """A total over the qualifying subset presented as the population's total
    is the partial-sum defect. One unknown project withholds it entirely."""
    totals = mcp.mission_totals([("a", _measured_reading()),
                                 ("b", mcp.mission_unavailable("none declared"))])
    assert totals["availability"] == "UNAVAILABLE"
    assert totals["tasks"] is None and totals["accepted"] is None
    assert "b" in totals["reason"]


def test_one_refused_population_refuses_the_aggregate():
    mission = _mission()
    mission["capabilities"][0]["tasks"][0]["state"]="not-a-state"
    refused, _ = _mission_reading(mission)
    assert refused["availability"] == "REFUSED"
    totals = mcp.mission_totals([("a", _measured_reading()), ("b", refused)])
    assert totals["availability"] == "REFUSED"
    assert totals["tasks"] is None


def test_one_partial_population_withholds_the_aggregate():
    partial, _ = _mission_reading(_mission(declared_tasks=9))
    assert partial["availability"] == "PARTIAL"
    totals = mcp.mission_totals([("a", _measured_reading()), ("b", partial)])
    assert totals["availability"] == "UNAVAILABLE"
    assert "partial" in totals["reason"]


def test_different_namespaces_are_not_comparable():
    totals = mcp.mission_totals([("a", _measured_reading()),
                                 ("b", _measured_reading(task_id="u-1",
                                                         population_id="ns/other"))])
    assert totals["availability"] == "UNAVAILABLE"
    assert "population_id" in totals["reason"]


def test_overlapping_task_ids_are_not_a_population():
    totals = mcp.mission_totals([("a", _measured_reading()),
                                 ("b", _measured_reading())])
    assert totals["availability"] == "UNAVAILABLE"
    assert "overlap" in totals["reason"]


def test_no_populations_at_all_withhold_the_aggregate():
    totals = mcp.mission_totals([])
    assert totals["availability"] == "UNAVAILABLE"
    assert totals["tasks"] is None
