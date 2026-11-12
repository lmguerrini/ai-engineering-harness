# RP 2.6.1 — gate record

Opened from the frozen 2.6.0 release commit
`76a1356f3f7269fd6539d01c45993f6b4f6a65fc`. **State `IN_PROGRESS`: not
qualified and not frozen.** No project may pin this line. The grade **PATCH** is
**provisional**: the founder's ruling of 2026-11-11 made it final only after the
changed-answer list in the 2.6.1 entry of `CHANGELOG.md` and the compatibility
evidence are independently verified, and neither has been completed. This record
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
  meant to be unchanged; that is a claim in the commit message and is not
  re-measured by this record.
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

## What is not done

| Item | State |
|---|---|
| Full-suite qualification run on this tree | not run |
| Per-commit integrity battery | not run |
| Instrument limits that remain: the call counter does not see a bare local reference to a cached function that is neither a module name nor a partial, and a function's code identity differs while it is instrumented; the single-read probe counts an open of the log even when it is used only for metadata; the read-only result for Mission Control's git-config read is specific to the test's isolated temporary root | stated, not removed |
| Differential of every answer against the 2.6.0 tree on the complete fixture set | not recorded |
| Callable-surface comparison against 2.6.0 on the final tree | not run |
| Browser and HUD re-acceptance of the changed dashboard rows and warning forms | not done |
| Independent review of the final tree | not done |
| D36 checker and validated append for writers | deferred, not part of this line |
| Founder ruling on the grade, on accepting the unnamed-quarantine residual in the routing eligibility command line, and on the freeze | not taken |

## Figures, bound rather than typed

    held prose, in-release (skills/core/*.md + policy/*.md) 1921 (unchanged from the public 2.6.0 figure, which includes the skills index row for design-falsification.md added by the public edition on 2026-10-16; this line edits no held prose)

measured by `tools/tests/test_release_integrity.py` against the tree, and against
the `policy/BUDGETS.md` target of 2,000 in-release lines; the two installed
adapters outside this envelope are counted by the same rule and disclosed in
`PACK_MANIFEST.json` `known_limitations`.

The suite's collected population lives in `PACK_MANIFEST.json` `tests.passed`,
and a test recomputes it from what the suite collects. That field is a
**collection count on this tree, not a pass count**: a collection-only run
(`python3 -m pytest tools/tests/ --collect-only -q`) on the tree at `10c63f5`
collected 5,915 items. This figure is not final: it is re-measured on the line,
including after the instrument-hardening commit, and corrected here and in the
manifest if it differs. No run of those items is recorded in this document.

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
| release identity | `python3 tools/pack_pin.py . --version 2.6.1 --sha <revision> --digest <digest> --state IN_PROGRESS` | not yet run; the digest is recomputed over the final tree |
| release delta | `python3 tools/release_delta.py . --baseline 76a1356f3f7269fd6539d01c45993f6b4f6a65fc` | not yet run on the final tree |
| design provenance | `python3 tools/design_record.py docs/RP2.6.1-DESIGN-Q1-per-element-quarantine.md --repository .` | `DESIGN FROZEN` on the tree these edits were made in; not re-run on the final tree |
| surface derivation | `python3 tools/surface_diff.py . 76a1356f3f7269fd6539d01c45993f6b4f6a65fc HEAD` | not yet run on the final tree; the design expects additions only, which is a design claim |
| commit range | `python3 tools/commit_gate.py --range HEAD --baseline 76a1356f3f7269fd6539d01c45993f6b4f6a65fc --repo .` | `VALID` over the commits through `10c63f5` when measured on this clone; to be re-run over the range that ends at the release-edits commit, after that commit exists |
| outgoing scan | `python3 tools/outgoing_scan.py . --staged` before every commit (the repository is a required positional argument) | not yet recorded on the final tree. The printed command applies the empty term set unless a project vocabulary or terms are supplied; it checks credentials, local paths and identifiers, and does not apply `policy/private-terms.default.json`. To apply a vocabulary, pass `--project <PROJECT.yaml>` or `--term`. Which vocabulary this gate applies is the coordinator's choice and is not decided here |
| full suite | `python3 -m pytest tools/tests/ -q` | not run |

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
`python3 tools/commit_gate.py --range HEAD --baseline 76a1356f3f7269fd6539d01c45993f6b4f6a65fc --repo .`
over the line's range, which ends at the commit that contains this record, and
bound by a test that recomputes it. That range includes the release-edits commit,
which does not exist while this record is written, so the command is re-run after
that commit is made; the result above covers the earlier commits only. The
hook in `templates/commit-msg.hook` is installed in the clone this line is
developed in, so a non-conforming message is refused by Git before it becomes a
commit.

## Budget consumption

The consumed repair budget is not recorded here; the repository does not
establish a verifiable total.

## Open items

| Item | Disposition |
|---|---|
| Final grade | Provisional PATCH. One class of change (the activity view and the console on a log row that carries a qualification field and matches a quarantine condition) alters an answer on input 2.6.0 accepted and displayed normally. If the founder does not accept it as enforcement of D36, the grade is MINOR. |
| Qualification | Not started on this tree. The figures and gates above become results only when they are run and recorded here. |
| Known 2.6.0 defect kept | `tools/qualification.py` run from the command line on an integer task class ends in a traceback; this line keeps that answer on purpose and discloses it. |
| 2.6.0 | Unchanged. No push, tag, remote, publication, deployment or consumer migration follows from this record. |
