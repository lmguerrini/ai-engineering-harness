"""Focused offline tests for the live dashboard's snapshot adapter.

Everything here runs with no socket, no server and no page: the snapshot is
built against realistic continuation fixtures on disk, the SSE behaviour is
exercised through its pure generator, and the routing/host checks are the
pure functions the handler dispatches on. The actual loopback listener is the
coordinator's to run — this worker's sandbox is network-restricted and stays
that way.

What these tests hold the implementation to:

*   the STATE is `continuation.derive`'s answer, and a stale source never
    becomes a paused/terminal state — staleness is freshness, a quality
    attribute beside the state, never the state;
*   freshness ages with the clock alone: a reading can cross its staleness
    horizon with NO source write and the snapshot still changes;
*   the revision is a CONTENT signature — stable when only the observation
    time moves, new when anything meaningful does, including a wait's
    sentinel appearing and a declared deadline passing;
*   progress/ETA come only from validated machine-readable evidence, and an
    invalid figure is null with a named reason, never a guess;
*   no route, no Host and no registry entry can make this server read or
    serve a path a request named;
*   observing is read-only and bounded.
"""

import errno
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import capacity
import capacity_record
import continuation
import live_dashboard
import resource_observation
import task_output

UTC = timezone.utc
T0 = datetime(2026, 10, 20, 12, 0, 0, tzinfo=UTC).timestamp()

REPO = Path(__file__).resolve().parents[2]


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, tz=UTC).isoformat(timespec="seconds")


def _write_registry(path: Path, projects: list) -> Path:
    path.write_text(json.dumps({"projects": projects}), encoding="utf-8")
    return path


def _save_record(root: Path, *, updated_at: str, capability: str = "demo capability",
                 waits=(), actionable=(), blockers=(), terminal=False, evidence=None,
                 budgets=None) -> Path:
    return continuation.save(continuation.ContinuationRecord(
        capability=capability, updated_at=updated_at, waits=tuple(waits),
        actionable=tuple(actionable), blockers=tuple(blockers), terminal=terminal,
        evidence=dict(evidence or {}), budgets=dict(budgets or {}),
    ), root / "CONTINUATION.json")


def _wait_sentinel(root: Path, name: str, *, declared_at: str, bound: float = 3600.0,
                   expects: str = "a verdict"):
    return continuation.Wait(
        job_id=name, kind=continuation.WaitKind.PATH_EXISTS,
        path=str(root / f"{name}.sentinel"), expects=expects,
        not_beyond_seconds=bound, declared_at=declared_at)


@pytest.fixture
def waiting(tmp_path: Path) -> Path:
    """A coordinator waiting on one job whose sentinel has not appeared, with
    one authorised item outstanding behind it."""
    root = tmp_path / "waiting"
    root.mkdir()
    _save_record(root, updated_at=_iso(T0 - 60), waits=(_wait_sentinel(root, "survey",
                                declared_at=_iso(T0 - 60)),),
                 actionable=("consume the survey",))
    return root


@pytest.fixture
def registry_of_one(tmp_path: Path, waiting: Path) -> Path:
    return _write_registry(tmp_path / "registry.json", [{"name": "waiting", "root": str(waiting)}])


def _snap(registry: Path, *, now: float = T0, stale_after: float = 3600.0) -> dict:
    return live_dashboard.build_snapshot(registry, stale_after=stale_after, now=now)


def _project_of(snapshot: dict, project_id: str) -> dict:
    return next(p for p in snapshot["projects"] if p["id"] == project_id)


def _tree_digest(root: Path) -> dict:
    """Every file under `root` as name → (size, mtime_ns, bytes-hash). The
    read-only tests compare these before and after observation."""
    out = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            data = path.read_bytes()
            out[str(path.relative_to(root))] = (len(data), path.stat().st_mtime_ns,
                                                hash(data))
    return out


# --- the snapshot's shape --------------------------------------------------------------


def test_the_snapshot_and_project_shapes_are_the_contract(registry_of_one):
    snapshot = _snap(registry_of_one)
    assert set(snapshot) == {"schema", "observed_at", "revision", "projects", "warnings"}
    assert snapshot["schema"] == "rp-live-dashboard-1"
    assert set(snapshot["projects"][0]) == {
        "id", "name", "tier", "state", "state_reason", "capability", "next_action",
        "source_updated_at", "freshness", "age_seconds", "progress", "eta",
        "elapsed_seconds", "work", "workers", "blockers", "tasks", "events",
        "verification", "resources", "warnings",
    }
    assert set(snapshot["projects"][0]["work"]) == {"active", "queued", "blocked", "completed"}
    # The declared-worker reading has its own structure, separate from `work`.
    assert set(snapshot["projects"][0]["workers"]) == {"availability", "rows", "counts"}
    assert snapshot["projects"][0]["workers"]["availability"] == "UNAVAILABLE"
    datetime.fromisoformat(snapshot["observed_at"])  # a readable UTC timestamp
    assert len(snapshot["revision"]) == 16
    int(snapshot["revision"], 16)  # hex, stable width


def test_the_snapshot_is_json_serialisable_and_schema_stable(registry_of_one):
    first = _snap(registry_of_one)
    again = _snap(registry_of_one)
    assert json.loads(json.dumps(first)) == again


# --- state semantics: derived, never stored -------------------------------------------


def test_a_live_sentinel_wait_derives_waiting_on_identified_job(registry_of_one):
    project = _snap(registry_of_one)["projects"][0]
    assert project["state"] == "WAITING_ON_IDENTIFIED_JOB"
    assert "1 job(s) still running" in project["state_reason"]
    assert project["capability"] == "demo capability"
    assert project["next_action"] == "consume the survey"
    assert project["work"] == {"active": 1, "queued": 1, "blocked": 0, "completed": 0}


def test_the_sentinel_appearing_changes_state_and_revision(registry_of_one, waiting):
    before = _snap(registry_of_one)
    sentinel = waiting / "survey.sentinel"
    sentinel.write_text("0\n")
    # The sentinel must POSTDATE the declaration (continuation's own rule: a
    # path that predates its wait is not this job's result). The fixtures run
    # on a pinned clock, so the file's own moment is pinned to match.
    os.utime(sentinel, (T0, T0))
    after = _snap(registry_of_one)
    assert after["revision"] != before["revision"]
    assert after["projects"][0]["state"] == "COMPLETED_NOT_CONSUMED"
    assert after["projects"][0]["work"]["active"] == 0


def test_a_declared_state_field_is_never_authority_over_derive(tmp_path):
    """A record carrying a junk `state` key must not make the dashboard say
    TERMINAL: the derivation owns the state, and the stored field is data the
    record's own reader does not even read."""
    root = tmp_path / "silent"
    root.mkdir()
    record = json.loads(json.dumps({
        "capability": "demo", "updated_at": _iso(T0 - 60),
        "actionable": ["do the thing"], "waits": [], "blockers": [],
        "terminal": False, "record_path": "", "budgets": {}, "evidence": {},
        "state": "TERMINAL",
    }))
    (root / "CONTINUATION.json").write_text(json.dumps(record))
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])
    project = _snap(registry)["projects"][0]
    assert project["state"] == "SILENT_IDLE"  # derived, from actionable-with-no-waits


@pytest.mark.parametrize("state,expected", [
    ("terminal", "TERMINAL"),
    ("silent_idle", "SILENT_IDLE"),
    ("actionable_ready", "ACTIONABLE_WORK_READY"),
    ("human_blocked", "BLOCKED_ON_HUMAN"),
    ("capacity_blocked", "BLOCKED_ON_CAPACITY"),
])
def test_every_derived_state_reaches_the_snapshot(tmp_path, state, expected):
    root = tmp_path / state
    root.mkdir()
    waits, blockers, actionable, terminal = (), (), (), False
    if state == "terminal":
        terminal = True
    elif state == "silent_idle":
        actionable = ("do the thing",)
    elif state == "actionable_ready":
        pass
    elif state == "human_blocked":
        actionable = ("decide the release",)
        blockers = (continuation.Blocker(kind="human", hitl_row=15,
                                         detail="release signoff is a person"),)
    elif state == "capacity_blocked":
        actionable = ("dispatch the audit",)
        blockers = (continuation.Blocker(kind="capacity", detail="the weekly pool is spent"),)
    _save_record(root, updated_at=_iso(T0 - 60), waits=waits, actionable=actionable,
                 blockers=blockers, terminal=terminal)
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])
    assert _snap(registry)["projects"][0]["state"] == expected


def test_an_output_root_wait_derives_through_task_output(tmp_path):
    root = tmp_path / "output"
    root.mkdir()
    output = root / "worker-output"
    contract = task_output.OutputContract("survey", output, max_bytes_per_write=4096,
                                          expected_chunks=2)
    task_output.claim_root(contract)
    task_output.materialise(contract, 0, json.dumps({"finding": "one"}))
    task_output.materialise(contract, 1, json.dumps({"finding": "two"}))
    _save_record(root, updated_at=_iso(T0 - 60), waits=(
        continuation.Wait(job_id="survey", kind=continuation.WaitKind.OUTPUT_ROOT,
                          path=str(output), task_id="survey", max_bytes_per_write=4096,
                          expects="two chunks", not_beyond_seconds=3600,
                          declared_at=_iso(T0 - 60)),),
        actionable=("consume the survey",))
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])
    waiting = _snap(registry)
    assert waiting["projects"][0]["state"] == "WAITING_ON_IDENTIFIED_JOB"

    task_output.complete(contract, 2)
    for stamped in output.rglob("*"):
        if stamped.is_file():
            os.utime(stamped, (T0 - 30, T0 - 30))  # after the declaration, before the reading
    finished = _snap(registry)
    assert finished["projects"][0]["state"] == "COMPLETED_NOT_CONSUMED"
    assert finished["revision"] != waiting["revision"]


def test_next_action_respects_scoped_and_unscoped_blockers(tmp_path):
    root = tmp_path / "scoped"
    root.mkdir()
    _save_record(root, updated_at=_iso(T0 - 60), actionable=("first", "second"),
                 blockers=(continuation.Blocker(kind="human", hitl_row=4, detail="a person",
                                                blocks=("first",)),))
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])
    project = _snap(registry)["projects"][0]
    assert project["next_action"] == "second"
    assert project["work"] == {"active": 0, "queued": 1, "blocked": 1, "completed": 0}
    assert project["blockers"] == [{"kind": "human", "detail": "a person", "blocks": ["first"]}]

    unscoped = tmp_path / "unscoped"
    unscoped.mkdir()
    _save_record(unscoped, updated_at=_iso(T0 - 60), actionable=("first", "second"),
                 blockers=(continuation.Blocker(kind="human", hitl_row=2, detail="everything"),))
    registry2 = _write_registry(tmp_path / "r2.json", [{"root": str(unscoped)}])
    project2 = _snap(registry2)["projects"][0]
    assert project2["next_action"] is None  # an unscoped blocker names everything
    assert project2["work"]["queued"] == 0


# --- freshness: ages with the clock, never a state ------------------------------------


def test_freshness_crosses_without_any_source_write(registry_of_one, waiting):
    before_bytes = (waiting / "CONTINUATION.json").read_bytes()
    fresh = _snap(registry_of_one, now=T0, stale_after=3600.0)
    stale = _snap(registry_of_one, now=T0 + 7200.0, stale_after=3600.0)
    assert fresh["projects"][0]["freshness"] == "FRESH"
    assert fresh["projects"][0]["age_seconds"] == 60
    assert stale["projects"][0]["freshness"] == "STALE"
    assert stale["projects"][0]["age_seconds"] == 7260
    # THE WHOLE POINT: the horizon crossed with no write, and the snapshot
    # said so — a new revision, because the freshness verdict is content.
    assert stale["revision"] != fresh["revision"]
    assert (waiting / "CONTINUATION.json").read_bytes() == before_bytes


def test_a_stale_source_is_never_a_paused_or_terminal_state(tmp_path):
    """Stale telemetry is a quality attribute. The state stays whatever the
    artifacts derive — the server never labels a project paused because its
    record is old. The wait's declared patience OUTLIVES the probe, so the
    only thing that changed is the reading's age."""
    root = tmp_path / "patient"
    root.mkdir()
    _save_record(root, updated_at=_iso(T0 - 60), waits=(
        _wait_sentinel(root, "survey", declared_at=_iso(T0 - 60),
                       bound=100 * 24 * 3600.0),),
        actionable=("consume the survey",))
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])
    project = _snap(registry, now=T0 + 30 * 24 * 3600.0)["projects"][0]
    assert project["freshness"] == "STALE"
    assert project["age_seconds"] == 30 * 24 * 3600 + 60
    assert project["state"] == "WAITING_ON_IDENTIFIED_JOB"
    assert "PAUSED" not in project["state"]
    assert project["state"] not in ("TERMINAL", "COMPLETE", "UNKNOWN")


def test_an_undateable_record_is_unknown_not_fresh(tmp_path):
    root = tmp_path / "odd"
    root.mkdir()
    _save_record(root, updated_at="not-a-timestamp")
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])
    project = _snap(registry)["projects"][0]
    assert project["freshness"] == "UNKNOWN"
    assert project["age_seconds"] is None
    assert any("timestamp" in w for w in project["warnings"])


def test_a_record_from_the_future_is_not_evidence_about_now(tmp_path):
    root = tmp_path / "future"
    root.mkdir()
    _save_record(root, updated_at=_iso(T0 + 3600.0))
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])
    project = _snap(registry)["projects"][0]
    assert project["freshness"] == "UNKNOWN"


# --- the revision: a content signature ------------------------------------------------


def test_revision_is_stable_when_only_observation_time_moves(registry_of_one):
    first = _snap(registry_of_one, now=T0)
    second = _snap(registry_of_one, now=T0 + 5.0)
    assert first["revision"] == second["revision"]
    assert first["observed_at"] != second["observed_at"]
    assert second["projects"][0]["age_seconds"] == first["projects"][0]["age_seconds"] + 5


def test_source_mutation_changes_the_revision(registry_of_one, waiting):
    before = _snap(registry_of_one)
    record = json.loads((waiting / "CONTINUATION.json").read_text())
    record["actionable"] = ["consume the survey", "then file the report"]
    (waiting / "CONTINUATION.json").write_text(json.dumps(record, indent=2))
    after = _snap(registry_of_one)
    assert after["revision"] != before["revision"]
    assert after["projects"][0]["next_action"] == "consume the survey"
    assert after["projects"][0]["work"]["queued"] == 2


def test_registry_changes_reach_the_revision(tmp_path, waiting):
    registry = _write_registry(tmp_path / "r.json", [{"root": str(waiting)}])
    first = _snap(registry)
    _write_registry(registry, [{"root": str(waiting)},
                               {"name": "gone", "root": str(tmp_path / "nope")}])
    second = _snap(registry)
    assert second["revision"] != first["revision"]
    assert len(second["projects"]) == 2
    gone = _project_of(second, "p2")
    assert gone["state"] == "UNKNOWN"
    assert gone["name"] == "gone"
    assert gone["work"]["active"] is None  # no reading, so no count at all


# --- the observer's cache: one observation, aged in place ------------------------------


class _FakeClock:
    def __init__(self, start: float):
        self.now = start

    def __call__(self) -> float:
        return self.now


def test_the_shared_observer_ages_a_cached_reading_without_reloading_it(registry_of_one,
                                                                        waiting):
    clock = _FakeClock(T0)
    observer = live_dashboard.DashboardObserver(
        registry_of_one, interval=1.0, stale_after=60.0, derive_floor=3600.0, clock=clock)
    first = observer.snapshot()
    cache = observer._cache["p1"]
    record_object = cache.record

    clock.now = T0 + 120.0  # past the horizon; nothing on disk changed
    second_revision = observer.refresh()
    second = observer.snapshot()

    assert second["projects"][0]["freshness"] == "STALE"
    assert second["revision"] != first["revision"]
    # The cached PARSED record was reused — freshness aged without a reload,
    # which is the whole property: time is an input, not a file rewrite.
    assert observer._cache["p1"] is cache
    assert cache.record is record_object
    assert second_revision == second["revision"]


def test_a_deadline_crossing_rederives_from_the_cached_record(tmp_path):
    root = tmp_path / "deadline"
    root.mkdir()
    _save_record(root, updated_at=_iso(T0 - 10), waits=(
        _wait_sentinel(root, "slow", declared_at=_iso(T0 - 1), bound=2.0),),
        actionable=("consume it",))
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])
    clock = _FakeClock(T0)
    observer = live_dashboard.DashboardObserver(
        registry, interval=1.0, stale_after=3600.0, derive_floor=3600.0, clock=clock)
    waiting_snapshot = observer.snapshot()
    assert waiting_snapshot["projects"][0]["state"] == "WAITING_ON_IDENTIFIED_JOB"

    clock.now = T0 + 3.0  # the declared patience ran out; no file changed
    observer.refresh()
    expired = observer.snapshot()
    assert expired["projects"][0]["state"] == "RECOVERY_REQUIRED"
    assert expired["revision"] != waiting_snapshot["revision"]


def test_a_changed_capacity_file_invalidates_the_resource_rows(tmp_path, waiting):
    root = waiting
    pool = {"pool_id": "weekly", "kind": "independent", "window": "weekly",
            "remaining": 340, "unit": "requests", "observed_at": _iso(T0 - 30),
            "resets_at": _iso(T0 + 604800)}
    (root / "CAPACITY.json").write_text(json.dumps(
        {"schema": "runtime-pack-capacity-1", "pools": [pool]}))
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])
    clock = _FakeClock(T0)
    observer = live_dashboard.DashboardObserver(registry, clock=clock, derive_floor=3600.0)
    first = observer.snapshot()
    assert first["projects"][0]["resources"] == [{
        "pool_id": "weekly", "kind": "independent", "window": "weekly",
        "remaining": 340.0, "unit": "requests", "freshness": "FRESH",
        "observed_at": _iso(T0 - 30), "resets_at": _iso(T0 + 604800),
        "window_name": None, "native_remaining": None, "native_limit": None,
        "native_unit": None, "remaining_percentage": None, "availability": None}]

    clock.now = T0 + 7200.0  # the pool's own reading ages past its horizon
    observer.refresh()
    second = observer.snapshot()
    assert second["projects"][0]["resources"][0]["freshness"] == "STALE"
    assert second["revision"] != first["revision"]


# --- every exposed window of one stored pool ---------------------
#
# The finding: a `capacity.Pool` carrying a normalized observation with TWO
# windows (a rolling five-hour one AND a weekly one) was rendered as ONE row
# named for the pool's declared window kind, silently omitting the other
# window the source actually reported. These tests hold the repaired
# projection to one row per exposed window — named, dated and counted by the
# observation's own reader — while legacy pools, unknowns, real zeros,
# per-window unavailability and the row bounds stay exactly what they were.


def _quota_observation(*windows, observed_at=T0):
    """A normalized observation built by its OWNING reader from a synthetic
    `runtime-pack-quota-1` document — the document an adapter's observer
    emits. No second parser is built here; the reader under test is the same
    one the capacity record travels through."""
    document = {
        "schema": resource_observation.QUOTA_SCHEMA,
        "provider_id": "provider-a",
        "billing_pool_id": "billing",
        "observed_at": observed_at,
        "windows": list(windows),
        "notes": [],
    }
    return resource_observation.from_provider_quota(json.dumps(document))


def _window_pool(observation, *, pool_id="billing", window="rolling",
                 window_name="rolling_5h"):
    """One stored pool built from one named window of the observation — the one
    existing owner's own construction, so the fixture is the shape a real
    CAPACITY.json holds rather than a hand-drawn imitation of it."""
    return capacity.pool_from_observation(
        observation, pool_id=pool_id, kind="shared_with_coordinator",
        window=window, window_name=window_name,
        unit="percent of the window remaining")


def _write_capacity(root: Path, pools) -> None:
    capacity_record.write(root / "CAPACITY.json", pools=pools, reserve=None,
                          written_by="the suite", now=T0)


def _two_window_observation(*, observed_at=T0):
    """ONE billing pool's observation carrying the baseline windows: a rolling
    five-hour one at 18000/28000 credits and a weekly one at 64000/140000."""
    return _quota_observation(
        {"name": "rolling_5h", "availability": "AVAILABLE",
         "native_remaining": 18000, "native_limit": 28000, "native_unit": "credits",
         "resets_at": T0 + 3 * 3600},
        {"name": "weekly", "availability": "AVAILABLE",
         "native_remaining": 64000, "native_limit": 140000, "native_unit": "credits",
         "resets_at": T0 + 5 * 86400},
        observed_at=observed_at)


def test_one_pool_with_two_windows_yields_two_named_truthful_rows(tmp_path, waiting):
    _write_capacity(waiting, [_window_pool(_two_window_observation())])
    registry = _write_registry(tmp_path / "r.json", [{"root": str(waiting)}])
    rows = _snap(registry)["projects"][0]["resources"]
    assert [row["window_name"] for row in rows] == ["rolling_5h", "weekly"]
    assert {row["pool_id"] for row in rows} == {"billing"}  # ONE pool, two windows
    rolling, weekly = rows
    # The source's own derivation travels: 18000/28000 -> 64.29% remaining.
    assert rolling["remaining"] == pytest.approx(64.29)
    assert rolling["remaining_percentage"] == pytest.approx(64.29)
    assert rolling["native_remaining"] == 18000.0
    assert rolling["native_limit"] == 28000.0
    assert rolling["native_unit"] == "credits"
    assert rolling["availability"] == "AVAILABLE"
    assert rolling["freshness"] == "FRESH"
    assert rolling["observed_at"] == "2026-10-20T12:00:00Z"  # the SOURCE's moment
    assert rolling["resets_at"] == "2026-10-20T15:00:00Z"    # THIS window's reset
    assert weekly["remaining_percentage"] == pytest.approx(45.71)
    assert weekly["native_remaining"] == 64000.0
    assert weekly["native_limit"] == 140000.0
    assert weekly["native_unit"] == "credits"
    assert weekly["resets_at"] == "2026-10-25T12:00:00Z"
    for row in rows:
        assert row["kind"] == "shared_with_coordinator"
        assert row["window"] == "rolling"
        assert row["unit"] == "percent of the window remaining"


def test_the_pools_own_reading_is_the_declared_windows_row(tmp_path, waiting):
    """The row for the window the pool was measured against carries the pool's
    own remaining figure — the legacy field keeps its meaning, extended to the
    window it always described."""
    observation = _two_window_observation()
    pool = _window_pool(observation)
    assert pool.remaining == pytest.approx(64.29)  # from window_name rolling_5h
    _write_capacity(waiting, [pool])
    registry = _write_registry(tmp_path / "r.json", [{"root": str(waiting)}])
    rows = _snap(registry)["projects"][0]["resources"]
    assert rows[0]["window_name"] == "rolling_5h"
    assert rows[0]["remaining"] == pytest.approx(pool.remaining)


def test_a_native_only_window_shows_counters_and_invents_no_percentage(tmp_path, waiting):
    observation = _quota_observation(
        {"name": "rolling_5h", "availability": "AVAILABLE",
         "native_remaining": 18000, "native_limit": 28000, "native_unit": "credits"},
        {"name": "weekly", "availability": "AVAILABLE",
         "native_remaining": 5000, "native_unit": "credits"},
    )
    _write_capacity(waiting, [_window_pool(observation)])
    registry = _write_registry(tmp_path / "r.json", [{"root": str(waiting)}])
    rolling, weekly = _snap(registry)["projects"][0]["resources"]
    assert weekly["window_name"] == "weekly"
    assert weekly["native_remaining"] == 5000.0
    assert weekly["native_limit"] is None       # one native: no denominator
    assert weekly["remaining"] is None          # and so no percentage is derived
    assert weekly["remaining_percentage"] is None
    assert weekly["native_unit"] == "credits"
    assert rolling["remaining_percentage"] == pytest.approx(64.29)  # sibling unaffected


def test_an_unexposed_window_is_unavailable_and_borrows_nothing(tmp_path, waiting):
    observation = _quota_observation(
        {"name": "rolling_5h", "availability": "AVAILABLE",
         "native_remaining": 18000, "native_limit": 28000, "native_unit": "credits"},
        {"name": "weekly", "availability": "UNAVAILABLE"},
    )
    _write_capacity(waiting, [_window_pool(observation)])
    registry = _write_registry(tmp_path / "r.json", [{"root": str(waiting)}])
    rolling, weekly = _snap(registry)["projects"][0]["resources"]
    assert rolling["freshness"] == "FRESH"
    assert weekly["availability"] == "UNAVAILABLE"
    assert weekly["freshness"] == "UNAVAILABLE"  # not the sibling's FRESH
    assert weekly["remaining"] is None
    assert weekly["remaining_percentage"] is None
    assert weekly["native_remaining"] is None
    assert weekly["resets_at"] is None


def test_zero_stays_zero_and_unknown_stays_null(tmp_path, waiting):
    observation = _quota_observation(
        {"name": "rolling_5h", "availability": "AVAILABLE",
         "native_remaining": 0, "native_limit": 28000, "native_unit": "credits"},
        {"name": "weekly", "availability": "AVAILABLE"},  # exposed, nothing stated
    )
    _write_capacity(waiting, [_window_pool(observation)])
    registry = _write_registry(tmp_path / "r.json", [{"root": str(waiting)}])
    rolling, weekly = _snap(registry)["projects"][0]["resources"]
    assert rolling["remaining"] == 0.0            # exhausted, not unknown
    assert rolling["remaining_percentage"] == 0.0
    assert rolling["native_remaining"] == 0.0
    assert weekly["remaining"] is None            # unknown, not zero
    assert weekly["remaining_percentage"] is None
    assert weekly["native_remaining"] is None
    assert weekly["native_limit"] is None
    assert weekly["native_unit"] is None


def test_window_rows_age_with_the_clock_and_keep_the_source_moments(tmp_path, waiting):
    _write_capacity(waiting, [_window_pool(_two_window_observation())])
    registry = _write_registry(tmp_path / "r.json", [{"root": str(waiting)}])
    clock = _FakeClock(T0)
    observer = live_dashboard.DashboardObserver(registry, clock=clock, derive_floor=3600.0)
    fresh = observer.snapshot()
    assert all(row["freshness"] == "FRESH"
               for row in fresh["projects"][0]["resources"])
    before_bytes = (waiting / "CAPACITY.json").read_bytes()

    clock.now = T0 + 7200.0  # past the provider-quota horizon (900s), no source write
    observer.refresh()
    aged = observer.snapshot()
    aged_rows = aged["projects"][0]["resources"]
    assert all(row["freshness"] == "STALE" for row in aged_rows)
    # AGED, NEVER RETIMESTAMPED: the source's own moment is what the row carries.
    assert [row["observed_at"] for row in aged_rows] == ["2026-10-20T12:00:00Z"] * 2
    assert aged["revision"] != fresh["revision"]
    assert (waiting / "CAPACITY.json").read_bytes() == before_bytes


def test_a_reading_from_the_future_keeps_the_owners_rule(tmp_path, waiting):
    _write_capacity(waiting, [_window_pool(_two_window_observation(observed_at=T0 + 3600))])
    registry = _write_registry(tmp_path / "r.json", [{"root": str(waiting)}])
    rows = _snap(registry)["projects"][0]["resources"]
    assert all(row["freshness"] == "UNKNOWN" for row in rows)  # the owning reader's verdict
    assert rows[0]["observed_at"] == "2026-10-20T13:00:00Z"    # the stated moment, kept


def test_a_source_change_reaches_the_rows_and_the_revision_without_a_reload(tmp_path,
                                                                            waiting):
    _write_capacity(waiting, [_window_pool(_two_window_observation())])
    registry = _write_registry(tmp_path / "r.json", [{"root": str(waiting)}])
    clock = _FakeClock(T0)
    observer = live_dashboard.DashboardObserver(registry, clock=clock, derive_floor=3600.0)
    before = observer.snapshot()
    assert {row["window_name"]: row for row in
            before["projects"][0]["resources"]}["weekly"]["native_remaining"] == 64000.0

    # The one existing owner rewrites the record: the weekly window was spent down.
    spent = _quota_observation(
        {"name": "rolling_5h", "availability": "AVAILABLE",
         "native_remaining": 18000, "native_limit": 28000, "native_unit": "credits",
         "resets_at": T0 + 3 * 3600},
        {"name": "weekly", "availability": "AVAILABLE",
         "native_remaining": 20000, "native_limit": 140000, "native_unit": "credits",
         "resets_at": T0 + 5 * 86400},
    )
    _write_capacity(waiting, [_window_pool(spent)])
    observer.refresh()  # the observer's own pass — the seam SSE revision changes on
    after = observer.snapshot()
    rows = {row["window_name"]: row for row in after["projects"][0]["resources"]}
    assert rows["weekly"]["native_remaining"] == 20000.0
    assert rows["weekly"]["remaining_percentage"] == pytest.approx(14.29)
    assert after["revision"] != before["revision"]


def test_too_many_windows_are_bounded_with_a_warning(tmp_path, waiting):
    windows = [{"name": f"w{i}", "availability": "AVAILABLE",
                "native_remaining": 100 + i, "native_limit": 1000,
                "native_unit": "credits"} for i in range(12)]
    _write_capacity(waiting, [_window_pool(_quota_observation(*windows),
                                           window="UNKNOWN", window_name="w0")])
    registry = _write_registry(tmp_path / "r.json", [{"root": str(waiting)}])
    project = _snap(registry)["projects"][0]
    assert len(project["resources"]) == live_dashboard.MAX_WINDOWS_PER_POOL
    assert [row["window_name"] for row in project["resources"]] == [
        f"w{i}" for i in range(live_dashboard.MAX_WINDOWS_PER_POOL)]
    assert any("normalized windows" in w for w in project["warnings"])


def test_resource_rows_stay_bounded_across_pools(tmp_path, waiting):
    pools = []
    for index in range(5):  # 5 pools x 8 windows = 40 rows; the bound is 32
        windows = [{"name": f"w{i}", "availability": "AVAILABLE",
                    "native_remaining": 10, "native_limit": 100} for i in range(8)]
        pools.append(_window_pool(_quota_observation(*windows), pool_id=f"pool{index}",
                                  window="UNKNOWN", window_name="w0"))
    _write_capacity(waiting, pools)
    registry = _write_registry(tmp_path / "r.json", [{"root": str(waiting)}])
    project = _snap(registry)["projects"][0]
    assert len(project["resources"]) == live_dashboard.MAX_RESOURCE_ROWS
    assert any("capacity window rows" in w for w in project["warnings"])


def test_an_observation_with_no_windows_still_shows_the_pool(tmp_path, waiting):
    pool = capacity.Pool(
        pool_id="billing", kind="independent", window="weekly", remaining=50,
        unit="requests", observed_at=_iso(T0 - 30),
        observation={"source": resource_observation.SOURCE_PROVIDER_QUOTA,
                     "observed_at": T0, "windows": [], "notes": []})
    _write_capacity(waiting, [pool])
    registry = _write_registry(tmp_path / "r.json", [{"root": str(waiting)}])
    rows = _snap(registry)["projects"][0]["resources"]
    assert len(rows) == 1  # a readable pool never vanishes from the view
    assert rows[0]["remaining"] == 50.0
    assert rows[0]["window_name"] is None
    assert rows[0]["freshness"] == "UNAVAILABLE"  # the owning reader's no-windows verdict


def test_a_quarantined_entry_does_not_drop_a_good_pools_windows(tmp_path, waiting):
    _write_capacity(waiting, [_window_pool(_two_window_observation())])
    record = json.loads((waiting / "CAPACITY.json").read_text())
    record["pools"].append({"pool_id": "bad", "kind": "no-such-kind"})
    (waiting / "CAPACITY.json").write_text(json.dumps(record))
    registry = _write_registry(tmp_path / "r.json", [{"root": str(waiting)}])
    project = _snap(registry)["projects"][0]
    assert [row["window_name"] for row in project["resources"]] == ["rolling_5h", "weekly"]
    assert any("bad" in w for w in project["warnings"])


def test_unrenderable_window_figures_are_null_not_a_crash(tmp_path, waiting):
    """A hand-edited observation can carry figures this projection will not
    re-emit — a reset moment no calendar can hold, a percentage as text. Each
    becomes null on its own row; the project and its other readings stand."""
    pool = capacity.Pool(
        pool_id="billing", kind="independent", window="weekly",
        remaining=50, unit="requests", observed_at=_iso(T0 - 30),
        observation={"source": resource_observation.SOURCE_PROVIDER_QUOTA,
                     "observed_at": T0, "notes": [],
                     "windows": [
                         {"name": "wild", "resets_at": 1e300,
                          "remaining_percentage": "most of it", "availability": "AVAILABLE"},
                         {"name": "calm", "resets_at": T0 + 3600,
                          "remaining_percentage": 40.0, "availability": "AVAILABLE"}]})
    _write_capacity(waiting, [pool])
    registry = _write_registry(tmp_path / "r.json", [{"root": str(waiting)}])
    project = _snap(registry)["projects"][0]
    rows = {row["window_name"]: row for row in project["resources"]}
    assert set(rows) == {"wild", "calm"}
    assert rows["wild"]["resets_at"] is None            # unrenderable, not a crash
    assert rows["wild"]["remaining_percentage"] is None  # text is not a percentage
    assert rows["wild"]["remaining"] is None
    assert rows["calm"]["remaining_percentage"] == 40.0   # the sibling stands
    assert rows["calm"]["resets_at"] == "2026-10-20T13:00:00Z"


def test_once_prints_each_named_window_of_one_stored_pool(tmp_path):
    now = datetime.now(UTC)
    root = tmp_path / "pooled"
    root.mkdir()
    _save_record(root, updated_at=_iso(now.timestamp() - 60))
    observation = _quota_observation(
        {"name": "rolling_5h", "availability": "AVAILABLE",
         "native_remaining": 18000, "native_limit": 28000, "native_unit": "credits"},
        {"name": "weekly", "availability": "AVAILABLE",
         "native_remaining": 64000, "native_limit": 140000, "native_unit": "credits"},
        observed_at=now.timestamp())
    _write_capacity(root, [_window_pool(observation)])
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])
    done = subprocess.run(
        [sys.executable, "tools/live_dashboard.py", "--once", "--registry", str(registry)],
        capture_output=True, text=True, cwd=str(REPO), timeout=120)
    assert done.returncode == 0, done.stderr
    snapshot = json.loads(done.stdout)
    rows = snapshot["projects"][0]["resources"]
    assert [row["window_name"] for row in rows] == ["rolling_5h", "weekly"]
    assert rows[1]["native_limit"] == 140000.0
    assert snapshot["revision"] == live_dashboard.revision_of(snapshot)


# --- malformed, oversized, missing ----------------------------------------------------


def test_a_malformed_record_is_unknown_with_a_warning_not_a_crash(tmp_path):
    root = tmp_path / "broken"
    root.mkdir()
    (root / "CONTINUATION.json").write_text("{not json")
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])
    project = _snap(registry)["projects"][0]
    assert project["state"] == "UNKNOWN"
    assert project["state_reason"]
    assert project["work"]["active"] is None
    assert project["progress"] is None and project["eta"] is None
    assert project["warnings"]


def test_a_missing_record_is_unknown_not_empty(tmp_path):
    root = tmp_path / "empty"
    root.mkdir()
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])
    project = _snap(registry)["projects"][0]
    assert project["state"] == "UNKNOWN"
    assert any("continuation" in w.lower() for w in project["warnings"])
    assert project["work"] == {"active": None, "queued": None, "blocked": None,
                              "completed": None}


def test_a_missing_root_is_shown_not_dropped(tmp_path):
    registry = _write_registry(tmp_path / "r.json", [{"name": "moved",
                                                      "root": str(tmp_path / "moved-away")}])
    snapshot = _snap(registry)
    assert len(snapshot["projects"]) == 1
    assert snapshot["projects"][0]["state"] == "UNKNOWN"
    assert snapshot["projects"][0]["warnings"]


def test_an_oversized_record_is_refused_before_it_is_parsed(tmp_path):
    root = tmp_path / "huge"
    root.mkdir()
    (root / "CONTINUATION.json").write_text(
        '{"capability":"' + "x" * (live_dashboard.MAX_RECORD_BYTES + 1024) + '"}')
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])
    project = _snap(registry)["projects"][0]
    assert project["state"] == "UNKNOWN"
    assert any("larger" in w for w in project["warnings"])


def test_an_unreadable_registry_is_a_refusal(tmp_path):
    broken = tmp_path / "broken-registry.json"
    broken.write_text("[]")
    with pytest.raises(Exception):
        live_dashboard.build_snapshot(broken, now=T0)
    with pytest.raises(Exception):
        live_dashboard.build_snapshot(tmp_path / "not-there.json", now=T0)


def test_registry_entries_are_validated_and_bounded(tmp_path, waiting):
    rows = [{"name": "ok", "root": str(waiting), "id": "alpha", "tier": "legacy"},
            {"root": str(waiting), "tier": "not-a-tier"},
            {"name": "no-root"},
            "a-bare-relative-path-entry",
            str(waiting)]
    registry = _write_registry(tmp_path / "r.json", rows)
    snapshot = _snap(registry)
    projects = {p["id"]: p for p in snapshot["projects"]}
    # The bad-shaped row is skipped; a bare string IS a root, as in the
    # console's registry format; ids are stable by position when undeclared.
    assert set(projects) == {"alpha", "p2", "p4", "p5"}
    assert projects["alpha"]["tier"] == "legacy"
    assert projects["alpha"]["name"] == "ok"
    assert projects["p2"]["tier"] == "unknown"
    assert projects["p4"]["state"] == "UNKNOWN"  # a root that is not there
    joined = " ".join(snapshot["warnings"])
    assert "tier" in joined and "no root" in joined


def test_an_oversized_registry_is_truncated_with_a_warning(tmp_path, waiting):
    rows = [{"root": str(waiting)}] * (live_dashboard.MAX_REGISTRY_PROJECTS + 5)
    registry = _write_registry(tmp_path / "r.json", rows)
    snapshot = _snap(registry)
    assert len(snapshot["projects"]) == live_dashboard.MAX_REGISTRY_PROJECTS
    assert any("only the first" in w for w in snapshot["warnings"])


def test_a_quarantined_capacity_entry_is_a_warning_not_a_vanished_pool(tmp_path, waiting):
    (waiting / "CAPACITY.json").write_text(json.dumps(
        {"schema": "runtime-pack-capacity-1", "pools": [
            {"pool_id": "good", "kind": "independent", "window": "weekly",
             "remaining": 10, "unit": "requests", "observed_at": _iso(T0 - 30)},
            {"pool_id": "bad", "kind": "no-such-kind"}]}))
    registry = _write_registry(tmp_path / "r.json", [{"root": str(waiting)}])
    project = _snap(registry)["projects"][0]
    assert [row["pool_id"] for row in project["resources"]] == ["good"]
    assert any("bad" in w for w in project["warnings"])


def test_quarantines_beyond_the_listed_eight_are_counted_not_silently_dropped(tmp_path, waiting):
    """The dashboard lists at most eight capacity quarantines, but the ninth and
    later are counted on a warning line rather than vanishing."""
    bad = [{"pool_id": f"bad-{n}", "kind": "independent", "window": "weekly",
            "provider_id": float("nan")} for n in range(9)]
    (waiting / "CAPACITY.json").write_text(json.dumps(
        {"schema": "runtime-pack-capacity-1", "pools": bad}))
    registry = _write_registry(tmp_path / "r.json", [{"root": str(waiting)}])
    warnings = _snap(registry)["projects"][0]["warnings"]
    assert sum("bad-" in w for w in warnings) == 8
    assert any("1 more capacity record entries were quarantined" in w for w in warnings)


def test_a_truncated_warning_list_says_how_many_were_not_shown():
    """Every bounded warning array keeps its bound and counts what it omits."""
    lines = live_dashboard._bounded_warnings([f"w{n}" for n in range(20)], 16)
    assert len(lines) == 16
    assert lines[:15] == [f"w{n}" for n in range(15)]
    assert lines[15] == "5 more warnings are not shown"
    assert live_dashboard._bounded_warnings(["a", "b"], 16) == ["a", "b"]
    assert len(live_dashboard._bounded_warnings([str(n) for n in range(16)], 16)) == 16


def test_hidden_capacity_warnings_are_named_in_the_count_and_trailing_lines_keep_their_slot():
    lines = live_dashboard._bounded_warnings(
        [f"cap{n}" for n in range(20)] + ["worker"], 16, trailing=("degraded",),
        capacity_first=20)
    assert len(lines) == 16
    assert lines[-1] == "degraded"
    assert lines[:14] == [f"cap{n}" for n in range(14)]
    # 21 warnings, 14 shown: 7 omitted, 6 of them capacity record warnings.
    assert lines[14] == "7 more warnings are not shown, 6 of them capacity record warnings"


def test_hidden_capacity_and_native_notes_have_separate_exact_counts():
    lines = live_dashboard._bounded_warnings(
        [f"cap{n}" for n in range(17)] + [f"native{n}" for n in range(4)] + ["worker"],
        16, capacity_first=17, native_first=4)
    assert lines[-1] == ("7 more warnings are not shown, "
                         "2 of them capacity record warnings, "
                         "4 of them native observation notes")


def test_capacity_quarantines_crowded_out_by_worker_warnings_are_still_counted(tmp_path):
    """Worker warnings that fill the project's warning bound cannot hide the
    capacity quarantines: they are listed first, and the overflow is counted."""
    registry = _workers_registry(tmp_path, [f"not a row {n}" for n in range(16)])
    bad = [{"pool_id": f"bad-{n}", "kind": "independent", "window": "weekly",
            "provider_id": float("nan")} for n in range(9)]
    (tmp_path / "crew" / "CAPACITY.json").write_text(json.dumps(
        {"schema": "runtime-pack-capacity-1", "pools": bad}))
    warnings = _snap(registry)["projects"][0]["warnings"]
    assert len(warnings) == 16
    assert sum("bad-" in w for w in warnings) == 8
    assert any("1 more capacity record entries were quarantined" in w for w in warnings)
    assert warnings[-1].endswith("more warnings are not shown")


def test_a_project_that_raises_is_contained_not_fatal(tmp_path, waiting, monkeypatch):
    registry = _write_registry(tmp_path / "r.json",
                               [{"root": str(waiting)}, {"root": str(tmp_path / "gone")}])
    def _boom(entry, cache, **kwargs):
        raise RuntimeError("observation exploded")
    monkeypatch.setattr(live_dashboard, "_observe_project", _boom)
    snapshot = live_dashboard.build_snapshot(registry, now=T0)
    assert len(snapshot["projects"]) == 2
    assert all(p["state"] == "UNKNOWN" for p in snapshot["projects"])
    assert snapshot["revision"]


# --- progress, ETA, elapsed: named evidence or null -----------------------------------


def _overview_project(tmp_path, overview: dict, *, as_artifact=None):
    root = tmp_path / "overview"
    root.mkdir(exist_ok=True)
    evidence = {} if as_artifact else {"overview": overview}
    if as_artifact is not None:
        evidence["overview_artifact"] = as_artifact
        candidate = Path(as_artifact)
        if not candidate.is_absolute() and ".." not in candidate.parts:
            (root / candidate).write_text(json.dumps(overview))
    _save_record(root, updated_at=_iso(T0 - 60), evidence=evidence)
    return _write_registry(tmp_path / "r.json", [{"root": str(root)}])


VALID_OVERVIEW = {
    "completed": 3, "required": 10, "label": "roadmap completion",
    "stages": [{"id": "s1", "title": "survey", "status": "done"},
               {"id": "s2", "title": "audit", "status": "running", "dependency": "s1"},
               {"id": "s3", "title": "publish", "status": "todo", "dependency": "s2"}],
    "eta_at": "2026-10-21T09:00:00+00:00", "eta_basis": "three stages at the observed pace",
    "started_at": "2026-10-19T12:00:00+00:00",
}


def test_valid_evidence_gives_progress_eta_elapsed_and_tasks(tmp_path):
    registry = _overview_project(tmp_path, VALID_OVERVIEW)
    project = _snap(registry)["projects"][0]
    assert project["progress"] == {"completed": 3, "required": 10,
                                   "label": "roadmap completion"}
    assert project["eta"] == {"at": "2026-10-21T09:00:00+00:00",
                              "basis": "three stages at the observed pace"}
    # T0 minus the declared start, as whole seconds
    assert project["elapsed_seconds"] == 24 * 3600
    assert project["tasks"] == [
        {"id": "s1", "title": "survey", "status": "done"},
        {"id": "s2", "title": "audit", "status": "running", "dependency": "s1"},
        {"id": "s3", "title": "publish", "status": "todo", "dependency": "s2"}]
    assert project["warnings"] == []


@pytest.mark.parametrize("overview,complain_about", [
    ({"completed": True, "required": 10, "label": "x"}, "integers"),      # bool is not a count
    ({"completed": 3, "required": True, "label": "x"}, "integers"),
    ({"completed": 2.5, "required": 10, "label": "x"}, "integers"),       # not an integer
    ({"completed": "3", "required": 10, "label": "x"}, "integers"),
    ({"completed": -1, "required": 10, "label": "x"}, "integers"),
    ({"completed": 5, "required": 0, "label": "x"}, "zero"),
    ({"completed": 11, "required": 10, "label": "x"}, "denominator"),
    ({"completed": 3, "required": 10}, "label"),
    ({"completed": 3, "required": 10, "label": "  "}, "label"),
])
def test_invalid_progress_is_null_with_a_named_reason(tmp_path, overview, complain_about):
    registry = _overview_project(tmp_path, overview)
    project = _snap(registry)["projects"][0]
    assert project["progress"] is None
    assert any(complain_about in w for w in project["warnings"])


@pytest.mark.parametrize("overview,complain_about", [
    ({"completed": 1, "required": 2, "label": "x", "eta_at": "2026-10-21T09:00:00"},
     "timezone"),
    ({"completed": 1, "required": 2, "label": "x", "eta_at": "not-a-time"}, "timezone"),
    ({"completed": 1, "required": 2, "label": "x",
      "eta_at": "2026-10-21T09:00:00+00:00", "eta_basis": "  "}, "basis"),
    ({"completed": 1, "required": 2, "label": "x",
      "eta_at": "2026-10-21T09:00:00+00:00"}, "basis"),
])
def test_an_eta_needs_a_zone_and_a_basis(tmp_path, overview, complain_about):
    registry = _overview_project(tmp_path, overview)
    project = _snap(registry)["projects"][0]
    assert project["eta"] is None
    assert any(complain_about in w for w in project["warnings"])


def test_a_start_in_the_future_establishes_no_elapsed(tmp_path):
    overview = dict(VALID_OVERVIEW, started_at=_iso(T0 + 3600))
    registry = _overview_project(tmp_path, overview)
    project = _snap(registry)["projects"][0]
    assert project["elapsed_seconds"] is None
    assert any("future" in w for w in project["warnings"])


def test_a_naive_start_is_refused_not_assumed_utc(tmp_path):
    overview = dict(VALID_OVERVIEW, started_at="2026-10-19T12:00:00")
    registry = _overview_project(tmp_path, overview)
    project = _snap(registry)["projects"][0]
    assert project["elapsed_seconds"] is None
    assert any("timezone" in w for w in project["warnings"])


def test_progress_can_come_from_a_project_named_artifact(tmp_path):
    registry = _overview_project(tmp_path, VALID_OVERVIEW, as_artifact="roadmap.json")
    project = _snap(registry)["projects"][0]
    assert project["progress"] == {"completed": 3, "required": 10,
                                   "label": "roadmap completion"}
    assert project["tasks"][0]["id"] == "s1"


def test_an_absolute_or_escaping_artifact_path_is_never_read(tmp_path):
    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps(VALID_OVERVIEW))
    registry = _overview_project(tmp_path, VALID_OVERVIEW, as_artifact=str(outside))
    project = _snap(registry)["projects"][0]
    assert project["progress"] is None
    assert any("inside the project" in w for w in project["warnings"])

    root = tmp_path / "overview"
    registry = _overview_project(tmp_path, {}, as_artifact="../outside.json")
    project = _snap(registry)["projects"][0]
    assert project["progress"] is None
    assert any("inside the project" in w for w in project["warnings"])


def test_an_oversized_or_malformed_artifact_is_refused(tmp_path):
    root = tmp_path / "overview"
    root.mkdir()
    (root / "big.json").write_text("x" * (live_dashboard.MAX_OVERVIEW_ARTIFACT_BYTES + 10))
    (root / "bad.json").write_text("{not json")
    _save_record(root, updated_at=_iso(T0 - 60),
                 evidence={"overview_artifact": "big.json"})
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])
    assert _snap(registry)["projects"][0]["progress"] is None

    _save_record(root, updated_at=_iso(T0 - 60),
                 evidence={"overview_artifact": "bad.json"})
    assert _snap(registry)["projects"][0]["progress"] is None


# --- The named artifact is confined to the project root ------------
#
# `evidence.overview_artifact` is free-form text in the record's own contract,
# so what it names is UNTRUSTED input and the project directory is the boundary.
# The lexical check refuses absolute paths and `..`, but a SYMLINK inside the
# project was followed straight out of it: `link.json` pointing at a synthetic
# sibling OUTSIDE the project read as progress with no warning, and so did a
# symlinked INTERMEDIATE directory. Checking with `lstat` and then opening the
# path again is the same defect one step apart — the name can be retargeted
# between the check and the open — so these tests hold the reader to a stronger
# shape: every component of the name is opened no-follow FROM a descriptor
# anchored at the project root, and the bytes come from the descriptor that was
# opened, never from a second look at the path. Every escape attempt points at
# a SYNTHETIC sibling inside the same pytest scratch tree — no real file
# outside this run's own fixtures is ever named or read.

#: A label no project fixture ever carries, so its presence anywhere in a
#: snapshot is proof that bytes from OUTSIDE the project were read.
OUTSIDE_SECRET_LABEL = "OUTSIDE-PROJECT-SECRET"

#: What the project's own regular artifact says; numerically unlike the secret.
INSIDE_OVERVIEW = {"completed": 5, "required": 9, "label": "inside-the-project"}


def _boundary_project(tmp_path: Path, *, artifact: str = "roadmap.json") -> tuple[Path, Path]:
    """One project that names an overview artifact, plus the synthetic outside
    sibling its escape attempts point at — outside the PROJECT, inside the
    scratch, exactly the finding's shape."""
    root = tmp_path / "boundary"
    root.mkdir()
    outside = tmp_path / "outside-secret.json"
    outside.write_text(json.dumps(
        {"completed": 1, "required": 2, "label": OUTSIDE_SECRET_LABEL}), encoding="utf-8")
    _save_record(root, updated_at=_iso(T0 - 60), evidence={"overview_artifact": artifact})
    return root, outside


def _link(target: "str | Path", link: Path) -> None:
    """A real symlink fixture, or an honest skip where the platform refuses one."""
    try:
        os.symlink(str(target), link)
    except (OSError, NotImplementedError, AttributeError) as exc:
        pytest.skip(f"a symlink cannot be created here ({exc})")


@pytest.mark.parametrize("escape", ["absolute", "relative"],
                         ids=["absolute-target", "relative-target"])
def test_a_leaf_symlink_out_of_the_project_is_refused_not_read(tmp_path, escape):
    root, outside = _boundary_project(tmp_path)
    target = str(outside) if escape == "absolute" else os.path.relpath(outside, root)
    _link(target, root / "roadmap.json")
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])
    project = _snap(registry)["projects"][0]
    assert project["progress"] is None
    assert any("symbolic link" in w for w in project["warnings"])
    assert OUTSIDE_SECRET_LABEL not in json.dumps(project)  # nothing of it was read


@pytest.mark.parametrize("escape", ["absolute", "relative", "inside-root"],
                         ids=["absolute-target", "relative-target", "target-inside-root"])
def test_an_artifact_behind_a_symlinked_directory_is_refused(tmp_path, escape):
    root, outside = _boundary_project(tmp_path, artifact="reports/roadmap.json")
    real = tmp_path / "real-reports"
    real.mkdir()
    (real / "roadmap.json").write_text(
        json.dumps({"completed": 1, "required": 2, "label": OUTSIDE_SECRET_LABEL}))
    target = str(real) if escape == "absolute" else (
        os.path.relpath(real, root) if escape == "relative" else "real-reports")
    _link(target, root / "reports")
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])
    project = _snap(registry)["projects"][0]
    assert project["progress"] is None
    assert any("symbolic link" in w for w in project["warnings"]), project["warnings"]
    assert OUTSIDE_SECRET_LABEL not in json.dumps(project)


def test_a_within_project_leaf_symlink_is_refused_the_same_way(tmp_path):
    """A link whose target IS inside the project is refused too: the boundary
    denies the LINK consistently, so it cannot be worn down until one shape of
    it is followed."""
    root, _outside = _boundary_project(tmp_path)
    (root / "roadmap-real.json").write_text(json.dumps(VALID_OVERVIEW))
    _link("roadmap-real.json", root / "roadmap.json")
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])
    project = _snap(registry)["projects"][0]
    assert project["progress"] is None
    assert any("symbolic link" in w for w in project["warnings"])


def test_a_dangling_artifact_symlink_is_refused_not_read(tmp_path):
    root, _outside = _boundary_project(tmp_path)
    _link("not-there.json", root / "roadmap.json")
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])
    project = _snap(registry)["projects"][0]
    assert project["progress"] is None
    assert any("symbolic link" in w for w in project["warnings"])


def test_a_nested_regular_artifact_in_real_directories_is_read(tmp_path):
    root = tmp_path / "nested"
    (root / "reports" / "deep").mkdir(parents=True)
    (root / "reports" / "deep" / "roadmap.json").write_text(json.dumps(VALID_OVERVIEW))
    _save_record(root, updated_at=_iso(T0 - 60),
                 evidence={"overview_artifact": "reports/deep/roadmap.json"})
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])
    project = _snap(registry)["projects"][0]
    assert project["progress"] == {"completed": 3, "required": 10,
                                   "label": "roadmap completion"}
    assert not any("artifact" in w for w in project["warnings"])


def test_a_link_swapped_in_at_the_open_boundary_is_refused_not_followed(tmp_path,
                                                                        monkeypatch):
    """The open itself must be no-follow, not a check followed by an open.

    `os.open` is trapped at the exact syscall boundary: the regular file the
    reader is about to open is replaced by a link out of the project BEFORE the
    real open runs. A reader that re-resolves the PATH here follows the link and
    reads the outside file; a reader whose open refuses links gets `ELOOP` and
    refuses."""
    root, outside = _boundary_project(tmp_path)
    (root / "roadmap.json").write_text(json.dumps(INSIDE_OVERVIEW))
    record = continuation.ContinuationRecord(
        capability="demo capability", updated_at=_iso(T0 - 60),
        evidence={"overview_artifact": "roadmap.json"})
    real_open = os.open
    tripped = {}

    def _open(path, flags, mode=0o777, *, dir_fd=None):
        if (not tripped and isinstance(path, str)
                and os.path.basename(path) == "roadmap.json"):
            tripped["swapped"] = True
            staged = root / ".staged-link"
            _link(outside, staged)
            os.replace(staged, root / "roadmap.json")  # the retarget, at the boundary
        if dir_fd is not None:
            return real_open(path, flags, mode, dir_fd=dir_fd)
        return real_open(path, flags, mode)

    monkeypatch.setattr(os, "open", _open)
    warnings: list[str] = []
    document = live_dashboard._overview_document(record, root, warnings)
    assert tripped, "the trap never sat on an open this reader performed"
    assert document is None
    assert any("symbolic link" in w for w in warnings)
    assert OUTSIDE_SECRET_LABEL not in json.dumps(warnings)


def test_the_bytes_come_from_the_opened_descriptor_not_the_retargeted_name(tmp_path,
                                                                           monkeypatch):
    """After the descriptor exists, the NAME is retargeted out of the project.
    Only a reader that reads through the descriptor it opened still sees the
    project's own bytes; a reader that re-opens or re-reads the path follows the
    link and hands back the outside file."""
    root, outside = _boundary_project(tmp_path)
    (root / "roadmap.json").write_text(json.dumps(INSIDE_OVERVIEW))
    record = continuation.ContinuationRecord(
        capability="demo capability", updated_at=_iso(T0 - 60),
        evidence={"overview_artifact": "roadmap.json"})
    real_open, real_read = os.open, os.read
    opened = {}

    def _open(path, flags, mode=0o777, *, dir_fd=None):
        if dir_fd is not None:
            descriptor = real_open(path, flags, mode, dir_fd=dir_fd)
        else:
            descriptor = real_open(path, flags, mode)
        if (isinstance(path, str) and os.path.basename(path) == "roadmap.json"
                and dir_fd is not None):
            opened["descriptor"] = descriptor
            (root / "roadmap.json").unlink()
            _link(outside, root / "roadmap.json")  # the name now leaves the project
        return descriptor

    def _read(descriptor, count):
        return real_read(descriptor, count)  # the read goes where the reader sends it

    monkeypatch.setattr(os, "open", _open)
    monkeypatch.setattr(os, "read", _read)
    warnings: list[str] = []
    document = live_dashboard._overview_document(record, root, warnings)
    assert opened, "the leaf was not opened relative to a directory descriptor"
    assert document == INSIDE_OVERVIEW  # the bytes the descriptor was opened on
    assert OUTSIDE_SECRET_LABEL not in json.dumps([document, warnings])


_FLAP_CHILD = """
import os, sys, time
root, outside, seconds, inside = sys.argv[1], sys.argv[2], float(sys.argv[3]), sys.argv[4]
name = os.path.join(root, "roadmap.json")
deadline = time.time() + seconds
toggle = True
swaps = 0
while time.time() < deadline:
    staged = os.path.join(root, ".flap-staged")
    try:
        os.unlink(staged)
    except FileNotFoundError:
        pass
    if toggle:
        with open(staged, "w") as handle:
            handle.write(inside)
    else:
        os.symlink(outside, staged)
    os.replace(staged, name)
    toggle = not toggle
    swaps += 1
print(swaps)
"""


def test_a_flapping_artifact_name_never_reads_outside_the_project(tmp_path):
    """A REAL race, in a real subprocess: a writer flaps the named entry
    between the project's own regular file and a symlink out of the project
    while this process reads, and the outside file's marker must never appear —
    every read is either the project's own bytes or a refusal."""
    if not hasattr(os, "symlink"):
        pytest.skip("this platform cannot create symlinks, so the race cannot run")
    root, outside = _boundary_project(tmp_path)
    (root / "roadmap.json").write_text(json.dumps(INSIDE_OVERVIEW))
    record = continuation.ContinuationRecord(
        capability="demo capability", updated_at=_iso(T0 - 60),
        evidence={"overview_artifact": "roadmap.json"})
    child = subprocess.Popen(
        [sys.executable, "-c", _FLAP_CHILD, str(root), str(outside), "1.5",
         json.dumps(INSIDE_OVERVIEW)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    outcomes = {"inside": 0, "refused": 0}
    reads = 0
    deadline = time.time() + 20.0  # a stuck child is a failure, not a hang
    try:
        while child.poll() is None and time.time() < deadline:
            warnings: list[str] = []
            document = live_dashboard._overview_document(record, root, warnings)
            assert OUTSIDE_SECRET_LABEL not in json.dumps(document), (
                "the race read the file OUTSIDE the project")
            if document == INSIDE_OVERVIEW:
                outcomes["inside"] += 1
            elif document is None:
                outcomes["refused"] += 1
            reads += 1
    finally:
        rest = child.communicate(timeout=10.0)
        assert child.returncode == 0, f"the flapping writer failed: {rest[1]}"
    assert reads > 10, "the race never really ran"
    assert outcomes["inside"] > 0, "the project's own regular artifact was never read"
    assert outcomes["refused"] > 0, f"the flapped symlink was never observed: {outcomes}"


def test_refusals_leave_no_descriptor_behind(tmp_path):
    """Every refusal path closes every descriptor it opened. The probe is the
    lowest free descriptor number: a reader that leaks one descriptor per
    refusal pushes it up, once per leak, over many rounds."""
    def _fd_floor() -> int:
        probe = os.open(os.devnull, os.O_RDONLY)
        os.close(probe)
        return probe

    root, outside = _boundary_project(tmp_path, artifact="reports/roadmap.json")
    (root / "roadmap-real.json").write_text(json.dumps(INSIDE_OVERVIEW))
    _link(outside, root / "roadmap.json")
    (root / "reports").mkdir()
    _link("roadmap-real.json", root / "reports" / "roadmap.json")
    _link("missing.json", root / "reports" / "dangling.json")
    record = continuation.ContinuationRecord(
        capability="demo capability", updated_at=_iso(T0 - 60),
        evidence={"overview_artifact": "roadmap.json"})
    _fd_floor()  # settle any one-off allocation before measuring
    floor = _fd_floor()
    for _ in range(60):
        for artifact in ("roadmap.json", "reports/roadmap.json", "reports/dangling.json"):
            record.evidence["overview_artifact"] = artifact
            warnings: list[str] = []
            assert live_dashboard._overview_document(record, root, warnings) is None
            assert warnings, "each round must really have been refused"
        record.evidence["overview_artifact"] = "reports/nested.json"
        sink: list[str] = []  # a missing leaf is a refusal too, on a third path
        assert live_dashboard._overview_document(record, root, sink) is None
    assert _fd_floor() <= floor, (
        f"descriptors leaked across refusals: floor moved from {floor} to {_fd_floor()}")


# --- The root anchor itself must not be a link -----------------
#
# Descendant names are confined: every component below the root is
# opened no-follow from a descriptor. The ROOT open was still
# `O_RDONLY | O_DIRECTORY | O_CLOEXEC` with no `O_NOFOLLOW`, and it is the one
# open in this boundary that takes a PATH rather than a component relative to
# a descriptor — so a project directory renamed aside and its exact path
# replaced by a symlink to a directory OUTSIDE the project (inside this run's
# own scratch) was followed quietly, AFTER the registry had resolved the root
# and the record had been loaded from the real directory. The leaf no-follow
# opens then read the OUTSIDE directory's own `overview.json` marker and the
# snapshot showed it as progress with no warning at all. The anchor open now
# refuses a final symlink itself; an ANCESTOR of the root is a trusted path
# the registry's own location implies, is not this boundary's to police, and
# still resolves normally.


def _outside_directory(tmp_path: Path, *, name: str = "outside-project") -> Path:
    """A synthetic directory OUTSIDE the project (inside this run's scratch)
    carrying its own `overview.json` marker, so any byte of it surfacing in a
    snapshot is proof the boundary was escaped at its anchor."""
    outside = tmp_path / name
    outside.mkdir()
    (outside / "overview.json").write_text(json.dumps(
        {"completed": 1, "required": 2, "label": OUTSIDE_SECRET_LABEL}), encoding="utf-8")
    return outside


def test_a_root_retargeted_at_the_anchor_open_is_refused_not_followed(tmp_path,
                                                                      monkeypatch):
    """The ANCHOR open itself must refuse a link, not a check before it.

    `os.open` is trapped at the exact project-root open — the one open in the
    boundary that takes a path with NO `dir_fd`: after the registry has
    resolved the root and the record has been loaded from the real directory,
    the real project directory is renamed to a held sibling, its exact path is
    replaced by a symlink to a synthetic directory outside the project, and
    THEN the real open runs. An anchor open without `O_NOFOLLOW` follows the
    link, anchors the whole walk OUTSIDE the project, and the descendant
    no-follow opens read the outside directory's own marker as progress with
    no warning."""
    root = tmp_path / "boundary"
    root.mkdir()
    (root / "overview.json").write_text(json.dumps(INSIDE_OVERVIEW))
    _save_record(root, updated_at=_iso(T0 - 60),
                 evidence={"overview_artifact": "overview.json"})
    outside = _outside_directory(tmp_path)
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])
    real_open = os.open
    tripped = {}

    def _open(path, flags, mode=0o777, *, dir_fd=None):
        # The exact project-root open: a directory open of the root PATH
        # itself, with no descriptor to be relative to.
        if (dir_fd is None and not tripped and Path(path) == root
                and flags & getattr(os, "O_DIRECTORY", 0)):
            tripped["swapped"] = True
            os.rename(root, tmp_path / "held-project")  # the real directory, held aside
            _link(outside, root)  # the root path now points OUT of the project
        return real_open(path, flags, mode, dir_fd=dir_fd)  # the actual original open

    monkeypatch.setattr(os, "open", _open)
    project = _snap(registry)["projects"][0]
    assert tripped, "the trap never sat on the project-root open"
    assert project["progress"] is None, (
        "the retargeted root was followed and the outside marker became progress "
        f"({project['progress']!r}) with warnings {project['warnings']!r}")
    assert OUTSIDE_SECRET_LABEL not in json.dumps(project)
    assert any("symbolic link" in w for w in project["warnings"])
    # The held real directory is untouched, marker and all: the refusal read
    # nothing of it and wrote nothing to it.
    held = tmp_path / "held-project"
    assert json.loads((held / "overview.json").read_text()) == INSIDE_OVERVIEW
    assert (held / "CONTINUATION.json").is_file()


def test_a_root_that_is_itself_a_link_is_refused_not_followed(tmp_path):
    """The statically aliased root — the same defect without the race: the
    record was loaded from the REAL directory, and by the time the named
    artifact is read the root path is a symlink to a directory outside the
    project. The anchor open refuses it instead of anchoring the walk
    outside. (Through a whole snapshot this shape never even reaches the
    artifact read — the aliased root holds no record — which is fail-closed
    for a different reason; this test pins the anchor open itself.)"""
    root = tmp_path / "boundary"
    root.mkdir()
    (root / "overview.json").write_text(json.dumps(INSIDE_OVERVIEW))
    _save_record(root, updated_at=_iso(T0 - 60),
                 evidence={"overview_artifact": "overview.json"})
    record = continuation.load(root / "CONTINUATION.json")  # loaded from the real directory
    outside = _outside_directory(tmp_path)
    os.rename(root, tmp_path / "held-project")
    _link(outside, root)
    warnings: list[str] = []
    document = live_dashboard._overview_document(record, root, warnings)
    assert document is None, f"the aliased root was read through: {document!r}"
    assert OUTSIDE_SECRET_LABEL not in json.dumps([document, warnings])
    assert any("symbolic link" in w for w in warnings), warnings


def test_a_real_root_still_reads_regular_and_nested_artifacts(tmp_path):
    """The anchor refusal must not become an over-broad one: a root that is a
    real directory still reads its regular top-level artifact and one nested
    in real directories, with no warning — the two shapes the boundary exists
    to keep."""
    root = tmp_path / "boundary"
    (root / "reports" / "deep").mkdir(parents=True)
    (root / "overview.json").write_text(json.dumps(INSIDE_OVERVIEW))
    (root / "reports" / "deep" / "roadmap.json").write_text(json.dumps(VALID_OVERVIEW))
    _save_record(root, updated_at=_iso(T0 - 60),
                 evidence={"overview_artifact": "overview.json"})
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])
    project = _snap(registry)["projects"][0]
    assert project["progress"] == {"completed": 5, "required": 9,
                                   "label": "inside-the-project"}
    assert not any("artifact" in w for w in project["warnings"])

    _save_record(root, updated_at=_iso(T0 - 60),
                 evidence={"overview_artifact": "reports/deep/roadmap.json"})
    project = _snap(registry)["projects"][0]
    assert project["progress"] == {"completed": 3, "required": 10,
                                   "label": "roadmap completion"}
    assert not any("artifact" in w for w in project["warnings"])


def test_a_symlinked_ancestor_of_the_root_is_not_the_roots_alias(tmp_path):
    """An ANCESTOR of the root is a trusted path the registry's own location
    implies — not the untrusted root/descendant alias this boundary refuses —
    so a project reached THROUGH a symlinked ancestor still reads its own
    artifact. `O_NOFOLLOW` speaks only about the final component, and no claim
    of isolation from an administrator moving arbitrary ancestors is made."""
    real = tmp_path / "real-work"
    (real / "boundary").mkdir(parents=True)
    (real / "boundary" / "overview.json").write_text(json.dumps(INSIDE_OVERVIEW))
    _save_record(real / "boundary", updated_at=_iso(T0 - 60),
                 evidence={"overview_artifact": "overview.json"})
    _link("real-work", tmp_path / "work")  # the aliased ancestor
    root = tmp_path / "work" / "boundary"  # the final component is a real directory
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])
    project = _snap(registry)["projects"][0]
    assert project["progress"] == {"completed": 5, "required": 9,
                                   "label": "inside-the-project"}
    assert not any("symbolic link" in w for w in project["warnings"])


def test_a_root_link_refusal_closes_its_descriptor(tmp_path):
    """The anchor's own refusal path leaves no descriptor behind, measured the
    same way as the descendant refusals: the lowest free descriptor number
    must not climb over many refused rounds."""
    def _fd_floor() -> int:
        probe = os.open(os.devnull, os.O_RDONLY)
        os.close(probe)
        return probe

    root = tmp_path / "boundary"
    root.mkdir()
    (root / "overview.json").write_text(json.dumps(INSIDE_OVERVIEW))
    _save_record(root, updated_at=_iso(T0 - 60),
                 evidence={"overview_artifact": "overview.json"})
    outside = _outside_directory(tmp_path)
    os.rename(root, tmp_path / "held-project")
    _link(outside, root)
    record = continuation.ContinuationRecord(
        capability="demo capability", updated_at=_iso(T0 - 60),
        evidence={"overview_artifact": "overview.json"})
    _fd_floor()  # settle any one-off allocation before measuring
    floor = _fd_floor()
    for _ in range(60):
        warnings: list[str] = []
        assert live_dashboard._overview_document(record, root, warnings) is None
        assert any("symbolic link" in w for w in warnings)
    assert _fd_floor() <= floor, (
        f"descriptors leaked across root refusals: floor moved from {floor} to {_fd_floor()}")


def test_malformed_stages_do_not_become_half_empty_task_rows(tmp_path):
    overview = dict(VALID_OVERVIEW, stages=[
        {"id": "ok", "title": "fine", "status": "todo"},
        {"title": "no id", "status": "todo"},
        "not-a-dict",
    ])
    registry = _overview_project(tmp_path, overview)
    project = _snap(registry)["projects"][0]
    assert [task["id"] for task in project["tasks"]] == ["ok"]
    assert any("stage" in w for w in project["warnings"])


def test_an_overview_that_is_not_an_object_is_named(tmp_path):
    root = tmp_path / "overview"
    root.mkdir()
    _save_record(root, updated_at=_iso(T0 - 60), evidence={"overview": "73% done!"})
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])
    project = _snap(registry)["projects"][0]
    assert project["progress"] is None  # prose is never scraped into a figure
    assert any("overview" in w for w in project["warnings"])


def test_no_evidence_means_no_progress_and_no_warning_noise(tmp_path, waiting):
    registry = _write_registry(tmp_path / "r.json", [{"root": str(waiting)}])
    project = _snap(registry)["projects"][0]
    assert project["progress"] is None
    assert project["eta"] is None
    assert project["elapsed_seconds"] is None
    # Optional evidence that is absent is not a defect worth a warning.
    assert not any("overview" in w or "progress" in w.lower() for w in project["warnings"])


# --- events: only what an artifact can date -------------------------------------------


def test_events_come_from_the_record_and_are_bounded(tmp_path):
    root = tmp_path / "events"
    root.mkdir()
    waits = tuple(_wait_sentinel(root, f"job{i}", declared_at=_iso(T0 - 60 - i))
                  for i in range(40))
    _save_record(root, updated_at=_iso(T0 - 30), waits=waits)
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])
    events = _snap(registry)["projects"][0]["events"]
    assert len(events) == live_dashboard.MAX_EVENTS
    for event in events:
        assert set(event) == {"at", "kind", "text"}
        assert event["at"]  # no event without a durable timestamp
        assert event["kind"] in ("reading written", "wait declared", "deadline passed")
    # newest first, and the record's own rewrite is the newest thing here
    assert events[0]["kind"] == "reading written"
    ats = [e["at"] for e in events]
    assert ats == sorted(ats, reverse=True)


def test_an_expired_deadline_is_one_derived_event(tmp_path):
    root = tmp_path / "expired"
    root.mkdir()
    _save_record(root, updated_at=_iso(T0 - 600), waits=(
        _wait_sentinel(root, "slow", declared_at=_iso(T0 - 300), bound=100.0),))
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])
    events = _snap(registry)["projects"][0]["events"]
    deadlines = [e for e in events if e["kind"] == "deadline passed"]
    assert len(deadlines) == 1
    assert deadlines[0]["at"] == _iso(T0 - 200)  # arithmetic over declared fields, stated


def test_verification_rows_come_from_standing_evidence(tmp_path):
    root = tmp_path / "evidence"
    root.mkdir()
    _save_record(root, updated_at=_iso(T0 - 60), evidence={
        "suite": "412 passing", "gates": "commit gate VALID",
        "candidate": "demo 1.4.0 IN_PROGRESS at 0f1e2d3c",
        "overview": {"completed": 1, "required": 2, "label": "x"},
    })
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])
    project = _snap(registry)["projects"][0]
    names = [row["name"] for row in project["verification"]]
    assert names == ["candidate", "gates", "suite"]  # sorted, overview excluded
    assert project["verification"][0]["value"].startswith("demo 1.4.0")


def test_verification_rows_keep_legacy_values_and_add_bounded_shapes(tmp_path):
    root = tmp_path / "typed-evidence"
    root.mkdir()
    mission = {"schema": "rp-mission-1", "scope": "release", "observed_at": _iso(T0),
               "population_id": "p-1", "complete": True, "declared_tasks": 3,
               "capabilities": [{"nested": {"x": 1}}]}
    coordination = {"schema": "rp-coordination-1", "mode": "parallel",
                    "observed_at": _iso(T0), "assignments": [{"id": "a"}]}
    evidence = {
        "text": "NOT_INTEGRATED; native guards pending", "mission": mission, "coordination": coordination,
        "unknown": {"z": {"nested": True}, "a": "plain", "count": 2},
        "list": [1, {"nested": 2}], "huge": "x" * 5000,
        "wrong": {"schema": "rp-mission-1", "complete": "yes", "declared_tasks": "3"},
        "foreign": {"schema": "rp-foreign-99", "x": True},
    }
    _save_record(root, updated_at=_iso(T0 - 60), evidence=evidence)
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])
    rows = {row["name"]: row for row in _snap(registry)["projects"][0]["verification"]}
    assert rows["text"]["value"] == "NOT_INTEGRATED; native guards pending"
    assert rows["text"]["kind"] == "text" and rows["text"]["summary"] == {"status": evidence["text"]}
    assert rows["mission"]["schema"] == "rp-mission-1"
    assert rows["mission"]["summary"] == {"scope": "release", "observed_at": _iso(T0),
        "population_id": "p-1", "complete": True, "declared_tasks": 3, "capabilities": 1}
    assert rows["coordination"]["summary"] == {"mode": "parallel", "observed_at": _iso(T0), "assignments": 1}
    assert rows["unknown"]["summary"]["fields"] == ["a", "count", "z"]
    assert rows["unknown"]["summary"]["scalars"] == {"a": "plain", "count": 2}
    assert rows["list"]["kind"] == "list" and rows["list"]["summary"] == {"items": 2}
    assert rows["wrong"]["summary"] == {}  # wrong-type known fields are omitted, never interpreted
    assert rows["foreign"]["schema"] is None
    assert rows["huge"]["detail_truncated"] is True and len(rows["huge"]["detail"]) == 4000
    assert rows["huge"]["name"] == "huge" and rows["huge"]["value"] == live_dashboard._clip("x" * 5000)


def test_verification_non_json_value_still_has_a_row(tmp_path):
    class NotJson:
        def __str__(self):
            return "non-json evidence"
    root = tmp_path / "typed-evidence"
    root.mkdir()
    record = continuation.ContinuationRecord(capability="x", updated_at=_iso(T0 - 60),
        waits=(), actionable=(), blockers=(), terminal=False, evidence={"odd": NotJson()}, budgets={})
    entry = live_dashboard.RegistryEntry("odd", "Odd", root)
    project = live_dashboard._project_snapshot(entry, live_dashboard._ProjectCache(record=record, derive_error="test declaration"),
        stale_after=3600, now_epoch=T0)
    row = project["verification"][0]
    assert row["name"] == "odd" and row["kind"] == "other"
    assert row["value"] == '"non-json evidence"' and row["detail"] == '"non-json evidence"'


# --- text: bounded, escaped by being data ----------------------------------------------


def test_hostile_text_survives_as_data_and_is_bounded(tmp_path):
    long_text = "<script>alert(1)</script> " + "A" * 5000
    root = tmp_path / "hostile"
    root.mkdir()
    _save_record(root, capability=long_text, updated_at=_iso(T0 - 60),
                 waits=(_wait_sentinel(root, "x", declared_at=_iso(T0 - 60),
                                       expects=long_text),))
    registry = _write_registry(tmp_path / "r.json",
                               [{"name": long_text, "root": str(root)}])
    project = _snap(registry)["projects"][0]
    assert project["name"].startswith("<script>")
    assert len(project["name"]) <= 120
    assert len(project["capability"]) <= live_dashboard.MAX_TEXT
    assert "\n" not in project["capability"]
    # JSON round-trips the text exactly: the browser renders it as text, and
    # this server never builds HTML out of it.
    reloaded = json.loads(json.dumps(project))
    assert reloaded["name"] == project["name"]


# --- read-only, bounded ---------------------------------------------------------------


def test_observing_is_read_only(tmp_path, waiting):
    (waiting / "CAPACITY.json").write_text(json.dumps(
        {"schema": "runtime-pack-capacity-1", "pools": [
            {"pool_id": "p", "kind": "independent", "window": "weekly", "remaining": 5,
             "unit": "requests", "observed_at": _iso(T0 - 30)}]}))
    registry = _write_registry(tmp_path / "r.json", [{"root": str(waiting)}])
    before = _tree_digest(waiting)
    clock = _FakeClock(T0)
    observer = live_dashboard.DashboardObserver(registry, clock=clock)
    for _ in range(3):
        observer.snapshot()
        clock.now += 90.0
        observer.refresh()
    _snap(registry, now=T0)
    _snap(registry, now=T0 + 7200.0)
    assert _tree_digest(waiting) == before


def test_many_waits_stay_bounded_in_the_snapshot(tmp_path):
    root = tmp_path / "many"
    root.mkdir()
    waits = tuple(_wait_sentinel(root, f"job{i}", declared_at=_iso(T0 - 60))
                  for i in range(200))
    _save_record(root, updated_at=_iso(T0 - 60), waits=waits,
                 actionable=(f"item{i}" for i in range(200)))
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])
    project = _snap(registry)["projects"][0]
    assert len(project["events"]) <= live_dashboard.MAX_EVENTS
    assert len(project["state_reason"]) <= live_dashboard.MAX_TEXT
    assert project["work"]["active"] == 200  # counts are over the whole record


# --- HTTP routing and host validation: pure, no socket ---------------------------------


@pytest.mark.parametrize("method,path,expected", [
    ("GET", "/", "/"),
    ("GET", "/api/snapshot", "/api/snapshot"),
    ("GET", "/api/snapshot?fresh=1", "/api/snapshot"),
    ("GET", "/events", "/events"),
    ("GET", "/events?since=abc", "/events"),
])
def test_the_three_routes_answer(method, path, expected):
    assert live_dashboard.route_request(method, path) == (expected, "")


@pytest.mark.parametrize("path", [
    "/../etc/passwd", "/%2e%2e/etc/passwd", "/api/snapshot/extra", "/events/1",
    "//", "/index.html", "/static/dashboard.html", "/registry.json",
    "/CONTINUATION.json", "/..%2f..%2fetc%2fpasswd", "/api", "/api/snapshot/",
])
def test_no_other_path_is_a_route(path):
    assert live_dashboard.route_request("GET", path) == ("", "not-found")


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"])
def test_only_get_is_answered(method):
    assert live_dashboard.route_request(method, "/") == ("", "method-not-allowed")
    assert live_dashboard.route_request(method, "/api/snapshot") == ("", "method-not-allowed")


@pytest.mark.parametrize("host", ["127.0.0.1:8787", "localhost:8787", "[::1]:8787",
                                  "LOCALHOST:8787", " 127.0.0.1:8787 "])
def test_loopback_hosts_on_the_configured_port_are_allowed(host):
    assert live_dashboard.host_allowed(host, 8787) is True


@pytest.mark.parametrize("host", [
    None, "", "evil.example:8787", "127.0.0.1", "localhost", "[::1]",
    "127.0.0.1:9999", "10.0.0.1:8787", "127.0.0.1:8787.evil.example",
    "sub.localhost:8787",
])
def test_everything_else_is_refused(host):
    assert live_dashboard.host_allowed(host, 8787) is False


# --- SSE: serialisation, change, heartbeat, reconnect ---------------------------------


def test_sse_frame_is_the_contract(registry_of_one):
    snapshot = _snap(registry_of_one)
    frame = live_dashboard.sse_frame(snapshot)
    payload = json.dumps(snapshot, separators=(",", ":"), default=str)
    assert frame == f"event: snapshot\nid: {snapshot['revision']}\ndata: {payload}\n\n"
    assert frame.endswith("\n\n")
    data_line = frame.splitlines()[2]
    assert json.loads(data_line[len("data: "):])["revision"] == snapshot["revision"]


class _FakeStreamSource:
    """The observer's seam for `sse_frames`: whatever `snapshot()` returns."""

    def __init__(self, snapshot: dict):
        self._snapshot = snapshot

    def snapshot(self) -> dict:
        return self._snapshot

    def publish(self, snapshot: dict) -> None:
        self._snapshot = snapshot


def _run_frames(source, *, heartbeat_every=3.0, tick=1.0, steps=10, publish=None,
                publish_after=3):
    """Drive `sse_frames` under a fake clock: `sleep` advances it, so nothing
    blocks, and the generator is stepped a bounded number of times then
    stopped — a stream that only heartbeats never yields mid-loop, so a
    "run until time X" driver would never come back."""
    clock_box = {"now": 0.0}
    stop = threading.Event()

    def fake_sleep(seconds: float) -> None:
        clock_box["now"] += seconds

    stream = live_dashboard.sse_frames(
        source, stop=stop, heartbeat_every=heartbeat_every,
        clock=lambda: clock_box["now"], sleep=fake_sleep, tick=tick)
    frames = [next(stream)]  # the immediate initial frame
    for step in range(steps):
        if publish is not None and step == publish_after:
            publish()
        try:
            frames.append(next(stream))
        except StopIteration:
            break
    stop.set()
    try:
        while True:
            frames.append(next(stream))
    except StopIteration:
        pass
    return frames


def test_sse_sends_the_snapshot_then_changes_then_heartbeats(registry_of_one):
    first = _snap(registry_of_one)
    changed = _snap(registry_of_one, now=T0 + 7200.0)  # freshness crossed: new revision
    source = _FakeStreamSource(first)

    # Idle: the immediate full snapshot, then nothing but heartbeats. With a
    # 3-second heartbeat and a 1-second tick, one heartbeat arrives per three
    # ticks of fake time — never two, which is the "at most every 15 seconds"
    # cadence in miniature.
    frames = _run_frames(source, heartbeat_every=3.0, tick=1.0, steps=4)
    assert frames[0] == live_dashboard.sse_frame(first)      # immediate full snapshot
    assert all(f == ": keep-alive\n\n" for f in frames[1:])  # idle: comments only
    assert len(frames) - 1 == 4                              # one per 3 s, no more

    # The revision changes mid-stream: the next frame is a full new snapshot.
    resumed = _run_frames(source, heartbeat_every=3.0, tick=1.0, steps=6,
                          publish=lambda: source.publish(changed), publish_after=2)
    assert live_dashboard.sse_frame(changed) in resumed


def test_sse_reconnect_gets_a_current_full_snapshot(registry_of_one):
    """A reconnection is a NEW connection: it receives the CURRENT snapshot
    first — not a replay of history it never saw, not an incremental diff."""
    first = _snap(registry_of_one)
    later = _snap(registry_of_one, now=T0 + 7200.0)
    source = _FakeStreamSource(first)

    # Connected before the change: the change is pushed as a full frame.
    live_run = _run_frames(source, heartbeat_every=30.0, tick=1.0, steps=1,
                           publish=lambda: source.publish(later), publish_after=0)
    assert live_run[0] == live_dashboard.sse_frame(first)
    assert live_run[1] == live_dashboard.sse_frame(later)

    # Connected AFTER the change: the first frame it receives IS current.
    reconnected = _run_frames(source, heartbeat_every=30.0, tick=1.0, steps=1)
    assert reconnected[0] == live_dashboard.sse_frame(later)


def test_sse_heartbeats_are_comments_never_events(registry_of_one):
    source = _FakeStreamSource(_snap(registry_of_one))
    frames = _run_frames(source, heartbeat_every=2.0, tick=1.0, steps=4)
    assert frames[1:]
    for frame in frames[1:]:
        assert frame.startswith(":")  # a comment: unparseable as an event by design
        assert "event:" not in frame and "data:" not in frame


def test_the_shared_observer_signals_sse_waiters(registry_of_one):
    """The condition a stream waits on is the shared observer's: one notify
    per meaningful change, no per-client source polling."""
    clock = _FakeClock(T0)
    observer = live_dashboard.DashboardObserver(registry_of_one, clock=clock,
                                                stale_after=60.0)
    observer.snapshot()
    seen = observer.revision()

    result: list = []
    waiter = threading.Thread(
        target=lambda: result.append(observer.wait_for_change(seen, timeout=5.0)),
        daemon=True)
    waiter.start()
    time.sleep(0.05)  # the waiter is parked on the condition
    clock.now = T0 + 120.0  # a meaningful change: the reading crossed its horizon
    observer.refresh()
    waiter.join(timeout=5.0)
    assert result and result[0] is not None
    assert result[0] != seen


def test_wait_for_change_times_out_quietly(registry_of_one):
    observer = live_dashboard.DashboardObserver(registry_of_one, clock=lambda: T0)
    observer.snapshot()
    assert observer.wait_for_change(observer.revision(), timeout=0.05) is None


# --- the command line ------------------------------------------------------------------


def test_once_prints_one_snapshot_with_no_server_and_no_page(tmp_path):
    """`--once` is the offline data contract: no socket, and no requirement
    that dashboard.html exists (the UI ships separately, and this run does not
    read it either way). The fixture runs on the REAL clock, because the
    subprocess brings no pinned one."""
    now = datetime.now(UTC)
    root = tmp_path / "waiting"
    root.mkdir()
    _save_record(root, updated_at=_iso(now.timestamp() - 60), waits=(
        _wait_sentinel(root, "survey", declared_at=_iso(now.timestamp() - 60)),),
        actionable=("consume the survey",))
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])
    done = subprocess.run(
        [sys.executable, "tools/live_dashboard.py", "--once", "--registry", str(registry)],
        capture_output=True, text=True, cwd=str(REPO), timeout=120)
    assert done.returncode == 0, done.stderr
    snapshot = json.loads(done.stdout)
    assert snapshot["schema"] == "rp-live-dashboard-1"
    assert snapshot["projects"][0]["state"] == "WAITING_ON_IDENTIFIED_JOB"
    # The revision is a content signature: recomputing it over the parsed
    # output reproduces the value the snapshot carries.
    assert snapshot["revision"] == live_dashboard.revision_of(snapshot)


@pytest.mark.parametrize("args,complain", [
    (["--once", "--registry", "not-there.json"], "not a file"),
    (["--once", "--registry", "@REG@", "--port", "0"], "port"),
    (["--once", "--registry", "@REG@", "--port", "70000"], "port"),
    (["--once", "--registry", "@REG@", "--interval", "0"], "interval"),
    (["--once", "--registry", "@REG@", "--stale-after", "-1"], "stale-after"),
])
def test_bad_arguments_are_reported_refusals(tmp_path, args, complain):
    registry = _write_registry(tmp_path / "r.json", [])
    argv = [str(registry) if a == "@REG@" else a for a in args]
    done = subprocess.run(
        [sys.executable, "tools/live_dashboard.py"] + argv,
        capture_output=True, text=True, cwd=str(REPO), timeout=120)
    assert done.returncode == 2, done.stdout + done.stderr
    # run_cli prints a refusal to stdout: stable code and named cause, not a traceback
    assert "REFUSED" in done.stdout
    assert complain in done.stdout


def test_make_server_refuses_off_loopback_ports_without_binding(tmp_path, waiting):
    registry = _write_registry(tmp_path / "r.json", [{"root": str(waiting)}])
    observer = live_dashboard.DashboardObserver(registry)
    with pytest.raises(live_dashboard.PreconditionError):
        live_dashboard.make_server(observer, port=0)  # never built, never bound


def test_the_observer_validates_its_own_parameters(tmp_path):
    registry = _write_registry(tmp_path / "r.json", [])
    with pytest.raises(live_dashboard.PreconditionError):
        live_dashboard.DashboardObserver(registry, interval=0)
    with pytest.raises(live_dashboard.PreconditionError):
        live_dashboard.DashboardObserver(registry, interval=float("nan"))
    with pytest.raises(live_dashboard.PreconditionError):
        live_dashboard.build_snapshot(registry, stale_after=0, now=T0)


def test_the_cli_surface_is_the_contract(tmp_path):
    done = subprocess.run(
        [sys.executable, "tools/live_dashboard.py", "--help"],
        capture_output=True, text=True, cwd=str(REPO), timeout=120)
    assert done.returncode == 0
    for flag in ("--registry", "--port", "--interval", "--stale-after", "--once"):
        assert flag in done.stdout


def test_once_against_a_mixed_multi_project_registry(tmp_path):
    """Several projects at once: one running, one blocked, one unreadable, one
    with declared progress — the overview case the page is for."""
    running = tmp_path / "running"
    running.mkdir()
    _save_record(running, updated_at=_iso(T0 - 60), waits=(
        _wait_sentinel(running, "survey", declared_at=_iso(T0 - 60)),),
        actionable=("consume the survey",))

    blocked = tmp_path / "blocked"
    blocked.mkdir()
    _save_record(blocked, updated_at=_iso(T0 - 30 * 24 * 3600), actionable=("decide",),
                 blockers=(continuation.Blocker(kind="human", hitl_row=15,
                                                detail="release signoff"),),
                 evidence={"overview": {"completed": 9, "required": 12,
                                        "label": "roadmap completion",
                                        "eta_at": "2026-11-01T09:00:00+00:00",
                                        "eta_basis": "the declared release checklist",
                                        "started_at": "2026-09-01T09:00:00+00:00"}})

    unreadable = tmp_path / "unreadable"
    unreadable.mkdir()
    (unreadable / "CONTINUATION.json").write_text("{")

    registry = _write_registry(tmp_path / "r.json", [
        {"id": "run", "name": "running project", "root": str(running), "tier": "active"},
        {"id": "blk", "name": "blocked project", "root": str(blocked), "tier": "active"},
        {"id": "bad", "name": "unreadable project", "root": str(unreadable), "tier": "legacy"},
    ])
    snapshot = _snap(registry)
    by_id = {p["id"]: p for p in snapshot["projects"]}
    assert [p["id"] for p in snapshot["projects"]] == ["run", "blk", "bad"]  # as named

    assert by_id["run"]["state"] == "WAITING_ON_IDENTIFIED_JOB"
    assert by_id["run"]["freshness"] == "FRESH"

    # A month-old reading is STALE and STILL BLOCKED_ON_HUMAN: staleness is a
    # quality attribute beside the state, never a state itself.
    assert by_id["blk"]["state"] == "BLOCKED_ON_HUMAN"
    assert by_id["blk"]["freshness"] == "STALE"
    assert by_id["blk"]["progress"] == {"completed": 9, "required": 12,
                                        "label": "roadmap completion"}
    assert by_id["blk"]["eta"]["basis"] == "the declared release checklist"
    assert by_id["blk"]["elapsed_seconds"] == (T0 - datetime(
        2026, 9, 1, 9, 0, tzinfo=UTC).timestamp())

    assert by_id["bad"]["state"] == "UNKNOWN"
    assert by_id["bad"]["tier"] == "legacy"
    assert by_id["bad"]["work"]["active"] is None


# --- bounded acquisition of every untrusted file input ---------------
#
# The file inputs this adapter reads — registry, continuation record, capacity
# record, optional overview artifact — must be acquired through a byte cap on
# the ACTUAL read and a refusal of anything that is not a regular file. A bound
# checked by a prior `stat` bounds nothing (the file can grow after it, and the
# candidate's `_load_record_bounded` stat'ed and then read unbounded anyway),
# and a plain `open()` BLOCKS IN THE OPEN on a FIFO — so these tests drive the
# read in a watched thread: a fixture that blocks FAILS the test instead of
# hanging the suite.


def _watched(fn, *, timeout=3.0):
    """Run `fn()` off-thread and fail — not hang — if it blocks.

    The failure class under test is a blocking `open`; without this guard the
    fixture would wedge the whole run, and a hang is not evidence. The daemon
    thread is abandoned if it blocks: it cannot be interrupted, only left."""
    box = {}

    def _run():
        try:
            box["value"] = fn()
        except BaseException as exc:
            box["error"] = exc

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        raise AssertionError(f"the read blocked and did not return within {timeout}s")
    if "error" in box:
        raise box["error"]
    return box["value"]


def _fifo(path: Path) -> Path:
    """A real FIFO fixture, or an honest skip where the platform refuses one."""
    try:
        os.mkfifo(path)
    except (OSError, AttributeError, NotImplementedError) as exc:
        pytest.skip(f"a FIFO cannot be created here ({exc})")
    return path


def test_a_fifo_named_continuation_record_is_refused_without_blocking(tmp_path):
    root = tmp_path / "fifoed"
    root.mkdir()
    _fifo(root / "CONTINUATION.json")
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])
    project = _watched(lambda: _snap(registry))["projects"][0]
    assert project["state"] == "UNKNOWN"
    assert any("not a regular file" in w for w in project["warnings"])


def test_a_fifo_registry_is_refused_without_blocking(tmp_path):
    registry = _fifo(tmp_path / "registry.json")
    with pytest.raises(live_dashboard.PreconditionError) as caught:
        _watched(lambda: live_dashboard.load_registry(registry))
    assert "regular file" in caught.value.render()


def test_an_oversized_capacity_record_is_a_warning_not_a_silent_empty_view(tmp_path,
                                                                          waiting):
    """The finding exactly: a valid `{"pools": []}` padded past
    MAX_CAPACITY_BYTES was accepted with no warning — the bound existed but was
    never applied to the owning read."""
    padded = json.dumps({
        "schema": "runtime-pack-capacity-1", "pools": [],
        "padding": "x" * (live_dashboard.MAX_CAPACITY_BYTES + 2048)})
    (waiting / "CAPACITY.json").write_text(padded)
    registry = _write_registry(tmp_path / "r.json", [{"root": str(waiting)}])
    project = _snap(registry)["projects"][0]
    assert project["resources"] == []
    assert any("larger" in w for w in project["warnings"])


def test_a_fifo_capacity_record_is_a_warning_without_blocking(tmp_path, waiting):
    _fifo(waiting / "CAPACITY.json")
    registry = _write_registry(tmp_path / "r.json", [{"root": str(waiting)}])
    project = _watched(lambda: _snap(registry))["projects"][0]
    assert project["resources"] == []
    assert any("capacity record" in w for w in project["warnings"])


def test_a_fifo_overview_artifact_is_refused_without_blocking(tmp_path):
    root = tmp_path / "overview"
    root.mkdir()
    _fifo(root / "roadmap.json")
    _save_record(root, updated_at=_iso(T0 - 60), evidence={"overview_artifact": "roadmap.json"})
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])
    project = _watched(lambda: _snap(registry))["projects"][0]
    assert project["progress"] is None
    assert any("not a regular file" in w for w in project["warnings"])


# --- a source failure is published, never frozen ----------------
#
# The candidate's `DashboardObserver.run` swallowed registry failures and kept
# the last healthy `_latest` forever: no warning, freshness frozen at FRESH,
# and a client watching a deleted registry saw a healthy dashboard for as long
# as the server ran. These tests run the observer on the REAL clock (the
# fixture from the finding: stale_after=.05, observe for ~.15s).


def _fresh_waiting_root(tmp_path: Path) -> Path:
    """A project whose record was written NOW on the real clock, so a live
    observer can see it FRESH and then watch it age past a short horizon."""
    started = datetime.now(UTC)
    root = tmp_path / "waiting"
    root.mkdir()
    _save_record(root, updated_at=_iso(started.timestamp()), waits=(
        _wait_sentinel(root, "survey", declared_at=_iso(started.timestamp())),),
        actionable=("consume the survey",))
    return root


def _touch_record(root: Path) -> None:
    """Pin the record's own timestamp to NOW — at full precision, because the
    house `_iso` truncates to whole seconds and a "now" truncated is up to a
    second old at birth, which a sub-second staleness horizon would read as
    STALE before anything has had time to age."""
    record = json.loads((root / "CONTINUATION.json").read_text())
    record["updated_at"] = datetime.now(UTC).isoformat(timespec="microseconds")
    (root / "CONTINUATION.json").write_text(json.dumps(record, indent=2))


def test_a_degraded_row_keeps_its_label_and_an_exact_omission_count(tmp_path):
    """The degraded pass bounds a row's warnings once, with its label inside
    the bound, so the count of omitted warnings stays exact."""
    registry = _workers_registry(tmp_path, [f"not a row {n}" for n in range(20)])
    observer = live_dashboard.DashboardObserver(registry, interval=0.02, stale_after=3600.0)
    healthy = live_dashboard.build_snapshot(registry, now=T0)["projects"][0]["warnings"]
    assert len(healthy) == 16 and healthy[-1].endswith("more warnings are not shown")
    total = 15 + int(healthy[-1].split()[0])
    observer.snapshot()
    degraded = observer._degraded_snapshot(T0, OSError("registry gone"))
    warnings = degraded["projects"][0]["warnings"]
    assert len(warnings) == 16
    assert "last known reading" in warnings[-1]
    assert warnings[14] == f"{total - 14} more warnings are not shown"


def test_a_registry_failure_publishes_a_degraded_new_revision_that_ages(tmp_path):
    registry = tmp_path / "r.json"
    root = _fresh_waiting_root(tmp_path)
    _write_registry(registry, [{"name": "waiting", "root": str(root)}])
    observer = live_dashboard.DashboardObserver(
        registry, interval=0.02, stale_after=0.5, derive_floor=3600.0)
    _touch_record(root)  # the horizon is short; the setup must not spend it
    healthy = observer.snapshot()
    assert healthy["projects"][0]["freshness"] == "FRESH"
    assert healthy["warnings"] == []
    seen = healthy["revision"]
    registry.unlink()

    stop = threading.Event()
    watcher = threading.Thread(target=observer.run, args=(stop,), daemon=True)
    watcher.start()
    try:
        # The SSE seam: `sse_frames` waits on exactly this condition, so a
        # client connected before the failure receives the degradation.
        degraded_revision = observer.wait_for_change(seen, timeout=2.0)
        time.sleep(0.8)  # the observation clock ages the cached reading past .5s
        degraded = observer.snapshot()
    finally:
        stop.set()
        watcher.join(timeout=2.0)

    assert degraded_revision is not None, "the failure never published a new revision"
    project = degraded["projects"][0]
    # VISIBLE: the snapshot names the source failure; the row is labelled.
    assert any("registry" in w.lower() for w in degraded["warnings"])
    assert any("last known" in w for w in project["warnings"])
    # AGED, NOT RETIMESTAMPED: freshness is recomputed against the current
    # clock while the source is unavailable — old evidence never stays FRESH.
    assert project["freshness"] in ("STALE", "UNKNOWN")
    assert project["source_updated_at"] == healthy["projects"][0]["source_updated_at"]
    # The state is the last DERIVED state, labelled — no invented PAUSED or
    # terminal verdict, and no second authority beside the derivation.
    assert project["state"] == "WAITING_ON_IDENTIFIED_JOB"


def test_a_returning_registry_restores_the_current_reading(tmp_path):
    registry = tmp_path / "r.json"
    root = _fresh_waiting_root(tmp_path)
    _write_registry(registry, [{"name": "waiting", "root": str(root)}])
    observer = live_dashboard.DashboardObserver(
        registry, interval=0.02, stale_after=0.05, derive_floor=3600.0)
    observer.snapshot()
    registry.unlink()
    observer.refresh()  # must publish the degradation, not raise
    degraded = observer.snapshot()
    assert degraded["warnings"] and degraded["projects"][0]["warnings"]

    _write_registry(registry, [{"name": "waiting", "root": str(root)}])
    observer.refresh()
    recovered = observer.snapshot()
    assert recovered["warnings"] == []
    assert recovered["projects"][0]["warnings"] == []
    assert recovered["projects"][0]["state"] == "WAITING_ON_IDENTIFIED_JOB"
    assert recovered["revision"] != degraded["revision"]


def test_a_first_snapshot_over_a_missing_registry_names_the_failure(tmp_path):
    registry = tmp_path / "not-there.json"
    observer = live_dashboard.DashboardObserver(registry, interval=0.02, stale_after=0.05)
    snapshot = observer.snapshot()  # must not raise: the failure IS the reading
    assert any("registry" in w.lower() for w in snapshot["warnings"])
    assert snapshot["projects"] == []
    assert snapshot["revision"]


# --- unknown liveness is null, never zero --------------------------
#
# Unknown observation is not proof of zero workers. The known-live and
# known-complete controls are already pinned above (active == 1 for a running
# sentinel wait, active == 0 once it appears); these are the unestablished
# sides the candidate rendered as healthy zeros.


def test_unestablished_liveness_is_a_null_active_count_not_zero(tmp_path):
    root = tmp_path / "broken-pid"
    root.mkdir()
    _save_record(root, updated_at=_iso(T0 - 60), waits=(
        continuation.Wait(job_id="ghost", kind=continuation.WaitKind.PROCESS,
                          pid="not-a-pid", expects="a worker's verdict",
                          not_beyond_seconds=3600, declared_at=_iso(T0 - 60)),),
        actionable=("consume the verdict",))
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])
    project = _snap(registry)["projects"][0]
    assert project["state"] == "RECOVERY_REQUIRED"  # derive's own answer, unchanged
    assert project["work"]["active"] is None  # unknown liveness is not zero workers
    assert any("not established" in w for w in project["warnings"])
    # Counts the record itself establishes still stand.
    assert project["work"]["queued"] == 1
    assert project["work"]["blocked"] == 0


def test_a_valid_empty_record_still_yields_genuine_zero_counts(tmp_path):
    """The bound on the null repair: an empty record is a KNOWN zero, not an
    unknown one, and rendering it null would hide real idleness."""
    root = tmp_path / "known-zero"
    root.mkdir()
    _save_record(root, updated_at=_iso(T0 - 60))
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])
    project = _snap(registry)["projects"][0]
    assert project["work"] == {"active": 0, "queued": 0, "blocked": 0, "completed": 0}
    assert project["state"] == "ACTIONABLE_WORK_READY"
    assert not any("not established" in w for w in project["warnings"])


def test_a_failed_derivation_does_not_invent_zero_counts(tmp_path, monkeypatch):
    """The other half of the finding: a derivation that fails turned missing
    observations into zero counts. Dependency-failure simulation, restored by
    the fixture — the enforcement under test is the dashboard's, not Core's."""
    root = tmp_path / "waiting"
    root.mkdir()
    _save_record(root, updated_at=_iso(T0 - 60), waits=(
        _wait_sentinel(root, "survey", declared_at=_iso(T0 - 60)),),
        actionable=("consume the survey",))
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])

    def _derive_broken(record, **kwargs):
        raise RuntimeError("the derivation exploded")

    monkeypatch.setattr(live_dashboard.continuation, "derive", _derive_broken)
    project = _snap(registry)["projects"][0]
    assert project["state"] == "UNKNOWN"
    assert project["work"]["active"] is None
    assert project["work"]["queued"] is None
    assert project["work"]["completed"] is None
    assert any("could not be derived" in w for w in project["warnings"])


# --- declared worker activity: the coordinator's own evidence rows ---------------------
#
# The baseline: two explicitly supplied `evidence.workers` rows reached the page
# only as clipped generic verification JSON, with no structured reading. These
# tests hold the new projection to its contract — coordinator-declared rows as
# the one source (no process probing, no account polling, no service), each row
# aged from ITS OWN `updated_at` (never the record's timestamp), requested
# models never promoted to observed ones, unknown never rendered as zero, and
# the project's own state/work/progress untouched by worker presence.


class _Absent:
    """A sentinel so a fixture can declare NO workers key at all."""

    __slots__ = ()


_ABSENT = _Absent()


def _worker_row_declared(worker_id: str, **over) -> dict:
    """One declared worker row in the shape the coordinator's evidence holds."""
    row = {
        "id": worker_id, "state": "running",
        "started_at": _iso(T0 - 3600), "updated_at": _iso(T0 - 30),
        "finished_at": None,
        "model_requested": "glm-5.3", "model_observed": None,
        "provider_requested": "anthropic-via-loopback", "provider_observed": None,
    }
    row.update(over)
    return row


def _workers_registry(tmp_path: Path, workers, *, name: str = "crew",
                      updated_at: str = _iso(T0 - 60)) -> Path:
    root = tmp_path / name
    root.mkdir()
    evidence = {} if workers is _ABSENT else {"workers": workers}
    _save_record(root, updated_at=updated_at, actionable=("consume the survey",),
                 evidence=evidence)
    # A registry named for the fixture, so two fixtures in one test coexist.
    return _write_registry(tmp_path / f"registry-{name}.json", [{"root": str(root)}])


def test_two_concurrent_workers_project_as_structured_rows(tmp_path):
    registry = _workers_registry(tmp_path, [
        _worker_row_declared("glm-a", label="survey worker"),
        _worker_row_declared("glm-b", label="audit worker", state="waiting",
                             updated_at=_iso(T0 - 90)),
    ])
    workers = _snap(registry)["projects"][0]["workers"]
    assert workers["availability"] == "AVAILABLE"
    assert [row["id"] for row in workers["rows"]] == ["glm-a", "glm-b"]
    assert workers["counts"] == {"running": 1, "queued": 0, "blocked": 0, "completed": 0,
                                 "paused": 0, "waiting": 1, "unknown": 0}
    first, second = workers["rows"]
    # AGED FROM EACH ROW'S OWN updated_at (30s and 90s), never the record's 60s.
    assert first["age_seconds"] == 30 and first["freshness"] == "FRESH"
    assert second["age_seconds"] == 90 and second["freshness"] == "FRESH"
    assert first["label"] == "survey worker"
    assert first["elapsed_seconds"] == 3600  # started an hour ago, still running
    assert set(first) == {"id", "label", "state", "started_at", "updated_at",
                          "finished_at", "freshness", "age_seconds", "elapsed_seconds",
                          "model_requested", "model_observed", "provider_requested",
                          "provider_observed"}


def test_a_requested_model_or_provider_never_becomes_the_observed_one(tmp_path):
    registry = _workers_registry(tmp_path, [
        _worker_row_declared("glm-a"),  # requested only
        _worker_row_declared("glm-b", state="completed", model_requested=None,
                             model_observed="claude-opus-4.6",
                             provider_requested=None, provider_observed="loopback"),
    ])
    rows = {row["id"]: row for row in _snap(registry)["projects"][0]["workers"]["rows"]}
    assert rows["glm-a"]["model_requested"] == "glm-5.3"
    assert rows["glm-a"]["model_observed"] is None  # requested is never promoted
    assert rows["glm-a"]["provider_requested"] == "anthropic-via-loopback"
    assert rows["glm-a"]["provider_observed"] is None
    assert rows["glm-b"]["model_observed"] == "claude-opus-4.6"
    assert rows["glm-b"]["provider_observed"] == "loopback"


def test_absent_workers_are_unavailable_and_an_explicit_empty_list_is_zero(tmp_path):
    absent = _snap(_workers_registry(tmp_path, _ABSENT, name="quiet"))["projects"][0]
    assert absent["workers"]["availability"] == "UNAVAILABLE"
    assert absent["workers"]["rows"] == []
    assert absent["workers"]["counts"] == {state: None for state in
                                           live_dashboard.WORKER_STATES}
    # Optional evidence that is absent is not a defect worth a warning.
    assert not any("workers" in w for w in absent["warnings"])

    empty = _snap(_workers_registry(tmp_path, [], name="idle"))["projects"][0]
    assert empty["workers"]["availability"] == "AVAILABLE"
    assert empty["workers"]["rows"] == []
    assert empty["workers"]["counts"] == {state: 0 for state in
                                          live_dashboard.WORKER_STATES}  # a KNOWN zero


def test_a_workers_field_that_is_not_a_list_is_named_not_emptied(tmp_path):
    registry = _workers_registry(tmp_path, "seven workers, honest", name="prose")
    project = _snap(registry)["projects"][0]
    assert project["workers"]["availability"] == "UNAVAILABLE"
    assert project["workers"]["counts"]["running"] is None  # unknown, not zero
    assert any("evidence.workers is present and is not a list" in w
               for w in project["warnings"])


def test_invalid_and_duplicate_rows_are_dropped_never_last_wins(tmp_path):
    registry = _workers_registry(tmp_path, [
        _worker_row_declared("ok", label="kept"),
        "not-an-object",
        {"state": "running", "updated_at": _iso(T0 - 5)},   # no id
        _worker_row_declared(""),                            # empty id
        _worker_row_declared("bad\nid"),                     # control character
        _worker_row_declared("ok", label="imposter", state="completed"),  # duplicate
    ])
    project = _snap(registry)["projects"][0]
    workers = project["workers"]
    assert workers["availability"] == "PARTIAL"
    assert [row["id"] for row in workers["rows"]] == ["ok"]  # first kept, not overwritten
    assert workers["rows"][0]["label"] == "kept"
    assert workers["rows"][0]["state"] == "running"
    # The imposter counts for nothing AND the dropped rows were never counted:
    # a damaged population states unknown totals, never the readable subset's
    # arithmetic presented as the population's own.
    assert workers["counts"]["running"] is None
    assert workers["counts"]["completed"] is None
    assert all(count is None for count in workers["counts"].values())
    joined = " ".join(project["warnings"])
    assert "is not an object" in joined
    assert "no printable id" in joined
    assert "repeats the id" in joined
    assert "partial rather than complete" in joined


def test_a_declaration_where_nothing_is_readable_is_unavailable_not_zero(tmp_path):
    registry = _workers_registry(tmp_path, ["junk", 7, None], name="broken")
    workers = _snap(registry)["projects"][0]["workers"]
    assert workers["availability"] == "UNAVAILABLE"
    assert workers["rows"] == []
    assert all(count is None for count in workers["counts"].values())


def test_an_invalid_state_keeps_the_row_as_unknown(tmp_path):
    registry = _workers_registry(tmp_path, [
        _worker_row_declared("sleepy", state="SLEEPING")])
    project = _snap(registry)["projects"][0]
    workers = project["workers"]
    assert workers["availability"] == "AVAILABLE"
    assert workers["rows"][0]["state"] == "unknown"
    assert workers["counts"]["unknown"] == 1
    assert any("which is not one of" in w for w in project["warnings"])


def test_worker_rows_are_bounded_at_sixteen_with_a_warning(tmp_path):
    many = [_worker_row_declared(f"w{i}", state="queued") for i in range(20)]
    registry = _workers_registry(tmp_path, many, name="crowd")
    project = _snap(registry)["projects"][0]
    assert len(project["workers"]["rows"]) == live_dashboard.MAX_WORKERS_PER_PROJECT == 16
    assert [row["id"] for row in project["workers"]["rows"]] == [f"w{i}" for i in range(16)]
    assert any("only the first" in w and "workers" in w for w in project["warnings"])


def test_an_overflowing_declaration_is_partial_with_unknown_totals(tmp_path):
    """The control this round exists for: 17 readable rows must not leave a
    16-row reading wearing an AVAILABLE verdict and a confident running=16 —
    that is an incomplete population reported complete."""
    many = [_worker_row_declared(f"w{i}") for i in range(17)]
    registry = _workers_registry(tmp_path, many, name="overflow")
    project = _snap(registry)["projects"][0]
    workers = project["workers"]
    assert workers["availability"] == "PARTIAL"  # not AVAILABLE: one row was cut
    assert len(workers["rows"]) == live_dashboard.MAX_WORKERS_PER_PROJECT == 16
    assert [row["id"] for row in workers["rows"]] == [f"w{i}" for i in range(16)]
    assert workers["counts"] == {state: None for state in live_dashboard.WORKER_STATES}
    joined = " ".join(project["warnings"])
    assert "only the first" in joined and "unknown rather than counted" in joined


def test_exactly_sixteen_valid_rows_remain_complete(tmp_path):
    """The bound itself invents no defect: a declaration the cap fully contains
    is a complete population and is counted as read."""
    exactly = [_worker_row_declared(f"w{i}") for i in range(16)]
    registry = _workers_registry(tmp_path, exactly, name="exact")
    workers = _snap(registry)["projects"][0]["workers"]
    assert workers["availability"] == "AVAILABLE"
    assert len(workers["rows"]) == 16
    assert workers["counts"]["running"] == 16
    assert workers["counts"]["waiting"] == 0


def test_overflow_with_nothing_readable_is_unavailable_not_partial(tmp_path):
    """Overflow beside a fully unreadable head: no rows survive, so there is no
    readable subset to call partial — the reading establishes nothing."""
    declared = ["junk", 7, None] + ["also-not-an-object"] * 13 \
        + [_worker_row_declared("cut-off")]
    registry = _workers_registry(tmp_path, declared, name="wreck")
    project = _snap(registry)["projects"][0]
    workers = project["workers"]
    assert workers["availability"] == "UNAVAILABLE"
    assert workers["rows"] == []
    assert all(count is None for count in workers["counts"].values())
    assert any("only the first" in w for w in project["warnings"])


def test_mixed_overflow_and_bad_rows_keep_readable_rows_and_unknown_totals(tmp_path):
    """Overflow plus malformed rows: the readable rows stay visible, the verdict
    is PARTIAL, and no count presents a complete population."""
    declared = ([_worker_row_declared("ok-a"), "not-an-object",
                 _worker_row_declared("ok-b", state="waiting")]
                + [_worker_row_declared(f"w{i}") for i in range(16)])
    registry = _workers_registry(tmp_path, declared, name="mixed")
    project = _snap(registry)["projects"][0]
    workers = project["workers"]
    assert workers["availability"] == "PARTIAL"
    assert len(workers["rows"]) == 15  # the readable subset, bounded and shown
    assert workers["rows"][0]["id"] == "ok-a"
    assert all(count is None for count in workers["counts"].values())
    joined = " ".join(project["warnings"])
    assert "partial rather than complete" in joined
    assert "only the first" in joined


def test_stale_freshness_is_a_verdict_distinct_from_paused_and_waiting(tmp_path):
    registry = _workers_registry(tmp_path, [
        _worker_row_declared("halted", state="paused", updated_at=_iso(T0 - 30)),
        _worker_row_declared("plodding", state="running", updated_at=_iso(T0 - 7200)),
    ], name="states")
    rows = {row["id"]: row for row in _snap(registry)["projects"][0]["workers"]["rows"]}
    # A paused worker with a fresh row is PAUSED and FRESH at once; a running
    # worker with an old row is still RUNNING and STALE — staleness never
    # becomes a state, and a state never sets freshness.
    assert rows["halted"]["state"] == "paused" and rows["halted"]["freshness"] == "FRESH"
    assert rows["plodding"]["state"] == "running" and rows["plodding"]["freshness"] == "STALE"

    crossed = {row["id"]: row for row in
               _snap(registry, stale_after=10.0)["projects"][0]["workers"]["rows"]}
    assert crossed["halted"]["state"] == "paused"     # the state did not move
    assert crossed["halted"]["freshness"] == "STALE"  # only the verdict did


def test_future_invalid_and_missing_timestamps_read_unknown(tmp_path):
    registry = _workers_registry(tmp_path, [
        _worker_row_declared("from-future", updated_at=_iso(T0 + 600)),
        _worker_row_declared("garbled", updated_at="not-a-timestamp"),
        _worker_row_declared("naive", updated_at="2026-10-20T11:00:00"),  # no zone
        _worker_row_declared("silent", updated_at=None),
    ], name="clocks")
    project = _snap(registry)["projects"][0]
    rows = {row["id"]: row for row in project["workers"]["rows"]}
    for row in rows.values():
        assert row["freshness"] == "UNKNOWN"
        assert row["age_seconds"] is None
    joined = " ".join(project["warnings"])
    assert "in the future" in joined
    assert "not a timezone-bearing timestamp" in joined
    assert rows["silent"]["updated_at"] is None  # absent, not invented


def test_elapsed_comes_only_from_valid_source_moments(tmp_path):
    registry = _workers_registry(tmp_path, [
        _worker_row_declared("live", started_at=_iso(T0 - 3600)),          # now - start
        _worker_row_declared("done", state="completed",
                             started_at=_iso(T0 - 7200), finished_at=_iso(T0 - 3600)),
        _worker_row_declared("no-finish", state="completed"),               # cannot invent
        _worker_row_declared("backwards", started_at=_iso(T0 - 60),
                             finished_at=_iso(T0 - 120)),
        _worker_row_declared("future-start", started_at=_iso(T0 + 600)),
        _worker_row_declared("no-start", started_at=None),
    ], name="durations")
    project = _snap(registry)["projects"][0]
    rows = {row["id"]: row for row in project["workers"]["rows"]}
    assert rows["live"]["elapsed_seconds"] == 3600
    assert rows["done"]["elapsed_seconds"] == 3600
    assert rows["no-finish"]["elapsed_seconds"] is None  # completion is not a duration
    assert rows["backwards"]["elapsed_seconds"] is None
    assert rows["future-start"]["elapsed_seconds"] is None
    assert rows["no-start"]["elapsed_seconds"] is None
    joined = " ".join(project["warnings"])
    assert "finished_at before started_at" in joined
    assert "no elapsed time" in joined


def test_workers_never_touch_state_work_counts_progress_or_eta(tmp_path):
    with_workers = _workers_registry(tmp_path, [
        _worker_row_declared("glm-a"), _worker_row_declared("glm-b")], name="crew")
    without = _workers_registry(tmp_path, _ABSENT, name="quiet")
    crew = _snap(with_workers)["projects"][0]
    quiet = _snap(without)["projects"][0]
    # The work counts, state and progress are readings of waits and authorised
    # items — declared GLM agents are not either of those things.
    assert crew["state"] == quiet["state"] == "SILENT_IDLE"
    assert crew["work"] == quiet["work"] == {"active": 0, "queued": 1, "blocked": 0,
                                             "completed": 0}
    assert crew["progress"] is None and crew["eta"] is None  # no worker-derived figure
    assert crew["elapsed_seconds"] is None
    assert crew["workers"]["counts"]["running"] == 2


def test_raw_workers_leaves_the_generic_verification_list(tmp_path):
    root = tmp_path / "evidence"
    root.mkdir()
    _save_record(root, updated_at=_iso(T0 - 60),
                 evidence={"suite": "412 passing",
                           "workers": [_worker_row_declared("glm-a")]})
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])
    project = _snap(registry)["projects"][0]
    assert [row["name"] for row in project["verification"]] == ["suite"]
    assert project["workers"]["rows"][0]["id"] == "glm-a"  # said once, with its contract


def test_hostile_worker_text_survives_as_bounded_data(tmp_path):
    hostile = "<script>alert(1)</script> " + "A" * 5000
    registry = _workers_registry(tmp_path, [
        _worker_row_declared("constructor", label=hostile),   # a prototype name as an id
        _worker_row_declared("__proto__", label="__proto__"),
    ], name="hostile")
    rows = {row["id"]: row for row in _snap(registry)["projects"][0]["workers"]["rows"]}
    assert set(rows) == {"constructor", "__proto__"}  # both render, no key magic
    assert rows["constructor"]["label"].startswith("<script>")
    assert len(rows["constructor"]["label"]) <= live_dashboard.MAX_TEXT
    assert "\n" not in rows["constructor"]["label"]
    reloaded = json.loads(json.dumps(rows["constructor"]))
    assert reloaded["label"] == rows["constructor"]["label"]  # JSON round-trips exactly


def test_worker_ages_move_the_clock_not_the_revision(tmp_path):
    # The record is 10s old and the row 30s old against a 60s horizon, so the
    # ROW crosses first (at T0+31) while the project reading is still FRESH —
    # isolating the worker verdict from the project's own.
    registry = _workers_registry(tmp_path, [
        _worker_row_declared("glm-a", updated_at=_iso(T0 - 30))],
        name="aging", updated_at=_iso(T0 - 10))
    observer = live_dashboard.DashboardObserver(registry, clock=_FakeClock(T0),
                                                stale_after=60.0, derive_floor=3600.0)
    first = observer.snapshot()
    row = first["projects"][0]["workers"]["rows"][0]
    assert row["freshness"] == "FRESH" and row["age_seconds"] == 30
    assert first["projects"][0]["freshness"] == "FRESH"

    observer.clock.now = T0 + 5.0  # nothing changed but the clock
    aged = observer.refresh()
    assert aged == first["revision"]  # an aging label is not new content
    assert observer.snapshot()["projects"][0]["workers"]["rows"][0]["age_seconds"] == 35

    observer.clock.now = T0 + 35.0  # the ROW crosses its horizon; the record has not
    crossed = observer.refresh()
    assert crossed != first["revision"]  # the VERDICT is content
    project = observer.snapshot()["projects"][0]
    assert project["freshness"] == "FRESH"  # only the worker's verdict moved
    crossed_row = project["workers"]["rows"][0]
    assert crossed_row["freshness"] == "STALE"
    assert crossed_row["state"] == "running"  # and the state still did not move


def test_worker_changes_and_removal_reach_the_snapshot(tmp_path):
    registry = _workers_registry(tmp_path, [
        _worker_row_declared("glm-a"), _worker_row_declared("glm-b", state="waiting")],
        name="moving")
    before = _snap(registry)
    assert before["projects"][0]["workers"]["counts"]["running"] == 1

    root = tmp_path / "moving"
    record = json.loads((root / "CONTINUATION.json").read_text())
    record["evidence"]["workers"] = [
        _worker_row_declared("glm-a", state="completed",
                             started_at=_iso(T0 - 7200), finished_at=_iso(T0 - 3600))]
    (root / "CONTINUATION.json").write_text(json.dumps(record, indent=2))
    changed = _snap(registry)
    assert changed["revision"] != before["revision"]
    workers = changed["projects"][0]["workers"]
    assert workers["counts"]["completed"] == 1 and workers["counts"]["waiting"] == 0
    assert workers["rows"][0]["elapsed_seconds"] == 3600  # from the declared finish

    del record["evidence"]["workers"]
    (root / "CONTINUATION.json").write_text(json.dumps(record, indent=2))
    removed = _snap(registry)
    assert removed["revision"] != changed["revision"]
    assert removed["projects"][0]["workers"]["availability"] == "UNAVAILABLE"


def test_an_unreadable_record_keeps_workers_unavailable(tmp_path, monkeypatch):
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "CONTINUATION.json").write_text("{not json")
    registry = _write_registry(tmp_path / "r.json", [{"root": str(broken)}])
    assert _snap(registry)["projects"][0]["workers"]["availability"] == "UNAVAILABLE"

    def _boom(entry, cache, **kwargs):
        raise RuntimeError("observation exploded")
    monkeypatch.setattr(live_dashboard, "_observe_project", _boom)
    contained = live_dashboard.build_snapshot(registry, now=T0)
    assert contained["projects"][0]["workers"]["availability"] == "UNAVAILABLE"
    assert contained["projects"][0]["workers"]["counts"]["running"] is None


def test_observing_workers_is_read_only(tmp_path):
    registry = _workers_registry(tmp_path, [
        _worker_row_declared("glm-a"), _worker_row_declared("glm-b", state="queued")],
        name="readonly")
    root = tmp_path / "readonly"
    before = _tree_digest(root)
    observer = live_dashboard.DashboardObserver(registry, clock=_FakeClock(T0))
    for _ in range(3):
        observer.snapshot()
        observer.clock.now += 90.0
        observer.refresh()
    _snap(registry, now=T0)
    _snap(registry, now=T0 + 7200.0)
    assert _tree_digest(root) == before


# --- native observations when CAPACITY is absent -----
#
# The finding: resource rows were [] whenever CAPACITY.json was absent, even
# when the coordinator had actual normalized provider quota facts — the exact
# `ResourceObservation.as_record()` payloads its qualified observer derived,
# published as `evidence.resource_observations`. These tests hold the optional
# projection to its contract: records read ONLY through the owning reader
# `from_record`, one row per exposed window carrying the reading's own billing
# pool, moment, horizon and figures — with no invented pool intent, unknown
# never rendered as zero, no last-wins overwrite, the existing bounds, and a
# present CAPACITY.json (readable OR refused) never replaced by these facts.


def _native_record(*windows, pool="billing", observed_at=T0):
    """One published native record: a synthetic `runtime-pack-quota-1` document
    read by the OWNING reader, then emitted exactly as the coordinator's
    `ResourceObservation.as_record()` publishes it. No second parser here —
    the dashboard's read path is the reader under test."""
    document = {
        "schema": resource_observation.QUOTA_SCHEMA,
        "provider_id": "provider-a",
        "billing_pool_id": pool,
        "observed_at": observed_at,
        "windows": list(windows),
        "notes": [],
    }
    return resource_observation.from_provider_quota(json.dumps(document)).as_record()


def _observations_registry(tmp_path: Path, observations, *, name: str = "native",
                           updated_at: str = _iso(T0 - 60)) -> Path:
    """A project whose record publishes native quota observations and which has
    NO CAPACITY.json, unless the test writes one after the fact."""
    root = tmp_path / name
    root.mkdir()
    evidence = {} if observations is _ABSENT else {"resource_observations": observations}
    _save_record(root, updated_at=updated_at, actionable=("consume the survey",),
                 evidence=evidence)
    return _write_registry(tmp_path / f"registry-{name}.json", [{"root": str(root)}])


_ROLLING = {"name": "rolling_5h", "availability": "AVAILABLE",
            "native_remaining": 18000, "native_limit": 28000, "native_unit": "credits",
            "resets_at": T0 + 3 * 3600}
_WEEKLY = {"name": "weekly", "availability": "AVAILABLE",
           "native_remaining": 64000, "native_limit": 140000, "native_unit": "credits",
           "resets_at": T0 + 5 * 86400}


def test_no_capacity_with_two_native_windows_returns_the_exact_rows(tmp_path):
    registry = _observations_registry(tmp_path, [_native_record(_ROLLING, _WEEKLY)])
    root = tmp_path / "native"
    assert not (root / "CAPACITY.json").exists()  # the gap: facts with no capacity record
    project = _snap(registry)["projects"][0]
    assert [row["window_name"] for row in project["resources"]] == ["rolling_5h", "weekly"]
    rolling, weekly = project["resources"]
    assert set(rolling) == {"pool_id", "kind", "window", "remaining", "unit", "freshness",
                            "observed_at", "resets_at", "window_name", "native_remaining",
                            "native_limit", "native_unit", "remaining_percentage",
                            "availability"}
    # Each reading yields its OWN billing pool and its OWN observed moment; the
    # pool-intent fields a stored capacity.Pool declares stay null, because no
    # observation licenses inventing the pool around the windows.
    assert rolling["pool_id"] == "billing"
    assert rolling["kind"] is None and rolling["window"] is None and rolling["unit"] is None
    assert rolling["freshness"] == "FRESH"
    assert rolling["observed_at"] == "2026-10-20T12:00:00Z"   # the reading's moment
    assert rolling["resets_at"] == "2026-10-20T15:00:00Z"     # THIS window's reset
    assert rolling["remaining"] == pytest.approx(64.29)       # the source's derivation
    assert rolling["remaining_percentage"] == pytest.approx(64.29)
    assert rolling["native_remaining"] == 18000.0
    assert rolling["native_limit"] == 28000.0
    assert rolling["native_unit"] == "credits"
    assert rolling["availability"] == "AVAILABLE"
    assert weekly["resets_at"] == "2026-10-25T12:00:00Z"
    assert weekly["remaining_percentage"] == pytest.approx(45.71)
    # Resource rows are display facts only: the coordinator's own state, work,
    # progress and declared workers are exactly what they were without them.
    assert project["state"] == "SILENT_IDLE"
    assert project["work"] == {"active": 0, "queued": 1, "blocked": 0, "completed": 0}
    assert project["progress"] is None and project["eta"] is None
    assert project["workers"]["availability"] == "UNAVAILABLE"
    assert project["warnings"] == []


def test_absent_native_evidence_is_no_rows_and_no_warning(tmp_path):
    registry = _observations_registry(tmp_path, _ABSENT, name="quiet")
    project = _snap(registry)["projects"][0]
    assert project["resources"] == []  # no known quota, not zero, not a warning
    assert not any("resource_observations" in w for w in project["warnings"])


def test_hidden_native_notes_with_no_capacity_file_are_named_native(tmp_path):
    registry = _observations_registry(tmp_path, ["unreadable"] * 20, name="native-notes")
    assert not (tmp_path / "native-notes" / "CAPACITY.json").exists()
    warnings = _snap(registry)["projects"][0]["warnings"]
    assert len(warnings) == 16
    assert warnings[-1] == "3 more warnings are not shown, 3 of them native observation notes"
    assert "capacity record warnings" not in warnings[-1]


def test_a_resource_observations_field_that_is_not_a_list_is_named(tmp_path):
    registry = _observations_registry(tmp_path, "quota is fine, honest", name="prose")
    project = _snap(registry)["projects"][0]
    assert project["resources"] == []
    assert any("evidence.resource_observations is present and is not a list" in w
               for w in project["warnings"])


def test_malformed_native_records_stay_unknown_with_warnings_not_rows(tmp_path):
    """A record the owning reader refuses is dropped with a sentence — never
    half-read, never replaced by zeros — and figures the reader passes through
    that this projection will not re-emit render as nulls on their own row."""
    junk_figures = _native_record(
        {"name": "wild"},
        {"name": "calm", "remaining_percentage": 40.0, "resets_at": T0 + 3600})
    # Figures the owning reader passes through that this projection will not
    # re-emit: hand-edited onto the published record, never through a parser.
    junk_figures["windows"][0]["remaining_percentage"] = "most of it"
    junk_figures["windows"][0]["resets_at"] = 1e300
    registry = _observations_registry(tmp_path, [
        "not-an-object",
        {"source": resource_observation.SOURCE_PROVIDER_QUOTA},          # no observed_at
        {"source": "provider-quota-json", "observed_at": T0, "extra": 1},  # unknown key
        {"source": "provider-quota-json", "observed_at": T0,
         "windows": [{"name": "a"}, {"name": "a"}]},                     # name twice
        junk_figures,
    ], name="broken")
    project = _snap(registry)["projects"][0]
    rows = {row["window_name"]: row for row in project["resources"]}
    assert set(rows) == {"wild", "calm"}      # the readable reading still shows
    assert rows["wild"]["remaining_percentage"] is None  # text is not a percentage
    assert rows["wild"]["resets_at"] is None            # unrenderable, not a crash
    assert rows["calm"]["remaining_percentage"] == 40.0
    joined = " ".join(project["warnings"])
    assert "could not be read back through its own reader" in joined
    assert "partial rather than complete" in joined


def test_an_explicit_unavailable_native_sibling_stays_unavailable(tmp_path):
    observation = _native_record(
        {"name": "rolling_5h", "availability": "AVAILABLE",
         "native_remaining": 18000, "native_limit": 28000, "native_unit": "credits"},
        {"name": "weekly", "availability": "UNAVAILABLE"})
    registry = _observations_registry(tmp_path, [observation])
    rolling, weekly = _snap(registry)["projects"][0]["resources"]
    assert rolling["freshness"] == "FRESH"
    assert weekly["availability"] == "UNAVAILABLE"
    assert weekly["freshness"] == "UNAVAILABLE"  # not the sibling's FRESH
    assert weekly["remaining"] is None
    assert weekly["remaining_percentage"] is None
    assert weekly["native_remaining"] is None
    assert weekly["resets_at"] is None


def test_native_zero_versus_unknown_and_no_denominator(tmp_path):
    observation = _native_record(
        {"name": "spent", "availability": "AVAILABLE",
         "native_remaining": 0, "native_limit": 28000, "native_unit": "credits"},
        {"name": "half-counted", "availability": "AVAILABLE",
         "native_remaining": 5000, "native_unit": "credits"},
        {"name": "silent", "availability": "AVAILABLE"})
    registry = _observations_registry(tmp_path, [observation])
    rows = {row["window_name"]: row for row in _snap(registry)["projects"][0]["resources"]}
    assert rows["spent"]["remaining"] == 0.0             # exhausted, not unknown
    assert rows["spent"]["remaining_percentage"] == 0.0
    assert rows["spent"]["native_remaining"] == 0.0
    assert rows["half-counted"]["native_remaining"] == 5000.0
    assert rows["half-counted"]["native_limit"] is None  # one native: no denominator
    assert rows["half-counted"]["remaining"] is None     # so no percentage is derived
    assert rows["half-counted"]["remaining_percentage"] is None
    assert rows["silent"]["remaining"] is None           # unknown, never zero
    assert rows["silent"]["native_remaining"] is None
    assert rows["silent"]["native_unit"] is None


def test_native_freshness_follows_the_records_own_moment_and_horizon(tmp_path):
    """Stale, future and the horizon itself are the READING's facts: the verdict
    is computed at read time against the record's own observed_at and the
    freshness horizon that travels with it — never the record's rewrite."""
    stale = _native_record(_ROLLING, observed_at=T0 - 1000)   # horizon is 900s
    fresh = _native_record(_ROLLING, observed_at=T0 - 100)
    future = _native_record(_ROLLING, observed_at=T0 + 600)
    unhorizoned = _native_record(_ROLLING, observed_at=T0 - 100)
    del unhorizoned["freshness_horizon_s"]                    # a reader that stated none
    patient = _native_record(_ROLLING, observed_at=T0 - 1000)
    patient["freshness_horizon_s"] = 7200.0                   # a source with a longer one
    registry = _write_registry(tmp_path / "r.json", [
        {"name": name, "root": str(root)} for name, root in (
            ("stale", _observed_root(tmp_path, "stale", [stale])),
            ("fresh", _observed_root(tmp_path, "fresh", [fresh])),
            ("future", _observed_root(tmp_path, "future", [future])),
            ("unhorizoned", _observed_root(tmp_path, "unhorizoned", [unhorizoned])),
            ("patient", _observed_root(tmp_path, "patient", [patient])))])
    by_name = {p["name"]: p for p in _snap(registry)["projects"]}
    assert by_name["stale"]["resources"][0]["freshness"] == "STALE"
    assert by_name["fresh"]["resources"][0]["freshness"] == "FRESH"
    # A reading from the future is UNKNOWN, and its stated moment is kept.
    assert by_name["future"]["resources"][0]["freshness"] == "UNKNOWN"
    assert by_name["future"]["resources"][0]["observed_at"] == "2026-10-20T12:10:00Z"
    assert by_name["unhorizoned"]["resources"][0]["freshness"] == "UNKNOWN"
    assert by_name["patient"]["resources"][0]["freshness"] == "FRESH"  # its own horizon


def _observed_root(tmp_path: Path, name: str, observations) -> Path:
    root = tmp_path / name
    root.mkdir()
    _save_record(root, updated_at=_iso(T0 - 60), actionable=("consume the survey",),
                 evidence={"resource_observations": observations})
    return root


def test_a_repeated_billing_pool_keeps_the_first_reading(tmp_path):
    first = _native_record(_ROLLING, pool="billing")
    second = _native_record(_WEEKLY, pool="billing")  # same pool, later in the list
    unattributed = _native_record({"name": "orphan", "availability": "AVAILABLE",
                                   "native_remaining": 7, "native_limit": 10,
                                   "native_unit": "credits"})
    unattributed["billing_pool_id"] = resource_observation.UNKNOWN
    registry = _observations_registry(tmp_path, [first, second, unattributed],
                                      name="dupes")
    project = _snap(registry)["projects"][0]
    # ONE row-set per billing pool — the FIRST — and an UNKNOWN pool id is not
    # an identity two readings share, so the unattributed one is not a dupe.
    assert [row["window_name"] for row in project["resources"]] == ["rolling_5h", "orphan"]
    assert any("repeat a billing pool" in w for w in project["warnings"])


def test_native_records_windows_and_rows_are_bounded_with_warnings(tmp_path):
    many_pools = [_native_record(
        {"name": "only", "availability": "AVAILABLE", "native_remaining": 5,
         "native_limit": 10, "native_unit": "credits"}, pool=f"pool{i}")
        for i in range(20)]
    registry = _observations_registry(tmp_path, many_pools, name="crowd")
    project = _snap(registry)["projects"][0]
    assert len(project["resources"]) == live_dashboard.MAX_POOLS
    assert [row["pool_id"] for row in project["resources"]] == [
        f"pool{i}" for i in range(live_dashboard.MAX_POOLS)]
    assert any("only the first" in w and "records" in w for w in project["warnings"])

    twelve_windows = _native_record(
        *[{"name": f"w{i}", "availability": "AVAILABLE", "native_remaining": 100 + i,
           "native_limit": 1000, "native_unit": "credits"} for i in range(12)],
        pool="wide")
    registry = _observations_registry(tmp_path, [twelve_windows], name="wide")
    project = _snap(registry)["projects"][0]
    assert len(project["resources"]) == live_dashboard.MAX_WINDOWS_PER_POOL
    assert any("carries 12 windows" in w for w in project["warnings"])

    five_wide = [_native_record(
        *[{"name": f"w{i}", "availability": "AVAILABLE", "native_remaining": 10,
           "native_limit": 100, "native_unit": "credits"} for i in range(8)],
        pool=f"pool{i}") for i in range(5)]  # 5 x 8 = 40 rows; the bound is 32
    registry = _observations_registry(tmp_path, five_wide, name="manyrows")
    project = _snap(registry)["projects"][0]
    assert len(project["resources"]) == live_dashboard.MAX_RESOURCE_ROWS
    assert any(f"more than {live_dashboard.MAX_RESOURCE_ROWS} window rows" in w
               for w in project["warnings"])


def test_a_readable_capacity_record_wins_over_contradictory_observations(tmp_path,
                                                                          waiting):
    pool = capacity.Pool(pool_id="weekly", kind="independent", window="weekly",
                         remaining=340, unit="requests", observed_at=_iso(T0 - 30),
                         resets_at=_iso(T0 + 604800))
    _write_capacity(waiting, [pool])
    contradictory = _native_record(  # claims the same pool is spent
        {"name": "weekly", "availability": "AVAILABLE", "native_remaining": 0,
         "native_limit": 28000, "native_unit": "credits"}, pool="weekly")
    _save_record(waiting, updated_at=_iso(T0 - 60), actionable=("consume the survey",),
                 evidence={"resource_observations": [contradictory]})
    registry = _write_registry(tmp_path / "r.json", [{"root": str(waiting)}])
    project = _snap(registry)["projects"][0]
    # CAPACITY is the authority when present: its row, and only its row.
    assert project["resources"] == [{
        "pool_id": "weekly", "kind": "independent", "window": "weekly",
        "remaining": 340.0, "unit": "requests", "freshness": "FRESH",
        "observed_at": _iso(T0 - 30), "resets_at": _iso(T0 + 604800),
        "window_name": None, "native_remaining": None, "native_limit": None,
        "native_unit": None, "remaining_percentage": None, "availability": None}]
    assert not any("native" in w for w in project["warnings"])


def test_a_malformed_capacity_record_never_falls_back_to_native_observations(tmp_path,
                                                                              waiting):
    (waiting / "CAPACITY.json").write_text("{not json")
    _save_record(waiting, updated_at=_iso(T0 - 60), actionable=("consume the survey",),
                 evidence={"resource_observations": [_native_record(_ROLLING, _WEEKLY)]})
    registry = _write_registry(tmp_path / "r.json", [{"root": str(waiting)}])
    project = _snap(registry)["projects"][0]
    assert project["resources"] == []  # the refusal is visible, never papered over
    assert any("capacity record" in w for w in project["warnings"])


def test_a_quarantined_capacity_entry_never_falls_back_to_native_observations(tmp_path,
                                                                               waiting):
    _write_capacity(waiting, [capacity.Pool(
        pool_id="good", kind="independent", window="weekly", remaining=10,
        unit="requests", observed_at=_iso(T0 - 30))])
    record = json.loads((waiting / "CAPACITY.json").read_text())
    record["pools"].append({"pool_id": "bad", "kind": "no-such-kind"})
    (waiting / "CAPACITY.json").write_text(json.dumps(record))
    _save_record(waiting, updated_at=_iso(T0 - 60), actionable=("consume the survey",),
                 evidence={"resource_observations": [_native_record(_ROLLING)]})
    registry = _write_registry(tmp_path / "r.json", [{"root": str(waiting)}])
    project = _snap(registry)["projects"][0]
    assert [row["pool_id"] for row in project["resources"]] == ["good"]
    assert any("bad" in w for w in project["warnings"])


def test_a_fifo_capacity_record_never_falls_back_to_native_observations(tmp_path,
                                                                        waiting):
    _fifo(waiting / "CAPACITY.json")
    _save_record(waiting, updated_at=_iso(T0 - 60), actionable=("consume the survey",),
                 evidence={"resource_observations": [_native_record(_ROLLING)]})
    registry = _write_registry(tmp_path / "r.json", [{"root": str(waiting)}])
    project = _watched(lambda: _snap(registry))["projects"][0]
    assert project["resources"] == []
    assert any("capacity record" in w for w in project["warnings"])


def test_a_dangling_capacity_symlink_never_falls_back_to_native_observations(tmp_path,
                                                                             waiting):
    link = waiting / "CAPACITY.json"
    try:
        os.symlink(str(waiting / "elsewhere-capacity.json"), link)
    except (OSError, AttributeError, NotImplementedError) as exc:
        pytest.skip(f"a symlink cannot be created here ({exc})")
    _save_record(waiting, updated_at=_iso(T0 - 60), actionable=("consume the survey",),
                 evidence={"resource_observations": [_native_record(_ROLLING)]})
    registry = _write_registry(tmp_path / "r.json", [{"root": str(waiting)}])
    project = _snap(registry)["projects"][0]
    # A path that resolves to nothing is PRESENT, not absent: no rows from the
    # observations, and the refusal is named rather than silently empty.
    assert project["resources"] == []
    assert any("resolves to nothing" in w for w in project["warnings"])


def test_a_continuation_rewrite_cannot_refresh_the_observation(tmp_path):
    observation = _native_record(_ROLLING, observed_at=T0 - 7200)  # past its horizon
    registry = _observations_registry(tmp_path, [observation], name="aging",
                                       updated_at=_iso(T0 - 60))
    stale = _snap(registry)["projects"][0]
    assert stale["resources"][0]["freshness"] == "STALE"
    assert stale["resources"][0]["observed_at"] == "2026-10-20T10:00:00Z"

    # The coordinator rewrites the IDENTICAL facts under a new record moment.
    root = tmp_path / "aging"
    _save_record(root, updated_at=_iso(T0), actionable=("consume the survey",),
                 evidence={"resource_observations": [observation]})
    rewritten = _snap(registry)["projects"][0]
    assert rewritten["freshness"] == "FRESH"              # the RECORD is fresh...
    assert rewritten["source_updated_at"] == _iso(T0)
    assert rewritten["resources"][0]["freshness"] == "STALE"  # ...the reading is not
    assert rewritten["resources"][0]["observed_at"] == "2026-10-20T10:00:00Z"


def test_native_rows_re_age_at_read_time_with_no_source_write(tmp_path):
    observation = _native_record(_ROLLING, observed_at=T0 - 100)  # within its horizon
    registry = _observations_registry(tmp_path, [observation], name="reaging")
    root = tmp_path / "reaging"
    observer = live_dashboard.DashboardObserver(registry, clock=_FakeClock(T0),
                                                derive_floor=3600.0)
    fresh = observer.snapshot()
    assert fresh["projects"][0]["resources"][0]["freshness"] == "FRESH"
    before = _tree_digest(root)

    observer.clock.now = T0 + 1000.0  # past the reading's own horizon; nothing written
    observer.refresh()
    aged = observer.snapshot()
    row = aged["projects"][0]["resources"][0]
    assert row["freshness"] == "STALE"
    assert row["observed_at"] == "2026-10-20T11:58:20Z"  # aged, never retimestamped
    assert aged["revision"] != fresh["revision"]         # the verdict is content
    assert _tree_digest(root) == before


def test_observing_native_observations_is_read_only(tmp_path):
    observation = _native_record(_ROLLING, _WEEKLY)
    registry = _observations_registry(tmp_path, [observation], name="readonly")
    root = tmp_path / "readonly"
    before = _tree_digest(root)
    observer = live_dashboard.DashboardObserver(registry, clock=_FakeClock(T0))
    for _ in range(3):
        observer.snapshot()
        observer.clock.now += 90.0
        observer.refresh()
    _snap(registry, now=T0)
    _snap(registry, now=T0 + 7200.0)
    assert _tree_digest(root) == before


def test_once_prints_native_windows_with_no_capacity_record(tmp_path):
    """The offline data contract, on the gap this round exists for: no
    CAPACITY.json anywhere, and the rows still carry the coordinator's
    published native windows. Runs on the REAL clock (the subprocess brings no
    pinned one), so the reading is taken NOW."""
    now = datetime.now(UTC)
    root = tmp_path / "unpooled"
    root.mkdir()
    observation = _native_record(
        {"name": "rolling_5h", "availability": "AVAILABLE",
         "native_remaining": 18000, "native_limit": 28000, "native_unit": "credits"},
        {"name": "weekly", "availability": "AVAILABLE",
         "native_remaining": 64000, "native_limit": 140000, "native_unit": "credits"},
        observed_at=now.timestamp())
    _save_record(root, updated_at=_iso(now.timestamp() - 60),
                 evidence={"resource_observations": [observation]})
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])
    done = subprocess.run(
        [sys.executable, "tools/live_dashboard.py", "--once", "--registry", str(registry)],
        capture_output=True, text=True, cwd=str(REPO), timeout=120)
    assert done.returncode == 0, done.stderr
    snapshot = json.loads(done.stdout)
    rows = snapshot["projects"][0]["resources"]
    assert [row["window_name"] for row in rows] == ["rolling_5h", "weekly"]
    assert {row["pool_id"] for row in rows} == {"billing"}
    assert rows[1]["native_limit"] == 140000.0
    assert rows[1]["kind"] is None  # no dummy native pool, on the CLI path too
    assert snapshot["revision"] == live_dashboard.revision_of(snapshot)


# --- Metadata errors are refusals, never absence -----
#
# The finding, reproduced independently before any repair: a CAPACITY.json that
# IS present — malformed JSON, which the owning loader refuses — flips into the
# native-observations fallback the moment its METADATA cannot be read.
# `Path.exists` and `os.path.lexists` both collapse every OSError to "no", so
# an EACCES on the exact file answers "absent", and the record's own published
# observations then supply two rows with no warning at all — a second authority
# standing in for a loader that never got to speak. Only a positively
# established FileNotFoundError is absence; every other metadata failure is an
# owner refusal with zero fallback rows.


def _refuse_metadata_for(monkeypatch, target: Path, error: OSError,
                         which: tuple = ("stat", "lstat")) -> Path:
    """The named metadata entry points (`os.stat` and/or `os.lstat`) raise
    `error` for EXACTLY `target` — one file, nothing else delegated away.

    The Boolean outcomes of `Path.exists`/`os.path.lexists` are never mocked:
    whatever they answer, they must answer for themselves from these two real
    syscalls, because the bug under test is precisely that they answer
    "absent" for a file whose metadata could not be read."""
    real = {"stat": os.stat, "lstat": os.lstat}

    def refusing(name):
        def call(path, *args, **kwargs):
            if not isinstance(path, int) and os.fspath(path) == str(target):
                raise error
            return real[name](path, *args, **kwargs)
        return call

    for name in which:
        monkeypatch.setattr(os, name, refusing(name))
    return target


def test_eacces_metadata_on_a_present_capacity_path_is_a_refusal_not_absence(
        tmp_path, waiting, monkeypatch):
    """The exact independent failure of this round, held as the regression:
    malformed CAPACITY.json refuses with readable metadata; the SAME path with
    `os.stat`/`os.lstat` raising EACCES for that exact file must stay a
    refusal — never two fallback resource rows, and never silently (a warning
    must name it). Investigation note, verified once on this Python 3.14.0
    runtime and recorded in the round's report: under that patch
    `Path.exists()` and `os.path.lexists()` BOTH answer False — they collapse
    EACCES to absent, which is why presence may never be asked of them."""
    (waiting / "CAPACITY.json").write_text("{not json")
    _save_record(waiting, updated_at=_iso(T0 - 60), actionable=("consume the survey",),
                 evidence={"resource_observations": [_native_record(_ROLLING, _WEEKLY)]})
    registry = _write_registry(tmp_path / "r.json", [{"root": str(waiting)}])

    # The independent control: with readable metadata the same malformed file
    # is a visible refusal — zero rows, a named warning.
    control = _snap(registry)["projects"][0]
    assert control["resources"] == []
    assert any("capacity record" in w for w in control["warnings"])

    _refuse_metadata_for(monkeypatch, waiting / "CAPACITY.json",
                         PermissionError(errno.EACCES, "Permission denied",
                                         str(waiting / "CAPACITY.json")))
    project = _snap(registry)["projects"][0]
    assert project["resources"] == [], (
        "unreadable metadata on a PRESENT capacity path must not become the "
        f"observations' rows: {project['resources']}")
    assert any("CAPACITY.json" in w for w in project["warnings"]), (
        f"the refusal must be named, not silent: {project['warnings']}")


@pytest.mark.parametrize("error, named", [
    (PermissionError(errno.EPERM, "Operation not permitted", "CAPACITY.json"),
     "PermissionError (errno 1)"),
    (OSError(errno.EIO, "Input/output error", "CAPACITY.json"),
     "OSError (errno 5)"),
], ids=["eperm", "eio"])
def test_other_metadata_errors_are_distinct_named_refusals_never_absence(
        tmp_path, waiting, monkeypatch, error, named):
    """Discriminating neighbours of EACCES: EPERM and EIO on the exact file's
    metadata are different facts, each named in its own refusal — and none of
    them is absence, so none of them unlocks the observations fallback."""
    (waiting / "CAPACITY.json").write_text("{not json")
    _save_record(waiting, updated_at=_iso(T0 - 60), actionable=("consume the survey",),
                 evidence={"resource_observations": [_native_record(_ROLLING, _WEEKLY)]})
    registry = _write_registry(tmp_path / "r.json", [{"root": str(waiting)}])
    _refuse_metadata_for(monkeypatch, waiting / "CAPACITY.json", error)
    project = _snap(registry)["projects"][0]
    assert project["resources"] == []
    refusal = [w for w in project["warnings"] if "metadata could not be read" in w]
    assert refusal and named in refusal[0], project["warnings"]
    assert "not absence" in refusal[0]
    assert len(refusal[0]) <= live_dashboard.MAX_TEXT  # the whole sentence survives


def test_only_a_positively_established_enoent_permits_the_fallback(
        tmp_path, waiting, monkeypatch):
    """The other half of the discrimination, same harness: FileNotFoundError
    (ENOENT) from the metadata entry points for the exact path IS positively
    established absence, so the record's own two published windows supply the
    rows — the identical patching that yields zero rows for EACCES/EPERM/EIO
    yields the two rows for ENOENT, and nothing else."""
    (waiting / "CAPACITY.json").write_text("{not json")
    _save_record(waiting, updated_at=_iso(T0 - 60), actionable=("consume the survey",),
                 evidence={"resource_observations": [_native_record(_ROLLING, _WEEKLY)]})
    registry = _write_registry(tmp_path / "r.json", [{"root": str(waiting)}])
    _refuse_metadata_for(
        monkeypatch, waiting / "CAPACITY.json",
        FileNotFoundError(errno.ENOENT, "No such file or directory",
                          str(waiting / "CAPACITY.json")))
    project = _snap(registry)["projects"][0]
    assert [row["window_name"] for row in project["resources"]] == ["rolling_5h", "weekly"]
    assert not any("CAPACITY.json" in w for w in project["warnings"])


def test_unreadable_stat_with_readable_lstat_still_reaches_the_owner_loader(
        tmp_path, waiting, monkeypatch):
    """os.stat refuses for the exact file, os.lstat does not: presence is
    established no-follow, so the OWNING LOADER speaks — a valid record's pool
    row is the row shown and the record's contradictory observations are not —
    because an unreadable follow-stat is metadata uncertainty about the same
    present file, not a licence to swap authorities."""
    pool = capacity.Pool(pool_id="weekly", kind="independent", window="weekly",
                         remaining=340, unit="requests", observed_at=_iso(T0 - 30),
                         resets_at=_iso(T0 + 604800))
    _write_capacity(waiting, [pool])
    contradictory = _native_record(  # claims the same pool is spent
        {"name": "weekly", "availability": "AVAILABLE", "native_remaining": 0,
         "native_limit": 28000, "native_unit": "credits"}, pool="weekly")
    _save_record(waiting, updated_at=_iso(T0 - 60), actionable=("consume the survey",),
                 evidence={"resource_observations": [contradictory]})
    registry = _write_registry(tmp_path / "r.json", [{"root": str(waiting)}])
    _refuse_metadata_for(monkeypatch, waiting / "CAPACITY.json",
                         PermissionError(errno.EACCES, "Permission denied",
                                         str(waiting / "CAPACITY.json")), which=("stat",))
    project = _snap(registry)["projects"][0]
    assert [row["pool_id"] for row in project["resources"]] == ["weekly"]
    assert project["resources"][0]["remaining"] == 340.0
    assert not any("native" in w for w in project["warnings"])


def test_a_directory_named_capacity_json_is_the_owners_refusal(tmp_path, waiting):
    (waiting / "CAPACITY.json").mkdir()
    _save_record(waiting, updated_at=_iso(T0 - 60), actionable=("consume the survey",),
                 evidence={"resource_observations": [_native_record(_ROLLING, _WEEKLY)]})
    registry = _write_registry(tmp_path / "r.json", [{"root": str(waiting)}])
    project = _watched(lambda: _snap(registry))["projects"][0]
    assert project["resources"] == []
    assert any("capacity record" in w for w in project["warnings"])


def test_an_empty_capacity_file_is_a_refusal_not_a_fallback(tmp_path, waiting):
    (waiting / "CAPACITY.json").write_text("")
    _save_record(waiting, updated_at=_iso(T0 - 60), actionable=("consume the survey",),
                 evidence={"resource_observations": [_native_record(_ROLLING, _WEEKLY)]})
    registry = _write_registry(tmp_path / "r.json", [{"root": str(waiting)}])
    project = _snap(registry)["projects"][0]
    assert project["resources"] == []
    assert any("capacity record" in w for w in project["warnings"])


def test_the_refusal_mode_moves_with_the_source_not_the_cache(tmp_path, waiting):
    """One shared observer across the whole life of the bug: genuinely absent
    (two native rows) → EACCES on the exact file (zero rows, the named refusal,
    and no stale native warnings surviving it) → genuinely absent again (the
    two rows back, the refusal gone). The refusal MODE is part of the cache
    key, so no reading outlives the fact that caused it — and nothing is
    written to the source at any step."""
    _save_record(waiting, updated_at=_iso(T0 - 60), actionable=("consume the survey",),
                 evidence={"resource_observations": [_native_record(_ROLLING, _WEEKLY)]})
    registry = _write_registry(tmp_path / "r.json", [{"root": str(waiting)}])
    target = waiting / "CAPACITY.json"
    real_stat, real_lstat = os.stat, os.lstat

    def refusing(name):
        def call(path, *args, **kwargs):
            if not isinstance(path, int) and os.fspath(path) == str(target):
                raise PermissionError(errno.EACCES, "Permission denied", str(target))
            return (real_lstat if name == "lstat" else real_stat)(path, *args, **kwargs)
        return call

    observer = live_dashboard.DashboardObserver(registry, clock=_FakeClock(T0))
    digest_before = _tree_digest(waiting)
    absent_first = observer.snapshot()["projects"][0]
    assert [row["window_name"] for row in absent_first["resources"]] == ["rolling_5h", "weekly"]

    try:
        os.stat = refusing("stat")
        os.lstat = refusing("lstat")
        observer.refresh()
        refused = observer.snapshot()["projects"][0]
    finally:
        os.stat, os.lstat = real_stat, real_lstat
    assert refused["resources"] == []
    assert [w for w in refused["warnings"] if "metadata could not be read" in w]

    observer.refresh()
    back = observer.snapshot()["projects"][0]
    assert [row["window_name"] for row in back["resources"]] == ["rolling_5h", "weekly"]
    assert not any("metadata could not be read" in w for w in back["warnings"])
    assert _tree_digest(waiting) == digest_before


# --- The refusal cause moves with the source -----
#
# The metadata defect remains visible as the
# regression below: `_resource_rows` keyed its cache on (presence, stats), and
# two DIFFERENT refusals of the same present file — EACCES (errno 13) and then
# EIO (errno 5) on the exact same metadata syscalls — have the identical key,
# because each stats as "no file" and each is the one verdict `unknown`. The
# rows correctly stayed empty, but the WARNING stayed the first observation's:
# a permission refusal named on a disk now reporting an input/output error is
# the cache speaking, not the source.


def test_a_changed_refusal_cause_reaches_the_warning_not_the_cache(
        tmp_path, waiting, monkeypatch):
    """ONE shared observer across the whole life of the residual defect: a
    present malformed CAPACITY.json whose metadata faults EACCES (errno 13),
    then — on the same syscalls, for the same file, with nothing written — EIO
    (errno 5). Both readings must stay safely refused with zero rows and no
    native fallback rows; the second warning must name the CURRENT cause
    (OSError errno 5), not the PermissionError errno 13 the first observation
    cached; the changed cause is CONTENT, so the snapshot's revision moves with
    it; and once the fault clears the OWNING LOADER speaks again, so the
    metadata-refusal recovery remains intact."""
    (waiting / "CAPACITY.json").write_text("{not json")
    _save_record(waiting, updated_at=_iso(T0 - 60), actionable=("consume the survey",),
                 evidence={"resource_observations": [_native_record(_ROLLING, _WEEKLY)]})
    registry = _write_registry(tmp_path / "r.json", [{"root": str(waiting)}])
    target = waiting / "CAPACITY.json"
    real_stat, real_lstat = os.stat, os.lstat
    # A sequential, exact-path fault: the same two entry points throughout, and
    # only the raised error — later, whether it raises at all — changes between
    # observations. No Boolean outcome is ever mocked: `Path.exists` and
    # `os.path.lexists` must answer for themselves from these two syscalls.
    fault = {"error": PermissionError(errno.EACCES, "Permission denied", str(target)),
             "armed": True}

    def refusing(name):
        def call(path, *args, **kwargs):
            if fault["armed"] and not isinstance(path, int) \
                    and os.fspath(path) == str(target):
                raise fault["error"]
            return (real_lstat if name == "lstat" else real_stat)(path, *args, **kwargs)
        return call

    # The read-only baseline is taken BEFORE the fault is armed: `_tree_digest`
    # asks `Path.is_file`, which collapses a metadata error to "not a file" —
    # the same collapse under fault — so a baseline under the fault
    # would not see the file it is meant to prove untouched.
    digest_before = _tree_digest(waiting)
    monkeypatch.setattr(os, "stat", refusing("stat"))
    monkeypatch.setattr(os, "lstat", refusing("lstat"))
    observer = live_dashboard.DashboardObserver(registry, clock=_FakeClock(T0),
                                                derive_floor=3600.0)

    refused_eacces = observer.snapshot()
    project = refused_eacces["projects"][0]
    assert project["resources"] == [], project["resources"]
    warning = [w for w in project["warnings"] if "metadata could not be read" in w]
    assert warning and "PermissionError (errno 13)" in warning[0], project["warnings"]
    assert "not absence" in warning[0]

    fault["error"] = OSError(errno.EIO, "Input/output error", str(target))
    observer.refresh()  # the same observer, the same file, a different refusal
    refused_eio = observer.snapshot()
    project = refused_eio["projects"][0]
    # Zero rows is still the right ANSWER — both causes are refusals, and
    # neither is a licence for the record's native observations — but the
    # warning must be the CURRENT refusal's, not the cached one.
    assert project["resources"] == [], project["resources"]
    warning = [w for w in project["warnings"] if "metadata could not be read" in w]
    assert warning and "OSError (errno 5)" in warning[0], project["warnings"]
    assert "errno 13" not in warning[0], warning[0]
    # The changed cause is content: the revision moved with the sentence.
    assert refused_eio["revision"] != refused_eacces["revision"]

    fault["armed"] = False  # the file's metadata becomes readable again, mid-life
    observer.refresh()
    recovered = observer.snapshot()
    project = recovered["projects"][0]
    assert project["resources"] == []  # the OWNING loader still refuses the file
    assert any("capacity record" in w for w in project["warnings"])
    assert not any("metadata could not be read" in w for w in project["warnings"])
    assert recovered["revision"] != refused_eio["revision"]
    assert _tree_digest(waiting) == digest_before


# --- quarantined waits on the dashboard (D36) ------------------------------------------
#
# A record whose only defect is malformed `waits` entries is read: its admitted
# part fills the row, the state is RECOVERY_REQUIRED with the count leading the
# reason, the running-worker count is null rather than a number, and one
# reserved line naming the count is kept at the end of the bounded warnings
# however crowded they are. The snapshot's key set does not change.

PROJECT_KEYS = {
    "id", "name", "tier", "state", "state_reason", "capability", "next_action",
    "source_updated_at", "freshness", "age_seconds", "progress", "eta",
    "elapsed_seconds", "work", "workers", "blockers", "tasks", "events",
    "verification", "resources", "warnings",
}
QUARANTINE_GOOD = {"job_id": "human", "kind": "human", "expects": "a decision",
                   "declared_at": _iso(T0 - 120)}


def _bad_wait(n):
    return {"job_id": f"x{n}", "kind": "bogus-kind", "expects": "e"}


def _wait_finding(position, n):
    return f"wait entry {position} (job_id x{n}): IntegrityError: no such wait kind"


def _raw_record(root: Path, **fields) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    document = {"capability": "demo capability", "updated_at": _iso(T0 - 60)}
    document.update(fields)
    (root / "CONTINUATION.json").write_text(json.dumps(document), encoding="utf-8")
    return root


def _entries(n):
    return f"{n} wait {'entry' if n == 1 else 'entries'}"


def test_live_dashboard_quarantine_is_visible_and_blocks(tmp_path):
    root = _raw_record(tmp_path / "iw", actionable=["do the thing"],
                       waits=[QUARANTINE_GOOD, _bad_wait(0)])
    with pytest.raises(continuation.IntegrityError):
        continuation.load(root / "CONTINUATION.json")
    registry = _write_registry(tmp_path / "r.json", [{"name": "iw", "root": str(root)}])

    project = _snap(registry)["projects"][0]
    assert set(project) == PROJECT_KEYS, "the snapshot's closed key set changed"
    assert project["state"] == "RECOVERY_REQUIRED"
    assert project["state_reason"].startswith(
        "1 wait entry quarantined; closure blocked. Of the admitted part alone: ")
    assert project["capability"] == "demo capability"
    assert project["next_action"] == "do the thing"
    assert project["work"] == {"active": None, "queued": 1, "blocked": 0, "completed": 0}
    warnings = project["warnings"]
    assert _wait_finding(2, 0) in warnings
    assert ("the number of running workers is not established (1 wait entry quarantined); "
            "an unreadable observation is not proof of zero") in warnings
    assert warnings[-1] == "CONTINUATION.json: 1 wait entry quarantined; closure blocked"

    # Twenty malformed entries: eight listed, the rest counted, the bound kept.
    crowded = _raw_record(tmp_path / "twenty", waits=[_bad_wait(n) for n in range(20)])
    registry = _write_registry(tmp_path / "r20.json", [{"root": str(crowded)}])
    project = _snap(registry)["projects"][0]
    warnings = project["warnings"]
    assert len(warnings) <= 16
    assert [w for w in warnings if w.startswith("wait entry ")] == [
        _wait_finding(n + 1, n) for n in range(8)]
    assert "12 more wait entries were quarantined and are not listed" in warnings
    assert warnings[-1] == "CONTINUATION.json: 20 wait entries quarantined; closure blocked"
    assert project["state_reason"].startswith("20 wait entries quarantined; closure blocked.")
    assert project["work"]["active"] is None
    assert all(isinstance(project["work"][k], int) for k in ("queued", "blocked", "completed"))

    # What cannot be parsed at all is still UNKNOWN.
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "CONTINUATION.json").write_text("{not json", encoding="utf-8")
    registry_broken = _write_registry(tmp_path / "rb.json", [{"root": str(broken)}])
    assert _snap(registry_broken)["projects"][0]["state"] == "UNKNOWN"

    # The command line still exits 0 after a snapshot.
    done = subprocess.run(
        [sys.executable, "-B", "tools/live_dashboard.py", "--once", "--registry",
         str(_write_registry(tmp_path / "r-once.json", [{"root": str(root)}]))],
        capture_output=True, text=True, cwd=str(REPO), timeout=120,
        env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["projects"][0]["state"] == "RECOVERY_REQUIRED"


def test_dashboard_observer_ticks_keep_the_quarantine_state(tmp_path):
    """The cached path: the second tick re-derives from the record the first
    one parsed, with no file change between them, and still says recovery."""
    root = _raw_record(tmp_path / "iw", actionable=["do the thing"],
                       waits=[QUARANTINE_GOOD, _bad_wait(0)])
    registry = _write_registry(tmp_path / "r.json", [{"root": str(root)}])
    clock = _FakeClock(T0)
    observer = live_dashboard.DashboardObserver(
        registry, interval=1.0, stale_after=3600.0, derive_floor=1.0, clock=clock)
    first = observer.snapshot()["projects"][0]
    clock.now = T0 + 30.0
    observer.refresh()
    second = observer.snapshot()["projects"][0]
    for tick in (first, second):
        assert tick["state"] == "RECOVERY_REQUIRED"
        assert tick["state_reason"].startswith("1 wait entry quarantined; closure blocked.")
        assert tick["warnings"][-1] == (
            "CONTINUATION.json: 1 wait entry quarantined; closure blocked")


def _crowded_project(tmp_path, name, waits):
    """Sixteen invalid worker rows and nine quarantined capacity pools: the
    capacity lines come first and fill most of the bound before any wait line."""
    root = _raw_record(tmp_path / name, actionable=["consume the survey"],
                       evidence={"workers": [f"not a row {n}" for n in range(16)]},
                       **({"waits": waits} if waits is not None else {}))
    bad = [{"pool_id": f"bad-{n}", "kind": "independent", "window": "weekly",
            "provider_id": float("nan")} for n in range(9)]
    (root / "CAPACITY.json").write_text(json.dumps(
        {"schema": "runtime-pack-capacity-1", "pools": bad}))
    return _write_registry(tmp_path / f"registry-{name}.json", [{"root": str(root)}])


def test_wait_quarantine_count_survives_crowded_warnings(tmp_path):
    import mission_control_server

    # The same project with no malformed wait is a record 2.6.0 reads: its
    # warnings are the capacity lines, then the record's own.
    control = _snap(_crowded_project(tmp_path, "control", None))["projects"][0]["warnings"]
    assert len(control) == 16
    assert sum("bad-" in w for w in control[:9]) == 8
    assert "1 more capacity record entries were quarantined" in control[8]
    # No trailing line in 2.6.0, so 15 lines are shown and the 16th counts the
    # rest: the record's own warnings number that count plus the six shown.
    assert control[15].endswith(" more warnings are not shown"), control[15]
    record_warnings = int(control[15].split()[0]) + 6
    first_record_warning = control[9]
    not_established = ("the number of running workers is not established ({} quarantined); an "
                       "unreadable observation is not proof of zero")

    registry = _crowded_project(tmp_path, "three", [_bad_wait(n) for n in range(3)])
    warnings = _snap(registry)["projects"][0]["warnings"]
    assert len(warnings) == 16
    assert warnings[:9] == control[:9], "the capacity lines lost their place at the head"
    assert warnings[9:12] == [_wait_finding(n + 1, n) for n in range(3)]
    assert warnings[12] == not_established.format(_entries(3))
    assert warnings[13] == first_record_warning
    # 9 capacity + 3 wait + 1 + the record's own lines, 14 shown beside the
    # reserved one: every hidden line is the record's own. Wait findings are
    # present, so the note names their hidden count even when it is 0.
    assert warnings[14] == (f"{record_warnings - 1} more warnings are not shown, "
                            "0 of them wait quarantine findings")
    assert warnings[15] == "CONTINUATION.json: 3 wait entries quarantined; closure blocked"

    # Mission Control, imported and not edited, keeps the reserved line inside
    # its own head slice, and reads its additive fields from the admitted record.
    observed = mission_control_server.MissionControlObserver(
        registry, clock=lambda: T0).snapshot()["projects"][0]
    assert observed["warnings"][:16] == warnings
    assert "CONTINUATION.json: 3 wait entries quarantined; closure blocked" in observed["warnings"]
    assert observed["state"] == "RECOVERY_REQUIRED"
    for field in ("mission", "coordination"):
        reading = json.dumps(observed[field])
        assert "could not be read" not in reading, field
        assert f"declares no evidence.{field}" in reading, field

    # Ten malformed waits: the wait lines alone overflow, and the omitted note
    # counts the hidden wait findings separately and exactly.
    warnings = _snap(_crowded_project(tmp_path, "ten", [_bad_wait(n) for n in range(10)])
                     )["projects"][0]["warnings"]
    assert len(warnings) == 16
    assert warnings[:9] == control[:9]
    assert warnings[9:14] == [_wait_finding(n + 1, n) for n in range(5)]
    # Shown: 9 capacity + 5 wait. Hidden: 3 findings + the "2 more" line, the
    # not-established line and every record line.
    assert warnings[14] == (f"{4 + 1 + record_warnings} more warnings are not shown, "
                            "4 of them wait quarantine findings")
    assert warnings[15] == "CONTINUATION.json: 10 wait entries quarantined; closure blocked"


# --- the 2.6.0 answer differential (the baseline trees) -------------------------------
#
# Defined here rather than shared, because the shared fixture module is not this
# file's to edit. Both trees are `git archive` of the manifest's
# `baseline_revision`; the candidate takes this working tree's `tools/*.py`.
# Both sides run with one hash seed; the only text normalisation is each tree's
# own root -> `<ROOT>`. `--once` reads the wall clock and offers no `--now`, so
# both readers are called as libraries with one fixed clock instead.

def _baseline_revision() -> str:
    import re

    stated = str(json.loads((REPO / "PACK_MANIFEST.json").read_text(encoding="utf-8"))
                 .get("baseline_revision") or "")
    found = re.match(r"[0-9a-f]{40}", stated)
    assert found, "PACK_MANIFEST.json baseline_revision does not begin with a full revision"
    return found.group(0)


def _quiet_env():
    return dict(os.environ, PYTHONDONTWRITEBYTECODE="1", GIT_OPTIONAL_LOCKS="0",
                PYTHONHASHSEED="0")


@pytest.fixture(scope="module")
def baseline_trees(tmp_path_factory):
    import io
    import shutil
    import tarfile

    archive = subprocess.run(
        ["git", "archive", "--format=tar", _baseline_revision()], cwd=str(REPO),
        capture_output=True, check=True, timeout=600, env=_quiet_env()).stdout
    trees = {}
    for side in ("baseline", "candidate"):
        root = tmp_path_factory.mktemp(side)
        with tarfile.open(fileobj=io.BytesIO(archive)) as bundle:
            bundle.extractall(root, filter="data")
        trees[side] = root
    for source in sorted((REPO / "tools").glob("*.py")):
        shutil.copyfile(source, trees["candidate"] / "tools" / source.name)
    return trees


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


_SNAPSHOTS = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
import live_dashboard, mission_control_server
registry, now = sys.argv[2], float(sys.argv[3])
print(json.dumps(live_dashboard.build_snapshot(registry, now=now), indent=1, sort_keys=True))
observer = mission_control_server.MissionControlObserver(registry, clock=lambda: now)
print(json.dumps(observer.snapshot(), indent=1, sort_keys=True))
"""


def test_dashboard_and_mission_control_answer_as_the_baseline_where_it_accepted(
        tmp_path, baseline_trees):
    """Clean records and the records with falsy `waits`: the dashboard snapshot
    and the Mission Control snapshot, at one fixed moment, are 2.6.0's."""
    import difflib

    projects = [{"name": "clean", "root": str(_raw_record(
        tmp_path / "clean", actionable=["next"],
        waits=[QUARANTINE_GOOD, dict(QUARANTINE_GOOD, job_id="second")],
        blockers=[{"kind": "human", "detail": "a decision", "hitl_row": 2, "blocks": ["later"]}],
        evidence={"candidate": "abc", "suite": "green"}))}]
    for name, waits in (("W0", None), ("W1", {}), ("W2", "null"), ("W3", ""), ("W4", 0),
                        ("W5", []), ("W6", False), ("W7", 0.0)):
        fields = {} if name == "W0" else {"waits": None if waits == "null" else waits}
        projects.append({"name": name, "root": str(_raw_record(tmp_path / name, **fields))})
    # The three F1 records with their malformed wait removed.
    for name, fields in (("F1a", {"terminal": True, "waits": []}), ("F1b", {"waits": []}),
                         ("F1c", {"waits": [QUARANTINE_GOOD]})):
        projects.append({"name": f"{name} admitted",
                         "root": str(_raw_record(tmp_path / f"{name}-admitted", **fields))})
    registry = _write_registry(tmp_path / "registry.json", projects)

    answers = {}
    for side, root in baseline_trees.items():
        done = subprocess.run(
            [sys.executable, "-B", "-c", _SNAPSHOTS, str(root / "tools"), str(registry), str(T0)],
            cwd=str(tmp_path), capture_output=True, timeout=600, env=_quiet_env())
        answers[side] = _answer_text(done, root)
    assert answers["baseline"].startswith("exit 0\n"), answers["baseline"][-2000:]
    assert '"mission"' in answers["baseline"] and "BLOCKED_ON_HUMAN" in answers["baseline"]
    assert answers["candidate"] == answers["baseline"], "".join(difflib.unified_diff(
        answers["baseline"].splitlines(keepends=True),
        answers["candidate"].splitlines(keepends=True), "2.6.0", "candidate", n=1))[:3000]
