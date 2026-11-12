"""The recorded silence, replayed, plus the shapes that would let it recur.

The decisive fixture is the one that matters: declare a wait on a real detached
process, let the process exit, and then **do nothing at all**. A happy-path test
that polls on the coordinator's behalf re-creates the recurrence it is supposed
to catch, because the coordinator that has gone silent is exactly the one that
cannot poll.
"""

import json
import os
import subprocess
import sys
import threading
import time

from pathlib import Path

import pytest

import continuation
import task_output

#: The toolbelt, for the fresh-process reader below.
PACK_TOOLS = Path(__file__).resolve().parent.parent
from continuation import Blocker, ContinuationRecord, State, Wait, WaitKind
from errors import IntegrityError, PreconditionError


def _record(**overrides):
    fields = dict(capability="CAP-EXAMPLE", updated_at=continuation.now())
    fields.update(overrides)
    return ContinuationRecord(**fields)


def _declare_wait_then_finish(tmp_path, job_id="regen", name="exit-status"):
    """Declare the wait FIRST, then let a real process create the sentinel.

    The order is the fixture. A wait declared against a path that already exists
    has a completion condition that was satisfied before the job started, which
    is now refused at construction — and every fixture here originally built the
    wait after reaping the process, so they were all testing a shape the module
    should never see. Found by a cross-vendor auditor pointing a wait at
    `/dev/null`.
    """
    sentinel = tmp_path / name
    wait = Wait.declare(job_id=job_id, kind=WaitKind.EXIT_FILE, path=str(sentinel),
                        expects="the regenerated records, in the output root", not_beyond_seconds=1800)
    process = subprocess.Popen([
        sys.executable, "-c",
        f"import pathlib; pathlib.Path({str(sentinel)!r}).write_text('0')",
    ])
    process.wait()
    for _ in range(200):
        if sentinel.exists():
            break
        time.sleep(0.01)
    return wait, sentinel


# --- the decisive fixture ---------------------------------------------------------


def test_a_finished_job_advances_the_state_with_nobody_acting(tmp_path):
    """The recurrence, replayed. Declared correctly — job, process, expected
    result — and then the job exits and nothing happens on the coordinator's
    side. The state is derived, so it has already moved by the time anybody
    looks, which is the whole difference from a sentence."""
    wait, _sentinel = _declare_wait_then_finish(tmp_path)
    record = _record(waits=(wait,))

    report = continuation.derive(record, relative_to=tmp_path)

    assert report.state == State.COMPLETED_NOT_CONSUMED
    assert report.unconsumed == ("regen",)
    assert report.wake_required
    assert continuation.COORDINATOR_WAKE_REQUIRED in report.render()


def test_a_running_job_is_not_reported_as_finished(tmp_path):
    """The other half. A detector that called everything finished would pass
    the test above and be useless."""
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        record = _record(waits=(
            Wait(job_id="slow", kind=WaitKind.PROCESS, pid=process.pid,
                 expects="a long analysis", not_beyond_seconds=1800),
        ))
        report = continuation.derive(record, relative_to=tmp_path)
        assert report.state == State.WAITING_ON_IDENTIFIED_JOB
        assert not report.wake_required
    finally:
        process.kill()
        process.wait()


def test_a_process_wait_reports_that_a_reused_number_would_look_the_same(tmp_path):
    """Liveness by process number cannot distinguish a reused one, and the
    report says so rather than implying a certainty it does not have."""
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        record = _record(waits=(Wait(job_id="j", kind=WaitKind.PROCESS, pid=process.pid,
                                     expects="anything", not_beyond_seconds=1800),))
        assert "reused number" in continuation.derive(record, relative_to=tmp_path).render()
    finally:
        process.kill()
        process.wait()


# --- the state is not stored, so it cannot be stale ---------------------------------


def test_the_record_stores_no_state_field_at_all():
    """Structural, and it is the whole design. A stored state is a value that
    can be right when it is written and wrong a second later, which is what
    two hours and twenty-one minutes of silence was."""
    stored = set(ContinuationRecord.__dataclass_fields__)
    assert "state" not in stored
    assert not any("state" in name for name in stored), sorted(stored)
    written = json.loads(json.dumps(_record().as_dict()))
    assert "state" not in written


def test_a_saved_record_round_trips_and_derives_the_same_answer(tmp_path):
    record = _record(
        actionable=("write the gate record",),
        waits=(Wait(job_id="j1", kind=WaitKind.PATH_EXISTS, path="never-appears",
                    expects="a report", not_beyond_seconds=1800),),
    )
    path = continuation.save(record, tmp_path / "CONTINUATION.json")
    reloaded = continuation.load(path)
    assert reloaded.as_dict() == record.as_dict()
    assert (continuation.derive(reloaded, relative_to=tmp_path).state
            == continuation.derive(record, relative_to=tmp_path).state)


# --- the defect state -----------------------------------------------------------------


def test_authorised_work_with_nothing_in_the_way_is_a_defect_and_not_a_rest():
    report = continuation.derive(_record(actionable=("repair the gate", "close the capability")))
    assert report.state == State.SILENT_IDLE
    assert report.is_defect, "SILENT_IDLE must be representable as a defect, never a resting place"
    assert report.wake_required
    assert "DEFECT" in report.render()


def test_nothing_outstanding_is_ready_rather_than_idle():
    """The distinction the defect state depends on. If an empty record were
    also SILENT_IDLE the state would mean nothing."""
    report = continuation.derive(_record())
    assert report.state == State.ACTIONABLE_WORK_READY
    assert not report.is_defect and not report.wake_required


# --- a wait nobody can observe ------------------------------------------------------


def test_a_wait_with_no_observable_condition_is_refused_at_declaration():
    """Refused where it is written, because a wait that cannot be checked is
    the exact shape that decayed."""
    for kind, missing in ((WaitKind.PROCESS, {}), (WaitKind.EXIT_FILE, {}),
                          (WaitKind.OUTPUT_ROOT, {"path": "/tmp/x"})):
        with pytest.raises(PreconditionError) as caught:
            Wait(job_id="j", kind=kind, expects="a result", **missing, not_beyond_seconds=1800)
        assert "sentence cannot have a transition" in caught.value.render()


def test_a_wait_that_does_not_say_what_it_expects_is_refused():
    with pytest.raises(PreconditionError):
        Wait(job_id="j", kind=WaitKind.PATH_EXISTS, path="p", expects="  ", not_beyond_seconds=1800)


def test_an_output_root_that_cannot_be_classified_needs_recovery_not_patience(tmp_path):
    """The MUST-GO-RED half: an observation that can no longer be made is
    reported as unobservable rather than as still-waiting. Waiting out a
    condition nobody can evaluate is the recurrence with extra steps."""
    contract = task_output.OutputContract(
        task_id="batch", output_root=tmp_path / "out", max_bytes_per_write=64)
    task_output.claim_root(contract)
    task_output.materialise(contract, 0, "a chunk")
    (contract.output_root / "who-wrote-this.txt").write_text("x")  # -> UNKNOWN

    record = _record(waits=(
        Wait(job_id="batch", kind=WaitKind.OUTPUT_ROOT, path=str(contract.output_root),
             task_id="batch", max_bytes_per_write=64, expects="the records", not_beyond_seconds=1800),
    ))
    report = continuation.derive(record, relative_to=tmp_path)
    assert report.state == State.RECOVERY_REQUIRED
    assert report.unobservable == ("batch",)
    assert report.wake_required


def test_an_unreadable_exit_file_is_unobservable_rather_than_finished(tmp_path):
    """Declared against a path that does not exist, and what appears there is
    not a status anyone can read."""
    directory = tmp_path / "status-is-a-directory"
    record = _record(waits=(
        Wait(job_id="j", kind=WaitKind.EXIT_FILE, path=str(directory), expects="a status", not_beyond_seconds=1800),
    ))
    directory.mkdir()
    assert continuation.derive(record, relative_to=tmp_path).state == State.RECOVERY_REQUIRED


def test_a_wait_whose_condition_is_already_satisfied_is_refused_at_declaration(tmp_path):
    """A completion condition that holds before the job starts can never mean
    the job finished. An auditor declared a wait on `/dev/null` and derived a
    completed result for a worker that never existed."""
    existing = tmp_path / "already-here"
    existing.write_text("0")
    for kind in (WaitKind.EXIT_FILE, WaitKind.PATH_EXISTS):
        with pytest.raises(PreconditionError) as caught:
            Wait.declare(job_id="j", kind=kind, path=str(existing), expects="a result", not_beyond_seconds=1800)
        assert "already satisfied" in caught.value.render()

    with pytest.raises(PreconditionError):
        Wait.declare(job_id="j", kind=WaitKind.EXIT_FILE, path="/dev/null", expects="a result", not_beyond_seconds=1800)

    # And reconstruction is a different act: a record saved before the job
    # finished must reload after it finished. A check in the constructor made
    # that record unloadable, which is worse than the defect it closed.
    assert Wait(job_id="j", kind=WaitKind.EXIT_FILE, path=str(existing),
                expects="a result", not_beyond_seconds=1800).path == str(existing)


# --- blocked, which is neither progress nor a defect ------------------------------------


def test_a_human_block_names_the_row_it_sits_on():
    with pytest.raises(PreconditionError):
        Blocker(kind="human", detail="the freeze decision")
    report = continuation.derive(_record(
        actionable=("cut the release",),
        blockers=(Blocker(kind="human", detail="the freeze decision", hitl_row=2),),
    ))
    assert report.state == State.BLOCKED_ON_HUMAN
    assert "row 2" in report.render()
    assert not report.is_defect, "waiting on a person is not a defect"


def test_a_capacity_block_is_distinct_from_waiting_on_a_job():
    """What resolves one is a clock; what resolves the other is a result. The
    two produced the same observable and needed different answers."""
    report = continuation.derive(_record(
        actionable=("dispatch the next wave",),
        blockers=(Blocker(kind="capacity", detail="the rolling window is exhausted",
                          pool_id="shared-with-the-parent-session"),),
    ))
    assert report.state == State.BLOCKED_ON_CAPACITY
    assert "pool shared-with-the-parent-session" in report.render()


def test_a_human_wait_is_reported_as_a_human_block_not_as_an_unobservable_job():
    report = continuation.derive(_record(waits=(
        Wait(job_id="freeze", kind=WaitKind.HUMAN, expects="the founder's authorisation"),
    )))
    assert report.state == State.BLOCKED_ON_HUMAN
    assert report.unobservable == (), "a person is not a broken observable"


# --- ordering, and it is not arbitrary ---------------------------------------------------


def test_an_unconsumed_completion_is_not_buried_under_another_running_job(tmp_path):
    """The edge four of five recurrences were. Reporting only "still waiting on
    something" is how it stayed invisible."""
    done, _sentinel = _declare_wait_then_finish(tmp_path, job_id="done")
    running = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        record = _record(waits=(
            done,
            Wait(job_id="still-going", kind=WaitKind.PROCESS, pid=running.pid, expects="another", not_beyond_seconds=1800),
        ))
        report = continuation.derive(record, relative_to=tmp_path)
        assert report.state == State.COMPLETED_NOT_CONSUMED
        assert report.unconsumed == ("done",)
    finally:
        running.kill()
        running.wait()


def test_something_that_cannot_be_established_outranks_everything_else(tmp_path):
    """Acting on an unestablished state is the error class the pack exists to
    refuse, so it is reported before any answer that could be acted on."""
    done, _sentinel = _declare_wait_then_finish(tmp_path, job_id="done")
    lost = Wait(job_id="lost", kind=WaitKind.EXIT_FILE,
                path=str(tmp_path / "never-a-file"), expects="another", not_beyond_seconds=1800)
    (tmp_path / "never-a-file").mkdir()
    record = _record(waits=(done, lost))
    assert continuation.derive(record, relative_to=tmp_path).state == State.RECOVERY_REQUIRED


def test_a_consumed_completion_is_superseded_rather_than_reported_again(tmp_path):
    """A stale wait left declared after its result was taken up is how a quorum
    of waiters reported RUNNING indefinitely and fired four notifications after
    the job had exited."""
    done, _sentinel = _declare_wait_then_finish(tmp_path, job_id="done")
    # Marked consumed afterwards, the way a coordinator that took the result up
    # would — by replacing the record's own field, not by re-declaring the wait
    # against a path that now exists.
    # Reconstructed, not re-declared: the sentinel exists by now, and that is
    # exactly the state a saved record is reloaded into.
    consumed = Wait(**{**done.as_dict(), "consumed": True})
    record = _record(waits=(consumed,))
    report = continuation.derive(record, relative_to=tmp_path)
    assert report.superseded == ("done",)
    assert report.state == State.ACTIONABLE_WORK_READY
    assert "retire it" in report.render()


def test_a_record_that_is_terminal_and_also_has_work_cannot_be_both():
    report = continuation.derive(_record(terminal=True, actionable=("one more thing",)))
    assert report.state == State.RECOVERY_REQUIRED


def test_terminal_with_nothing_outstanding_is_terminal():
    assert continuation.derive(_record(terminal=True)).state == State.TERMINAL


# --- refusals a reader can act on -----------------------------------------------------


def test_a_malformed_record_is_refused_with_its_path(tmp_path):
    broken = tmp_path / "CONTINUATION.json"
    broken.write_text("{ not json")
    with pytest.raises(PreconditionError) as caught:
        continuation.load(broken)
    assert str(broken) in caught.value.render()

    broken.write_text(json.dumps({"capability": "C", "waits": [{"job_id": "j"}]}))
    with pytest.raises(PreconditionError):
        continuation.load(broken)


def test_an_unknown_wait_kind_names_the_kinds_that_exist():
    with pytest.raises(IntegrityError) as caught:
        Wait(job_id="j", kind="vibes", expects="something", not_beyond_seconds=1800)
    assert "process" in caught.value.render() and "human" in caught.value.render()


# --- the command line -------------------------------------------------------------------


def test_the_cli_exit_status_separates_owed_from_blocked_from_unestablished(tmp_path, capsys):
    path = tmp_path / "CONTINUATION.json"

    continuation.save(_record(), path)
    assert continuation._cli([str(path)]) == 0

    continuation.save(_record(actionable=("do the thing",)), path)
    assert continuation._cli([str(path)]) == 1
    assert State.SILENT_IDLE in capsys.readouterr().out

    unobservable = Wait(job_id="j", kind=WaitKind.EXIT_FILE,
                        path=str(tmp_path / "becomes-a-directory"), expects="a status", not_beyond_seconds=1800)
    (tmp_path / "becomes-a-directory").mkdir()
    continuation.save(_record(waits=(unobservable,)), path)
    assert continuation._cli([str(path)]) == 2, (
        "a record LOADED from disk describes a wait declared earlier; reloading it must not "
        "re-apply the declaration-time check to a world that has since moved"
    )

    continuation.save(_record(blockers=(
        Blocker(kind="human", detail="the freeze decision", hitl_row=2),
    )), path)
    assert continuation._cli([str(path)]) == 3


# --- a completion condition that was already satisfied -------------------------------


def test_an_exit_file_wait_cannot_complete_on_a_character_device():
    """The finding, from a blind cross-vendor reader: a wait pointed at
    `/dev/null` derived a finished result for a worker that never existed.

    `Wait.declare` already refused this, and that check is right where it is —
    but it is reachable only by the caller who declares, and the auditor built
    the record directly. So the OBSERVATION asks again. A sentinel a job writes
    on exit is a regular file; a character device is furniture.
    """
    record = ContinuationRecord(
        capability="cap", updated_at=continuation.now(),
        waits=(Wait(job_id="imaginary-worker", kind=WaitKind.EXIT_FILE,
                                 path="/dev/null", expects="the worker result",
                                 not_beyond_seconds=3600, declared_at=continuation.now()),),
    )
    report = continuation.derive(record, now=continuation.now())
    assert report.state == State.RECOVERY_REQUIRED
    assert "not a regular file" in " ".join(o.how for o in report.observations)


def test_an_exit_file_older_than_its_own_wait_is_not_that_job_s_result(tmp_path):
    """The general form of the same hole: any pre-existing readable path. A file
    last written BEFORE the coordinator began waiting for it did not come from
    the job being waited on, whatever it contains — so the wait is unresolved,
    not complete, and the job may still be running."""
    stale = tmp_path / "exit.status"
    stale.write_text("0")
    os.utime(stale, (1, 1))

    record = ContinuationRecord(
        capability="cap", updated_at=continuation.now(),
        waits=(Wait(job_id="j", kind=WaitKind.EXIT_FILE,
                                 path=str(stale), expects="the worker result",
                                 not_beyond_seconds=3600, declared_at=continuation.now()),),
    )
    report = continuation.derive(record, now=continuation.now())
    assert report.state == State.RECOVERY_REQUIRED
    assert "before this wait was declared" in " ".join(o.how for o in report.observations)


def test_a_sentinel_the_job_actually_wrote_still_completes_the_wait(tmp_path):
    """The bound on the two checks above: the honest path is unchanged, which is
    what stops a fail-closed repair from becoming a refusal to ever finish."""
    sentinel = tmp_path / "exit.status"
    wait = Wait(job_id="j", kind=WaitKind.EXIT_FILE,
                             path=str(sentinel), expects="the worker result",
                             not_beyond_seconds=3600, declared_at=continuation.now())
    sentinel.write_text("0")

    record = ContinuationRecord(capability="cap", updated_at=continuation.now(), waits=(wait,))
    report = continuation.derive(record, now=continuation.now())
    assert report.state == State.COMPLETED_NOT_CONSUMED


# --- what the blockers say TOGETHER ---------------------------------------------------


def test_two_blockers_covering_half_the_work_each_stop_the_run():
    """The finding, from a blind cross-vendor reader. Each blocker was asked
    separately *do you leave the coordinator with nothing to do?*, each named one
    of two items, each answered no — so both were filed as scoped, the unblocked
    remainder came out empty, and the report said **nothing is in the way and
    nothing is outstanding** above a list of two outstanding items and two
    blockers.

    Coverage is a property of the union. It is the same shape as the `any`/`all`
    defect one round earlier: the predicate was right and the quantifier was
    over the wrong set."""
    record = ContinuationRecord(
        capability="cap", updated_at=continuation.now(), actionable=("a", "b"),
        blockers=(Blocker(kind="human", detail="a person decides a", hitl_row=2, blocks=("a",)),
                  Blocker(kind="capacity", detail="no pool for b", pool_id="p", blocks=("b",))),
    )
    report = continuation.derive(record)
    assert report.state == State.BLOCKED_ON_HUMAN
    assert "nothing is in the way" not in report.why


def test_a_blocker_that_leaves_work_uncovered_still_does_not_stop_the_run():
    """The bound, and the defect the union repair could have reintroduced: the
    failure was a scoped blocker silencing what it did not name."""
    record = ContinuationRecord(
        capability="cap", updated_at=continuation.now(), actionable=("a", "b", "c"),
        blockers=(Blocker(kind="human", detail="a person decides a", hitl_row=2, blocks=("a",)),),
    )
    report = continuation.derive(record)
    assert report.state != State.BLOCKED_ON_HUMAN
    assert "2" in report.why, "the two unblocked items are what silence is measured against"


def test_a_process_id_that_is_not_one_is_a_named_state_not_a_traceback():
    """A saved record is untrusted input. `pid: "not-a-pid"` reloaded happily and
    raised a bare ValueError out of `derive`, where the contract is a state."""
    record = ContinuationRecord(
        capability="cap", updated_at=continuation.now(),
        waits=(Wait(job_id="j", kind=WaitKind.PROCESS, expects="a worker",
                    not_beyond_seconds=60, pid="not-a-pid",
                    declared_at=continuation.now()),),
    )
    report = continuation.derive(record)
    assert report.state == State.RECOVERY_REQUIRED
    assert "not one" in " ".join(o.how for o in report.observations)


def test_a_path_wait_says_that_it_cannot_name_a_producer(tmp_path):
    """An auditor pointed out that an unrelated writer satisfies a path wait, and
    was right: no property of a bare path distinguishes who wrote it. This test
    pins the two things that ARE true, so the weaker claim cannot quietly become
    the stronger one — the path wait completes on any writer, and the kind that
    establishes a producer is the owned output root."""
    completion = tmp_path / "completion"
    wait = Wait.declare(job_id="worker-a", kind=WaitKind.PATH_EXISTS, path=str(completion),
                        expects="worker-a's report", not_beyond_seconds=60)
    completion.write_text("written by somebody else")
    record = ContinuationRecord(capability="cap", updated_at=continuation.now(), waits=(wait,))
    assert continuation.derive(record, relative_to=tmp_path).state == State.COMPLETED_NOT_CONSUMED

    # The kind that does establish it.
    root = tmp_path / "owned"
    contract = task_output.OutputContract("worker-a", root, max_bytes_per_write=64)
    task_output.claim_root(contract)
    task_output.materialise(contract, 0, "done")
    task_output.complete(contract, 1)
    intruder = ContinuationRecord(
        capability="cap", updated_at=continuation.now(),
        waits=(Wait(job_id="worker-b", kind=WaitKind.OUTPUT_ROOT, path=str(root),
                    task_id="worker-b", max_bytes_per_write=64, expects="worker-b's report",
                    not_beyond_seconds=60, declared_at=continuation.now()),),
    )
    assert continuation.derive(intruder, relative_to=tmp_path).state == State.RECOVERY_REQUIRED


@pytest.mark.parametrize("pid", [1.5, float("inf"), float("nan"), True, "1.5", "x"])
def test_a_process_id_must_be_a_whole_number_not_merely_convertible(pid):
    """`int()` was the whole check, and it converts rather than validates. `1.5`
    became process 1 — init, always alive, so the wait reported a running job
    forever — and infinity raised a bare OverflowError. Both found by a blind
    reader ON the repair for the string case."""
    record = ContinuationRecord(
        capability="cap", updated_at=continuation.now(),
        waits=(Wait(job_id="j", kind=WaitKind.PROCESS, expects="a worker",
                    not_beyond_seconds=60, pid=pid, declared_at=continuation.now()),),
    )
    assert continuation.derive(record).state == State.RECOVERY_REQUIRED


def test_a_real_process_id_still_observes_the_process():
    record = ContinuationRecord(
        capability="cap", updated_at=continuation.now(),
        waits=(Wait(job_id="j", kind=WaitKind.PROCESS, expects="a worker",
                    not_beyond_seconds=60, pid=os.getpid(), declared_at=continuation.now()),),
    )
    assert continuation.derive(record).state == State.WAITING_ON_IDENTIFIED_JOB


def test_every_field_of_a_record_survives_being_written_and_read_back(tmp_path):
    """`as_dict` and `load` each enumerate their fields, so a field added to the
    dataclass and to neither is silently dropped at exactly the boundary this
    record exists to survive. Both fields added for the projection were dropped
    on their first save, and this test survived a mutant that deleted one of
    them from `as_dict` until it was written.

    Asserted over the field list rather than over a hand-written set, so the
    next field added is covered by this test on the day it is added."""
    import dataclasses

    record = ContinuationRecord(
        capability="C1", updated_at=continuation.now(),
        actionable=("do the thing",),
        waits=(Wait(job_id="j", kind=WaitKind.HUMAN, expects="a decision",
                    obligation="ob", subject_revision="a" * 40, subject_digest="b" * 64,
                    executor="somebody", declared_at=continuation.now()),),
        blockers=(Blocker(kind="human", detail="d", hitl_row=4, blocks=("do the thing",)),),
        terminal=False, record_path=str(tmp_path / "C.json"),
        budgets={"cycles": {"used": 6, "ceiling": 8}},
        evidence={"suite": "1163 passing"},
    )
    path = tmp_path / "C.json"
    continuation.save(record, path)
    back = continuation.load(path)

    for f in dataclasses.fields(ContinuationRecord):
        assert getattr(back, f.name) == getattr(record, f.name), f"{f.name} did not survive"
    for f in dataclasses.fields(Wait):
        assert getattr(back.waits[0], f.name) == getattr(record.waits[0], f.name), \
            f"Wait.{f.name} did not survive"


@pytest.mark.parametrize("body", [
    {"capability": "cap", "updated_at": "2026-01-01T00:00:00Z", "actionable": [[]]},
    {"capability": "cap", "updated_at": "2026-01-01T00:00:00Z", "actionable": [None]},
    {"capability": "cap", "updated_at": "2026-01-01T00:00:00Z", "actionable": "not a list"},
    {"capability": "cap", "updated_at": "2026-01-01T00:00:00Z",
     "blockers": [{"kind": "human", "detail": "d", "blocks": [{}]}]},
])
def test_a_saved_record_that_names_work_that_is_not_a_name_is_refused(tmp_path, body):
    """A saved record is untrusted input, and `derive` puts these in a set:
    `"actionable": [[]]` loaded fine and raised `TypeError: unhashable type` out
    of the derivation — an exception where the contract is a state."""
    path = tmp_path / "C.json"
    path.write_text(json.dumps(body))
    with pytest.raises(PreconditionError):
        continuation.load(path)


@pytest.mark.parametrize("bound", ["not-an-int", None, 1.5, True, [], "  "])
def test_a_write_bound_that_is_not_a_number_of_bytes_is_a_state_not_a_traceback(tmp_path, bound):
    """The same defect as the process id, one field over — and the pid repair did
    not generalise, because it was written as a repair for the pid rather than
    for the class. Every integer a saved record carries is untrusted input."""
    body = {"capability": "cap", "updated_at": continuation.now(),
            "waits": [{"job_id": "w", "kind": "output_root", "expects": "output",
                       "not_beyond_seconds": 60, "declared_at": continuation.now(),
                       "path": str(tmp_path / "root"), "task_id": "w",
                       "max_bytes_per_write": bound}]}
    path = tmp_path / "C.json"
    path.write_text(json.dumps(body))
    try:
        record = continuation.load(path)
    except PreconditionError:
        return  # refused at the boundary, which is also a named refusal
    assert continuation.derive(record).state == State.RECOVERY_REQUIRED


def test_a_deadline_is_validated_whatever_kind_of_wait_carries_it(tmp_path):
    """The constructor validates the bound only for OBSERVABLE kinds, so a HUMAN
    wait carrying `"not-a-number"` loaded, skipped that check, and raised a bare
    ValueError out of `derive`. A deadline nobody can read has passed."""
    body = {"capability": "cap", "updated_at": continuation.now(),
            "waits": [{"job_id": "human", "kind": "human", "expects": "a decision",
                       "not_beyond_seconds": "not-a-number",
                       "declared_at": "2020-01-01T00:00:00+00:00"}]}
    path = tmp_path / "C.json"
    path.write_text(json.dumps(body))
    assert continuation.derive(continuation.load(path)).state == State.RECOVERY_REQUIRED


@pytest.mark.parametrize("bound", [0, -5, "0"])
def test_a_write_bound_of_zero_or_less_is_a_state_not_a_refusal_from_another_layer(tmp_path, bound):
    """Zero and negative are integers, so the type check passed them into
    `OutputContract`, which refused with a PreconditionError that escaped
    `derive`. A refusal from the wrong layer is still an exception where the
    contract is a state."""
    body = {"capability": "cap", "updated_at": continuation.now(),
            "waits": [{"job_id": "w", "kind": "output_root", "expects": "output",
                       "not_beyond_seconds": 60, "declared_at": continuation.now(),
                       "path": str(tmp_path / "root"), "task_id": "w",
                       "max_bytes_per_write": bound}]}
    path = tmp_path / "C.json"
    path.write_text(json.dumps(body))
    try:
        record = continuation.load(path)
    except PreconditionError:
        return
    assert continuation.derive(record).state == State.RECOVERY_REQUIRED


@pytest.mark.parametrize("body", [
    {"waits": [{"job_id": "w", "kind": "path_exists", "expects": "e", "path": 1,
                "not_beyond_seconds": 60, "declared_at": "2026-01-01T00:00:00+00:00"}]},
    {"budgets": "x"},
    {"evidence": "x"},
    {"blockers": [{"kind": "human", "detail": 1}]},
    {"blockers": [{"kind": 7, "detail": "d"}]},
    {"waits": [{"job_id": "w", "kind": "process", "expects": 5, "pid": 1,
                "not_beyond_seconds": 60, "declared_at": "2026-01-01T00:00:00+00:00"}]},
])
def test_a_saved_field_of_the_wrong_type_is_a_named_refusal_at_the_boundary(tmp_path, body):
    """A saved record is untrusted input in every field, not only the numeric
    ones. An independent reader put an integer in three: `path` reached `Path()`
    and raised TypeError, a blocker's `detail` reached `.strip()` and raised
    AttributeError, `budgets` reached `dict()` and raised a bare ValueError
    about a dictionary update sequence."""
    document = {"capability": "cap", "updated_at": continuation.now(), **body}
    path = tmp_path / "C.json"
    path.write_text(json.dumps(document))
    with pytest.raises(PreconditionError):
        continuation.load(path)


# --- a wait says what configuration it dispatched to --------------------------


def _identity():
    return {
        "surface": "codex-cli", "family": "codex-cli", "client": "codex-exec",
        "model_observed": "a-model", "effort": "xhigh", "isolation": "read-only",
        "network": "none", "authentication_class": "subscription",
        "identity_method": "execution_surface_turn_record", "build": "1.2.3",
    }


def test_a_wait_carries_the_configuration_it_dispatched_to_across_a_restart(tmp_path):
    """The invariant this closes: **remove every vendor artifact and the project
    must still reconstruct and continue.**

    Without it the only thing saying what a still-running dispatch is running on
    is the provider's own rollout file, so an interrupted dispatch's observation
    could only be recorded with an UNKNOWN identity — which makes it prior
    evidence and loses it. Found by attacking model identity against
    continuation rather than either on its own.
    """
    record_path = tmp_path / "CONTINUATION.json"
    wait = continuation.Wait(
        job_id="audit-1", kind=continuation.WaitKind.PATH_EXISTS, expects="a report",
        path=str(tmp_path / "report.md"), not_beyond_seconds=600,
        declared_at=continuation.now(), configuration=_identity())
    continuation.save(continuation.ContinuationRecord(
        capability="C1", updated_at=continuation.now(), waits=(wait,)), record_path)

    # A SEPARATE PROCESS, reading the file and nothing else.
    import json as _json
    import subprocess
    import sys

    read = subprocess.run(
        [sys.executable, "-c",
         "import sys, json; sys.path.insert(0, sys.argv[1]); import continuation;"
         "r = continuation.load(sys.argv[2]);"
         "print(json.dumps(r.waits[0].configuration))",
         str(PACK_TOOLS), str(record_path)],
        capture_output=True, text=True, check=True, timeout=120)
    assert _json.loads(read.stdout) == _identity(), (
        "the configuration did not survive to a fresh process reading the record alone"
    )


def test_a_wait_that_declares_no_configuration_reads_as_nothing_rather_than_something():
    wait = continuation.Wait(job_id="j", kind=continuation.WaitKind.HUMAN, expects="a decision")
    assert wait.configuration == {}


def test_a_wait_configuration_naming_a_field_nothing_reads_is_refused():
    with pytest.raises(Exception) as caught:
        continuation.Wait(job_id="j", kind=continuation.WaitKind.HUMAN, expects="x",
                          configuration={"vibes": "good"})
    assert "nothing reads" in str(caught.value)


def test_a_wait_configuration_must_be_the_mapping_and_not_the_packed_string():
    """The packed form is what the ambiguity repairs were about; a wait may not
    reintroduce it."""
    with pytest.raises(Exception) as caught:
        continuation.Wait(job_id="j", kind=continuation.WaitKind.HUMAN, expects="x",
                          configuration="model_observed=a-model")
    assert "not a packed string" in str(caught.value)


def test_the_two_identity_field_lists_cannot_drift_apart():
    """`continuation` states the field list rather than importing it, so that a
    durable record stays readable by a process that does not care about routing.
    Stating it twice is a drift hazard, and this is the guard that makes the
    drift loud instead of silent."""
    import qualification

    assert tuple(continuation._IDENTITY_FIELDS) == tuple(qualification.IDENTITY_FIELDS)


# --- bounded acquisition of an untrusted record (opt-in max_bytes) ---------------------
#
# `load` owns the record's semantics, so the byte bound is an argument TO it
# rather than a second parser beside it. `None` is the legacy call and reads
# the whole file exactly as before; a bound is validated before anything opens,
# enforced on the READ itself (not a prior `stat`, which a growing file defeats)
# and applies to REGULAR FILES ONLY, because `open(2)` on a FIFO blocks in the
# open and a bound on the read alone would still wedge the reader at the door.


def _watched(fn, *, timeout=3.0):
    """Run `fn()` off-thread and fail — not hang — if it blocks."""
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
        raise AssertionError(f"load blocked and did not return within {timeout}s")
    if "error" in box:
        raise box["error"]
    return box["value"]


def test_load_takes_an_opt_in_byte_bound_enforced_on_the_read(tmp_path):
    record = _record(actionable=("write the gate record",))
    path = continuation.save(record, tmp_path / "CONTINUATION.json")
    # The legacy call is unchanged: the whole file, no bound, same answer.
    assert continuation.load(path).as_dict() == record.as_dict()
    # A bound that holds the file is invisible to the caller — including one
    # exactly at the file's size, which is the boundary of the extra byte.
    assert continuation.load(path, max_bytes=path.stat().st_size).as_dict() \
        == record.as_dict()
    with pytest.raises(PreconditionError) as caught:
        continuation.load(path, max_bytes=8)
    assert "larger" in caught.value.render()
    assert "continuation record" in caught.value.render()


@pytest.mark.parametrize("bad", [True, False, 0, -1, 1.5, "100", float("nan")])
def test_a_bad_byte_bound_is_a_named_refusal_before_anything_opens(tmp_path, bad):
    """`True` is an `int` in Python and a boolean is not a number of bytes; a
    float or a numeric string is a bound nobody can guarantee. Refused by name,
    before the file is so much as opened."""
    path = tmp_path / "CONTINUATION.json"
    continuation.save(_record(), path)
    with pytest.raises(PreconditionError) as caught:
        continuation.load(path, max_bytes=bad)
    assert "max_bytes" in caught.value.render()
    assert "positive whole number" in caught.value.render()


def test_a_fifo_record_is_refused_without_blocking(tmp_path):
    fifo = tmp_path / "CONTINUATION.json"
    try:
        os.mkfifo(fifo)
    except (OSError, AttributeError, NotImplementedError) as exc:
        pytest.skip(f"a FIFO cannot be created here ({exc})")

    with pytest.raises(PreconditionError) as caught:
        _watched(lambda: continuation.load(fifo, max_bytes=1024))
    assert "not a regular file" in caught.value.render()


# --- per-entry quarantine of waits (D36) ------------------------------------------------
#
# `load_with_quarantine` admits a record whose only defect is one or more
# malformed `waits` list entries, and returns one finding per entry it set
# aside. Everything `load` accepts it accepts identically, with no finding;
# everything else `load` refuses it refuses with the same exception. A record
# read with findings is never saved, because saving it would drop them. The new
# names are reached inside each test, so their absence fails that test only.

QUARANTINE_GOOD = {"job_id": "human", "kind": "human", "expects": "a decision",
                   "declared_at": "2026-05-01T00:00:00+00:00"}
QUARANTINE_BAD_KIND = {"job_id": "x", "kind": "bogus-kind", "expects": "e"}
QUARANTINE_NO_EXPECTS = {"job_id": "y", "kind": "human"}
QUARANTINE_NOW = "2026-05-02T00:00:00+00:00"
_NO_WAITS = object()


def _new_name(module, name):
    """A name this release adds, reached inside the test that needs it."""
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


def _w(waits=_NO_WAITS, **fields):
    document = {"capability": "C"}
    if waits is not _NO_WAITS:
        document["waits"] = waits
    document.update(fields)
    return document


#: The records `load` accepts, falsy `waits` of every kind included.
LOAD_ACCEPTS = {
    "W0": _w(), "W1": _w({}), "W2": _w(None), "W3": _w(""), "W4": _w(0), "W5": _w([]),
    "W6": _w(False), "W7": _w(0.0), "W12": _w([QUARANTINE_GOOD]),
    "W18": _w(blockers={}), "W19": _w(blockers=""),
}

#: The records `load` refuses for a reason the wait partition does not cover.
#: A truthy non-list `waits`, and a malformed wait in a record that has a
#: whole-record defect as well, stay whole-record refusals.
LOAD_REFUSES = {
    "W8": _w("ab"), "W9": _w({"a": 1}), "W10": _w(5), "W11": _w(True),
    "W17": _w(QUARANTINE_GOOD),
    "W20": _w([QUARANTINE_BAD_KIND, QUARANTINE_GOOD], blockers=[{"kind": 5}]),
    "W21": _w([QUARANTINE_BAD_KIND], actionable=[[]]),
    "W22": {"waits": [QUARANTINE_BAD_KIND]},
    "W24": _w([QUARANTINE_NO_EXPECTS], budgets="x"),
    "missing capability": {"waits": []},
    "malformed blocker": _w(blockers=[{"kind": 5}]),
}

#: The records whose malformed entries are quarantined, with the exact findings
#: and the entries that remain.
QUARANTINED_WAITS = {
    "W13": ([QUARANTINE_GOOD, {}],
            ("wait entry 2: TypeError: the entry does not have the fields a wait has",), [0]),
    "W14": (["x"], ("wait entry 1: PreconditionError: a saved wait is an object",), []),
    "W15": ([dict(QUARANTINE_GOOD, bogus=1)],
            ("wait entry 1 (job_id human): TypeError: the entry does not have the fields a "
             "wait has",), []),
    "W16": ([dict(QUARANTINE_GOOD, job_id="no spaces allowed")],
            ("wait entry 1: IntegrityError: a job id must be a short stable name",), []),
    "W23": ([QUARANTINE_BAD_KIND, QUARANTINE_GOOD, QUARANTINE_NO_EXPECTS],
            ("wait entry 1 (job_id x): IntegrityError: no such wait kind",
             "wait entry 3 (job_id y): TypeError: the entry does not have the fields a wait has"),
            [1]),
    "bad before good": ([QUARANTINE_BAD_KIND, QUARANTINE_GOOD],
                        ("wait entry 1 (job_id x): IntegrityError: no such wait kind",), [1]),
}


def _write_json(path, document):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def _assert_same_record(found, expected):
    """Field by field, and type by type: a tuple that comes back a list is a
    different record even where `==` would forgive it."""
    import dataclasses

    for field in dataclasses.fields(ContinuationRecord):
        mine, theirs = getattr(found, field.name), getattr(expected, field.name)
        assert mine == theirs, field.name
        assert type(mine) is type(theirs), field.name
    assert [type(w) for w in found.waits] == [type(w) for w in expected.waits]
    assert [type(b.blocks) for b in found.blockers] == [type(b.blocks) for b in expected.blockers]


def _sha256(path):
    import hashlib

    return hashlib.sha256(path.read_bytes()).hexdigest()


def _filesystem_verbs():
    """Every way `os`, `os.path`, `pathlib`, `io`, `builtins` and `shutil` read,
    probe, create or change a path — checked against what each module exposes
    on this interpreter; a verb a platform lacks (the xattr calls on macOS, for
    one) is simply not there to guard."""
    import builtins
    import io
    import pathlib
    import shutil

    path_verbs = ("mkdir", "write_text", "write_bytes", "touch", "open", "read_text",
                  "read_bytes", "exists", "is_file", "is_dir", "is_symlink", "is_mount",
                  "is_junction", "is_block_device", "is_char_device", "is_fifo", "is_socket",
                  "stat", "lstat", "resolve", "absolute", "cwd", "readlink", "iterdir", "glob",
                  "rglob", "walk", "samefile", "unlink", "rmdir", "rename", "replace",
                  "symlink_to", "hardlink_to", "chmod", "lchmod", "owner", "group", "copy",
                  "copy_into", "move", "move_into")
    os_verbs = ("open", "mkdir", "makedirs", "stat", "lstat", "fstat", "statvfs", "fstatvfs",
                "access", "listdir", "scandir", "readlink", "walk", "fwalk", "rename",
                "renames", "replace", "remove", "removedirs", "rmdir", "unlink", "chmod",
                "lchmod", "chown", "lchown", "chflags", "lchflags", "utime", "link", "symlink",
                "truncate", "pathconf", "getxattr", "listxattr", "setxattr", "removexattr",
                "mkfifo", "mknod", "chdir", "getcwd", "getcwdb")
    os_path_verbs = ("exists", "lexists", "isfile", "isdir", "islink", "ismount",
                     "isjunction", "isdevdrive", "realpath", "getsize", "getmtime",
                     "getatime", "getctime", "samefile")
    shutil_verbs = ("copyfile", "copy", "copy2", "copystat", "copymode", "copytree", "move",
                    "rmtree", "disk_usage")
    return ([(pathlib.Path, verb, f"Path.{verb}") for verb in path_verbs]
            + [(os, verb, f"os.{verb}") for verb in os_verbs]
            + [(os.path, verb, f"os.path.{verb}") for verb in os_path_verbs]
            + [(shutil, verb, f"shutil.{verb}") for verb in shutil_verbs]
            + [(builtins, "open", "open"), (io, "open", "io.open"),
               (io, "open_code", "io.open_code"),
               (io, "FileIO", "io.FileIO")])


class _no_filesystem_calls:
    """Every read, metadata and write verb replaced by one that RECORDS the call
    and raises, for the duration of the block. Recorded as well as raised, so
    a caller that swallows the error is still caught by the record."""

    def __init__(self, monkeypatch):
        self.monkeypatch = monkeypatch
        self.touched = []

    def __enter__(self):
        self.context = self.monkeypatch.context()
        patched = self.context.__enter__()
        for owner, verb, label in _filesystem_verbs():
            if hasattr(owner, verb):
                patched.setattr(owner, verb, self._refusing(label))
        # A path's cached `info` reads the filesystem when asked (Python 3.14).
        if isinstance(getattr(__import__("pathlib").Path, "info", None), property):
            refuse = self._refusing("Path.info")
            patched.setattr(__import__("pathlib").Path, "info",
                            property(lambda path: refuse()))
        return self.touched

    def __exit__(self, *exc):
        return self.context.__exit__(*exc)

    def _refusing(self, label):
        def refuse(*args, **kwargs):
            self.touched.append(label)
            raise AssertionError(f"{label} was called before the refusal")
        return refuse


def test_quarantined_wait_round_trips_without_silent_loss(tmp_path, monkeypatch):
    """A record read with quarantined entries cannot be written back: the
    refusal comes before any filesystem call, so an existing target keeps its
    bytes and an absent one — even its directory — stays absent. Reading the
    original again gives the same findings, because nothing was lost."""
    import pathlib

    # THE INSTRUMENT FIRST: a saver that probes its target — a `readlink`, an
    # `lstat`, an `exists` — swallows whatever happens and then raises the
    # expected refusal is still caught, because the guard records each call.
    # This is the pre-refusal `readlink` mutant, demonstrated at the instrument.
    import io

    probed = tmp_path / "probed.json"

    def probing_saver():
        for probe in (lambda: os.readlink(probed), lambda: pathlib.Path(probed).readlink(),
                      lambda: probed.lstat(), lambda: os.path.exists(probed),
                      lambda: probed.is_symlink(), lambda: io.open(probed, "rb"),
                      lambda: os.statvfs(probed),
                      lambda: io.FileIO(probed)):
            try:
                probe()
            except BaseException:
                pass
        raise PreconditionError("refused")

    with _no_filesystem_calls(monkeypatch) as probes:
        with pytest.raises(PreconditionError):
            probing_saver()
    assert probes == ["os.readlink", "Path.readlink", "Path.lstat", "os.path.exists",
                      "Path.is_symlink", "io.open", "os.statvfs", "io.FileIO"]

    from errors import GateRefusal

    # 2.6.0 first: `load` refuses every one of these records, and accepts each
    # once its malformed entries are removed.
    for name, (waits, findings, kept) in QUARANTINED_WAITS.items():
        source = _write_json(tmp_path / name / "CONTINUATION.json", _w(waits))
        with pytest.raises(GateRefusal):
            continuation.load(source)
        continuation.load(_write_json(tmp_path / name / "REDUCED.json",
                                      _w([waits[index] for index in kept])))

    load_with_quarantine = _new_name(continuation, "load_with_quarantine")
    save_with_quarantine = _new_name(continuation, "save_with_quarantine")
    # The frozen signatures and exports (SB §3).
    assert _signature_of(load_with_quarantine) == (
        [("path", "POSITIONAL_OR_KEYWORD", "MISSING", "str | Path"),
         ("max_bytes", "KEYWORD_ONLY", "None", "int | None")],
        "'tuple[ContinuationRecord, tuple[str, ...]]'")
    assert _signature_of(save_with_quarantine) == (
        [("record", "POSITIONAL_OR_KEYWORD", "MISSING", "ContinuationRecord"),
         ("quarantined", "POSITIONAL_OR_KEYWORD", "MISSING", "'tuple[str, ...]'"),
         ("path", "POSITIONAL_OR_KEYWORD", "MISSING", "str | Path")], "Path")
    for exported in ("load_with_quarantine", "save_with_quarantine", "derive_with_quarantine"):
        assert exported in continuation.__all__, exported

    for name, (waits, findings, kept) in QUARANTINED_WAITS.items():
        source = tmp_path / name / "CONTINUATION.json"
        record, found = load_with_quarantine(source)
        assert found == findings, name
        assert all(type(finding) is str and len(finding) <= 200 for finding in found)
        _assert_same_record(record, continuation.load(tmp_path / name / "REDUCED.json"))

        existing = _write_json(tmp_path / name / "existing.json", {"previous": "bytes"})
        before = _sha256(existing)
        fresh = tmp_path / name / "not-yet-created" / "CONTINUATION.json"

        # NO FILESYSTEM CALL AT ALL before the refusal (SB §6.4): not a write,
        # and not a read or a metadata probe of the target either.
        with _no_filesystem_calls(monkeypatch) as touched:
            for target in (existing, fresh):
                with pytest.raises(PreconditionError) as refusal:
                    save_with_quarantine(record, found, target)
                assert refusal.value.cause == (
                    "a record read with quarantined wait entries is not saved, because saving "
                    "it would drop them")
                assert refusal.value.detail == {"path": str(target),
                                                "quarantined": len(findings)}
        assert touched == [], f"{name}: filesystem calls before the refusal: {touched}"
        assert _sha256(existing) == before
        assert not fresh.parent.exists()
        assert load_with_quarantine(source)[1] == findings, "reading again lost a finding"

    # With nothing quarantined it IS `save`: the same bytes and the same return.
    record = continuation.load(_write_json(tmp_path / "clean" / "CONTINUATION.json",
                                           _w([QUARANTINE_GOOD], actionable=["next"])))
    written = save_with_quarantine(record, (), tmp_path / "via-new" / "CONTINUATION.json")
    legacy = continuation.save(record, tmp_path / "via-save" / "CONTINUATION.json")
    assert written == tmp_path / "via-new" / "CONTINUATION.json"
    assert written.read_bytes() == legacy.read_bytes()


def test_wait_quarantine_reader_equals_load_on_every_record_load_accepts(tmp_path):
    """Falsy `waits` of every kind, a clean wait, falsy blockers, and a record
    as full as the pack writes: the same record, field by field and type by
    type, and no finding; and with no finding the derivation is `derive`'s."""
    records = {name: _write_json(tmp_path / name / "CONTINUATION.json", document)
               for name, document in LOAD_ACCEPTS.items()}
    full = tmp_path / "full"
    full.mkdir()
    (full / "done.md").write_text("a report", encoding="utf-8")
    records["full"] = continuation.save(ContinuationRecord(
        capability="CAP-FULL", updated_at="2026-05-01T12:00:00+00:00",
        actionable=("first", "second"),
        waits=(Wait(job_id="human", kind=WaitKind.HUMAN, expects="a decision",
                    declared_at="2026-05-01T00:00:00+00:00"),
               Wait(job_id="report", kind=WaitKind.PATH_EXISTS, expects="a report",
                    path="done.md", not_beyond_seconds=600,
                    declared_at="2026-05-01T00:00:00+00:00")),
        blockers=(Blocker(kind="human", detail="a decision", hitl_row=2, blocks=("second",)),
                  Blocker(kind="capacity", detail="a window", pool_id="p")),
        record_path="governance.md", budgets={"cycles": {"used": 1, "ceiling": 3}},
        evidence={"candidate": "abc", "suite": "green"}), full / "CONTINUATION.json")

    expectations = {name: continuation.load(path) for name, path in records.items()}

    load_with_quarantine = _new_name(continuation, "load_with_quarantine")
    derive_with_quarantine = _new_name(continuation, "derive_with_quarantine")
    assert _signature_of(derive_with_quarantine) == (
        [("record", "POSITIONAL_OR_KEYWORD", "MISSING", "ContinuationRecord"),
         ("quarantined", "POSITIONAL_OR_KEYWORD", "MISSING", "'tuple[str, ...]'"),
         ("relative_to", "KEYWORD_ONLY", "'.'", "str | Path"),
         ("now", "KEYWORD_ONLY", "None", "str | None")], "LivenessReport")
    for name, path in records.items():
        expected = expectations[name]
        record, findings = load_with_quarantine(path)
        assert findings == (), name
        _assert_same_record(record, expected)
        assert derive_with_quarantine(record, (), relative_to=path.parent,
                                      now=QUARANTINE_NOW) == continuation.derive(
            expected, relative_to=path.parent, now=QUARANTINE_NOW), name


# --- the 2.6.0 answer differential (the baseline trees) -------------------------------
#
# Defined here rather than shared, because the shared fixture module is not this
# file's to edit. Both trees are `git archive` of the manifest's
# `baseline_revision`; the candidate takes this working tree's `tools/*.py`.
# Both sides run with one hash seed; the only text normalisation is each tree's
# own root -> `<ROOT>`.

def _baseline_revision() -> str:
    import re

    stated = str(json.loads((PACK_TOOLS.parent / "PACK_MANIFEST.json").read_text(
        encoding="utf-8")).get("baseline_revision") or "")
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
        ["git", "archive", "--format=tar", _baseline_revision()], cwd=str(PACK_TOOLS.parent),
        capture_output=True, check=True, timeout=600, env=_quiet_env()).stdout
    trees = {}
    for side in ("baseline", "candidate"):
        root = tmp_path_factory.mktemp(side)
        with tarfile.open(fileobj=io.BytesIO(archive)) as bundle:
            bundle.extractall(root, filter="data")
        trees[side] = root
    for source in sorted(PACK_TOOLS.glob("*.py")):
        shutil.copyfile(source, trees["candidate"] / "tools" / source.name)
    return trees


def _on_both(trees, argv, *, cwd):
    """`argv(tools, side)` run on each tree as its own interpreter."""
    answers = {}
    for side, root in trees.items():
        command = argv(root / "tools", side)
        done = subprocess.run([sys.executable, "-B", *command], cwd=str(cwd),
                              capture_output=True, timeout=600, env=_quiet_env())
        # A real CLI process is a tool file run directly; a `-c` script is not.
        answers[side] = _answer_text(done, root, cli=command[0] != "-c")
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


_LEGACY_RECORDS = r"""
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import continuation

def raised(exc):
    return {"raised": type(exc).__name__, "cause": getattr(exc, "cause", str(exc)),
            "detail": repr(sorted(getattr(exc, "detail", {}).items()))}

# Each side saves under ITS OWN tree root, so the returned path is compared
# after the one root normalisation, like every other answer.
saved_to = Path(sys.argv[1]).parent / "saved-records"
records = json.loads(open(sys.argv[2], encoding="utf-8").read())
out = {}
for index, (name, path) in enumerate(records.items()):
    entry = out[name] = {}
    try:
        record = continuation.load(path)
    except Exception as exc:
        entry["load"] = raised(exc)
        continue
    entry["load"] = repr(record)
    try:
        entry["derive"] = repr(continuation.derive(record, relative_to=Path(path).parent,
                                                  now="2026-05-02T00:00:00+00:00"))
    except Exception as exc:
        entry["derive"] = raised(exc)
    try:
        target = continuation.save(record, saved_to / f"{index}" / "CONTINUATION.json")
    except Exception as exc:
        entry["save"] = raised(exc)
    else:
        # The saved file LOSSLESSLY: its bytes, not a text read that would
        # forgive a CRLF or an encoding difference.
        entry["save"] = {"returned": repr(target), "bytes": target.read_bytes().hex()}
print(json.dumps(out, indent=1, sort_keys=True))
"""


def test_document_level_refusals_are_unchanged_by_the_wait_quarantine_reader(
        tmp_path, baseline_trees):
    """Everything `load` refuses outside the wait partition is refused with the
    same exception: the same type, the same cause, the same detail. No
    per-character or per-key finding for `"ab"` or `{"a": 1}`, and a record with
    a bad wait AND a bad blocker keeps the wait's error, as `load` raises it."""
    from errors import GateRefusal

    _assert_the_frame_line_normalisation_is_narrow()
    # 2.6.0 FIRST, on its own tree: `load`, `derive` (one fixed clock), `save`
    # and both command-line modes over every wait fixture W0–W24 and the
    # record-level refusals, against this tree's legacy functions.
    everything = dict(LOAD_ACCEPTS, **LOAD_REFUSES)
    everything.update({name: _w(waits) for name, (waits, _f, _k) in QUARANTINED_WAITS.items()})
    paths = {name: str(_write_json(tmp_path / "legacy" / f"{index}" / "CONTINUATION.json",
                                   document))
             for index, (name, document) in enumerate(everything.items())}
    for name, text in (("non-object", "[1]"), ("bad JSON", "{ not json")):
        target = tmp_path / "legacy" / name.replace(" ", "-") / "CONTINUATION.json"
        target.parent.mkdir(parents=True)
        target.write_text(text, encoding="utf-8")
        paths[name] = str(target)
    paths["absent"] = str(tmp_path / "legacy" / "absent" / "CONTINUATION.json")
    Path(paths["absent"]).parent.mkdir(parents=True)
    manifest = _write_json(tmp_path / "legacy-records.json", paths)
    answers = _on_both(baseline_trees, lambda tools, side: [
        "-c", _LEGACY_RECORDS, str(tools), str(manifest)], cwd=tmp_path)
    assert answers["baseline"].startswith("exit 0\n"), answers["baseline"][-2000:]
    assert '"returned": "PosixPath(\'<ROOT>/saved-records/' in answers["baseline"]
    assert '"raised"' in answers["baseline"]
    assert answers["candidate"] == answers["baseline"], _difference(answers)

    # CT-1 and CT-2 as the real processes (cwd = the record's directory, as the
    # matrix runs them), stdout, stderr and exit status, on every record.
    exits = {}
    for name, path in paths.items():
        where = Path(path).parent
        for mode, argv in (("CT-1", ["CONTINUATION.json"]),
                           ("CT-2", ["CONTINUATION.json", "--relative-to", "."])):
            cli = _on_both(baseline_trees, lambda tools, side: [
                str(tools / "continuation.py"), *argv], cwd=where)
            assert cli["candidate"] == cli["baseline"], f"{mode} {name}:\n{_difference(cli)}"
            exits[(mode, name)] = cli["baseline"].split("\n", 1)[0]
    assert exits[("CT-1", "W12")] == "exit 3" and exits[("CT-1", "W0")] == "exit 0"

    cases = {name: (_write_json(tmp_path / name.replace(" ", "-") / "CONTINUATION.json",
                                document), {})
             for name, document in LOAD_REFUSES.items()}
    non_object = tmp_path / "non-object" / "CONTINUATION.json"
    non_object.parent.mkdir()
    non_object.write_text("[1]", encoding="utf-8")
    bad_json = tmp_path / "bad-json" / "CONTINUATION.json"
    bad_json.parent.mkdir()
    bad_json.write_text("{ not json", encoding="utf-8")
    cases.update({
        "non-object": (non_object, {}),
        "bad JSON": (bad_json, {}),
        "absent": (tmp_path / "absent" / "CONTINUATION.json", {}),
        "a bound that is not a number": (cases["W8"][0], {"max_bytes": True}),
        "past the bound": (cases["W20"][0], {"max_bytes": 8}),
    })
    refusals = {}
    for name, (path, options) in cases.items():
        try:
            continuation.load(path, **options)
        except GateRefusal as exc:
            refusals[name] = exc
        else:
            raise AssertionError(f"{name}: load accepted a record this case needs refused")

    load_with_quarantine = _new_name(continuation, "load_with_quarantine")
    for name, (path, options) in cases.items():
        expected = refusals[name]
        with pytest.raises(GateRefusal) as caught:
            load_with_quarantine(path, **options)
        assert type(caught.value) is type(expected), name
        assert caught.value.cause == expected.cause, name
        assert caught.value.detail == expected.detail, name
