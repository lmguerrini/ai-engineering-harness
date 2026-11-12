"""The golden test and the negative one, which are the whole argument.

Golden: rebuild the view from durable state alone. Negative: there is nothing
else to mutate, because the projection stores nothing — which is asserted
rather than described, by hashing the tree before and after.
"""

import dataclasses
import hashlib
import json
import subprocess
import sys

import re

import pytest

import continuation
import projection
import provider_state
import task_output
from continuation import Blocker, ContinuationRecord, State, Wait, WaitKind


def _tree_digest(root):
    """Every file under a directory, by path and content."""
    digest = hashlib.sha256()
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        digest.update(str(path.relative_to(root)).encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


@pytest.fixture
def project_root(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "PROJECT.yaml").write_text(
        "project:\n  name: example\n  repo_path: .\n"
        "publication:\n  intent: internal\n",
        encoding="utf-8",
    )
    continuation.save(
        ContinuationRecord(
            capability="CAP-EXAMPLE", updated_at=continuation.now(),
            actionable=("close the capability",),
            blockers=(Blocker(kind="human", detail="the freeze decision", hitl_row=2),),
        ),
        root / "CONTINUATION.json",
    )
    (root / "CAPACITY.json").write_text(json.dumps({
        "pools": [{"pool_id": "shared", "kind": "shared_with_coordinator", "window": "rolling",
                   "remaining": "UNKNOWN", "active_workers": 1, "observed_at": "2026-09-03T04:00Z"}],
        "reserve": {"coordinator": 10},
    }), encoding="utf-8")
    return root


# --- the golden test ------------------------------------------------------------


def test_the_view_is_rebuilt_from_durable_state_alone(project_root):
    """Two invocations, no state carried between them, one answer. There is no
    cache to warm and none to go stale."""
    first = projection.project(project_root).render()
    second = projection.project(project_root).render()
    assert first == second
    assert "CAP-EXAMPLE" in first
    assert State.BLOCKED_ON_HUMAN in first
    assert "row 2" in first


def test_the_view_follows_the_durable_state_when_it_changes(project_root):
    """The other half of golden: identical output could also mean it reads
    nothing at all."""
    before = projection.project(project_root).render()
    continuation.save(
        ContinuationRecord(capability="CAP-EXAMPLE", updated_at=continuation.now(),
                           actionable=("close the capability",)),
        project_root / "CONTINUATION.json",
    )
    after = projection.project(project_root).render()
    assert before != after
    assert State.SILENT_IDLE in after and "DEFECT" in after


def test_routing_panel_keeps_historical_grade_beside_live_runtime_state(project_root):
    identity = ("surface-x", "family-x", "client-x", "model-x", "high",
                "read-only", "none", "subscription")
    observation = {
        "configuration": "surface=surface-x family=family-x client=client-x "
                         "model=model-x model_observed=model-x "
                         "identity_method=execution_surface_turn_record auth=subscription "
                         "effort_observed=high isolation=read-only network=none build=1.0.0",
        "task_class": "T", "outcome": "validated", "qualification_basis": "field",
    }
    (project_root / "observations.jsonl").write_text(
        json.dumps(observation) + "\n", encoding="utf-8")
    with (project_root / "PROJECT.yaml").open("a", encoding="utf-8") as contract:
        contract.write("routing:\n  observations: observations.jsonl\n")
    baseline = projection.project(project_root).render()
    assert "model-x" in baseline and "UNKNOWN here" in baseline
    observed = provider_state.RuntimeState(identity, "NOT_INSTALLED", 100.0,
                                           "adapter-x", "observed")
    supplied = projection.project(project_root, runtime_states=[observed]).render()
    assert "live runtime state: NOT_INSTALLED; grade above is historical" in supplied
    assert "provisional" in supplied
    available = dataclasses.replace(observed, state="AVAILABLE")
    panel = projection._routing_panel(project_root / "PROJECT.yaml", [available])
    live = next(line for line in panel.rows() if "live runtime state:" in line.text)
    assert live.text.startswith("live runtime state: AVAILABLE")
    assert live.tone == projection.Tone.GOOD
    import qualification
    original = getattr(qualification, "_observation_reading", None)
    assert original is not None, "qualification._observation_reading does not exist"
    def unqualified(path):
        grades, priors, rows, findings = original(path)
        return ({key: dataclasses.replace(grade, grade="unprobed")
                 for key, grade in grades.items()}, priors, rows, findings)
    qualification._observation_reading = unqualified
    try:
        panel = projection._routing_panel(project_root / "PROJECT.yaml", [available])
    finally:
        qualification._observation_reading = original
    live = next(line for line in panel.rows() if "live runtime state:" in line.text)
    assert live.text.startswith("live runtime state: UNQUALIFIED")
    assert live.tone != projection.Tone.GOOD
    assert projection.project(project_root).render() == baseline


# --- the negative test ------------------------------------------------------------


def test_rendering_writes_nothing_at_all(project_root):
    """A projection that persisted anything would have state of its own, and
    state of its own is how a projection becomes a second record. Asserted by
    hashing the tree, not by reading the source."""
    before = _tree_digest(project_root)
    projection.project(project_root).render()
    projection._cli([str(project_root)])
    assert _tree_digest(project_root) == before


def test_the_module_has_no_write_verb(project_root):
    names = set(dir(projection))
    for forbidden in ("save", "write", "cache", "snapshot", "persist", "update", "store",
                      "serve", "watch", "run_server"):
        assert forbidden not in names, f"projection gained {forbidden!r}"


def test_the_module_derives_nothing_of_its_own(project_root):
    """Every answer is delegated. Two derivations of one fact eventually
    disagree, and the disagreement is the thing this ordering exists to make
    impossible rather than adjudicable.

    **Asserted by watching the calls happen, not by grepping for their names.**
    A blind reader deleted `projection.project` outright and this test still
    passed, because searching source text asks whether a string is present and
    not whether anything runs. Sixth appearance in this release of a check that
    passed for a reason it did not state.
    """
    import continuation as _c
    import task_output as _t

    # A FIXTURE THAT REACHES BOTH OWNERS. The first version used a project with
    # no output-root wait, so `task_output.classify` was never called and the
    # test could not have noticed if the projection had stopped delegating to
    # it — an independent reader replaced that function with one that raises and
    # the test still passed.
    root = project_root / "worker-output"
    contract = _t.OutputContract("survey", root, max_bytes_per_write=64)
    _t.claim_root(contract)
    _t.materialise(contract, 0, "a finding")
    _continuation.save(_continuation.ContinuationRecord(
        capability="C1", updated_at=_continuation.now(),
        waits=(_continuation.Wait(job_id="survey", kind=_continuation.WaitKind.OUTPUT_ROOT,
                                  path=str(root), task_id="survey", max_bytes_per_write=64,
                                  expects="the survey", not_beyond_seconds=3600,
                                  declared_at=_continuation.now()),)),
        project_root / "CONTINUATION.json")

    called = []
    real_derive, real_classify = _c.derive, _t.classify
    _c.derive = lambda *a, **k: (called.append("continuation.derive"), real_derive(*a, **k))[1]
    _t.classify = lambda *a, **k: (called.append("task_output.classify"), real_classify(*a, **k))[1]
    try:
        projection.project(project_root).render()
    finally:
        _c.derive, _t.classify = real_derive, real_classify

    assert "continuation.derive" in called, "the owner of coordinator state was never asked"
    assert "task_output.classify" in called, "the owner of output recovery was never asked"

    source = (
        __import__("pathlib").Path(projection.__file__).read_text(encoding="utf-8"))
    for owner in ("continuation.derive", "task_output.classify", "pack_pin.verify_pin"):
        assert owner in source, f"{owner} is the owner of its question and must be called"
    # And it must not reimplement the state vocabulary it renders.
    for state in (State.SILENT_IDLE, State.COMPLETED_NOT_CONSUMED, State.RECOVERY_REQUIRED):
        assert f'"{state}"' not in source, (
            f"{state} is spelled out here instead of coming from the module that owns it"
        )


def test_the_projection_reports_the_same_state_the_owner_derives(project_root):
    """Disagreement is a defect here, always — so the view is asserted against
    the deriving module rather than against a hand-written expectation."""
    record = continuation.load(project_root / "CONTINUATION.json")
    owner_says = continuation.derive(record, relative_to=project_root).state
    assert owner_says in projection.project(project_root).render()


# --- what it could not read ---------------------------------------------------------


def test_a_missing_continuation_record_is_unknown_and_not_a_resting_state(tmp_path):
    root = tmp_path / "bare"
    root.mkdir()
    view = projection.project(root)
    rendered = view.render()
    assert "not the same as there being nothing to do" in rendered
    # Asserted against the UNKNOWN list rather than against the text. Moving
    # the same sentence from `unknown` to `lines` renders almost identically
    # and changes the verdict, which is exactly the confusion the whole
    # projection exists to avoid — and a mutation proved the text assertion
    # could not see it.
    # Matched on the liveness panel's own phrasing. A looser substring also
    # matched the OUTPUT panel's unknown, so the assertion held while the
    # liveness panel had quietly stopped reporting one — two panels, one
    # sentence fragment, and a test that could not tell them apart.
    assert any("not the same as there being nothing to do" in item for item in view.unknowns)
    assert projection._cli([str(root)]) == 1


def test_an_absent_capacity_observation_says_unknown_rather_than_zero(project_root):
    (project_root / "CAPACITY.json").unlink()
    view = projection.project(project_root)
    assert "is not zero" in view.render()
    assert any("no capacity observation" in item for item in view.unknowns), (
        "an absence rendered as an ordinary line is an absence a reader will read as a reading"
    )


#: What a CAPACITY.json no `capacity_record.py` wrote renders as, pinned BEFORE the
#: observation-bearing shape was added to this panel. A pool that carries no
#: observation is a 2.5.0-shaped declaration, and the migration is only additive
#: if that shape renders byte for byte as it always has — a coordinator who does
#: not adopt the new writer must not wake up to a different console.
_CAPACITY_250_PANEL = (
    "── capacity ──────────────────────────────────────────────────\n"
    "  shared [shared_with_coordinator/rolling]: UNKNOWN units remaining, 1 active, "
    "resets UNKNOWN, observed 2026-09-03T04:00Z\n"
    "  independent [independent/weekly]: 340 requests remaining, 0 active, "
    "resets 2026-09-07T00:00:00Z, observed 2026-09-03T04:00:00Z\n"
    "  reserve: coordinator 10.0, consumption UNKNOWN, repair and audit UNKNOWN"
    "  (partial, so the total is UNKNOWN)"
)


def test_a_capacity_declaration_with_no_observations_renders_byte_identically(tmp_path):
    import json as _json

    (tmp_path / "CAPACITY.json").write_text(_json.dumps({
        "pools": [
            {"pool_id": "shared", "kind": "shared_with_coordinator", "window": "rolling",
             "remaining": "UNKNOWN", "active_workers": 1, "observed_at": "2026-09-03T04:00Z"},
            {"pool_id": "independent", "kind": "independent", "window": "weekly",
             "remaining": 340, "unit": "requests", "observed_at": "2026-09-03T04:00:00Z",
             "resets_at": "2026-09-07T00:00:00Z", "active_workers": 0},
        ],
        "reserve": {"coordinator": 10},
    }))
    assert projection._capacity_panel(tmp_path / "CAPACITY.json").render() == \
        _CAPACITY_250_PANEL


def test_a_legacy_requests_unit_keeps_its_pool_line_byte_identical(tmp_path):
    (tmp_path / "CAPACITY.json").write_text(json.dumps({
        "pools": [{
            "pool_id": "independent", "kind": "independent", "window": "weekly",
            "remaining": 340, "unit": "requests", "observed_at": "2026-09-03T00:00:00Z",
            "resets_at": "2026-09-07T00:00:00Z", "active_workers": 0,
        }],
        "reserve": {},
    }))
    rendered = projection._capacity_panel(tmp_path / "CAPACITY.json").render()
    assert ("  independent [independent/weekly]: 340 requests remaining, 0 active, "
            "resets 2026-09-07T00:00:00Z, observed 2026-09-03T00:00:00Z") in rendered


@pytest.mark.parametrize("resets_at, observed_at, expected_reset, expected_observed", [
    (0, 0.0, "UNKNOWN", "UNKNOWN"),
    (123, 456.5, 123, 456.5),
    ("0", "2026-09-03T04:00Z", "0", "2026-09-03T04:00Z"),
])
def test_legacy_pool_zero_time_is_unknown_without_changing_other_times(
        tmp_path, resets_at, observed_at, expected_reset, expected_observed):
    path = tmp_path / "CAPACITY.json"
    path.write_text(json.dumps({"pools": [{
        "pool_id": "independent", "kind": "independent", "window": "weekly",
        "remaining": "UNKNOWN", "resets_at": resets_at, "observed_at": observed_at,
    }]}), encoding="utf-8")
    panel = projection._capacity_panel(path)
    assert f"resets {expected_reset}, observed {expected_observed}" in panel.render()
    cell = next(c for c in panel.cells if c.label == "capacity independent")
    assert cell.fields["resets"] == str(expected_reset)
    assert cell.fields["observed"] == str(expected_observed)


def test_nonfinite_legacy_pool_times_render_unknown(tmp_path):
    path = tmp_path / "CAPACITY.json"
    path.write_text(json.dumps({"pools": [{
        "pool_id": "independent", "kind": "independent", "window": "weekly",
        "remaining": "UNKNOWN", "resets_at": float("nan"),
        "observed_at": float("inf"),
    }]}), encoding="utf-8")
    assert '"resets_at": NaN' in path.read_text(encoding="utf-8")
    panel = projection._capacity_panel(path)
    assert ("  independent [independent/weekly]: UNKNOWN units remaining, 0 active, "
            "resets UNKNOWN, observed UNKNOWN") in panel.render()
    cell = next(c for c in panel.cells if c.label == "capacity independent")
    assert cell.fields["resets"] == "UNKNOWN"
    assert cell.fields["observed"] == "UNKNOWN"


@pytest.mark.parametrize("resets_at, observed_at", [
    (10 ** 309, -(10 ** 309)), ("nan", "inf"), ("-Infinity", "NaN"),
    ([float("nan")], {"epoch": float("inf")}), (True, False)],
    ids=["integers too large for a float", "spelled lowercase", "spelled as JSON literals",
         "a list and a mapping", "booleans"])
def test_legacy_pool_times_that_name_no_finite_instant_render_unknown(tmp_path, resets_at, observed_at):
    """A number too large for a float, or text that spells a non-finite
    number, names no instant: the line and the cell read UNKNOWN, and the panel
    is rendered rather than lost to an exception."""
    path = tmp_path / "CAPACITY.json"
    path.write_text(json.dumps({"pools": [{
        "pool_id": "independent", "kind": "independent", "window": "weekly",
        "remaining": "UNKNOWN", "resets_at": resets_at, "observed_at": observed_at,
    }]}), encoding="utf-8")
    panel = projection._capacity_panel(path)
    assert ("  independent [independent/weekly]: UNKNOWN units remaining, 0 active, "
            "resets UNKNOWN, observed UNKNOWN") in panel.render()
    cell = next(c for c in panel.cells if c.label == "capacity independent")
    assert cell.fields["resets"] == "UNKNOWN"
    assert cell.fields["observed"] == "UNKNOWN"


def _observed_capacity(tmp_path, observed_at, *, windows=None):
    """A CAPACITY.json holding one observation-bearing pool, written through the
    model that owns the shape rather than hand-typed JSON a test would drift
    from."""
    import capacity
    import resource_observation

    observation = resource_observation.from_provider_quota({
        "schema": "runtime-pack-quota-1",
        "provider_id": "provider-a", "billing_pool_id": "pool-a",
        "observed_at": observed_at,
        "windows": windows if windows is not None else [
            {"name": "rolling_5h", "used_percentage": 62.5, "remaining_percentage": 37.5,
             "resets_at": observed_at + 3600},
            {"name": "weekly", "availability": "UNAVAILABLE"},
        ],
    })
    pool = capacity.pool_from_observation(
        observation, pool_id="pool-a", kind="independent", window="rolling",
        window_name="rolling_5h", billing_mode="subscription", provider_id="provider-a")
    (tmp_path / "CAPACITY.json").write_text(json.dumps({
        "pools": [dataclasses.asdict(pool)], "reserve": {"coordinator": 10}}))
    return tmp_path / "CAPACITY.json"


def test_shipped_capacity_template_does_not_repeat_remaining(tmp_path):
    import shutil

    template = __import__("pathlib").Path(projection.__file__).parent.parent / \
        "templates" / "CAPACITY.json.template"
    path = tmp_path / "CAPACITY.json"
    shutil.copyfile(template, path)
    pool_line = next(line for line in projection._capacity_panel(path).render().splitlines()
                     if line.startswith("  pool-a ["))
    assert pool_line.count("percent of the window remaining,") == 1


@pytest.mark.parametrize("observed", [False, True], ids=["legacy", "observed"])
def test_capacity_remaining_suffix_follows_the_trimmed_unit_word_boundary(tmp_path, observed):
    """Only a case-sensitive, whole-word `remaining` at the trimmed end omits the suffix."""
    units = (
        ("requests", "requests remaining,"),
        ("units", "units remaining,"),
        ("percent of the window remaining", "percent of the window remaining,"),
        ("percent of the window remaining  ", "percent of the window remaining  ,"),
        ("remainingness", "remainingness remaining,"),
        ("remaining credits", "remaining credits remaining,"),
        ("tokens remaining", "tokens remaining,"),
        ("Remaining", "Remaining remaining,"),
        ("nonremaining", "nonremaining remaining,"),
        ("units_remaining", "units_remaining remaining,"),
    )
    for index, (unit, expected) in enumerate(units):
        path = tmp_path / f"CAPACITY-{index}.json"
        if observed:
            _observed_capacity(tmp_path, 1780000000)
            path = tmp_path / "CAPACITY.json"
            record = json.loads(path.read_text(encoding="utf-8"))
            record["pools"][0]["unit"] = unit
            path.write_text(json.dumps(record), encoding="utf-8")
        else:
            path.write_text(json.dumps({
                "pools": [{
                    "pool_id": "legacy", "kind": "independent", "window": "weekly",
                    "remaining": 340, "unit": unit, "observed_at": "2026-09-03T00:00:00Z",
                    "resets_at": "2026-09-07T00:00:00Z", "active_workers": 0,
                }],
                "reserve": {},
            }), encoding="utf-8")

        pool_line = next(line for line in projection._capacity_panel(path).render().splitlines()
                         if line.startswith("  pool-a [") or line.startswith("  legacy ["))
        assert expected in pool_line


def test_pool_from_observation_renders_one_remaining(tmp_path):
    path = _observed_capacity(tmp_path, 946684800.0)
    pool_line = next(line for line in projection._capacity_panel(path).render().splitlines()
                     if line.startswith("  pool-a ["))
    assert pool_line.count("remaining") == 1
    assert "remaining remaining" not in pool_line


def test_an_observation_bearing_pool_renders_its_windows_and_freshness(tmp_path):
    """The migration, rendered: a pool that carries an observation shows the
    windows its source exposed, the windows it did not, how the pool is paid
    for and who was read — and the freshness verdict travels with the figure
    rather than living only in the line above it."""
    import time as _time

    clock = _time.time()
    path = _observed_capacity(tmp_path, clock - 60)
    rendered = projection._capacity_panel(path).render()

    assert "0 active · FRESH" in rendered
    assert "rolling_5h: 62.5% used / 37.5% left · resets " in rendered
    assert "· FRESH (age 1m)" in rendered
    # A window the source does not expose is named as such, never absent.
    assert "weekly: UNAVAILABLE (not exposed by the source)" in rendered
    assert ("billing subscription · provider provider-a · provenance provider_endpoint"
            in rendered)

    cell = next(c for c in projection._capacity_panel(path).cells
                if c.label == "capacity pool-a")
    assert cell.fields["freshness"] == "FRESH"
    assert cell.fields["billing_mode"] == "subscription"
    assert cell.fields["provider_id"] == "provider-a"
    assert cell.note == "0 active · FRESH"


@pytest.mark.parametrize("used", [float("nan"), float("inf"), float("-inf")],
                         ids=["NaN", "Infinity", "negative Infinity"])
def test_a_nonfinite_observed_percentage_renders_unknown(tmp_path, used):
    """The JSON reader accepts non-finite literals, but a rendered percentage
    must name a finite measurement rather than display NaN or infinity."""
    import time as _time

    path = _observed_capacity(tmp_path, _time.time() - 60)
    record = json.loads(path.read_text(encoding="utf-8"))
    record["pools"][0]["observation"]["windows"][0]["used_percentage"] = used
    path.write_text(json.dumps(record), encoding="utf-8")
    if used != used:
        assert '"used_percentage": NaN' in path.read_text(encoding="utf-8")
    rendered = projection._capacity_panel(path).render()
    assert "rolling_5h: UNKNOWN used / 37.5% left" in rendered


@pytest.mark.parametrize("instant", [float("nan"), float("inf"), float("-inf")],
                         ids=["NaN", "Infinity", "negative Infinity"])
def test_a_nonfinite_observation_instant_renders_an_unknown_age(tmp_path, instant):
    """An observation instant that is not finite names no moment: its age is
    UNKNOWN, never an overflow that stops the panel and never a zero age that
    reads as a fresh reading."""
    import time as _time

    path = _observed_capacity(tmp_path, _time.time() - 60)
    record = json.loads(path.read_text(encoding="utf-8"))
    record["pools"][0]["observation"]["observed_at"] = instant
    path.write_text(json.dumps(record), encoding="utf-8")
    rendered = projection._capacity_panel(path).render()
    assert "(age UNKNOWN)" in rendered
    assert "(age 0m)" not in rendered


def test_a_nonfinite_provider_id_is_reported_without_rendering_nan(tmp_path):
    import time as _time

    path = _observed_capacity(tmp_path, _time.time() - 60)
    document = json.loads(path.read_text(encoding="utf-8"))
    document["pools"][0]["provider_id"] = float("nan")
    path.write_text(json.dumps(document), encoding="utf-8")

    panel = projection._capacity_panel(path)
    rendered = panel.render()
    assert "nan" not in rendered.lower()
    assert any("provider_id" in note and "could not be read" in note
               for note in panel.unknown)
    assert not any(cell.label == "capacity pool-a" for cell in panel.cells)


def test_observation_figures_too_large_for_a_float_render_unknown(tmp_path):
    """JSON integers have no size limit, and one too large for a float makes
    even a finiteness test raise. The window figures and the age read UNKNOWN
    and the panel is still rendered."""
    import time as _time

    path = _observed_capacity(tmp_path, _time.time() - 60)
    record = json.loads(path.read_text(encoding="utf-8"))
    record["pools"][0]["observation"]["windows"][0]["used_percentage"] = 10 ** 309
    record["pools"][0]["observation"]["observed_at"] = 10 ** 309
    path.write_text(json.dumps(record), encoding="utf-8")
    rendered = projection._capacity_panel(path).render()
    assert "rolling_5h: UNKNOWN used / 37.5% left" in rendered
    assert "(age UNKNOWN)" in rendered


def test_a_stale_observation_is_rendered_as_stale_never_as_live(tmp_path):
    """A reading from the year 2000 cannot render as a current figure (D33):
    the verdict is computed at read time against the reading's own horizon, so
    it is STALE no matter how confidently the remaining percentage reads."""
    path = _observed_capacity(tmp_path, 946684800.0)
    rendered = projection._capacity_panel(path).render()
    assert "0 active · STALE" in rendered
    assert "· STALE (age " in rendered
    cell = next(c for c in projection._capacity_panel(path).cells
                if c.label == "capacity pool-a")
    assert cell.fields["freshness"] == "STALE"


def test_each_rendered_capacity_window_has_one_of_the_four_freshness_states(tmp_path):
    """Every observed window carries exactly one freshness verdict, including
    UNKNOWN when its age cannot be determined."""
    import time as _time

    cases = (
        ("fresh", _time.time() - 60,
         {"name": "rolling_5h", "used_percentage": 60, "remaining_percentage": 40}),
        ("stale", 946684800.0,
         {"name": "rolling_5h", "used_percentage": 60, "remaining_percentage": 40}),
        ("unknown", _time.time() + 3600,
         {"name": "rolling_5h", "used_percentage": 60, "remaining_percentage": 40}),
        ("unavailable", _time.time() - 60,
         {"name": "rolling_5h", "availability": "UNAVAILABLE"}),
    )
    states = ("FRESH", "STALE", "UNKNOWN", "UNAVAILABLE")
    rendered = []
    for name, observed_at, window in cases:
        case_dir = tmp_path / name
        case_dir.mkdir()
        path = _observed_capacity(case_dir, observed_at, windows=[window])
        rendered.extend(line.strip() for line in projection._capacity_panel(path).render().splitlines()
                        if line.strip().startswith("rolling_5h:"))

    assert len(rendered) == 4
    for (name, _, _), line in zip(cases, rendered):
        carried = [state for state in states if
                   re.search(rf"· {state} \(age |: {state} \(not exposed by the source\)", line)]
        assert len(carried) == 1, f"{name} rendered {carried!r}: {line}"
    assert [next(state for state in states if
                 re.search(rf"· {state} \(age |: {state} \(not exposed by the source\)", line))
            for line in rendered] == ["FRESH", "STALE", "UNKNOWN", "UNAVAILABLE"]


def test_an_unreadable_contract_is_reported_rather_than_skipped(project_root):
    (project_root / "PROJECT.yaml").write_text("project:\n  - this is not a mapping\n")
    view = projection.project(project_root)
    assert any("could not be read" in item for item in view.unknowns)


def test_a_pin_that_does_not_verify_is_said_plainly(project_root, tmp_path):
    (project_root / "PROJECT.yaml").write_text(
        "project:\n  repo_path: .\n"
        f"pack:\n  root_path: {tmp_path / 'no-such-release'}\n"
        "  version_adopted: 9.9.9\n  sha_adopted: " + "a" * 40 + "\n"
        "  tree_digest_sha256: " + "b" * 64 + "\n  state_adopted: QUALIFIED_AND_FROZEN\n"
    )
    rendered = projection.project(project_root).render()
    assert "PIN DOES NOT VERIFY" in rendered or "could not be checked" in rendered


# --- durable output, delegated ---------------------------------------------------------


def test_output_roots_are_classified_by_the_module_that_owns_the_question(project_root):
    contract = task_output.OutputContract(
        task_id="batch", output_root=project_root / "out", max_bytes_per_write=64)
    task_output.claim_root(contract)
    task_output.materialise(contract, 0, "a chunk")
    continuation.save(
        ContinuationRecord(
            capability="CAP-EXAMPLE", updated_at=continuation.now(),
            waits=(Wait(job_id="batch", kind=WaitKind.OUTPUT_ROOT, path=str(contract.output_root),
                        task_id="batch", max_bytes_per_write=64, expects="records", not_beyond_seconds=1800),),
        ),
        project_root / "CONTINUATION.json",
    )
    rendered = projection.project(project_root).render()
    assert task_output.RecoveryState.FAILED_WITH_PARTIAL_DURABLE_OUTPUT in rendered


# --- it is a renderer, not a service -------------------------------------------------


def test_one_invocation_answers_and_exits(project_root):
    """No port, no daemon, no loop. Removing this capability is deleting a file
    nothing else imports."""
    result = subprocess.run(
        [sys.executable, "tools/projection.py", str(project_root)],
        capture_output=True, text=True, timeout=60,
        cwd=str(__import__("pathlib").Path(projection.__file__).parent.parent),
    )
    assert result.returncode in (0, 1)
    assert "RUNTIME PACK — PROJECTION" in result.stdout
    assert "Rebuilt from durable state" in result.stdout


def test_no_runtime_tool_module_imports_it():
    """Easy to disable and easy to remove is a structural property, not a
    promise.

    Named precisely, because the loose form of the claim — *nothing imports it*
    — is false and an auditor said so: this module imports it, and so does
    `test_silent_idle_closure`. Tests importing a module is what tests are for.
    The property is that no RUNTIME tool module does, so deleting the file
    breaks no checker."""
    import pathlib

    # THE VIEW LAYER IS TWO FILES NOW. `console.py` composes exactly this
    # module's page per project rather than rendering a second reading of the
    # same state, so it depends on it by construction. The property is
    # unchanged and says so precisely: no CHECKER depends on either, and
    # deleting both breaks nothing that decides anything.
    view = {"projection.py", "console.py"}
    tools = pathlib.Path(projection.__file__).parent
    importers = [
        path.name for path in tools.glob("*.py")
        if path.name not in view
        and re.search(r"^\s*(import|from) (projection|console)\b",
                      path.read_text(encoding="utf-8"), re.M)
    ]
    assert importers == [], f"these depend on the view layer: {importers}"


def test_the_view_says_which_direction_a_disagreement_resolves(project_root):
    assert "THIS is the defect" in projection.project(project_root).render()


# --- falsifying the projection ---------------------------------------------------
#
# A dashboard is believed. That is its whole value and its whole hazard, so the
# adverse cases below are the ones where being believed is expensive: a stale
# record, a missing field, a malformed one, a coordinator that vanished, a
# result nobody took up. In each, the requirement is the same and it is not
# "render something reasonable" — it is SAY WHAT COULD NOT BE ESTABLISHED.

import json as _json
from pathlib import Path as _Path

import continuation as _continuation


def _record(tmp_path, **fields):
    fields.setdefault("capability", "C1")
    fields.setdefault("updated_at", _continuation.now())
    record = _continuation.ContinuationRecord(**fields)
    path = tmp_path / "CONTINUATION.json"
    _continuation.save(record, path)
    return path


def test_a_record_written_hours_ago_is_labelled_stale(tmp_path):
    """The objection this whole module was built against: *a projection over a
    state nothing transitions displays a stale value confidently.* The states
    above are derived from artifacts and so are current; the OBLIGATIONS are as
    the coordinator last wrote them, and how long ago that was is rendered."""
    _record(tmp_path, updated_at="2020-01-01T00:00:00Z", actionable=("something",))
    out = projection.project(tmp_path).render()
    assert "STALE" in out
    assert "2020-01-01" in out


def test_a_record_written_moments_ago_is_not(tmp_path):
    """The bound: a warning that is always on is not a warning."""
    _record(tmp_path, actionable=("something",))
    assert "STALE" not in projection.project(tmp_path).render()


def test_an_unreadable_timestamp_is_unknown_rather_than_fresh(tmp_path):
    _record(tmp_path, updated_at="whenever", actionable=("something",))
    out = projection.project(tmp_path).render()
    assert "cannot be read" in out
    assert "min ago" not in out.split("freshness")[1]


def test_a_malformed_record_says_so_and_renders_the_rest(tmp_path):
    """One broken file must not blank the view: everything else is still
    readable, and the reader needs to know which part is missing."""
    (tmp_path / "CONTINUATION.json").write_text("{ this is not json")
    out = projection.project(tmp_path).render()
    assert "UNKNOWN" in out
    assert "the pack this projection ships in" in out, "the other panels still render"


def test_a_missing_record_is_not_rendered_as_nothing_to_do(tmp_path):
    out = projection.project(tmp_path).render()
    assert "cannot be read" in out
    assert "UNKNOWN" in out.splitlines()[4], "the headline itself says unknown"


def test_a_wait_with_no_declared_subject_is_named_as_such(tmp_path):
    """Evidence is about one tree. A reader who cannot see which tree cannot
    tell current evidence from evidence two repair rounds old — which is not
    hypothetical: it happened in this release and cost six findings' worth of
    re-execution."""
    _record(tmp_path, waits=(_continuation.Wait(
        job_id="auditor", kind=_continuation.WaitKind.HUMAN, expects="a verdict"),),
        actionable=("wait",))
    unstated = _record(tmp_path, waits=(_continuation.Wait(
        job_id="auditor", kind=_continuation.WaitKind.PROCESS, pid=1, expects="a verdict",
        not_beyond_seconds=60, declared_at=_continuation.now()),))
    out = projection.project(tmp_path).render()
    assert "does not state the revision it is about" in out


def test_a_declared_subject_is_shown(tmp_path):
    _record(tmp_path, waits=(_continuation.Wait(
        job_id="auditor", kind=_continuation.WaitKind.PROCESS, pid=1, expects="a verdict",
        subject_revision="a" * 40, subject_digest="b" * 64,
        not_beyond_seconds=60, declared_at=_continuation.now()),))
    out = projection.project(tmp_path).render()
    assert "subject: aaaaaaaaaaaa" in out
    assert "does not state the revision" not in out


def test_an_expired_deadline_is_shown_as_overdue(tmp_path):
    _record(tmp_path, waits=(_continuation.Wait(
        job_id="auditor", kind=_continuation.WaitKind.PROCESS, pid=1, expects="a verdict",
        not_beyond_seconds=1, declared_at="2020-01-01T00:00:00Z"),))
    assert "EXPIRED" in projection.project(tmp_path).render()


def test_an_undeclared_budget_is_unknown_and_not_zero(tmp_path):
    """*Zero used* is a claim. A coordinator that does not track a counter has
    not spent nothing; it has not said."""
    _record(tmp_path, actionable=("something",))
    out = projection.project(tmp_path).render()
    assert "an untracked counter is unknown" in out
    # Checked inside the budget panel, not across the whole render: a substring
    # test over everything matches a timestamp and passes for the wrong reason,
    # which is the anti-test this release has now found five times.
    panel = out.split("── budgets and standing evidence")[1].split("──")[0]
    assert "used," not in panel, "no counter was rendered as spent"


def test_a_declared_budget_shows_what_is_left(tmp_path):
    _record(tmp_path, actionable=("x",),
            budgets={"cycles": {"used": 6, "ceiling": 8, "authorised_by": "a person"}})
    out = projection.project(tmp_path).render()
    assert "6/8 used, 2 remaining" in out
    assert "raised by a person" in out


def test_a_scoped_blocker_shows_what_it_blocks_and_what_stays_runnable(tmp_path):
    """The question a reader most needs answered about a blocker is not that it
    exists — it is what it stops, and what it does not."""
    _record(tmp_path, actionable=("blocked thing", "free thing"),
            blockers=(_continuation.Blocker(kind="human", detail="a person decides",
                                            hitl_row=4, blocks=("blocked thing",)),))
    out = projection.project(tmp_path).render()
    assert "SCOPED, and it does not stop the outstanding work" in out
    assert "NEXT AUTHORISED ACTION: free thing" in out


def test_a_finished_job_nobody_read_is_the_headline(tmp_path):
    """Four of five recorded liveness recurrences were here. It is the first
    line, not a detail."""
    sentinel = tmp_path / "done"
    wait = _continuation.Wait(job_id="j", kind=_continuation.WaitKind.PATH_EXISTS,
                              path=str(sentinel), expects="a result",
                              not_beyond_seconds=3600, declared_at=_continuation.now())
    sentinel.write_text("ok")
    path = _record(tmp_path, waits=(wait,))
    out = projection.project(tmp_path).render()
    assert "A RESULT IS WAITING TO BE READ" in out


def test_silent_idle_is_never_rendered_as_a_resting_state(tmp_path):
    _record(tmp_path, actionable=("work nobody is doing",))
    out = projection.project(tmp_path).render()
    assert "SILENT_IDLE" in out
    assert "not a resting state" in out


def test_the_projection_still_writes_nothing_with_every_panel_populated(tmp_path):
    """The invariant, re-asserted over the enlarged surface: more panels is more
    code that could write, and the hash is taken around the whole render."""
    import hashlib

    _record(tmp_path, actionable=("x",), budgets={"c": {"used": 1, "ceiling": 2}},
            evidence={"suite": "green"},
            waits=(_continuation.Wait(job_id="j", kind=_continuation.WaitKind.HUMAN,
                                      expects="a decision"),))

    def fingerprint():
        digest = hashlib.sha256()
        for path in sorted(p for p in tmp_path.rglob("*") if p.is_file()):
            digest.update(str(path.relative_to(tmp_path)).encode())
            digest.update(path.read_bytes())
        return digest.hexdigest()

    before = fingerprint()
    projection.project(tmp_path).render()
    assert fingerprint() == before


# --- the same reading, in a browser ---------------------------------------------------


def test_the_page_is_self_contained_and_reaches_no_network(tmp_path):
    """A projection that fetched a stylesheet would fail differently depending on
    where it is opened, and must render the same on a machine with no route to
    anywhere."""
    _record(tmp_path, actionable=("something",))
    page = projection.render_html(projection.project(tmp_path))
    for reach in ("http://", "https://", "//cdn", "<script", "@import", "<link"):
        assert reach not in page, f"the page reaches for {reach!r}"
    assert page.startswith("<!doctype html>")
    assert "<body>" in page and "</body></html>" in page


def test_rendering_the_page_writes_nothing(tmp_path):
    """The same invariant as the text renderer, over a second renderer."""
    import hashlib

    _record(tmp_path, actionable=("x",), budgets={"c": {"used": 1, "ceiling": 2}},
            evidence={"suite": "green"})

    def fingerprint():
        digest = hashlib.sha256()
        for path in sorted(p for p in tmp_path.rglob("*") if p.is_file()):
            digest.update(str(path.relative_to(tmp_path)).encode())
            digest.update(path.read_bytes())
        return digest.hexdigest()

    before = fingerprint()
    projection.render_html(projection.project(tmp_path))
    assert fingerprint() == before


def test_every_line_the_text_view_shows_the_page_shows_too(tmp_path):
    """Two renderers over one reading. If the page can omit a line, a reader of
    the page is reading something else."""
    _record(tmp_path, actionable=("a thing to do",),
            blockers=(_continuation.Blocker(kind="human", detail="a person decides",
                                            hitl_row=4, blocks=("a thing to do",)),),
            budgets={"cycles": {"used": 6, "ceiling": 8}}, evidence={"suite": "412 passing"})
    view = projection.project(tmp_path)
    page = projection.render_html(view)
    # LABELS, TITLES AND THE HEADLINE TOO. The first version checked `Line.text`
    # and the unknown strings only — an independent reader built a page holding
    # nothing but those and it passed, with every panel title, every label and
    # the headline missing. A test for *the page shows what the text view shows*
    # that ignores most of what the text view shows is a test for something else.
    # The headline is split across the state and its sentence in the page, so
    # both halves are checked rather than the joined literal.
    state, _, sentence = view.headline.partition(":")
    assert projection._escape(state.strip()) in page
    assert projection._escape(sentence.strip()) in page
    for panel in view.panels:
        assert projection._escape(panel.title) in page, f"the page dropped the title {panel.title!r}"
        for line in panel.rows():
            assert projection._escape(line.text) in page, f"the page dropped {line.text!r}"
            if line.label:
                assert projection._escape(line.label) in page, f"the page dropped {line.label!r}"
        for item in panel.unknown:
            assert projection._escape(item) in page, f"the page dropped an UNKNOWN: {item!r}"


def test_an_unknown_is_marked_in_the_page_and_not_merely_written(tmp_path):
    """Absence of telemetry must never render as healthy. In text it is prefixed
    `UNKNOWN:`; in the page it carries a class a stylesheet colours, and losing
    that class would make an absence look like any other line."""
    _record(tmp_path, actionable=("x",))
    page = projection.render_html(projection.project(tmp_path))
    assert "class='unknown" in page or 'class="unknown' in page
    # Hoisted into the attention strip AND left in its panel: a reader who
    # scans the top sees it, and a reader who reads the panel sees it too.
    assert "needs attention" in page
    assert "count unknown" in page


def test_the_headline_tone_comes_from_the_state_and_not_from_its_wording(tmp_path):
    """A defect state must not be able to render calm because someone reworded
    its sentence."""
    def verdict_class(page):
        # The class on the VERDICT BLOCK, not anywhere in the document. The first
        # version searched the whole page — and every one of these names is
        # defined in the stylesheet above it, so the assertion was true whatever
        # the code did. It survived a mutant that mapped SILENT_IDLE to GOOD.
        import re
        return re.search(r"<div class='cmd ([a-z-]*)'>", page).group(1)

    _record(tmp_path, actionable=("work nobody is doing",))
    assert verdict_class(projection.render_html(projection.project(tmp_path))) == "v-bad"

    sentinel = tmp_path / "done"
    sentinel.write_text("ok")
    _record(tmp_path, waits=(_continuation.Wait(
        job_id="j", kind=_continuation.WaitKind.PATH_EXISTS, path=str(sentinel),
        expects="a result", not_beyond_seconds=3600, declared_at=_continuation.now()),))
    assert verdict_class(projection.render_html(projection.project(tmp_path))) == "v-warn"


def test_a_malformed_record_still_produces_a_page_that_says_so(tmp_path):
    (tmp_path / "CONTINUATION.json").write_text("{ not json")
    page = projection.render_html(projection.project(tmp_path))
    assert "</html>" in page
    assert "UNKNOWN" in page


def test_content_that_looks_like_markup_is_escaped(tmp_path):
    """A capability name is prose somebody wrote. If it can close a tag, the page
    a reader trusts is a page that record's author controls."""
    _record(tmp_path, capability="<script>alert(1)</script> & <b>bold</b>",
            actionable=("x",))
    page = projection.render_html(projection.project(tmp_path))
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;" in page and "&amp;" in page


def test_the_page_declares_a_viewport_so_a_phone_gets_the_narrow_layout(tmp_path):
    _record(tmp_path, actionable=("x",))
    page = projection.render_html(projection.project(tmp_path))
    assert "width=device-width" in page
    # The BREAKPOINT, not a literal. Asserting the number spelled in the
    # stylesheet made the test fail the moment the layout was retuned, which
    # told nobody anything: the property is that a narrow layout exists and
    # begins somewhere a phone actually is.
    import re

    narrow = [int(w) for w in re.findall(r"@media\(max-width:(\d+)px\)", page)]
    assert narrow, "the page declares no narrow layout at all"
    assert any(600 <= w <= 900 for w in narrow), (
        f"the narrow layout begins at {narrow}, which is not a phone")


def test_an_evidence_reading_nobody_declared_is_an_explicit_unknown(tmp_path):
    """An absent key simply did not appear, which makes *nobody declared this*
    and *this is fine* look identical — the one thing this projection may never
    do. The readings a long run needs are listed whether or not the record
    carries them."""
    _record(tmp_path, actionable=("x",), evidence={"suite": "412 passing"})
    out = projection.project(tmp_path).render()
    assert "suite: 412 passing" in out
    for absent in ("public safety", "evolution candidates", "real consumers", "adapters"):
        assert f"the record declares no {absent}" in out


def test_the_state_vocabulary_is_shown_with_the_current_one_marked(tmp_path):
    """A reader who sees WAITING needs to know what the alternatives were.
    Without the vocabulary in front of them an absent state and an impossible
    state look identical."""
    _record(tmp_path, actionable=("work nobody is doing",))
    out = projection.project(tmp_path).render()
    assert "SILENT_IDLE: THIS ONE" in out
    assert "TERMINAL: not now" in out


def test_a_stall_is_reported_as_unestablishable_rather_than_absent(tmp_path):
    """Two of the states a reader asks about cannot be answered by one reading.
    Saying which module answers them is the honest form."""
    _record(tmp_path, actionable=("x",))
    out = projection.project(tmp_path).render()
    assert "STALLED" in out and "cannot establish it" in out
    assert "progress.classify" in out


def test_an_audit_whose_subject_is_not_the_candidate_is_named_as_such(tmp_path):
    """An audit of revision A must never look current for revision B. It
    happened in this release and cost six findings' worth of re-execution."""
    stale = _continuation.Wait(job_id="auditor", kind=_continuation.WaitKind.PROCESS, pid=1,
                               expects="a verdict", subject_revision="a" * 40,
                               not_beyond_seconds=3600, declared_at=_continuation.now())
    _record(tmp_path, waits=(stale,), evidence={"candidate": "2.3.0 at bbbbbbbbbbbb digest x"})
    out = projection.project(tmp_path).render()
    assert "NOT the candidate this record declares" in out

    current = _continuation.Wait(job_id="auditor", kind=_continuation.WaitKind.PROCESS, pid=1,
                                 expects="a verdict", subject_revision="b" * 40,
                                 not_beyond_seconds=3600, declared_at=_continuation.now())
    _record(tmp_path, waits=(current,), evidence={"candidate": "2.3.0 at bbbbbbbbbbbb digest x"})
    assert "NOT the candidate" not in projection.project(tmp_path).render()


def test_a_live_process_with_nothing_written_does_not_report_progress(tmp_path):
    """Process existence is never proof of progress, and this is the line where
    a reader would most easily be misled into thinking otherwise."""
    _record(tmp_path, waits=(_continuation.Wait(
        job_id="j", kind=_continuation.WaitKind.PROCESS, pid=1, expects="a result",
        not_beyond_seconds=3600, declared_at=_continuation.now()),))
    out = projection.project(tmp_path).render()
    assert "a live process is not progress" in out


def test_a_retry_says_which_attempt_it_is(tmp_path):
    """A retry that looks like a first dispatch hides the thing worth seeing."""
    _record(tmp_path, waits=(_continuation.Wait(
        job_id="j", kind=_continuation.WaitKind.PROCESS, pid=1, expects="a result",
        attempt=3, retry_reason="ended without writing anything",
        not_beyond_seconds=3600, declared_at=_continuation.now()),))
    out = projection.project(tmp_path).render()
    assert "attempt 3" in out and "ended without writing anything" in out


def test_the_pack_says_its_revision_is_not_in_the_tree_rather_than_omitting_it(tmp_path):
    """A manifest cannot name the commit that contains it. Leaving the field out
    made a reader wonder whether it was missing or unknowable."""
    out = projection.project(tmp_path).render()
    assert "not in the tree" in out and "git rev-parse HEAD" in out


def test_a_record_the_deriver_can_read_and_the_view_cannot_still_renders(tmp_path):
    """`derive()` returns RECOVERY_REQUIRED for a wait whose deadline is
    unreadable, and this module then raised `ValueError` reaching the same field
    for its own display — so the view of a broken record was no view at all,
    which is the one state a reader most needs to see."""
    import json as _json

    (tmp_path / "CONTINUATION.json").write_text(_json.dumps({
        "capability": "cap", "updated_at": _continuation.now(),
        "waits": [{"job_id": "human", "kind": "human", "expects": "a decision",
                   "not_beyond_seconds": "not-a-number",
                   "declared_at": _continuation.now()}]}))
    out = projection.project(tmp_path).render()
    assert "RECOVERY_REQUIRED" in out
    assert projection.render_html(projection.project(tmp_path)).endswith("</html>")


def test_a_tone_is_a_class_name_and_not_free_text(tmp_path):
    """`Panel(summary_tone="x' onclick='…")` put an event attribute into the
    page: escaping covers content, and this was markup. Anything outside the
    vocabulary renders as plain."""
    panel = projection.Panel("t", summary="s", summary_tone="x' onclick='alert(1)")
    page = projection.render_html(projection.Projection(panels=[panel]))
    assert "onclick" not in page
    assert "class='chip plain'" in page


def test_a_budget_position_that_is_not_a_position_does_not_raise(tmp_path):
    """`budgets: {"cycles": 7}` loads and the view then called `.get` on an
    integer. A projection may not raise, least of all on the record it exists to
    display."""
    import json as _json

    (tmp_path / "CONTINUATION.json").write_text(_json.dumps({
        "capability": "cap", "updated_at": _continuation.now(),
        "actionable": ["x"], "budgets": {"cycles": 7}}))
    out = projection.project(tmp_path).render()
    assert "not a position this view can read" in out
    assert projection.render_html(projection.project(tmp_path)).endswith("</html>")


# --- the structural pass ---------------------------------------------------------


def test_uncertainty_is_never_put_behind_a_disclosure(tmp_path):
    """Detail is collapsed and uncertainty is not. A line marked BAD, WARN or
    UNKNOWN by its own panel stays in the panel's open list AND is hoisted into
    the attention strip; only MUTED and nested lines go behind `<details>`."""
    import re

    _record(tmp_path, actionable=("x",), waits=(_continuation.Wait(
        job_id="j", kind=_continuation.WaitKind.PROCESS, pid=1, expects="a result",
        not_beyond_seconds=1, declared_at="2020-01-01T00:00:00+00:00"),))
    page = projection.render_html(projection.project(tmp_path))

    collapsed = "".join(re.findall(r"<details>(?!\s*<summary>needs).*?</details>", page, re.S))
    for tone in ("bad", "warn", "unknown"):
        assert f"class='{tone} " not in collapsed, f"a {tone} line is hidden behind a disclosure"


def test_the_attention_strip_repeats_rather_than_replaces(tmp_path):
    """Hoisting is a change of position, not of judgement. Every line in the
    strip is still in the panel it came from."""
    _record(tmp_path, actionable=("x",))
    view = projection.project(tmp_path)
    assert view.attention, "this state has unknowns to hoist"
    page = projection.render_html(view)
    for line in view.attention:
        assert projection._escape(line.text.split(" — ", 1)[-1]) in page


def test_the_next_action_is_lifted_out_of_the_panel_it_lives_in(tmp_path):
    """The question a reader most often has is *what happens next*, and it was
    one line among forty."""
    _record(tmp_path, actionable=("consume the audit", "then verify identity"))
    view = projection.project(tmp_path)
    assert view.next_action == "consume the audit"
    assert "<div class=next><b>NEXT AUTHORISED ACTION</b>" in projection.render_html(view)


def test_a_clean_reading_says_so_without_claiming_the_run_is_fine(tmp_path):
    """An empty attention strip is a reading of a record, not a promise about a
    run, and the page says which."""
    sentinel = tmp_path / "done"
    wait = _continuation.Wait(job_id="j", kind=_continuation.WaitKind.PATH_EXISTS,
                              path=str(sentinel), expects="a result",
                              not_beyond_seconds=3600, declared_at=_continuation.now())
    sentinel.write_text("ok")
    _record(tmp_path, waits=(wait,),
            evidence={n: "declared" for n in
                      ("candidate", "suite", "gates", "latest_audit", "closure",
                       "recurrence_classes", "real_consumers", "adapters", "continuation",
                       "public_safety", "evolution_candidates")},
            budgets={"cycles": {"used": 1, "ceiling": 8}})
    page = projection.render_html(projection.project(tmp_path))
    if "count good" in page:
        assert "not a promise about the run" in page


def test_every_panel_belongs_to_one_of_the_questions_a_reader_asks(tmp_path):
    _record(tmp_path, actionable=("x",))
    groups = {p.group for p in projection.project(tmp_path).panels}
    assert groups <= {"now", "evidence", "resources", "identity", "detail"}
    assert "now" in groups and "identity" in groups


@pytest.mark.parametrize("record,capacity", [
    ({"waits": [{"job_id": "h", "kind": "human", "expects": "a decision",
                 "attempt": "three"}]}, None),
    ({"actionable": ["x"]}, {"pools": 1}),
    ({"actionable": ["x"]}, {"pools": [{"pool_id": 7}]}),
    ({"waits": [{"job_id": "h", "kind": "human", "expects": "e", "depth": "deep"}]}, None),
    ({"actionable": ["x"], "evidence": {"suite": {"nested": True}}}, None),
])
def test_no_shape_of_a_saved_record_makes_the_view_raise(tmp_path, record, capacity):
    """Guarding the deadline, then the budget position, then the write bound
    closed three shapes and left `attempt: "three"` and `{"pools": 1}` — an
    independent reader found both and would have found a third.

    **Every panel is built inside a guard now**, so the question stops being
    which field somebody thought of. A panel that cannot be built says it could
    not be built, which is the only behaviour a view of a broken record may
    have."""
    import json as _json

    (tmp_path / "CONTINUATION.json").write_text(_json.dumps(
        {"capability": "c", "updated_at": _continuation.now(), **record}))
    if capacity is not None:
        (tmp_path / "CAPACITY.json").write_text(_json.dumps(capacity))

    out = projection.project(tmp_path).render()
    assert out
    assert projection.render_html(projection.project(tmp_path)).endswith("</html>")


def test_a_panel_that_cannot_be_built_says_so_rather_than_vanishing(tmp_path, monkeypatch):
    """A panel that raised used to take the whole view with it; a panel that
    silently disappeared would be worse, because a reader cannot miss what is
    not there."""
    _record(tmp_path, actionable=("x",))

    def broken(*_args, **_kw):
        raise RuntimeError("this panel cannot be built")

    monkeypatch.setattr(projection, "_capacity_panel", broken)
    view = projection.project(tmp_path)
    capacity = [p for p in view.panels if p.title == "capacity"]
    assert capacity, "the panel vanished instead of reporting"
    assert any("could not be built" in u for u in capacity[0].unknown)


# --- TERMINAL MISSION CONTROL: theming is presentation and nothing else --------------


def _themed(tmp_path, **kw):
    return projection.render_html(projection.project(tmp_path), **kw)


def test_a_theme_changes_no_state_and_no_classification(tmp_path):
    """The whole boundary in one test. A theme may move every surface colour and
    no semantic one, and it may not change a single word the projection derived
    — a state that reads differently under a theme is a theme that decided what
    the state is."""
    import re

    # A fixture that reaches EVERY part of the page, including the status bar
    # and the operational strip. Without budgets the strip renders empty for
    # both themes, and a mutant that dropped the strip under one of them
    # survived — the comparison was real and the fixture had nothing to compare.
    _record(tmp_path, actionable=("work nobody is doing",),
            budgets={"cycles": {"used": 6, "ceiling": 8, "authorised_by": "a person"}},
            evidence={"suite": "412 passing", "candidate": "demo at abcdef123456"},
            waits=(_continuation.Wait(job_id="j", kind=_continuation.WaitKind.HUMAN,
                                      expects="a decision"),))
    plain = _themed(tmp_path)
    matrix = _themed(tmp_path, theme="matrix")
    assert "class=strip" in plain, "the fixture does not reach the operational strip"

    def body(page):
        return re.sub(r"<style>.*?</style>", "", page, flags=re.S)

    assert body(plain).replace('<html lang="en">', '') == \
        body(matrix).replace('<html lang="en" data-theme="matrix">', ''), \
        "the theme changed something other than the stylesheet"


@pytest.mark.parametrize("theme", projection.LENSES)
def test_every_semantic_tone_keeps_its_own_colour_under_every_theme(theme):
    """Matrix mode is a green console, not a green everything. **A warning that
    turned green would be a theme deciding what a warning is** — so the theme
    moves ground, panel, rule, ink and one accent, and re-tones the semantics
    for contrast without merging them."""
    import re

    style = projection._STYLE
    block = style if not theme else style[style.index(f'[data-theme="{theme}"]'):]
    block = block[:block.index("}")] if theme else block

    colours = {}
    # ACTION TOO. It was omitted, and a matrix mutant setting `--action` to the
    # same green as `--good` passed — the tone that marks the next authorised
    # action, merged with the tone that marks an established good state, in the
    # test for *every semantic tone*. Found by an independent reader.
    for name in ("bad", "warn", "unknown", "good", "action"):
        found = re.search(rf"--{name}:(#[0-9a-f]{{6}})", block)
        assert found, f"the {theme or 'default'} theme does not define --{name}"
        colours[name] = found.group(1)
    assert len(set(colours.values())) == 5, (
        f"two semantic tones share a colour under {theme or 'default'}: {colours}")


@pytest.mark.parametrize("theme", projection.LENSES)
@pytest.mark.parametrize("what,record,marker", [
    ("SILENT_IDLE", {"actionable": ["work nobody is doing"]}, "SILENT_IDLE"),
    ("an unknown", {}, "UNKNOWN"),
    ("a human blocker", {"actionable": ["x"], "blockers": [
        {"kind": "human", "detail": "a person decides", "hitl_row": 2, "blocks": ["x"]}]},
     "BLOCKED_ON_HUMAN"),
])
def test_styling_cannot_hide_a_state_under_either_theme(tmp_path, theme, what, record, marker):
    """Visual hierarchy may not change authority. Each of these must be present
    in the page's text under both themes — not merely coloured, present."""
    import json as _json

    (tmp_path / "CONTINUATION.json").write_text(_json.dumps(
        {"capability": "c", "updated_at": _continuation.now(), **record}))
    page = _themed(tmp_path, theme=theme)
    assert marker in page, f"{what} is not in the page under theme {theme or 'default'}"


def test_the_accent_is_configurable_without_touching_governance(tmp_path):
    """One variable, set at render time. It reaches no record, no classification
    and no file — a presentation preference that needed authoritative state to
    hold it would be a dashboard storing governance."""
    _record(tmp_path, actionable=("x",))
    page = _themed(tmp_path, accent="#ff00aa")
    assert "--accent:#ff00aa" in page
    assert "#ff00aa" not in _themed(tmp_path)


def test_the_status_bar_lifts_values_it_does_not_invent(tmp_path):
    """Identity at a glance, and every cell of it is a line some panel also
    shows. A bar that computed its own values would be a second reading."""
    _record(tmp_path, actionable=("x",))
    view = projection.project(tmp_path)
    bar = projection._status_bar(view)
    # THE STATE THIS PACK DECLARES, read rather than remembered — the literal
    # was a fact about a moment, and the founder freeze moved it.
    import pathlib

    manifest = json.loads(
        (pathlib.Path(projection.__file__).parent.parent / "PACK_MANIFEST.json").read_text(
            encoding="utf-8"))
    declared, version = manifest["state"], manifest["version"]
    # THE VERSION TOO. The state was unbound from its literal one release ago
    # and the version beside it was left as `2.3.0`, so the same defect stayed
    # in the same assertion, one field over, until the next release moved it.
    assert version in bar and declared in bar
    text = view.render()
    for shown in (version, declared):
        assert shown in text, f"the bar shows {shown!r} and no panel does"


def test_a_budget_with_no_ceiling_gets_no_bar(tmp_path):
    """The strip renders figures, never estimates. A meter needs a denominator
    and a budget without one is shown as text rather than as a guessed fraction."""
    _record(tmp_path, actionable=("x",), budgets={"counted": {"used": 6, "ceiling": 8},
                                                  "uncounted": {"used": 3}})
    page = projection.render_html(projection.project(tmp_path))
    assert "6/8" in page and "class='meter" in page
    assert "3/None" not in page and "3/0" not in page


# --- TERMINAL MISSION CONTROL: the console's own invariants ---------------------------


def _rich(tmp_path):
    """A project that reaches every band of the console: budgets with and
    without a ceiling, evidence, a job with a deadline, an output root, a
    scoped blocker and a capacity observation."""
    import json as _json
    import task_output as _t

    root = tmp_path / "worker-output"
    contract = _t.OutputContract("survey", root, max_bytes_per_write=64, expected_chunks=2)
    _t.claim_root(contract)
    _t.materialise(contract, 0, "a finding")
    _record(tmp_path, actionable=("consume the survey", "free thing"),
            budgets={"cycles": {"used": 6, "ceiling": 8}, "uncounted": {"used": 3}},
            evidence={"suite": "412 passing", "candidate": "demo at abcdef123456"},
            blockers=(_continuation.Blocker(kind="human", detail="a person decides",
                                            hitl_row=4, blocks=("free thing",)),),
            waits=(_continuation.Wait(
                job_id="survey", kind=_continuation.WaitKind.OUTPUT_ROOT, path=str(root),
                task_id="survey", max_bytes_per_write=64, expects="two chunks",
                subject_revision="abcdef123456" + "0" * 28,
                not_beyond_seconds=3600, declared_at=_continuation.now()),))
    (tmp_path / "CAPACITY.json").write_text(_json.dumps({
        "schema": "capacity-observation-v1",
        "pools": [{"pool_id": "independent", "kind": "independent", "window": "weekly",
                   "remaining": 340, "unit": "requests", "observed_at": _continuation.now(),
                   "active_workers": 1}],
        "reserve": {"coordinator": 20, "result_consumption": 10, "repair_and_audit": 10}}))
    return projection.project(tmp_path)


def test_a_cell_says_nothing_its_panel_does_not_say(tmp_path):
    """**The whole bound on the instrument bands.**

    A figure is the compact form of a fact its panel also states in full. If a
    cell could carry a value no line carries, the console would have a reading
    the text view does not — and the page would be the one nobody can check
    against the record. So every value and every note must occur in the text
    its own panel renders.
    """
    view = _rich(tmp_path)
    assert view.situation and view.telemetry, "the fixture reaches neither band"
    for panel in view.panels:
        said = panel.render()
        for cell in panel.cells:
            assert cell.value in said, (
                f"{panel.title!r} shows the figure {cell.value!r} for {cell.label!r} and says it "
                f"nowhere. A cell restates a line; it may not be the only place a reading is")
            assert not cell.note or cell.note in said, (
                f"{panel.title!r} annotates {cell.label!r} with {cell.note!r}, which it never says")
            #: AND EVERY COLUMN. A cross-project table has more columns than a
            #: cell has room for, and a column is exactly where a value that no
            #: panel states could hide: nobody scrolls a table looking for the
            #: line it came from.
            for column, entry in cell.fields.items():
                assert entry in said, (
                    f"{panel.title!r} tabulates {column}={entry!r} for {cell.label!r} and says it "
                    f"nowhere")


def test_a_cell_that_invents_a_value_is_caught(tmp_path):
    """The bound above, falsified. The check must fail for the thing it forbids
    — otherwise it is a loop over a list that is usually empty."""
    view = _rich(tmp_path)
    panel = next(p for p in view.panels if p.cells)
    panel.figure("fabricated", "a figure no line carries")
    said = panel.render()
    assert not all(c.value in said for c in panel.cells), (
        "a cell carrying a value its panel never says passed the completeness check")


def test_every_figure_reaches_the_page(tmp_path):
    """Cells are not a second data model that can quietly stop rendering."""
    view = _rich(tmp_path)
    page = projection.render_html(view)
    for cell in view.situation + view.telemetry:
        assert projection._escape(cell.value) in page, f"the page dropped the figure {cell!r}"
        assert projection._escape(cell.label) in page


def test_a_meter_is_drawn_only_against_a_declared_denominator(tmp_path):
    """Fabricated precision is worse than prose: a reader trusts a bar without
    reading it."""
    view = _rich(tmp_path)
    for cell in view.telemetry:
        if cell.share:
            used, ceiling = cell.share
            assert isinstance(used, int) and isinstance(ceiling, int) and ceiling > 0
    counted = next(c for c in view.telemetry if c.label == "cycles")
    uncounted = next(c for c in view.telemetry if c.label == "uncounted")
    assert counted.share == (6, 8) and uncounted.share is None
    page = projection.render_html(view)
    assert "class='meter" in page and "3/None" not in page and "3/0" not in page
    #: And a spent budget is not drawn in the colour of complete coverage.
    assert "class='meter consumption'" in page


def test_the_command_band_is_never_behind_a_disclosure(tmp_path):
    """Level 1 is what a reader gets in the first seconds. A state, a next
    action or a blocker inside a `<details>` is a state nobody read."""
    import re

    view = _rich(tmp_path)
    page = projection.render_html(view)
    head = page[:page.index("<main>")]
    collapsed = "".join(re.findall(r"<details[^>]*>(?!\s*<summary>needs).*?</details>", head, re.S))
    assert collapsed == "", "part of the command band is collapsed"
    for cell in view.situation:
        assert projection._escape(cell.value) in head, f"{cell.label} is not in the command band"
    assert "NEXT AUTHORISED ACTION" in head


def test_uncertainty_stays_open_however_the_disclosure_is_spelled(tmp_path):
    """The same property as `test_uncertainty_is_never_put_behind_a_disclosure`,
    against a renderer that adds an attribute to its `<details>`.

    The original matched the literal `<details>`, so putting a class on the
    element would have emptied the check silently — a gate defeated by a
    presentation change nobody would think to look at.
    """
    import re

    _record(tmp_path, actionable=("x",), waits=(_continuation.Wait(
        job_id="j", kind=_continuation.WaitKind.PROCESS, pid=1, expects="a result",
        not_beyond_seconds=1, declared_at="2020-01-01T00:00:00+00:00"),))
    page = projection.render_html(projection.project(tmp_path))
    hidden = "".join(re.findall(r"<details(?![^>]*class=attn)[^>]*>.*?</details>", page, re.S))
    assert hidden, "the fixture collapses nothing, so this proves nothing"
    for tone in ("bad", "warn", "unknown"):
        assert f"class='{tone} " not in hidden, f"a {tone} line is hidden behind a disclosure"


def test_no_status_is_carried_by_colour_alone(tmp_path):
    """Every urgent tone gets a glyph as well as a hue. A reader who cannot
    separate red from amber must still be able to separate a defect from a
    warning."""
    style = projection._STYLE
    for tone in ("bad", "warn", "unknown"):
        assert f".{tone} em::before" in style or f"li.{tone} .v::before" in style, (
            f"{tone} is distinguished by colour alone")
    page = projection.render_html(_rich(tmp_path))
    assert "✕" in style and "▲" in style and "?" in style


@pytest.mark.parametrize("theme", projection.LENSES)
def test_the_console_reads_in_the_order_a_reader_needs(tmp_path, theme):
    """Command, then telemetry, then panels — in the DOM, so a phone that
    stacks the page gets the same order without a second layout to keep true."""
    page = _themed(tmp_path, theme=theme) if False else projection.render_html(
        _rich(tmp_path), theme=theme)
    order = [page.index(mark) for mark in
             ("<div class=bar>", "class=state", "NEXT AUTHORISED ACTION", "class=sit",
              "class=attn", "class=strip", "<main>", "<footer>")]
    assert order == sorted(order), "the console's bands are not in reading order"


def test_the_situation_tally_counts_only_what_the_page_shows(tmp_path):
    """The one computed thing in the command band is a count of its own cells —
    page furniture, like the badge on the attention strip. It may not become a
    reading."""
    view = _rich(tmp_path)
    band = projection._situation(view)
    jobs = [c for c in view.situation if c.label.startswith("job ")]
    assert jobs, "the fixture declares no job"
    for cell in jobs:
        assert cell.value in band
    assert f"{len(jobs)} {jobs[0].value.lower()}" in band


def _theme_tokens(name: str) -> dict:
    """The colour variables one theme actually resolves to."""
    import re

    style = projection._STYLE
    if name in projection.LENSES and name:
        block = style[style.index(f'[data-theme="{name}"]'):]
    else:
        block = style[style.index(":root{"):]
    block = block[:block.index("}")]
    tokens = dict(re.findall(r"--([a-z0-9-]+):(#[0-9a-f]{3,8})", block))
    if name != "":
        tokens = {**_theme_tokens(""), **tokens}
    return tokens


def _contrast(fg: str, bg: str) -> float:
    """WCAG 2.1 relative-luminance contrast ratio."""
    def channels(colour):
        value = colour.lstrip("#")
        if len(value) == 3:
            value = "".join(c * 2 for c in value)
        return [int(value[i:i + 2], 16) / 255 for i in (0, 2, 4)]

    def luminance(colour):
        r, g, b = (c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
                   for c in channels(colour))
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    a, b = luminance(fg), luminance(bg)
    lo, hi = sorted((a, b))
    return (hi + 0.05) / (lo + 0.05)


@pytest.mark.parametrize("theme", list(projection.LENSES))
def test_every_pairing_the_console_actually_paints_is_legible(theme):
    """Contrast, measured rather than eyeballed.

    Every foreground the stylesheet puts on a given surface, checked against
    WCAG 2.1 AA: 4.5:1 for text, 3:1 for the micro-labels and rules that are
    never the only place a reading appears. **Written after the palette, and it
    failed** — which is the reason to compute a ratio instead of looking at it.
    """
    t = _theme_tokens(theme)
    body = [("ink", "ground"), ("ink", "panel"), ("ink", "panel-2"), ("ink", "panel-3"),
            ("dim", "panel"), ("dim", "panel-2"), ("dim", "panel-3"),
            ("bad", "panel"), ("warn", "panel"), ("unknown", "panel"), ("good", "panel"),
            ("bad", "bad-bg"), ("warn", "warn-bg"), ("unknown", "unknown-bg"),
            ("good", "good-bg"), ("action", "action-bg"), ("accent", "panel"),
            ("bad", "panel-2"), ("warn", "panel-2"), ("unknown", "panel-2"),
            ("good", "panel-2"), ("unknown", "unknown-bg")]
    #: Uppercase micro-labels and disclosure summaries. Never the only place a
    #: reading is: every one of them labels a value rendered in `ink`.
    secondary = [("faint", "panel"), ("faint", "panel-2"), ("faint", "panel-3"),
                 ("faint", "ground")]
    for fg, bg in body:
        ratio = _contrast(t[fg], t[bg])
        assert ratio >= 4.5, (
            f"{theme or 'default'}: --{fg} on --{bg} is {ratio:.2f}:1, below AA for text")
    for fg, bg in secondary:
        ratio = _contrast(t[fg], t[bg])
        assert ratio >= 3.0, (
            f"{theme or 'default'}: --{fg} on --{bg} is {ratio:.2f}:1, below AA for a label")


@pytest.mark.parametrize("theme", list(projection.LENSES))
def test_the_theme_moves_the_ground_and_not_the_meanings(theme):
    """A green console, not a green everything: the four semantic hues stay
    separable from each other AND from the theme's own accent, in every theme."""
    t = _theme_tokens(theme)
    semantic = {name: t[name] for name in ("bad", "warn", "unknown", "good")}
    assert len(set(semantic.values())) == 4, f"{theme}: two semantic tones share a colour"
    for name, colour in semantic.items():
        if name == "action":
            continue
        assert _contrast(colour, t["accent"]) > 1.15 or colour != t["accent"], (
            f"{theme}: --{name} is the accent, so the theme decided what it means")


#: Every field a saved record can carry, crossed with values of the wrong shape.
#: **Generated, not chosen.** Three rounds of *no shape of a saved record makes
#: the view raise* were closed one hand-picked field at a time — the deadline,
#: then the budget position, then the write bound — and each time an
#: independent reader found the next one: `attempt: "three"`, `{"pools": 1}`,
#: and then `capability: 7`, which raised in the attention strip. A list of
#: shapes somebody thought of is a list of shapes somebody thought of.
_WRONG_SHAPES = [
    (field, value)
    for field in ("capability", "updated_at", "actionable", "waits", "blockers", "budgets",
                  "evidence", "record_path")
    for value in (7, 1.5, True, [], {}, "", ["a", 2], {"k": ["v"]}, None)
]


@pytest.mark.parametrize("field,value", _WRONG_SHAPES,
                         ids=[f"{f}={v!r}" for f, v in _WRONG_SHAPES])
def test_no_field_of_the_wrong_shape_makes_the_view_raise(tmp_path, field, value):
    """A projection may not raise, whatever the record holds.

    The record is untrusted input: a coordinator writes it, a person edits it,
    a half-finished write truncates it. **A view of a broken record is the one
    view a reader most needs**, so a field that cannot be rendered is rendered
    as what it is rather than taking the page with it.
    """
    import json as _json

    document = {"capability": "c", "updated_at": _continuation.now(), field: value}
    (tmp_path / "CONTINUATION.json").write_text(_json.dumps(document))
    view = projection.project(tmp_path)
    assert view.render()
    assert projection.render_html(view).endswith("</html>")
    #: And it must not have rendered the wreck as a resting state.
    assert view.headline


def test_the_generated_shapes_would_notice_the_defect_they_were_written_for(tmp_path):
    """The bound. `capability: 7` is the shape an independent reader found, and
    it must be in the generated set and must reach the code that broke."""
    import json as _json

    assert ("capability", 7) in _WRONG_SHAPES
    (tmp_path / "CONTINUATION.json").write_text(_json.dumps(
        {"capability": 7, "updated_at": _continuation.now(), "actionable": ["x"]}))
    view = projection.project(tmp_path)
    # It reaches the attention strip, which is where it raised.
    assert view.attention or view.unknowns
    assert "7" in view.render()


def test_every_lens_the_stylesheet_defines_is_reachable_from_the_command_line():
    """A lens with no way to select it is a lens nobody sees, and a selectable
    lens with no block renders as the default while claiming not to. Both halves
    come from one list, read off the stylesheet."""
    import re

    defined = set(re.findall(r'\[data-theme="([a-z]+)"\]', projection._STYLE))
    assert defined == set(projection.LENSES) - {""}
    assert len(defined) >= 4, f"only {len(defined)} lenses are defined"
    for lens in projection.LENSES:
        # The ROOT ELEMENT, not the document: the stylesheet names every lens,
        # so searching the page finds them all whichever one was asked for.
        root = (projection.render_html(projection.Projection(), theme=lens)
                .split(">")[1].strip() + ">")
        assert root.startswith("<html"), root
        assert (f'data-theme="{lens}"' in root) if lens else ("data-theme" not in root)


@pytest.mark.parametrize("lens", [l for l in projection.LENSES if l])
def test_a_lens_is_a_stylesheet_and_never_a_reading(tmp_path, lens):
    """The whole boundary, for every lens rather than for the first two.

    A lens may move every surface colour and no semantic one, and may not
    change a single word the projection derived. Parametrised off the same
    list the stylesheet defines, so a fifth lens cannot arrive untested.
    """
    import re

    _record(tmp_path, actionable=("work nobody is doing",),
            budgets={"cycles": {"used": 6, "ceiling": 8}},
            evidence={"suite": "412 passing", "candidate": "demo at abcdef123456"},
            waits=(_continuation.Wait(job_id="j", kind=_continuation.WaitKind.HUMAN,
                                      expects="a decision"),))
    plain = _themed(tmp_path)
    themed = _themed(tmp_path, theme=lens)
    assert "class=strip" in plain, "the fixture does not reach the operational strip"

    def body(page):
        return re.sub(r"<style>.*?</style>", "", page, flags=re.S)

    assert body(plain).replace('<html lang="en">', "") == \
        body(themed).replace(f'<html lang="en" data-theme="{lens}">', ""), \
        f"the {lens} lens changed something other than the stylesheet"


@pytest.mark.parametrize("state,expected,tone", [
    ("QUALIFIED_AND_FROZEN", "may be pinned", projection.Tone.GOOD),
    ("IN_PROGRESS", "NO — only QUALIFIED_AND_FROZEN", projection.Tone.WARN),
    ("WITHDRAWN", "NO — only QUALIFIED_AND_FROZEN", projection.Tone.WARN),
])
def test_adoptability_is_stated_in_both_directions(tmp_path, state, expected, tone):
    """**A mutant survived here.** Making the panel state adoptability only when
    the answer is no changed nothing that any test could see, because the pack
    under test is never frozen and the positive branch was therefore never
    rendered by anything.

    A reading that only exists in one of its two states is a reading a reader
    cannot rely on: with a frozen pack in front of them they would see silence
    where the release says *this may be adopted*, and silence is what an
    unstated fact looks like.
    """
    import json as _json

    root = tmp_path / "pack"
    root.mkdir()
    (root / "PACK_MANIFEST.json").write_text(_json.dumps({
        "version": "2.3.0", "state": state, "tree_digest_sha256": "a" * 64,
        "digest_algorithm": "sha256-framed-v1", "digest_file_count": 1,
        "tests": {"passed": 1}}))
    panel = projection._pack_panel(root)
    said = next((l for l in panel.rows() if l.label == "adoptability"), None)
    assert said is not None, "the panel does not state adoptability at all"
    assert expected in said.text, said.text
    assert said.tone == tone, f"{state} is toned {said.tone}"


def _hue_and_luminance(colour: str):
    """A crude hue angle and a relative luminance, enough to tell two tones
    apart the way an eye does rather than the way `!=` does."""
    value = colour.lstrip("#")
    if len(value) == 3:                         # `#000` is three digits, not six
        value = "".join(c * 2 for c in value)
    r, g, b = (int(value[i:i + 2], 16) / 255 for i in (0, 2, 4))
    high, low = max(r, g, b), min(r, g, b)
    span = high - low
    if span == 0:
        hue = None                      # grey: no hue to compare
    elif high == r:
        hue = (60 * ((g - b) / span)) % 360
    elif high == g:
        hue = 60 * ((b - r) / span) + 120
    else:
        hue = 60 * ((r - g) / span) + 240
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in (r, g, b)]
    return hue, 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


@pytest.mark.parametrize("theme", list(projection.LENSES))
def test_no_two_semantic_tones_merely_differ_in_their_hex(theme):
    """**Distinct is not the same as distinguishable.**

    The previous check asserted five different strings, and two greens that
    differ in the last digit are five different strings. `--good` and
    `--action` in the matrix lens were the same value, which that check did
    catch; two values a shade apart it would not have. A reader separates
    tones by hue and by brightness, so that is what is compared.
    """
    t = _theme_tokens(theme)
    tones = {name: _hue_and_luminance(t[name])
             for name in ("bad", "warn", "unknown", "good", "action")}
    names = list(tones)
    for i, first in enumerate(names):
        for second in names[i + 1:]:
            (hue_a, lum_a), (hue_b, lum_b) = tones[first], tones[second]
            brighter = (max(lum_a, lum_b) + 0.05) / (min(lum_a, lum_b) + 0.05)
            if hue_a is None or hue_b is None:
                apart = brighter >= 1.6
            else:
                turn = abs(hue_a - hue_b)
                turn = min(turn, 360 - turn)
                apart = turn >= 22 or brighter >= 1.6
            assert apart, (
                f"{theme or 'default'}: --{first} {t[first]} and --{second} {t[second]} are "
                f"{turn if hue_a is not None and hue_b is not None else 0:.0f}° apart and "
                f"{brighter:.2f}:1 in brightness — a reader cannot tell them apart")


def test_the_visual_system_holds_no_purple():
    """The founder's review: no purple anywhere in the default visual system.

    UNKNOWN was violet in every lens, which collided with nothing and read as
    decoration rather than as *this could not be established*. It is steel now.
    Checked by hue rather than by hunting for particular hex values, because a
    different purple is still purple.
    """
    import re

    for theme in list(projection.LENSES):
        for name, colour in _theme_tokens(theme).items():
            if not re.fullmatch(r"#[0-9a-f]{6}", colour):
                continue
            hue, _lum = _hue_and_luminance(colour)
            if hue is None:
                continue
            assert not (255 <= hue <= 330), (
                f"{theme or 'default'}: --{name} is {colour}, a purple at {hue:.0f}°")


#: The tokens a lens uses for its own character — ground, surfaces, rules, the
#: neutral text and the interaction accent. NOT the semantics: those are four
#: answers whose hues belong to the meaning, not to the lens.
_THEME_TOKENS = ("ground", "panel", "panel-2", "panel-3", "rule", "rule-strong",
                 "ink", "dim", "faint", "accent")


def test_the_matrix_lens_reads_green_and_never_teal():
    """**The founder's review: it looked cyan.**

    It did — its greens sat at about 150°, which is mint, and the eye reads mint
    beside a dark ground as blue-green. A phosphor terminal is a warmer green,
    nearer 105°, and the difference is the whole character of the lens.

    Checked by hue family rather than by comparing CSS strings, because two
    greens that differ in every digit can both be the wrong green.
    """
    tokens = _theme_tokens("matrix")
    for name in _THEME_TOKENS:
        hue, _lum = _hue_and_luminance(tokens[name])
        if hue is None:
            continue
        assert 75 <= hue <= 150, (
            f"matrix --{name} is {tokens[name]} at {hue:.0f}°, outside the green family")
        assert not (155 <= hue <= 210), f"matrix --{name} is teal or cyan"
    for name in ("ink", "accent"):
        hue, _lum = _hue_and_luminance(tokens[name])
        assert 90 <= hue <= 135, (
            f"matrix --{name} is {tokens[name]} at {hue:.0f}° — phosphor green is nearer 105 "
            f"than 150, and past 140 it reads as mint")
    #: And the semantics keep their own hues on top of it.
    assert _hue_and_luminance(tokens["bad"])[0] < 30 or \
        _hue_and_luminance(tokens["bad"])[0] > 340, "a defect is not red under matrix"
    assert 25 <= _hue_and_luminance(tokens["warn"])[0] <= 60, "a warning is not amber"
    assert 75 <= _hue_and_luminance(tokens["good"])[0] <= 150, "an established good is not green"


@pytest.mark.parametrize("lens", ["", "minimal"])
def test_the_lenses_the_founder_reads_in_are_not_cold(lens):
    """Neutral-to-warm, said as a measurement.

    A grey with more blue in it than red reads cold, and a whole console built
    from them reads like a spreadsheet at night. Monochrome and Minimal are the
    two the founder actually works in, so their surfaces and their type are
    required to be neutral or warm. The semantics are exempt: an unestablished
    reading is steel because that is what it means.
    """
    tokens = _theme_tokens(lens)
    for name in _THEME_TOKENS:
        colour = tokens[name].lstrip("#")
        if len(colour) == 3:                        # `#000` is three digits, not six
            colour = "".join(c * 2 for c in colour)
        red, blue = int(colour[0:2], 16), int(colour[4:6], 16)
        assert red >= blue, (
            f"{lens or 'monochrome'} --{name} is {tokens[name]}: more blue than red, which "
            f"reads cold")


def test_the_shipped_lens_accents_in_warm_amber_without_becoming_the_warning():
    """The founder asked for a restrained warm amber accent on the default lens.
    An amber accent beside an amber warning is one hue doing two jobs, so they
    are separated by brightness instead — and the separation test above is what
    holds that true."""
    tokens = _theme_tokens("")
    accent_hue, accent_lum = _hue_and_luminance(tokens["accent"])
    warn_hue, warn_lum = _hue_and_luminance(tokens["warn"])
    assert 20 <= accent_hue <= 55, f"the accent is at {accent_hue:.0f}°, which is not amber"
    assert abs(accent_hue - warn_hue) < 20, "they are different hues, so this test is not needed"
    brighter = (max(accent_lum, warn_lum) + 0.05) / (min(accent_lum, warn_lum) + 0.05)
    assert brighter >= 1.6, (
        f"the accent and the warning are {brighter:.2f}:1 apart in brightness and share a hue")


def test_no_size_in_either_stylesheet_escapes_the_tokens():
    """**The readability floor, held in the portable suite.**

    A wide screen raises the type by moving four variables. Any size written as
    a literal ignores that — and fifty-four of them did, which is why the first
    ultrawide capture fitted a great deal of text at eleven and a half pixels
    and the founder could not read it. Measuring in a browser found them; this
    keeps them out, on a machine with no browser.

    Only the token declarations themselves may carry a number.
    """
    import re

    import console

    for name, style in (("projection", projection._STYLE), ("console", console._SHELL_STYLE)):
        for line in style.splitlines():
            if re.search(r"--fs[a-z-]*:\s*[0-9.]+px", line):
                continue                      # the declarations the rest refer to
            found = re.search(r"font-size:\s*([0-9.]+)px", line)
            assert not found, (
                f"{name}: `{line.strip()}` fixes a size at {found.group(1)}px, so it does not "
                f"grow with the screen or move when the operator changes it")


def test_the_readability_floor_rises_with_the_screen():
    """A wider display is for seeing MORE, not the same thing smaller. Each
    breakpoint must raise the body, label and state sizes rather than lower
    them."""
    import re

    import console

    tiers = []
    for match in re.finditer(r"@media\(min-width:(\d+)px\)\{([^@]*?)\}\n", console._SHELL_STYLE,
                             re.S):
        width, block = int(match.group(1)), match.group(2)
        sizes = dict(re.findall(r"--(fs|fs-micro|fs-state|fs-forensic):([0-9.]+)px", block))
        if sizes:
            tiers.append((width, {k: float(v) for k, v in sizes.items()}))
    tiers.sort()
    assert len(tiers) >= 3, f"only {len(tiers)} widths change the type"
    for key in ("fs", "fs-micro", "fs-state"):
        values = [sizes[key] for _w, sizes in tiers if key in sizes]
        assert values == sorted(values), f"--{key} does not rise with the screen: {values}"
    widest = tiers[-1]
    assert widest[1]["fs"] >= 15, f"at {widest[0]}px the body is {widest[1]['fs']}px"
    assert widest[1]["fs-micro"] >= 10.5, "the field labels are below the floor on an ultrawide"


def test_the_stylesheet_parses_and_every_lens_block_is_reachable():
    """**Every lens rendered as the default for several commits and no test
    noticed.**

    A stray `}` sat between the default palette and the first lens. Every check
    in this file reads `_STYLE` as TEXT — it finds the block, reads the hex out
    of it, and confirms the hues are right — so a syntax error that stops a
    browser reaching the block is invisible to all of them. It was found by
    looking at a screenshot of the matrix lens and seeing graphite.

    This is the cheap structural half: the braces balance, and every lens block
    begins at the top level rather than inside another rule. The other half is a
    browser being asked what colour it is actually drawing, which the session's
    interaction driver does.
    """
    import console

    for name, style in (("projection", projection._STYLE), ("console", console._SHELL_STYLE)):
        assert style.count("{") == style.count("}"), (
            f"{name}: {style.count('{')} opening braces and {style.count('}')} closing")
        depth = 0
        for index, character in enumerate(style):
            if character == "{":
                depth += 1
            elif character == "}":
                depth -= 1
                assert depth >= 0, (
                    f"{name}: a closing brace at {index} with nothing open — every rule after "
                    f"it is at the mercy of the parser's error recovery")
        assert depth == 0

    style = projection._STYLE
    for lens in projection.LENSES:
        if not lens:
            continue
        at = style.index(f'[data-theme="{lens}"]')
        opened = style.count("{", 0, at) - style.count("}", 0, at)
        assert opened == 0, (
            f"the {lens} block starts {opened} level(s) inside another rule, so a browser "
            f"never reaches it")


def test_each_lens_actually_changes_what_would_be_drawn():
    """Not *the block exists* — *the values differ*. Two lenses whose tokens
    happened to be identical would pass every other check in this file."""
    default = _theme_tokens("")
    for lens in projection.LENSES:
        if not lens:
            continue
        tokens = _theme_tokens(lens)
        moved = [name for name in _THEME_TOKENS if tokens[name] != default[name]]
        assert len(moved) >= 6, (
            f"the {lens} lens moves only {moved}, which is not a lens")


#: Tokens that fill AREA rather than carry information. A lens may make them any
#: hue it likes and may not make them bright: a console whose tables are a
#: mid-tone field is a console painted that colour, whatever its hue is.
_SURFACE_TOKENS = ("ground", "panel", "panel-2", "panel-3")


@pytest.mark.parametrize("lens", [l for l in projection.LENSES if l] + [""])
def test_the_large_surfaces_of_a_dark_lens_stay_dark(lens):
    """**The founder's review of the corrected Matrix: the hue was right and the
    surfaces were far too bright.**

    Checking that a lens is green says nothing about how much of the screen is
    green. These are the tokens that fill area — the ground and the three panel
    steps — and every dark lens holds them near the ground in luminance, so the
    darkness dominates the area and the phosphor dominates the information.
    """
    tokens = _theme_tokens(lens)
    for name in _SURFACE_TOKENS:
        _hue, brightness = _hue_and_luminance(tokens[name])
        assert brightness <= 0.045, (
            f"{lens or 'monochrome'} --{name} is {tokens[name]} at luminance "
            f"{brightness:.4f} — a surface that bright is a filled field, not a ground")
    _hue, ground = _hue_and_luminance(tokens["ground"])
    assert ground <= 0.010, (
        f"{lens or 'monochrome'} --ground is {tokens['ground']} at {ground:.4f}")
    #: And they still have to be told apart, or the page is one flat slab.
    steps = [_hue_and_luminance(tokens[name])[1] for name in _SURFACE_TOKENS]
    assert steps == sorted(steps), f"{lens or 'monochrome'}: the surfaces do not step up"
    assert steps[-1] > steps[0], f"{lens or 'monochrome'}: ground and panels are identical"


def test_the_matrix_surfaces_are_far_darker_than_its_information():
    """The division of labour, as a ratio. Type and accent carry the light; the
    surfaces do not compete with them."""
    tokens = _theme_tokens("matrix")
    _hue, brightest_surface = max(
        (_hue_and_luminance(tokens[name]) for name in _SURFACE_TOKENS), key=lambda p: p[1])
    for carrier in ("ink", "accent"):
        _hue, light = _hue_and_luminance(tokens[carrier])
        assert light / max(brightest_surface, 1e-6) > 40, (
            f"--{carrier} is only {light / max(brightest_surface, 1e-6):.0f}× the brightest "
            f"surface; the page reads as a green field with brighter green on it")


def test_a_medium_green_panel_would_be_caught():
    """The bound. Every assertion above passes over a palette that is already
    dark, so the shapes it forbids are planted."""
    for token, value in (("panel", "#1f5a28"), ("panel-3", "#2b7a34"), ("ground", "#0d2f14")):
        _hue, brightness = _hue_and_luminance(value)
        assert brightness > 0.045 or token == "ground", (
            f"{value} is not bright enough to be a useful counterexample")
        if token == "ground":
            assert brightness > 0.010, value


# --- every lens is a dark lens, and the rule is a hairline --------------------------


def test_every_lens_is_a_dark_lens_and_no_operating_system_can_change_that():
    """The founder's rule after reviewing the rendered set.

    A light palette behind `prefers-color-scheme` was a sixth lens nobody
    chose, reachable only by an OS setting, and reviewed by nobody: the default
    lens turned white on a machine set to light. It is gone, and this refuses
    its return — both the media query and, more importantly, the property it
    would have to violate.
    """
    style = projection._STYLE
    assert "prefers-color-scheme:light" not in style, (
        "a light palette is back; every lens in this release is a dark lens")
    for lens in projection.LENSES:
        tokens = _theme_tokens(lens)
        for surface in ("ground", "panel", "panel-2", "panel-3"):
            light = _hue_and_luminance(tokens[surface])[1]
            assert light < 0.05, (
                f"{lens or 'monochrome'} --{surface} is {tokens[surface]} at luminance "
                f"{light:.4f}: that is not a dark-mode surface")
        assert _hue_and_luminance(tokens["ink"])[1] > 0.25, (
            f"{lens or 'monochrome'} draws its type at {tokens['ink']}, which is not "
            f"information on a dark ground")


def test_no_container_paints_the_rule_across_everything_its_children_miss():
    """A grid whose own background is `--rule` paints the rule over every area
    its children do not cover. Where one column is shorter than its row that is
    not a hairline, it is a field — several hundred square pixels of mid-green
    in the ultrawide Matrix capture, under a short column, which is exactly
    what *large panels must not look filled with medium-strength colour* means.

    The containers are the ground now and the 1px gap is painted by the
    children's own spread shadows, which meet inside it.
    """
    import re

    # ANY CONTAINER WITH A GAP, whatever its display mode, and either rule token.
    # The first version rejected the literal `background:var(--rule)` and only
    # on `display:grid`: an independent reader restored the same field with
    # `--rule-strong`, and again with `display:flex`, and both survived.
    for name, sheet in (("projection", projection._STYLE), ("console", _console_style())):
        for rule in re.findall(r"([^{}]*)\{([^{}]*)\}", sheet):
            selector, body = rule[0].strip().splitlines()[-1].strip(), rule[1]
            flat = body.replace(" ", "")
            paints = ("background:var(--rule)" in flat
                      or "background:var(--rule-strong)" in flat)
            if not paints:
                continue
            spaced = re.search(r"gap:(?!0[a-z;}]|0$)", flat) is not None
            lays_out = "display:grid" in flat or "display:flex" in flat
            assert not (spaced and lays_out), (
                f"{name}: `{selector}` lays its children out with a gap and paints a rule "
                f"token behind every area they do not cover. That is a field, not a "
                f"hairline, wherever one child is shorter than its row")
    assert "--seam:0 0 0 1px var(--rule)" in projection._STYLE, "the hairline token is gone"

    # AND EVERY CONVERTED CONTAINER STILL DRAWS ITS SEAM. Moving a grid to the
    # ground without giving its children the hairline does not leave a fainter
    # divider, it leaves none — and a mutant that emptied `main>*` survived the
    # first version of this test, which asked only that the token existed.
    for name, sheet in (("projection", projection._STYLE), ("console", _console_style())):
        flat = sheet.replace(" ", "")
        containers = re.findall(r"\n([.\w-]+)\{[^{}]*display:grid[^{}]*"
                                r"background:var\(--ground\)[^{}]*\}",
                                sheet.replace("\n", "\n"))
        for selector in set(containers):
            assert f"{selector}>*{{box-shadow:var(--seam)}}".replace(" ", "") in flat, (
                f"{name}: `{selector}` was moved to the ground and its children were never "
                f"given the seam, so it has no dividers at all")
        assert containers or name == "projection", f"{name}: no container was converted"


def _console_style() -> str:
    import console

    return console._SHELL_STYLE


def _perceptible(before: str, after: str) -> bool:
    """Whether a reader could see the difference between two substrate values.

    A tenth of a pixel is not a presentation identity. An independent reader
    made Matrix differ from Terminal by `13px` against `13.0001px` and the
    uniqueness check accepted it, because the check compared strings.
    """
    if before is None or after is None:
        return True
    def number(value):
        match = re.match(r"^(-?[\d.]+)", str(value).strip())
        return float(match.group(1)) if match else None

    a, b = number(before), number(after)
    if a is None or b is None:
        return str(before).strip() != str(after).strip()
    #: a whole pixel, or a tenth of a line-height — the smallest steps the
    #: settings panel itself offers a reader.
    floor = 0.08 if max(abs(a), abs(b)) < 4 else 1.0
    return abs(a - b) >= floor


def test_the_lenses_differ_in_rhythm_and_not_only_in_hue():
    """Five lenses that differ only in colour are five names for one design,
    and the painted-area measurement said so: every lens covered the screen in
    the same three surfaces at the same three luminances.

    A lens may move the substrate — rhythm, framing, weight. It may never move
    a word, an order, a mark or a meaning, which the tests above already hold.
    """
    import re

    style = projection._STYLE
    substrate = ("--lh", "--pad-y", "--pad-x", "--gap", "--fs", "--fs-micro")
    shapes = {}
    for lens in projection.LENSES:
        if not lens:
            continue
        block = style[style.index(f':root[data-theme="{lens}"]{{'):]
        # every block for this lens, palette and substrate alike
        blocks = re.findall(rf':root\[data-theme="{lens}"\]\{{([^}}]*)\}}', style)
        found = {}
        for chunk in blocks:
            for token in substrate:
                match = re.search(rf"{re.escape(token)}:\s*([^;}}]+)", chunk)
                if match:
                    found[token] = match.group(1).strip()
        shapes[lens] = found
        assert block

    # WHAT EACH LENS RESOLVES TO, against what the default resolves to. Two
    # earlier versions of this counted declarations instead: one asked for
    # three lenses to declare anything, and one asked each to declare two
    # tokens. A mutant that renamed Terminal's `--lh` and `--pad-y` survived
    # both, because the block still *declared* two other tokens — one of which
    # was the default's own value.
    base = {}
    root = style[style.index(":root{"):]
    root = root[:root.index("}")]
    for token in substrate:
        match = re.search(rf"{re.escape(token)}:\s*([^;}}]+)", root)
        if match:
            base[token] = match.group(1).strip()
    assert len(base) >= 4, f"the default declares no substrate to differ from: {base}"

    seen: dict = {}
    for lens, found in shapes.items():
        differs = {k: v for k, v in found.items()
                   if base.get(k) != v and _perceptible(base.get(k), v)}
        assert len(differs) >= 2, (
            f"{lens} resolves to the default's rhythm except for {sorted(differs)}: that is a "
            f"recolour, not a presentation identity. It declares {sorted(found)} and the "
            f"default is {base}")
        key = tuple(sorted(differs.items()))
        assert key not in seen, (
            f"{lens} and {seen[key]} have identical rhythm as well as identical structure")
        seen[key] = lens
    assert len(seen) == len(shapes) >= 4, f"only {sorted(shapes)} are named lenses"



#: What the page paints as an area a reader has to tell apart from the area
#: beside it — the meters, the calendar cells, the hour bars and the
#: distribution segments. Text is not in it: every state's text also carries a
#: glyph, and the accent is deliberately close to the type in the quiet lenses
#: because the founder asked for a restrained accent, not a second state.
_CHART_FILLS = ("ink", "bad", "warn", "unknown", "good")


def test_no_two_things_the_charts_paint_are_the_same_colour():
    """The tone-separation test compares the five semantics against each other
    and never against `ink` — which is exactly the collision a single-hue lens
    creates, because `ink` is what the local bars and the local calendar cells
    are drawn in.

    An independent reader found Matrix's `--good` 13° from its `--dim` at a
    brightness ratio of 1.36, under this release's own 22°/1.6 threshold. In a
    phosphor lens *good green* beside *dim green* is the collision worth
    moving, and it moved. The pairs left close are text against text, where the
    glyph carries the meaning too — recorded as a limitation rather than forced
    into a rule that would contradict the design brief.
    """
    import itertools

    for lens in projection.LENSES:
        tokens = _theme_tokens(lens)
        for first, second in itertools.combinations(_CHART_FILLS, 2):
            a = _hue_and_luminance(tokens[first])
            b = _hue_and_luminance(tokens[second])
            apart = min(abs(a[0] - b[0]), 360 - abs(a[0] - b[0]))
            ratio = ((max(a[1], b[1]) + 0.05) / (min(a[1], b[1]) + 0.05))
            assert apart >= 22 or ratio >= 1.6, (
                f"{lens or 'monochrome'}: --{first} {tokens[first]} and --{second} "
                f"{tokens[second]} are {apart:.0f}° apart at {ratio:.2f}:1 — two areas of "
                f"a chart a reader could not tell apart")

    #: NOT VACUOUS: the fills must actually be the tokens the stylesheet paints
    #: with, or this compares a list nobody uses.
    for token in _CHART_FILLS:
        assert f"background:var(--{token})" in projection._STYLE \
            or f"background:var(--{token})" in _console_style(), (
                f"--{token} is in the chart-fill list and nothing paints with it")


def test_a_good_state_is_never_the_same_green_as_the_type_beside_it():
    """**N3.** The chart-fill guard compares the semantics against `ink`, and
    the collision an independent reader actually found was `good` against
    `dim` — Matrix at 12.7° and 1.36:1, under this release's own 22°/1.6 floor.
    The palette moved; the guard did not cover the pair its own docstring named,
    so reverting the palette left it green.

    `good` is the one semantic drawn as a chart fill *and* set beside secondary
    prose in a single-hue lens, which is where a good state and ordinary dim
    type become the same colour. The pairs deliberately left close — a warm
    monochrome `warn` against warm greys, steel `unknown` against steel `dim` —
    are recorded as a limitation and are not this.
    """
    for lens in projection.LENSES:
        tokens = _theme_tokens(lens)
        a = _hue_and_luminance(tokens["good"])
        b = _hue_and_luminance(tokens["dim"])
        apart = min(abs(a[0] - b[0]), 360 - abs(a[0] - b[0]))
        ratio = ((max(a[1], b[1]) + 0.05) / (min(a[1], b[1]) + 0.05))
        assert apart >= 22 or ratio >= 1.6, (
            f"{lens or 'monochrome'}: --good {tokens['good']} and --dim {tokens['dim']} are "
            f"{apart:.0f}° apart at {ratio:.2f}:1 — a good state and ordinary secondary type "
            f"are the same colour")


def _two_window_capacity(tmp_path, observed_at, window_names):
    """A CAPACITY.json with one pool per named window of one observation whose
    `rolling_5h` window is UNAVAILABLE beside an exposed `weekly` at 20%."""
    import capacity
    import resource_observation

    observation = resource_observation.from_provider_quota({
        "schema": "runtime-pack-quota-1",
        "provider_id": "provider-a", "billing_pool_id": "pool-a",
        "observed_at": observed_at,
        "windows": [{"name": "rolling_5h", "availability": "UNAVAILABLE"},
                    {"name": "weekly", "used_percentage": 20}],
    })
    pools = [capacity.pool_from_observation(
        observation, pool_id=f"pool-{name}", kind="independent",
        window="weekly" if name == "weekly" else "rolling", window_name=name,
        billing_mode="subscription", provider_id="provider-a") for name in window_names]
    (tmp_path / "CAPACITY.json").write_text(json.dumps({
        "pools": [dataclasses.asdict(pool) for pool in pools], "reserve": {"coordinator": 10}}))
    return tmp_path / "CAPACITY.json"


@pytest.mark.parametrize("age_s,verdict", [(60, "FRESH"), (7200, "STALE")])
def test_an_exposed_window_is_labelled_with_its_own_freshness_not_its_pools(
        tmp_path, age_s, verdict):
    """A pool measured on an UNAVAILABLE window reads UNAVAILABLE on its own
    line; the exposed window beside it still carries the observation's verdict,
    and a second pool measured on that window renders the same line."""
    import time as _time

    path = _two_window_capacity(tmp_path, _time.time() - age_s, ["rolling_5h", "weekly"])
    rendered = projection._capacity_panel(path).render()
    lines = rendered.splitlines()
    assert any(line.lstrip().startswith("pool-rolling_5h ") and "0 active · UNAVAILABLE" in line
               for line in lines)
    assert any(line.lstrip().startswith("pool-weekly ") and f"0 active · {verdict}" in line
               for line in lines)
    weekly = [line for line in lines if line.lstrip().startswith("weekly: ")]
    assert len(weekly) == 2, "each pool renders the observation's windows"
    assert weekly[0] == weekly[1]
    assert f"· {verdict} (age " in weekly[0] and "UNAVAILABLE" not in weekly[0]
    assert "rolling_5h: UNAVAILABLE (not exposed by the source)" in rendered


# --- quarantine, visible and blocking (D36) -------------------------------------------
#
# One coordinator reading feeds every state surface: `project()` loads and
# derives once, through the quarantine readers, and hands that reading to the
# headline, the vocabulary and the liveness panel. A quarantined wait or row is
# an unknown — so it reaches the header, the attention list and the exit status
# — and nothing set aside reaches a figure. Fixtures here carry no time fields
# (human waits with no `declared_at`, records with no `updated_at`), because a
# projection reads the wall clock and takes no `now`.

QUARANTINE_GOOD_HUMAN = {"job_id": "human", "kind": "human", "expects": "a decision"}
QUARANTINE_BAD_KIND = {"job_id": "x", "kind": "bogus-kind", "expects": "e"}
QUARANTINE_COMPLETE = (
    "surface=a-surface family=a-family agent=a-client model=a-model model_observed=a-model "
    "identity_method=execution_surface_turn_record auth=subscription effort_observed=high "
    "isolation=read-only network=none build=1.2.3"
)
QUARANTINE_T0 = 1792497600.0  # 2026-10-20T12:00:00Z, the dashboard's pinned moment

#: The three records whose only defect is one malformed wait, and what the
#: admitted part alone derives — the answer a liveness-only change would leak.
F1_RECORDS = {
    "F1a": ({"capability": "C", "terminal": True, "waits": [QUARANTINE_BAD_KIND]},
            State.TERMINAL, "wait entry 1 (job_id x): IntegrityError: no such wait kind"),
    "F1b": ({"capability": "C", "waits": [QUARANTINE_BAD_KIND]},
            State.ACTIONABLE_WORK_READY,
            "wait entry 1 (job_id x): IntegrityError: no such wait kind"),
    "F1c": ({"capability": "C", "waits": [QUARANTINE_GOOD_HUMAN, QUARANTINE_BAD_KIND]},
            State.BLOCKED_ON_HUMAN,
            "wait entry 2 (job_id x): IntegrityError: no such wait kind"),
}


def _quarantine_project(root, record=None, rows=None, *, discovery=False):
    root.mkdir(parents=True)
    (root / "PROJECT.yaml").write_text(
        "project:\n  name: example\n  repo_path: .\npublication:\n  intent: internal\n"
        "routing:\n  observations: observations.jsonl\n"
        + ("  discovery: discovery.json\n" if discovery else ""), encoding="utf-8")
    if discovery:
        (root / "discovery.json").write_text(json.dumps({
            "schema": "runtime-pack-discovery-1", "producer": "a-client",
            "models": [{"identifier": "a-model"}]}), encoding="utf-8")
    if record is not None:
        (root / "CONTINUATION.json").write_text(json.dumps(record), encoding="utf-8")
    if rows is not None:
        (root / "observations.jsonl").write_text(
            "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    return root


def _quarantine_row(**changes):
    row = {"configuration": QUARANTINE_COMPLETE, "task_class": "T", "outcome": "validated"}
    row.update(changes)
    return row


def _named_panel(view, title):
    return next(panel for panel in view.panels if panel.title == title)


def _new_continuation_name(name):
    found = getattr(continuation, name, None)
    assert found is not None, f"continuation.{name} does not exist"
    return found


# --- the 2.6.0 answer differential (the baseline trees) -------------------------------
#
# Defined here rather than shared, because the shared fixture module is not this
# file's to edit. Both trees are `git archive` of the manifest's
# `baseline_revision`; the candidate takes this working tree's `tools/*.py`.
# Both sides run with one hash seed; the only text normalisation is each tree's
# own root -> `<ROOT>`.

def _projection_pack():
    from pathlib import Path

    return Path(__file__).resolve().parents[2]


def _baseline_revision() -> str:
    stated = str(json.loads((_projection_pack() / "PACK_MANIFEST.json")
                            .read_text(encoding="utf-8")).get("baseline_revision") or "")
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
    import tarfile

    archive = subprocess.run(
        ["git", "archive", "--format=tar", _baseline_revision()], cwd=str(_projection_pack()),
        capture_output=True, check=True, timeout=600, env=_quiet_env()).stdout
    trees = {}
    for side in ("baseline", "candidate"):
        root = tmp_path_factory.mktemp(side)
        with tarfile.open(fileobj=io.BytesIO(archive)) as bundle:
            bundle.extractall(root, filter="data")
        trees[side] = root
    for source in sorted((_projection_pack() / "tools").glob("*.py")):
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


def test_quarantine_blocker_is_visible_in_projection(tmp_path, baseline_trees, capsys):
    import qualification
    from backend_contract import grades_from_observations

    _assert_the_frame_line_normalisation_is_narrow()
    # ZERO COUNT: every projection CLI mode is 2.6.0's, byte for byte — no
    # stray "quarantined: 0", no new line, no new unknown. The records include
    # the three F1 records with their malformed wait removed.
    clean_records = {
        "clean": {"capability": "C", "actionable": ["next"], "waits": [QUARANTINE_GOOD_HUMAN]},
        "falsy waits": {"capability": "C", "waits": {}},
    }
    for name, (record, _state, _finding) in F1_RECORDS.items():
        clean_records[f"{name} admitted"] = dict(
            record, waits=[w for w in record["waits"] if w is not QUARANTINE_BAD_KIND])
    theme = next(lens for lens in projection.LENSES if lens)
    modes = {
        "PJ-1": ["."],
        "PJ-2": [".", "--html"],
        "PJ-3": [".", "--html", "--title", "T", "--theme", theme, "--accent", "#000000"],
        "PJ-4": [".", "--contract", "PROJECT.yaml", "--continuation", "CONTINUATION.json",
                 "--capacity", "CAPACITY.json"],
        "PJ-1 by path": None,
    }
    for index, (name, record) in enumerate(clean_records.items()):
        root = _quarantine_project(tmp_path / f"clean-{index}", record,
                                   [_quarantine_row(), _quarantine_row(identity="x"),
                                    _quarantine_row(task_class="U", pool_id=0)], discovery=True)
        (root / "CAPACITY.json").write_text(json.dumps({
            "pools": [{"pool_id": "p", "kind": "independent", "window": "weekly",
                       "remaining": 10, "unit": "requests"}],
            "reserve": {"coordinator": 1}}), encoding="utf-8")
        for mode, argv in modes.items():
            argv = [str(root)] if argv is None else argv
            answers = {}
            for side, tree in baseline_trees.items():
                done = subprocess.run(
                    [sys.executable, "-B", str(tree / "tools" / "projection.py"), *argv],
                    cwd=str(root), capture_output=True, timeout=600, env=_quiet_env())
                answers[side] = _answer_text(done, tree, cli=True)
            assert "model routing" in answers["baseline"], (name, mode)
            assert answers["candidate"] == answers["baseline"], f"{name} {mode}:\n" + (
                _difference(answers))

    # Rows set aside: the count leads the routing panel's unknowns, the panel's
    # summary says it in the BAD tone, the findings follow the identities line,
    # and every figure is the admitted rows' alone.
    cases = {
        "P2 and P4": ([_quarantine_row(), _quarantine_row(identity={"bogus": "x"}),
                       _quarantine_row(pool_id=["x"])],
                      ["line 2: P2 identity names a field nothing reads",
                       "line 3: P4 pool_id is a non-empty list or object"]),
        "ten P1": ([_quarantine_row()] + [_quarantine_row(configuration=5)] * 10,
                   [f"line {n}: P1 configuration is not text" for n in range(2, 10)]
                   + ["2 more"]),
    }
    for index, (name, (rows, listed)) in enumerate(cases.items()):
        root = _quarantine_project(tmp_path / f"rows-{index}", rows=rows)
        valid_only = tmp_path / f"valid-{index}.jsonl"
        valid_only.write_text(json.dumps(rows[0]) + "\n", encoding="utf-8")
        graded = qualification.qualifications_from_observations(valid_only)
        priors = grades_from_observations(valid_only)
        quarantined = len(rows) - 1

        view = projection.project(root)
        panel = _named_panel(view, "model routing and what its evidence supports")
        assert panel.unknown[:1] == [
            f"{quarantined} observation row(s) quarantined from {root / 'observations.jsonl'}; "
            "closure blocked"], name
        assert panel.summary == (f"{quarantined} quarantined; {len(graded)} configuration(s), "
                                 f"{len(priors)} prior(s)"), name
        assert panel.summary_tone == projection.Tone.BAD, name
        rows_said = panel.rows()
        labels = [line.label for line in rows_said]
        assert [line.text for line in rows_said if line.label == "observations"] == ["1"], name
        assert [c.value for c in panel.cells if c.label == "observations"] == ["1"], name
        assert [c.value for c in panel.cells if c.label == "configuration-specific"] == [
            str(len(graded))], name
        at = labels.index("complete identities")
        assert rows_said[at].text == "1 of 1", name
        said = rows_said[at + 1:at + 1 + len(listed)]
        assert [(line.text, line.tone, line.label, line.depth) for line in said] == [
            (text, projection.Tone.MUTED, "quarantined", 1) for text in listed], name
        assert "nothing reads. Known" not in panel.render(), (
            f"{name}: the panel read a quarantined row's identity")
        assert panel.unknown[0] in view.unknowns
        assert projection._cli([str(root)]) == 1
        capsys.readouterr()


#: The module the counting code looks itself up in. A swapped-in code object
#: runs with the INSTRUMENTED function's globals, where none of this file's
#: names exist, so its state lives in one registry reachable from anywhere.
_CALL_REGISTRY = "_projection_oracle_call_registry"


def _call_registry():
    import types

    registry = sys.modules.get(_CALL_REGISTRY)
    if registry is None:
        registry = types.ModuleType(_CALL_REGISTRY)
        registry.entries, registry.wrapper_codes = {}, set()

        def dispatch(key, frame, args, kwargs):
            counter, label, original = registry.entries[key]
            # The immediate caller: the first frame that is neither a counting
            # wrapper nor this registry, so nested counters agree about it.
            caller = frame.f_back
            while caller is not None and (caller.f_code in registry.wrapper_codes
                                          or caller.f_globals.get("__name__") == _CALL_REGISTRY):
                caller = caller.f_back
            counter.record(label, caller.f_globals.get("__name__") if caller else None)
            return original(*args, **kwargs)

        dispatch.__module__ = _CALL_REGISTRY
        registry.dispatch = dispatch
        sys.modules[_CALL_REGISTRY] = registry
    return registry


def _counting_code(key, freevars, *, generator=False):
    """The code of a function that records its call under `key` and delegates.
    It has exactly as many free variables as the function it replaces (whose
    closure cells must still fit), never uses them, and binds no name a free
    variable could share. For a generator function it is itself a generator
    (the interpreter refuses to swap one kind of code for the other), so the
    call is recorded when the generator is first advanced — once, however
    often it yields."""
    lines = ["def _outer():"]
    lines += [f"    {name} = None" for name in freevars]
    lines.append("    def counted(*_counted_args, **_counted_kwargs):")
    if freevars:
        lines.append("        (" + ", ".join(freevars) + ",)")
    lines.append(f"        {'yield from' if generator else 'return'} "
                 f"__import__('sys').modules[{_CALL_REGISTRY!r}].dispatch("
                 f"{key!r}, __import__('sys')._getframe(0), _counted_args, _counted_kwargs)")
    lines.append("    return counted")
    namespace = {}
    exec("\n".join(lines), namespace)
    return namespace["_outer"]().__code__


class _CallCounter:
    """Count CALLS to callables, however a caller reached them.

    A plain function is instrumented AS AN OBJECT: a private copy keeps its
    original code, and the function's own `__code__` is replaced by code that
    records the call and delegates to the copy. Every existing reference — the
    owner module's attribute, a direct import, an alias prebound in any other
    module, a `functools.partial`, a method, a function-local import — is the
    same object, so every call counts, once, at entry (a generator once, when
    first advanced, however often it yields). A callable with no code object to swap (a C-level
    wrapper such as `functools.lru_cache`) cannot be instrumented that way; for
    it, the nearest equivalent is used — every module-level name in every
    loaded module that holds it, and every `functools.partial` of it that the
    garbage collector can see (re-pointed in place), is replaced by a counting
    proxy; a reference held any other way (a local, a container) to the
    wrapper itself is not seen. While a function's code is swapped its
    `inspect.signature` is pinned to the real one; its `__code__` identity
    necessarily differs until exit. A watched
    legacy call is held against `consumer` only when that module's own code is
    the immediate caller. Setup that fails part-way is rolled back, and every
    code object and name is restored on exit, whatever happened."""

    def __init__(self, functions, *, legacy=(), consumer="projection"):
        self.functions, self.legacy, self.consumer = functions, legacy, consumer
        self.calls = {label: 0 for label in functions}
        self.legacy_from_consumer = []
        self._undo = []

    def record(self, label, caller):
        self.calls[label] += 1
        if label in self.legacy and caller == self.consumer:
            self.legacy_from_consumer.append(label)

    def __enter__(self):
        import types

        registry = _call_registry()
        try:
            for label, function in self.functions.items():
                if isinstance(function, types.FunctionType):
                    self._instrument(registry, label, function)
                elif callable(function):
                    self._replace_names(label, function)
                else:
                    raise TypeError(f"{label} is not callable, so it cannot be counted")
        except BaseException:
            self._restore()
            raise
        return self

    def _instrument(self, registry, label, function):
        import inspect
        import types

        if function.__code__.co_flags & (inspect.CO_COROUTINE | inspect.CO_ASYNC_GENERATOR):
            raise TypeError(f"{label} is a coroutine function; nothing here counts one")
        original = types.FunctionType(function.__code__, function.__globals__, function.__name__,
                                      function.__defaults__, function.__closure__)
        original.__kwdefaults__ = function.__kwdefaults__
        original.__qualname__ = function.__qualname__
        key = f"{id(self)}:{label}"
        # While the code is swapped, `inspect.signature` would read the
        # counting code's `(*args, **kwargs)`: pin the real signature for the
        # duration and put the attribute back as it was. (`__code__` itself
        # necessarily differs while a swap is active.) Computed FIRST, before
        # anything is touched: a callable whose signature cannot be computed
        # fails here with nothing to roll back.
        signature = inspect.signature(function)
        code = _counting_code(key, function.__code__.co_freevars,
                              generator=bool(function.__code__.co_flags & inspect.CO_GENERATOR))
        saved = function.__code__
        had_signature = "__signature__" in function.__dict__
        saved_signature = function.__dict__.get("__signature__")

        def undo():
            function.__code__ = saved
            if had_signature:
                function.__signature__ = saved_signature
            else:
                function.__dict__.pop("__signature__", None)
            registry.entries.pop(key, None)
            registry.wrapper_codes.discard(code)
        # Registered BEFORE any step that changes anything, so a failure in
        # the steps below is rolled back by the same undo.
        self._undo.append(undo)
        registry.entries[key] = (self, label, original)
        registry.wrapper_codes.add(code)
        function.__signature__ = signature
        function.__code__ = code

    def _replace_names(self, label, function):
        import functools
        import gc

        def proxy(*args, **kwargs):
            caller = sys._getframe(1).f_globals.get("__name__")
            self.record(label, caller)
            return function(*args, **kwargs)

        for module in list(sys.modules.values()):
            namespace = getattr(module, "__dict__", None)
            if not isinstance(namespace, dict):
                continue
            for name, value in list(namespace.items()):
                if value is function:
                    namespace[name] = proxy
                    self._undo.append(
                        lambda namespace=namespace, name=name: namespace.__setitem__(
                            name, function))
        # A `functools.partial` of it, prebound anywhere (a module name, a
        # local, a container), holds the wrapper itself: re-point each, in
        # place, at the proxy, and back on exit.
        for found in gc.get_objects():
            if isinstance(found, functools.partial) and found.func is function:
                _func, args, keywords, attributes = found.__reduce__()[2]
                found.__setstate__((proxy, args, keywords, attributes))
                self._undo.append(
                    lambda found=found, args=args, keywords=keywords, attributes=attributes:
                    found.__setstate__((function, args, keywords, attributes)))

    def _restore(self):
        while self._undo:
            self._undo.pop()()

    def __exit__(self, *exc):
        self._restore()
        return False


def test_one_coordinator_reading_feeds_every_projection_state_surface(
        tmp_path, monkeypatch, capsys):
    import inspect

    import console
    import live_dashboard
    from errors import GateRefusal

    # 2.6.0 first: `load` refuses each record, and the admitted part alone
    # derives the state a liveness-only change would leak onto the headline.
    roots = {}
    for name, (record, admitted_state, _finding) in F1_RECORDS.items():
        root = _quarantine_project(tmp_path / name, record)
        with pytest.raises(GateRefusal):
            continuation.load(root / "CONTINUATION.json")
        admitted = dict(record, waits=[w for w in record["waits"] if w is not QUARANTINE_BAD_KIND])
        (tmp_path / f"{name}-admitted.json").write_text(json.dumps(admitted), encoding="utf-8")
        alone = continuation.derive(continuation.load(tmp_path / f"{name}-admitted.json"),
                                    relative_to=root)
        assert alone.state == admitted_state, name
        roots[name] = root

    # The derive-raise variant's record (asserted at the end): it loads with one
    # finding once the quarantine reader exists, and its admitted part makes
    # `derive` raise — here, on 2.6.0's own reader.
    broken_wait = {"job_id": "j", "kind": "path_exists", "expects": "a report",
                   "path": "missing.md", "not_beyond_seconds": 600, "pid": "++5"}
    raising = _quarantine_project(tmp_path / "derive-raises",
                                  {"capability": "C", "waits": [QUARANTINE_BAD_KIND, broken_wait]})
    (tmp_path / "derive-raises-admitted.json").write_text(
        json.dumps({"capability": "C", "waits": [broken_wait]}), encoding="utf-8")
    admitted = continuation.load(tmp_path / "derive-raises-admitted.json")
    with pytest.raises(ValueError) as failure:
        continuation.derive(admitted, relative_to=raising)

    # The instrument, shown able to see what it looks for: 2.6.0's projection
    # calls the legacy reader from its own code.
    import functools
    import types

    # THE INSTRUMENT ITSELF, pinned, before it is trusted with projection.
    owner = types.ModuleType("counter_owner")
    third = types.ModuleType("counter_third")
    consumer = types.ModuleType("counter_consumer")
    monkeypatch.setitem(sys.modules, "counter_owner", owner)
    monkeypatch.setitem(sys.modules, "counter_third", third)
    monkeypatch.setitem(sys.modules, "counter_consumer", consumer)
    exec("def target(value=1):\n    return value\n"
         "def pairs():\n    yield 1\n    yield 2\n", owner.__dict__)
    target, pairs = owner.target, owner.pairs
    target_code = target.__code__
    third.alias = target                                   # prebound in a third module
    bound = functools.partial(target, 7)                   # a partial made beforehand
    exec("from counter_third import alias\n"
         "def call_alias():\n    return alias(2)\n"
         "def call_local():\n    from counter_third import alias as local\n    return local(3)\n"
         "class Holder:\n    def method(self):\n        return alias(4)\n",
         consumer.__dict__)

    # Every way of reaching the function counts, one call each, and the
    # caller is the module whose code made the call.
    with _CallCounter({"target": target}, legacy=("target",),
                      consumer="counter_consumer") as counter:
        assert owner.target(1) == 1
        assert third.alias(1) == 1
        assert bound() == 7
        assert consumer.call_alias() == 2
        assert consumer.call_local() == 3
        assert consumer.Holder().method() == 4
    assert counter.calls == {"target": 6}
    assert counter.legacy_from_consumer == ["target", "target", "target"]
    assert target.__code__ is target_code

    # A generator is one call however often it yields; a cached C-level
    # wrapper, which has no code to swap, is two calls when called twice.
    @functools.lru_cache(maxsize=None)
    def cached(value):
        return value

    owner.cached, consumer.cached = cached, cached
    with _CallCounter({"cached": cached, "pairs": pairs}) as counter:
        consumer.cached(1)
        owner.cached(1)                                    # a cache hit, still a call
        assert list(pairs()) == [1, 2]
    assert counter.calls == {"cached": 2, "pairs": 1}
    assert (owner.cached, consumer.cached) == (cached, cached)

    # A prebound `functools.partial` of the cached wrapper (held in a module
    # name, a local, or a container) counts too, keeps its arguments, and
    # points at the wrapper again afterwards.
    bound_cached = functools.partial(cached, 9)
    keyword_cached = functools.partial(cached, value=4)
    held = [functools.partial(cached, 5)]
    owner.bound_cached = bound_cached
    with _CallCounter({"cached": cached}) as counter:
        assert bound_cached() == 9
        assert owner.bound_cached() == 9
        assert keyword_cached() == 4
        assert held[0]() == 5
        assert bound_cached.func is not cached            # the proxy, while counting
    assert counter.calls == {"cached": 4}
    assert [p.func for p in (bound_cached, keyword_cached, held[0])] == [cached] * 3
    assert (bound_cached.args, keyword_cached.keywords, held[0].args) == ((9,), {"value": 4}, (5,))
    assert bound_cached() == 9                             # and still works, uncounted

    # While a function's code is swapped its signature still reads as its own,
    # and afterwards the attribute is gone again.
    signature = inspect.signature(target)
    assert str(signature) == "(value=1)" and "__signature__" not in target.__dict__
    with _CallCounter({"target": target}):
        assert inspect.signature(target) == signature
        assert target.__code__ is not target_code         # the swap is really active
    assert inspect.signature(target) == signature
    assert "__signature__" not in target.__dict__ and target.__code__ is target_code
    with pytest.raises(RuntimeError):
        with _CallCounter({"target": target}):
            raise RuntimeError("body failure")
    assert "__signature__" not in target.__dict__ and target.__code__ is target_code

    # Two counters nested on one function both count, and both unwind.
    with _CallCounter({"target": target}) as outer:
        target()
        with _CallCounter({"target": target}, legacy=("target",),
                          consumer="counter_consumer") as inner:
            consumer.call_alias()
        target()
    assert (outer.calls, inner.calls) == ({"target": 3}, {"target": 1})
    assert inner.legacy_from_consumer == ["target"]
    assert target.__code__ is target_code

    # Setup that fails part-way rolls back everything it had already done.
    with pytest.raises(TypeError):
        with _CallCounter({"target": target, "cached": cached, "nothing": 42}):
            raise AssertionError("the block ran after a failed setup")
    assert target.__code__ is target_code
    assert (owner.cached, consumer.cached) == (cached, cached)
    assert target(5) == 5 and not sys.modules[_CALL_REGISTRY].entries

    # A watched callable whose signature cannot be computed fails the setup
    # with nothing left behind: no registry entry, no wrapper code, no swapped
    # code or pinned signature on the functions set up before it, and no
    # replaced names.
    exec("def broken(value=1):\n    return value\n", owner.__dict__)
    broken = owner.broken
    broken.__signature__ = 5                               # inspect.signature refuses this
    broken_code = broken.__code__
    with pytest.raises(TypeError):
        inspect.signature(broken)
    registry = sys.modules[_CALL_REGISTRY]
    with pytest.raises(TypeError):
        with _CallCounter({"target": target, "cached": cached, "broken": broken}):
            raise AssertionError("the block ran after a failed setup")
    assert not registry.entries and not registry.wrapper_codes
    assert target.__code__ is target_code and "__signature__" not in target.__dict__
    assert broken.__code__ is broken_code and broken.__signature__ == 5
    assert (owner.cached, consumer.cached) == (cached, cached)
    assert target(5) == 5 and broken(6) == 6

    load_with_quarantine = _new_continuation_name("load_with_quarantine")
    derive_with_quarantine = _new_continuation_name("derive_with_quarantine")

    for name, root in roots.items():
        record_path = root / "CONTINUATION.json"
        finding = F1_RECORDS[name][2]
        count_entry = f"1 wait entry quarantined from {record_path}; closure blocked"

        with _CallCounter({
                "load_with_quarantine": load_with_quarantine,
                "derive_with_quarantine": derive_with_quarantine,
                "load": continuation.load, "derive": continuation.derive},
                legacy=("load", "derive")) as counter:
            view = projection.project(root)
        assert {label: counter.calls[label] for label in (
            "load_with_quarantine", "derive_with_quarantine")} == {
            "load_with_quarantine": 1, "derive_with_quarantine": 1}, name
        assert counter.legacy_from_consumer == [], (
            f"{name}: projection still calls the legacy reader")

        liveness = _named_panel(view, "coordinator state")
        states = _named_panel(view, "the states this reading can report")
        lines = liveness.rows()
        at = [line.label for line in lines].index("state")
        # S1, S6: the headline and its rendered line.
        assert view.headline.partition(":")[0] == State.RECOVERY_REQUIRED, name
        assert f"\n  {view.headline}\n" in view.render(), name
        # S2: the vocabulary names RECOVERY_REQUIRED, and only it.
        assert [line.label for line in states.rows() if line.text == "THIS ONE"] == [
            State.RECOVERY_REQUIRED], name
        # S3, S4, S5: the liveness state, summary, and the why that leads with the count.
        assert lines[at].text == State.RECOVERY_REQUIRED, name
        assert liveness.summary == State.RECOVERY_REQUIRED, name
        assert lines[at + 1].text.startswith(
            "1 wait entry quarantined; closure blocked. Of the admitted part alone: "), name
        # The finding is said right after the why and before the wake line.
        assert (lines[at + 2].text, lines[at + 2].label, lines[at + 2].tone,
                lines[at + 2].depth) == (finding, "quarantined", projection.Tone.MUTED, 1), name
        assert lines[at + 3].text == "COORDINATOR_WAKE_REQUIRED", name
        # S7, S8: the page's state paragraph and its verdict class.
        body = projection.render_body(view)
        assert f"<p class=state>{State.RECOVERY_REQUIRED}</p>" in body, name
        assert "<div class='cmd v-bad'>" in body, name
        # S9: never the waiting instruction, which belongs to one other state.
        assert view.next_action != "wait — see the deadline above", name
        # The count: the liveness panel's first unknown, once in the view, once
        # in the attention list.
        assert liveness.unknown[:1] == [count_entry], name
        assert [u for u in view.unknowns if u.startswith("1 wait entry quarantined from")] == [
            count_entry], name
        assert [line.text for line in view.attention].count(
            f"coordinator state — {count_entry}") == 1, name
        # No job cell for the quarantined entry; the admitted wait keeps its own.
        jobs = [cell.fields.get("job") for cell in view.figure_of("job")]
        assert "x" not in jobs, name
        assert jobs == (["human"] if name == "F1c" else []), name
        # S10: the console's site, not edited, reads the same state.
        (site,) = console.survey([root])
        assert (site.state, site.tone) == (State.RECOVERY_REQUIRED, projection.Tone.BAD), name
        # S11: the live dashboard, for the same root.
        registry = tmp_path / f"{name}-registry.json"
        registry.write_text(json.dumps({"projects": [{"name": name, "root": str(root)}]}),
                            encoding="utf-8")
        (row,) = live_dashboard.build_snapshot(registry, now=QUARANTINE_T0)["projects"]
        assert row["state"] == State.RECOVERY_REQUIRED, name
        # S12: both exit statuses.
        assert projection._cli([str(root)]) == 1, name
        assert console._cli([str(root)]) == 1, name
        capsys.readouterr()

    # THE DERIVE-RAISE VARIANT: the record loads with one finding and its
    # admitted part makes `derive` raise. The count is not lost behind the
    # exception: it is the first unknown, the derivation failure the second.
    root = raising
    view = projection.project(root)
    liveness = _named_panel(view, "coordinator state")
    assert liveness.unknown[:2] == [
        f"1 wait entry quarantined from {root / 'CONTINUATION.json'}; closure blocked",
        f"the continuation record could not be derived: {failure.value}"]
    assert view.headline == projection._headline(None)
    assert inspect.signature(projection._headline).parameters["record"].default is (
        inspect.Parameter.empty)
    assert projection._cli([str(root)]) == 1
    assert console._cli([str(root)]) == 1
    capsys.readouterr()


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


def test_the_routing_panel_takes_figures_and_count_from_one_reading(tmp_path, monkeypatch):
    """The routing panel's figures, its quarantine count and its findings all
    describe ONE read of the observation log. On any read after the first the
    log gains a P2 row, a P4 row and a valid row; a panel that read twice would
    show a figure or a count the other half did not see."""
    first_rows = [_quarantine_row(), _quarantine_row()]
    later_rows = first_rows + [_quarantine_row(identity={"bogus": "x"}),
                               _quarantine_row(pool_id=["x"]), _quarantine_row()]
    root = _quarantine_project(tmp_path / "project", rows=first_rows)
    expected_root = _quarantine_project(tmp_path / "expected", rows=first_rows)
    later_root = _quarantine_project(tmp_path / "later-project", rows=later_rows)
    later = later_root / "observations.jsonl"

    def shown(project_root):
        panel = projection._routing_panel(project_root / "PROJECT.yaml")
        return (panel.summary, panel.summary_tone, list(panel.unknown),
                [(c.label, c.value) for c in panel.cells],
                [(line.label, line.text, line.tone) for line in panel.rows()])

    expected = shown(expected_root)
    assert not any("quarantined" in text for text in expected[2]), "the first content is clean"
    assert [value for label, value in expected[3] if label == "observations"] == ["2"]
    # The later content can show differently (the fixture), though the count is what pins it.
    assert shown(later_root) != expected

    shown(root)  # warm-up on the same path
    reads = _single_read_probe(monkeypatch, root / "observations.jsonl", later)
    answer = shown(root)
    monkeypatch.undo()
    assert len(reads) == 1, f"the panel read the log {len(reads)} times: {reads}"
    assert answer == expected
