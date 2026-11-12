"""What is true about an execution backend, and what is merely believed.

`policy/observations.jsonl` already records real dispatches, and
`policy/routing-table.md` is a derived view over them that is regenerated
wholesale rather than patched. Both work. What neither had was a **shape**: the
backend a dispatch ran on was a free-form string —
`family=claude-cli agent=capability-auditor effort=unknown isolation=git-worktree
network=allowed` — so no checker could tell whether a field was absent because
nobody looked or absent because there was nothing to see, and nothing prevented
a reader from concluding "available, therefore usable".

This module gives that string a structure and makes three inferences
impossible to write rather than merely discouraged:

*   **availability is never qualification** (`DECISIONS.md` D8). A backend that
    answers is a backend that answers.
*   **permission is never capability.** `read-only` describes what a worker
    *may* do. It says nothing about what it *can* do, and the pack has a
    measured case: a family validated for mechanical extraction, dispatched on
    analytical review, produced seven findings it asserted and then retracted.
*   **a grade at one task class is `unprobed` at every other.** Not inherited,
    not averaged, not assumed.

`UNKNOWN` is a first-class value on **every** field. A backend contract whose
fields must be filled in is a contract that will be filled in with guesses, and
a guess recorded in the same shape as an observation is indistinguishable from
one a week later.

## Adding a backend

A future subscription-native backend is added by writing an **observation
source** for it — something that produces `BackendIdentity` and dispatch
outcomes — not by changing anything here. That is the point of the split: this
module holds the rules, the adapters hold the vendors, and no vendor's absence
breaks the rules.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from pathlib import Path

__all__ = [
    "UNKNOWN",
    "QUALIFICATION_GRADES",
    "AUTHENTICATION_CLASSES",
    "BackendIdentity",
    "TaskClassGrade",
    "BackendRecord",
    "parse_configuration",
    "normalised_identity_value",
    "grades_from_observations",
    "ROLE_OBSERVATION_CLASSES",
    "role_grade",
    "observation_row_conditions",
    "grades_with_quarantine",
]

#: Not a sentinel to be replaced later. A field that is `UNKNOWN` has been
#: *reported as not established*, which is a different claim from a field that
#: happens to be empty, and the difference is the whole reason this constant
#: exists rather than `None`.
UNKNOWN = "UNKNOWN"


def normalised_identity_value(value: object) -> str:
    """One reading of *this dimension is not established*, whatever spelling arrives.

    THE CANONICAL BOUNDARY, and there is deliberately only one. 2.4.0 normalised
    `unknown` here, in the packed configuration string, and did not normalise it
    in the structured identity mapping that `qualification` reads — so the same
    honest answer from the same adapter refused through one supported path and
    completed an identity through the other, and two such rows graded
    `confirmed` for a configuration whose effort was never established.

    Separators and case are removed before the comparison, for the reason
    `_provenance_key` already gives about provenance markers: two spellings of
    one claim are one claim, and a claim that evades a rule by being hyphenated
    is a claim the rule was not really applied to. A value that says anything
    else is returned stripped and otherwise untouched, because a real identifier
    may contain spaces and this is not the place to be clever about it.
    """
    # A BOOLEAN IS NOT AN IDENTIFIER. `False` stringified to `'False'` and read
    # as an established dimension, which is the same defect as a dropped null
    # wearing a different type: a writer sending a boolean is not naming an
    # effort, a model or a surface.
    if value is None or isinstance(value, bool):
        return UNKNOWN
    text = str(value).strip()
    word = "".join(character for character in text.lower() if character.isalnum())
    if not word or word == "unknown":
        return UNKNOWN
    return text

#: Ordinal only, and deliberately not numeric — the evidence base is small
#: enough that a number would invite arithmetic it cannot support. How small is
#: `policy/observations.jsonl`, counted there rather than restated here: this
#: module's whole purpose is deriving from that log instead of repeating it, and
#: it carried a stale count of its own for a release.
#:
#: `unprobed` nothing has been dispatched. `provisional` some evidence, not
#: enough to rely on. `confirmed` repeated real dispatches with reproduced
#: findings. `contradicted` evidence against. `environmental-unknown` the
#: runtime never started, so nothing about capability was learned either way —
#: which is emphatically not `contradicted`.
QUALIFICATION_GRADES = (
    "unprobed",
    "provisional",
    "confirmed",
    "contradicted",
    "environmental-unknown",
)

#: How execution is paid for and authenticated. Recorded because a mode that
#: changes this is a **different backend** and does not inherit the other's
#: qualification (`policy/execution-boundaries.md`). `api_key` is present so it
#: can be *named and refused*, not so it can be used: provider API-key billing
#: is not an allowed architectural dependency (D14 clause 12).
AUTHENTICATION_CLASSES = ("subscription", "api_key", "local", UNKNOWN)

#: Grades that assert something positive about capability. Reaching one
#: requires observations; the rest are reachable with none.
_EVIDENCE_BEARING = ("provisional", "confirmed", "contradicted")


class BackendContractError(Exception):
    """A backend record claims something its evidence does not support."""


@dataclass(frozen=True)
class BackendIdentity:
    """Which backend this is, as far as anything actually observed it."""

    family: str = UNKNOWN
    client: str = UNKNOWN
    client_version: str = UNKNOWN
    #: What the dispatch **asked for**.
    model_requested: str = UNKNOWN
    #: What the execution surface **confirmed**. Left `UNKNOWN` unless a
    #: documented surface reported it: a requested model is not an observed
    #: model, and recording the request in this field is how a routing table
    #: comes to describe a configuration that never ran.
    model_observed: str = UNKNOWN
    #: How `model_observed` was established, named so a reader can weigh it.
    identity_method: str = UNKNOWN
    authentication_class: str = UNKNOWN
    #: What the worker was *permitted* to do. Never read as capability.
    permission_state: str = UNKNOWN
    sandbox_state: str = UNKNOWN
    network_state: str = UNKNOWN
    effort_requested: str = UNKNOWN
    effort_observed: str = UNKNOWN

    def __post_init__(self) -> None:
        if self.authentication_class not in AUTHENTICATION_CLASSES:
            raise BackendContractError(
                f"authentication_class {self.authentication_class!r} is not one of "
                f"{', '.join(AUTHENTICATION_CLASSES)}"
            )

    @property
    def model(self) -> str:
        """The model, only where it was observed.

        Deliberately does **not** fall back to `model_requested`. A convenience
        that quietly substitutes the request for the observation is how the two
        stop being distinguishable.
        """
        return self.model_observed


@dataclass(frozen=True)
class TaskClassGrade:
    """A qualification, at one task class, with the count behind it."""

    task_class: str
    grade: str = "unprobed"
    observations: int = 0
    validated: int = 0
    contradicted: int = 0
    environmental: int = 0
    #: How the observations behind this grade were obtained. Three counters and
    #: not two: an observation recorded before this field existed says nothing
    #: about how it was obtained, and reading that silence as either answer
    #: would relabel the whole existing log. A synthetic qualification is
    #: **prior** evidence — field evidence narrows or downgrades it — so a
    #: reader who cannot tell the two apart reads a benchmark as a track record.
    field_observations: int = 0
    synthetic_observations: int = 0
    basis_unknown: int = 0
    @property
    def synthetic_only(self) -> bool:
        """Every observation declared itself a benchmark, and none is unlabelled."""
        return (self.synthetic_observations > 0
                and self.field_observations == 0
                and self.basis_unknown == 0)

    #: Which capacity pools the observations were drawn from. Carried, never
    #: used for grading — a pool is a fact about capacity and says nothing
    #: about capability — and `UNKNOWN` where an observation did not say.
    pools: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.grade not in QUALIFICATION_GRADES:
            raise BackendContractError(
                f"grade {self.grade!r} is not one of {', '.join(QUALIFICATION_GRADES)}"
            )
        if self.grade in _EVIDENCE_BEARING and self.observations <= 0:
            raise BackendContractError(
                f"{self.task_class!r} is graded {self.grade!r} with no observation behind it; "
                "a grade is a claim about evidence, and availability is not evidence"
            )


@dataclass(frozen=True)
class BackendRecord:
    """One backend, its qualifications, and everything not established."""

    identity: BackendIdentity
    #: Keyed by task class. **Absence means `unprobed`**, and is answered that
    #: way rather than by falling through to another class's grade.
    capability: dict[str, TaskClassGrade] = field(default_factory=dict)
    known_limitations: tuple[str, ...] = ()
    #: What happens to work in flight when the run is interrupted, and whether
    #: partial output is distinguishable from complete output.
    interruption_semantics: str = UNKNOWN
    #: How results come back, and whether the backend can write evidence at all
    #: — the difference between a read-only dispatch that returns a report and
    #: one that discovers at the end that it cannot write it.
    evidence_return_semantics: str = UNKNOWN
    #: Whether the backend answers **right now**. Carried so it can be reported
    #: and so it can be kept away from `grade_for`.
    availability: str = UNKNOWN
    #: A timestamped resource reading, where a documented surface produced one.
    resource_truth: object | None = None

    def grade_for(self, task_class: str) -> TaskClassGrade:
        """This backend's qualification at one task class.

        An unobserved class is `unprobed`. It is not inherited from a class
        that was observed, however similar the two look: `EXTRACT` and `REVIEW`
        differ by whether the worker must *discard* a hypothesis, and one family
        in this evidence base does the first and demonstrably not the second.
        """
        return self.capability.get(task_class, TaskClassGrade(task_class))

    def qualified_for(self, task_class: str) -> bool:
        """Whether evidence supports dispatching this class **here**, at this
        configuration.

        Reads the grade and the **observed identity**, and nothing else. It
        cannot consult `availability` or `permission_state`, because those are
        the two inferences this module was written to prevent.

        **The observed identity is the third.** From 2.4.0 this returns `False`
        whenever the record does not say which model ran, however strong the
        grade — because the grades this record carries are keyed on the FAMILY,
        and a family's history is not a configuration's track record
        (proposed D26, `docs/RP2.4-D26-PROPOSED.md`).

        That gap was found by an independent reader of the 2.4.0 candidate, and
        the finding was that the release had added a correct derivation beside
        this one and left the affirmative answer reachable through the API a
        consumer actually calls:

            record_for("a-family", grades_from_observations(log),
                       identity=BackendIdentity(family="a-family",
                                                model_requested="never-dispatched"))
                .qualified_for("a-class")     ->  True, on evidence from other models

        `grade_for` is unchanged and still reports the family grade, so nothing
        that reads history loses anything. What is refused is the one thing this
        answer means: *dispatch this here*.
        """
        if self.identity.model_observed == UNKNOWN:
            return False
        return self.grade_for(task_class).grade == "confirmed"

    def unknown_fields(self) -> list[str]:
        """Every field that is not established, named.

        Reported rather than omitted: a record printed without its gaps reads
        as a complete description of the backend.
        """
        missing = [
            f"identity.{name}"
            for name, value in vars(self.identity).items()
            if value == UNKNOWN
        ]
        missing.extend(
            name
            for name in ("interruption_semantics", "evidence_return_semantics", "availability")
            if getattr(self, name) == UNKNOWN
        )
        return missing


def parse_configuration(text: str) -> BackendIdentity:
    """Read the free-form `configuration` string an observation already carries.

    The observations already in the log are primary evidence and are not
    rewritten to fit a new shape. They are *read* into it, and every key the string does not
    carry stays `UNKNOWN` — including the several that are literally recorded as
    the word `unknown`, which meant the same thing and could not be told apart
    from a key nobody wrote.
    """
    fields: dict[str, str] = {}
    for token in text.split():
        if "=" not in token:
            continue
        key, _, value = token.partition("=")
        value = value.strip()
        fields[key.strip()] = normalised_identity_value(value)

    authentication = fields.get("auth", UNKNOWN)
    if authentication not in AUTHENTICATION_CLASSES:
        authentication = UNKNOWN

    return BackendIdentity(
        family=fields.get("family", UNKNOWN),
        client=fields.get("agent", fields.get("client", UNKNOWN)),
        client_version=fields.get("build", UNKNOWN),
        model_requested=fields.get("model", UNKNOWN),
        # Never filled from `model`. The observations record what was asked for.
        model_observed=fields.get("model_observed", UNKNOWN),
        identity_method=fields.get("identity_method", UNKNOWN),
        authentication_class=authentication,
        permission_state=fields.get("permission", UNKNOWN),
        sandbox_state=fields.get("isolation", UNKNOWN),
        network_state=fields.get("network", UNKNOWN),
        effort_requested=fields.get("effort", UNKNOWN),
        effort_observed=fields.get("effort_observed", UNKNOWN),
    )


def _physical_lines(text: str):
    """Yield ``(number, line)`` for the physical lines of a JSON Lines log.

    A record ends at a LINE FEED, and that is the whole rule: the text is
    split at every ``"\\n"`` and numbered from 1, a CR left at the end of a
    line is stripped, and a line with no content is skipped by the caller.
    Nothing else is a record boundary. This is the same rule
    ``qualification._physical_lines`` states for the per-configuration reader
    and ``sterile._physical_config_lines`` for Git configuration — stated here
    by this owner rather than imported, because `qualification` imports this
    module and not the other way round, and because each owner of a
    line-oriented file says where its own lines end.

    ``str.splitlines`` was used by this derivation and it splits on more than
    line feeds: a literal U+2028 LINE SEPARATOR or U+2029 PARAGRAPH SEPARATOR
    inside a JSON string cut one physical line into fragments, so a record
    ``json.loads`` reads correctly on its own line was refused here as
    *unterminated* — and ``qualification.priors_from_observations``, which IS
    this derivation called by the name that says what it may be used for,
    died on the interpreter's ``JSONDecodeError`` over a log the
    per-configuration reader had just graded ``confirmed``. A separator inside
    a string is CONTENT: JSON permits any unescaped code point above the
    control range, and the record it belongs to does not end until the line
    feed.

    THE TEXT IS LOADED AS TEXT, NEVER SPLIT AS BYTES. Every caller hands this
    helper ``Path.read_text``, whose universal-newline translation normalises
    CR and CRLF spellings to LF *before* the split runs — so a file whose
    records are separated by a bare CR arrives already separated and is read
    exactly as an LF or CRLF file is. This helper does not, and does not claim
    to, enforce a raw byte delimiter: it says where a record ends in the text
    it was given, which is at a line feed and at nothing else. The trailing-CR
    strip above is the same tolerance kept for text that reaches this helper
    by some other route, and is unreachable after ``read_text``.
    """
    physical = text.split("\n")
    for number, line in enumerate(physical, start=1):
        if number < len(physical) and line.endswith("\r"):
            line = line[:-1]
        yield number, line


#: The identity fields an observation's structured `identity:` mapping may
#: state, stated here rather than imported so that this module does not depend
#: on `qualification` — the dependency would run the wrong way, since
#: `qualification` imports this module. `test_backend_contract` compares the two
#: lists, so they cannot drift apart in silence.
_KNOWN_IDENTITY_FIELDS = (
    "surface", "family", "client", "model_observed", "effort", "isolation",
    "network", "authentication_class", "identity_method", "build", "model_requested",
)

#: The fixed reason each quarantine condition is reported with. A finding names
#: the physical line and the condition, never a value the row carries: a row
#: this module refused is not content it hands back.
_ROW_CONDITION_REASONS = {
    "P1": "configuration is not text",
    "P2": "identity names a field nothing reads",
    "P3": "task_class is a list or an object",
    "P4": "pool_id is a non-empty list or object",
    "P5": "pool_id is not text beside a text pool_id of the same family and task class",
    "P6": "qualification_basis is not field, synthetic or null",
    "P7": "outcome is not validated, contradicted or environmental_failure",
}

#: The longest a quarantine finding is allowed to be.
_FINDING_LIMIT = 200


def _single_row_condition(row: dict) -> str | None:
    """The first single-row quarantine condition a row meets, or `None`.

    Each condition is a value one of the two readers of this log cannot read —
    the per-configuration reader in `qualification` or the family reader
    below — written as a test of the value, never as a trial run of a reader,
    so that both readers and every consumer get one verdict for one row. A row
    both readers accept meets none of them: an odd but readable value stays
    evidence, graded exactly as before.
    """
    if "configuration" in row and not isinstance(row["configuration"], str):
        return "P1"
    identity = row.get("identity")
    if isinstance(identity, dict) and any(
            name not in _KNOWN_IDENTITY_FIELDS for name in identity):
        return "P2"
    if "task_class" in row and isinstance(row["task_class"], (list, dict)):
        return "P3"
    pool = row.get("pool_id")
    if pool and isinstance(pool, (list, dict)):
        return "P4"
    if "qualification_basis" in row:
        basis = row["qualification_basis"]
        if basis is not None and basis not in ("field", "synthetic"):
            return "P6"
    if row.get("outcome") not in ("validated", "contradicted", "environmental_failure"):
        return "P7"
    return None


def observation_row_conditions(rows: "Iterable[tuple[int, dict]]") -> "dict[int, str]":
    """Which rows of one observation log are quarantined, and under which condition.

    The ONE implementation of the row partition. Every reader that admits
    rows one by one, and every consumer that shows what such a reader admitted,
    takes its verdicts from here, so a row is quarantined everywhere or
    nowhere.

    `rows` are `(physical line, parsed object)` pairs of one log. The answer
    maps the physical line of every quarantined row to its condition id, in
    line order; a valid row has no entry. Pure: it reads nothing and writes
    nothing.

    The single-row conditions are tested first, on every row. The pool
    condition `P5` compares rows with each other and is tested afterwards,
    over the rows no single-row condition took: a row already quarantined for
    something else must not decide whether another row's pool is readable. It
    groups rows exactly as the family reader does — by the family the
    configuration names and the task class as written, `UNKNOWN` when absent —
    and compares each row's effective pool, `pool_id or UNKNOWN`, as that
    reader sorts it. Neither is normalised: the lowercase word `unknown` is
    text like any other.
    """
    conditions: dict[int, str] = {}
    remaining: list[tuple[int, dict]] = []
    for number, row in rows:
        if not isinstance(row, dict):
            raise BackendContractError(
                f"line {number} is a {type(row).__name__}, not an object")
        condition = _single_row_condition(row)
        if condition is None:
            remaining.append((number, row))
        else:
            conditions[number] = condition

    groups: dict[tuple, list[tuple[int, object]]] = {}
    for number, row in remaining:
        key = (parse_configuration(row.get("configuration", "")).family,
               row.get("task_class", UNKNOWN))
        groups.setdefault(key, []).append((number, row.get("pool_id") or UNKNOWN))
    for members in groups.values():
        if (any(isinstance(pool, str) for _, pool in members)
                and any(not isinstance(pool, str) for _, pool in members)):
            for number, pool in members:
                if not isinstance(pool, str):
                    conditions[number] = "P5"
    return dict(sorted(conditions.items()))


def _row_findings(conditions: "dict[int, str]") -> tuple[str, ...]:
    """One finding per quarantined row, in line order, in the fixed wording."""
    return tuple(
        f"line {number}: {condition} {_ROW_CONDITION_REASONS[condition]}"[:_FINDING_LIMIT]
        for number, condition in sorted(conditions.items())
    )


def _parsed_lines(text: str) -> list[tuple[int, bool, object]]:
    """Every non-blank physical line of the log's text as `(number, parsed, value)`.

    `parsed` is false for a line that does not parse, and `value` is then
    `None`. The caller decides what such a line means; this helper never raises
    on content.
    """
    parsed = []
    for number, line in _physical_lines(text):
        if not line.strip():
            continue
        try:
            parsed.append((number, True, json.loads(line)))
        except ValueError:
            parsed.append((number, False, None))
    return parsed


def grades_from_observations(source: str | Path) -> dict[tuple[str, str], TaskClassGrade]:
    """Derive per-(family, task class) grades from the observation log.

    A **derived view**, in the sense `routing-table.md` already uses: computed
    from the whole log every time, never patched, never a rolling summary that
    can overwrite adverse evidence.

    The derivation is deliberately conservative and stated here rather than
    tuned: any contradiction grades `contradicted`; observations that only ever
    failed environmentally grade `environmental-unknown`, because the runtime
    never started and nothing was learned about capability; two or more
    validations grade `confirmed`; one grades `provisional`; none grades
    `unprobed`.

    The log is read one record per line feed (`_physical_lines`): a separator
    inside a JSON string is content, not a boundary. A line that parses to
    something other than an object — an array, `null`, a number, a string, a
    boolean — is refused in this module's own error, naming the physical line
    and the type and nothing of the payload.
    """
    return _family_grades(_family_rows(source))


def _family_rows(source: str | Path, text: "str | None" = None):
    """The log's rows, parsed one physical line at a time, refused as they come.

    A generator on purpose: the family derivation reads a row's fields as soon
    as the row is parsed, so a defect in an early row is reported before a
    later line that does not parse, and that order is part of its answer.
    `text`, when given, is the log already read once by the caller; the file is
    then not read again.
    """
    if text is None:
        text = Path(source).read_text(encoding="utf-8")
    for number, line in _physical_lines(text):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError as exc:
            # The owner's own refusal, not the interpreter's: a line that does
            # not parse reached callers of `priors_from_observations` as a raw
            # `JSONDecodeError`, which says nothing a coordinator can act on
            # and nothing about WHERE the log is broken. The physical line is
            # named, and the parser's own words ride along beside it.
            raise BackendContractError(
                f"{source} line {number} is not readable as an observation: {exc}"
            ) from exc
        # A PARSED NON-OBJECT IS NOT AN OBSERVATION. `[]`, `null` and `4` each
        # parsed cleanly and reached `row.get(...)` below, which died with the
        # interpreter's own words (`'list' object has no attribute 'get'`) —
        # and that is the failure shape this pack refuses everywhere else a
        # record is read: an unrecognised value must not become a traceback,
        # must not be coerced into the nearest mapping, must not be skipped so
        # the remaining rows grade without it, and must not be echoed back at
        # the caller. Refused HERE, at the owning reader, so
        # `qualification.priors_from_observations` propagates its owner's
        # error unchanged rather than translating it.
        if not isinstance(row, dict):
            raise BackendContractError(
                f"{source} line {number} is a {type(row).__name__}, not an object")
        yield row


def _family_grades(rows) -> dict[tuple[str, str], TaskClassGrade]:
    """The family grade rule, over rows already read. Stated once, used by both readers."""
    counts: dict[tuple[str, str], dict[str, int]] = {}
    pools: dict[tuple[str, str], set[str]] = {}
    for row in rows:
        identity = parse_configuration(row.get("configuration", ""))
        key = (identity.family, row.get("task_class", UNKNOWN))
        bucket = counts.setdefault(
            key, {"validated": 0, "contradicted": 0, "environmental": 0,
                  "field": 0, "synthetic": 0, "basis_unknown": 0})
        pools.setdefault(key, set()).add(row.get("pool_id") or UNKNOWN)

        basis = row.get("qualification_basis")
        if basis is None:
            # Not defaulted to either. An observation recorded before this field
            # existed says nothing about how it was obtained, and reading that
            # silence as "field" would promote every benchmark in the log.
            basis = UNKNOWN
        elif basis not in ("field", "synthetic"):
            raise BackendContractError(
                f"observation records qualification_basis {basis!r}. Known: field, synthetic. "
                "An unrecognised basis must not be counted as either — the same rule the "
                "outcome field learned, for the same reason"
            )
        bucket[{"field": "field", "synthetic": "synthetic", UNKNOWN: "basis_unknown"}[basis]] += 1

        outcome = row.get("outcome")
        if outcome == "validated":
            bucket["validated"] += 1
        elif outcome == "contradicted":
            bucket["contradicted"] += 1
        elif outcome == "environmental_failure":
            bucket["environmental"] += 1
        else:
            # An `else` here counted every unrecognised string as
            # `environmental-unknown` — "the runtime never started, nothing was
            # learned" — so a case variant of `contradicted` silently became
            # adverse evidence that had been overwritten. In the module whose
            # thesis is that these inferences are impossible to write. Found by
            # an independent audit.
            raise BackendContractError(
                f"observation records outcome {outcome!r}, which this derivation does not "
                f"recognise. Known: validated, contradicted, environmental_failure. An "
                "unrecognised outcome must not be counted as any of them"
            )

    graded: dict[tuple[str, str], TaskClassGrade] = {}
    for (family, task_class), bucket in counts.items():
        # The outcome keys only. `field` counts how an observation was OBTAINED
        # and is not an outcome; summing the whole bucket would have inflated
        # every observation count by the number of field dispatches.
        total = bucket["validated"] + bucket["contradicted"] + bucket["environmental"]
        if bucket["contradicted"]:
            grade = "contradicted"
        elif bucket["validated"] >= 2:
            grade = "confirmed"
        elif bucket["validated"] == 1:
            grade = "provisional"
        else:
            grade = "environmental-unknown"
        graded[(family, task_class)] = TaskClassGrade(
            task_class=task_class,
            grade=grade,
            observations=total,
            validated=bucket["validated"],
            contradicted=bucket["contradicted"],
            environmental=bucket["environmental"],
            field_observations=bucket["field"],
            synthetic_observations=bucket["synthetic"],
            basis_unknown=bucket["basis_unknown"],
            pools=tuple(sorted(pools.get((family, task_class), {UNKNOWN}))),
        )
    return graded


def _admitted_rows(text: str, refuse):
    """The parsed rows of one reading of a log, split into admitted rows and findings.

    Returns `(admitted, findings)`, `admitted` the `(physical line, row)` pairs
    no quarantine condition holds for, in file order. A line that does not
    parse, or parses to something other than an object, is not a row and is
    not quarantined: it still refuses the whole document, and `refuse()` is
    called to raise exactly what the legacy reader of the caller's view raises
    on the same file — the refusal a caller saw before stays the refusal it
    sees now. `text` is the ONE reading of the log every figure of the caller
    comes from: nothing here reads the file, so a row the partition did not
    see can never reach a grade.
    """
    parsed = _parsed_lines(text)
    if any(not ok or not isinstance(value, dict) for _, ok, value in parsed):
        refuse()
    rows = [(number, value) for number, _, value in parsed]
    conditions = observation_row_conditions(rows)
    admitted = [(number, row) for number, row in rows if number not in conditions]
    return admitted, _row_findings(conditions)


def grades_with_quarantine(
    source: str | Path,
) -> "tuple[dict[tuple[str, str], TaskClassGrade], tuple[str, ...]]":
    """Family grades over the rows that can be read, and one finding per row that cannot.

    The additive reader beside `grades_from_observations`, which is unchanged
    and still refuses a log with any unreadable row. Here a row meeting a
    quarantine condition (`observation_row_conditions`) is held out of every
    count and named in a finding, and the grades are exactly what
    `grades_from_observations` answers for the same log with those rows
    deleted. A quarantined row is never evidence: it contributes to no figure.

    A line that does not parse, or a parsed non-object, still refuses the whole
    document with exactly the legacy reader's exception — which, because that
    reader refuses rows as it reads them, may be an earlier row's error.
    """
    # ONE READING. The partition, the grades and any refusal all come from this
    # one text: a second read could see a row the partition never saw, and that
    # row would then be counted with no finding beside it.
    text = Path(source).read_text(encoding="utf-8")

    def refuse():
        # The legacy rule over the same text, so the legacy reader's own
        # exception — possibly an earlier row's — is the one raised.
        _family_grades(_family_rows(source, text))
        # Unreachable while that rule refuses every such line; stated so that
        # a change there cannot turn a refusal into an answer here.
        raise BackendContractError(f"{source} is not readable as an observation log")

    admitted, findings = _admitted_rows(text, refuse)
    return _family_grades(row for _, row in admitted), findings


#: Which observed (family, task class) pairs stand behind each **role** in
#: `policy/routing-table.md`. Written here, machine-readable, because the table
#: restated grades that nothing compared — and an independent audit found two of
#: them contradicted by the very command the file printed beside them.
#:
#: A role that spans several task classes takes the **weakest** of them. "Grades
#: are per task class, never per worker" is the rule the table itself states, and
#: a role cannot be stronger than its weakest evidenced class without averaging
#: adverse or absent evidence away.
ROLE_OBSERVATION_CLASSES: dict[str, tuple[tuple[str, str], ...]] = {
    "AUDIT_PRIMARY": (("claude-cli", "blind_closure_audit_primary"),),
    "AUDIT_CROSS": (("codex-cli", "blind_closure_audit_cross_vendor"),),
    "IMPL_SUBSTANTIVE": (
        ("claude-cli", "tool_extraction"),
        ("claude-cli", "documentation_and_policy_authoring"),
    ),
    "IMPL_ROUTINE": (("claude-cli", "bounded_repair"),),
    "IMPL_BOUNDED": (
        ("codex-cli", "confinement dispatch qualification (worker configuration ladder, 8 configs)"),
    ),
    "EXTRACT_LOCAL": (
        ("local-mlx", "read_only_extraction_and_classification"),
        ("local-mlx", "absence_reporting_under_leading_prompt"),
    ),
    "REVIEW_LOCAL": (("local-mlx", "analytical_code_review"),),
    "READER": (
        ("codex-cli", "reader_evidence_sweep"),
        ("codex-cli", "reader_consistency_sweep_against_supplied_ground_truth"),
    ),
}

#: Weakest first. Adverse evidence outranks absence, and absence outranks any
#: positive grade — so a role spanning several classes can never read stronger
#: than its worst one.
_GRADE_PRECEDENCE = (
    "contradicted",
    "unprobed",
    "environmental-unknown",
    "provisional",
    "confirmed",
)


def role_grade(role: str, graded: dict[tuple[str, str], TaskClassGrade]) -> str:
    """The grade a role carries, derived from its task classes. Weakest wins."""
    classes = ROLE_OBSERVATION_CLASSES.get(role)
    if not classes:
        raise BackendContractError(f"no observed task classes are recorded for role {role!r}")
    grades = [
        graded.get(key, TaskClassGrade(key[1])).grade for key in classes
    ]
    return min(grades, key=_GRADE_PRECEDENCE.index)


def record_for(
    family: str,
    graded: dict[tuple[str, str], TaskClassGrade],
    *,
    identity: BackendIdentity | None = None,
    **overrides: object,
) -> BackendRecord:
    """Assemble one backend's record from a derived grade table."""
    capability = {
        task_class: grade for (owner, task_class), grade in graded.items() if owner == family
    }
    base = identity or BackendIdentity(family=family)
    return BackendRecord(identity=replace(base, family=family), capability=capability, **overrides)


def _cli(argv: list[str]) -> int:
    """Print the derived grade table. A view over the log, never a record."""
    import argparse
    import sys
    from pathlib import Path as _Path

    parser = argparse.ArgumentParser(
        prog="backend_contract.py",
        description="Derive per-backend, per-task-class qualification from the observation log.",
    )
    parser.add_argument(
        "observations", nargs="?",
        default=str(_Path(__file__).resolve().parent.parent / "policy" / "observations.jsonl"),
        help="path to observations.jsonl",
    )
    args = parser.parse_args(argv)

    try:
        graded = grades_from_observations(args.observations)
    except Exception as exc:
        print(f"the observation log could not be read: {exc}", file=sys.stderr)
        return 2

    print(f"derived from {args.observations} — a view, not a record; the log wins")
    for (family, task_class), grade in sorted(graded.items()):
        counts = (
            f"{grade.validated} validated, {grade.contradicted} contradicted, "
            f"{grade.environmental} environmental"
        )
        print(f"  {family:14} {task_class:48} {grade.grade:22} ({counts})")
    print("  availability is never qualification; a grade at one class is unprobed at every other")
    return 0


if __name__ == "__main__":
    import sys

    # Run the module, not a second copy of it. A file executed as a script is
    # `__main__`, and a sibling that imports it BY NAME gets a separate module
    # object with separate class objects — so an `isinstance` check across that
    # boundary is False for an object that is exactly that class. It crashed
    # `project_context.py --project` against a real consumer's contract, on a
    # shape the suite covers completely: tests import the module and never run
    # it as a script. Imported statically, by name, because a dynamic import
    # would route around the toolbelt's import-closure check.
    from errors import run_cli
    from backend_contract import _cli as _entry

    raise SystemExit(run_cli(_entry, sys.argv[1:]))
