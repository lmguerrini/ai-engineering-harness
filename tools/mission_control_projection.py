"""Mission Control's additive evidence readings — a projection, not an authority.

This module is an extension of the live dashboard's snapshot: two
OPTIONAL per-project readings, `mission` and `coordination`, taken from the
cached owning continuation record's own `evidence` object and from nowhere
else. It is a pure validator/projector over untrusted input:

*   it reads NO file, opens no path, runs no subprocess and reads no clock —
    every moment is handed in (`now_epoch`), every record is handed in, and the
    only side effect is appending sentences to a `warnings` list the CALLER
    owns (the same list `_project_snapshot` already collects);
*   the base `rp-live-dashboard-1` schema and every base field are untouched:
    `tasks` stay the named OVERVIEW stages (never a mission scope), `progress`
    keeps its own label/denominator, `work` counts waits and authorised items,
    `workers` keeps rows and state counts with NO role assignment, and the
    native resource/worker projections are not re-derived here;
*   an absent optional evidence object is honest absence (`UNAVAILABLE`, no
    warning noise); a PRESENT one that fails validation is an explicit refusal
    (`REFUSED`, content null, reason named) — never a guess, never zero, never
    a partial object that only looks like a reading;
*   roles are never inferred. `coordination` is the only role source and it is
    read exactly as declared: nothing is promoted from legacy worker labels,
    model names, historical usage or the `evidence.workers` reading;
*   acceptance is counted only where the contract licenses it: `accepted ===
    true` AND a state compatible with acceptance, over a population that
    declared itself complete AND whose observed task count matches its own
    `declared_tasks`. Anything less keeps `accepted_tasks` null — unknown is
    not zero, and a percentage of an unmeasured population is not a reading.

## Vocabulary of availability

`AVAILABLE` — the evidence object validated whole.
`PARTIAL` — the object is valid but a bound truncated it, or a declared
  `complete`/`declared_tasks` disagrees with the observed population: the rows
  are shown and every aggregate stays null.
`REFUSED` — present and invalid (shape, schema, enum, id, denominator,
  dependency, timestamp). Nothing but the refusal is shown.
`UNAVAILABLE` — not declared (or no readable record to declare it).

`STALE` is a freshness VERDICT beside the reading, computed at read time from
the evidence's own `observed_at` — the same rule the base snapshot holds for
records. Staleness never becomes a state and never silently drops content;
`UNKNOWN` freshness (undateable or in the future) likewise keeps the rows and
loses only the age figure.
"""

from __future__ import annotations

import json
import math
import re
from datetime import datetime

__all__ = [
    "MISSION_SCHEMA",
    "COORDINATION_SCHEMA",
    "TASK_STATES",
    "ACCEPTANCE_STATES",
    "COORDINATION_ROLES",
    "CLASSIFICATIONS",
    "MISSION_PROVENANCE",
    "COORDINATION_PROVENANCE",
    "mission_unavailable",
    "mission_reading",
    "coordination_unavailable",
    "coordination_reading",
    "mission_totals",
]

#: The two evidence schemas this module reads. A presentation file keyed to
#: another schema is a presentation file reading a document it was never
#: given, and the schema is how it says so.
MISSION_SCHEMA = "rp-mission-1"
COORDINATION_SCHEMA = "rp-coordination-1"

#: The states a declared mission task may carry. `unknown` is a fact about the
#: declaration — a row that states none, or one this vocabulary does not name,
#: is REFUSED rather than guessed into a neighbouring state.
TASK_STATES = ("queued", "running", "review", "blocked", "verified", "completed",
               "paused", "waiting", "failed", "retry", "unknown")

#: The only states compatible with a counted acceptance. A task may declare
#: `accepted: true` from an earlier moment and a state that has since moved on;
#: acceptance is counted only when both halves agree.
ACCEPTANCE_STATES = ("verified", "completed")

#: The roles `evidence.coordination` may assign. This is the ONLY role source
#: in the projection; a missing role keeps the row refused and the summary
#: partial rather than inferring one from a worker label or a model name.
COORDINATION_ROLES = ("strategic_meta_coordinator", "operational_coordinator",
                      "implementation_worker", "independent_reviewer",
                      "transport_client")

#: The privacy classification a source may declare for its own evidence.
#: Absent is `private` — the honest default for a coordinator's own state; a
#: value outside this vocabulary is an invalid enum, refused.
CLASSIFICATIONS = ("DEMO", "private")

MISSION_PROVENANCE = "continuation.evidence.mission"
COORDINATION_PROVENANCE = "continuation.evidence.coordination"

# --- bounds: "bounded" is a property, not a word ---------------------------------------

#: How many capabilities / tasks / assignments a reading may show. Past the
#: show bound the reading is PARTIAL (rows shown, aggregates null); past four
#: times the show bound the population is REFUSED outright, because a
#: population that large is not a reading this reader can even walk bounded.
MAX_CAPABILITIES = 64
MAX_TASKS = 512
MAX_TASKS_PER_CAPABILITY = 128
MAX_ASSIGNMENTS = 16
MAX_HANDOFFS = 32
#: The hard ceiling a declared population may reach before it is refused
#: rather than truncated: walking it at all is the cost being bounded.
HARD_POPULATION_ROWS = 4 * MAX_TASKS
#: Per-row array bounds. Each says so through the reading's `reason` when it
#: binds, and a binding bound makes the population PARTIAL.
MAX_CAPABILITY_DEPENDENCIES = 32
MAX_TASK_DEPENDENCIES = 32
MAX_TASK_WORKERS = 16
MAX_TASK_REVIEWS = 16
MAX_TASK_GATES = 16

#: Every text field this module re-emits is clipped to this, because the
#: browser renders it and a value of unbounded length is not a reading.
MAX_TEXT = 200

#: An id (capability, task, worker, assignment, population namespace) is a
#: short stable printable name. Ids are how uniqueness and cross-project
#: non-overlap are decided, so a value that cannot be an id is refused rather
#: than clipped into one.
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,63}$")


# --- small local helpers ---------------------------------------------------------------


def _clip(text: object, limit: int = MAX_TEXT) -> str:
    """Any value this module re-emits, as one bounded line of text — the same
    rule `live_dashboard._clip` holds, kept local so this projector stays a
    pure function over its arguments with no tool imports."""
    single = " ".join(str(text).split())
    return single if len(single) <= limit else single[: limit - 1] + "…"


def _text(value: object, limit: int = MAX_TEXT) -> "str | None":
    """One nonempty bounded text field, or `None` when it is not text."""
    if isinstance(value, str) and value.strip():
        return _clip(value, limit)
    return None


def _an_id(value: object, what: str, reason: list) -> "str | None":
    """One id-shaped value, or a named refusal. `reason` is appended to, not
    returned, so callers keep their own control flow."""
    if isinstance(value, str) and _ID.fullmatch(value):
        return value
    reason.append(f"{what} is {_clip(value, 60)!r}, which is not a short stable id")
    return None


def _a_count(value: object) -> "int | None":
    """A finite, non-boolean, nonnegative integer. JSON can deliver `true`
    (which is an `int` in Python), `1.5`, `NaN`, a numeric string or a nested
    object, and every one of them must read as *not a count* rather than as
    something a division can be performed on."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if value >= 0 else None


def _a_seconds(value: object) -> "float | None":
    """A finite, non-boolean, nonnegative number of seconds — the ETA bounds
    carry these, and a duration that is not a finite nonnegative number is not
    a duration this reader re-emits."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) and number >= 0 else None


def _moment(text: object) -> "datetime | None":
    """One timezone-bearing instant, or `None`. A timestamp with NO offset is
    not silently read as UTC here: the frozen contract requires timezone-aware
    `observed_at` moments, and a naive clock reading is ambiguous about which
    clock. (`live_dashboard._moment`'s rule, mirrored deliberately.)"""
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        parsed = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _epoch(moment: datetime) -> float:
    return moment.timestamp()


def _freshness(observed: "datetime | None", *, now_epoch: float,
               stale_after: float) -> tuple:
    """`(verdict, age_seconds)` from the evidence's own observed moment —
    computed at read time against the caller's clock, never stored, and never
    borrowed from the record's rewrite time."""
    if observed is None:
        return "UNKNOWN", None
    age = now_epoch - _epoch(observed)
    if age < 0:
        return "UNKNOWN", None
    return ("FRESH" if age <= stale_after else "STALE"), int(age)


def _classification(raw: object, reason: list) -> str:
    """The source's own privacy declaration: `private` unless it says `DEMO`.
    A declared value outside the vocabulary is an invalid enum — refused by
    the caller through `reason`, which this appends to."""
    if raw is None:
        return "private"
    if isinstance(raw, str) and raw in CLASSIFICATIONS:
        return raw
    reason.append(f"classification is {_clip(raw, 40)!r}, which is not one of "
                  f"{', '.join(CLASSIFICATIONS)}")
    return "private"


def _evidence_of(record) -> dict:
    """The record's evidence object, or `{}` when there is nothing readable.
    `record` may be `None` (the owning reader refused it) — this module never
    re-reads a record the owner refused, it reads only what was handed in."""
    if record is None:
        return {}
    evidence = getattr(record, "evidence", None)
    return evidence if isinstance(evidence, dict) else {}


# --- the mission reading --------------------------------------------------------------


def mission_unavailable(reason: str) -> dict:
    """The mission reading that establishes nothing. Every content field is
    `None` — because unknown is not zero, and a project that declares no
    mission population has not declared an empty one."""
    return {
        "availability": "UNAVAILABLE",
        "reason": _clip(reason),
        "schema": None, "scope": None, "population_id": None,
        "complete": None, "declared_tasks": None, "observed_tasks": None,
        "accepted_tasks": None, "acceptance_measured": False,
        "observed_at": None, "freshness": "UNKNOWN", "age_seconds": None,
        "classification": "private", "provenance": MISSION_PROVENANCE,
        "capabilities": None, "eta": None,
    }


def _refused(reason: str) -> dict:
    """A present-but-invalid mission: the refusal is the reading. Content is
    null so no aggregate, row or timestamp can masquerade as established."""
    out = mission_unavailable(reason)
    out["availability"] = "REFUSED"
    return out


def _eta_reading(raw: object, warnings: list) -> "dict | None":
    """The optional conditional ETA, validated: `kind` must be exactly
    `conditional`, the bounds finite nonnegative seconds with
    `low <= high`, and the basis nonempty documented text. An invalid ETA is
    refused on its own — the mission rows it travelled with stand."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        warnings.append("evidence.mission.eta is present and is not an object, so no ETA "
                        "is shown")
        return None
    kind = raw.get("kind")
    if kind != "conditional":
        warnings.append(f"evidence.mission.eta declares kind {_clip(kind, 40)!r}, which is "
                        f"not 'conditional'; no ETA is shown")
        return None
    low = _a_seconds(raw.get("low_seconds"))
    high = _a_seconds(raw.get("high_seconds"))
    basis = _text(raw.get("basis"))
    if low is None or high is None:
        warnings.append("evidence.mission.eta does not state low_seconds and high_seconds as "
                        "finite nonnegative numbers, so no ETA is shown")
        return None
    if low > high:
        warnings.append("evidence.mission.eta states a low bound above its high bound, and "
                        "an inverted range is not a forecast; no ETA is shown")
        return None
    if basis is None:
        warnings.append("evidence.mission.eta states no basis, so no ETA is shown — a "
                        "forecast nobody can check is not a reading")
        return None
    return {"kind": "conditional", "low_seconds": low, "high_seconds": high,
            "basis": basis}


def _id_set(rows: object) -> "set | None":
    """The id set of a declared row list, or `None` when a row is not an
    object with an id-shaped id or the list is not a list. Used over the FULL
    declared population so a dependency is judged against everything the
    population declared, not only what a bound left visible. DUPLICATES are
    not judged here — the emit loop refuses them against its own seen set, so
    the refusal names the row that repeated rather than the population being
    vaguely ill-formed."""
    if not isinstance(rows, list):
        return None
    seen: set = set()
    for raw in rows:
        if not isinstance(raw, dict):
            return None
        identifier = raw.get("id")
        if not (isinstance(identifier, str) and _ID.fullmatch(identifier)):
            return None
        seen.add(identifier)
    return seen


def _ref_rows(raw: object, what: str, task_id: str, warnings: list,
              reason: list) -> "tuple[list | None, bool]":
    """One task's `reviews`/`gates` rows as `{id, state}` pairs, or a refusal.
    Returns `(rows, bound_hit)`; `rows` is `None` when the field is invalid."""
    if raw is None:
        return [], False
    if not isinstance(raw, list):
        reason.append(f"task {_clip(task_id, 40)!r} declares {what} that is not a list")
        return None, False
    out: list[dict] = []
    bound_hit = len(raw) > (MAX_TASK_REVIEWS if what == "reviews" else MAX_TASK_GATES)
    for entry in raw[:(MAX_TASK_REVIEWS if what == "reviews" else MAX_TASK_GATES)]:
        if not isinstance(entry, dict):
            reason.append(f"task {_clip(task_id, 40)!r} declares a {what[:-1]} that is not "
                          f"an object")
            return None, False
        identifier = _an_id(entry.get("id"), f"task {task_id}'s {what[:-1]} id", reason)
        state = _text(entry.get("state"), 40)
        if identifier is None:
            return None, False
        if state is None:
            reason.append(f"task {_clip(task_id, 40)!r} declares a {what[:-1]} with no "
                          f"state")
            return None, False
        out.append({"id": identifier, "state": state})
    if bound_hit:
        warnings.append(f"task {_clip(task_id, 40)!r} declares more {what} than "
                        f"{MAX_TASK_REVIEWS if what == 'reviews' else MAX_TASK_GATES}; only "
                        f"the first are shown, so the population is partial")
    return out, bound_hit


def _task_row(raw: object, *, task_ids: set, warnings: list,
              reason: list) -> "tuple[dict | None, bool]":
    """One declared mission task as a validated row, or a refusal. Every id is
    unique across the WHOLE population (the caller enforces that through
    `task_ids`, which already holds every earlier row's id); the state must be
    one of `TASK_STATES`; `accepted` must be an explicit boolean; `execution`
    is the object `{completed, required}` with a safe integer denominator or
    `null` — and an unestablished execution stays null, never zero."""
    if not isinstance(raw, dict):
        reason.append("a declared task is not an object")
        return None, False
    task_id = _an_id(raw.get("id"), "a task id", reason)
    title = _text(raw.get("title"))
    if task_id is None or title is None:
        reason.append("a declared task has no id and title")
        return None, False
    if task_id in task_ids:
        reason.append(f"task {task_id!r} is declared twice; a task population counts "
                      "each task once")
        return None, False
    state = raw.get("state")
    if not (isinstance(state, str) and state in TASK_STATES):
        reason.append(f"task {task_id!r} declares state {_clip(state, 40)!r}, which is not "
                      f"one of {', '.join(TASK_STATES)}")
        return None, False
    accepted = raw.get("accepted")
    if not isinstance(accepted, bool):
        reason.append(f"task {task_id!r} declares accepted as {_clip(accepted, 40)!r}, "
                      f"which is not an explicit boolean; acceptance is counted only where "
                      f"the source states it")
        return None, False
    bound_hit = False

    execution_raw = raw.get("execution")
    execution = None
    if execution_raw is not None:
        if not isinstance(execution_raw, dict):
            reason.append(f"task {task_id!r} declares execution that is not an object or null")
            return None, False
        completed = _a_count(execution_raw.get("completed"))
        required = _a_count(execution_raw.get("required"))
        if completed is None or required is None:
            reason.append(f"task {task_id!r} declares execution counts that are not "
                          f"nonnegative integers")
            return None, False
        if required <= 0:
            reason.append(f"task {task_id!r} declares an execution denominator of zero, and "
                          f"no fraction of zero is a reading")
            return None, False
        if completed > required:
            reason.append(f"task {task_id!r} declares {completed} completed of {required} "
                          f"required, which is not a position a denominator can hold")
            return None, False
        execution = {"completed": completed, "required": required}

    workers_raw = raw.get("workers")
    if workers_raw is None:
        workers = []
    elif isinstance(workers_raw, list):
        if len(workers_raw) > MAX_TASK_WORKERS:
            bound_hit = True
            warnings.append(f"task {task_id!r} declares more than {MAX_TASK_WORKERS} worker "
                            f"ids; only the first are shown, so the population is partial")
        workers = []
        for value in workers_raw[:MAX_TASK_WORKERS]:
            identifier = _an_id(value, f"task {task_id!r}'s worker id", reason)
            if identifier is None:
                return None, False
            if identifier in workers:
                reason.append(f"task {task_id!r} declares worker {identifier!r} twice")
                return None, False
            workers.append(identifier)
    else:
        reason.append(f"task {task_id!r} declares workers that is not a list")
        return None, False

    reviews, hit = _ref_rows(raw.get("reviews"), "reviews", task_id, warnings, reason)
    if reviews is None:
        return None, False
    bound_hit = bound_hit or hit
    gates, hit = _ref_rows(raw.get("gates"), "gates", task_id, warnings, reason)
    if gates is None:
        return None, False
    bound_hit = bound_hit or hit

    deps_raw = raw.get("dependencies")
    if deps_raw is None:
        dependencies = []
    elif isinstance(deps_raw, list):
        if len(deps_raw) > MAX_TASK_DEPENDENCIES:
            bound_hit = True
            warnings.append(f"task {task_id!r} declares more than {MAX_TASK_DEPENDENCIES} "
                            f"dependencies; only the first are shown, so the population is "
                            f"partial")
        dependencies = []
        for value in deps_raw[:MAX_TASK_DEPENDENCIES]:
            if not (isinstance(value, str) and value in task_ids):
                reason.append(f"task {task_id!r} declares a dependency on {_clip(value, 40)!r}, "
                              f"which is not a task this population declares")
                return None, False
            dependencies.append(value)
    else:
        reason.append(f"task {task_id!r} declares dependencies that is not a list")
        return None, False

    row = {
        "id": task_id, "title": title, "state": state, "accepted": accepted,
        "execution": execution, "workers": workers, "reviews": reviews,
        "gates": gates, "dependencies": dependencies,
    }
    return row, bound_hit


def _capability_row(raw: object, *, capability_ids: set, seen: set, task_ids: set,
                    warnings: list, reason: list) -> "tuple[dict | None, bool]":
    """One declared capability and its task rows, or a refusal. Dependencies
    are validated against `capability_ids` — the ids the WHOLE declared
    population carries, so a truncated reading still refuses a dependency on
    a capability that exists only past the bound — while DUPLICATES are
    decided against `seen`, the ids this reading has already emitted: the two
    sets are deliberately different, and conflating them would refuse every
    capability for being declared at all. Task ids are unique across the whole
    population through the shared `task_ids` set."""
    if not isinstance(raw, dict):
        reason.append("a declared capability is not an object")
        return None, False
    capability_id = _an_id(raw.get("id"), "a capability id", reason)
    title = _text(raw.get("title"))
    if capability_id is None or title is None:
        reason.append("a declared capability has no id and title")
        return None, False
    if capability_id in seen:
        reason.append(f"capability {capability_id!r} is declared twice")
        return None, False
    deps_raw = raw.get("dependencies")
    bound_hit = False
    if deps_raw is None:
        dependencies = []
    elif isinstance(deps_raw, list):
        if len(deps_raw) > MAX_CAPABILITY_DEPENDENCIES:
            bound_hit = True
            warnings.append(f"capability {capability_id!r} declares more than "
                            f"{MAX_CAPABILITY_DEPENDENCIES} dependencies; only the first "
                            f"are shown, so the population is partial")
        dependencies = []
        for value in deps_raw[:MAX_CAPABILITY_DEPENDENCIES]:
            if not (isinstance(value, str) and value in capability_ids):
                reason.append(f"capability {capability_id!r} declares a dependency on "
                              f"{_clip(value, 40)!r}, which is not a capability this "
                              f"population declares")
                return None, False
            dependencies.append(value)
    else:
        reason.append(f"capability {capability_id!r} declares dependencies that is not "
                      f"a list")
        return None, False

    tasks_raw = raw.get("tasks")
    if not isinstance(tasks_raw, list):
        reason.append(f"capability {capability_id!r} declares tasks that is not a list")
        return None, False
    if len(tasks_raw) > MAX_TASKS_PER_CAPABILITY:
        bound_hit = True
        warnings.append(f"capability {capability_id!r} declares {len(tasks_raw)} tasks; only "
                        f"the first {MAX_TASKS_PER_CAPABILITY} are shown, so the population "
                        f"is partial")
    tasks: list[dict] = []
    for raw_task in tasks_raw[:MAX_TASKS_PER_CAPABILITY]:
        row, hit = _task_row(raw_task, task_ids=task_ids, warnings=warnings, reason=reason)
        if row is None:
            return None, False
        bound_hit = bound_hit or hit
        task_ids.add(row["id"])
        tasks.append(row)
    return {"id": capability_id, "title": title, "dependencies": dependencies,
            "tasks": tasks}, bound_hit


def mission_reading(record, *, stale_after: float, now_epoch: float,
                    warnings: list) -> dict:
    """`evidence.mission` as one validated, bounded reading.

    Reads ONLY the cached owning record's own evidence object — never a second
    state file, never a re-parse over a record the owner refused. Absent is
    `UNAVAILABLE` (honest absence, no warning); present and invalid is
    `REFUSED` with the reason named; valid is `AVAILABLE`, or `PARTIAL` when a
    bound truncated the population or the declared `complete`/`declared_tasks`
    disagrees with what was observed. Acceptance is measured only over an
    `AVAILABLE` complete population whose observed task count matches
    `declared_tasks`, counting tasks with `accepted is True` AND a state in
    `ACCEPTANCE_STATES`; everywhere else `accepted_tasks` is `None`, and no
    percentage exists anywhere in this reading."""
    if record is None:
        # The owner's reader refused the record: this extension does not re-read
        # it or guess past the refusal — the mission reading is simply not
        # established, and the project row's own state already names why.
        return mission_unavailable(
            "the continuation record could not be read, so no mission reading exists")
    evidence = _evidence_of(record)
    if "mission" not in evidence:
        return mission_unavailable("the project declares no evidence.mission")
    raw = evidence["mission"]
    if not isinstance(raw, dict):
        return _refused(f"evidence.mission is present and is not an object (found "
                        f"{_clip(type(raw).__name__, 40)})")

    reason: list[str] = []
    if raw.get("schema") != MISSION_SCHEMA:
        reason.append(f"evidence.mission declares schema {_clip(raw.get('schema'), 40)!r}, "
                      f"which is not {MISSION_SCHEMA!r}")
    scope = _text(raw.get("scope"), 120)
    if scope is None:
        reason.append("evidence.mission states no scope; a mission reading names the "
                      "workstream it covers")
    population_id = _an_id(raw.get("population_id"), "evidence.mission.population_id",
                           reason)
    complete = raw.get("complete")
    if not isinstance(complete, bool):
        reason.append(f"evidence.mission declares complete as {_clip(complete, 40)!r}, "
                      f"which is not a boolean")
    declared_tasks = _a_count(raw.get("declared_tasks"))
    if declared_tasks is None:
        reason.append("evidence.mission does not state declared_tasks as a nonnegative "
                      "integer")
    observed = _moment(raw.get("observed_at"))
    if observed is None:
        reason.append("evidence.mission.observed_at is not a timezone-bearing timestamp")
    classification = _classification(raw.get("classification"), reason)
    if reason:
        return _refused("; ".join(reason[:4]) + ("…" if len(reason) > 4 else ""))

    capabilities_raw = raw.get("capabilities")
    if not isinstance(capabilities_raw, list):
        return _refused("evidence.mission declares capabilities that is not a list")
    if len(capabilities_raw) > HARD_POPULATION_ROWS:
        return _refused(f"evidence.mission declares {len(capabilities_raw)} capabilities, "
                        f"past this reader's hard population bound of "
                        f"{HARD_POPULATION_ROWS}")
    # The FULL declared population decides id validity, uniqueness and what a
    # dependency may name — not only the rows a show bound leaves visible.
    capability_ids = _id_set(capabilities_raw)
    if capability_ids is None:
        return _refused("evidence.mission declares capabilities whose ids are not unique "
                        "short stable names")
    declared_task_rows = [task for entry in capabilities_raw if isinstance(entry, dict)
                          for task in (entry.get("tasks") if isinstance(
                              entry.get("tasks"), list) else [])]
    all_task_ids = _id_set(declared_task_rows)
    if all_task_ids is None:
        return _refused("the declared task population carries a row without a unique short "
                        "stable id")

    bound_hit = len(capabilities_raw) > MAX_CAPABILITIES
    if bound_hit:
        warnings.append(f"evidence.mission declares {len(capabilities_raw)} capabilities; "
                        f"only the first {MAX_CAPABILITIES} are shown, so the population is "
                        f"partial")
    capabilities: list[dict] = []
    seen_capabilities: set = set()
    seen_tasks: set = set()
    for raw_capability in capabilities_raw[:MAX_CAPABILITIES]:
        row, hit = _capability_row(raw_capability, capability_ids=capability_ids,
                                   seen=seen_capabilities, task_ids=seen_tasks,
                                   warnings=warnings, reason=reason)
        if row is None:
            return _refused("; ".join(reason[:4]) + ("…" if len(reason) > 4 else ""))
        bound_hit = bound_hit or hit
        capabilities.append(row)
    observed_tasks = sum(len(row["tasks"]) for row in capabilities)
    if observed_tasks > MAX_TASKS:  # the show bound over the whole population
        warnings.append(f"the mission population exposes {observed_tasks} tasks; only the "
                        f"first {MAX_TASKS} are shown, so the population is partial")
        trimmed = MAX_TASKS
        for row in capabilities:
            if len(row["tasks"]) > trimmed:
                del row["tasks"][trimmed:]
                trimmed = 0
            else:
                trimmed -= len(row["tasks"])
        observed_tasks = MAX_TASKS
        bound_hit = True
    if len(declared_task_rows) > HARD_POPULATION_ROWS:
        return _refused(f"the mission population declares {len(declared_task_rows)} tasks, "
                        f"past this reader's hard population bound of "
                        f"{HARD_POPULATION_ROWS}")

    eta = _eta_reading(raw.get("eta"), warnings)
    partial_reasons: list[str] = []
    if bound_hit:
        partial_reasons.append("a population bound truncated the reading")
    if complete and observed_tasks != declared_tasks:
        partial_reasons.append(
            f"declared_tasks is {declared_tasks} but {observed_tasks} tasks were observed")
    freshness, age_seconds = _freshness(observed, now_epoch=now_epoch,
                                         stale_after=stale_after)
    acceptance_measured = not partial_reasons and complete
    accepted_tasks = None
    if acceptance_measured:
        accepted_tasks = sum(
            1 for row in capabilities for task in row["tasks"]
            if task["accepted"] is True and task["state"] in ACCEPTANCE_STATES)
    availability = "AVAILABLE" if not partial_reasons else "PARTIAL"
    return {
        "availability": availability,
        "reason": _clip("; ".join(partial_reasons)) if partial_reasons else None,
        "schema": MISSION_SCHEMA,
        "scope": scope,
        "population_id": population_id,
        "complete": complete,
        "declared_tasks": declared_tasks,
        "observed_tasks": observed_tasks,
        "accepted_tasks": accepted_tasks,
        "acceptance_measured": acceptance_measured,
        "observed_at": _clip(raw.get("observed_at"), 40),
        "freshness": freshness,
        "age_seconds": age_seconds,
        "classification": classification,
        "provenance": MISSION_PROVENANCE,
        "capabilities": capabilities,
        "eta": eta,
    }


# --- the coordination reading ---------------------------------------------------------


def coordination_unavailable(reason: str) -> dict:
    """The coordination reading that establishes nothing: no mode, no rows,
    every role count `None` — because a project that declares no coordination
    evidence has not declared that nobody is coordinating."""
    return {
        "availability": "UNAVAILABLE",
        "reason": _clip(reason),
        "schema": None, "mode": None, "observed_at": None,
        "freshness": "UNKNOWN", "age_seconds": None,
        "classification": "private", "provenance": COORDINATION_PROVENANCE,
        "assignments": None, "handoffs": None,
        "counts": {role: None for role in COORDINATION_ROLES},
    }


def _assignment_row(position: int, raw: object, seen: set,
                    warnings: list) -> "dict | None":
    """One declared coordination assignment, or `None` when the row cannot be
    read. The role must be one of `COORDINATION_ROLES` — EXPLICITLY: a row
    without a role is not shown and nothing infers one from the provider, the
    model, a legacy worker label or the row's position. Provider, model,
    client, route and state are the coordinator's own declared text; a
    requested model is never promoted and no worker label is consulted."""
    if not isinstance(raw, dict):
        warnings.append(f"evidence.coordination assignment {position} is not an object, so "
                        f"no coordination reading was taken from it")
        return None
    assignment_id = raw.get("id")
    if not (isinstance(assignment_id, str) and _ID.fullmatch(assignment_id)):
        warnings.append(f"evidence.coordination assignment {position} declares no short "
                        f"stable id, so it was not shown")
        return None
    if assignment_id in seen:
        warnings.append(f"evidence.coordination assignment {position} repeats the id "
                        f"{_clip(assignment_id, 40)!r} an earlier row already carries; the "
                        f"later row is not shown")
        return None
    role = raw.get("role")
    if not (isinstance(role, str) and role in COORDINATION_ROLES):
        warnings.append(f"assignment {_clip(assignment_id, 40)!r} declares role "
                        f"{_clip(role, 60)!r}, which is not one of "
                        f"{', '.join(COORDINATION_ROLES)}; the row is not shown and no role "
                        f"is inferred")
        return None
    for field in ("provider", "model", "client", "route", "state"):
        if _text(raw.get(field)) is None:
            warnings.append(f"assignment {_clip(assignment_id, 40)!r} declares no {field}, "
                            f"so the row is not shown")
            return None
    seen.add(assignment_id)
    return {
        "id": assignment_id,
        "role": role,
        "provider": _text(raw.get("provider")),
        "model": _text(raw.get("model")),
        "model_version": _text(raw.get("model_version"), 80),
        "client": _text(raw.get("client")),
        "route": _text(raw.get("route"), 80),
        "state": _text(raw.get("state"), 40),
        "task": _text(raw.get("task")),
    }


def coordination_reading(record, *, stale_after: float, now_epoch: float,
                         warnings: list) -> dict:
    """`evidence.coordination` as one validated, bounded reading — a read-only
    future display of an Adaptive Hierarchical Coordination shape this pack
    does NOT implement: no orchestration, dispatch or authority lives here,
    and nothing is inferred from any other evidence object."""
    if record is None:
        return coordination_unavailable(
            "the continuation record could not be read, so no coordination reading exists")
    evidence = _evidence_of(record)
    if "coordination" not in evidence:
        return coordination_unavailable("the project declares no evidence.coordination")
    raw = evidence["coordination"]
    if not isinstance(raw, dict):
        out = coordination_unavailable(
            f"evidence.coordination is present and is not an object (found "
            f"{_clip(type(raw).__name__, 40)})")
        out["availability"] = "REFUSED"
        return out

    reason: list[str] = []
    if raw.get("schema") != COORDINATION_SCHEMA:
        reason.append(f"evidence.coordination declares schema "
                      f"{_clip(raw.get('schema'), 40)!r}, which is not "
                      f"{COORDINATION_SCHEMA!r}")
    mode = _text(raw.get("mode"), 80)
    if mode is None:
        reason.append("evidence.coordination states no mode")
    observed = _moment(raw.get("observed_at"))
    if observed is None:
        reason.append("evidence.coordination.observed_at is not a timezone-bearing "
                      "timestamp")
    classification = _classification(raw.get("classification"), reason)
    if reason:
        out = coordination_unavailable("; ".join(reason[:4])
                                       + ("…" if len(reason) > 4 else ""))
        out["availability"] = "REFUSED"
        return out

    assignments_raw = raw.get("assignments")
    if not isinstance(assignments_raw, list):
        out = coordination_unavailable(
            "evidence.coordination declares assignments that is not a list")
        out["availability"] = "REFUSED"
        return out
    bound_hit = len(assignments_raw) > MAX_ASSIGNMENTS
    if bound_hit:
        warnings.append(f"evidence.coordination declares {len(assignments_raw)} "
                        f"assignments; only the first {MAX_ASSIGNMENTS} are shown, so the "
                        f"coordination summary is partial")
    assignments: list[dict] = []
    seen: set = set()
    dropped = 0
    for index, entry in enumerate(assignments_raw[:MAX_ASSIGNMENTS]):
        row = _assignment_row(index + 1, entry, seen, warnings)
        if row is None:
            dropped += 1
            continue
        assignments.append(row)

    handoffs = None
    handoffs_raw = raw.get("handoffs")
    if handoffs_raw is not None:
        if not isinstance(handoffs_raw, list):
            out = coordination_unavailable(
                "evidence.coordination declares handoffs that is not a list")
            out["availability"] = "REFUSED"
            return out
        handoffs = []
        if len(handoffs_raw) > MAX_HANDOFFS:
            bound_hit = True
            warnings.append(f"evidence.coordination declares {len(handoffs_raw)} handoffs; "
                            f"only the first {MAX_HANDOFFS} are shown, so the coordination "
                            f"summary is partial")
        for index, entry in enumerate(handoffs_raw[:MAX_HANDOFFS]):
            if not isinstance(entry, dict):
                warnings.append(f"handoff {index + 1} is not an object, so it was not shown")
                dropped += 1
                continue
            handoffs.append({
                "id": (_an_id(entry.get("id"), "a handoff id", []) if entry.get("id")
                       is not None else None),
                "declared": _clip(json.dumps(entry, default=str, sort_keys=True),
                                  MAX_TEXT),
            })

    freshness, age_seconds = _freshness(observed, now_epoch=now_epoch,
                                         stale_after=stale_after)
    counts = {role: None for role in COORDINATION_ROLES}
    if not dropped and not bound_hit:
        availability = "AVAILABLE"
        counts = {role: sum(1 for row in assignments if row["role"] == role)
                  for role in COORDINATION_ROLES}
    else:
        availability = "PARTIAL"
    if availability == "PARTIAL" and assignments:
        why = []
        if dropped:
            why.append(f"{dropped} assignment/handoff row(s) could not be read")
        if bound_hit:
            why.append("a bound truncated the declaration")
    return {
        "availability": availability,
        "reason": (_clip("; ".join(why)) if availability == "PARTIAL" and assignments
                   else (None if assignments else "no readable coordination rows")),
        "schema": COORDINATION_SCHEMA,
        "mode": mode,
        "observed_at": _clip(raw.get("observed_at"), 40),
        "freshness": freshness,
        "age_seconds": age_seconds,
        "classification": classification,
        "provenance": COORDINATION_PROVENANCE,
        "assignments": assignments,
        "handoffs": handoffs,
        "counts": counts,
    }


# --- cross-project totals: only comparable, complete, nonoverlapping populations -------


def mission_totals(project_readings: list) -> dict:
    """Acceptance totals across projects, only when EVERY registered included
    project population licenses the sum.

    The frozen rule: cross-project totals require every included authoritative
    project population to be complete, nonoverlapping and comparable by a
    declared `population_id` — the namespace identifies the comparison class
    and project+task ids prevent collisions. One project whose population is
    unknown, partial or refused WITHHOLDS the whole aggregate — it is not
    filtered away to sum the rest, because a total over a subset presented as
    the population's total is exactly the partial-sum this projection refuses
    everywhere else. `project_readings` is a list of
    `(project_id, mission_reading)` pairs; each mission reading is what
    `mission_reading` above produced."""
    if not project_readings:
        return {"availability": "UNAVAILABLE",
                "reason": _clip("no project populations were given, so no cross-project "
                                "total exists"),
                "projects_included": 0, "population_id": None,
                "tasks": None, "accepted": None}
    problems: list[str] = []
    any_refused = False
    for project_id, reading in project_readings:
        availability = (reading.get("availability")
                        if isinstance(reading, dict) else "UNAVAILABLE")
        if availability == "REFUSED":
            any_refused = True
            problems.append(f"{project_id}: the mission evidence was refused")
        elif availability != "AVAILABLE":
            problems.append(f"{project_id}: no complete mission population is established"
                            if availability == "UNAVAILABLE"
                            else f"{project_id}: the mission population is partial")
        elif reading.get("complete") is not True:
            problems.append(f"{project_id}: the population declares itself incomplete")
        elif reading.get("acceptance_measured") is not True:
            problems.append(f"{project_id}: task acceptance is not measured")
    if problems:
        return {"availability": "REFUSED" if any_refused else "UNAVAILABLE",
                "reason": _clip("; ".join(problems[:4])
                                + ("…" if len(problems) > 4 else "")),
                "projects_included": 0, "population_id": None,
                "tasks": None, "accepted": None}
    namespaces = {reading.get("population_id") for _, reading in project_readings}
    if len(namespaces) != 1 or None in namespaces:
        return {"availability": "UNAVAILABLE",
                "reason": _clip("the included populations do not share one declared "
                                "population_id, so they are not comparable"),
                "projects_included": len(project_readings), "population_id": None,
                "tasks": None, "accepted": None}
    seen: dict = {}
    for project_id, reading in project_readings:
        for capability in reading.get("capabilities") or []:
            for task in capability.get("tasks") or []:
                owner = seen.setdefault(task["id"], project_id)
                if owner != project_id:
                    return {"availability": "UNAVAILABLE",
                            "reason": _clip(f"task {task['id']!r} is declared by both "
                                            f"{owner!r} and {project_id!r}, so the "
                                            f"populations overlap"),
                            "projects_included": len(project_readings),
                            "population_id": next(iter(namespaces)),
                            "tasks": None, "accepted": None}
    tasks = sum(reading.get("observed_tasks") or 0 for _, reading in project_readings)
    accepted = sum(reading.get("accepted_tasks") or 0 for _, reading in project_readings)
    return {"availability": "AVAILABLE", "reason": None,
            "projects_included": len(project_readings),
            "population_id": next(iter(namespaces)),
            "tasks": tasks, "accepted": accepted}
