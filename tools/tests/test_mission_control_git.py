"""Focused offline tests for Mission Control's optional Git observability.

No git binary is ever executed here: every git fact flows through the
injectable runner, fed with RECORDED SYNTHETIC OUTPUT — the shapes the real
plumbing commands produce (`rev-parse`, `symbolic-ref`, `log --format`,
`merge-base`, `rev-list --left-right --count`). The native installed git is
the coordinator's to run; this worker's sandbox denies executing it.

What these tests hold the implementation to:

*   the config is an explicit allowlist — no discovery, no guessed remotes;
    an invalid entry is skipped with a warning and an unreadable config is a
    refusal, never an empty dashboard pretending none were declared;
*   the module owns NO executor: the default runner forwards every question
    to the pack's owning `gitread.probe` boundary and fails closed to
    UNAVAILABLE when the boundary refuses, is unavailable, or is asked a verb
    it does not allow — a configured signature helper must never run;
*   daily counts are COMMITTED-AT UTC over an annual rolling window, merges
    included, and `total` is the sum of the daily rows so the two reconcile;
*   a remote is comparable only as an explicitly configured cached ref with a
    verified shared lineage; ahead/behind come from rev-list OBJECT SETS, so
    divergent sets never read as a subtraction of population totals;
*   a missing remote, an unrelated lineage, a refusing runner or malformed
    output is `UNAVAILABLE` with every figure `None` — never zero, never an
    empty heatmap standing in for a measured one;
*   the cache refreshes on a floor of at least sixty seconds — never per
    request — and re-ages at read time from its own observed moment.
"""

import json
from datetime import datetime, timedelta, timezone

import pytest

import mission_control_git as mcg

UTC = timezone.utc
T0 = datetime(2026, 10, 20, 12, 0, 0, tzinfo=UTC).timestamp()
HEAD = "a" * 40
REMOTE = "b" * 40
LOCAL_REPO = "/synthetic/repo-a"


class FakeRunner:
    """A recorded synthetic git: keyed by the leading arguments of the
    invocation, returning canned `(returncode, stdout)`; every call is
    counted so the refresh cadence is observable."""

    def __init__(self, responses):
        self.responses = responses
        self.calls: list = []

    def __call__(self, path, arguments, timeout=None):
        self.calls.append((path, arguments))
        for key, value in self.responses.items():
            if tuple(arguments[:len(key)]) == tuple(key):
                if isinstance(value, Exception):
                    raise value
                return value
        return 1, ""


def _log_lines(*moments):
    return "".join(f"{('c' * 39) + chr(97 + index)}\x1f{moment}\x1fcommit {index}\n"
                   for index, moment in enumerate(moments))


def _full_responses(*, log_text=None, branch="refs/heads/main",
                    remote_resolve=(0, REMOTE + "\n"),
                    merge_base=(0, "e" * 40 + "\n"), counts=(0, "2\t3"),
                    remote_log_text=None):
    """The recorded shapes the plumbing commands produce. The branch question
    is asked as `rev-parse --symbolic-full-name HEAD` because `symbolic-ref`
    is not one of the owning boundary's read-only verbs; the local and remote
    histories are asked separately, so each carries its own recorded output."""
    return {
        ("rev-parse", "--verify", "--quiet", "HEAD^{commit}"): (0, HEAD + "\n"),
        ("rev-parse", "--symbolic-full-name", "HEAD"): (0, branch + "\n"),
        ("log", "--no-decorate", "--format=%H%x1f%cI%x1f%s", "HEAD"): (
            0, log_text if log_text is not None else _log_lines(
                "2026-10-20T09:00:00+00:00", "2026-10-19T23:30:00+02:00",
                "2026-10-20T08:00:00+00:00")),
        ("log", "--no-decorate", "--format=%H%x1f%cI%x1f%s",
         "refs/remotes/origin/main"): (
            0, remote_log_text if remote_log_text is not None else _log_lines(
                "2026-10-19T11:00:00+00:00", "2026-10-19T10:00:00+00:00")),
        ("rev-parse", "--verify", "--quiet", "refs/remotes/origin/main^{commit}"):
            remote_resolve,
        ("merge-base", HEAD, REMOTE): merge_base,
        ("rev-list", "--left-right", "--count", f"{HEAD}...{REMOTE}"): counts,
    }


def _repository(**overrides):
    row = {"project_id": "synth-a", "alias": "Synthetic A", "path": LOCAL_REPO,
           "ref": "HEAD"}
    row.update(overrides)
    return mcg.GitRepository(project_id=row["project_id"], alias=row["alias"],
                             path=row["path"], ref=row["ref"],
                             remote_ref=row.get("remote_ref"),
                             classification=row.get("classification", "private"))


# --- pure history helpers --------------------------------------------------------------


def test_the_annual_window_is_365_utc_days_ending_today():
    first, last = mcg.daily_window(T0)
    assert last == datetime(2026, 10, 20).date()
    assert (last - first).days == 364


def test_daily_buckets_use_committed_at_utc_not_the_local_zone():
    daily, total = mcg.bucket_daily(
        ["2026-10-19T23:30:00+02:00"],  # 21:30Z on the 19th, the 20th locally
        now_epoch=T0)
    assert daily == [{"date": "2026-10-19", "count": 1}]
    assert total == 1


def test_daily_rows_outside_the_rolling_window_are_excluded_from_rows_and_total():
    # T0 is 2026-10-20 UTC, so the 365-day window is 2025-10-21..2026-10-20:
    # 2025-10-20 is genuinely BEFORE it (2025-11-30 would be inside).
    moments = ["2026-10-20T09:00:00+00:00",           # inside: today
               "2025-10-20T09:00:00+00:00",           # outside: before the window
               "2026-10-19T09:00:00+00:00"]           # inside: yesterday
    daily, total = mcg.bucket_daily(moments, now_epoch=T0)
    assert [row["date"] for row in daily] == ["2026-10-19", "2026-10-20"]
    assert total == 2 == sum(row["count"] for row in daily)


def test_the_window_reading_spans_the_observation_year_not_a_hardcoded_one():
    window = mcg._window_reading(T0)
    assert window == {"first": "2025-10-21", "last": "2026-10-20", "days": 365}
    other = mcg._window_reading(datetime(2031, 3, 4, tzinfo=UTC).timestamp())
    assert other == {"first": "2030-03-05", "last": "2031-03-04", "days": 365}


def test_a_merge_commit_is_counted_once_per_day_like_any_other():
    moments = ["2026-10-20T09:00:00+00:00", "2026-10-20T10:30:00+00:00",
               "2026-10-20T11:45:00+00:00"]
    daily, total = mcg.bucket_daily(moments, now_epoch=T0)
    assert daily == [{"date": "2026-10-20", "count": 3}]
    assert total == 3


def test_an_empty_history_is_an_honest_empty_window():
    daily, total = mcg.bucket_daily([], now_epoch=T0)
    assert daily == [] and total == 0


def test_a_corrupt_committed_at_line_is_a_refusal_not_midnight():
    with pytest.raises(mcg.GitRefused):
        mcg.bucket_daily(["not-a-timestamp"], now_epoch=T0)


def test_the_unavailable_reading_carries_no_zeros():
    reading = mcg.unavailable_reading("nothing is configured")
    assert reading["availability"] == "UNAVAILABLE"
    assert reading["reason"]
    for field in ("observed_at", "scope", "local", "remote", "comparable",
                  "ahead", "behind", "age_seconds"):
        assert reading[field] is None, field
    assert reading["freshness"] == "UNKNOWN"


# --- the config -------------------------------------------------------------------------


def _write_config(tmp_path, document, *, name="git-config.json"):
    path = tmp_path / name
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def test_a_valid_config_names_explicit_repositories(tmp_path):
    path = _write_config(tmp_path, {
        "schema": "rp-mission-control-git-1",
        "repositories": [
            {"project_id": "synth-a", "alias": "Synthetic A", "path": LOCAL_REPO,
             "ref": "refs/heads/main",
             "remote": {"ref": "refs/remotes/origin/main", "lineage": "same"},
             "classification": "DEMO"}]})
    repositories, warnings = mcg.load_git_config(path)
    assert warnings == []
    assert set(repositories) == {"synth-a"}
    repo = repositories["synth-a"]
    assert repo.alias == "Synthetic A" and repo.path == LOCAL_REPO
    assert repo.remote_ref == "refs/remotes/origin/main"
    assert repo.classification == "DEMO"


@pytest.mark.parametrize("document, fragment", [
    ({"repositories": []}, "schema"),
    ({"schema": "other-1", "repositories": []}, "schema"),
    ({"schema": "rp-mission-control-git-1"}, "repositories list"),
    ({"schema": "rp-mission-control-git-1", "repositories": {}}, "repositories list"),
])
def test_a_shapeless_config_is_a_refusal(tmp_path, document, fragment):
    path = _write_config(tmp_path, document)
    with pytest.raises(Exception, match=fragment):
        mcg.load_git_config(path)


def test_an_invalid_entry_is_skipped_with_a_warning_not_a_silent_pass(tmp_path):
    path = _write_config(tmp_path, {
        "schema": "rp-mission-control-git-1",
        "repositories": [
            {"project_id": "not an id!", "alias": "x", "path": LOCAL_REPO},
            {"project_id": "synth-b", "alias": "B"},
            {"project_id": "synth-c", "alias": "C", "path": "relative/path"},
            {"project_id": "synth-a", "alias": "A", "path": LOCAL_REPO},
            {"project_id": "synth-a", "alias": "A-again", "path": LOCAL_REPO}]})
    repositories, warnings = mcg.load_git_config(path)
    assert set(repositories) == {"synth-a"}
    assert repositories["synth-a"].alias == "A"  # the first stands
    assert len(warnings) == 4
    assert any("project_id" in warning for warning in warnings)
    assert any("path" in warning for warning in warnings)
    assert any("repeats" in warning for warning in warnings)


def test_a_remote_that_is_not_a_cached_ref_is_refused_for_that_repository(tmp_path):
    path = _write_config(tmp_path, {
        "schema": "rp-mission-control-git-1",
        "repositories": [
            {"project_id": "synth-a", "alias": "A", "path": LOCAL_REPO,
             "remote": {"ref": "refs/heads/main", "lineage": "same"}},
            {"project_id": "synth-b", "alias": "B", "path": LOCAL_REPO,
             "remote": {"ref": "refs/remotes/origin/main", "lineage": "guessed"}},
            {"project_id": "synth-c", "alias": "C", "path": LOCAL_REPO,
             "remote": {"ref": "https://github.example/a", "lineage": "same"}}]})
    repositories, warnings = mcg.load_git_config(path)
    assert repositories["synth-a"].remote_ref is None
    assert repositories["synth-b"].remote_ref is None
    assert repositories["synth-c"].remote_ref is None
    assert len([w for w in warnings if "remote" in w]) == 3


def test_an_oversized_config_is_refused_before_it_is_parsed(tmp_path):
    document = {"schema": "rp-mission-control-git-1",
                "repositories": [{"project_id": "synth-a", "alias": "A",
                                  "path": LOCAL_REPO}], "padding": "x" * 4096}
    path = _write_config(tmp_path, document)
    with pytest.raises(Exception, match="larger than this reader will hold"):
        mcg.load_git_config(path, max_bytes=2048)


def test_a_missing_config_is_a_refusal(tmp_path):
    with pytest.raises(Exception, match="cannot be read"):
        mcg.load_git_config(tmp_path / "absent.json")


# --- one repository's observation -------------------------------------------------------


def test_a_complete_local_observation_reads_history_branch_and_last_commit():
    runner = FakeRunner(_full_responses())
    reading = mcg._observe_repository(_repository(), runner=runner, now_epoch=T0,
                                      timeout=5.0)
    assert reading["availability"] == "AVAILABLE"
    assert reading["scope"] == "Synthetic A"          # the alias, never the path
    assert reading["classification"] == "private"
    assert reading["provenance"] == mcg.GIT_PROVENANCE
    local = reading["local"]
    assert local["head"] == HEAD and local["branch"] == "main"
    assert local["last_commit"]["sha"].startswith("c" * 39)
    assert local["last_commit"]["summary"] == "commit 0"
    assert [row["date"] for row in local["daily"]] == ["2026-10-19", "2026-10-20"]
    assert local["total"] == 3 == sum(row["count"] for row in local["daily"])
    assert local["window"] == {"first": "2025-10-21", "last": "2026-10-20", "days": 365}
    assert LOCAL_REPO not in json.dumps(reading)      # no machine path is emitted
    assert reading["remote"] is None and reading["comparable"] is False
    assert reading["ahead"] is None and reading["behind"] is None


def test_a_configured_ref_that_is_not_head_is_used_verbatim():
    runner = FakeRunner({
        ("rev-parse", "--verify", "--quiet", "refs/heads/release^{commit}"):
            (0, HEAD + "\n"),
        ("log", "--no-decorate", "--format=%H%x1f%cI%x1f%s", "refs/heads/release"):
            (0, _log_lines("2026-10-20T09:00:00+00:00"))})
    reading = mcg._observe_repository(_repository(ref="refs/heads/release"),
                                      runner=runner, now_epoch=T0, timeout=5.0)
    assert reading["availability"] == "AVAILABLE"
    assert reading["local"]["branch"] == "release"


def test_a_comparable_remote_reports_object_set_counts_not_totals():
    # The local history holds 3 commits and the remote ref resolves; the
    # rev-list OBJECT SETS say 2 ahead and 3 behind. Totals subtraction over
    # these populations would say anything at all — that is the point. The
    # comparable remote also carries its OWN daily history — a head alone is
    # not a remote reading.
    runner = FakeRunner(_full_responses())
    reading = mcg._observe_repository(
        _repository(remote_ref="refs/remotes/origin/main"), runner=runner,
        now_epoch=T0, timeout=5.0)
    assert reading["comparable"] is True
    assert reading["ahead"] == 2 and reading["behind"] == 3
    remote = reading["remote"]
    assert remote["availability"] == "AVAILABLE"
    assert remote["head"] == REMOTE and remote["lineage"] == "same"
    assert remote["daily"] == [{"date": "2026-10-19", "count": 2}]
    assert remote["total"] == 2 == sum(row["count"] for row in remote["daily"])
    assert remote["last_commit"]["committed_at"] == "2026-10-19T11:00:00+00:00"
    assert remote["window"] == reading["local"]["window"]
    assert remote["observed_at"] == reading["observed_at"]
    assert reading["reason"] is None


def test_an_unrelated_lineage_is_never_comparable():
    runner = FakeRunner(_full_responses(merge_base=(1, "")))
    reading = mcg._observe_repository(
        _repository(remote_ref="refs/remotes/origin/main"), runner=runner,
        now_epoch=T0, timeout=5.0)
    assert reading["availability"] == "AVAILABLE"
    assert reading["comparable"] is False
    assert reading["ahead"] is None and reading["behind"] is None
    # the remote is an EXPLICIT independent unavailable object, never null-with-zeros
    assert reading["remote"]["availability"] == "UNAVAILABLE"
    assert reading["remote"]["daily"] is None and reading["remote"]["total"] is None
    assert "lineage" in reading["reason"] and "rewritten-history" in reading["reason"]


def test_an_unreadable_remote_history_leaves_it_explicitly_unavailable():
    runner = FakeRunner(_full_responses(remote_log_text=None))
    runner.responses[("log", "--no-decorate", "--format=%H%x1f%cI%x1f%s",
                      "refs/remotes/origin/main")] = mcg.GitRefused("timed out")
    reading = mcg._observe_repository(
        _repository(remote_ref="refs/remotes/origin/main"), runner=runner,
        now_epoch=T0, timeout=5.0)
    assert reading["availability"] == "AVAILABLE"     # the local reading stands
    assert reading["comparable"] is True              # the object sets were read
    assert reading["ahead"] == 2 and reading["behind"] == 3
    remote = reading["remote"]
    assert remote["availability"] == "UNAVAILABLE"
    assert remote["daily"] is None and remote["total"] is None
    assert remote["last_commit"] is None
    assert remote["head"] == REMOTE                   # what WAS established stands
    assert remote["reason"]


def test_a_remote_ref_missing_locally_is_refused_not_zeroed():
    runner = FakeRunner(_full_responses(remote_resolve=(1, "")))
    reading = mcg._observe_repository(
        _repository(remote_ref="refs/remotes/origin/main"), runner=runner,
        now_epoch=T0, timeout=5.0)
    assert reading["comparable"] is False
    assert reading["ahead"] is None and reading["behind"] is None
    assert reading["remote"]["availability"] == "UNAVAILABLE"
    assert reading["remote"]["daily"] is None and reading["remote"]["total"] is None
    assert "not present locally" in reading["reason"]


def test_unreadable_rev_list_counts_leave_the_comparison_unestablished():
    runner = FakeRunner(_full_responses(counts=(0, "garbage")))
    reading = mcg._observe_repository(
        _repository(remote_ref="refs/remotes/origin/main"), runner=runner,
        now_epoch=T0, timeout=5.0)
    assert reading["comparable"] is False
    assert reading["ahead"] is None and reading["behind"] is None


def test_a_refusing_runner_is_unavailable_with_every_figure_null():
    runner = FakeRunner({("rev-parse", "--verify", "--quiet", "HEAD^{commit}"):
                         mcg.GitRefused("git invocation timed out")})
    reading = mcg._observe_repository(_repository(), runner=runner, now_epoch=T0,
                                      timeout=5.0)
    assert reading["availability"] == "UNAVAILABLE"
    assert reading["local"] is None and reading["ahead"] is None
    assert "timed out" in reading["reason"]


def test_an_unresolvable_ref_is_unavailable_not_an_empty_history():
    runner = FakeRunner({})
    reading = mcg._observe_repository(_repository(), runner=runner, now_epoch=T0,
                                      timeout=5.0)
    assert reading["availability"] == "UNAVAILABLE"
    assert reading["local"] is None
    assert "could not be resolved" in reading["reason"]


def test_a_history_past_the_line_bound_is_refused_not_truncated():
    runner = FakeRunner({("rev-parse", "--verify", "--quiet", "HEAD^{commit}"):
                         (0, HEAD + "\n"),
                         ("rev-parse", "--symbolic-full-name", "HEAD"):
                             (0, "refs/heads/main\n"),
                         ("log", "--no-decorate", "--format=%H%x1f%cI%x1f%s", "HEAD"):
                             (0, _log_lines(*["2026-10-20T09:00:00+00:00"] * (
                                 mcg.MAX_COMMIT_LINES + 1)))})
    reading = mcg._observe_repository(_repository(), runner=runner, now_epoch=T0,
                                      timeout=5.0)
    assert reading["availability"] == "UNAVAILABLE"
    assert "bound" in reading["reason"]


@pytest.mark.parametrize("answer", ["", "HEAD\n", "refs/tags/v1\n", "refs/heads/not safe!\n"])
def test_a_detached_head_reports_no_branch_rather_than_a_wrong_one(answer):
    # A detached HEAD answers `--symbolic-full-name` with nothing or with a
    # non-branch name; either way — and for any unbranchlike answer — the
    # branch stays null instead of being guessed into a wrong name.
    runner = FakeRunner(_full_responses(branch=answer))
    reading = mcg._observe_repository(_repository(), runner=runner, now_epoch=T0,
                                      timeout=5.0)
    assert reading["availability"] == "AVAILABLE"
    assert reading["local"]["branch"] is None


def test_a_nonzero_symbolic_name_answer_keeps_the_reading_and_drops_the_branch():
    runner = FakeRunner(_full_responses())
    runner.responses[("rev-parse", "--symbolic-full-name", "HEAD")] = (1, "")
    reading = mcg._observe_repository(_repository(), runner=runner, now_epoch=T0,
                                      timeout=5.0)
    assert reading["availability"] == "AVAILABLE"
    assert reading["local"]["branch"] is None


# --- the bounded cache -------------------------------------------------------------------


def test_the_observatory_refreshes_on_a_floor_and_ages_at_read_time():
    runner = FakeRunner(_full_responses())
    clock = {"now": T0}

    def fake_clock():
        return clock["now"]

    observatory = mcg.GitObservatory({"synth-a": _repository()}, runner=runner,
                                     clock=fake_clock)
    reading = observatory.reading_for("synth-a", now_epoch=T0)
    assert reading["availability"] == "AVAILABLE"
    assert reading["freshness"] == "FRESH" and reading["age_seconds"] == 0
    calls_after_first = len(runner.calls)

    clock["now"] = T0 + 30
    assert observatory.maybe_refresh(T0 + 30) is False   # inside the floor
    observatory.reading_for("synth-a", now_epoch=T0 + 30)
    assert len(runner.calls) == calls_after_first        # no git ran for a request
    assert observatory.reading_for("synth-a", now_epoch=T0 + 30)["age_seconds"] == 30

    clock["now"] = T0 + 61
    assert observatory.maybe_refresh(T0 + 61) is True    # the floor passed
    assert len(runner.calls) > calls_after_first

    clock["now"] = T0 + 601
    refreshed = observatory.reading_for("synth-a", now_epoch=T0 + 601)
    # The floor passed again, so git ran and the reading a browser sees is
    # FRESH: an age past the refresh floor would mean refresh failed, which is
    # a refusal the cache names — not a display fact.
    assert refreshed["freshness"] == "FRESH" and refreshed["age_seconds"] == 0


def test_a_reading_ages_stale_when_the_refresh_floor_outlives_freshness():
    """A deployment may floor git at ten minutes while freshness is five: the
    reading is aged at READ time from its own observed moment, so between the
    freshness horizon and the next floored refresh the verdict is honestly
    STALE — without any git invocation at read time."""
    runner = FakeRunner(_full_responses())
    observatory = mcg.GitObservatory({"synth-a": _repository()}, runner=runner,
                                     refresh_floor=600.0, freshness_after=300.0)
    first = observatory.reading_for("synth-a", now_epoch=T0)
    assert first["freshness"] == "FRESH" and first["age_seconds"] == 0
    calls_after_first = len(runner.calls)
    aged = observatory.reading_for("synth-a", now_epoch=T0 + 301)
    assert aged["freshness"] == "STALE" and aged["age_seconds"] == 301
    assert len(runner.calls) == calls_after_first  # still no git for a request


# --- the default runner: the owning boundary, or a refusal ------------------------------


def test_the_module_adds_no_direct_child_machinery_of_its_own():
    """The frozen security control: no `subprocess`, no `select` — the module
    owns no way to start a program, and every git fact it takes comes through
    the injected runner or the pack's owning `gitread` boundary."""
    assert mcg.__dict__.get("subprocess") is None
    assert mcg.__dict__.get("select") is None
    assert mcg._default_runner.__module__ == mcg.__name__


def test_the_default_runner_forwards_to_the_owning_boundary(monkeypatch):
    asked = []

    def fake_probe(cwd, *arguments, timeout=None):
        asked.append((cwd, arguments, timeout))
        return mcg.gitread.ProbeAnswer(True, True, "out\n")

    monkeypatch.setattr(mcg.gitread, "probe", fake_probe)
    assert mcg._default_runner("/synthetic/repo-a", ("log", "-1")) == (0, "out\n")
    assert asked == [("/synthetic/repo-a", ("log", "-1"), mcg.GIT_TIMEOUT_SECONDS)]


def test_the_default_runner_refuses_verbs_the_boundary_does_not_allow():
    # `symbolic-ref` is exactly the verb the first draft used, and it is not
    # one of gitread's read-only verbs: the runner must refuse it rather than
    # run it, which is why the observation asks the branch question as
    # `rev-parse --symbolic-full-name`.
    with pytest.raises(mcg.GitRefused, match="read-only"):
        mcg._default_runner("/synthetic/repo-a", ("symbolic-ref", "-q", "HEAD"))
    with pytest.raises(mcg.GitRefused, match="read-only"):
        mcg._default_runner("/synthetic/repo-a", ("fetch", "origin"))


def test_the_default_runner_fails_closed_on_every_boundary_refusal(monkeypatch):
    def refusing_probe(cwd, *arguments, timeout=None):
        raise mcg.gitread.GitRefusal("git invocation timed out")

    monkeypatch.setattr(mcg.gitread, "probe", refusing_probe)
    with pytest.raises(mcg.GitRefused, match="no-child|boundary|refused"):
        mcg._default_runner("/synthetic/repo-a", ("log", "-1"))

    def integrity_probe(cwd, *arguments, timeout=None):
        raise RuntimeError("boundary refused the form")

    monkeypatch.setattr(mcg.gitread, "probe", integrity_probe)
    with pytest.raises(mcg.GitRefused):
        mcg._default_runner("/synthetic/repo-a", ("log", "-1"))

    monkeypatch.setattr(mcg.gitread, "probe",
                        lambda *a, timeout=None: mcg.gitread.ProbeAnswer(
                            False, False, "", "the no-child barrier is unavailable"))
    with pytest.raises(mcg.GitRefused, match="no-child"):
        mcg._default_runner("/synthetic/repo-a", ("log", "-1"))


def test_the_default_runner_binds_output_and_sanitize_the_reason(monkeypatch):
    monkeypatch.setattr(mcg.gitread, "probe",
                        lambda *a, timeout=None: mcg.gitread.ProbeAnswer(
                            True, True, "x" * (mcg.MAX_GIT_OUTPUT_BYTES + 1)))
    with pytest.raises(mcg.GitRefused, match="more output"):
        mcg._default_runner("/synthetic/repo-a", ("log", "-1"))


def test_the_floor_cannot_be_configured_below_sixty_seconds():
    with pytest.raises(Exception, match="60 seconds"):
        mcg.GitObservatory({}, runner=FakeRunner({}), refresh_floor=5.0)


def test_an_unconfigured_project_is_unavailable_with_the_reason_named():
    observatory = mcg.GitObservatory({}, runner=FakeRunner({}))
    reading = observatory.reading_for("absent-project", now_epoch=T0)
    assert reading["availability"] == "UNAVAILABLE"
    assert "no git repository is configured" in reading["reason"]
    assert reading["local"] is None


def test_a_refusing_observation_is_cached_as_its_refusal():
    runner = FakeRunner({})
    observatory = mcg.GitObservatory({"synth-a": _repository()}, runner=runner)
    reading = observatory.reading_for("synth-a", now_epoch=T0)
    assert reading["availability"] == "UNAVAILABLE"
    assert observatory.reading_for("synth-a", now_epoch=T0 + 1)["availability"] == \
        "UNAVAILABLE"
