# DESIGN — RP2.6.1 Q0: the first frozen quarantine design (SUPERSEDED)

**Change class:** MATERIAL
**Base revision:** 9844c60a563b243a1ea84846242549a60fa3ada4
**Frozen:** yes

Falsified in part before and during implementation and superseded by `RP2.6.1-DESIGN-Q1-per-element-quarantine.md`;
this record states what the first version proposed, what falsified each part, and what replaced it. The text of the
first version is not reproduced; the facts below were checked against the revision notes of the design, the
implementation reviews and the record of the corrections made to the frozen test set.

## What this design proposed

The same problem as its successor: a continuation record or an observation log is refused whole when one wait or one
row cannot be trusted, so consumers show UNKNOWN for records whose good parts are readable. It proposed ten additive
readers, one closed list of row conditions implemented once, a rule that a malformed wait is set aside while the
rest of the record loads, a fixed shape for each finding, and a blocking count in the routing, capability-open,
projection, live-dashboard and activity consumers, with every legacy function and command line unchanged. The
checker and the validated append that D36 offers to writers were deferred in this version as well.

## The mechanism

Additive readers beside the legacy readers; every new reader defined as the legacy reader over the file with the
quarantined lines deleted; one partition function used by every consumer; one coordinator reading in the projection;
a count that blocks. Q1 keeps this mechanism and changes the points below.

## Designs considered

| # | Design | Verdict | Why |
|---|---|---|---|
| 1 | refuse the whole record on one untrusted element and only report better | REJECTED | leaves D36's guarantee unmet for rows and waits |
| 2 | quarantine in the legacy readers themselves | REJECTED | changes every legacy answer for every caller |
| 3 | additive readers over one partition with a blocking count (this record) | SELECTED | selected at freeze; parts of it were falsified as stated below and replaced in Q1 |

## What falsified it

**(a) The missing-value sentinel.** The cross-row condition (a text pool beside a non-text pool of the same family
and task class) groups rows by a task-class key and an effective pool that fall back to a stand-in when the field is
missing. This version wrote the stand-in in lowercase, `"unknown"`. The code's constant is uppercase,
`backend_contract.UNKNOWN = "UNKNOWN"` (`tools/backend_contract.py:62`), used for both the task-class key and the
effective pool (`:426-431`). A lowercase stand-in would have put a row with the literal task class `"unknown"` in the
bucket of rows with no task class and quarantined it, although both existing readers accept that row. This was found
in the vendor-distinct review of the design. Replaced in Q1 by the constant, with an explicit statement that the
lowercase string is a different value, and by sentinel fixtures that fix each spelling (a lowercase task class and
pool are valid; the uppercase ones are bucketed; neither is normalised).

**(b) A second read of the file.** The partition rule said the figures a consumer shows come from the admitted rows,
but this version did not say a reader must read the file once. The first implementation of the new readers, when
nothing was quarantined, handed the path to the legacy reader, which read the file a second time. A row appearing
between the two reads could then be graded with no finding beside it, and the same held for rows the configuration
view accepts but the partition quarantines. A review demonstrated the race. The first implementation of the routing
report made three reads (the pre-read, the partition and the legacy re-read). Replaced in Q1 by the single-read rule:
one read, one parse, one partition, and grading of the admitted rows of that text whether or not anything was
quarantined; and by oracles whose mutants (a second read for priors, and a re-read of the whole file when
invalidations are supplied) must fail. The first mutation pass on the implementation found the invalidations case
uncovered, and one oracle was added for it.

**(c) A projection test that cannot hold with a single read.** One existing projection test steers the routing panel
by replacing the public `qualification.qualifications_from_observations` at run time with a function that takes a
path and forwards it to the original. Three requirements could not hold together: the panel's grades come from that
public function called with the path; that function, called with the path, reads the file again; and the panel's
grades, figures and count come from one partitioned reading. Calling the legacy function only when the count is zero
would reopen the race in (b). No design satisfied all three, and the implementer stopped and reported it rather than
edit the test. The reviewer ruled the conflict real. Replaced in Q1 by moving the test's seam to the private reading
the panel consumes, with its assertions unchanged, and by a new entry in the changed-answer list (answer 19) for a
caller that replaced the public function at run time. The alternative, a second read by the panel, was rejected for
the reason above.

**(d) First-version test expectations that contradicted the design.** Four frozen test assertions could not be
satisfied by any implementation that followed the design, and the reviewer ruled all four defects in the tests and
prescribed the corrections: an obsolete self-check was deleted; a fixture was given a field a wait requires; one
fixture row in a comparison against 2.6.0 no longer carries an integer pool; and one expected text gained the word
`quarantined`. The
corrected set was applied by someone other than the implementer, and the implementer edited no test.

**Other corrections to the first version.** The wait-event source in activity named an ambiguous list index; Q1 uses
the entry's original one-based position, the same number as in the finding. The valid-row text said a falsy
`task_class` was valid, which wrongly included an empty list or object that P3 quarantines; Q1 says falsy scalar. The
comparison harness gained a fixed hash seed as environment control, the permitted normalisation of traceback line
numbers in an uncaught-exception traceback of a real command-line process, a rule that projection call counts are
independent of import binding, and the statement that the omitted-count suffix also appears when its count is zero.
The changed-answer list gained, after the first version, the activity entries for a row without a timestamp, a row
past the limit and a limit-slot shift, the entry for the single derivation of the projection surfaces, and answer 19.

## Failure modes of the selected design

| # | Failure mode | What keeps it from being silent |
|---|---|---|
| 1 | a row both legacy readers accept is quarantined | nothing in this version caught the lowercase sentinel; the design review did (falsifying mode one) |
| 2 | a row is graded by a second read with no finding beside it | the statement that figures come from admitted rows did not forbid a second read; the implementation review demonstrated it (falsifying mode two) |
| 3 | a frozen test and the design cannot both hold | nothing; the implementation stopped and reported it (falsifying modes three and four) |

## Authority boundaries

Unchanged from what Q1 states; this record decides nothing.

## Oracles, frozen before implementation

This version froze the oracle set that the first corrections above amended. Q1 carries the amended set under its own
identifiers, and the selectors there name the tests Q1 owns, so that a reader following this record reaches the
evidence.

| ID | Kind | The property it settles | Selector |
|---|---|---|---|
| Q0-1 | ACCEPTANCE | a malformed row or wait is quarantined and counted, the rest derives, and a non-zero count blocks | carried to Q1 as O1 and O8 |
| Q0-2 | NEGATIVE | rows both legacy readers accept are never quarantined | carried to Q1 as O4, with sentinel fixtures added |
| Q0-3 | MUTATION | a consumer that grades a quarantined row or reads twice fails an oracle | carried to Q1 as O13 |
