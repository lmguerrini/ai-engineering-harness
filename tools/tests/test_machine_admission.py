"""Offline, idle-baseline scenarios for the one-shot machine admission gate."""
from dataclasses import asdict, replace
from datetime import datetime
import inspect
import json
import random
import subprocess
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

import machine_admission as ma
from errors import run_cli

NOMINAL = (
    "Note: No thermal warning level has been recorded\n"
    "Note: No performance warning level has been recorded\n"
    "Note: No CPU power status has been recorded\n"
)
CPU_SAMPLE = "CPU usage: 29.15% user, 22.48% sys, 48.35% idle\n"
DISK_SAMPLE = "   10.48 5681 58.15     4.00   84  0.33\n"
RECORDED = {
    "cpu_busy_pct": CPU_SAMPLE * 2,
    "cpu_count": "10\n",
    "physical_mem_mb": "68719476736\n",
    "load_avg_1m": "{ 8.68 9.16 11.56 }\n",
    "mem_pressure_level": "1\n",
    "mem_free_pct": "System-wide memory free percentage: 85%\n",
    "swap_used_mb": "total = 0.00M  used = 0.00M  free = 0.00M  (encrypted)\n",
    "gpu_util_pct": '"Device Utilization %"=56\n"Renderer Utilization %"=55\n',
    "thermal": NOMINAL,
    "disk_mb_s": "disk0 disk1\nKB/t tps MB/s KB/t tps MB/s\n" + DISK_SAMPLE * 2,
    "battery": "Now drawing from 'AC Power'\n80%; AC attached; not charging present: true",
    "low_power_mode": "powermode 0\n",
}
COERCED_NOTE = "foreground: resource class unknown, counted as HEAVY"
NOW = datetime(2026, 10, 28, 12, tzinfo=ZoneInfo("Europe/Rome")).timestamp()
POLICY_DATA = {"rules": [
    {"from": "2026-10-27", "classes": ["LIGHT"]},
    {"from": "2026-10-28", "classes": list(ma.CLASSES)},
]}


@pytest.fixture(autouse=True)
def _stub_statvfs(monkeypatch):
    monkeypatch.setattr(ma.os, "statvfs", lambda _volume: SimpleNamespace(
        f_bavail=1234, f_frsize=4096, f_blocks=5678, f_bfree=8765, f_bsize=8192,
    ))


def _observation(moment=1000, **changes):
    baseline = dict(
        observed_at=moment, source="recorded", platform="darwin", cpu_busy_pct=10,
        cpu_count=10, physical_mem_mb=65536, load_avg_1m=0.2, mem_pressure_level="NORMAL",
        mem_free_pct=80, swap_used_mb=0, gpu_util_pct=0, thermal="NOMINAL", disk_mb_s=1,
        on_battery=False, battery_pct=80, low_power_mode=False,
        disk_free_bytes=100 * 1024 ** 3, disk_total_bytes=500 * 1024 ** 3,
    )
    return ma.MachineObservation(**{**baseline, **changes})


def _task(resource_class="LIGHT", **changes):
    return ma.TaskProfile(**{
        "task_id": "candidate", "resource_class": resource_class,
        "peak_cpu_cores": 0.25, "peak_rss_mb": 512, **changes,
    })


def _reading(mode="GREEN", **changes):
    return replace(ma.classify([_observation()], now=1000), mode=mode, **changes)


def _admit(task=None, reading=None, active=(), **changes):
    options = dict(done=set(), date_policy=ma.date_policy_from(POLICY_DATA), now=NOW)
    return ma.admit(task or _task(), reading or _reading(), active, **{**options, **changes})


def _history(field, values, start=100, step=10):
    return [_observation(start + index * step, **{field: value})
            for index, value in enumerate(values)]


RANDOM_VALUES = {
    "cpu_busy_pct": [ma.UNKNOWN, 10, 44, 50, 56, 75, 85, 99],
    "gpu_util_pct": [ma.UNKNOWN, 0, 35, 56, 70, 80],
    "disk_mb_s": [ma.UNKNOWN, 1, 180, 500, 700],
    "mem_free_pct": [ma.UNKNOWN, 3, 8, 12, 18, 23, 80],
    "mem_pressure_level": [ma.UNKNOWN, "NORMAL", "WARN", "CRITICAL"],
    "swap_used_mb": [ma.UNKNOWN, 0, 600, 3000],
    "thermal": [ma.UNKNOWN, "NOMINAL", "WARNING", "THROTTLED"],
    "on_battery": [ma.UNKNOWN, True, False],
    "battery_pct": [ma.UNKNOWN, 10, 22, 80],
    "low_power_mode": [ma.UNKNOWN, True, False],
}


def _random_log(generator, length=None):
    """Build a shuffled log with gaps on both sides of the freshness limit."""
    moment = 0
    log = []
    for _ in range(generator.randint(0, 25) if length is None else length):
        moment += generator.choice([1, 10, 60, 100, 400, 899, 900, 901, 2000])
        changes = {name: generator.choice(values) for name, values in RANDOM_VALUES.items()
                   if generator.random() < 0.3}
        log.append(_observation(moment, **changes))
    generator.shuffle(log)
    return log


def _calm_after(newest, moment):
    """Return an idle sample that adds no swap growth over the newest one."""
    known = newest is not None and newest.swap_used_mb != ma.UNKNOWN
    return _observation(moment, swap_used_mb=newest.swap_used_mb if known else 0)


HOLD_CHANGES = {
    "cpu_busy_pct_YELLOW": {"cpu_busy_pct": 60},
    "cpu_busy_pct_RED": {"cpu_busy_pct": 90},
    "gpu_util_pct_YELLOW": {"gpu_util_pct": 50},
    "gpu_util_pct_RED": {"gpu_util_pct": 80},
    "disk_mb_s_YELLOW": {"disk_mb_s": 250},
    "disk_mb_s_RED": {"disk_mb_s": 650},
    "MEMORY_YELLOW": {"mem_free_pct": 18},
    "MEMORY_RED": {"mem_free_pct": 8},
    "MEM_PRESSURE_WARN": {"mem_pressure_level": "WARN"},
    "THERMAL_WARNING": {"thermal": "WARNING"},
    "THERMAL_THROTTLED": {"thermal": "THROTTLED"},
    "POWER": {"low_power_mode": True},
    "LOW_BATTERY": {"on_battery": True, "battery_pct": 15},
    "MEM_FREE_UNKNOWN": {"mem_free_pct": ma.UNKNOWN, "mem_pressure_level": ma.UNKNOWN},
    "MEM_PRESSURE_UNKNOWN": {"mem_free_pct": ma.UNKNOWN, "mem_pressure_level": ma.UNKNOWN},
    "CPU_UNKNOWN_RED": {"cpu_busy_pct": ma.UNKNOWN},
    "MEM_FREE_UNKNOWN_RED": {"mem_free_pct": ma.UNKNOWN, "mem_pressure_level": ma.UNKNOWN},
    "MEM_PRESSURE_UNKNOWN_RED": {"mem_free_pct": ma.UNKNOWN, "mem_pressure_level": ma.UNKNOWN},
}


def _held(history, *reasons):
    """Put three samples that raise these holds just before the history, with no gap."""
    changes = {}
    for reason in reasons:
        changes.update(HOLD_CHANGES[reason])
    first = history[0].observed_at
    return [_observation(first - 30 + 10 * index, **changes) for index in range(3)] + list(history)


def _newest(history):
    """Return the sample with the latest clock reading, or None for an empty log."""
    ordered = sorted(history, key=lambda item: item.observed_at)
    return ordered[-1] if ordered else None


def _modes(history, **options):
    """Return the one-letter mode after every prefix, each judged at its newest sample."""
    return "".join(
        ma.classify(history[:index], now=history[index - 1].observed_at, **options).mode[0]
        for index in range(1, len(history) + 1)
    )


def _recorded_runner(argv, timeout):
    assert timeout == 3
    for name, (path, arguments) in ma.COMMANDS.items():
        if argv == [path, *arguments]:
            return 0, RECORDED[name]
    raise AssertionError("unexpected collector command")


def _write_json(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")
    return str(path)


def test_idle_machine_and_informational_load():
    """Load average cannot turn idle capacity into contention."""
    assert ma.classify([_observation()], now=1000).mode == "GREEN"
    assert ma.classify([_observation(load_avg_1m=99999)], now=1000).mode == "GREEN"


@pytest.mark.parametrize("field,values,expected", [
    ("cpu_busy_pct", [90, 90], "RED"),
    ("cpu_busy_pct", [99], "YELLOW"),
    ("cpu_busy_pct", [99, 99], "CRITICAL"),
    ("gpu_util_pct", [80, 80], "RED"),
    ("gpu_util_pct", [56, 56], "YELLOW"),
    ("disk_mb_s", [650, 650], "RED"),
    ("disk_mb_s", [650], "YELLOW"),
    ("mem_free_pct", [19], "YELLOW"),
    ("mem_free_pct", [9], "RED"),
    ("mem_free_pct", [3], "CRITICAL"),
    ("mem_pressure_level", ["WARN"], "RED"),
    ("mem_pressure_level", ["CRITICAL"], "CRITICAL"),
    ("thermal", ["WARNING"], "RED"),
    ("thermal", ["THROTTLED"], "CRITICAL"),
    ("on_battery", [True], "YELLOW"),
    ("low_power_mode", [True], "YELLOW"),
    ("swap_used_mb", [0, 600], "RED"),
    ("swap_used_mb", [0, 2100], "CRITICAL"),
])
def test_single_signal_classification(field, values, expected):
    """Each signal decides alone against an idle baseline."""
    history = _history(field, values)
    assert ma.classify(history, now=history[-1].observed_at).mode == expected


def test_sudden_spike_after_calm_period():
    """One fresh spike cannot reach RED after calm readings."""
    history = _history("cpu_busy_pct", [10, 10, 10, 99])
    assert ma.classify(history, now=130).mode == "YELLOW"


@pytest.mark.parametrize("field", ma.METRICS)
def test_unavailable_metrics_one_at_a_time(field):
    """Only unknown CPU raises the mode when all other baseline metrics are known."""
    reading = ma.classify([_observation(**{field: ma.UNKNOWN})], now=1000)
    assert field in reading.unknowns
    assert reading.mode == ("YELLOW" if field == "cpu_busy_pct" else "GREEN")


def test_unavailable_core_metrics_and_all_metrics():
    """Both memory metrics raise YELLOW, and absent CPU raises that to RED."""
    memory = dict(mem_free_pct=ma.UNKNOWN, mem_pressure_level=ma.UNKNOWN)
    assert ma.classify([_observation(**memory)], now=1000).mode == "YELLOW"
    all_unknown = ma.MachineObservation(1000, "recorded", "darwin")
    reading = ma.classify([all_unknown], now=1000)
    assert reading.mode == "RED"
    assert set(reading.unknowns) == set(ma.METRICS)


@pytest.mark.parametrize("moment", [0, 1001])
def test_stale_and_future_newest_observation(moment):
    """An unusable newest timestamp produces RED with every metric unknown."""
    reading = ma.classify([_observation(moment)], now=1000)
    assert (reading.mode, reading.reasons) == ("RED", ("NO_FRESH_OBSERVATION",))
    assert set(reading.unknowns) == set(ma.METRICS)


@pytest.mark.parametrize("field,reason,held,safe", [
    ("cpu_busy_pct", "cpu_busy_pct_RED", 75, 60),
    ("gpu_util_pct", "gpu_util_pct_RED", 68, 60),
    ("disk_mb_s", "disk_mb_s_RED", 500, 400),
    ("mem_free_pct", "MEMORY_RED", 12, 20),
])
def test_level_specific_red_exits(field, reason, held, safe):
    """RED holds above its exit and recovers between RED and YELLOW exits."""
    assert ma.classify(_held(_history(field, [held] * 4), reason), now=140).mode == "RED"
    assert ma.classify(_held(_history(field, [safe] * 3), reason), now=140).mode == "YELLOW"


@pytest.mark.parametrize("field,reason,mode", [
    ("cpu_busy_pct", "cpu_busy_pct_RED", "RED"),
    ("gpu_util_pct", "gpu_util_pct_RED", "RED"),
    ("disk_mb_s", "disk_mb_s_RED", "RED"),
    ("mem_free_pct", "MEMORY_RED", "RED"),
    ("cpu_busy_pct", "cpu_busy_pct_YELLOW", "YELLOW"),
    ("gpu_util_pct", "gpu_util_pct_YELLOW", "YELLOW"),
    ("disk_mb_s", "disk_mb_s_YELLOW", "YELLOW"),
    ("mem_free_pct", "MEMORY_YELLOW", "YELLOW"),
])
def test_unknown_held_signal_never_passes_exit(field, reason, mode):
    """Missing evidence cannot recover a held numeric signal or raise a traceback."""
    history = _held(_history(field, [ma.UNKNOWN] * 4), reason)
    assert ma.classify(history, now=140).mode == mode


@pytest.mark.parametrize("field,hot,middle,reason", [
    ("cpu_busy_pct", 99, 75, "cpu_busy_pct_RED"),
    ("mem_free_pct", 3, 12, "MEMORY_RED"),
])
def test_critical_step_down_carries_red_hold(field, hot, middle, reason):
    """After leaving CRITICAL, RED's own not-yet-exited reason remains held."""
    history = _history(field, [hot] * 3 + [middle] * 8)
    reading = ma.classify(history, now=210)
    assert reading.mode == "RED"
    assert reason in reading.reasons


def test_recovery_requires_separate_consecutive_fresh_windows():
    """Three safe observations lower RED once, then three more lower YELLOW."""
    calm = _history("cpu_busy_pct", [10] * 6)
    expected = ["RED", "RED", "YELLOW", "YELLOW", "YELLOW", "GREEN"]
    assert [ma.classify(_held(calm[:index], "cpu_busy_pct_RED"), now=160).mode
            for index in range(1, 7)] == expected
    interrupted = _history("cpu_busy_pct", [10, 10, 75, 10, 10])
    assert ma.classify(_held(interrupted, "cpu_busy_pct_RED"), now=150).mode == "RED"


def test_replay_preserves_hold_across_freshness_horizon_and_gap():
    """Old RED evidence still holds while fresh CPU remains above RED's exit."""
    history = _history("cpu_busy_pct", [90, 90, 90], start=0)
    history += _history("cpu_busy_pct", [75] * 10, start=900)
    assert ma.classify(history, now=1000).mode == "RED"
    assert ma.classify(history, now=1100).mode == "RED"
    history += _history("cpu_busy_pct", [10, 10], start=1150)
    assert ma.classify(history, now=1170).mode == "RED"


def test_replay_sorts_collapses_duplicates_and_bounds_work(monkeypatch):
    """Last duplicate wins and at most 2000 distinct observations are replayed."""
    history = [_observation(100, cpu_busy_pct=99), _observation(100, cpu_busy_pct=99)]
    assert ma.classify(history, now=100).mode == "YELLOW"
    history.append(_observation(100))
    assert ma.classify(history, now=100).mode == "GREEN"
    history = _history("cpu_busy_pct", [90, 90, 10, 10, 10])
    assert ma.classify(list(reversed(history)), now=150) == ma.classify(history, now=150)
    calls = []
    original = ma._swap_growth

    def _counted(previous, observation):
        calls.append(observation.observed_at)
        return original(previous, observation)

    monkeypatch.setattr(ma, "_swap_growth", _counted)
    ma.classify([_observation(index) for index in range(2500)], now=2499)
    assert len(calls) == 2000
    assert min(calls) == 500


def test_oscillation_guard_checks_each_prefix():
    """Crossing the enter repeatedly cannot clear a held YELLOW above its exit."""
    history = _history("cpu_busy_pct", [56, 50] * 5)
    assert [ma.classify(history[:index], now=200).mode
            for index in range(1, 11)] == ["YELLOW"] * 10


def test_future_observation_is_dropped_and_counted():
    """One future-dated line cannot force NO_FRESH_OBSERVATION; it is ignored and counted."""
    history = _history("cpu_busy_pct", [10] * 5, start=100) + [_observation(10000)]
    reading = ma.classify(history, now=500)
    assert (reading.mode, reading.reasons, reading.future_dropped) == ("GREEN", (), 1)
    assert reading.observed_at == 140
    only_future = ma.classify([_observation(10000), _observation(20000)], now=500)
    assert (only_future.mode, only_future.future_dropped) == ("RED", 2)
    assert only_future.reasons == ("NO_FRESH_OBSERVATION",)
    assert ma.classify([_observation(500)], now=500).future_dropped == 0


def test_gap_resets_exit_streak_but_not_the_hold():
    """A gap beyond stale_after_s restarts the recovery count while RED stays held."""
    calm = _history("cpu_busy_pct", [10, 10], start=100)
    calm += _history("cpu_busy_pct", [10, 10], start=1011)
    assert ma.classify(_held(calm, "cpu_busy_pct_RED"), now=1021).mode == "RED"
    calm += _history("cpu_busy_pct", [10], start=1031)
    assert ma.classify(_held(calm, "cpu_busy_pct_RED"), now=1031).mode == "YELLOW"
    unbroken = _history("cpu_busy_pct", [10] * 4, start=100)
    assert ma.classify(_held(unbroken, "cpu_busy_pct_RED"), now=130).mode == "YELLOW"
    # A gap of exactly stale_after_s is still the same unbroken run.
    edge = _history("cpu_busy_pct", [10, 10], start=100)
    edge += _history("cpu_busy_pct", [10, 10], start=1010)
    assert ma.classify(_held(edge, "cpu_busy_pct_RED"), now=1020).mode == "YELLOW"


def test_gap_resets_the_sustained_enter_streak():
    """Two spikes on either side of a stale gap are not one sustained breach."""
    wide = ma.Thresholds(sustained_window_s=5000)
    spikes = [_observation(100, cpu_busy_pct=90), _observation(1001, cpu_busy_pct=90)]
    assert ma.classify(spikes, wide, now=1001).mode == "YELLOW"
    close = [_observation(100, cpu_busy_pct=90), _observation(400, cpu_busy_pct=90)]
    assert ma.classify(close, wide, now=400).mode == "RED"


def test_sustained_enter_ignores_samples_outside_the_window():
    """Two spikes further apart than the window do not make a sustained breach."""
    narrow = ma.Thresholds(sustained_window_s=100)
    spikes = [_observation(100, cpu_busy_pct=90), _observation(300, cpu_busy_pct=90)]
    assert ma.classify(spikes, narrow, now=300).mode == "YELLOW"


def test_completed_recovery_stays_completed():
    """A calm sample appended later can never bring a completed RED episode back."""
    history = _history("cpu_busy_pct", [90] * 3, start=0)
    history += _history("cpu_busy_pct", [10] * 60, start=180)
    newest = history[-1].observed_at
    assert ma.classify(history, now=newest).mode == "GREEN"
    for moment in (newest + 1800, newest + 86400):
        history.append(_observation(moment))
        assert ma.classify(history, now=moment).mode == "GREEN"


@pytest.mark.parametrize("stale_after_s", [900, 300, 100])
def test_sampling_at_the_advised_cadence_recovers_to_green(stale_after_s):
    """A calm machine sampled exactly every reconsider_after_s after RED reaches GREEN."""
    thresholds = ma.Thresholds(stale_after_s=stale_after_s)
    log = [_observation(1000 + 10 * index, cpu_busy_pct=90) for index in range(3)]
    moment = log[-1].observed_at
    modes = []
    for attempt in range(40):
        log.append(_observation(moment))
        reading = ma.classify(log, thresholds, now=moment)
        modes.append(reading.mode)
        decision = _admit(_task("HEAVY"), reading, thresholds=thresholds, attempt=attempt)
        if decision.verdict == "ADMIT":
            break
        assert decision.reconsider_after_s <= 0.8 * stale_after_s
        moment += decision.reconsider_after_s
    assert modes[-1] == "GREEN" and decision.verdict == "ADMIT"
    assert "RED" in modes and "YELLOW" in modes


def test_advised_wait_is_capped_by_the_freshness_limit():
    """admit never advises a wait above 80 percent of stale_after_s or above 1800 s."""
    reading = _reading("CRITICAL")
    waits = [_admit(reading=reading, attempt=attempt).reconsider_after_s for attempt in range(8)]
    assert waits == [60, 120, 240, 480, 720, 720, 720, 720]
    short = ma.Thresholds(stale_after_s=100)
    waits = [_admit(reading=reading, attempt=a, thresholds=short).reconsider_after_s
             for a in range(3)]
    assert waits == [60, 80, 80]
    wide = ma.Thresholds(stale_after_s=100000)
    assert _admit(reading=reading, attempt=9, thresholds=wide).reconsider_after_s == 1800


def test_mode_does_not_depend_on_now_while_the_newest_is_fresh():
    """Moving the caller's clock inside the freshness limit changes nothing."""
    history = _history("cpu_busy_pct", [90] * 3 + [10] * 4, start=100)
    readings = {ma.classify(history, now=160 + shift) for shift in (0, 1, 300, 900)}
    assert len(readings) == 1
    assert readings.pop().mode == "YELLOW"


def test_stale_newest_keeps_replayed_holds_and_never_lowers_them():
    """A stale newest sample is RED NO_FRESH_OBSERVATION and still carries what was held."""
    history = _history("cpu_busy_pct", [90] * 3, start=0)
    stale = ma.classify(history, now=2000)
    assert stale.mode == "RED"
    assert stale.reasons == ("NO_FRESH_OBSERVATION", "cpu_busy_pct_RED", "cpu_busy_pct_YELLOW")
    assert set(stale.unknowns) == set(ma.METRICS)
    critical = ma.classify(_history("cpu_busy_pct", [99] * 3, start=0), now=5000)
    assert critical.mode == "CRITICAL" and "CPU_CRITICAL" in critical.reasons
    assert ma.classify(_history("cpu_busy_pct", [10] * 3, start=0), now=5000).reasons == (
        "NO_FRESH_OBSERVATION",
    )
    # A fresh calm sample after the gap can never raise the stale reading.
    assert ma.classify(history + [_observation(2000)], now=2000).mode == "RED"
    after_gap = _history("cpu_busy_pct", [99] * 3, start=0) + [_observation(5000)]
    assert ma.classify(after_gap, now=5000).mode == "CRITICAL"


def test_sampling_slower_than_the_freshness_limit_does_not_recover():
    """Uncapped backoff-paced calm samples stall at YELLOW: each long gap restarts the count."""
    log = [_observation(700 + 60 * index, cpu_busy_pct=90) for index in range(3)]
    moment = 1000
    modes = []
    for attempt in range(8):
        log.append(_observation(moment))
        modes.append(ma.classify(log, now=moment).mode)
        moment += ma.backoff(attempt)
    assert modes == ["RED", "RED", "YELLOW", "YELLOW", "YELLOW", "YELLOW", "YELLOW", "YELLOW"]
    assert ma.classify(log, now=log[-1].observed_at).steps_to_recover == 2


@pytest.mark.parametrize("field,values,trace,reason", [
    ("cpu_busy_pct", [99, 99, 99, 75, 60, 60] + [75] * 6, "YCCCCRRRRRRR", "cpu_busy_pct_RED"),
    ("mem_free_pct", [3, 80, 8, 23] + [12] * 6, "CCCRRRRRRR", "MEMORY_RED"),
])
def test_step_down_carries_lower_rule_whose_exit_streak_is_short(field, values, trace, reason):
    """Leaving CRITICAL keeps RED while its own exit has not held for recover_after samples."""
    history = _history(field, values, start=100, step=100)
    assert _modes(history) == trace
    assert reason in ma.classify(history, now=history[-1].observed_at).reasons


def test_escalation_keeps_lower_holds_and_stepping_down_exposes_them():
    """A YELLOW hold survives a RED episode of another signal that has fully recovered."""
    history = _history("cpu_busy_pct", [60, 60, 50, 50], start=100, step=100)
    history += [_observation(500 + 100 * index, cpu_busy_pct=50, gpu_util_pct=80)
                for index in range(2)]
    history += [_observation(700 + 100 * index, cpu_busy_pct=50, gpu_util_pct=20)
                for index in range(8)]
    modes = _modes(history)
    assert modes == "YYYYYRRRYYYYYY"
    reading = ma.classify(history, now=history[-1].observed_at)
    assert reading.reasons == ("cpu_busy_pct_YELLOW",)
    cool = [_observation(1500 + 100 * index, cpu_busy_pct=40) for index in range(3)]
    assert ma.classify(history + cool, now=1700).mode == "GREEN"


def test_recovered_lower_hold_is_released_while_a_higher_one_holds():
    """A lower signal that fully recovered does not re-hold when it drifts back above exit."""
    history = [_observation(100 + 100 * index, cpu_busy_pct=60, gpu_util_pct=80)
               for index in range(2)]
    history += [_observation(300 + 100 * index, cpu_busy_pct=40, gpu_util_pct=80)
                for index in range(4)]
    history += [_observation(700 + 100 * index, cpu_busy_pct=50, gpu_util_pct=20)
                for index in range(8)]
    reading = ma.classify(history, now=history[-1].observed_at)
    assert reading.mode == "GREEN"
    assert reading.reasons == ()


def test_sustained_enter_needs_the_current_sample_to_breach():
    """With recover_after 1 a RED spike pair clears one level per calm sample, no slower."""
    quick = ma.Thresholds(recover_after=1)
    history = _history("cpu_busy_pct", [99, 99] + [10] * 4, start=100)
    assert _modes(history, thresholds=quick) == "YCRYGG"
    assert ma.classify(history[:2], quick, now=110).steps_to_recover == 3
    assert ma.classify(history[:3], quick, now=120).steps_to_recover == 2


@pytest.mark.parametrize("mode,reasons,unknown", [
    ("YELLOW", ("MEM_FREE_UNKNOWN", "MEM_PRESSURE_UNKNOWN"),
     ("mem_free_pct", "mem_pressure_level")),
    ("RED", ("CPU_UNKNOWN_RED", "MEM_FREE_UNKNOWN_RED", "MEM_PRESSURE_UNKNOWN_RED"),
     ("mem_free_pct", "mem_pressure_level", "cpu_busy_pct")),
])
def test_core_unknown_reasons_leave_when_their_condition_is_false(mode, reasons, unknown):
    """An unknown reason needs its enter condition false, not every metric known again."""
    still = [_observation(100 + index * 10, **dict.fromkeys(unknown, ma.UNKNOWN))
             for index in range(6)]
    assert ma.classify(_held(still, *reasons), now=160).mode == mode
    one_known = [_observation(100 + index * 10, mem_pressure_level=ma.UNKNOWN)
                 for index in range(3)]
    expected = "YELLOW" if mode == "RED" else "GREEN"
    assert ma.classify(_held(one_known, *reasons), now=140).mode == expected


def test_one_permanently_unknown_metric_cannot_lock_the_mode():
    """A missing pressure command plus one transient memory outage recovers by itself."""
    permanent = dict(mem_pressure_level=ma.UNKNOWN)
    outage = dict(permanent, mem_free_pct=ma.UNKNOWN)
    history = [_observation(100 + 100 * index, **permanent) for index in range(3)]
    history += [_observation(400, **outage)]
    history += [_observation(500 + 100 * index, **permanent) for index in range(8)]
    assert _modes(history) == "GGGYYYGGGGGG"
    outage = dict(outage, cpu_busy_pct=ma.UNKNOWN)
    history[3] = _observation(400, **outage)
    assert _modes(history) == "GGGRRRYYYGGG"


@pytest.mark.parametrize("seed", range(6))
def test_calm_sample_appended_later_never_raises_the_mode(seed):
    """For any log and any later calm sample, the mode does not get worse."""
    generator = random.Random(seed)
    for _ in range(60):
        thresholds = ma.Thresholds(recover_after=generator.choice([1, 2, 3, 5]))
        history = _random_log(generator)
        newest = _newest(history)
        now = (newest.observed_at if newest else 0) + generator.choice([0, 5, 899, 900, 901, 5000])
        before = ma.classify(history, thresholds, now=now)
        later = newest is not None and now > newest.observed_at
        moment = now + generator.choice([0, 1, 10]) if later else now
        after = ma.classify(history + [_calm_after(newest, moment)], thresholds, now=moment)
        assert ma.MODES.index(after.mode) <= ma.MODES.index(before.mode), (history, now)


@pytest.mark.parametrize("cap", [3, 5, 8, 13])
def test_calm_sample_never_raises_the_mode_at_a_small_replay_cap(monkeypatch, cap):
    """Truncating the replay to the newest few samples cannot make a calm sample raise the mode."""
    monkeypatch.setattr(ma, "MAX_REPLAY", cap)
    generator = random.Random(500 + cap)
    for _ in range(150):
        thresholds = ma.Thresholds(recover_after=generator.choice([1, 2, 3]))
        history = _random_log(generator, generator.randint(cap - 1, cap + 12))
        newest = _newest(history)
        now = newest.observed_at + generator.choice([0, 10, 901])
        before = ma.classify(history, thresholds, now=now)
        moment = now + generator.choice([10, 60, 901])
        after = ma.classify(history + [_calm_after(newest, moment)], thresholds, now=moment)
        assert ma.MODES.index(after.mode) <= ma.MODES.index(before.mode), (history, now)


def test_calm_sample_never_raises_the_mode_at_the_real_replay_cap():
    """Logs at and above MAX_REPLAY keep the property, including a long hold at the cap."""
    generator = random.Random(2000)
    for length in (ma.MAX_REPLAY - 1, ma.MAX_REPLAY, ma.MAX_REPLAY + 1, ma.MAX_REPLAY + 7):
        history = _random_log(generator, length)
        newest = _newest(history)
        before = ma.classify(history, now=newest.observed_at)
        calm = _calm_after(newest, newest.observed_at + 10)
        assert ma.MODES.index(ma.classify(history + [calm], now=calm.observed_at).mode) <= (
            ma.MODES.index(before.mode)
        )
    held = [_observation(10 * index) for index in range(3)]
    held += [_observation(1000 + 10 * index, cpu_busy_pct=75) for index in range(ma.MAX_REPLAY - 3)]
    calm = _observation(held[-1].observed_at + 10)
    assert ma.classify(held, now=held[-1].observed_at).mode == "YELLOW"
    assert ma.classify(held + [calm], now=calm.observed_at).mode == "YELLOW"


@pytest.mark.parametrize("seed", range(6))
def test_steps_to_recover_is_the_exact_number_of_calm_samples(seed):
    """Fewer calm samples than stated stay above GREEN, and that many reach it."""
    generator = random.Random(100 + seed)
    for _ in range(60):
        thresholds = ma.Thresholds(recover_after=generator.choice([1, 2, 3, 5]))
        history = _random_log(generator)
        newest = _newest(history)
        base = newest.observed_at if newest else 0
        now = base + generator.choice([0, 5, 899, 900, 901, 5000])
        reading = ma.classify(history, thresholds, now=now)
        assert (reading.mode == "GREEN") == (reading.steps_to_recover is None)
        if reading.steps_to_recover is None:
            continue
        stale = now - base > thresholds.stale_after_s
        moment = base + (thresholds.stale_after_s + 1 if stale or not newest else 10)
        modes = []
        for _ in range(reading.steps_to_recover):
            newest = _calm_after(newest, moment)
            history = history + [newest]
            modes.append(ma.classify(history, thresholds, now=moment).mode)
            moment += 10
        assert modes[-1] == "GREEN" and "GREEN" not in modes[:-1], (modes, reading)


def test_steps_to_recover_documented_cadence():
    """With the defaults RED needs 6 calm samples and CRITICAL needs 9; GREEN needs none."""
    red = _history("cpu_busy_pct", [90, 90], start=100)
    critical = _history("cpu_busy_pct", [99, 99], start=100)
    assert ma.classify(red, now=110).steps_to_recover == 6
    assert ma.classify(critical, now=110).steps_to_recover == 9
    assert ma.classify(red + _history("cpu_busy_pct", [10], start=120), now=120
                       ).steps_to_recover == 5
    assert ma.classify([_observation()], now=1000).steps_to_recover is None
    assert ma.classify([], now=1000).steps_to_recover == 1
    assert ma.classify(red, now=5000).steps_to_recover == 6
    assert ma.classify(_history("cpu_busy_pct", [10], start=100), now=5000
                       ).steps_to_recover == 1
    doc = " ".join((ma.__doc__ or "").split())
    assert "RED to GREEN needs 6" in doc and "CRITICAL to GREEN needs 9" in doc
    assert f"MAX_REPLAY ({ma.MAX_REPLAY})" in doc


def test_swap_growth_hold_waits_one_more_sample_when_the_swap_figure_is_unknown():
    """The first calm sample cannot show swap growth against an unknown swap figure."""
    history = _history("swap_used_mb", [0, 600, ma.UNKNOWN], start=100)
    assert ma.classify(history, now=120).steps_to_recover == 7
    known = _history("swap_used_mb", [0, 600, 600], start=100)
    assert ma.classify(known, now=120).steps_to_recover == 5


def test_empty_level_after_step_down_needs_its_own_window():
    """CRITICAL from one pressure sample still takes 3 + 3 + 3 calm samples to clear."""
    history = _history("mem_pressure_level", ["CRITICAL"] + ["NORMAL"] * 12)
    assert _modes(history) == "CCCRRRYYYGGGG"


def test_every_entered_reason_is_held_not_only_the_highest():
    """Free memory at 3% enters YELLOW, RED and CRITICAL; YELLOW outlasts the others at 22%."""
    history = _history("mem_free_pct", [3] + [22] * 12)
    assert _modes(history) == "CCCRRRYYYYYYY"
    reading = ma.classify(history, now=history[-1].observed_at)
    assert reading.reasons == ("MEMORY_YELLOW",)


def test_lower_hold_survives_two_step_downs():
    """A YELLOW hold set before a CRITICAL episode is still held after RED and YELLOW steps."""
    history = [_observation(100, cpu_busy_pct=60), _observation(110, cpu_busy_pct=60),
               _observation(120, cpu_busy_pct=50, thermal="THROTTLED")]
    history += [_observation(130 + 10 * index, cpu_busy_pct=50) for index in range(10)]
    assert _modes(history) == "YYCCCRRRYYYYY"
    reading = ma.classify(history, now=history[-1].observed_at)
    assert reading.reasons == ("cpu_busy_pct_YELLOW",)


def test_step_down_holds_a_rule_released_early_that_slipped_back():
    """A signal released RED early while another kept CRITICAL held is RED again if it slipped."""
    history = [_observation(100, mem_free_pct=3, thermal="THROTTLED")]
    history += [_observation(110 + 10 * index, thermal="THROTTLED") for index in range(3)]
    history += [_observation(140 + 10 * index, mem_free_pct=12) for index in range(10)]
    assert _modes(history) == "CCCCCCRRRRRRRR"
    reading = ma.classify(history, now=history[-1].observed_at)
    assert reading.mode == "RED" and "MEMORY_RED" in reading.reasons


def test_replay_has_no_previous_reading_to_seed_it():
    """The whole log is replayed, so there is no way to hand classify a prior verdict."""
    assert "previous" not in inspect.signature(ma.classify).parameters
    with pytest.raises(TypeError):
        ma.classify([_observation()], now=1000, previous=_reading("RED"))


@pytest.mark.parametrize("reason,changes", [
    ("MEM_PRESSURE_WARN", {"mem_pressure_level": "WARN"}),
    ("THERMAL_WARNING", {"thermal": "WARNING"}),
    ("POWER", {"low_power_mode": True}),
    ("LOW_BATTERY", {"on_battery": True, "battery_pct": 21}),
    ("MEM_FREE_UNKNOWN", {"mem_free_pct": ma.UNKNOWN, "mem_pressure_level": ma.UNKNOWN}),
    ("MEM_PRESSURE_UNKNOWN", {"mem_free_pct": ma.UNKNOWN, "mem_pressure_level": ma.UNKNOWN}),
])
def test_non_numeric_recovery_predicates_hold_specific_signal(reason, changes):
    """Known CPU cannot clear missing memory, power or a remaining warning."""
    level = ma.RECOVERY_RULES[reason].level
    history = [_observation(100 + index * 10, **changes) for index in range(4)]
    assert ma.classify(_held(history, reason), now=150).mode == ma.MODES[level]


def test_low_battery_enter_exit_and_ac_exception():
    """Low battery requires the five-point margin unless AC is attached."""
    low = _observation(on_battery=True, battery_pct=19)
    assert ma.classify([low], now=1000).mode == "RED"
    recovery = [_observation(100 + index * 10, on_battery=True, battery_pct=25)
                for index in range(3)]
    assert ma.classify(_held(recovery, "LOW_BATTERY"), now=140).mode == "YELLOW"
    recovery = [_observation(100 + index * 10, battery_pct=ma.UNKNOWN) for index in range(3)]
    assert ma.classify(_held(recovery, "LOW_BATTERY"), now=140).mode == "YELLOW"


def test_swap_exit_checks_growth_through_recovery_window():
    """Known but still growing swap cannot clear a held swap RED."""
    history = _history("swap_used_mb", [0, 600, 1200, 1800, 2400])
    assert ma.classify(history, now=150).mode == "RED"
    calm = _history("swap_used_mb", [2400, 2400, 2400], start=150)
    assert ma.classify(history + calm[:2], now=170).mode == "RED"
    assert ma.classify(history + calm, now=170).mode == "YELLOW"


def test_emitted_vocabulary_is_closed_and_has_unique_signal_level_pairs():
    """Exercise actual emitters and verify that each emitted reason has one exit."""
    emitted = set(ma.classify([], now=1000).reasons)
    cases = [
        ("cpu_busy_pct", [60, 90, 99]), ("gpu_util_pct", [50, 80]),
        ("disk_mb_s", [300, 650]), ("mem_free_pct", [19, 9, 3]),
        ("mem_pressure_level", ["WARN", "CRITICAL"]),
        ("thermal", ["WARNING", "THROTTLED"]), ("swap_used_mb", [600, 2200]),
        ("on_battery", [True]), ("cpu_busy_pct", [ma.UNKNOWN]),
    ]
    for field, values in cases:
        for value in values:
            history = _history(field, [0, value, value]) if field == "swap_used_mb" else (
                _history(field, [value, value])
            )
            emitted.update(ma.classify(history, now=130).reasons)
    for observation in (
        _observation(mem_free_pct=ma.UNKNOWN, mem_pressure_level=ma.UNKNOWN),
        ma.MachineObservation(1000, "recorded", "darwin"),
        _observation(on_battery=True, battery_pct=10),
    ):
        emitted.update(ma.classify([observation], now=1000).reasons)
    assert emitted == set(ma.RECOVERY_RULES)
    pairs = [(rule.signal, rule.level) for rule in ma.RECOVERY_RULES.values()]
    assert len(pairs) == len(set(pairs))


@pytest.mark.parametrize("text,expected", [
    (NOMINAL, "NOMINAL"),
    ("Thermal Warning Level = 0\nPerformance Warning Level = 0", "NOMINAL"),
    ("Thermal Warning Level = 1\nPerformance Warning Level = 0", "WARNING"),
    ("Thermal Warning Level = 0\nPerformance Warning Level = 2", "WARNING"),
    ("CPU_Speed_Limit = 70", "THROTTLED"),
    ("Thermal Warning Level = 0", ma.UNKNOWN),
    ("CPU_Speed_Limit = 100", ma.UNKNOWN),
    (".", ma.UNKNOWN),
])
def test_exact_thermal_literals(text, expected):
    """The actual pmset forms, including both nominal lines, determine thermal."""
    assert ma.parse_thermal(text) == expected


@pytest.mark.parametrize("key", ["powermode", "lowpowermode"])
@pytest.mark.parametrize("value,expected", [(0, False), (1, True), (2, False), (3, ma.UNKNOWN)])
def test_low_power_spellings_and_values(key, value, expected):
    """Both keys accept only documented power modes."""
    assert ma.parse_low(f" {key} {value}\n") == expected


def test_recorded_collector_and_fixture_figures_agree(monkeypatch):
    """Recorded parser figures, including both disks, agree with the fixture."""
    monkeypatch.setattr(ma.sys, "platform", "darwin")

    def _clock():
        return 1000

    observation = ma.observe(run=_recorded_runner, clock=_clock)
    assert observation.cpu_busy_pct == pytest.approx(51.65)
    assert observation.disk_mb_s == pytest.approx(58.48)
    assert observation.mem_free_pct == 85
    assert observation.gpu_util_pct == 56
    assert observation.cpu_count == 10
    assert observation.physical_mem_mb == 65536
    assert observation.load_avg_1m == 8.68
    assert observation.swap_used_mb == 0
    assert observation.on_battery is False and observation.battery_pct == 80
    assert observation.low_power_mode is False and observation.thermal == "NOMINAL"
    assert ma.classify([replace(observation, observed_at=990), observation], now=1000).mode == (
        "YELLOW"
    )


@pytest.mark.parametrize("garbage", ["", ".", "headers only", None, {}, "9" * 6000])
def test_parsers_return_unknown_on_garbage(garbage):
    """Malformed command text never raises or invents a metric."""
    for name, parser in ma.PARSERS.items():
        expected = (ma.UNKNOWN, ma.UNKNOWN) if name == "battery" else ma.UNKNOWN
        assert parser(garbage) == expected


def test_parser_variants_and_ranges():
    """Valid unit variants parse and impossible percentages stay unknown."""
    assert ma.parse_swap("used = 1.5G") == 1536
    assert ma.parse_gpu('"Device Utilization %"=3\n"Device Utilization %"=82') == 82
    assert ma.parse_gpu('"Renderer Utilization %"=20') == ma.UNKNOWN
    assert ma.parse_mem("System-wide memory free percentage: 101%") == ma.UNKNOWN
    assert ma.parse_battery("Battery Power\n19%") == (True, 19)
    assert ma.parse_battery("AC Power\n101%") == (False, ma.UNKNOWN)
    assert ma.parse_disk("KB/t tps MB/s\n") == ma.UNKNOWN


def test_collector_empty_failure_and_unsupported_platform(monkeypatch):
    """Empty output and command failures stay per-metric UNKNOWN."""
    monkeypatch.setattr(ma.sys, "platform", "darwin")

    def _empty(argv, timeout):
        return 0, ""

    def _failed(argv, timeout):
        return 1, ""

    for runner in (_empty, _failed):
        observation = ma.observe(run=runner)
        assert all(getattr(observation, name) == ma.UNKNOWN for name in ma.METRICS)
    monkeypatch.setattr(ma.sys, "platform", "other")
    observation = ma.observe(run=_recorded_runner)
    assert all(getattr(observation, name) == ma.UNKNOWN for name in ma.METRICS)


def test_runner_allowlist_minimal_environment_and_replacement_decoding(monkeypatch):
    """Only allowlisted binaries run without a shell and with replacement decoding."""
    calls = []

    def _completed(argv, **options):
        calls.append((argv, options))
        return SimpleNamespace(returncode=0, stdout="unavailable\ufffd")

    monkeypatch.setattr(ma.subprocess, "run", _completed)
    assert ma._runner(["unlisted"], 3) == (None, "")
    assert calls == []
    for path, arguments in ma.COMMANDS.values():
        ma._runner([path, *arguments], 3)
    assert len(calls) == len(ma.COMMANDS)
    for argv, options in calls:
        assert argv[0] in {value[0] for value in ma.COMMANDS.values()}
        assert options["shell"] is False
        assert options["errors"] == "replace"
        assert options["timeout"] == 3 and options["stdin"] == subprocess.DEVNULL
        assert options["env"] == {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LC_ALL": "C"}


@pytest.mark.parametrize("failure", [OSError(), subprocess.TimeoutExpired("command", 3)])
def test_runner_command_failures_are_unknown(monkeypatch, failure):
    """Missing binaries and timeouts do not escape the default runner or look like exit codes."""
    def _failed(*arguments, **options):
        raise failure

    monkeypatch.setattr(ma.subprocess, "run", _failed)
    assert ma._runner(["/usr/bin/top"], 3) == (None, "")


def _ps(status, text):
    """Build a runner that answers like ps: status 1 and no output when no PID exists."""
    def _run(argv, timeout):
        return status, text

    return _run


def test_measure_only_recorded_pids_and_detect_exit_and_reuse(monkeypatch):
    """Explicit ps selection reports figures, exited workloads and reused PIDs separately."""
    def _clock():
        return 1000

    monkeypatch.setattr(ma.time, "time", _clock)
    workloads = [ma.Workload("active", "LIGHT", (12, 13), started_at=900)]
    calls = []

    def _running(argv, timeout):
        calls.append((argv, timeout))
        return 0, "12 50.0 1024 01:40\n13 25.0 2048 01:40\n"

    assert ma.measure_workloads(workloads, run=_running) == {
        "active": {"cpu_cores": 0.75, "rss_mb": 3}
    }
    assert calls == [(["/bin/ps", "-o", "pid=,pcpu=,rss=,etime=", "-p", "12,13"], 3)]
    # Real ps exits 1 with no output when none of the requested PIDs exist.
    assert ma.measure_workloads(workloads, run=_ps(1, "")) == {"active": "EXITED_OUTCOME_UNKNOWN"}
    reused = _ps(0, "12 50.0 1024 00:10\n13 25.0 2048 00:10\n")
    assert ma.measure_workloads(workloads, run=reused) == {"active": "EXITED_OUTCOME_UNKNOWN"}
    assert ma._elapsed("2-01:02:03") == 176523
    assert ma._elapsed("garbage") == ma.UNKNOWN


def test_measure_failures_of_ps_itself_are_unknown_not_exited(monkeypatch):
    """A runner failure, odd exit status or unreadable output never reads as a gone PID."""
    def _clock():
        return 1000

    def _raising(argv, timeout):
        raise OSError("no ps")

    monkeypatch.setattr(ma.time, "time", _clock)
    workloads = [ma.Workload("active", "LIGHT", (12,), started_at=900)]
    for run in (_ps(None, ""), _raising, _ps(2, ""), _ps(1, "12 1.0 10 01:40\n"), _ps(0, ""),
                _ps(0, "garbage\n"), _ps(0, "12 x 10 01:40\n"),
                _ps(0, "12 1.0 10 01:40\ngarbage line here\n"),
                _ps(0, "12 1.0 10 01:40\n13 x 10 01:40\n")):
        assert ma.measure_workloads(workloads, run=run) == {"active": ma.UNKNOWN}


def test_workload_without_recorded_pids_is_unknown_never_exited(monkeypatch):
    """No recorded PID is no evidence of exit, so its capacity is never released."""
    def _clock():
        return 1000

    def _never_called(argv, timeout):
        raise AssertionError("ps must not run without PIDs")

    monkeypatch.setattr(ma.time, "time", _clock)
    bare = ma.Workload("bare", "HEAVY", (), started_at=900)
    assert ma.measure_workloads([bare], run=_never_called) == {"bare": ma.UNKNOWN}
    alive = ma.Workload("alive", "LIGHT", (12,), started_at=900)
    together = ma.measure_workloads([bare, alive], run=_ps(0, "12 50.0 1024 01:40\n"))
    assert together == {"bare": ma.UNKNOWN, "alive": {"cpu_cores": 0.5, "rss_mb": 1}}
    all_gone = ma.measure_workloads([bare, alive], run=_ps(1, ""))
    assert all_gone == {"bare": ma.UNKNOWN, "alive": "EXITED_OUTCOME_UNKNOWN"}


def test_custom_runner_failure_status_gives_unknown_for_ps(monkeypatch):
    """A runner that reports its own failure is never read as ps saying the PIDs are gone."""
    def _clock():
        return 1000

    monkeypatch.setattr(ma.time, "time", _clock)
    workloads = [ma.Workload("active", "LIGHT", (12,), started_at=900)]
    result = ma.measure_workloads(workloads, run=_ps(ma.RUNNER_FAILED, ""))
    assert result == {"active": ma.UNKNOWN}
    assert ma.RUNNER_FAILED is None
    for function in (ma.observe, ma.measure_workloads):
        assert "RUNNER_FAILED" in function.__doc__


def test_workload_started_at_is_required():
    """A workload cannot silently claim a launch at the epoch."""
    with pytest.raises(TypeError):
        ma.Workload("active", "LIGHT", (12,))


def test_measure_one_live_and_one_gone_pid(monkeypatch):
    """Live figures survive a gone PID, in one workload (PARTIAL) and across workloads."""
    def _clock():
        return 1000

    monkeypatch.setattr(ma.time, "time", _clock)
    live = _ps(0, "12 50.0 2048 01:40\n")
    mixed = ma.Workload("mixed", "NORMAL", (12, 13), started_at=900)
    assert ma.measure_workloads([mixed], run=live) == {
        "mixed": {"cpu_cores": 0.5, "rss_mb": 2, "state": "PARTIAL", "gone_pids": [13]}
    }
    separate = [ma.Workload("alive", "NORMAL", (12,), started_at=900),
                ma.Workload("gone", "NORMAL", (13,), started_at=900)]
    assert ma.measure_workloads(separate, run=live) == {
        "alive": {"cpu_cores": 0.5, "rss_mb": 2}, "gone": "EXITED_OUTCOME_UNKNOWN",
    }
    # A reused PID is another process, so it counts as gone rather than as live figures.
    reused = _ps(0, "12 50.0 2048 01:40\n13 25.0 1024 00:10\n")
    assert ma.measure_workloads([mixed], run=reused)["mixed"]["gone_pids"] == [13]


def test_collector_treats_runner_failure_as_unavailable(monkeypatch):
    """A runner that cannot run a command is reported per metric, never as an empty success."""
    monkeypatch.setattr(ma.sys, "platform", "darwin")
    observation = ma.observe(run=_ps(None, ""))
    assert len(observation.notes) == len(ma.COMMANDS) + 1
    assert observation.notes[0].startswith("storage volume: ")
    assert all(getattr(observation, name) == ma.UNKNOWN for name in ma.METRICS)


def test_log_counts_all_decoding_failures_and_append_keeps_every_sample(tmp_path):
    """Truncation, encoding, huge integers and nesting are _counted without a crash."""
    path = tmp_path / "log.jsonl"
    for moment in (1000, 1000, 1001):
        assert ma.append_observation(path, _observation(moment)) is True
    observations, skipped = ma.read_log(path)
    assert [item.observed_at for item in observations] == [1000, 1000, 1001]
    assert skipped == 0
    invalid = [b'{"truncated":', b"\xff", b"9" * 6000,
               b"[" * 20000 + b"]" * 20000,
               json.dumps({**asdict(_observation()), "observed_at": 10 ** 400}).encode()]
    with path.open("ab") as handle:
        handle.write(b"\n".join(invalid) + b"\n")
    observations, skipped = ma.read_log(path)
    assert len(observations) == 3 and skipped == len(invalid)


@pytest.mark.parametrize("field,value", [
    ("cpu_busy_pct", 101), ("mem_free_pct", -1), ("gpu_util_pct", 101),
    ("battery_pct", -1), ("cpu_count", -1), ("swap_used_mb", -1),
    ("disk_mb_s", -1), ("physical_mem_mb", -1), ("thermal", "HOT"),
    ("on_battery", 0), ("mem_pressure_level", "odd"), ("cpu_busy_pct", "abc"),
])
def test_observation_schema_refuses_invalid_metrics(field, value):
    """Records cannot introduce invalid enums, ranges or numeric strings."""
    with pytest.raises(ma.IntegrityError):
        ma.observation_from({**asdict(_observation()), field: value})


@pytest.mark.parametrize("changes", [
    {"cpu_yellow_exit": 55}, {"cpu_red_exit": 80}, {"cpu_critical": 70},
    {"gpu_red": 30}, {"gpu_yellow_exit": 50}, {"mem_red_exit": 9},
    {"mem_critical": 11}, {"disk_red_exit": 700}, {"swap_critical": 400},
    {"recover_after": 0}, {"recover_after": 1.5}, {"cpu_yellow": 101},
    {"stale_after_s": -1}, {"battery_red_pct": 101},
])
def test_threshold_safe_sides_and_ordering(changes):
    """Unsafe exits, reversed levels and invalid units refuse early."""
    with pytest.raises(ma.IntegrityError):
        ma.Thresholds(**changes)


@pytest.mark.parametrize("bad_date", ["20261027", "2026-W44-1", "2026-02-30", "2026-10-27x"])
def test_date_policy_requires_full_calendar_date(bad_date):
    """Compact, week, invalid and suffixed dates cannot bypass the date gate."""
    with pytest.raises(ma.IntegrityError):
        ma.date_policy_from({"rules": [{"from": bad_date, "classes": list(ma.CLASSES)}]})


def test_date_policy_duplicate_refusal_and_parsed_sorting():
    """Duplicate dates refuse and reversed input order still applies chronologically."""
    with pytest.raises(ma.IntegrityError):
        ma.date_policy_from({"rules": POLICY_DATA["rules"] * 2})
    policy = ma.date_policy_from({"rules": list(reversed(POLICY_DATA["rules"]))})
    assert _admit(_task("NORMAL"), date_policy=policy).verdict == "ADMIT"


def test_date_boundary_zone_wait_and_gate_order():
    """Rome midnight, dependencies and authorization decide in the contracted order."""
    before = datetime(2026, 10, 27, 23, 59, tzinfo=ZoneInfo("Europe/Rome"))
    after = datetime(2026, 10, 28, 0, 0, tzinfo=ZoneInfo("Europe/Rome"))
    assert before.utcoffset().total_seconds() == after.utcoffset().total_seconds() == 3600
    normal = _task("NORMAL", depends_on=("prerequisite",))
    decision = _admit(normal, now=before.timestamp())
    assert (decision.verdict, decision.reason_class, decision.reconsider_after_s) == (
        "DEFER", "DATE_POLICY", 60
    )
    assert _admit(normal, now=after.timestamp()).reason_class == "DEPENDENCY"
    assert _admit(normal, now=after.timestamp(), done={"prerequisite"}).verdict == "ADMIT"
    denied = replace(normal, authorization="NOT_AUTHORIZED")
    assert _admit(denied, now=before.timestamp()).reason_class == "AUTHORIZATION"
    assert _admit(denied).verdict == "REFUSE"
    very_early = datetime(2026, 10, 26, 12, tzinfo=ZoneInfo("Europe/Rome")).timestamp()
    assert _admit(now=very_early).reason_class == "DATE_POLICY"


@pytest.mark.parametrize("bad", [
    "2026-10-30T14", "2026-10-30 14:00", "2026-10-30T24:00", "2026-10-30T14:00:00",
    "2026-10-30T14:00Z"])
def test_date_policy_rejects_invalid_local_date_times(bad):
    """Refuse date-times that are not exactly YYYY-MM-DDTHH:MM local time."""
    with pytest.raises(ma.IntegrityError):
        ma.date_policy_from({"rules": [{"from": bad, "classes": ["HEAVY"]}]})


def test_date_time_boundary_and_mixed_rules():
    """Deny HEAVY one second before a timestamped rule and admit it at the instant."""
    from zoneinfo import ZoneInfo
    policy = ma.date_policy_from({"rules": [
        {"from": "2026-10-30T14:00", "classes": ["HEAVY"]},
        {"from": "2026-10-29", "classes": ["NORMAL"]},
        {"from": "2026-10-27", "classes": ["LIGHT"]}], "zone": "Europe/Rome"})
    before = datetime(2026, 10, 30, 13, 59, 59, tzinfo=ZoneInfo("Europe/Rome")).timestamp()
    at = datetime(2026, 10, 30, 14, 0, tzinfo=ZoneInfo("Europe/Rome")).timestamp()
    denied = _admit(_task("HEAVY"), now=before, date_policy=policy)
    assert denied.reason_class == "DATE_POLICY" and denied.reconsider_after_s == 1
    assert _admit(_task("HEAVY"), now=at, date_policy=policy).verdict == "ADMIT"


def test_date_policy_rejects_dst_gap_and_uses_first_overlap():
    """Refuse a timestamp in a DST gap and resolve an overlap to its first occurrence."""
    from datetime import timezone
    with pytest.raises(ma.IntegrityError):
        ma.date_policy_from({"rules": [{"from": "2026-03-29T02:30", "classes": ["LIGHT"]}]})
    policy = ma.date_policy_from({"rules": [{"from": "2026-10-25T02:30", "classes": ["LIGHT"]}]})
    moment = ma._policy_rules(policy.rules, policy.zone)[0][0].timestamp()
    assert datetime.fromtimestamp(moment, timezone.utc).isoformat() == "2026-10-25T00:30:00+00:00"


def test_date_only_gap_resolves_to_first_existing_minute():
    """Resolve Santiago's skipped midnight to the first valid local instant."""
    from zoneinfo import ZoneInfo
    policy = ma.date_policy_from({"zone": "America/Santiago", "rules": [
        {"from": "2026-09-06", "classes": ["LIGHT"]}]})
    moment = ma._policy_rules(policy.rules, policy.zone)[0][0]
    local = moment.astimezone(ZoneInfo("America/Santiago"))
    assert local.isoformat() == "2026-09-06T01:00:00-03:00"


@pytest.mark.parametrize("value", ["0001-01-01", "9999-12-31T23:59"])
def test_extreme_dates_are_integrity_errors(value):
    """Reject dates whose timestamp cannot be represented safely."""
    with pytest.raises(ma.IntegrityError):
        ma.date_policy_from({"zone": "Europe/Rome", "rules": [
            {"from": value, "classes": ["LIGHT"]}]})


def test_founder_date_policy_fixture():
    """Exercise the founder's dated policy without external fixture files."""
    data = {"zone": "Europe/Rome", "rules": [
        {"from": "2026-10-27", "classes": ["LIGHT"]},
        {"from": "2026-10-29", "classes": ["LIGHT", "NORMAL"]},
        {"from": "2026-10-30T14:00", "classes": ["LIGHT", "NORMAL", "HEAVY"]},
    ]}
    policy = ma.date_policy_from(data)
    assert [(rule["from"], rule["classes"]) for rule in policy.rules] == [
        ("2026-10-27", ["LIGHT"]), ("2026-10-29", ["LIGHT", "NORMAL"]),
        ("2026-10-30T14:00", ["LIGHT", "NORMAL", "HEAVY"])]

    from zoneinfo import ZoneInfo
    before = datetime(2026, 10, 30, 13, 59, 59, tzinfo=ZoneInfo("Europe/Rome")).timestamp()
    at = datetime(2026, 10, 30, 14, 0, tzinfo=ZoneInfo("Europe/Rome")).timestamp()
    assert not ma._date_allows(policy, "HEAVY", before)[0]
    assert ma._date_allows(policy, "HEAVY", at)[0]


@pytest.mark.parametrize("mode", ["GREEN", "YELLOW", "RED", "CRITICAL"])
def test_remote_inference_and_separate_local_test(mode):
    """Remote inference admits below CRITICAL while its local test faces mode rules."""
    remote = _task("NORMAL", local_execution=False)
    reading = _reading(mode)
    assert _admit(remote, reading).verdict == ("DEFER" if mode == "CRITICAL" else "ADMIT")
    local = replace(remote, local_execution=True)
    assert _admit(local, reading).verdict == ("DEFER" if mode in ("RED", "CRITICAL") else "ADMIT")


def test_critical_defers_every_local_task_and_advises_checkpoint_only():
    """CRITICAL returns checkpoint advice, never a termination instruction."""
    active = [{"task_id": "foreground", "resource_class": "LIGHT", "checkpointable": True}]
    for resource_class in ma.CLASSES:
        decision = _admit(_task(resource_class), _reading("CRITICAL"), active)
        assert decision.verdict == "DEFER"
        assert decision.advice == ("foreground: checkpoint at its safe stop",)
        assert "kill" not in " ".join(decision.advice).lower()


@pytest.mark.parametrize("peaks,expected", [
    ({}, "ADMIT"), ({"peak_cpu_cores": 0.26}, "DEFER"),
    ({"peak_rss_mb": 513}, "DEFER"), ({"peak_cpu_cores": ma.UNKNOWN}, "DEFER"),
])
def test_red_negligible_bounds_and_advice_on_every_return(peaks, expected):
    """RED retains advice for admitted negligible work and every refusal path."""
    active = [
        {"task_id": "paused", "resource_class": "NORMAL", "checkpointable": True},
        {"task_id": "finishing", "resource_class": "HEAVY", "checkpointable": False},
    ]
    decision = _admit(_task(**peaks), _reading("RED"), active)
    assert decision.verdict == expected
    assert decision.advice == (
        "paused: checkpoint and pause at its safe stop",
        "finishing: let it finish; start nothing new",
    )
    gpu = _admit(_task(gpu_demand=True), _reading("RED", gpu_util_pct=ma.UNKNOWN), active)
    assert gpu.reason_class == "GPU_CONTENTION" and gpu.advice == decision.advice
    unauthorized = _admit(_task(authorization="NOT_AUTHORIZED"), _reading("RED"), active)
    assert unauthorized.advice == decision.advice


def test_paused_tasks_resume_after_required_recovery():
    """Coordinator safe-stop advice precedes a NORMAL task's later readmission."""
    paused = ma.classify(_history("cpu_busy_pct", [90] * 3), now=120)
    active = [{"task_id": "foreground", "resource_class": "NORMAL", "checkpointable": True}]
    assert paused.mode == "RED" and _admit(_task("NORMAL"), paused, active).advice
    calm = _history("cpu_busy_pct", [10] * 6, start=130)
    recovered = ma.classify(_history("cpu_busy_pct", [90] * 3) + calm, now=180)
    assert recovered.mode == "GREEN"
    assert _admit(_task("NORMAL"), recovered).verdict == "ADMIT"


def test_yellow_heavy_and_only_one_normal():
    """YELLOW defers HEAVY and additional NORMAL work, naming the foreground task."""
    assert _admit(_task("HEAVY"), _reading("YELLOW")).verdict == "DEFER"
    assert _admit(_task("NORMAL"), _reading("YELLOW")).verdict == "ADMIT"
    active = [{"task_id": "foreground", "resource_class": "NORMAL"}]
    decision = _admit(_task("NORMAL"), _reading("YELLOW"), active)
    assert decision.verdict == "DEFER" and "foreground" in decision.why


@pytest.mark.parametrize("utilization", [ma.UNKNOWN, 40, 90])
def test_gpu_contention_unknown_and_threshold(utilization):
    """GPU demand defers at the shared yellow threshold and on missing evidence."""
    reading = _reading(gpu_util_pct=utilization)
    decision = _admit(_task(gpu_demand=True), reading)
    assert (decision.verdict, decision.reason_class) == ("DEFER", "GPU_CONTENTION")
    assert _admit(_task(gpu_demand=True), _reading(gpu_util_pct=39)).verdict == "ADMIT"
    custom = ma.Thresholds(gpu_yellow=35)
    assert _admit(_task(gpu_demand=True), _reading(gpu_util_pct=36), thresholds=custom).verdict == (
        "DEFER"
    )


@pytest.mark.parametrize("changes", [
    {"thermal": ma.UNKNOWN}, {"thermal": "WARNING"}, {"cpu_count": ma.UNKNOWN},
    {"physical_mem_mb": ma.UNKNOWN},
])
def test_heavy_requires_known_machine_capacity_and_nominal_thermal(changes):
    """HEAVY cannot use explicit budgets to bypass missing machine evidence."""
    decision = _admit(_task("HEAVY"), _reading(**changes),
                      budgets={"cpu_cores": 100, "rss_mb": 100000})
    assert (decision.verdict, decision.reason_class) == ("DEFER", "RESOURCE_BUDGET")


@pytest.mark.parametrize("peaks", [
    {"peak_cpu_cores": ma.UNKNOWN}, {"peak_rss_mb": ma.UNKNOWN},
    {"peak_cpu_cores": 5.1}, {"peak_rss_mb": 32769},
])
def test_heavy_unknown_peaks_and_default_budget_overflow(peaks):
    """Unknown task peaks and either half-machine budget overflow defer HEAVY."""
    decision = _admit(_task("HEAVY", **peaks))
    assert (decision.verdict, decision.reason_class) == ("DEFER", "RESOURCE_BUDGET")
    assert _admit(_task("HEAVY", peak_cpu_cores=5, peak_rss_mb=32768)).verdict == "ADMIT"


@pytest.mark.parametrize("figures", [
    {"cpu_cores": 0.6, "peak_cpu_cores": 0.1},
    {"cpu_cores": ma.UNKNOWN, "peak_cpu_cores": 0.6},
    {"rss_mb": 1100}, {"rss_mb": ma.UNKNOWN, "peak_rss_mb": 1100},
])
def test_light_aggregation_measured_then_declared_and_named(figures):
    """Measured or declared LIGHT demand aggregates by CPU or RSS and names its members."""
    active = [{"task_id": name, "resource_class": "LIGHT", **figures}
              for name in ("first", "second")]
    decision = _admit(_task("NORMAL"), _reading("YELLOW"), active)
    assert decision.verdict == "DEFER"
    assert "first" in decision.why and "second" in decision.why


def test_unknown_workload_fallbacks_apply_to_aggregation_and_heavy_budget():
    """Unknown workloads count 0.25 cores and 512 MB in both admission calculations."""
    active = [{"task_id": str(index), "resource_class": "LIGHT"} for index in range(5)]
    assert _admit(_task("NORMAL"), _reading("YELLOW"), active).verdict == "DEFER"
    decision = _admit(_task("HEAVY", peak_cpu_cores=4), active=active)
    assert decision.reason_class == "RESOURCE_BUDGET" and decision.verdict == "DEFER"
    assert _admit(_task("HEAVY"), active=active).verdict == "ADMIT"


@pytest.mark.parametrize("resource_class", [None, "GIANT"])
def test_unknown_active_classes_are_heavy_without_mutation(resource_class):
    """Library and reader normalize missing classes and retain the workload name."""
    original = {"task_id": "foreground"}
    if resource_class is not None:
        original["resource_class"] = resource_class
    snapshot = dict(original)
    copied = ma.active_from([original])
    assert original == snapshot
    assert copied[0]["resource_class"] == "HEAVY"
    for active in ([original], copied):
        decision = _admit(_task("NORMAL"), _reading("YELLOW"), active)
        assert decision.verdict == "DEFER" and "foreground" in decision.why
        decision = _admit(reading=_reading("RED"), active=active)
        assert decision.advice == (
            "foreground: let it finish; start nothing new", COERCED_NOTE,
        )


@pytest.mark.parametrize("mode", ma.MODES)
@pytest.mark.parametrize("copied", [False, True])
def test_unknown_class_workload_is_named_in_every_mode(mode, copied):
    """An assumed-HEAVY workload is always named, also after the reader copied it."""
    active = [{"task_id": "foreground"}]
    if copied:
        active = ma.active_from(active)
    decision = _admit(_task(), _reading(mode), active)
    assert COERCED_NOTE in decision.advice


def test_declared_class_workload_is_not_flagged_as_assumed():
    """Only a missing or unknown class is announced, and a declared class survives copying."""
    active = ma.active_from([{"task_id": "foreground", "resource_class": "NORMAL"}])
    assert "class_coerced" not in active[0]
    assert _admit(_task(), _reading("GREEN"), active).advice == ()


def test_unknown_class_workload_without_figures_consumes_the_heavy_budget():
    """No HEAVY starts beside a HEAVY workload of unknown size, assumed or declared."""
    for active in ([{"task_id": "foreground"}], ma.active_from([{"task_id": "foreground"}])):
        decision = _admit(_task("HEAVY", peak_cpu_cores=0, peak_rss_mb=0), active=active)
        assert (decision.verdict, decision.reason_class) == ("DEFER", "RESOURCE_BUDGET")
        assert "foreground" in decision.why
    measured = [{"task_id": "foreground", "cpu_cores": 1, "rss_mb": 100}]
    assert _admit(_task("HEAVY"), active=measured).verdict == "ADMIT"
    partial = [{"task_id": "foreground", "cpu_cores": 1}]
    assert _admit(_task("HEAVY"), active=partial).verdict == "DEFER"
    declared = [{"task_id": "foreground", "resource_class": "HEAVY"}]
    decision = _admit(_task("HEAVY", peak_cpu_cores=0, peak_rss_mb=0), active=declared)
    assert (decision.verdict, decision.reason_class) == ("DEFER", "RESOURCE_BUDGET")
    assert "foreground" in decision.why
    declared_figures = [{"task_id": "foreground", "resource_class": "HEAVY",
                         "peak_cpu_cores": 1, "peak_rss_mb": 100}]
    assert _admit(_task("HEAVY"), active=declared_figures).verdict == "ADMIT"
    for resource_class in ("LIGHT", "NORMAL"):
        # Smaller classes without figures keep the 0.25 core / 512 MB fallback.
        small = [{"task_id": "foreground", "resource_class": resource_class}]
        assert _admit(_task("HEAVY"), active=small).verdict == "ADMIT"


def test_swap_shrinkage_is_not_growth():
    """Swap that falls by a large amount is relief, never growth that raises the mode."""
    history = _history("swap_used_mb", [2400, 0, 0])
    assert ma.classify(history, now=120).mode == "GREEN"


@pytest.mark.parametrize("figures,expected", [
    ({"cpu_cores": 0.5}, "ADMIT"), ({"cpu_cores": 0.51}, "DEFER"),
    ({"rss_mb": 1024}, "ADMIT"), ({"rss_mb": 1025}, "DEFER"),
])
def test_light_aggregation_boundary_is_exclusive(figures, expected):
    """Exactly the combined LIGHT limit is still LIGHT; any excess counts as one NORMAL."""
    active = [{"task_id": name, "resource_class": "LIGHT", **figures} for name in ("a", "b")]
    assert _admit(_task("NORMAL"), _reading("YELLOW"), active).verdict == expected


def test_reclassify_unknown_measurement_is_heavy():
    """A measurement that is UNKNOWN cannot keep the declared class."""
    for cores, rss in ((ma.UNKNOWN, 100), (1, ma.UNKNOWN), (ma.UNKNOWN, ma.UNKNOWN)):
        assert ma.reclassify(_task(), cores, rss) == "HEAVY"


def test_red_advice_skips_light_workloads():
    """RED asks only NORMAL and HEAVY workloads to pause or finish, never LIGHT ones."""
    active = [{"task_id": "small", "resource_class": "LIGHT", "checkpointable": flag}
              for flag in (True, False)]
    assert _admit(_task(), _reading("RED"), active).advice == ()


def _entries(workloads, measured):
    """Join measure_workloads output to workload identity, as a coordinator passes --active."""
    entries = []
    for workload in workloads:
        entry = {"task_id": workload.task_id, "resource_class": workload.resource_class}
        result = measured[workload.task_id]
        entry.update(result if isinstance(result, dict) else {"state": result})
        entries.append(entry)
    return entries


def test_measure_workloads_output_round_trips_through_active_from(monkeypatch, tmp_path, capsys):
    """PARTIAL, EXITED_OUTCOME_UNKNOWN and UNKNOWN results are accepted and handled safely."""
    def _clock():
        return 1000

    monkeypatch.setattr(ma.time, "time", _clock)
    workloads = [ma.Workload("live", "LIGHT", (12,), started_at=900),
                 ma.Workload("half", "NORMAL", (13, 14), started_at=900),
                 ma.Workload("done", "NORMAL", (15,), started_at=900)]
    measured = ma.measure_workloads(
        workloads, run=_ps(0, "12 5.0 2048 01:40\n13 25.0 1024 01:40\n")
    )
    assert measured["half"]["state"] == "PARTIAL" and measured["done"] == "EXITED_OUTCOME_UNKNOWN"
    active = ma.active_from(_entries(workloads, measured))
    assert active[1]["gone_pids"] == [14] and active[2]["state"] == "EXITED_OUTCOME_UNKNOWN"
    decision = _admit(_task(), _reading("GREEN"), active)
    assert "half: some processes are gone (14); their outcome is unknown" in decision.advice
    assert "done: exited, outcome unknown; do not assume it succeeded" in decision.advice
    # An exited workload holds no capacity, so only the live NORMAL one blocks a second NORMAL.
    done_only = [active[2]]
    assert _admit(_task("NORMAL"), _reading("YELLOW"), done_only).verdict == "ADMIT"
    assert _admit(_task("NORMAL"), _reading("YELLOW"), active[1:2]).verdict == "DEFER"
    assert _admit(_task("HEAVY"), _reading("GREEN"), [
        {"task_id": "done", "resource_class": "HEAVY", "state": "EXITED_OUTCOME_UNKNOWN"},
    ]).verdict == "ADMIT"
    unknown = ma.measure_workloads(workloads, run=_ps(None, ""))
    assert ma.active_from(_entries(workloads, unknown))[0]["state"] == ma.UNKNOWN
    # The same entries work as a --active file.
    log = tmp_path / "log.jsonl"
    ma.append_observation(log, _observation(NOW))
    def _later():
        return NOW

    monkeypatch.setattr(ma.time, "time", _later)
    task = _write_json(tmp_path / "task.json", asdict(_task("NORMAL")))
    policy = _write_json(tmp_path / "policy.json", POLICY_DATA)
    path = _write_json(tmp_path / "active.json", _entries(workloads, measured))
    assert ma._cli(["admit", "--task", task, "--date-policy", policy, "--log", str(log),
                    "--active", path]) == 0
    assert "done: exited" in " ".join(json.loads(capsys.readouterr().out)["advice"])


@pytest.mark.parametrize("mode", ["RED", "CRITICAL"])
def test_exited_workload_gets_no_pause_or_checkpoint_advice(mode):
    """A workload that already exited is only named; it is not told to pause or checkpoint."""
    active = [{"task_id": "done", "state": "EXITED_OUTCOME_UNKNOWN", "checkpointable": True}]
    decision = _admit(reading=_reading(mode), active=ma.active_from(active))
    assert decision.advice == ("done: exited, outcome unknown; do not assume it succeeded",)


@pytest.mark.parametrize("changes", [
    {"state": "RUNNING"}, {"state": "PARTIAL"}, {"gone_pids": [3]},
    {"state": "PARTIAL", "gone_pids": []}, {"state": "PARTIAL", "gone_pids": "3"},
    {"state": "PARTIAL", "gone_pids": [0]}, {"state": "PARTIAL", "gone_pids": [True]},
    {"state": "EXITED_OUTCOME_UNKNOWN", "gone_pids": [3]},
])
def test_active_measurement_keys_are_validated(changes):
    """The state and gone_pids keys are a closed pair with checked types."""
    with pytest.raises(ma.IntegrityError):
        ma.active_from([{"task_id": "w", **changes}])


def test_active_class_coerced_flag_must_be_boolean():
    """The marker a copied workload carries is validated like every other field."""
    with pytest.raises(ma.IntegrityError):
        ma.active_from([{"task_id": "foreground", "class_coerced": "yes"}])


def test_bad_budgets_are_integrity_errors():
    """Non-numeric budget input is a stated refusal rather than a TypeError."""
    with pytest.raises(ma.IntegrityError):
        _admit(_task("HEAVY"), budgets={"cpu_cores": "5", "rss_mb": 100})


def test_stale_after_below_the_collector_run_time_is_refused():
    """A freshness limit shorter than one collection (about 3 s) could never be met."""
    with pytest.raises(ma.IntegrityError):
        ma.Thresholds(stale_after_s=ma.MIN_STALE_AFTER_S - 1)
    assert ma.Thresholds(stale_after_s=ma.MIN_STALE_AFTER_S).stale_after_s == 10
    assert ma._recovery_cap(ma.Thresholds(stale_after_s=10)) == 8
    assert ma._recovery_cap(SimpleNamespace(stale_after_s=0)) == 1
    assert _admit(reading=_reading("CRITICAL"), thresholds=ma.Thresholds(stale_after_s=10)
                  ).reconsider_after_s == 8


def test_backoff_values_and_large_attempt_are_bounded():
    """The coordinator gets exponential advice, capped without huge exponentiation."""
    assert [ma.backoff(index) for index in range(7)] == [60, 120, 240, 480, 960, 1800, 1800]
    assert ma.backoff(10 ** 20) == 1800
    assert [ma.backoff(index, cap=100) for index in range(3)] == [60, 100, 100]
    assert ma.backoff(0, cap=0) == 0
    for cap in (-1, float("nan"), "5", None):
        with pytest.raises(ma.IntegrityError):
            ma.backoff(0, cap=cap)


@pytest.mark.parametrize("cores,rss,expected", [
    (1, 1024, "LIGHT"), (1.1, 1024, "NORMAL"), (1, 1025, "NORMAL"),
    (4, 8192, "NORMAL"), (4.1, 100, "HEAVY"), (1, 8193, "HEAVY"),
])
def test_reclassify_bounds_and_upward_only(cores, rss, expected):
    """Both resource bounds matter and smaller measurements cannot downgrade HEAVY."""
    assert ma.reclassify(_task(), cores, rss) == expected
    assert ma.reclassify(_task("HEAVY"), cores, rss) == "HEAVY"


def test_rank_each_tie_breaker_and_input_permutations():
    """Priority, dependencies, checkpointing, duration and id each decide an ordering."""
    candidates = [
        _task(task_id="blocked", depends_on=("missing",), est_duration_s=1),
        _task(task_id="long", est_duration_s=100),
        _task(task_id="short", est_duration_s=2),
        _task(task_id="checkpoint", checkpointable=True, est_duration_s=200),
        _task(task_id="priority", priority=-1, depends_on=("missing",)),
        _task(task_id="unknown"),
        _task(task_id="a", est_duration_s=2),
    ]
    expected = ["priority", "checkpoint", "a", "short", "long", "unknown", "blocked"]
    for values in (candidates, list(reversed(candidates)), candidates[2:] + candidates[:2]):
        assert [task.task_id for task in ma.rank(values, done=set())] == expected
    assert candidates[0].task_id == "blocked"
    ready = ma.rank(candidates, done={"missing"})
    identifiers = [task.task_id for task in ready]
    assert identifiers.index("blocked") < identifiers.index("short")


def test_hud_closed_projection_counts_only_defers_and_distinct_reasons():
    """HUD is a small, exact projection of deferred decisions, not _completed work."""
    decisions = [ma.Admission(verdict, reason, "example") for verdict, reason in (
        ("ADMIT", "RESOURCE_MODE"), ("REFUSE", "AUTHORIZATION"),
        ("DEFER", "RESOURCE_MODE"), ("DEFER", "DATE_POLICY"), ("DEFER", "DATE_POLICY"),
    )]
    assert ma.hud_fields(_reading("RED"), decisions) == {
        "resource_mode": "RED", "deferred": 3,
        "deferred_reasons": ["DATE_POLICY", "RESOURCE_MODE"],
        "storage_free_gib": 100,
    }


def test_closed_readers_refuse_extra_keys_types_and_negative_figures(tmp_path):
    """Each external reader refuses invalid shapes instead of failing downstream."""
    invalid_tasks = [
        {"resource_class": "GIANT"}, {"depends_on": "text"}, {"peak_cpu_cores": "2"},
        {"peak_rss_mb": -1}, {"priority": True}, {"authorization": "maybe"}, {"extra": 1},
    ]
    for changes in invalid_tasks:
        with pytest.raises(ma.IntegrityError):
            ma.task_from({**asdict(_task()), **changes})
    with pytest.raises(ma.IntegrityError):
        ma.active_from([{"task_id": "bad", "cpu_cores": -1}])
    with pytest.raises(ma.IntegrityError):
        ma.date_policy_from({**POLICY_DATA, "extra": 1})
    path = _write_json(tmp_path / "thresholds.json", {"gpu_admit_yellow": 20})
    with pytest.raises(ma.IntegrityError):
        ma.thresholds_from(path)
    assert ma.thresholds_from() == ma.Thresholds()


def test_cli_mode_replays_two_step_recovery(tmp_path, capsys, monkeypatch):
    """The CLI computes RED, YELLOW and GREEN directly from successive log prefixes."""
    def _clock():
        return 1000

    monkeypatch.setattr(ma.time, "time", _clock)
    path = tmp_path / "log.jsonl"
    history = _history("cpu_busy_pct", [90] * 3 + [10] * 8, start=800)
    for count, expected in ((3, "RED"), (8, "YELLOW"), (11, "GREEN")):
        path.write_text("".join(json.dumps(asdict(item)) + "\n" for item in history[:count]))
        assert ma._cli(["mode", "--log", str(path), "--now", "1000"]) == 0
        assert json.loads(capsys.readouterr().out)["mode"] == expected


def test_cli_mode_reports_dropped_future_lines_and_steps(tmp_path, capsys, monkeypatch):
    """The CLI answer carries the future-line count and the calm samples still needed."""
    def _clock():
        return 1000

    monkeypatch.setattr(ma.time, "time", _clock)
    path = tmp_path / "log.jsonl"
    history = _history("cpu_busy_pct", [90, 90], start=900) + [_observation(5000)]
    path.write_text("".join(json.dumps(asdict(item)) + "\n" for item in history))
    assert ma._cli(["mode", "--log", str(path), "--now", "1000"]) == 0
    answer = json.loads(capsys.readouterr().out)
    assert (answer["mode"], answer["future_dropped"], answer["steps_to_recover"]) == ("RED", 1, 6)


@pytest.mark.parametrize("authorization,resource_class,expected", [
    ("AUTHORIZED", "LIGHT", 0), ("AUTHORIZED", "NORMAL", 3), ("NOT_AUTHORIZED", "LIGHT", 4),
])
def test_cli_admit_exit_codes_and_attempt(tmp_path, capsys, monkeypatch,
                                         authorization, resource_class, expected):
    """CLI decisions carry contracted status codes and the selected backoff attempt."""
    def _clock():
        return NOW

    monkeypatch.setattr(ma.time, "time", _clock)
    log = tmp_path / "log.jsonl"
    ma.append_observation(log, _observation(NOW, mem_pressure_level="WARN"))
    task = _write_json(tmp_path / "task.json", asdict(_task(
        resource_class, authorization=authorization
    )))
    policy = _write_json(tmp_path / "policy.json", POLICY_DATA)
    assert ma._cli(["admit", "--task", task, "--date-policy", policy, "--log", str(log),
                    "--attempt", "2"]) == expected
    decision = json.loads(capsys.readouterr().out)
    if expected == 3:
        assert decision["reconsider_after_s"] == 240


def test_cli_admit_uses_custom_thresholds_and_unknown_active_class(tmp_path, capsys, monkeypatch):
    """Custom admission thresholds apply and unknown active classes are named via CLI."""
    def _clock():
        return NOW

    monkeypatch.setattr(ma.time, "time", _clock)
    log = tmp_path / "log.jsonl"
    ma.append_observation(log, _observation(NOW, gpu_util_pct=36))
    task = _write_json(tmp_path / "task.json", asdict(_task(gpu_demand=True)))
    policy = _write_json(tmp_path / "policy.json", POLICY_DATA)
    thresholds = _write_json(tmp_path / "thresholds.json", {"gpu_yellow": 35})
    arguments = ["admit", "--task", task, "--date-policy", policy, "--log", str(log),
                 "--thresholds", thresholds]
    assert ma._cli(arguments) == 3
    assert json.loads(capsys.readouterr().out)["reason_class"] == "GPU_CONTENTION"
    _write_json(tmp_path / "task.json", asdict(_task("NORMAL")))
    active = _write_json(
        tmp_path / "active.json", [{"task_id": "foreground", "resource_class": "GIANT"}]
    )
    assert ma._cli(arguments + ["--active", active]) == 3
    assert "foreground" in json.loads(capsys.readouterr().out)["why"]


@pytest.mark.parametrize("now", ["nan", "inf", "1e20", "-1e20"])
def test_cli_bad_now_is_integrity_refusal(tmp_path, capsys, now):
    """Unusable caller clocks return status 2 through the shared CLI error boundary."""
    path = tmp_path / "log.jsonl"
    path.write_text("")
    assert run_cli(ma._cli, ["mode", "--log", str(path), "--now=" + now]) == 2
    output = capsys.readouterr().out
    assert "HX_INTEGRITY" in output and "Traceback" not in output


@pytest.mark.parametrize("field,reason,mode", [
    ("mem_pressure_level", "MEM_PRESSURE_WARN", "RED"),
    ("thermal", "THERMAL_WARNING", "RED"),
    ("thermal", "THERMAL_THROTTLED", "CRITICAL"),
])
def test_warning_recovery_requires_nominal_instead_of_unknown(field, reason, mode):
    """An unavailable warning metric cannot satisfy its nominal exit predicate."""
    missing = _history(field, [ma.UNKNOWN] * 3)
    assert ma.classify(_held(missing, reason), now=140).mode == mode
    nominal = _history(field, ["NORMAL" if field == "mem_pressure_level" else "NOMINAL"] * 3)
    expected = ma.MODES[ma.MODES.index(mode) - 1]
    assert ma.classify(_held(nominal, reason), now=140).mode == expected


@pytest.mark.parametrize("field,reason,held,safe", [
    ("cpu_busy_pct", "cpu_busy_pct_YELLOW", 50, 44),
    ("gpu_util_pct", "gpu_util_pct_YELLOW", 35, 29),
    ("disk_mb_s", "disk_mb_s_YELLOW", 180, 149),
    ("mem_free_pct", "MEMORY_YELLOW", 23, 26),
])
def test_yellow_exit_margin_and_required_window(field, reason, held, safe):
    """Every YELLOW signal keeps its margin and requires three safe observations."""
    assert ma.classify(_held(_history(field, [held] * 4), reason), now=150).mode == "YELLOW"
    assert ma.classify(_held(_history(field, [safe] * 2), reason), now=150).mode == "YELLOW"
    assert ma.classify(_held(_history(field, [safe] * 3), reason), now=150).mode == "GREEN"


def test_fresh_recovery_does_not_count_old_safe_samples():
    """Old safe observations cannot combine with two fresh ones to release a hold."""
    history = [_observation(0), _observation(950), _observation(960)]
    assert ma.classify(_held(history, "cpu_busy_pct_RED"), now=1000).mode == "RED"
    history.append(_observation(970))
    assert ma.classify(_held(history, "cpu_busy_pct_RED"), now=1000).mode == "YELLOW"


def test_sustained_window_expiry_and_last_three():
    """Old spikes outside the window or last three cannot create sustained RED."""
    history = [_observation(0, cpu_busy_pct=90), _observation(700, cpu_busy_pct=90)]
    assert ma.classify(history, now=700).mode == "YELLOW"
    history = _history("cpu_busy_pct", [90, 10, 10, 90])
    assert ma.classify(history, now=140).mode == "YELLOW"


def test_power_exit_needs_ac_and_low_power_disabled():
    """AC alone cannot clear low power, while fully restored power clears YELLOW."""
    still = _history("low_power_mode", [True] * 3)
    assert ma.classify(_held(still, "POWER"), now=140).mode == "YELLOW"
    calm = _history("low_power_mode", [False] * 3)
    assert ma.classify(_held(calm, "POWER"), now=140).mode == "GREEN"
    interrupted = _history("low_power_mode", [True, True, False, False])
    assert ma.classify(_held(interrupted, "POWER"), now=150).mode == "YELLOW"


def test_heavy_active_measurements_and_declarations_share_budget_rule():
    """The HEAVY budget uses measured, then declared, then fallback demand per figure."""
    measured = [{"task_id": "active", "cpu_cores": 2, "peak_cpu_cores": 0.1, "rss_mb": 100}]
    assert _admit(_task("HEAVY", peak_cpu_cores=4), active=measured).verdict == "DEFER"
    declared = [{"task_id": "active", "cpu_cores": ma.UNKNOWN,
                 "peak_cpu_cores": 2, "rss_mb": ma.UNKNOWN, "peak_rss_mb": 100}]
    assert _admit(_task("HEAVY", peak_cpu_cores=4), active=declared).verdict == "DEFER"
    assert _admit(_task("HEAVY", peak_cpu_cores=3), active=declared).verdict == "ADMIT"


@pytest.mark.parametrize("failure", [ValueError, OverflowError, RecursionError])
def test_log_counts_each_decoder_failure_and_continues(tmp_path, monkeypatch, failure):
    """A failing line cannot prevent the next line from becoming evidence."""
    path = tmp_path / "log.jsonl"
    path.write_text("bad\ngood\n")

    def _decode(text):
        if text == "bad":
            raise failure("cannot decode line")
        return asdict(_observation())

    monkeypatch.setattr(ma.json, "loads", _decode)
    observations, skipped = ma.read_log(path)
    assert observations == [_observation()] and skipped == 1


def test_unknown_hold_is_not_erased_by_other_signal_at_same_level():
    """An unrelated unknown CPU cannot clear a held GPU signal that is still unknown."""
    history = [_observation(100, gpu_util_pct=ma.UNKNOWN, cpu_busy_pct=ma.UNKNOWN)]
    history += [_observation(110 + index * 10, gpu_util_pct=ma.UNKNOWN) for index in range(6)]
    reading = ma.classify(_held(history, "gpu_util_pct_YELLOW"), now=180)
    assert reading.mode == "YELLOW" and "gpu_util_pct_YELLOW" in reading.reasons


def test_swap_critical_exit_requires_growth_below_red():
    """Dropping growth below CRITICAL alone cannot release the critical swap hold."""
    history = _history("swap_used_mb", [0, 2100, 2700, 3300, 3900, 4500])
    assert ma.classify(history, now=160).mode == "CRITICAL"


def test_numeric_parser_tokens_refuse_partial_garbage():
    """Negative charge and malformed numeric suffixes cannot become valid readings."""
    assert ma.parse_battery("AC Power\n-5%") == (False, ma.UNKNOWN)
    assert ma.parse_battery("AC Power\n1.2.3%") == (False, ma.UNKNOWN)
    assert ma.parse_thermal("Thermal Warning Level = 1.2") == ma.UNKNOWN
    assert ma.parse_thermal("CPU_Speed_Limit = 70garbage") == ma.UNKNOWN
    assert ma.parse_gpu('"Device Utilization %"=5garbage') == ma.UNKNOWN


def test_append_is_one_write_in_append_mode(tmp_path, monkeypatch):
    """Each observation is serialized before exactly one append-mode write."""
    path = tmp_path / "log.jsonl"
    writes = []
    original_open = ma.Path.open

    class _AppendHandle:
        def __init__(self, handle):
            self.handle = handle

        def __enter__(self):
            return self

        def __exit__(self, *arguments):
            self.handle.close()

        def write(self, record):
            """Record every append call before forwarding its complete line."""
            writes.append(record)
            return self.handle.write(record)

    def _open(destination, *arguments, **options):
        assert arguments == ("a",) and options == {"encoding": "utf-8"}
        return _AppendHandle(original_open(destination, *arguments, **options))

    monkeypatch.setattr(ma.Path, "open", _open)
    ma.append_observation(path, _observation())
    assert len(writes) == 1 and writes[0].endswith("\n")
    assert json.loads(writes[0]) == json.loads(json.dumps(asdict(_observation())))


@pytest.mark.parametrize("unavailable", ma.COMMANDS)
def test_collector_command_failure_affects_only_its_metric(monkeypatch, unavailable):
    """One failed aggregate command cannot erase unrelated collected evidence."""
    monkeypatch.setattr(ma.sys, "platform", "darwin")

    def _run(argv, timeout):
        path, arguments = ma.COMMANDS[unavailable]
        if argv == [path, *arguments]:
            return 1, ""
        return _recorded_runner(argv, timeout)

    observation = ma.observe(run=_run)
    missing = {"on_battery", "battery_pct"} if unavailable == "battery" else {unavailable}
    assert {name for name in ma.METRICS if getattr(observation, name) == ma.UNKNOWN} == missing
    assert observation.notes == ("storage volume: home",
                                 unavailable + ": command unavailable")


def test_collector_retains_only_power_mode_projection(monkeypatch):
    """Assertion-holder text from the full power read is discarded before storage."""
    monkeypatch.setattr(ma.sys, "platform", "darwin")

    def _run(argv, timeout):
        if argv == ["/usr/bin/pmset", "-g"]:
            return 0, "powermode 1\nsleep prevented by private-holder\n"
        return _recorded_runner(argv, timeout)

    observation = ma.observe(run=_run)
    assert observation.low_power_mode is True
    assert "private-holder" not in json.dumps(asdict(observation))


def test_storage_observation_reads_statvfs_and_cli_volume(tmp_path, capsys, monkeypatch):
    volume = tmp_path / "volume"
    volume.mkdir()
    calls = []
    fake_capacity = SimpleNamespace(
        f_bavail=1234, f_frsize=4096, f_blocks=5678, f_bfree=8765, f_bsize=8192,
    )
    monkeypatch.setattr(ma.os, "statvfs", lambda path: (calls.append(path), fake_capacity)[1])
    observation = ma.observe(run=_recorded_runner, volume=volume, clock=lambda: 1234)
    assert observation.disk_free_bytes == 1234 * 4096
    assert observation.disk_total_bytes == 5678 * 4096
    assert observation.observed_at == 1234
    assert f"storage volume: {volume}" in observation.notes
    assert calls == [volume]
    monkeypatch.setattr(ma, "_runner", _recorded_runner)
    calls.clear()
    assert ma._cli(["observe", "--volume", str(volume)]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["disk_free_bytes"] == 1234 * 4096
    assert calls == [str(volume)]


def test_storage_observation_statvfs_error_is_unknown_with_note(monkeypatch):
    monkeypatch.setattr(ma.os, "statvfs", lambda _volume: (_ for _ in ()).throw(OSError("no")))
    observation = ma.observe(run=_recorded_runner, volume="/missing-volume")
    assert observation.disk_free_bytes == ma.UNKNOWN
    assert observation.disk_total_bytes == ma.UNKNOWN
    assert "storage: volume capacity unavailable (OSError)" in observation.notes


def test_old_schema_replay_matches_disk_schema_across_prefixes(tmp_path):
    records = [_observation(moment, cpu_busy_pct=value)
               for moment, value in [(100, 90), (110, 90), (120, 10), (130, 10),
                                     (140, 10), (150, 10), (160, 10), (170, 10),
                                     (10000, 10)]]
    old_records = []
    new_records = []
    for observation in records:
        old = asdict(observation)
        old.pop("disk_free_bytes")
        old.pop("disk_total_bytes")
        old_records.append(old)
        new_records.append({**old, "disk_free_bytes": 900 * 1024 ** 3,
                            "disk_total_bytes": 1000 * 1024 ** 3})
    old_path, new_path = tmp_path / "old.jsonl", tmp_path / "new.jsonl"
    for path, data in ((old_path, old_records), (new_path, new_records)):
        path.write_text("".join(json.dumps(item) + "\n" for item in data), encoding="utf-8")
    for prefix in (1, 2, 3, 5, 7, 8, 9):
        old_history, old_skipped = ma.read_log(old_path)
        new_history, new_skipped = ma.read_log(new_path)
        assert old_skipped == new_skipped == 0
        now = records[min(prefix - 1, 7)].observed_at
        old_reading = ma.classify(old_history[:prefix], now=now)
        new_reading = ma.classify(new_history[:prefix], now=now)
        assert (old_reading.mode, old_reading.reasons, old_reading.unknowns,
                old_reading.steps_to_recover, old_reading.future_dropped) == (
                new_reading.mode, new_reading.reasons, new_reading.unknowns,
                new_reading.steps_to_recover, new_reading.future_dropped)
    final_reading = ma.classify(old_history[:8], now=170)
    assert final_reading.mode == "GREEN"
    assert final_reading.steps_to_recover is None
    old_history, _ = ma.read_log(old_path)
    assert old_history[0].disk_free_bytes == ma.UNKNOWN
    assert ma.classify(old_history[:2], now=110).mode == "RED"


@pytest.mark.parametrize("changes", [
    {"storage_warn_bytes": 19 * 1024 ** 3},
    {"storage_critical_bytes": 14 * 1024 ** 3},
])
def test_storage_threshold_order_is_validated(changes):
    with pytest.raises(ma.IntegrityError):
        ma.Thresholds(**changes)


def test_storage_default_thresholds():
    defaults = ma.Thresholds()
    assert defaults.storage_warn_bytes == 50 * 1024 ** 3
    assert defaults.storage_critical_bytes == 30 * 1024 ** 3
    assert defaults.storage_dispatch_floor_bytes == 30 * 1024 ** 3
    assert defaults.storage_margin == 3
    assert defaults.storage_unknown_estimate_bytes == 8 * 1024 ** 3
    assert defaults.storage_light_allowance_bytes == 256 * 1024 ** 2


def test_default_storage_critical_defers_normal_with_zero_estimate():
    gib = 1024 ** 3
    result = _admit(_task("NORMAL", est_disk_bytes=0),
                    _reading(disk_free_bytes=299 * gib // 10))
    assert (result.verdict, result.reason_class) == ("DEFER", "STORAGE")
    assert "critical" in result.why


def test_default_storage_projection_defers_heavy_at_40_gib():
    result = _admit(_task("HEAVY", est_disk_bytes=4 * 10 ** 9),
                    _reading(disk_free_bytes=40 * 1024 ** 3))
    assert (result.verdict, result.reason_class) == ("DEFER", "STORAGE")
    assert "estimate=4000000000 bytes" in result.why


def test_default_storage_warns_but_admits_heavy_at_45_gib():
    result = _admit(_task("HEAVY", est_disk_bytes=4 * 10 ** 9),
                    _reading(disk_free_bytes=45 * 1024 ** 3))
    assert result.verdict == "ADMIT"
    assert "STORAGE_WARN" in result.advice


def test_default_storage_has_no_warning_at_55_gib():
    result = _admit(_task("HEAVY", est_disk_bytes=0),
                    _reading(disk_free_bytes=55 * 1024 ** 3))
    assert result.verdict == "ADMIT"
    assert "STORAGE_WARN" not in result.advice


def test_default_storage_unknown_heavy_estimate_uses_eight_gib():
    gib = 1024 ** 3
    result = _admit(_task("HEAVY"), _reading(disk_free_bytes=50 * gib))
    assert (result.verdict, result.reason_class) == ("DEFER", "STORAGE")
    assert f"estimate={8 * gib} bytes" in result.why


def test_default_storage_defers_remote_normal_below_critical():
    result = _admit(_task("NORMAL", est_disk_bytes=0, local_execution=False),
                    _reading(disk_free_bytes=29 * 1024 ** 3))
    assert (result.verdict, result.reason_class) == ("DEFER", "STORAGE")
    assert "critical" in result.why


def test_storage_margin_must_be_at_least_one():
    with pytest.raises(ma.IntegrityError):
        ma.Thresholds(storage_margin=0.99)
    assert ma.Thresholds(storage_margin=1).storage_margin == 1


def test_task_disk_estimate_validation():
    assert _task(est_disk_bytes=5).est_disk_bytes == 5
    assert _task(est_disk_bytes=ma.UNKNOWN).est_disk_bytes == ma.UNKNOWN
    for value in (-1, True):
        with pytest.raises(ma.IntegrityError):
            _task(est_disk_bytes=value)
    with pytest.raises(ma.IntegrityError):
        _task(est_disk_bytes=10 ** 400)


def test_storage_gate_headroom_floor_and_aggregate_reservations():
    gib = 1024 ** 3
    assert _admit(_task("NORMAL", est_disk_bytes=gib),
                  _reading(disk_free_bytes=100 * gib)).verdict == "ADMIT"
    below_floor = _admit(_task("LIGHT", est_disk_bytes=30 * gib),
                         _reading(disk_free_bytes=100 * gib))
    assert (below_floor.verdict, below_floor.reason_class) == ("DEFER", "STORAGE")
    individually_safe = {"resource_class": "NORMAL", "reserved_disk_bytes": 12 * gib}
    aggregate = _admit(_task("NORMAL", est_disk_bytes=gib),
                       _reading(disk_free_bytes=46 * gib),
                       [dict(task_id="one", **individually_safe),
                        dict(task_id="two", **individually_safe)])
    assert (aggregate.verdict, aggregate.reason_class) == ("DEFER", "STORAGE")
    assert all(f"{number} bytes" in aggregate.why for number in (46 * gib, 24 * gib, gib))
    single = _admit(_task("NORMAL", est_disk_bytes=gib), _reading(disk_free_bytes=46 * gib),
                    [dict(task_id="one", **individually_safe)])
    assert single.verdict == "ADMIT"


def test_storage_gate_unknown_reservations_estimates_and_exited_workloads():
    gib = 1024 ** 3
    unknown_reservation = ma.active_from([{
        "task_id": "foreground", "resource_class": "NORMAL",
        "reserved_disk_bytes": ma.UNKNOWN,
    }])
    conservative = _admit(_task("NORMAL", est_disk_bytes=gib),
                          _reading(disk_free_bytes=25 * gib), unknown_reservation)
    assert (conservative.verdict, conservative.reason_class) == ("DEFER", "STORAGE")
    unknown_estimate = _admit(_task("NORMAL"), _reading(disk_free_bytes=38 * gib))
    assert (unknown_estimate.verdict, unknown_estimate.reason_class) == ("DEFER", "STORAGE")
    assert f"estimate={8 * gib} bytes" in unknown_estimate.why
    exited = ma.active_from([{
        "task_id": "finished", "resource_class": "NORMAL", "state": "EXITED_OUTCOME_UNKNOWN",
        "reserved_disk_bytes": 999 * gib,
    }])
    assert _admit(_task("NORMAL", est_disk_bytes=gib),
                  _reading(disk_free_bytes=34 * gib), exited).verdict == "ADMIT"


def test_unknown_light_estimate_and_reservation_use_light_allowance():
    mib = 1024 ** 2
    gib = 1024 ** 3
    estimate = _admit(_task("LIGHT"), _reading(disk_free_bytes=30 * gib + 512 * mib))
    assert (estimate.verdict, estimate.reason_class) == ("DEFER", "STORAGE")
    assert "estimate=268435456 bytes" in estimate.why
    without_estimate = _admit(_task("LIGHT", est_disk_bytes=0),
                              _reading(disk_free_bytes=30 * gib + 512 * mib))
    assert without_estimate.verdict == "ADMIT"
    reservation = ma.active_from([{"task_id": "light", "resource_class": "LIGHT",
                                   "reserved_disk_bytes": ma.UNKNOWN}])
    with_reservation = _admit(_task("LIGHT", est_disk_bytes=100 * mib),
                              _reading(disk_free_bytes=30 * gib + 512 * mib), reservation)
    without_reservation = _admit(_task("LIGHT", est_disk_bytes=100 * mib),
                                 _reading(disk_free_bytes=30 * gib + 512 * mib))
    assert (with_reservation.verdict, with_reservation.reason_class) == ("DEFER", "STORAGE")
    assert without_reservation.verdict == "ADMIT"


def test_storage_gate_unknown_free_warn_critical_and_ordering():
    unknown = _reading(disk_free_bytes=ma.UNKNOWN)
    normal = _admit(_task("NORMAL"), unknown)
    assert (normal.verdict, normal.reason_class) == ("DEFER", "STORAGE_UNKNOWN")
    light = _admit(_task("LIGHT"), unknown)
    assert (light.verdict, light.reason_class) == ("DEFER", "STORAGE_UNKNOWN")
    light_known_need = _admit(_task("LIGHT", est_disk_bytes=1024 ** 2), unknown)
    assert (light_known_need.verdict, light_known_need.reason_class) == (
        "DEFER", "STORAGE_UNKNOWN")
    warned = _admit(_task("LIGHT", est_disk_bytes=1024 ** 2),
                    _reading(disk_free_bytes=40 * 1024 ** 3))
    assert warned.verdict == "ADMIT" and "STORAGE_WARN" in warned.advice
    known_free_light = _admit(_task("LIGHT"),
                              _reading(disk_free_bytes=40 * 1024 ** 3))
    assert known_free_light.verdict == "ADMIT"
    critical = _admit(_task("NORMAL"), _reading(disk_free_bytes=19 * 1024 ** 3))
    assert (critical.verdict, critical.reason_class) == ("DEFER", "STORAGE")
    for resource_class in ("NORMAL", "HEAVY"):
        result = _admit(_task(resource_class, est_disk_bytes=1024 ** 2),
                        _reading(disk_free_bytes=19 * 1024 ** 3))
        assert (result.verdict, result.reason_class) == ("DEFER", "STORAGE")
        assert "critical" in result.why
    light_critical_level = _admit(_task("LIGHT", est_disk_bytes=1024 ** 2),
                                  _reading(disk_free_bytes=19 * 1024 ** 3))
    assert (light_critical_level.verdict, light_critical_level.reason_class) == (
        "DEFER", "STORAGE")
    light_too_large = _admit(_task("LIGHT", est_disk_bytes=257 * 1024 ** 2), unknown)
    assert (light_too_large.verdict, light_too_large.reason_class) == (
        "DEFER", "STORAGE_UNKNOWN")
    normal_small_unknown = _admit(_task("NORMAL", est_disk_bytes=128 * 1024 ** 2), unknown)
    assert (normal_small_unknown.verdict, normal_small_unknown.reason_class) == (
        "DEFER", "STORAGE_UNKNOWN")
    refused = _admit(_task("NORMAL", authorization="NOT_AUTHORIZED"),
                     _reading(disk_free_bytes=0))
    assert refused.reason_class == "AUTHORIZATION"
    red = _admit(_task("NORMAL", est_disk_bytes=1024 ** 2),
                 _reading("RED", disk_free_bytes=100 * 1024 ** 3))
    assert (red.verdict, red.reason_class) == ("DEFER", "RESOURCE_MODE")


def test_storage_deferrals_use_backoff_and_preserve_prior_ordering():
    attempt = 2
    unknown = _reading(disk_free_bytes=ma.UNKNOWN)
    storage_unknown = _admit(_task("NORMAL"), unknown, attempt=attempt)
    assert storage_unknown.reason_class == "STORAGE_UNKNOWN"
    assert storage_unknown.reconsider_after_s == ma.backoff(attempt)
    storage = _admit(_task("NORMAL"), _reading(disk_free_bytes=19 * 1024 ** 3),
                     attempt=attempt)
    assert storage.reason_class == "STORAGE"
    assert storage.reconsider_after_s == ma.backoff(attempt)
    date_refused = _admit(_task("NORMAL"), unknown, attempt=attempt,
                          date_policy=ma.date_policy_from({"rules": [
                              {"from": "2027-01-01", "classes": ["NORMAL"]}]}))
    assert date_refused.reason_class == "DATE_POLICY"
    dependency = _admit(_task("NORMAL", depends_on=("prior",)), unknown, attempt=attempt)
    assert dependency.reason_class == "DEPENDENCY"
    remote = _admit(_task("NORMAL", local_execution=False),
                    _reading(disk_free_bytes=19 * 1024 ** 3))
    assert (remote.verdict, remote.reason_class) == ("DEFER", "STORAGE")


def test_projected_free_floor_deferral_uses_backoff():
    gib = 1024 ** 3
    result = _admit(_task("NORMAL"), _reading("GREEN", disk_free_bytes=30 * gib),
                    attempt=2)
    assert (result.verdict, result.reason_class) == ("DEFER", "STORAGE")
    assert result.reconsider_after_s == ma.backoff(2)


def test_remote_normal_unknown_estimate_applies_projected_free_floor():
    gib = 1024 ** 3
    result = _admit(_task("NORMAL", local_execution=False),
                    _reading("GREEN", disk_free_bytes=30 * gib))
    assert (result.verdict, result.reason_class) == ("DEFER", "STORAGE")


def test_storage_observe_notes_privacy_and_failure_class(monkeypatch, tmp_path):
    home = ma.observe(run=_recorded_runner)
    assert "storage volume: home" in home.notes
    assert str(ma.Path.home()) not in " ".join(home.notes)
    volume = tmp_path / "explicit-volume"
    volume.mkdir()
    explicit = ma.observe(run=_recorded_runner, volume=volume)
    assert f"storage volume: {volume}" in explicit.notes
    monkeypatch.setattr(ma.os, "statvfs", lambda _volume: (_ for _ in ()).throw(PermissionError()))
    failed = ma.observe(run=_recorded_runner, volume=volume)
    assert "storage: volume capacity unavailable (PermissionError)" in failed.notes


def test_storage_latest_freshness_and_hud_unknown_and_flooring():
    gib = 1024 ** 3
    history = [_observation(100, disk_free_bytes=80 * gib),
               _observation(110, disk_free_bytes=21 * gib)]
    reading = ma.classify(history, now=110)
    assert reading.disk_free_bytes == 21 * gib
    stale = ma.classify(history, now=1011)
    assert stale.disk_free_bytes == ma.UNKNOWN
    hud = ma.hud_fields(_reading(disk_free_bytes=237 * gib // 10), [])
    assert hud["storage_free_gib"] == 23
    assert ma.hud_fields(_reading(disk_free_bytes=ma.UNKNOWN), [])["storage_free_gib"] == "UNKNOWN"


def test_storage_standins_must_be_positive():
    for name in ("storage_unknown_estimate_bytes", "storage_light_allowance_bytes"):
        with pytest.raises(ma.IntegrityError):
            ma.Thresholds(**{name: 0})


def test_observe_home_failure_keeps_module_usable(monkeypatch):
    monkeypatch.setattr(ma.Path, "home", classmethod(lambda cls: (_ for _ in ()).throw(
        RuntimeError("HOME unavailable"))))
    observation = ma.observe(run=_recorded_runner)
    assert observation.disk_free_bytes == ma.UNKNOWN
    assert observation.disk_total_bytes == ma.UNKNOWN
    assert "storage: volume capacity unavailable (RuntimeError)" in observation.notes
    assert ma.classify([_observation()], now=1000).mode == "GREEN"
    assert _admit(_task("NORMAL"), _reading()).verdict == "ADMIT"


def test_cli_admit_reads_task_disk_estimate(tmp_path, capsys, monkeypatch):
    task_path = tmp_path / "task.json"
    task_path.write_text(json.dumps({**asdict(_task("NORMAL")), "est_disk_bytes": 123}),
                         encoding="utf-8")
    log_path = tmp_path / "log.jsonl"
    log_path.write_text(json.dumps(asdict(_observation(NOW))) + "\n", encoding="utf-8")
    policy_path = tmp_path / "policy.json"
    policy_path.write_text(json.dumps(POLICY_DATA), encoding="utf-8")
    monkeypatch.setattr(ma.time, "time", lambda: NOW)
    assert ma._cli(["admit", "--task", str(task_path), "--date-policy", str(policy_path),
                    "--log", str(log_path), "--now", str(NOW)]) == 0
    assert json.loads(capsys.readouterr().out)["verdict"] == "ADMIT"
