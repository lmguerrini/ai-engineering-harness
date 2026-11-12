# DESIGN — RP2.6.1 Q1: per-element quarantine in the observation and wait readers, and a blocking count in every consumer

**Change class:** MATERIAL
**Base revision:** 9844c60a563b243a1ea84846242549a60fa3ada4
**Frozen:** yes

Frozen against the 2.6.0 release commit before the readers it governs were written, with the corrections of its
later revisions folded in; read by `tools/design_record.py`. It reports; it authorises nothing. It supersedes
`RP2.6.1-DESIGN-Q0-first-quarantine-design.md`, whose falsification it records. Every `file:line` citation is
repository-relative in the base tree (the 2.6.0 release), so a reader can open it with
`git show 76a1356f3f7269fd6539d01c45993f6b4f6a65fc:<path>`.

## The evidence this design answers

`DECISIONS.md` D36 (2.6.0) decided that a reader quarantines what it cannot trust: a malformed or untrusted
observation row, wait or pool is reported with its reason, counted and excluded from every figure; the rest of the
record derives; and a non-zero count blocks closure, as a blocker the projection shows and never a mere warning.
2.6.0 delivered that for capacity pools only. For continuation waits and observation rows the readers still
refused the whole record on one untrusted element. A malformed wait made the projection, the console and the live
dashboard show UNKNOWN for a record whose good parts were readable; a malformed observation row did the same in the
projection, the console and the capability opening. This release applies
D36 to observation rows and waits. The design below is the whole of what it changes.

**This design does not complete D36.** D36's third clause offers writers a checker and a validated append
(`DECISIONS.md:1089-1091`). The founder deferred that clause on 2026-11-11, so the checker and the validated append
are not part of this release and 2.6.1 does not fully implement D36. A writer that appends an invalid row is still
not stopped before the write; the row is quarantined and counted when it is read. The scope of D36's quarantine is
stated under D36 in `DECISIONS.md`: it governs rows that carry at least one of six qualification fields, and a row
that carries none of them is an activity record, not a qualification observation (see "The scope of D36").

## The mechanism

**Additive readers beside the unchanged legacy readers; one partition; one read per consumer; a count that blocks.**

Every module below already has `from __future__ import annotations` (`tools/backend_contract.py:38`,
`tools/qualification.py:43`, `tools/continuation.py:54`, `tools/routing.py:45`), so annotations are stored as source
text and the signatures are the source text to write. Each name is added to its module's `__all__`. No existing name,
signature, `__all__` entry, public dataclass, default payload, record shape, command-line flag or state value
changes.

### The ten added public names

| Module | Signature (source text) | Returns |
|---|---|---|
| `backend_contract` | `def observation_row_conditions(rows: "Iterable[tuple[int, dict]]") -> "dict[int, str]":` | `{physical line: "P1".."P7"}` for every quarantined row, keys in ascending line order; no entry for a valid row. Pure, no I/O. An element whose second item is not a `dict` raises `BackendContractError(f"line {n} is a {type(row).__name__}, not an object")`. |
| `backend_contract` | `def grades_with_quarantine(source: str \| Path) -> "tuple[dict[tuple[str, str], TaskClassGrade], tuple[str, ...]]":` | (family grades over the admitted rows, findings) |
| `qualification` | `def read_observations_with_quarantine(source: str \| Path) -> "tuple[list[dict], tuple[str, ...]]":` | (admitted rows as the parsed `dict`s, in file order; findings) |
| `qualification` | `def qualifications_with_quarantine(source: str \| Path, *, invalidations: "tuple[Invalidation, ...]" = ()) -> "tuple[dict, tuple[str, ...]]":` | (per-configuration grades over the admitted rows, findings) |
| `qualification` | `def priors_with_quarantine(source: str \| Path) -> "tuple[dict, tuple[str, ...]]":` | exactly what `backend_contract.grades_with_quarantine(source)` returns |
| `continuation` | `def load_with_quarantine(path: str \| Path, *, max_bytes: int \| None = None) -> "tuple[ContinuationRecord, tuple[str, ...]]":` | (admitted record, findings) |
| `continuation` | `def derive_with_quarantine(record: ContinuationRecord, quarantined: "tuple[str, ...]", *, relative_to: str \| Path = ".", now: str \| None = None) -> LivenessReport:` | see "Wait derivation" |
| `continuation` | `def save_with_quarantine(record: ContinuationRecord, quarantined: "tuple[str, ...]", path: str \| Path) -> Path:` | see "Wait save" |
| `routing` | `def eligibility_report_with_quarantine(` + the parameter list below + `) -> "tuple[EligibilityReport, tuple[str, ...]]":` | (report over the admitted rows, findings) |
| `routing` | `def quarantine_closure_blockers(report: EligibilityReport, observation_findings: "tuple[str, ...]" = ()) -> "tuple[str, ...]":` | see "Routing" |

`Iterable` is not imported by `backend_contract` today; with postponed annotations the string annotation needs no
import, and none is added (imports stay static, standard-library or sibling:
`tools/tests/test_release_integrity.py:1387,1421`). A second public name for the partition function was rejected: the
one partition has one public name, and `activity` imports `backend_contract` directly (a sibling import with no
cycle, because `backend_contract` imports only the standard library). The surface is therefore ten names.

### The row partition (one closed list, implemented once)

The only implementation is `backend_contract.observation_row_conditions`. Every new row reader, the projection
routing panel, the capability-open routing component and `activity.pack_events` obtain row verdicts only from it. No
consumer re-implements any condition.

- **Identity-field list.** `backend_contract` cannot import `qualification` (`tools/qualification.py:49-56` imports
  `backend_contract`; a reverse import is a cycle). It carries a private `_KNOWN_IDENTITY_FIELDS` tuple, equal in
  content and order to `qualification.IDENTITY_FIELDS` (`tools/qualification.py:111`), stated with the same kind of
  comment as `continuation._IDENTITY_FIELDS` (`tools/continuation.py:143-150`) and pinned by an oracle the way
  `tools/tests/test_continuation.py:727` pins the continuation copy.
- **Input.** `(physical line, parsed object row)` pairs of one log, physical lines numbered by the owner's
  `_physical_lines` (`tools/backend_contract.py:335-374`, `tools/qualification.py:421-460`). Unparseable lines and
  parsed non-objects never reach it (see "Document-level refusals").
- **Fields read.** Exactly six: `configuration`, `identity`, `task_class`, `pool_id`, `qualification_basis`,
  `outcome`. The family derivation reads `configuration`, `task_class`, `pool_id`, `qualification_basis`, `outcome`
  (`tools/backend_contract.py:425-464`); the configuration derivation reads `configuration`, `identity`, `pool_id`
  (`tools/qualification.py:267-412`), then `task_class`, `outcome` (invalidation cap), `qualification_basis`,
  `outcome` (`:645-692`); invalidations read only the derived identity and task class (`:653-654`). No other row
  field feeds any figure.

**Conditions** (the first that holds; one finding per row). Evaluation order: the single-row conditions P1, P2, P3,
P4, P6, P7 in that order on every row; then the cross-row condition P5 over the rows no single-row condition
quarantined. "Present" means the key is in the row (a JSON `null` value is present).

| Id | Condition (exact) |
|---|---|
| P1 | `configuration` present and not a `str` |
| P2 | `identity` is a `dict` with at least one key not in `IDENTITY_FIELDS` |
| P3 | `task_class` present and a `list` or a `dict` (empty or not) |
| P4 | `pool_id` truthy and a `list` or a `dict` (a non-empty list or object) |
| P6 | `qualification_basis` present, not `null`, and not `"field"` or `"synthetic"` |
| P7 | `outcome` is not one of the strings `"validated"`, `"contradicted"`, `"environmental_failure"` (missing and `null` included) |
| P5 | Over the rows left after the single-row conditions: group by the legacy family key `(parse_configuration(row.get("configuration", "")).family, row.get("task_class", UNKNOWN))` (`tools/backend_contract.py:426-427`); in each group take each row's effective pool `row.get("pool_id") or UNKNOWN` (`:431`); if a group holds at least one `str` effective pool and at least one non-`str` effective pool, every row of that group whose effective pool is not a `str` is quarantined |

`UNKNOWN` is `backend_contract.UNKNOWN`, the uppercase string `"UNKNOWN"` (`tools/backend_contract.py:62`, imported by
`qualification`, `tools/qualification.py:49-56`). The lowercase string `"unknown"` is a different value: a row with
`task_class: "unknown"` is not in the bucket of a row with no `task_class` (both views accept both), while
`task_class: "UNKNOWN"` is (the family view refuses it at `:491`). Neither the bucket key nor the effective pool is
normalised: a literal pool `"UNKNOWN"` or `"unknown"` is simply a `str` pool. The family part of the key is
`parse_configuration`'s, which does normalise spellings of unknown (`tools/backend_contract.py:65-92`), so a missing
configuration and `"family=unknown"` share a family.

**Rows that are never quarantined.** A row both legacy readers accept stays a valid row with its 2.6.0 answer in
both views: `identity` that is a string; `identity` with a known key holding a list; `task_class` that is an integer,
`null`, `true` or `""`; `pool_id` that is an integer, an empty list, an empty object, `0`, or an integer beside
`true`; an integer pool in a different task class from a text pool; a missing `configuration`; an incomplete-identity
row (skipped by the configuration view, `tools/qualification.py:646-647`); a row whose task class is a falsy scalar
or the uppercase `UNKNOWN` (`:648-650`); and an invalidation-dropped row (`:653-662`). An empty list or object as
`task_class` is not in this class: P3 quarantines it. A negative oracle holds this list.

**Document-level refusals (not quarantine).** An unparseable line, or a line that parses to a non-object, still
refuses the whole document in every new reader (D36: "what cannot be parsed at all still refuses the record",
`DECISIONS.md:1086-1088`). Exact rule: whenever a new row reader refuses a document, it raises exactly the
exception, same type and same message, that the legacy reader of its view raises on the same file:
`qualification._read_rows` and `qualifications_from_observations` for `read_observations_with_quarantine` and
`qualifications_with_quarantine`; `grades_from_observations` for `grades_with_quarantine` and
`priors_with_quarantine`; `eligibility_report` for `eligibility_report_with_quarantine` (which keeps the routing
pre-read `RoutingError` for a non-object line, `tools/routing.py:1457-1497,1597`). The two views differ here and the
rule follows each: the configuration view reads every line before it reads any field
(`tools/qualification.py:463-489,645`), so it raises the line refusal; the family view raises row errors as it reads
(`tools/backend_contract.py:398-464`), so on a log where a quarantined row precedes the defective line its legacy
reader, and therefore `grades_with_quarantine` and `priors_with_quarantine`, raises that earlier row error. Missing
or unreadable files raise what the legacy reader raises. Invalid `invalidations` raise `QualificationError` before
the log is read (`tools/qualification.py:632-635`).

**What each legacy view does with each condition (2.6.0).** Configuration view =
`qualification.qualifications_from_observations` (`tools/qualification.py:614-728`), also what
`routing.eligibility_report` reads (`tools/routing.py:1678`). Family view = `backend_contract.grades_from_observations`
(`tools/backend_contract.py:377-493`) = `qualification.priors_from_observations` (`tools/qualification.py:731-738`).
"Complete" is the eleven-token configuration of the fixtures below; "incomplete" is `family=a-family` only.

| Condition | Configuration view, 2.6.0 | Family view, 2.6.0 |
|---|---|---|
| P1 | raises `AttributeError` (`tools/backend_contract.py:307`) | raises `AttributeError` |
| P2, complete row | raises `QualificationError` (`tools/qualification.py:347-351`) | accepts, row counted |
| P2, incomplete row | raises `QualificationError` (before the completeness skip) | accepts, row counted |
| P3, a non-empty object or list, complete row | raises `TypeError` (unhashable) | raises `TypeError` |
| P3, incomplete row, or an empty list on a complete row | accepts (skipped) | raises `TypeError` |
| P4 | accepts (`str(pool)`, `:410-412`) | raises `TypeError` (`:431`) |
| P5 | accepts | raises `TypeError` (`:491`) |
| P6, complete row | raises `QualificationError` (`:674-677`) | raises `BackendContractError` (`:439-444`) |
| P6, incomplete row | accepts (skipped) | raises `BackendContractError` |
| P7, complete row | raises `QualificationError` (`:689-692`) | raises `BackendContractError` (`:457-464`) |
| P7, incomplete or schema-free row | accepts (skipped) | raises `BackendContractError` |

Consequences, pinned on the fixtures below (fifty-seven inputs, no violation found at design time): a log both views
accept has no quarantined row; deleting a log's quarantined physical lines yields a log both views accept; a log with
any quarantined row is refused by at least one view. These are fixture results and the last section states what is
argued beyond them.

**Fixture rows.** Base row `{"configuration": C, "task_class": "T", "outcome": "validated"}`, with C complete =
`"surface=a-surface family=a-family agent=a-client model=a-model model_observed=a-model identity_method=execution_surface_turn_record auth=subscription effort_observed=high isolation=read-only network=none build=1.2.3"`
and C incomplete = `"family=a-family"`. Each log fixture replaces or deletes one field of the base row (complete
unless marked "i"). C0 base; C1 `configuration: 5`; C2 `null`; C3 `["x"]`; C4 `{}`; C5/C5i `identity: {"bogus": "x"}`;
C6 `identity: "x"`; C7 `identity: {"effort": ["x"]}`; C8/C8i `task_class: ["x"]`; C9 `5`; C10 `null`; C11
`{"a": 1}`; C12 `true`; C13 `pool_id: 5`; C14 `["x"]`; C15 `{"a": 1}`; C16 two rows `pool_id: 5`, `pool_id: "p"`;
C17/C17i `qualification_basis: "other"`; C18 `["x"]`; C19/C19i `outcome: "VALIDATED"`; C20 `outcome` deleted; C21
`["x"]`; C22 `task_class: ""`; C23 `configuration` deleted; C24 `configuration: true`; C25 the row
`{"recorded_at": "2026-05-01", "subject": "a real row"}`. E1 `pool_id: []`; E2 `pool_id: {}`; E3 two rows `pool_id: 5`
and base; E4 two rows `pool_id: 5`, `pool_id: true`; E5 two rows `pool_id: 5.5`, `pool_id: "p"`; E6
`task_class: []`; E7 incomplete `task_class: {}`; E8 `pool_id: 0`; E9 two rows `pool_id: 5` and
`pool_id: "p", task_class: "U"`; E10 two rows `pool_id: 5, identity: {"bogus": "x"}` and `pool_id: "p"` (P2 on line 1
only); E11 two rows `pool_id: 5` with `outcome` deleted, and `pool_id: "p"` (P7 on line 1 only); E12 two rows: base
with `pool_id: 5` and `configuration`, `task_class` deleted, then `{"recorded_at": "x"}` (P7 on line 2 only); E13 four
rows: base, C1, C5, C14 (P1, P2, P4 on lines 2 to 4); E14 `outcome: true`; E15 `qualification_basis: ["field"]`; E16
two rows `task_class: 1, pool_id: 5` and `task_class: true, pool_id: "p"` (P5 on line 1). Sentinel cases (two rows
unless stated; "no `task_class`" means the field is deleted): R1 no `task_class`, `pool_id: 5` and
`task_class: "unknown"`, `pool_id: "p"` (valid); R2 the same with `task_class: "UNKNOWN"` (P5 on line 1); R3
`pool_id: 5` and `pool_id: "UNKNOWN"` (P5 on line 1); R4 `pool_id: 5` and `pool_id: "unknown"` (P5 on line 1); R5 no
`task_class`, `pool_id: 5` and `task_class: "U"` with no pool (valid); R6 `configuration` deleted, `pool_id: 5` and
`configuration: "family=unknown"`, `pool_id: "p"` (P5 on line 1); R7 no `task_class`, `pool_id: 5` and
`task_class: "Unknown"`, `pool_id: "p"` (valid); R8 no `task_class`, `pool_id: 5` and no `task_class`, no pool (P5 on
line 1); R9 one row `task_class: "UNKNOWN"` (valid); R10 one row `task_class: "unknown"` (valid); R11 one row
`pool_id: "UNKNOWN"` (valid).

### What the row readers return

For one log file `L`, let `Q` be `observation_row_conditions` over its parsed object rows and `L-Q` the same file
with the quarantined physical lines deleted. When `L` has no document-level defect:

- `grades_with_quarantine(L)[0] == grades_from_observations(L-Q)`, and `priors_with_quarantine(L)` is the same pair.
- `qualifications_with_quarantine(L, invalidations=X)[0] == qualifications_from_observations(L-Q, invalidations=X)`.
- `read_observations_with_quarantine(L)[0]` equals `qualification._read_rows(L-Q)`.
- `eligibility_report_with_quarantine(L, **K)[0] == eligibility_report(L-Q, **K)` for every keyword set `K`.
- The second value of every one of them is the same tuple: one finding per entry of `Q`, in line order.
- With `Q` empty, `L-Q` is `L`, so each first value equals the legacy answer on `L`.

These equalities define the readers. An implementation may compute them any way (a shared private grading helper is
the expected way, `tools/backend_contract.py:466-493`, `tools/qualification.py:694-728`), but it must not change any
legacy function's observable behaviour. On a log exactly one legacy view accepts, the new reader of that view
differs from its legacy answer only by the rows in `Q`. One further difference in the configuration view: a
quarantined row that legacy would have dropped by an invalidation no longer creates the default `TaskClassGrade`
entry legacy adds for dropped keys (`tools/qualification.py:726-727`) and no longer counts toward the adverse-drop cap
(`:654-661`). These differences are confined to the new names.

**The single-read rule.** Each new reader reads the file once, parses that text once, partitions it once, and grades
the admitted rows of that one text, whether or not any row was quarantined. It never hands the path to a legacy
reader, because that reader would read the file a second time, and a row appearing between the two reads would be
graded without a finding beside it. When invalidations are supplied, the admitted rows of the one reading are still
the only rows graded: an invalidation never revives a quarantined row and a quarantined row never counts toward the
adverse-drop cap. Consumers obey the same rule: a consumer takes its grades, its figures and its count from one
partitioned reading and makes no second legacy call on the same log.

### Waits

Let `raw` be the parsed record and `W = raw.get("waits")`.

1. If `continuation.load` accepts the record, `load_with_quarantine` returns an equal record (field by field, tuple
   types included) and `()`. This covers every falsy `W` (missing, `{}`, `null`, `""`, `0`, `[]`, `false`, `0.0`;
   `tools/continuation.py:1309`) with zero findings.
2. Otherwise, if `W` is a `list`, entry *i* (1-based) is quarantined if and only if `Wait(**_checked_wait(entry))`
   raises a `GateRefusal` (in practice `IntegrityError` or `PreconditionError`, `tools/errors.py:29-56`) or a
   `TypeError`. If `load` accepts the record with the quarantined entries removed from `waits` (everything else
   unchanged), `load_with_quarantine` returns that admitted record and one finding per quarantined entry, in list
   order.
3. In every other case `load_with_quarantine` raises exactly what `load` raises on the original record (same type,
   same `cause`, same `detail`). This covers a truthy non-list `W`, a non-object document, unreadable JSON, the
   `max_bytes` refusals, a missing `capability`, malformed `actionable`, `blockers`, `budgets` or `evidence`, an entry
   raising any other exception type, and a record whose waits are malformed and that also has a later whole-record
   defect: such a record stays a whole-record refusal with the 2.6.0 exception.

There is no intentional incompatibility with `load`. A wait without `declared_at` is given `continuation.now()` when
it is constructed (`tools/continuation.py:351-352`), so two loads of the same file can differ in `declared_at`; every
fixture used for record equality gives every wait an explicit `declared_at`.

Wait fixtures: W0 to W7 are the falsy `waits` values above on an otherwise valid record; W8 to W11 are truthy
non-lists; W12 a good wait `{"job_id": "human", "kind": "human", "expects": "a decision", "declared_at": "2026-05-01T00:00:00+00:00"}`;
W13 `[good, {}]`; W14 `["x"]`; W15 `[good + "bogus": 1]`; W16 `[good with job_id "no spaces allowed"]`; W17 the good
wait as a single object; W18 and W19 `blockers` `{}` and `""`; W20 `[{"job_id": "x", "kind": "bogus-kind", "expects": "e"}, good]`
with `blockers: [{"kind": 5}]`; W21 that bad wait with `actionable: [[]]`; W22 that bad wait and no `capability`; W23
`[bad-kind, good, {"job_id": "y", "kind": "human"}]` (two findings); W24 `[{"job_id": "y", "kind": "human"}]` with
`budgets: "x"`.

**Wait derivation.** `derive_with_quarantine(record, quarantined, relative_to=..., now=...)`: with `quarantined`
empty it returns a report equal to `derive(record, relative_to=..., now=...)` with the same arguments. With
`n = len(quarantined) > 0`, let `A` be `derive(record, ...)` over the admitted record; it returns
`dataclasses.replace(A, state=State.RECOVERY_REQUIRED, why=W)` with
`W = f"{n} wait {'entry' if n == 1 else 'entries'} quarantined; closure blocked. Of the admitted part alone: {A.why}"`,
whatever `A.state` is. Every other field equals `A`'s, so `wake_required` is true (`tools/continuation.py:750-753`).
If `derive` raises on the admitted record, `derive_with_quarantine` raises the same exception. No new `State`,
`Disposition` or `LivenessReport` field is added (`tools/continuation.py:120-126,728-746`;
`tools/tests/test_background_governance.py:266`).

**Wait save.** `save_with_quarantine` with a non-empty `quarantined` raises
`PreconditionError("a record read with quarantined wait entries is not saved, because saving it would drop them",
path=str(path), quarantined=len(quarantined))` before any filesystem call: no write, no parent-directory creation
(`save` creates parents, `tools/continuation.py:1159`), target bytes unchanged, an absent target stays absent. With
`quarantined == ()` it is identical to `save(record, path)`. `save_with_quarantine` saves the record when there are no findings and otherwise refuses before writing anything; a consumer never saves a record that came with findings.

### Finding shape

Every finding is a value of type exactly `str` (not a subclass), at most 200 characters (longer text is cut to its
first 200), and never carries a field value of the input other than the locator.

- Row: `f"line {N}: {Pk} {REASON}"`, `N` the physical line, `Pk` the condition id, `REASON` fixed per condition: P1
  `configuration is not text`; P2 `identity names a field nothing reads`; P3 `task_class is a list or an object`; P4
  `pool_id is a non-empty list or object`; P5 `pool_id is not text beside a text pool_id of the same family and task
  class`; P6 `qualification_basis is not field, synthetic or null`; P7 `outcome is not validated, contradicted or
  environmental_failure`. Example: `line 3: P2 identity names a field nothing reads`.
- Wait: `f"wait entry {N}{J}: {C}: {T}"[:200]`, `N` the 1-based list position; `J` is `f" (job_id {x})"` only when the
  entry is a `dict` whose `job_id` is a `str` matching `_ID` (`tools/continuation.py:88`), else `""`; `C` the raised
  exception's class name; `T` the exception's `cause` for a `GateRefusal` (fixed texts in
  `tools/continuation.py:1174,1176,1209,273-375`), and the fixed text `the entry does not have the fields a wait has`
  for a `TypeError`, whose own message would echo an input key. Example:
  `wait entry 1 (job_id x): IntegrityError: no such wait kind`.
- Order is file order (line or list position). Count is `len(findings)`.

### Blocking observables, per consumer

Notation: `E(n)` is `"entry"` if `n == 1` else `"entries"`. A zero count means the consumer's input has no
quarantined row or wait; its output is then byte-identical to 2.6.0 on the comparison fixtures.

**Routing.** `eligibility_report`, `EligibilityReport` (fields `task_class, purpose, require_distinct_vendor, subject,
rows, notes, quarantined, runtime_states_supplied`, `tools/routing.py:1326-1342`), `as_dict`, `render` and every
routing command-line mode are unchanged (`tools/routing.py:2276-2492,2500-2650`). The `quarantined` field and JSON key
keep meaning capacity quarantine. `eligibility_report_with_quarantine` has a parameter list identical in names, kinds,
order, defaults and annotation source text to `eligibility_report` (`tools/routing.py:1540-1571`):
`observations_path: "str", *, task_class: str, purpose: str = ROUTINE, require_distinct_vendor: bool = False,
subject: "Derivation | None" = None, manifests: "Iterable[provider_manifest.ProviderManifest]" = (),
capacity_pools: "Iterable[capacity.Pool]" = (), authorised_pools: "Iterable[str]" = (),
environment: "Mapping[str, str] | None" = None, now: "float | None" = None,
quarantined_pools: "Mapping[str, str] | None" = None, capacity_document: object = _CAPACITY_NOT_SUPPLIED,
cost_policy: "capacity.CostPolicy | None" = None,
runtime_states: "Mapping | Iterable[provider_state.RuntimeState] | None" = None`. The default of
`capacity_document` is the same `_CAPACITY_NOT_SUPPLIED` object (`tools/routing.py:110`). An oracle compares the two
`inspect.signature` values parameter by parameter. `quarantine_closure_blockers(report, observation_findings=())` is
pure. It returns, in this order, `f"capacity: {n} pool element(s) quarantined; closure blocked"` when
`n = len(report.quarantined) > 0`, then `f"observation log: {m} row(s) quarantined; closure blocked"` when
`m = len(observation_findings) > 0`; `()` when both are zero. Closure is blocked if and only if the result is
non-empty. It reads only `report.quarantined` and the length of `observation_findings`; never `rows`, `eligible`,
`notes`, nor any match between a finding and a row. No production caller closes from an eligibility report today
(the only production caller of `eligibility_report` is the command line, `tools/routing.py:2458`), and the routing
command line does not call the new functions in this release. Residual, stated: `routing.py --eligibility` on a log
with rows only the family view refuses keeps listing eligible rows without naming them, as 2.6.0 does; accepting
that residual is a founder decision not yet taken.

**Capability open.** `_routing_component` (`tools/capability_open.py:641-738`) takes its figures from one call of the
private combined reading `qualification._observation_reading(log)` (`:706`), which returns the four values
`(grades, priors, admitted rows, findings)` from one read of the log (`tools/qualification.py:833`): one read, one
parse, one partition, then the per-configuration grades, the family priors and the admitted rows are all taken from that
text. **Implementation correction.** An earlier description of this design had the component call the three public
readers `qualifications_with_quarantine`, `priors_with_quarantine` and `read_observations_with_quarantine` in sequence,
mirroring the three legacy calls (`:695-698`). That reads the file three times, which the single-read rule forbids: a row
appearing between the reads could be graded by one reader and absent from another, or graded with no finding beside it.
The shipped component therefore uses the one combined reading, and the projection routing panel does the same
(`tools/projection.py:1008`). The three public readers stay as the additive interface for outside callers and are
defined by the same equalities. A raise keeps the 2.6.0 `except` branch and its text (`:699-703`), which by the
document-level rule is byte-identical to 2.6.0 on every log with a document-level defect.
With `n > 0` findings: `ComponentResult(name="routing", state=UNVERIFIABLE, required=True, findings=F, notes=N)`
(`blocking` default `True`), where `F` is `(f"{n} observation row(s) quarantined from {log}; closure blocked",)`, the
first 8 findings, and `(f"{n - 8} more",)` when `n > 8`, and `N` are the 2.6.0 notes (`:705-716`) computed over the
admitted rows only; `identity_from_observation` is never called on a quarantined row (it raises on P2,
`tools/qualification.py:345-351`). `ReadinessReport.ready` is false (`:155-157`) and the command-line exit is 1
(`:1008`). A zero count is byte-identical to 2.6.0.

**Projection: one coordinator reading, every state surface.** `project()` (`tools/projection.py:1279-1342`) computes,
once and before any panel, a private reading `(record, findings, report, failure)` by a private helper that does:
`record_path.is_file()` false gives `(None, (), None, None)`; else `load_with_quarantine(record_path)` raising gives
`(None, (), None, exc)`; else `derive_with_quarantine(record, findings, relative_to=record_path.parent)` raising gives
`(None, findings, None, exc)`; else `(record, findings, report, None)`. One call of each function, one implicit
`now`. `_liveness_panel` gains a keyword-only `reading=None` (with `None` it computes the same reading itself and
still returns `(panel, record)`); `_headline` gains `report=None`: `_headline(record, record_path=None, *,
report=None)` (with `record is None` it returns the 2.6.0 text; with neither it derives exactly as 2.6.0,
`:2069-2107`). `project()` passes the reading to the liveness panel, its `report` to the headline and to
`_states_panel(record, report)` (in place of `_report_or_none(record, record_path)`, `:1325`), and in the
rendering-fallback branch (`:1301-1311`) takes `record` from the reading instead of calling `continuation.load`. No
projection code calls `continuation.load`, `continuation.derive`, `load_with_quarantine` or
`derive_with_quarantine` except that helper. Invocations are counted regardless of how `projection` binds the
names: the count instruments the functions themselves. `_report_or_none` stays defined, unused by `project()`.
Pre-existing private calls keep working unedited (`tools/tests/test_behaviour_findings.py:265,289,307`). The
routing panel (`_routing_panel`, `:915-1030`) likewise takes its grades, priors, figures and findings from one
quarantine-aware reading of the log and no longer calls the public
`qualification.qualifications_from_observations` (answer 19 below).

The twelve state surfaces all name the same state, which for a record with a malformed wait is
`RECOVERY_REQUIRED`: the headline state word; the vocabulary panel's `THIS ONE` label (`:553-587`); the liveness
`state` line; the liveness panel `summary`; the liveness `why` line (begins with the count); the rendered headline
line (`:320-332`); the HTML state paragraph and its verdict class `v-bad` (`:1813-1835`, `_verdict_tone`
`:2028-2040`); `Projection.next_action` (`:313-318`), never `"wait — see the deadline above"` unless the state is
`WAITING_ON_IDENTIFIED_JOB` (`:513-514`); the console's `Site.state` and `Site.tone` (`tools/console.py:63-89`,
not edited); the live dashboard project `state` for the same root; and the exit statuses: `projection._cli` returns 1
exactly when the view has unknowns (`:2143`), and `console._cli` returns 1 exactly when a site has no view or has
unknowns (`tools/console.py:4006`).

Visibility. Liveness panel with `n > 0` wait findings: the first entry of `panel.unknown` is
`f"{n} wait {E(n)} quarantined from {record_path}; closure blocked"`; the finding lines are said immediately after
the `why` line and before `COORDINATOR_WAKE_REQUIRED`: the first 8 findings, each `panel.say(finding, Tone.MUTED,
label="quarantined", depth=1)`, then `panel.say(f"{n - 8} more", Tone.MUTED, label="quarantined", depth=1)` when
`n > 8`. If the derive failed (`failure` set, `findings` non-empty), `panel.unknown` is the count entry followed by the
2.6.0 entry `f"the continuation record could not be derived: {failure}"`, and the panel returns `(panel, None)`: the
count is never lost to a later exception. Routing panel with `m > 0` row findings: the first entry of its
`panel.unknown` is `f"{m} observation row(s) quarantined from {log}; closure blocked"`; the finding lines (same form,
first 8 then `f"{m - 8} more"`) are said immediately after the `complete identities` line;
`panel.summary = f"{m} quarantined; {len(graded)} configuration(s), {len(priors)} prior(s)"` with
`panel.summary_tone = Tone.BAD`. Each count entry makes `Projection.unknowns` non-empty, is hoisted once by `attention`
(`:254-289`), is counted in the header line, and is never collapsed (`_section`, `:1899-1923`); projection and console
exits are therefore 1 whenever a count exists. The routing panel's `observations` line and figure, `complete
identities`, `configuration-specific` and prior figures are computed from the admitted rows (`:961-968`); the
liveness panel makes no line and no `job` cell for a quarantined wait. A zero count renders text and HTML
byte-identical to 2.6.0 on the comparison fixtures.

**Live dashboard and Mission Control.** `_ProjectCache` (private, `tools/live_dashboard.py:1094-1110`) gains one
field appended last, `wait_findings: tuple = ()`; keyword construction in existing tests keeps working
(`tools/tests/test_live_dashboard.py:1630`). A new private loader returns `(record, wait_findings, error)`; on any
refusal its `error` string is exactly what `_load_record` produces for the same record (`:1113-1129`); `_load_record`
and `_load_record_bounded` keep their shape and behaviour. `_observe_project` (`:1868-1902`) loads through the new
loader with `max_bytes=MAX_RECORD_BYTES` (`:157`) and derives with
`continuation.derive_with_quarantine(cache.record, cache.wait_findings, relative_to=root, now=_iso(now_epoch))`, the
only derivation site, shared by `build_snapshot` (`:1953-1996`), the observer's ticks and Mission Control.
`_bounded_warnings` (`:231-257`) gains one keyword-only parameter with a default, appended last: `wait_first: int = 0`;
its omitted-count note gains `f", {h} of them wait quarantine findings"` after the existing per-source suffixes, with
`h = max(0, capacity_first + native_first + wait_first - max(len(kept), capacity_first + native_first))`, and the
suffix also appears when `h == 0` on an overflow note when wait findings are present. With `wait_first == 0` every
existing call returns byte-identical lines (`tools/tests/test_live_dashboard.py:863-891`). `_project_snapshot`
(`:1643-1865`) with `n = len(cache.wait_findings) > 0` and a record: (i) the reserved line
`f"CONTINUATION.json: {n} wait {E(n)} quarantined; closure blocked"` is passed as the first `trailing` line, before
any caller-supplied `trailing` (the degraded label, `:2130`); (ii) wait lines are the first 8 findings, each clipped,
plus `f"{n - 8} more wait entries were quarantined and are not listed"` when `n > 8`, and the warnings list passed is
`list(cache.capacity_warnings) + wait_lines + warnings` with `wait_first=len(wait_lines)`; (iii) `state` is
`report.state` (`RECOVERY_REQUIRED`) and `state_reason` is the clipped `report.why`, which begins with the count; (iv)
`work` is `{"active": None, "queued": len(unblocked), "blocked": len(record.blockers), "completed": len(finished)}`
when findings exist or `report.unobservable` is non-empty (the `report is None` branch is unchanged, `:1701-1703`),
with the warning `f"the number of running workers is not established ({n} wait {E(n)} quarantined); an unreadable
observation is not proof of zero"` appended when findings exist, followed by the existing unobservable warning
(`:1704-1709`) when `report.unobservable` is non-empty; (v) every other field is read from the admitted record as for
any readable record. If the derive raised, `state` is `UNKNOWN` with the derive error as in 2.6.0 (`:1663-1665`) and
(i) and (ii) still apply. No new key is added to `rp-live-dashboard-1` (closed key set,
`tools/tests/test_live_dashboard.py:119-131`). Mission Control is not edited: its `[:16]` head slice
(`tools/mission_control_server.py:241`) keeps the reserved line because the base list is at most 16 lines with the
reserved line inside it and Mission Control appends after it; its `mission` and `coordination` readings now read the
admitted record (`tools/mission_control_projection.py:544-548` no longer fires for such a record). A zero count gives
snapshot rows byte-identical to 2.6.0. The changed dashboard rows and warning forms need a short visual
re-acceptance; the installed dashboard contract stays valid.

**Activity.** Waits: `pack_events` (`tools/activity.py:412-525`) loads the record through `load_with_quarantine`. A
raise keeps the single 2.6.0 event (`:423-433`; `tools/tests/test_activity.py:392-398`). Otherwise the admitted
record's events are emitted as in 2.6.0, then, after the loop over the admitted waits, one event per finding:
`Event(when="", kind="unreadable", subject="continuation wait", detail=finding[:160], project=project,
source=f"{root / 'CONTINUATION.json'} wait entry {N}", tone="unknown")`, `N` the quarantined entry's original 1-based
position in the `waits` list (the same `N` as in the finding text; for `[good, bad]` the source ends `wait entry 2`).
Observation rows: for each `**/observations.jsonl` (`:494`), inside the existing `try` (`:495-525`), the text is read
once; a pre-pass parses every physical line (`qualification._physical_lines`), skips blank, unparseable and
non-object lines, and computes `Q = backend_contract.observation_row_conditions(...)` over all parsed object rows of
the log, independent of `limit`, so every row gets the same verdict everywhere. Activity exemption: a row in `Q`
that carries none of the six fields is an activity record, not a qualification observation, and activity treats it
exactly as 2.6.0 does: a dated `observation recorded` event when it states a time, the "the row states no time"
event when it does not (`:507-512`; `tools/tests/test_activity.py:351` needs that event). Let `Q'` be `Q` minus the
exempt rows. The 2.6.0 per-line loop runs unchanged except that a line in `Q'` produces no event at all. After that
log's loop, when `m = len(Q') > 0`, exactly one event is appended whatever `limit` says:
`Event(when="", kind="unreadable", subject=log.name, detail=(f"{m} row(s) quarantined; closure blocked: " + ", ".join(f"line {N} ({Pk})" for each row of Q' in line order))[:160], project=project, source=str(log), tone="unknown")`.
The count is the first token, so the cut cannot remove it; the event is in `events` and counts toward the `limit`
checks of later logs. Unparseable lines keep their events (`:499-506`); a parsed non-object row still makes
`pack_events` raise `AttributeError` when the loop reaches it (legacy behaviour, not repaired); the pre-pass never
raises on it. The pinned tests `tools/tests/test_activity.py:351`, `:365` and `:381`, and `:518-535`, stay as they are.

### What is unchanged

No record shape, field, `Wait` key, sibling file, public-dataclass field, default-payload key, command-line flag,
`State` or `Disposition` value, or dependency is added. The public dataclasses of the eight changed modules
(`qualification`: `ConfigurationIdentity, Invalidation, Prior, Equivalence`; `routing`: `Derivation,
AvailabilityObservation, Candidate, Eligibility, Role, RouteReport, PoolState, EligibilityRow, EligibilityReport`;
`continuation`: `Wait, Blocker, ContinuationRecord, WaitObservation, LivenessReport, Reconciliation`;
`backend_contract`: `BackendIdentity, TaskClassGrade, BackendRecord`; `projection`: `Line, Cell, Panel, Projection`;
`capability_open`: `ComponentResult, ReadinessReport`; `live_dashboard`: `RegistryEntry`; `activity`: `Day,
RepositoryActivity, Event`) keep their fields. The only dataclass that gains a field is the private
`live_dashboard._ProjectCache`. Every legacy function, default report payload, rendered text and command-line answer
of these modules answers exactly as 2.6.0 does on the comparison fixtures. `console.py` and
`mission_control_server.py` are not edited; their answers change through the modules they read. Old-reader
statement: not applicable, because no record shape changes.

### The comparison harness against 2.6.0

- **Trees.** In each test file that needs the baseline, one module-scoped fixture extracts `git archive --format=tar
  76a1356f3f7269fd6539d01c45993f6b4f6a65fc` (read-only, to a pipe; `tarfile` extraction with `filter="data"`) twice,
  into `baseline/` and `candidate/` directories under the pytest temporary factory; in `candidate/` only, every
  `tools/*.py` of the working tree overwrites or is added to the extracted copy. Both sides therefore share
  byte-identical `PACK_MANIFEST.json`, `policy/` and `templates/`. The base revision is read from
  `PACK_MANIFEST.json` `baseline_revision` as `_qualified_baseline` reads it
  (`tools/tests/test_release_integrity.py:538-553`). No test uses `tempfile.TemporaryDirectory`. Git runs with
  `GIT_OPTIONAL_LOCKS=0`.
- **Runs.** Each case runs on both sides as a subprocess (`sys.executable -B`, `PYTHONDONTWRITEBYTECODE=1`, `sys.path`
  at that side's `tools/`), printing one canonical text: `repr` of the return value, or
  `{"raised": <type name>, "cause": <str(exc)>}`; a command-line case captures stdout, stderr and exit code. Both
  sides run with the same fixed `PYTHONHASHSEED=0`, which is environment control and not an output normalisation.
- **Two normalisations, no others.** First, each side's own tree root string is replaced by `<ROOT>` in the captured
  text. Second, and only inside an uncaught-exception traceback printed by a real command-line process, the line number
  of a traceback frame, `File "<ROOT>/tools/<name>.py", line <digits>`, becomes `line <LINE>`; the frame paths, the
  quoted source lines, the final exception line, stdout and the exit code stay compared, so a candidate that adds
  lines above an unchanged crash site does not fail the comparison while the crash itself stays pinned.
- **Command-line modes** of the changed tools are compared byte for byte, including the no-argument defaults that read
  each side's own `policy/observations.jsonl`, and `--now` is passed wherever offered. `live_dashboard.py --once` and
  `mission_control_server.py --once` read the wall clock and offer no `--now`, so they are pinned through library calls
  with a fixed clock on both sides: `live_dashboard.build_snapshot(registry, now=T0)` (`tools/live_dashboard.py:1953`)
  and `mission_control_server.MissionControlObserver(registry, clock=lambda: T0).snapshot()`
  (`tools/mission_control_server.py:209-213`).
- **Clocks.** `project()` takes no `now`, so projection and console fixtures carry no `updated_at`, only `human` waits
  without `declared_at`, no wait `path` and no deadline. Activity and dashboard fixtures give every wait an explicit
  `declared_at` and no `not_beyond_seconds` (activity's `deadline passed` event reads the wall clock,
  `tools/activity.py:452-468`).
- **Fixture set.** Logs C0 to C25, E1 to E16 and R1 to R11; records W0 to W24; the shipped `policy/observations.jsonl`
  (read only); each consumer's existing clean fixture shape; and three continuation records with a malformed wait
  removed.
- **What it proves:** equality on these fixtures, except on inputs of the four changed classes below, which are
  intended changes. It does not prove equality on every input.

## Designs considered

| # | Design | Verdict | Why |
|---|---|---|---|
| 1 | Q0: the first frozen version of this design | REJECTED | falsified before the release: a lowercase missing-value sentinel, a second read of the file when nothing was quarantined, a projection seam that cannot hold with a single read, and test expectations that contradicted the design (history in Q0) |
| 2 | keep refusing the whole record on one untrusted element, and only report better | REJECTED | it leaves D36's guarantee unmet for rows and waits; two coordinator positions and every project's routing view stay UNKNOWN for one bad element |
| 3 | change the legacy readers to quarantine in place | REJECTED | it changes every legacy answer, payload and command line for every caller; additive names change none |
| 4 | refuse the whole document when a pool type is mixed within one family (P5) | REJECTED | it would refuse logs one view accepts today and is not per-element quarantine |
| 5 | a second public name for the partition, or each consumer re-implementing the conditions | REJECTED | a second name adds surface for no caller that needs it; a second implementation is a second answer to one question |
| 6 | let a consumer call the legacy reader for its figures and the new reader for its count | REJECTED | two reads of one file: a row appearing between them is graded with no finding beside it |
| 7 | additive readers over one partition, one read per consumer, a blocking count in each consumer (this record) | SELECTED | every rule is local and stated with its legacy line; legacy answers are unchanged; the rest of the record derives and the count blocks |

## Failure modes of the selected design

| # | Failure mode | What keeps it from being silent |
|---|---|---|
| 1 | a row both legacy readers accept is quarantined (for example by a lowercase missing-value sentinel) | the closed condition list uses the uppercase constant; a negative oracle holds every both-accept fixture (O4) |
| 2 | a quarantined row is graded or counted by some figure | one partition, one read; every consumer figure is derived from the admitted rows (O3, O13) |
| 3 | a row appearing between two reads is graded without a finding | single-read rule, pinned by read-counting oracles and by mutation controls whose result the gate record states (O3, O13) |
| 4 | a new reader answers a document-level defect differently from the legacy reader | exact exception rule per view (O2, O8) |
| 5 | a legacy function, payload or command line changes | baseline comparison on the fixture set (O5, O12); public-dataclass shape test (O14) |
| 6 | the count is shown but does not block, or blocks some surfaces and not others | one coordinator reading feeding twelve surfaces; exit rules asserted (O9, O10) |
| 7 | the count is lost behind a crowded warning list or a later exception | reserved warning line placed last (before the degraded-registry label in a degraded pass), counted remainder, count entry kept ahead of a derive failure (O11) |
| 8 | a record read with findings is saved and the quarantined entries are lost | `save_with_quarantine` refuses before any filesystem call (O8) |
| 9 | an activity-only row is treated as a qualification observation, or the reverse | the six-field test; pinned existing activity tests (O6) |
| 10 | an answer changes outside the list below | comparison on the fixture set; any change outside the list is a stop (O12) |
| 11 | the dashboard changes its closed key set | key-set equality (O11) |
| 12 | a command-line crash kept from 2.6.0 is mistaken for a regression | disclosed as a known limitation and pinned by the comparison with its traceback line numbers normalised |

## Authority boundaries

This design may: read a record or a log once, partition its elements by the closed condition list, report each
quarantined element with a fixed finding, count them, exclude them from every figure, derive the rest, and show the
count so that it blocks closure. It must never: write or repair a record, a log or a wait; save a record that came
with findings; grade, count or display a quarantined element as a figure; change a legacy function, payload, rendered
text, command line, record shape or state value; add a command-line flag or a dashboard key; end, restart or dispatch
a worker; choose among eligible candidates; or deliver D36's checker and validated append, which are deferred. It
weakens no row of the human-decision matrix. Its scope under D36 is recorded in `DECISIONS.md` under D36.

## Oracles, frozen before implementation

Selectors are test files and test names under `tools/tests/`; they were frozen before the readers were written and
changed afterwards only by the recorded corrections (see Q0).

| ID | Kind | The property it settles | Selector |
|---|---|---|---|
| O1 | ACCEPTANCE | a malformed observation row is quarantined once, the valid rows beside it grade, and the legacy reader still raises on the same log | test_qualification.py -k test_bad_observation_row_quarantines_once_and_good_row_grades |
| O2 | NEGATIVE | document-level refusals (unparseable line, non-object line, missing file, invalid invalidations, a quarantined row ahead of a bad line) raise each view's legacy type and message from every new reader | test_qualification.py -k document_level_refusals; test_backend_contract.py -k test_additive_family_grade_reader |
| O3 | ACCEPTANCE | one partition feeds every figure a consumer shows; an invalidation never revives a quarantined row; with no quarantine every reader equals the legacy answer | test_qualification.py -k test_one_partition_feeds_every_figure_a_consumer_shows; test_qualification.py -k test_an_invalidation_never_revives; test_qualification.py -k test_quarantine_readers_equal_legacy |
| O4 | NEGATIVE | rows both legacy readers accept, including the uppercase and lowercase sentinel cases, are never quarantined by any reader or by activity | test_qualification.py -k test_rows_both_legacy_readers_accept_are_never_quarantined |
| O5 | ACCEPTANCE | each partition condition matches the per-reader legacy table on the fixture set, with the finding texts as stated | test_qualification.py -k test_each_partition_condition_matches_the_per_reader_legacy_table; test_backend_contract.py -k test_family_reader_knows_the_same_identity_fields |
| O6 | ACCEPTANCE | activity: a quarantined row is counted and not dated, a row with no timestamp gives the count event only, the count event is emitted past `limit`, activity-only rows keep their 2.6.0 events, a quarantined wait gives one event per entry with its original position | test_activity.py -k test_activity_quarantined_observation_row_is_counted_not_dated; test_activity.py -k test_activity_quarantine_emits_event |
| O7 | ACCEPTANCE | routing: the valid row stays eligible while the closure blockers name the quarantined rows; the blockers read only the capacity count and the finding count | test_routing.py -k test_routing_keeps_good_row_and_blocks; test_routing.py -k test_quarantine_closure_blockers_ignores_eligible_rows |
| O8 | NEGATIVE | wait reader: equal to `load` on every record `load` accepts; the same exception as `load` on every whole-record defect; a record with findings is not saved and nothing is created | test_continuation.py -k test_wait_quarantine_reader_equals_load; test_continuation.py -k test_document_level_refusals; test_continuation.py -k test_quarantined_wait_round_trips; test_background_governance.py -k test_additive_wait_reader |
| O9 | ACCEPTANCE | capability open: a non-zero count makes the routing component UNVERIFIABLE and blocking, exit 1, notes over admitted rows | test_consumer_compatibility.py -k test_capability_open_quarantine_is_unverifiable |
| O10 | ACCEPTANCE | projection: one coordinator reading feeds every state surface; call counts show one load and one derive per `project()`; the routing panel shows the count first with a bad-tone summary; an activity-only row leaves the console exit unchanged | test_projection.py -k test_one_coordinator_reading_feeds_every_projection_state_surface; test_projection.py -k test_quarantine_blocker_is_visible_in_projection; test_activity.py -k test_an_activity_only_row_quarantine |
| O11 | ACCEPTANCE | live dashboard and Mission Control: state RECOVERY_REQUIRED, count-first reason, closed key set, at most 16 warnings with a counted remainder, reserved count line last (the degraded-registry label follows it in a degraded pass), observer ticks keep the state | test_live_dashboard.py -k quarantine |
| O12 | NEGATIVE | on the fixture set every legacy function, default payload, render and command-line mode of the changed tools answers as 2.6.0 does, except for the four changed classes | test_routing.py -k test_default_eligibility_payload; test_consumer_compatibility.py -k test_capability_open_answers_as_the_baseline; test_live_dashboard.py -k test_dashboard_and_mission_control_answer_as_the_baseline; test_activity.py -k test_activity_answers_as_the_baseline |
| O13 | MUTATION | mutation checks: a consumer that takes a second read, grades a quarantined row under supplied invalidations, or counts it in a figure must fail an oracle above | test_qualification.py -k test_each_quarantine_reader_reads_the_log_once; test_routing.py -k test_quarantine_eligibility_report_reads_the_log_once; test_projection.py -k test_the_routing_panel_takes_figures_and_count_from_one_reading; test_consumer_compatibility.py -k test_capability_open_takes_figures_and_count_from_one_reading; test_routing.py -k test_legacy_eligibility_report_looks_its_reader_up_when_it_grades; the gate record states the result of ten controls run on the integrated readers (eight killed at first, two killed after these tests were added) |
| O14 | MUTATION | required mutation checks: adding a key to a default payload, a line to a render or a field to a public dataclass must fail the baseline comparisons; no completed pass over these is recorded in the gate record, and it does not present the ten controls above as one | test_routing.py -k test_no_public_dataclass_changed_shape; the baseline comparisons above |
| O15 | ACCEPTANCE | release integrity: no tool removed a public name or changed a signature since the baseline; the added names are exactly the ten above | test_release_integrity.py -k test_no_tool_removed_a_public_name |

Deferred and not written in this release: the oracle that a checker and a validated append reject an invalid row
before any write (`test_observation_check_and_append_reject_invalid_before_write`), which is held by name for the
task that delivers them.

## Changed answers

The list is complete for the design as written, derived by enumerating every importer of the changed modules and
tracing every output field derived from a changed function. `provider_manifest.py` uses only unchanged
`backend_contract` names, so its answers do not change. Any implementation whose comparison shows a change outside
this list is a stop. There are 22 entries, numbered as in the `CHANGELOG.md` entry for 2.6.1.

Input classes. A **wait record** is a continuation record that `load` refuses and that loads once the quarantined
`waits` entries are removed (2.6.0: unreadable or UNKNOWN). The admitted record can still fail in `derive`; entries 1 to 4 and 10 to 13 describe the
case where it derives, and the paragraph after the table gives the other case. A **configuration log** is a contract-declared observation
log with no document-level defect and at least one row the configuration view refuses (2.6.0: UNKNOWN or
UNVERIFIABLE). A **family log** is such a log whose rows only the family view refuses. An **activity row** is a row, in
any `observations.jsonl` under a project root, that carries at least one of the six fields and matches P1 to P7
(2.6.0 accepted and rendered such a log normally in activity and the console). A record refused for a malformed wait
and also for a later whole-record defect, and a log with a document-level defect, keep the 2.6.0 exception and text.

| # | Input | Surface | 2.6.0 answer | 2.6.1 answer |
|---|---|---|---|---|
| 1 | wait record that derives | `projection.project(...).headline`; the rendered headline line; the state and sentence paragraphs and verdict class (text and `--html`) | `UNKNOWN — no continuation record. …`; unknown verdict | `RECOVERY_REQUIRED: RECOVERY REQUIRED — …`; bad verdict |
| 2 | wait record that derives | projection liveness panel | one `unknown` "the continuation record could not be derived: …"; empty summary | capability; state `RECOVERY_REQUIRED`; `why` beginning with the count and closure blocked; `COORDINATOR_WAKE_REQUIRED`; the admitted waits' lines and `job` cells; category lines; human-intervention and outstanding lines; `NEXT AUTHORISED ACTION` when an unblocked actionable exists; the count `unknown` entry first; up to 8 muted `quarantined` lines and `<k> more`; summary `RECOVERY_REQUIRED` |
| 3 | wait record that derives | state-vocabulary panel | `unknown` "no derived state" | `THIS ONE` on `RECOVERY_REQUIRED`; `ORPHANED`, `SUPERSEDED` from the admitted report |
| 4 | wait record that derives | audit subject vs candidate; durable worker output; background jobs; budgets and standing evidence; freshness of the reading | "no record" unknowns | readings of the admitted record, including `record written N min ago` when it has `updated_at` |
| 5 | wait record, configuration log, family log | `Projection.unknowns`, the header "N thing(s) could not be read", `attention`, `situation`/`telemetry`/`identity` cells, `next_action` | the 2.6.0 lists and counts | new lists and counts; `next_action` `""` becomes the first unblocked actionable when one exists |
| 6 | configuration log, family log | projection routing panel | `unknown` "the observation log could not be derived from: …"; summary `UNKNOWN` | admitted figures and lines; count entry first; muted `quarantined` lines; summary `<m> quarantined; <g> configuration(s), <p> prior(s)` with `Tone.BAD`; routing telemetry cells |
| 7 | all | `projection.py` exit status | 1 exactly when the view has unknowns (`projection.py:2143`) | the same rule; 1 for every wait record, configuration log and family log (as in 2.6.0); an activity row does not reach projection's unknowns |
| 8 | wait record, configuration log, family log, activity row | console (`console.survey`, `render_console`, the command line; not edited): state, sentence, tone, next action, job columns, attention counts, state distribution, worker tally, per-project page, the history page's `{len(events)} dated` chip and kind filter (`console.py:1403,1418,1469`), the recent list (`:3330-3336`) | the 2.6.0 values | follows answers 1 to 6, 14 and 15. Exit 1 exactly when a site has no view or has unknowns (`console.py:4006`): 1 for the first three classes (as in 2.6.0); for an activity row alone, 0 or 1 as the site's other unknowns decide, unchanged from 2.6.0 |
| 9 | configuration log, family log | `capability_open.open_capability(...)` routing result; `ReadinessReport.as_dict()` and `render()` (`capability_open.py`, `--json`) | finding "the declared observation log could not be derived from: <exception>"; no notes | first finding `<n> observation row(s) quarantined from <log>; closure blocked`, then up to 8 findings and `<k> more`; notes over admitted rows; `UNVERIFIABLE`, blocking, not ready, exit 1 (unchanged) |
| 10 | wait record that derives | live dashboard project row (`build_snapshot`, the observer's snapshot and event stream, `live_dashboard.py --once`) | `state UNKNOWN`; `state_reason` the load error; `capability`, `next_action`, `source_updated_at`, `age_seconds` null; `freshness UNKNOWN`; `work` all null; `workers` unavailable; `blockers`, `events`, `verification` `[]`; one load-error warning | `state RECOVERY_REQUIRED`; `state_reason` beginning with the count; `capability`, `next_action`, `source_updated_at`, `freshness`/`age_seconds`, `workers`, `blockers`, `events`, `verification` from the admitted record; `progress`, `eta`, `elapsed_seconds`, `tasks` as the admitted record's overview evidence supports (null without one, `live_dashboard.py:745-770`); `work = {"active": null, "queued": int, "blocked": int, "completed": int}`; `warnings` = capacity and native lines, wait finding lines, record warnings (including the not-established warning), and the reserved count line last (in a degraded pass the degraded-registry label follows it); `resources` unchanged |
| 11 | wait record that derives | snapshot `revision` | digest of the 2.6.0 content | changes with answer 10 |
| 12 | all | `live_dashboard.py --once` exit | 0 after a snapshot | 0 (unchanged) |
| 13 | wait record that derives | Mission Control (`MissionControlObserver`, `mission_control_server.py --once`, the server; not edited) | answer 10's 2.6.0 row; `mission` and `coordination` `UNAVAILABLE` "the continuation record could not be read…"; its `revision` | answer 10's row; `mission` and `coordination` from the admitted record's `evidence`; a new `revision`; `--once` exit 0 (unchanged) |
| 14 | wait record | `activity.pack_events` (console timeline) | one `unreadable` "continuation record" event | `reading written` (if `updated_at`), `wait declared` / `deadline passed` / `output written` / `output completed` of admitted waits, one `unreadable` "continuation wait" event per quarantined entry (source `<root>/CONTINUATION.json wait entry N`) |
| 15a | activity row | `activity.pack_events` | the qualifying row's dated `observation recorded` event | no event dated by that row; one undated `unreadable` event for the log, `detail` beginning `<m> row(s) quarantined; closure blocked` |
| 15b | activity row without a timestamp | `activity.pack_events` | one line-specific `unreadable` event "the row states no time" (`activity.py:507-512`) | no line-specific event; the per-log count event only (one event per log, never two for one row) |
| 15c | activity row beyond `limit` | `activity.pack_events` | no event for that row (`activity.py:497`) | the per-log count event is emitted although `limit` was reached, so `pack_events` may return more than `limit` events (at most one more per log with a count) |
| 15d | activity row, `limit` reached in or after that log | `activity.pack_events` | a qualifying row's event used one `limit` slot | the row uses no slot within its log, so a later row of that log that 2.6.0 skipped can now get its event; the count event uses one slot for later logs. Which rows past the old cut-off get events can differ |
| 16 | none | `qualification` and `backend_contract` legacy functions and command lines; `continuation.load`, `derive`, `save`, `reconcile`, `LivenessReport.render` and its command line; `routing.eligibility_report`, `as_dict`, `render`, every routing command-line mode | — | no change, pinned on the fixture set |
| 17 | none | public surface | — | ten added names (listed above); no removal, signature or public-dataclass change |
| 18 | inputs whose derivation depends on time or on an artifact changing during one `project()` call | projection headline, vocabulary and liveness panel | three independent derivations could disagree across a clock tick or an artifact change, and the headline could say "UNKNOWN — the record could not be derived" while the liveness panel derived | one derivation, so the surfaces agree by construction; not observable on time-free fixtures |
| 19 | code that replaced `qualification.qualifications_from_observations` at run time | projection routing panel | the panel called that public function, so a replacement steered it | the panel takes its grades from one quarantine-aware reading and no longer calls it; on every log 2.6.0 accepted the panel's answer is the same; the shipped test that replaced that function now replaces the private reading the panel consumes, assertions unchanged. A second read by the panel would let a row outside the counted reading be graded, which D36 forbids |

**When the admitted record does not derive.** The reading then holds the findings and the failure but no report
(`tools/projection.py:398-420`, `_coordinator_reading`). The projection headline and the state-vocabulary panel keep
their 2.6.0 text, because they take no record (`_headline` with `record is None`); the liveness panel lists the count
entry first and then `the continuation record could not be derived: <failure>`, with no derived line
(`:439-452`); the exits stay 1. In the live dashboard `_observe_project` keeps the findings and records the derive
error (`tools/live_dashboard.py:1954-1963`): the row has `state` `UNKNOWN` with the derive error as `state_reason` and
an added warning and no next action; `work` is `{"active": null, "queued": null, "blocked": <from the record>,
"completed": null}` because the counts that need a report are unavailable, while `workers`, `blockers`, `events` and
`verification` are still read from the admitted record (`:1738-1768`, `:1897`); the reserved count line and the wait
finding lines still apply; `capability`, `source_updated_at` and `freshness` come from the admitted record
(`:1700-1730`); Mission Control follows that row. The activity view does not derive, so entry 14 is the same in both
cases. This qualifies entries 1 to 4 and 10 to 13 with the branch they were missing; it adds no entry, and the list
stays at 22.

A row that carries none of the six fields keeps its 2.6.0 activity event, the console's event count and its place in
the recent list.

**Exit codes.** Projection exits 1 exactly when its view has unknowns, and the console exits 1 exactly when a site has
no view or has unknowns, so the exit is 1 for wait records, configuration logs and family logs, and 0 or 1 for an
activity row depending on the site's other unknowns: an activity-only change does not populate unknowns. The dashboard
and Mission Control `--once` exit 0 after a snapshot. An oracle asserts that an otherwise clean site with only an
activity row exits 0 in the console before and after, and first asserts that its fixture has no unknown under 2.6.0.

**The grade question.** The activity class changes activity and console answers on inputs 2.6.0 accepted and rendered
normally (answers 15a to 15d, and answer 8 through them), including which valid rows get events once a `limit` slot
shifts. The patch grade (`DECISIONS.md` D11, enforcement of a guarantee already promised) must accept that class as
enforcement of D36, or the grade is MINOR. That ruling belongs to the founder and is not decided by this record. No
other change on an input 2.6.0 answered normally was found, apart from answer 18, which removes a 2.6.0 inconsistency
on time-dependent inputs.

## The scope of D36

Founder ruling of 2026-11-11 on the scope of D36 (the founder's ruling under the human-decision matrix, row 7), recorded under D36 in `DECISIONS.md`: D36's
quarantine governs qualification observations, that is, rows that carry at least one of the six qualification fields
`configuration`, `identity`, `task_class`, `pool_id`, `qualification_basis`, `outcome`. A row in an
`observations.jsonl` that carries none of those six fields, typically a timestamp and a subject, is an activity
record: activity shows it as an ordinary event (dated when it states a time), and the console counts it and lists it
among recent events, as in 2.6.0. The qualification readers still refuse it for qualification purposes and it
contributes to no qualification figure. A row that carries any one of the six fields is a qualification observation
and falls under D36 wherever it is read, activity included.

## Known limitation kept from 2.6.0

Running `tools/qualification.py` from the command line on an observation log whose task class is an integer ends in a
traceback. This design pins the legacy command-line answers, so the crash is kept and compared as it is; it is
disclosed rather than repaired and is left for a later release.

## What this record does not prove

That an implementation meeting every rule exists is argued, not proved: each rule is local and stated with its legacy
line. The completeness of the changed-answer list for the shipped code is checked by the comparison harness on a
finite fixture set, and a finite set cannot prove "every input". The fixtures are a sample of each input class, and
the equalities hold on them. A read-only oracle reports that no write was observed on the cases it runs; it does not
prove a tool read-only, and its extension to the readers this release adds is not part of this record. Whether any
project pins 2.6.0 is a census at one time, not a property of the tree.
