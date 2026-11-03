"""Refuse work before it takes capacity needed by a foreground workload.

The machine is shared, so foreground work has priority over new local work.
UNKNOWN remains evidence of missing capacity and fails conservative. Under D14
clause 11 this module owns no queue, daemon or dispatch. The coordinator owns
its deferred list and decides when to ask this one-shot gate again.

The mode is a pure function of the observation log, replayed oldest first.
Freshness belongs to a step: a gap longer than stale_after_s between two
consecutive observations resets every enter and exit streak, while a held reason
stays held. Only the newest observation is judged against the caller's now; if
it is stale the reading is RED with NO_FRESH_OBSERVATION and the replayed holds.

Recovery is slow on purpose. Each mode left needs recover_after consecutive
observations past the exit, so with the defaults RED to GREEN needs 6 and
CRITICAL to GREEN needs 9 consecutive samples, each no more than stale_after_s
after the one before. A coordinator that samples less often than that never sees
a recovery; ModeReading.steps_to_recover states how many calm samples remain.
One collection takes about 3 s, so stale_after_s below MIN_STALE_AFTER_S (10 s) is
refused: the observation cadence must exceed the collector's own run time.
admit therefore caps reconsider_after_s at 80 percent of stale_after_s (and at
1800 s), so sampling at the advised cadence can recover; backoff(attempt) alone,
for a direct caller, keeps the plain 1800 s cap and can advise a wait that cannot.

At most the newest MAX_REPLAY (2000) observations are replayed. A hold whose
evidence is older than that is forgotten, so a very long hold can be released at
the cap. Rotate the log rather than letting it grow past it.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import sys
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time as datetime_time, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Sequence
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from errors import IntegrityError

UNKNOWN = "UNKNOWN"
SOURCE = "macos/nonprivileged-cli"
RECORDED = "recorded"
MODES = ("GREEN", "YELLOW", "RED", "CRITICAL")
CLASSES = ("LIGHT", "NORMAL", "HEAVY")
MAX_REPLAY = 2000
MIN_STALE_AFTER_S = 10
MEASUREMENT_STATES = ("PARTIAL", "EXITED_OUTCOME_UNKNOWN", UNKNOWN)
RUNNER_FAILED = None
BACKOFF_CAP_S = 1800
RECOVERY_CADENCE = 0.8
TEN_YEARS_S = 10 * 365.25 * 86400
NUMBER = r"[0-9]+(?:\.[0-9]+)?"
COMMANDS = {
    "cpu_busy_pct": ("/usr/bin/top", ["-l", "2", "-n", "0", "-s", "1"]),
    "cpu_count": ("/usr/sbin/sysctl", ["-n", "hw.ncpu"]),
    "physical_mem_mb": ("/usr/sbin/sysctl", ["-n", "hw.memsize"]),
    "load_avg_1m": ("/usr/sbin/sysctl", ["-n", "vm.loadavg"]),
    "mem_pressure_level": ("/usr/sbin/sysctl", ["-n", "kern.memorystatus_vm_pressure_level"]),
    "mem_free_pct": ("/usr/bin/memory_pressure", ["-Q"]),
    "swap_used_mb": ("/usr/sbin/sysctl", ["-n", "vm.swapusage"]),
    "gpu_util_pct": ("/usr/sbin/ioreg", ["-r", "-d", "1", "-c", "IOAccelerator"]),
    "thermal": ("/usr/bin/pmset", ["-g", "therm"]),
    "disk_mb_s": ("/usr/sbin/iostat", ["-d", "-c", "2", "-w", "1"]),
    "battery": ("/usr/bin/pmset", ["-g", "batt"]),
    "low_power_mode": ("/usr/bin/pmset", ["-g"]),
}
METRICS = (
    "cpu_busy_pct", "cpu_count", "physical_mem_mb", "load_avg_1m",
    "mem_pressure_level", "mem_free_pct", "swap_used_mb", "gpu_util_pct",
    "thermal", "disk_mb_s", "on_battery", "battery_pct", "low_power_mode",
)
PERCENTAGES = ("cpu_busy_pct", "mem_free_pct", "gpu_util_pct", "battery_pct")
NUMERIC_METRICS = PERCENTAGES + (
    "cpu_count", "physical_mem_mb", "load_avg_1m", "swap_used_mb", "disk_mb_s",
)

__all__ = [
    "UNKNOWN", "MachineObservation", "Thresholds", "ModeReading", "Workload",
    "TaskProfile", "DatePolicy", "Admission", "observe", "classify", "admit",
    "reclassify", "rank", "hud_fields", "backoff", "measure_workloads",
    "append_observation", "read_log", "observation_from", "thresholds_from",
    "date_policy_from", "task_from", "active_from", "parse_cpu", "parse_cpu_count",
    "parse_physical", "parse_load", "parse_pressure", "parse_mem", "parse_swap",
    "parse_gpu", "parse_thermal", "parse_disk", "parse_battery", "parse_low",
]


def _number(value: Any) -> bool:
    try:
        return (not isinstance(value, bool) and isinstance(value, (int, float))
                and math.isfinite(value))
    except (ValueError, OverflowError):
        return False


def _metric(value: Any, name: str, maximum: float | None = None) -> None:
    if value == UNKNOWN:
        return
    if not _number(value) or value < 0 or (maximum is not None and value > maximum):
        raise IntegrityError("metric must be within its finite range or UNKNOWN", field=name)


def _byte_metric(value: Any, name: str) -> None:
    if value != UNKNOWN and (not _number(value) or not isinstance(value, int) or value < 0):
        raise IntegrityError("byte metric must be a non-negative integer or UNKNOWN", field=name)


@dataclass(frozen=True)
class MachineObservation:
    """Aggregate evidence from one collector clock reading, never invented zeros."""

    observed_at: float
    source: str
    platform: str
    cpu_busy_pct: Any = UNKNOWN
    cpu_count: Any = UNKNOWN
    physical_mem_mb: Any = UNKNOWN
    load_avg_1m: Any = UNKNOWN
    mem_pressure_level: Any = UNKNOWN
    mem_free_pct: Any = UNKNOWN
    swap_used_mb: Any = UNKNOWN
    gpu_util_pct: Any = UNKNOWN
    thermal: Any = UNKNOWN
    disk_mb_s: Any = UNKNOWN
    on_battery: Any = UNKNOWN
    battery_pct: Any = UNKNOWN
    low_power_mode: Any = UNKNOWN
    notes: tuple[str, ...] = ()
    disk_free_bytes: Any = UNKNOWN
    disk_total_bytes: Any = UNKNOWN

    def __post_init__(self) -> None:
        if not _number(self.observed_at) or self.source not in (SOURCE, RECORDED):
            raise IntegrityError("observation clock or source is invalid")
        if not isinstance(self.platform, str):
            raise IntegrityError("observation platform must be text")
        for name in NUMERIC_METRICS:
            _metric(getattr(self, name), name, 100 if name in PERCENTAGES else None)
        for name in ("disk_free_bytes", "disk_total_bytes"):
            _byte_metric(getattr(self, name), name)
        if self.mem_pressure_level not in (UNKNOWN, "NORMAL", "WARN", "CRITICAL"):
            raise IntegrityError("memory pressure enum is invalid")
        if self.thermal not in (UNKNOWN, "NOMINAL", "WARNING", "THROTTLED"):
            raise IntegrityError("thermal enum is invalid")
        for name in ("on_battery", "low_power_mode"):
            value = getattr(self, name)
            if value != UNKNOWN and not isinstance(value, bool):
                raise IntegrityError("observation boolean is invalid", field=name)
        if not isinstance(self.notes, (list, tuple)) or any(
            not isinstance(note, str) for note in self.notes
        ):
            raise IntegrityError("observation notes must be text")


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _parsed_number(text: str, maximum: float | None = None) -> Any:
    try:
        value = float(text)
        if _number(value) and value >= 0 and (maximum is None or value <= maximum):
            return value
    except (ValueError, OverflowError):
        pass
    return UNKNOWN


def parse_cpu(text: str) -> Any:
    """Read busy percentage from the second top CPU sample."""
    pattern = rf"CPU usage:\s*({NUMBER})% user,\s*({NUMBER})% sys,\s*({NUMBER})% idle"
    samples = re.findall(pattern, _text(text))
    if len(samples) < 2:
        return UNKNOWN
    values = [_parsed_number(value, 100) for value in samples[-1]]
    return 100 - values[2] if UNKNOWN not in values else UNKNOWN


def parse_cpu_count(text: str) -> Any:
    """Read a non-negative integer CPU count."""
    try:
        stripped = _text(text).strip()
        if not re.fullmatch(r"[0-9]+", stripped):
            return UNKNOWN
        count = int(stripped)
        return count if _number(count) else UNKNOWN
    except (ValueError, OverflowError):
        return UNKNOWN


def parse_physical(text: str) -> Any:
    """Convert the physical byte count to MB."""
    count = parse_cpu_count(text)
    return _parsed_number(str(count / 1048576)) if _number(count) else UNKNOWN


def parse_load(text: str) -> Any:
    """Read the informational one-minute load, without using it for capacity."""
    match = re.search(rf"\{{\s*({NUMBER})(?=\s)", _text(text))
    return _parsed_number(match[1]) if match else UNKNOWN


def parse_pressure(text: str) -> str:
    """Translate the three documented memory-pressure values."""
    return {"1": "NORMAL", "2": "WARN", "4": "CRITICAL"}.get(_text(text).strip(), UNKNOWN)


def parse_mem(text: str) -> Any:
    """Read the system-wide free-memory percentage."""
    match = re.search(rf"System-wide memory free percentage:\s*({NUMBER})%", _text(text))
    return _parsed_number(match[1], 100) if match else UNKNOWN


def parse_swap(text: str) -> Any:
    """Read used swap in MB, accepting either M or G units."""
    match = re.search(rf"used\s*=\s*({NUMBER})\s*([MG])\b", _text(text), re.I)
    if not match:
        return UNKNOWN
    value = _parsed_number(match[1])
    if value == UNKNOWN:
        return UNKNOWN
    return _parsed_number(str(value * (1024 if match[2].upper() == "G" else 1)))


def parse_gpu(text: str) -> Any:
    """Read the busiest accelerator's device utilization, or UNKNOWN."""
    pattern = rf'"Device Utilization %"\s*=\s*({NUMBER})(?=[\s,}}]|$)'
    values = re.findall(pattern, _text(text))
    parsed = [_parsed_number(value, 100) for value in values]
    return max(parsed) if parsed and UNKNOWN not in parsed else UNKNOWN


def parse_thermal(text: str) -> str:
    """Read real warning-level lines, requiring both nominal lines for NOMINAL."""
    text = _text(text)
    speed = re.search(r"^\s*CPU_Speed_Limit\s*=\s*([0-9]+)\s*$", text, re.M)
    if speed and _parsed_number(speed[1]) != UNKNOWN and float(speed[1]) < 100:
        return "THROTTLED"
    nominal = []
    for signal in ("Thermal", "Performance"):
        match = re.search(
            rf"^\s*{signal} Warning Level\s*=\s*([0-9]+)\s*$", text, re.I | re.M
        )
        if match:
            value = _parsed_number(match[1])
            if value != UNKNOWN and value > 0:
                return "WARNING"
            nominal.append(value == 0)
        else:
            note = f"No {signal.lower()} warning level has been recorded"
            nominal.append(note.lower() in text.lower())
    return "NOMINAL" if all(nominal) else UNKNOWN


def parse_disk(text: str) -> Any:
    """Sum MB/s columns from the second iostat data sample."""
    lines = [line for line in _text(text).splitlines() if re.match(r"^\s*[0-9]", line)]
    if len(lines) < 2:
        return UNKNOWN
    columns = [_parsed_number(value) for value in lines[-1].split()]
    if len(columns) < 3 or len(columns) % 3 or UNKNOWN in columns:
        return UNKNOWN
    return _parsed_number(str(sum(columns[2::3])))


def parse_battery(text: str) -> tuple[Any, Any]:
    """Read power source and charge independently, retaining missing evidence."""
    text = _text(text)
    source = UNKNOWN
    if "Battery Power" in text:
        source = True
    elif "AC Power" in text:
        source = False
    match = re.search(rf"(?<![\d.+-])({NUMBER})%", text)
    charge = _parsed_number(match[1], 100) if match else UNKNOWN
    return source, charge


def parse_low(text: str) -> Any:
    """Project only the power-mode key, accepting both system spellings."""
    match = re.search(r"^\s*(?:lowpowermode|powermode)\s+([0-9]+)\s*$", _text(text), re.M)
    return {"0": False, "1": True, "2": False}.get(match[1], UNKNOWN) if match else UNKNOWN


PARSERS = {
    "cpu_busy_pct": parse_cpu, "cpu_count": parse_cpu_count,
    "physical_mem_mb": parse_physical, "load_avg_1m": parse_load,
    "mem_pressure_level": parse_pressure, "mem_free_pct": parse_mem,
    "swap_used_mb": parse_swap, "gpu_util_pct": parse_gpu, "thermal": parse_thermal,
    "disk_mb_s": parse_disk, "battery": parse_battery, "low_power_mode": parse_low,
}


def _runner(argv: list[str], timeout: float) -> tuple[int | None, str]:
    """Run one allowlisted command; the status is RUNNER_FAILED if the runner itself failed."""
    if not argv or argv[0] not in {value[0] for value in COMMANDS.values()} | {"/bin/ps"}:
        return RUNNER_FAILED, ""
    try:
        completed = subprocess.run(
            argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, errors="replace", timeout=timeout,
            check=False, shell=False,
            env={"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LC_ALL": "C"},
        )
        return completed.returncode, completed.stdout
    except (OSError, subprocess.TimeoutExpired, UnicodeError):
        return RUNNER_FAILED, ""


def observe(*, run: Callable | None = None, clock: Callable | None = None,
            volume: str | Path | None = None) -> MachineObservation:
    """Collect once with bounded nonprivileged commands and no process inventory.

    A custom runner is called as run(argv, timeout) and returns (status, stdout). It returns
    (RUNNER_FAILED, "") when the runner itself failed, and the command's own exit code otherwise.
    Any status other than 0 makes that metric UNKNOWN.
    """
    observed_at = (clock or time.time)()
    metrics = {}
    notes = []
    try:
        measured_volume = Path.home() if volume is None else volume
        capacity = os.statvfs(measured_volume)
        # f_bavail measures physically free space; purgeable space is deliberately excluded.
        metrics["disk_free_bytes"] = capacity.f_bavail * capacity.f_frsize
        metrics["disk_total_bytes"] = capacity.f_blocks * capacity.f_frsize
        notes.append("storage volume: home" if volume is None
                     else f"storage volume: {volume}")
    except Exception as exc:
        notes.append(f"storage: volume capacity unavailable ({type(exc).__name__})")
    if sys.platform != "darwin":
        return MachineObservation(
            observed_at, SOURCE, sys.platform, **metrics,
            notes=tuple((*notes, "unsupported platform"))
        )
    runner = run or _runner
    for name, (path, arguments) in COMMANDS.items():
        try:
            status, text = runner([path, *arguments], 3)
        except (OSError, subprocess.TimeoutExpired, UnicodeError):
            status, text = RUNNER_FAILED, ""
        if status != 0:
            notes.append(name + ": command unavailable")
            continue
        value = PARSERS[name](text)
        # Raw pmset output may name assertion holders. Store only the parsed key.
        if name == "battery":
            metrics["on_battery"], metrics["battery_pct"] = value
        else:
            metrics[name] = value
    return MachineObservation(observed_at, SOURCE, sys.platform, **metrics, notes=tuple(notes))


@dataclass(frozen=True)
class Thresholds:
    """Closed, ordered enter and exit thresholds for conservative decisions."""

    stale_after_s: float = 900
    sustained_window_s: float = 600
    recover_after: int = 3
    cpu_yellow: float = 55
    cpu_yellow_exit: float = 45
    cpu_red: float = 80
    cpu_red_exit: float = 70
    cpu_critical: float = 95
    gpu_yellow: float = 40
    gpu_yellow_exit: float = 30
    gpu_red: float = 75
    gpu_red_exit: float = 65
    mem_yellow: float = 20
    mem_yellow_exit: float = 25
    mem_red: float = 10
    mem_red_exit: float = 15
    mem_critical: float = 5
    swap_red: float = 512
    swap_critical: float = 2048
    battery_red_pct: float = 20
    light_aggregate_cpu_cores: float = 1
    light_aggregate_rss_mb: float = 2048
    red_negligible_cpu_cores: float = 0.25
    red_negligible_rss_mb: float = 512
    disk_yellow: float = 200
    disk_yellow_exit: float = 150
    disk_red: float = 600
    disk_red_exit: float = 450
    # Warning adds advice; below critical, NORMAL/HEAVY defer; every task defers if
    # free - reserved - margin * estimate < floor. Free is physical statvfs f_bavail * f_frsize, excluding purgeable/"available" space.
    storage_warn_bytes: int = 50 * 1024 ** 3
    storage_critical_bytes: int = 30 * 1024 ** 3
    storage_dispatch_floor_bytes: int = 30 * 1024 ** 3
    storage_margin: float = 3
    storage_unknown_estimate_bytes: int = 8 * 1024 ** 3
    storage_light_allowance_bytes: int = 256 * 1024 ** 2

    def __post_init__(self) -> None:
        for name, value in asdict(self).items():
            if not _number(value) or value < 0:
                raise IntegrityError("thresholds must be finite non-negative numbers", field=name)
            if name.startswith(("cpu_", "gpu_", "mem_", "battery_")) and value > 100:
                raise IntegrityError("percentage threshold exceeds 100", field=name)
        for name in ("storage_warn_bytes", "storage_critical_bytes",
                     "storage_dispatch_floor_bytes", "storage_unknown_estimate_bytes",
                     "storage_light_allowance_bytes"):
            _byte_metric(getattr(self, name), name)
        for name in ("storage_unknown_estimate_bytes", "storage_light_allowance_bytes"):
            if getattr(self, name) == 0:
                raise IntegrityError("storage UNKNOWN stand-in must be positive", field=name)
        if self.storage_margin < 1:
            raise IntegrityError("storage_margin must be at least one", field="storage_margin")
        if not (self.storage_dispatch_floor_bytes <= self.storage_critical_bytes
                <= self.storage_warn_bytes):
            raise IntegrityError("storage thresholds must be ordered")
        if self.stale_after_s < MIN_STALE_AFTER_S:
            raise IntegrityError("stale_after_s must be at least MIN_STALE_AFTER_S",
                                 field="stale_after_s")
        if not isinstance(self.recover_after, int) or isinstance(self.recover_after, bool):
            raise IntegrityError("recover_after must be an integer")
        if self.recover_after < 1:
            raise IntegrityError("recover_after must be positive")
        for signal in ("cpu", "gpu", "disk"):
            yellow = getattr(self, signal + "_yellow")
            red = getattr(self, signal + "_red")
            if not (getattr(self, signal + "_yellow_exit") < yellow < red
                    and getattr(self, signal + "_red_exit") < red
                    and getattr(self, signal + "_yellow_exit")
                    < getattr(self, signal + "_red_exit")):
                raise IntegrityError("rising thresholds and exits must be ordered", field=signal)
        if not self.cpu_red < self.cpu_critical or not self.swap_red < self.swap_critical:
            raise IntegrityError("critical thresholds must exceed red")
        if not (self.mem_critical < self.mem_red < self.mem_yellow
                and self.mem_red < self.mem_red_exit < self.mem_yellow_exit
                and self.mem_yellow < self.mem_yellow_exit):
            raise IntegrityError("free-memory thresholds and exits must be ordered")


@dataclass(frozen=True)
class ModeReading:
    """Current mode with its holds and newest capacity evidence.

    reasons lists every hold, also those below the mode. steps_to_recover is the fewest
    further calm consecutive samples that reach GREEN, each within stale_after_s of the one
    before; it is None for GREEN. future_dropped counts observations dated after now, which
    are ignored.
    """

    mode: str
    reasons: tuple[str, ...]
    unknowns: tuple[str, ...]
    observed_at: Any
    sustained_window_s: float = 600
    cpu_count: Any = UNKNOWN
    physical_mem_mb: Any = UNKNOWN
    gpu_util_pct: Any = UNKNOWN
    thermal: Any = UNKNOWN
    steps_to_recover: Any = None
    future_dropped: int = 0
    disk_free_bytes: Any = UNKNOWN


@dataclass(frozen=True)
class _Rule:
    signal: str
    level: int
    field: str
    enter: str
    enter_value: Any
    exit: str
    exit_value: Any
    sustained: bool = False


# Exactly one exit for each (signal, level). All holding reasons use this table.
RECOVERY_RULES = {
    "cpu_busy_pct_YELLOW": _Rule("cpu", 1, "cpu_busy_pct", "ge", "cpu_yellow",
                                "lt", "cpu_yellow_exit", True),
    "cpu_busy_pct_RED": _Rule("cpu", 2, "cpu_busy_pct", "ge", "cpu_red",
                             "lt", "cpu_red_exit", True),
    "CPU_CRITICAL": _Rule("cpu", 3, "cpu_busy_pct", "ge", "cpu_critical",
                          "lt", "cpu_critical", True),
    "gpu_util_pct_YELLOW": _Rule("gpu", 1, "gpu_util_pct", "ge", "gpu_yellow",
                                "lt", "gpu_yellow_exit", True),
    "gpu_util_pct_RED": _Rule("gpu", 2, "gpu_util_pct", "ge", "gpu_red",
                             "lt", "gpu_red_exit", True),
    "disk_mb_s_YELLOW": _Rule("disk", 1, "disk_mb_s", "ge", "disk_yellow",
                             "lt", "disk_yellow_exit", True),
    "disk_mb_s_RED": _Rule("disk", 2, "disk_mb_s", "ge", "disk_red",
                          "lt", "disk_red_exit", True),
    "MEMORY_YELLOW": _Rule("memory", 1, "mem_free_pct", "le", "mem_yellow",
                           "gt", "mem_yellow_exit"),
    "MEMORY_RED": _Rule("memory", 2, "mem_free_pct", "le", "mem_red", "gt", "mem_red_exit"),
    "MEMORY_CRITICAL": _Rule("memory", 3, "mem_free_pct", "le", "mem_critical",
                             "gt", "mem_critical"),
    "MEM_PRESSURE_WARN": _Rule("pressure", 2, "mem_pressure_level", "eq", "WARN",
                               "eq", "NORMAL"),
    "MEM_PRESSURE_CRITICAL": _Rule("pressure", 3, "mem_pressure_level", "eq", "CRITICAL",
                                   "eq", "NORMAL"),
    "SWAP_GROWTH_RED": _Rule("swap", 2, "swap_growth", "ge", "swap_red", "lt", "swap_red"),
    "SWAP_GROWTH_CRITICAL": _Rule("swap", 3, "swap_growth", "ge", "swap_critical",
                                  "lt", "swap_red"),
    "THERMAL_WARNING": _Rule("thermal", 2, "thermal", "eq", "WARNING", "eq", "NOMINAL"),
    "THERMAL_THROTTLED": _Rule("thermal", 3, "thermal", "eq", "THROTTLED", "eq", "NOMINAL"),
    "POWER": _Rule("power", 1, "on_battery", "power_enter", None, "power_exit", None),
    "LOW_BATTERY": _Rule("battery", 2, "battery_pct", "battery_enter", "battery_red_pct",
                         "battery_exit", "battery_red_pct"),
    "CPU_UNKNOWN": _Rule("unknown_cpu", 1, "cpu_busy_pct", "cpu_unknown", None, "clear", None),
    "MEM_FREE_UNKNOWN": _Rule("unknown_free", 1, "mem_free_pct", "memory_unknown", None,
                              "clear", None),
    "MEM_PRESSURE_UNKNOWN": _Rule("unknown_pressure", 1, "mem_pressure_level",
                                  "memory_unknown", None, "clear", None),
    "CPU_UNKNOWN_RED": _Rule("unknown_cpu", 2, "cpu_busy_pct", "core_unknown", None,
                             "clear", None),
    "MEM_FREE_UNKNOWN_RED": _Rule("unknown_free", 2, "mem_free_pct", "core_unknown", None,
                                  "clear", None),
    "MEM_PRESSURE_UNKNOWN_RED": _Rule("unknown_pressure", 2, "mem_pressure_level",
                                      "core_unknown", None, "clear", None),
    "NO_FRESH_OBSERVATION": _Rule("freshness", 2, "observed_at", "never", None, "fresh", None),
}


def _predicate(rule, observation, growth, thresholds, *, exiting):
    operation = rule.exit if exiting else rule.enter
    target = rule.exit_value if exiting else rule.enter_value
    if isinstance(target, str) and hasattr(thresholds, target):
        target = getattr(thresholds, target)
    value = growth if rule.field == "swap_growth" else getattr(observation, rule.field)
    if operation == "never":
        return False
    if operation == "fresh":
        return True
    if operation == "power_enter":
        return observation.on_battery is True or observation.low_power_mode is True
    if operation == "power_exit":
        return observation.on_battery is False and observation.low_power_mode is not True
    if operation == "battery_enter":
        return observation.on_battery is True and value != UNKNOWN and value < target
    if operation == "battery_exit":
        return observation.on_battery is False or (value != UNKNOWN and value >= target + 5)
    if operation == "cpu_unknown":
        return value == UNKNOWN
    memory_unknown = (observation.mem_free_pct == UNKNOWN
                      and observation.mem_pressure_level == UNKNOWN)
    if operation == "memory_unknown":
        return memory_unknown
    if operation == "core_unknown":
        return observation.cpu_busy_pct == UNKNOWN and memory_unknown
    if operation == "clear":
        # An unknown reason leaves when the condition that raised it is false.
        return not _predicate(rule, observation, growth, thresholds, exiting=False)
    if value == UNKNOWN:
        return False
    if operation == "eq":
        return value == target
    if operation == "ge":
        return value >= target
    if operation == "le":
        return value <= target
    if operation == "lt":
        return value < target
    if operation == "gt":
        return value > target
    return False


def _swap_growth(previous, observation):
    if previous is None or UNKNOWN in (previous.swap_used_mb, observation.swap_used_mb):
        return UNKNOWN
    return observation.swap_used_mb - previous.swap_used_mb


def _zero_streaks() -> dict:
    return dict.fromkeys(RECOVERY_RULES, 0)


def _last_three() -> deque:
    return deque(maxlen=3)


@dataclass
class _Replay:
    """Mutable replay state: the mode level, every hold and the running streaks."""

    level: int = 0
    held: set = field(default_factory=set)
    streaks: dict = field(default_factory=_zero_streaks)
    recent: deque = field(default_factory=_last_three)

    def holds_at(self, level: int) -> set:
        """Return the holds that set exactly this level."""
        return {reason for reason in self.held if RECOVERY_RULES[reason].level == level}


def _advance(state, observation, growth, thresholds, *, gap):
    if gap:
        # Freshness is a property of a step: a long gap forgets streaks, never holds.
        state.recent.clear()
        state.streaks = _zero_streaks()
    state.recent.append(observation)
    while observation.observed_at - state.recent[0].observed_at > thresholds.sustained_window_s:
        state.recent.popleft()
    entering = set()
    for reason, rule in RECOVERY_RULES.items():
        crossed = _predicate(rule, observation, growth, thresholds, exiting=False)
        if rule.sustained and crossed:
            # A single spike of a sustained signal reaches YELLOW at most.
            breaches = sum(
                _predicate(rule, sample, UNKNOWN, thresholds, exiting=False)
                for sample in state.recent
            )
            crossed = breaches >= 2 if rule.level > 1 else breaches >= 1
        if crossed:
            entering.add(reason)
        exited = _predicate(rule, observation, growth, thresholds, exiting=True)
        state.streaks[reason] = state.streaks[reason] + 1 if exited else 0
    # Holds are kept per reason, so escalating never clears a lower one.
    state.held |= entering
    ceiling = max((RECOVERY_RULES[reason].level for reason in entering), default=0)
    needed = thresholds.recover_after
    top = state.holds_at(state.level)
    stepping = False
    if ceiling < state.level:
        if top:
            stepping = all(state.streaks[reason] >= needed for reason in top)
        else:
            # An empty level still needs its own window of consecutive observations.
            stepping = state.streaks["NO_FRESH_OBSERVATION"] >= needed
    carried = set()
    if stepping:
        signals = {RECOVERY_RULES[reason].signal for reason in top}
        # A rule released early while its signal held the level above is held again if it slipped.
        carried = {
            reason for reason, rule in RECOVERY_RULES.items()
            if rule.level == state.level - 1 and rule.signal in signals
            and state.streaks[reason] < needed
        }
    state.held -= {
        reason for reason in state.held
        if RECOVERY_RULES[reason].level < state.level and state.streaks[reason] >= needed
    }
    state.level = max(state.level, ceiling)
    if stepping:
        state.held = (state.held - top) | carried
        state.level -= 1
        state.streaks = _zero_streaks()


def _steps_to_recover(state, recover_after, newest, *, stale):
    if state.level == 0:
        return 1 if stale else None
    # With no swap figure to compare against, the first calm sample shows no growth.
    lag = 1 if newest is not None and newest.swap_used_mb == UNKNOWN else 0
    top = state.holds_at(state.level)
    if top:
        first = max(
            recover_after - (0 if stale else state.streaks[reason])
            + (lag if RECOVERY_RULES[reason].field == "swap_growth" else 0)
            for reason in top
        )
    else:
        first = recover_after - (0 if stale else state.streaks["NO_FRESH_OBSERVATION"])
    # Every level below the first costs a full window, as its streaks restart.
    return max(1, first) + (state.level - 1) * recover_after


def classify(
    history: Sequence[MachineObservation], thresholds: Thresholds = Thresholds(), *,
    now: float,
) -> ModeReading:
    """Replay the last 2000 distinct timestamps, preserving holds across gaps.

    Sorting is O(n log n), collapse is O(n), and replay is O(2000 * rules).
    Observations dated after now are dropped and counted. A gap above
    stale_after_s resets the streaks but not the holds, and only the newest
    observation is judged against now: if it is stale the reading is RED with
    NO_FRESH_OBSERVATION and the replayed holds.
    """
    if not _number(now):
        raise IntegrityError("classification now must be finite")
    usable = [observation for observation in history if observation.observed_at <= now]
    unique = {observation.observed_at: observation for observation in usable}
    ordered = sorted(unique.values(), key=lambda observation: observation.observed_at)[-MAX_REPLAY:]
    state = _Replay()
    before = None
    for observation in ordered:
        gap = (before is not None
               and observation.observed_at - before.observed_at > thresholds.stale_after_s)
        _advance(state, observation, _swap_growth(before, observation), thresholds, gap=gap)
        before = observation
    dropped = len(history) - len(usable)
    if not ordered or now - ordered[-1].observed_at > thresholds.stale_after_s:
        return ModeReading(
            MODES[max(2, state.level)], ("NO_FRESH_OBSERVATION", *sorted(state.held)), METRICS,
            None, thresholds.sustained_window_s,
            steps_to_recover=_steps_to_recover(
                state, thresholds.recover_after, ordered[-1] if ordered else None, stale=True
            ),
            future_dropped=dropped,
        )
    newest = ordered[-1]
    unknowns = tuple(name for name in METRICS if getattr(newest, name) == UNKNOWN)
    return ModeReading(
        MODES[state.level], tuple(sorted(state.held)), unknowns, newest.observed_at,
        thresholds.sustained_window_s, newest.cpu_count, newest.physical_mem_mb,
        newest.gpu_util_pct, newest.thermal,
        _steps_to_recover(state, thresholds.recover_after, newest, stale=False), dropped,
        newest.disk_free_bytes,
    )


@dataclass(frozen=True)
class Workload:
    """Only coordinator-recorded PIDs and safe-stop facts for one launched task.

    started_at is recorded at, or less than 5 s before, the spawn of every recorded PID,
    never at enqueue time: a recorded PID whose process started later is treated as a
    reused PID belonging to someone else. A child spawned later by a wrapper must be
    recorded with its own launch moment in a separate Workload.
    """

    task_id: str
    resource_class: str
    pids: tuple[int, ...]
    started_at: float
    interruptible: bool = False
    checkpointable: bool = False
    safe_stop: str = ""


@dataclass(frozen=True)
class TaskProfile:
    """Declared authority, dependencies and peak demand for one proposed task."""

    task_id: str
    resource_class: str
    local_execution: bool = True
    gpu_demand: bool = False
    est_duration_s: Any = UNKNOWN
    peak_cpu_cores: Any = UNKNOWN
    peak_rss_mb: Any = UNKNOWN
    interruptible: bool = False
    checkpointable: bool = False
    depends_on: tuple[str, ...] = ()
    priority: int = 0
    authorization: str = "AUTHORIZED"
    est_disk_bytes: Any = UNKNOWN

    def __post_init__(self) -> None:
        if (not isinstance(self.task_id, str) or not self.task_id
                or self.resource_class not in CLASSES):
            raise IntegrityError("task identity or resource class is invalid")
        if self.authorization not in ("AUTHORIZED", "NOT_AUTHORIZED", "NEEDS_FOUNDER"):
            raise IntegrityError("task authorization is invalid")
        for name in ("local_execution", "gpu_demand", "interruptible", "checkpointable"):
            if not isinstance(getattr(self, name), bool):
                raise IntegrityError("task boolean is invalid", field=name)
        for name in ("est_duration_s", "peak_cpu_cores", "peak_rss_mb"):
            _metric(getattr(self, name), name)
        _byte_metric(self.est_disk_bytes, "est_disk_bytes")
        if not isinstance(self.depends_on, (list, tuple)) or any(
            not isinstance(task_id, str) for task_id in self.depends_on
        ):
            raise IntegrityError("task dependencies must be ids")
        if isinstance(self.priority, bool) or not isinstance(self.priority, int):
            raise IntegrityError("task priority must be an integer")


@dataclass(frozen=True)
class DatePolicy:
    """Class permissions by strict calendar date in a named IANA zone."""

    rules: tuple[dict, ...]
    zone: str = "Europe/Rome"

    def __post_init__(self) -> None:
        _policy_rules(self.rules, self.zone)


@dataclass(frozen=True)
class Admission:
    """One decision and coordinator advice, without dispatch or waiting."""

    verdict: str
    reason_class: str
    why: str
    reconsider_after_s: Any = None
    advice: tuple[str, ...] = ()


def backoff(attempt: int, *, cap: float = BACKOFF_CAP_S) -> float:
    """Return bounded coordinator reconsideration advice in seconds.

    A direct caller gets the plain 1800 s cap. admit passes a cap that keeps the advice
    within what lets a coordinator sampling at that cadence recover (see _recovery_cap).
    """
    if not isinstance(attempt, int) or isinstance(attempt, bool) or attempt < 0:
        raise IntegrityError("attempt must be a non-negative integer")
    if not _number(cap) or cap < 0:
        raise IntegrityError("backoff cap must be a finite non-negative number")
    return min(60 * 2 ** min(attempt, 5), cap)


def _recovery_cap(thresholds: Thresholds) -> int:
    """Return the longest advised wait that keeps consecutive samples within stale_after_s."""
    return max(1, min(BACKOFF_CAP_S, math.floor(RECOVERY_CADENCE * thresholds.stale_after_s)))


def _elapsed(text):
    match = re.fullmatch(r"(?:(\d+)-)?(?:(\d+):)?(\d+):(\d+)", text)
    if not match:
        return UNKNOWN
    try:
        days, hours, minutes, seconds = (int(value or 0) for value in match.groups())
        elapsed = days * 86400 + hours * 3600 + minutes * 60 + seconds
        return elapsed if _number(elapsed) else UNKNOWN
    except (ValueError, OverflowError):
        return UNKNOWN


def measure_workloads(workloads: Sequence[Workload], *, run: Callable | None = None) -> dict:
    """Measure explicit PIDs, checking elapsed time against the recorded launch.

    A workload whose PIDs are all gone is EXITED_OUTCOME_UNKNOWN. With some live
    and some gone, the live figures are reported with state PARTIAL and gone_pids.
    A workload with no recorded PID is UNKNOWN: nothing shows that it exited, and an
    exited reading would release its capacity in admit.
    A custom runner follows the contract of observe: (RUNNER_FAILED, "") for its own
    failure, which makes every workload UNKNOWN, and (exit code, stdout) otherwise.
    """
    recorded = []
    for workload in workloads:
        if not _number(workload.started_at):
            raise IntegrityError("workload started_at must be finite")
        for process_id in workload.pids:
            if isinstance(process_id, bool) or not isinstance(process_id, int) or process_id <= 0:
                raise IntegrityError("workload PIDs must be positive recorded integers")
            recorded.append(process_id)
    unknown = {workload.task_id: UNKNOWN for workload in workloads}
    if not recorded:
        return unknown
    pids = ",".join(str(process_id) for process_id in sorted(set(recorded)))
    clock = time.time()
    try:
        status, text = (run or _runner)(
            ["/bin/ps", "-o", "pid=,pcpu=,rss=,etime=", "-p", pids], 3
        )
    except (OSError, subprocess.TimeoutExpired, UnicodeError):
        return unknown
    # ps exits 1 with no output when none of the requested PIDs exist.
    if status == 1 and not _text(text).strip():
        return {workload.task_id: "EXITED_OUTCOME_UNKNOWN" if workload.pids else UNKNOWN
                for workload in workloads}
    if status != 0:
        return unknown
    parsed = {}
    for line in _text(text).splitlines():
        columns = line.split()
        if not columns:
            continue
        if len(columns) != 4:
            return unknown
        process_id = parse_cpu_count(columns[0])
        cpu = _parsed_number(columns[1])
        rss = _parsed_number(columns[2])
        elapsed = _elapsed(columns[3])
        if UNKNOWN in (process_id, cpu, rss, elapsed):
            return unknown
        parsed[process_id] = (cpu / 100, rss / 1024, clock - elapsed)
    if not parsed:
        return unknown
    measured = {}
    for workload in workloads:
        # A PID that started after the recorded launch belongs to another process.
        live = [process_id for process_id in workload.pids if process_id in parsed
                and parsed[process_id][2] <= workload.started_at + 5]
        gone = [process_id for process_id in workload.pids if process_id not in live]
        if not workload.pids:
            measured[workload.task_id] = UNKNOWN
            continue
        if not live:
            measured[workload.task_id] = "EXITED_OUTCOME_UNKNOWN"
            continue
        measured[workload.task_id] = {
            "cpu_cores": sum(parsed[process_id][0] for process_id in live),
            "rss_mb": sum(parsed[process_id][1] for process_id in live),
        }
        if gone:
            measured[workload.task_id].update(state="PARTIAL", gone_pids=sorted(gone))
    return measured


def _read_json(path, label):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError, OverflowError, RecursionError) as error:
        raise IntegrityError(f"{label} file is unreadable or invalid JSON") from error


def _closed(data, allowed, required, label):
    if not isinstance(data, dict) or set(data) - set(allowed) or not set(required) <= set(data):
        raise IntegrityError(f"{label} schema has unknown or missing keys")


def thresholds_from(path: str | Path | None = None) -> Thresholds:
    """Read the closed threshold schema, or use the conservative defaults."""
    if path is None:
        return Thresholds()
    data = _read_json(path, "thresholds")
    _closed(data, Thresholds.__dataclass_fields__, (), "thresholds")
    return Thresholds(**data)


def observation_from(data: dict) -> MachineObservation:
    """Validate a closed observation record before it enters replay."""
    _closed(data, MachineObservation.__dataclass_fields__,
            ("observed_at", "source", "platform"), "observation")
    notes = data.get("notes", ())
    if not isinstance(notes, (list, tuple)):
        raise IntegrityError("observation notes must be a list of text")
    return MachineObservation(**{**data, "notes": tuple(notes)})


def read_log(path: str | Path) -> tuple[list[MachineObservation], int]:
    """Read observations and count every undecodable or invalid line separately."""
    try:
        lines = Path(path).read_bytes().splitlines()
    except OSError as error:
        raise IntegrityError("observation log is unreadable") from error
    observations = []
    skipped = 0
    for line in lines:
        try:
            observations.append(observation_from(json.loads(line.decode("utf-8"))))
        except (UnicodeError, ValueError, OverflowError, RecursionError,
                IntegrityError, TypeError):
            skipped += 1
    return observations, skipped


def append_observation(path: str | Path, observation: MachineObservation) -> bool:
    """Append every observation using one write on an append-mode handle."""
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    record = json.dumps(asdict(observation), sort_keys=True) + "\n"
    with destination.open("a", encoding="utf-8") as handle:
        handle.write(record)
    return True


def _policy_rules(rules, zone):
    if not isinstance(zone, str) or not isinstance(rules, (list, tuple)):
        raise IntegrityError("date policy zone or rules are invalid")
    try:
        tz = ZoneInfo(zone)
    except (ZoneInfoNotFoundError, ValueError) as error:
        raise IntegrityError("date policy zone must be a named IANA zone") from error
    checked = []
    moments = set()
    for rule in rules:
        _closed(rule, ("from", "classes"), ("from", "classes"), "date rule")
        text = rule["from"]
        pattern = r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:T[0-9]{2}:[0-9]{2})?"
        if not isinstance(text, str) or not re.fullmatch(pattern, text):
            raise IntegrityError("date rule from must fully match YYYY-MM-DD or YYYY-MM-DDTHH:MM")
        try:
            if "T" in text:
                parsed = datetime.strptime(text, "%Y-%m-%dT%H:%M")
            else:
                parsed = datetime.combine(date.fromisoformat(text), datetime_time.min)
        except ValueError as error:
            raise IntegrityError("date rule from must be a real date and time") from error
        if not 1900 <= parsed.year <= 2100:
            raise IntegrityError("date rule year is outside the supported range")
        date_only = "T" not in text
        valid = []
        for _ in range(1441 if date_only else 1):
            candidates = [parsed.replace(tzinfo=tz, fold=fold) for fold in (0, 1)]
            try:
                valid = [candidate for candidate in candidates
                         if candidate.astimezone(timezone.utc).astimezone(tz).replace(tzinfo=None)
                         == parsed]
            except (OverflowError, OSError, ValueError) as error:
                raise IntegrityError("date rule cannot be resolved in its timezone") from error
            if valid or not date_only:
                break
            parsed += timedelta(minutes=1)
        if not valid:
            raise IntegrityError("date rule from falls in a nonexistent local time")
        try:
            start = min(valid, key=datetime.timestamp)
            moment = start.timestamp()
        except (OverflowError, OSError, ValueError) as error:
            raise IntegrityError("date rule is outside the supported timestamp range") from error
        if moment in moments:
            raise IntegrityError("date policy refuses duplicate moments")
        moments.add(moment)
        classes = rule["classes"]
        if not isinstance(classes, (list, tuple)) or any(value not in CLASSES for value in classes):
            raise IntegrityError("date classes must be a list of known classes")
        checked.append((start, tuple(classes)))
    return sorted(checked, key=lambda item: item[0].timestamp())


def date_policy_from(data: dict) -> DatePolicy:
    """Read strict calendar rules without accepting compact or week dates."""
    _closed(data, ("rules", "zone"), ("rules",), "date policy")
    if not isinstance(data["rules"], list):
        raise IntegrityError("date policy rules must be a list")
    return DatePolicy(tuple(data["rules"]), data.get("zone", "Europe/Rome"))


def _date_allows(policy, resource_class, now):
    zone = ZoneInfo(policy.zone)
    try:
        local = datetime.fromtimestamp(now, zone)
    except (ValueError, OverflowError, OSError) as error:
        raise IntegrityError("date policy now is outside the supported calendar") from error
    rules = _policy_rules(policy.rules, policy.zone)
    applied = ()
    for start, classes in rules:
        if start.timestamp() <= now:
            applied = classes
    if resource_class in applied:
        return True, None
    for start, classes in rules:
        if start.timestamp() > now and resource_class in classes:
            return False, max(0, start.timestamp() - now)
    return False, None


def task_from(data: dict) -> TaskProfile:
    """Read a closed profile with typed authority and demand fields."""
    _closed(data, TaskProfile.__dataclass_fields__, ("task_id", "resource_class"), "task")
    return TaskProfile(**data)


def _get(workload, name, default=UNKNOWN):
    if isinstance(workload, dict):
        return workload.get(name, default)
    return getattr(workload, name, default)


def _resource_class(workload):
    declared = _get(workload, "resource_class")
    return declared if declared in CLASSES else "HEAVY"


def _coerced(workload):
    declared = _get(workload, "resource_class")
    return declared not in CLASSES or _get(workload, "class_coerced") is True


def _figures_unknown(workload):
    return any(
        _get(workload, measured) == UNKNOWN and _get(workload, declared) == UNKNOWN
        for measured, declared in (("cpu_cores", "peak_cpu_cores"), ("rss_mb", "peak_rss_mb"))
    )


def _workload_values(workload):
    values = []
    for measured, declared, fallback in (
        ("cpu_cores", "peak_cpu_cores", 0.25), ("rss_mb", "peak_rss_mb", 512),
    ):
        value = _get(workload, measured)
        if value == UNKNOWN:
            value = _get(workload, declared)
        if value == UNKNOWN:
            value = fallback
        _metric(value, measured)
        values.append(value)
    return tuple(values)


def _measurement_state(item):
    state = item.get("state")
    if state is not None and state not in MEASUREMENT_STATES:
        raise IntegrityError("active state is not one measure_workloads reports", field="state")
    pids = item.get("gone_pids")
    if (pids is not None) != (state == "PARTIAL"):
        raise IntegrityError("active gone_pids belong to, and are required by, state PARTIAL")
    if pids is not None and (not isinstance(pids, list) or not pids or any(
        isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0 for pid in pids
    )):
        raise IntegrityError("active gone_pids must be a list of positive PIDs", field="gone_pids")


def active_from(data: list[dict]) -> list[dict]:
    """Copy active facts, conservatively normalizing unlisted or absent classes."""
    if not isinstance(data, list):
        raise IntegrityError("active workloads must be a list")
    allowed = {"task_id", "resource_class", "cpu_cores", "rss_mb", "peak_cpu_cores",
               "peak_rss_mb", "checkpointable", "safe_stop", "started_at", "class_coerced",
               "state", "gone_pids", "reserved_disk_bytes"}
    copied = []
    for item in data:
        _closed(item, allowed, ("task_id",), "active workload")
        if not isinstance(item["task_id"], str) or not item["task_id"]:
            raise IntegrityError("active task id must be text")
        for name in ("cpu_cores", "rss_mb", "peak_cpu_cores", "peak_rss_mb", "started_at"):
            _metric(item.get(name, UNKNOWN), name)
        _byte_metric(item.get("reserved_disk_bytes", UNKNOWN), "reserved_disk_bytes")
        if "checkpointable" in item and not isinstance(item["checkpointable"], bool):
            raise IntegrityError("active checkpointable must be boolean")
        if "safe_stop" in item and not isinstance(item["safe_stop"], str):
            raise IntegrityError("active safe_stop must be text")
        if "class_coerced" in item and not isinstance(item["class_coerced"], bool):
            raise IntegrityError("active class_coerced must be boolean")
        _measurement_state(item)
        entry = {**item, "resource_class": _resource_class(item)}
        if _coerced(item):
            # The copy keeps the fact that the class was assumed, so admit can still name it.
            entry["class_coerced"] = True
        copied.append(entry)
    return copied


def _exited(workload):
    return _get(workload, "state") == "EXITED_OUTCOME_UNKNOWN"


def _advice(reading, active):
    advice = []
    for workload in active:
        checkpointable = _get(workload, "checkpointable", False)
        task_id = _get(workload, "task_id", "task")
        if _exited(workload):
            advice.append(f"{task_id}: exited, outcome unknown; do not assume it succeeded")
            continue
        if reading.mode == "CRITICAL" and checkpointable:
            advice.append(f"{task_id}: checkpoint at its safe stop")
        elif reading.mode == "RED" and _resource_class(workload) in ("NORMAL", "HEAVY"):
            if checkpointable:
                advice.append(f"{task_id}: checkpoint and pause at its safe stop")
            else:
                advice.append(f"{task_id}: let it finish; start nothing new")
        if _get(workload, "state") == "PARTIAL":
            gone = ", ".join(str(pid) for pid in _get(workload, "gone_pids", ()))
            advice.append(f"{task_id}: some processes are gone ({gone}); their outcome is unknown")
        if _coerced(workload):
            advice.append(f"{task_id}: resource class unknown, counted as HEAVY")
    return tuple(advice)


def admit(
    task: TaskProfile, reading: ModeReading, active: Sequence, *, done: set[str],
    date_policy: DatePolicy, now: float, budgets: dict | None = None, attempt: int = 0,
    thresholds: Thresholds = Thresholds(),
) -> Admission:
    """Apply authority, date, dependency and capacity checks in that order."""
    if reading.mode not in MODES or not _number(now):
        raise IntegrityError("admission mode or clock is invalid")
    wait = backoff(attempt, cap=_recovery_cap(thresholds))
    if budgets is not None:
        if not isinstance(budgets, dict) or set(budgets) != {"cpu_cores", "rss_mb"}:
            raise IntegrityError("budgets require CPU and RSS figures")
        for name, value in budgets.items():
            if not _number(value) or value < 0:
                raise IntegrityError("budget must be a finite non-negative number", field=name)
    advice = list(_advice(reading, active))
    # A workload that already exited holds no capacity; it is only named in the advice.
    active = [workload for workload in active if not _exited(workload)]

    def _result(verdict, reason, why, reconsider=None):
        return Admission(verdict, reason, why, reconsider, tuple(advice))

    if task.authorization != "AUTHORIZED":
        return _result("REFUSE", "AUTHORIZATION", "Task is not authorized.")
    allowed, until = _date_allows(date_policy, task.resource_class, now)
    if not allowed:
        return _result(
            "DEFER", "DATE_POLICY", "The date policy does not allow this class yet.", until
        )
    missing = [task_id for task_id in task.depends_on if task_id not in done]
    if missing:
        return _result("DEFER", "DEPENDENCY", "A required task is not complete.")
    estimate = task.est_disk_bytes
    if estimate == UNKNOWN:
        estimate = (thresholds.storage_light_allowance_bytes if task.resource_class == "LIGHT"
                    else thresholds.storage_unknown_estimate_bytes)
    reserved = 0
    for workload in active:
        reservation = _get(workload, "reserved_disk_bytes")
        _byte_metric(reservation, "reserved_disk_bytes")
        if reservation == UNKNOWN:
            reservation = (thresholds.storage_light_allowance_bytes
                           if _resource_class(workload) == "LIGHT"
                           else thresholds.storage_unknown_estimate_bytes)
        reserved += reservation
    free = reading.disk_free_bytes
    _byte_metric(free, "disk_free_bytes")
    if free == UNKNOWN:
        if task.resource_class in ("NORMAL", "HEAVY"):
            return _result("DEFER", "STORAGE_UNKNOWN",
                           "Available storage could not be observed.", wait)
        if estimate > thresholds.storage_light_allowance_bytes:
            return _result("DEFER", "STORAGE_UNKNOWN",
                           "Available storage could not be observed for this LIGHT estimate.", wait)
        advice.append("STORAGE_UNKNOWN")
    else:
        if free < thresholds.storage_critical_bytes and task.resource_class in ("NORMAL", "HEAVY"):
            return _result("DEFER", "STORAGE", f"Available storage {free} bytes is below the "
                           f"critical threshold {thresholds.storage_critical_bytes} bytes.", wait)
        projected_free = free - reserved - thresholds.storage_margin * estimate
        if projected_free < thresholds.storage_dispatch_floor_bytes:
            return _result(
                "DEFER", "STORAGE",
                f"Storage headroom is insufficient: free={free} bytes, reserved={reserved} bytes, "
                f"estimate={estimate} bytes, projected={projected_free} bytes.", wait,
            )
        if free < thresholds.storage_warn_bytes:
            advice.append("STORAGE_WARN")
    if not task.local_execution:
        if reading.mode != "CRITICAL":
            return _result("ADMIT", "REMOTE_NEGLIGIBLE", "Remote inference has no local cost.")
        return _result("DEFER", "RESOURCE_MODE", "Critical mode defers remote work.", wait)
    if reading.mode == "CRITICAL":
        return _result("DEFER", "RESOURCE_MODE", "Critical mode defers local work.", wait)
    if reading.mode == "RED":
        negligible = (task.peak_cpu_cores != UNKNOWN and task.peak_rss_mb != UNKNOWN
                      and task.peak_cpu_cores <= thresholds.red_negligible_cpu_cores
                      and task.peak_rss_mb <= thresholds.red_negligible_rss_mb)
        if task.resource_class != "LIGHT" or not negligible:
            return _result("DEFER", "RESOURCE_MODE", "RED admits only negligible LIGHT work.", wait)
    light = [workload for workload in active if _resource_class(workload) == "LIGHT"]
    light_values = [_workload_values(workload) for workload in light]
    aggregate = (sum(value[0] for value in light_values) > thresholds.light_aggregate_cpu_cores
                 or sum(value[1] for value in light_values) > thresholds.light_aggregate_rss_mb)
    blockers = [workload for workload in active if _resource_class(workload) in ("NORMAL", "HEAVY")]
    if aggregate:
        blockers.extend(light)
    if reading.mode == "YELLOW":
        if task.resource_class == "HEAVY":
            return _result("DEFER", "RESOURCE_MODE", "YELLOW mode defers HEAVY work.", wait)
        if task.resource_class == "NORMAL" and blockers:
            names = ", ".join(_get(workload, "task_id", "task") for workload in blockers)
            return _result("DEFER", "RESOURCE_MODE", "Already active: " + names + ".", wait)
    if reading.mode == "GREEN" and task.resource_class == "HEAVY":
        if reading.thermal in (UNKNOWN, "WARNING", "THROTTLED") or "thermal" in reading.unknowns:
            return _result(
                "DEFER", "RESOURCE_BUDGET", "HEAVY requires known nominal thermal.", wait
            )
        if reading.cpu_count == UNKNOWN or reading.physical_mem_mb == UNKNOWN:
            return _result(
                "DEFER", "RESOURCE_BUDGET", "HEAVY requires known machine capacity.", wait
            )
        if budgets is None:
            budgets = {"cpu_cores": reading.cpu_count / 2, "rss_mb": reading.physical_mem_mb / 2}
        if task.peak_cpu_cores == UNKNOWN or task.peak_rss_mb == UNKNOWN:
            return _result("DEFER", "RESOURCE_BUDGET", "HEAVY requires known task peaks.", wait)
        # A HEAVY workload (declared or assumed) without figures consumes the whole HEAVY budget.
        unbounded = [_get(workload, "task_id", "task") for workload in active
                     if _resource_class(workload) == "HEAVY" and _figures_unknown(workload)]
        if unbounded:
            return _result("DEFER", "RESOURCE_BUDGET",
                           "HEAVY workload without figures: " + ", ".join(unbounded) + ".",
                           wait)
        values = [_workload_values(workload) for workload in active]
        cpu_total = sum(value[0] for value in values) + task.peak_cpu_cores
        rss_total = sum(value[1] for value in values) + task.peak_rss_mb
        if cpu_total > budgets["cpu_cores"] or rss_total > budgets["rss_mb"]:
            return _result("DEFER", "RESOURCE_BUDGET", "HEAVY exceeds the machine budget.", wait)
    if task.gpu_demand and (
        reading.gpu_util_pct == UNKNOWN or reading.gpu_util_pct >= thresholds.gpu_yellow
    ):
        return _result("DEFER", "GPU_CONTENTION", "GPU capacity is unknown or contested.", wait)
    return _result("ADMIT", "RESOURCE_MODE", "The task fits the current admission rules.")


def reclassify(
    profile: TaskProfile, measured_peak_cores: float, measured_peak_rss_mb: float,
) -> str:
    """Raise a declared class when measured demand exceeds its bounds."""
    _metric(measured_peak_cores, "measured_peak_cores")
    _metric(measured_peak_rss_mb, "measured_peak_rss_mb")
    if UNKNOWN in (measured_peak_cores, measured_peak_rss_mb):
        return "HEAVY"
    if measured_peak_cores <= 1 and measured_peak_rss_mb <= 1024:
        measured = "LIGHT"
    elif measured_peak_cores <= 4 and measured_peak_rss_mb <= 8192:
        measured = "NORMAL"
    else:
        measured = "HEAVY"
    return CLASSES[max(CLASSES.index(profile.resource_class), CLASSES.index(measured))]


def rank(candidates: Sequence[TaskProfile], *, done: set[str]) -> list[TaskProfile]:
    """Return deterministic advice ordered by priority, readiness and demand."""
    def _ordering(task):
        duration = task.est_duration_s if task.est_duration_s != UNKNOWN else float("inf")
        return (task.priority, not all(task_id in done for task_id in task.depends_on),
                not task.checkpointable, duration, task.task_id)

    return sorted(candidates, key=_ordering)


def hud_fields(reading: ModeReading, admissions: Sequence[Admission]) -> dict:
    """Project mode, storage and deferred counts, without claiming progress."""
    deferred = [admission for admission in admissions if admission.verdict == "DEFER"]
    storage = (reading.disk_free_bytes // 1024 ** 3
               if reading.disk_free_bytes != UNKNOWN else UNKNOWN)
    return {"resource_mode": reading.mode, "deferred": len(deferred),
            "deferred_reasons": sorted({admission.reason_class for admission in deferred}),
            "storage_free_gib": storage}


def _cli(argv):
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    collector = commands.add_parser("observe")
    collector.add_argument("--append")
    collector.add_argument("--volume", default=None)
    mode = commands.add_parser("mode")
    admission = commands.add_parser("admit")
    for command in (mode, admission):
        command.add_argument("--log", required=True)
        command.add_argument("--thresholds")
        command.add_argument("--now", type=float)
    admission.add_argument("--task", required=True)
    admission.add_argument("--date-policy", required=True)
    admission.add_argument("--active")
    admission.add_argument("--done", nargs="*", default=[])
    admission.add_argument("--attempt", type=int, default=0)
    arguments = parser.parse_args(argv)
    if arguments.command == "observe":
        observation = observe(volume=arguments.volume)
        if arguments.append:
            try:
                append_observation(arguments.append, observation)
            except OSError as error:
                raise IntegrityError("observation could not be appended") from error
        print(json.dumps(asdict(observation), sort_keys=True))
        return 0
    clock = time.time()
    now = clock if arguments.now is None else arguments.now
    if not _number(now) or abs(now - clock) > TEN_YEARS_S:
        raise IntegrityError("--now must be finite and within ten years of the collector clock")
    thresholds = thresholds_from(arguments.thresholds)
    history, skipped = read_log(arguments.log)
    reading = classify(history, thresholds, now=now)
    if arguments.command == "mode":
        print(json.dumps({**asdict(reading), "skipped_lines": skipped}, sort_keys=True))
        return 0
    task = task_from(_read_json(arguments.task, "task profile"))
    policy = date_policy_from(_read_json(arguments.date_policy, "date policy"))
    active = []
    if arguments.active:
        active = active_from(_read_json(arguments.active, "active workloads"))
    decision = admit(task, reading, active, done=set(arguments.done), date_policy=policy,
                     now=now, thresholds=thresholds, attempt=arguments.attempt)
    print(json.dumps(asdict(decision), sort_keys=True))
    return {"ADMIT": 0, "DEFER": 3, "REFUSE": 4}[decision.verdict]


if __name__ == "__main__":
    from errors import run_cli
    from machine_admission import _cli as _entry

    raise SystemExit(run_cli(_entry, sys.argv[1:]))
