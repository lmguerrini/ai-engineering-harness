# RP 2.6.1 — gate record

Opened from the frozen 2.6.0 release commit
`76a1356f3f7269fd6539d01c45993f6b4f6a65fc`. **State `IN_PROGRESS`: not
qualified and not frozen.** No project may pin this line. The grade **PATCH** is
affirmed under the founder's G-V1 ruling: the 22 changed answers in
`CHANGELOG.md`, the bounded 177-reading differential, the independent review,
and the exact-tip suite support the D36-enforcement reading. The founder
accepted the activity/console answer change on qualification-bearing rows as
enforcement of D36; without that ruling D11/D28 would require MAJOR absent a
new explicit exception. The four moved legacy traceback frame line numbers
are not an answer under the founder's ruling; stdout, exit, exception type and
message are unchanged. This record
states only what is true on the tree it ships in; a figure is either measured
here and says how, or is marked as not yet measured.

## Subject

A repair line for one defect class in 2.6.0. Where a reader refused a whole
continuation record because of one malformed wait entry, or a whole observation
log because of one row it could not trust, a malformed wait made the projection,
the console and the live dashboard show UNKNOWN, and a malformed observation row
did the same in the projection, the console and the capability opening, for
records whose good parts were readable. `DECISIONS.md` D36 decided that an untrusted element is reported,
counted, excluded from every figure and blocking, and that the rest of the record
derives. This line applies that decision to observation rows and waits and
shows the blocking count in each consumer.

**2.6.1 does not deliver D36's checker and validated append.** D36 also offers
writers a checker and a validated append; that clause is deferred by the
founder's ruling of 2026-11-11, so 2.6.1 does not fully implement D36. The scope
of D36's quarantine, including that a row with none of the six qualification
fields is an activity record and not a qualification observation, is recorded
under D36 in `DECISIONS.md`. The design this line follows is
`docs/RP2.6.1-DESIGN-Q1-per-element-quarantine.md`, frozen against the 2.6.0 release
commit; its first version, `docs/RP2.6.1-DESIGN-Q0-first-quarantine-design.md`, is kept as
history with what falsified it.

## What is integrated

- The quarantine readers and their consumers, integrated at commit `8d4c82f`
  (`fix(quarantine): enforce per-element quarantine in the observation and wait
  readers`): ten added public names in `backend_contract`, `qualification`,
  `continuation` and `routing`, listed in the 2.6.1 entry of `CHANGELOG.md`, and
  the use of them by `projection`, `capability_open`, `live_dashboard` and
  `activity`. Legacy functions, default payloads and command-line answers are
  meant to be unchanged; the bounded differential below measures this claim.
- The hardening tests of commit `d57c754` (`test(quarantine): pin the single read
  of the log and the legacy reader lookup`): `test_each_quarantine_reader_reads_the_log_once`
  (the six quarantine readers and the combined reading),
  `test_quarantine_eligibility_report_reads_the_log_once`,
  `test_the_routing_panel_takes_figures_and_count_from_one_reading`,
  `test_capability_open_takes_figures_and_count_from_one_reading` and
  `test_legacy_eligibility_report_looks_its_reader_up_when_it_grades`. They count
  reads of the observation log per call after a warm-up call, so that a cache keyed
  by path fails too, and check that the legacy eligibility report looks its
  qualification reader up when it grades.
- The read-only oracle extension of commit `10c63f5` (`test(read-only): cover the
  changed tools' read modes and six deferred surfaces`), in
  `tools/tests/test_readonly_modes.py`: every command-line read mode of the seven
  changed tools that have a command line, each checked by a whole-root snapshot and
  an audit of file-system events, with an inventory test that fails when a mode, flag
  or subcommand is missing; six read surfaces left open in 2.6.0 (the artifact
  lifecycle report, machine admission read verbs, evidence-put non-write modes, the
  live dashboard and Mission Control `--once`, artifact registry read verbs), each
  with executed rewrite and creation controls; and, for Mission Control's git-config
  read only, an allowance for writes observed inside a test-private temporary root
  that the tool leaves empty and for appends to its declared ledger. The result
  is "no write observed" on those cases, never a proof that a tool is read-only.
  These commits' own passes are claims of their commit messages and are not re-run
  by this record.
- the instrument-hardening commit `59f4540` (`test(quarantine): harden the call counter, the traceback comparison and the read-only audit`): the call counter counts through a prebound partial of a cached function, keeps the signature while instrumented and undoes a failed setup; a traceback's line number is normalised only on frame lines of an error-stream traceback; in the read-only audit an open made through an opener is resolved from the descriptor the opener returns and the descriptor capability of `os.open` stays visible.
- The line's opening commit, which set the version to 2.6.1 and the state to
  `IN_PROGRESS` and measures non-regression from the 2.6.0 release commit.
- This record, the changelog entry with the changed-answer list, the D36 scope
  statement in `DECISIONS.md`, and the manifest and README fields that describe
  the release. A tree cannot name the commit that contains it, so this record
  does not name that commit; read it from the repository.

## Evidence and open work

| Item | State |
|---|---|
| Full-suite qualification run on `f073b63` | Fresh clone, 5,915 collected and run across eight chunks: 5,913 passed, 2 skipped, 0 failures, errors or duplicates. The coordinator's retained suite queue log, check summary and per-chunk JUnit; the freeze commit needs its own run. |
| Per-commit integrity battery | `python3 -m pytest tools/tests/test_release_integrity.py -q` on a checkout of each commit. Measured on the six pre-tip committed trees: `fdb707c` had 6 failed, 75 passed, 2 skipped; `8d4c82f`, `d57c754`, `10c63f5` and `59f4540` each had 7 failed, 74 passed, 2 skipped; `8827264` had 81 passed, 2 skipped, 0 failed. Five of those six commit trees fail release-text or figure checks (2.6.0 recorded every commit passing), because this line opened the version in its first commit and completed the release text in its last. The failing checks cover README, changelog and gate version names, README–manifest agreement, the baseline figure, changelog additions, and, from `8d4c82f`, the collected-count figure. The seventh tip `f073b63` passed 81 with 2 skipped and 0 failed. |
| Instrument limits that remain: the call counter does not see a bare local reference to a cached function that is neither a module name nor a partial, and a function's code identity differs while it is instrumented; the single-read probe counts an open of the log even when it is used only for metadata; the read-only result for Mission Control's git-config read is specific to the test's isolated temporary root | stated, not removed |
| Answer differential against the 2.6.0 tree | A bounded compatibility differential compared 31 records, 64 logs and 17 consumer sites between the 2.6.0 and 2.6.1 trees and found 177 differing readings, all on the consumer sites or in four legacy command-line error outputs; the legacy answers on the records and logs did not differ. It measured 611 API and 598 command-line readings per tree. There are four legacy command-line cases whose error traceback shows moved source line numbers (two frame lines each): `qualification.py` on an integer, null or boolean task class, and `backend_contract.py` on a null task class. In each, stdout, exit status, exception type and message are unchanged. This is not an exhaustive cross-product of every consumer fixture. The harness and its raw output are held with the release's coordination records outside this repository, as the mutation reports are; this row is a claim pending re-execution. Readings that depend on the wall clock (minutes since a wait was declared, local times, snapshot revisions) differ between runs; the set of differing readings does not. Its activity fixtures carry undated rows only, so answers 15a and 15d are pinned by the shipped tests and not by this differential. The consumer comparison on accepted input is one clean site and one site with a refused observation log, and every projection and console fixture exits 1 before and after, so an exit status that flips from 0 is not exercised. |
| Callable-surface comparison against 2.6.0 on the committed tip | `python3 tools/surface_diff.py . 76a1356f3f7269fd6539d01c45993f6b4f6a65fc f073b63b9c7897ca254ce0e937ebe8cf1b7c8622` exited 1 under the growth rule. The comparison on the committed tip found exactly ten added public names and ten added star exports in the production modules (the other entries it lists are names in test modules), with no removal, relocation, signature or annotation change: `backend_contract` 2, `continuation` 3, `qualification` 3, `routing` 2. The tool does not compare class-level attributes, dataclass field types, base or nested classes, or import-time behaviour. |
| Dashboard/HUD re-acceptance | The changed rows and warning forms remain a bounded acceptance item for the coordinator to record before freeze; the suite checks their functional oracles, not visual acceptance. |
| Independent review of the final tree | Capability auditor: ACCEPT-WITH-FIXES, no blocker; the reported fixes landed in `f073b63`. Scope and original verdict remain in the coordination review record. |
| D36 checker and validated append for writers | deferred, not part of this line |
| Founder rulings on grade, traceback policy, D16, WP3 and outgoing scan | The as-recommended rulings are recorded: PATCH under D36; frame line numbers excluded from answers; `routing.py --eligibility` observation-quarantine omission accepted as a stated residual; WP3 adopted design confirmed; staged outgoing scan classified as informational with its generic adapter-path finding disclosed. Freeze GO remains a separate row-2 act. |

## Figures, bound rather than typed

    held prose, in-release (skills/core/*.md + policy/*.md) 1921 (unchanged from the public 2.6.0 figure, which includes the skills index row for design-falsification.md added by the public edition on 2026-10-16; this line edits no held prose)

measured by `tools/tests/test_release_integrity.py` against the tree, and against
the `policy/BUDGETS.md` target of 2,000 in-release lines; the two installed
adapters outside this envelope are counted by the same rule and disclosed in
`PACK_MANIFEST.json` `known_limitations`.

The suite's collected population lives in `PACK_MANIFEST.json` `tests.passed`,
and a test recomputes it from what the suite collects. That field is a
**collection count, not a pass count**. A fresh clone of `f073b63`
collected and ran all 5,915 items in eight chunks: 5,913 passed, 2 skipped,
0 failures, errors or duplicates. The collection check also passed at `8827264`
and on the tip. These are pre-freeze figures, not freeze-commit results.

Delta against the frozen baseline: **not stated here.** Any number written in this file is wrong from the
moment the file is edited. Measure it:

    git diff --shortstat 76a1356f3f7269fd6539d01c45993f6b4f6a65fc..HEAD

## The publication adjudication this release still ships

`docs/RP2.4-PUBLICATION-ADJUDICATION.md` remains the adjudication the manifest
names, unchanged, and this record carries its one known exception rather than the
conclusion alone: a historical blob at the tiered tier names a real machine
account. Nothing in this release rewrites that history (rows 2 and 4). The
outgoing-scan class the 2.6.0 line adjudicated (the local-path findings that are
only the `~/.claude/` targets named in `PACK_MANIFEST.json`) is kept as
adjudicated; this line adds none.

## Mechanical gates

Each command reads git through the local backend. Nothing below is a result on
the final tree unless it says so.

| Gate | Command | Result |
|---|---|---|
| release identity | `python3 tools/pack_pin.py . --version 2.6.1 --sha f073b63b9c7897ca254ce0e937ebe8cf1b7c8622 --digest 2ac9a0bd4e179ecf6a0b516fd283c9b10d93a6b2aabd5041175bd87f5231885b --state IN_PROGRESS` | Coordinator recorded `pack pin verified` at the seven-commit tip. Recompute on the freeze commit. |
| release delta | `python3 tools/release_delta.py . --baseline 76a1356f3f7269fd6539d01c45993f6b4f6a65fc` | not yet run on the final tree |
| design provenance | `python3 tools/design_record.py docs/RP2.6.1-DESIGN-Q1-per-element-quarantine.md --repository .` | `DESIGN FROZEN` on the tree these edits were made in; not re-run on the final tree |
| surface derivation | `python3 tools/surface_diff.py . 76a1356f3f7269fd6539d01c45993f6b4f6a65fc f073b63b9c7897ca254ce0e937ebe8cf1b7c8622` | Exit 1 (growth rule): the comparison on the committed tip found exactly ten added public names and ten added star exports in the production modules (the other entries it lists are names in test modules), with no removal, relocation, signature or annotation change (`backend_contract` 2, `continuation` 3, `qualification` 3, `routing` 2). Class-level attributes, dataclass field types, base and nested classes, and import-time behaviour are not compared. |
| commit range | `python3 tools/commit_gate.py --default-terms . --range HEAD --baseline 76a1356f3f7269fd6539d01c45993f6b4f6a65fc --repo .` | Exit 0: `VALID every commit message in 76a1356f3f7269fd6539d01c45993f6b4f6a65fc..HEAD conforms` (seven commits, ending at `f073b63`). The same command without `--default-terms` also exits 0; that empty-term form is the one the guard recomputes. The freeze commit will extend the measured range. `python3 -B tools/pack_pin.py .` exited 0: `pack pin verified` on the seven-commit tip. |
| outgoing scan (informational in 2.6.1) | `python3 tools/outgoing_scan.py . --staged` (coordinator rerun before the freeze commit) | Strict staged scan reported one local-path finding in `PACK_MANIFEST.json`: the four generic `~/.claude/` adapter install paths also present in frozen 2.6.0. It applies no private vocabulary unless supplied. The founder classified this row as informational, not a release gate; findings still require review. Commit gate with `--default-terms`, release integrity and publication gate remain mandatory in their respective scopes. |
| full suite | `python3 -m pytest tools/tests/ -q` | Fresh-clone eight-chunk equivalent at `f073b63`: 5,915 collected and run; 5,913 passed, 2 skipped; 0 failures, errors or duplicates. Rerun on freeze commit. |

## Mutation controls on the integrated readers

Provenance: a mutation pass run on the integrated reader code of commit `8d4c82f`,
and a later run on the five hardening tests of `d57c754`; both reports are held
with the release's coordination records outside this repository (the report of the
mutation controls on the integrated readers, and the report of the five single-read
and lookup tests) and are claims pending re-execution on the final tree.
Ten controls were applied to the integrated readers and consumers, each restored
afterwards. Eight were killed by an existing oracle at first: a re-read of the log
when invalidations are supplied; a lowercase missing-value sentinel in the
cross-row condition; a zero active-worker count where waits are quarantined or
unobservable; a terminal state that skips recovery; observation findings ignored by
the closure blockers; a headline that derives a second time; an ordinal position in
the wait event source; and a non-blocking quarantine in capability opening. Two
survived at first: a second read of the log inside the combined reading
(`qualification._observation_reading`), and an early binding of the qualification
reader in the legacy eligibility report. After the five hardening tests were added,
both were killed (the second-read mutant fails three of the new tests; the
early-binding mutant fails one). This is a pass over these ten controls on the
integrated readers. It is **not** a completed mutation pass for the added-key,
added-render-line and added-dataclass-field checks of the baseline comparisons, and
it is not recorded as one.

## This line's own commit contract

COMMIT-RANGE GATE: REPORTS NO VIOLATION OVER THIS LINE — measured by
`python3 tools/commit_gate.py --default-terms . --range HEAD --baseline 76a1356f3f7269fd6539d01c45993f6b4f6a65fc --repo .`
over the line's range, from the 2.6.0 release commit to the commit that contains
this record, and bound by a test that recomputes it. On the seven-commit tip
`f073b63` it exited 0 with `VALID every commit message in 76a1356f3f7269fd6539d01c45993f6b4f6a65fc..HEAD conforms`.
The same command without `--default-terms` also exits 0; that empty-term form
is the one the guard recomputes. The freeze commit must extend and revalidate this measured range.
The hook in `templates/commit-msg.hook` is installed in the clone this line is
developed in, so a non-conforming message is refused by Git before it becomes a
commit.

## Budget consumption

The consumed repair budget is not recorded here; the repository does not
establish a verifiable total.

## Open items

| Item | Disposition |
|---|---|
| Final grade | PATCH under the founder's D36-enforcement reading. Activity/console answers 8 and 15a–d change on input 2.6.0 accepted and displayed normally. D11/D28 would grade that incompatible change MAJOR without the D36 reading or a new explicit exception; D38's 2.6.0 exception does not carry forward. |
| Qualification | Candidate evidence above is recorded for `f073b63`; the state remains `IN_PROGRESS` until separate founder freeze GO and the freeze-commit checks. |
| Known 2.6.0 defect kept | `tools/qualification.py` run from the command line on an integer, null or boolean task class ends in a traceback; so does `tools/backend_contract.py` on a null task class. This line keeps those answers on purpose and discloses them. |
| 2.6.0 | Unchanged. No push, tag, remote, publication, deployment or consumer migration follows from this record. |

## Accepted residuals and migration boundary

`routing.py --eligibility` still calls `eligibility_report`, so it does not name
observation quarantine; `eligibility_report_with_quarantine` and
`quarantine_closure_blockers` are separate APIs. This D16 residual was accepted,
not silently removed. WP3's adopted schema boundary is confirmed: no persisted
record field, default payload key or CLI flag was added; no 2.6.0-to-2.6.1 data
migration is required. The checker and validated append clause of D36 remains
deferred. A 2.6.0 rollback restores the preserved 2.6.0 pin and verifies that
release; 2.6.1's readers do not write a new schema that 2.6.0 cannot read.

The staged outgoing finding is informational under the founder's ruling. It
does not relax commit-message vocabulary, pack pin and integrity, release delta,
design provenance, or the separate publication namespace and remote checks.
