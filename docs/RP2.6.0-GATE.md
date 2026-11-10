# RP 2.6.0 — gate record

Opened 2026-09-19 on branch `evolution/rp2.6` from the frozen 2.5.0 release commit
`aa55575b614df3ed4454df87f33c8796dc602258`. **State `QUALIFIED_AND_FROZEN`**:
frozen on `2026-11-10` under the founder's row-2 authorization on
`2026-11-10`; a project may pin the freeze commit at the revision and digest it
verifies. The **MINOR** grade rests on the founder's explicit D11/D28 exception
(`DECISIONS.md` D38, `2026-11-10`).
The results below identify the pre-freeze candidate and must be reconfirmed
on the actual freeze commit after the dates and digest are set.

## Subject

The release the founder authorised on 2026-09-19 from the read-only audit's decision packet: a declared
N-provider registry with one live new provider and one dormant fixture, billing safety as a route proof,
one normalised capacity observation with first-class freshness, quarantining readers, an adapter
function-probe basis, bounded gate waits with a truthful PAUSED state, the sterile scratch repair, a
read-only-mode oracle over every touched tool (narrowed at qualification to its
enumerated tools), and a rendering-only overview. Design:
`docs/RP2.6.0-DESIGN-P1-provider-registry-and-billing-safety.md` (frozen at the base revision; P0 is the
superseded history). Decisions: `DECISIONS.md` D29–D38.

## Session-scoped counters (D35, `policy/BUDGETS.md` "Session-scoped authorisation")

| Counter | This session |
|---|---|
| Repair attempts per reproduced root cause | 12 |
| Repair rounds per capability | 8 |
| Closure / requalification cycles per capability | 4 — raisable to 8 only by a further recorded founder decision |

Environmental and transient retries are classified first and never charged; three consecutive failures on
one root-cause hypothesis end that hypothesis. Consumption was not recorded as it happened; see below.

## What has been measured

At the opening: both design records read `DESIGN FROZEN` by `tools/design_record.py`; the identity files
carried `2.6.0` / `IN_PROGRESS` during development; the freeze transition sets
`QUALIFIED_AND_FROZEN`. The manifest digest is recomputed over this tree at every commit.

## Figures, bound rather than typed

    held prose, in-release (skills/core/*.md + policy/*.md) 1921 (1896 at the version cut; +6 routing-table checkpoint lines; current identity-convention prose measured rather than estimated; +1 line, the skills index row for design-falsification.md added by the public edition on 2026-10-16)

measured by `tools/tests/test_release_integrity.py` against the tree, and against the `policy/BUDGETS.md`
target of 2,000 in-release lines; the two installed adapters outside this envelope are counted by the
same rule and disclosed in `PACK_MANIFEST.json` `known_limitations`.

The suite's collected population lives in `PACK_MANIFEST.json` `tests.passed`,
and a test recomputes it from what the suite collects; the qualification results
below separate passes and skips.

Delta against the frozen baseline: **not stated here.** Any number written in this file is wrong from the
moment the file is edited. Measure it:

    git diff --shortstat aa55575b614df3ed4454df87f33c8796dc602258..HEAD

## The publication adjudication this release still ships

`docs/RP2.4-PUBLICATION-ADJUDICATION.md` remains the adjudication the manifest names, unchanged, and this
record carries its one known exception rather than the conclusion alone: a historical blob at the tiered
tier names a real machine account. Nothing in this release rewrites that history (rows 2 and 4).

## Mechanical gates (pre-freeze results and freeze recheck)

Every gate below except the full suite reads git through the local backend and works without a
temporary scope declaration when the state base is the user's own private directory under trusted
parents (owned by the user or root), using the
per-user default (see the CHANGELOG notice). The suite declares a per-test scope.

| Gate | Command | Result at `d1c24f3` |
|---|---|---|
| release identity | `python3 tools/pack_pin.py . --version 2.6.0 --sha d1c24f354b12d730dea4b3c4281dd0ccf19621d5 --digest 22f8606da75be2e54d38c9d0722688ab7023b65275e2c1d95aedaed5efc3cd30 --state IN_PROGRESS` | Verified on the named pre-freeze tree; the actual freeze revision and digest require a new verification after substitution. |
| release delta | `python3 tools/release_delta.py . --baseline aa55575b614df3ed4454df87f33c8796dc602258` | `DELTA COMPLETE` on the pre-freeze tree. |
| design provenance | `python3 tools/design_record.py docs/RP2.6.0-DESIGN-P1-provider-registry-and-billing-safety.md --repository .` | `DESIGN FROZEN` on the pre-freeze tree. |
| surface derivation | `python3 tools/surface_diff.py . aa55575b614df3ed4454df87f33c8796dc602258 HEAD` | 494 added public names, 32 added star exports, 6 public methods and 5 optional parameters; no reported removals or signature changes. The instrument does not compare class fields, base/nested classes or import-time behavior; see the grade statement in the changelog. |
| commit range | `python3 tools/commit_gate.py --range HEAD --baseline aa55575b614df3ed4454df87f33c8796dc602258 --repo .` | `VALID` for the candidate's commit messages. The separate per-commit integrity battery passed 30/30 over `c120f03..d1c24f3`, 81 passed and 2 skipped per commit. |
| outgoing scan | `python3 tools/outgoing_scan.py --staged` before every commit; re-run on the freeze commit | The pre-freeze range scan reported “38 distinct blobs of this path are reachable” and “0 file(s) content-exempt.” The local-path finding consists only of the adjudicated `~/.claude/` targets in `PACK_MANIFEST.json:31-34`; two additional findings in `pages.js` and `test_mission_control_ui.py` were false positives. This edited transition needs coordinator re-execution before a clean result can be claimed. |
| full suite | `python3 -m pytest tools/tests/ -q` on the exact pre-freeze head | 5,871 collected and run, 5,869 passed, 2 skipped, 0 failures, 0 errors and 0 duplicates. The freeze commit's suite remains to be re-executed. |

## This line's own commit contract

COMMIT-RANGE GATE: REPORTS NO VIOLATION OVER THIS LINE — measured by
`python3 tools/commit_gate.py --range HEAD --baseline aa55575b614df3ed4454df87f33c8796dc602258 --repo .`
and bound by a test that recomputes it. The hook in `templates/commit-msg.hook` is installed in the clone
this line is developed in, so a non-conforming message is refused by Git before it becomes a commit. The
twelve adjudicated historical violations of the 2.5.0 line stay recorded in that release's own gate record,
as history.

## Budget consumption

The consumed repair budget is not recorded here; the repository does not establish a verifiable total.

## Landed capability evidence

Each line names the suite that measures it; none is a result typed here.

- Provider declarations and project cost policy: `tools/tests/test_project_contract.py` and
  `tools/tests/test_capacity.py -k cost_policy`.
- Billing consistency and refusal classes: `tools/tests/test_capacity.py -k 'billing or refusal_class'`.
- Project-bound eligibility and vendor-level independence: `tools/tests/test_routing.py -k 'vendor or project'`.
- Provider runtime state and routing without any local provider: `tools/tests/test_provider_state.py` and
  `tools/tests/test_routing.py -k runtime`.
- Capacity observations, freshness and record writing: `tools/tests/test_resource_observation.py`,
  `tools/tests/test_capacity_record.py` and `tools/tests/test_projection.py`.
- Qualification and backend observation readers: `tools/tests/test_qualification.py` and
  `tools/tests/test_backend_contract.py`.
- Workspace closure: `tools/tests/test_workspace_report.py`.
- Machine admission: `tools/tests/test_machine_admission.py`.
- Owned temporary scopes and sterile copies without inherited flags: `tools/tests/test_temp_scope.py`,
  `tools/tests/test_sterile_flags.py` and `tools/tests/test_gitread.py`.
- Artifact lifecycle reporting and the path-free contracts: `tools/tests/test_artifact_lifecycle.py`,
  `tools/tests/test_storage_contract.py` and `tools/tests/test_artifact_contract.py`.
- Read-only CLI oracle: `tools/tests/test_readonly_modes.py`.
- Release disclosure completeness: `tools/release_delta.py . --baseline aa55575b614df3ed4454df87f33c8796dc602258`.

## Open items — dispositions at qualification

| Former open item | Disposition |
|---|---|
| Independent routing and capacity reading | A full independent static, read-only review of an export of the billing, routing, capacity, registry and admission code returned NOT_READY with six findings; a re-check of the four repaired findings (routing, capacity and admission code) reported READY on `3a6d73e`, and those code surfaces were unchanged through `d1c24f3`. Findings were proved from code, not executed. The no-policy billing path can still reach capacity arithmetic, and a stale, unknown (future-dated included) or unavailable observation can still return `DISPATCH_SERIALLY` with `may_dispatch=True`. The eligibility report separately marks stale/unavailable pools ineligible. |
| Doubled-remaining capacity line | Four projection regressions passed in the exact-tip full suite. |
| Review-loop labels and design references | Current release text uses plain public descriptions; historical records are retained as history. |
| Read-only oracle breadth | The 42 covered cases passed for the 14 tools enumerated in `tools/tests/test_readonly_modes.py:70-85`. Other changed tools and artifact-registry read verbs are outside that oracle. |
| Outgoing-scan findings | The pre-freeze candidate's added lines were separately reviewed; the raw scan still reports a reachable historical path finding. The freeze commit needs its own outgoing scan. |
| Browser interface | The founder accepted the `tools/mission_control/` interface with notes after 10/10 Chromium/WebKit layout checks and 240 screenshots. The static cross-vendor review did not assess this interface. Safari, devices and interactions were not checked. |

## Qualification and freeze

The founder's row-2 authorization on `2026-11-10` names the exact pre-freeze candidate:
version 2.6.0, revision `d1c24f354b12d730dea4b3c4281dd0ccf19621d5`,
tree `f836ca7293237d9f73b815d7dd09bba72d3cc8da`, manifest digest
`22f8606da75be2e54d38c9d0722688ab7023b65275e2c1d95aedaed5efc3cd30`,
state `IN_PROGRESS`, and 5,871 collected and run. These are the pre-freeze
identity, not the freeze commit's SHA or recomputed digest. The transition date
is `2026-11-10`. The freeze commit's revision and digest must be verified
after the placeholder dates are replaced and the manifest digest is rewritten.

| Evidence | Raw result and boundary |
|---|---|
| Per-commit integrity | The battery over `c120f03..d1c24f3` passed 30/30; each pin verified; 81 passed and 2 skipped per commit. |
| Exact-tip full suite | 5,871 collected and run, 5,869 passed, 2 skipped, 0 duplicates, failures or errors; includes 62 consumer-compatibility and 42 read-only-mode cases. This is the pre-freeze candidate's qualification evidence, not a result on the freeze commit. |
| Browser layout | 10/10 Chromium/WebKit × five widths, 240 screenshots, 0 errors, blocked requests or overflow; Safari, real devices and interaction were not established. |
| Cross-vendor review | After a full static review returned NOT_READY with six findings, a static, read-only re-check of the four repaired findings reported READY at `3a6d73e`, carried to `d1c24f3` only because the examined code surfaces did not change. The no-policy billing and stale/unknown/unavailable serial-dispatch exceptions remain. |
| Browser interface | Founder acceptance with notes at `d1c24f3` was limited to `tools/mission_control/`, supported by the browser layout and accessibility oracles. The static cross-vendor review did not cover it. |

Accepted limitations are the no-policy billing and stale/unknown/unavailable serial-dispatch
exceptions, the narrowed read-only oracle, untested Safari/device/interaction
scope, and the 320 px navigation strip and clipped closed-select text. The 62
compatibility tests passed as part of the pre-freeze candidate's qualification
evidence; they must be reconfirmed on the freeze commit before migration. The
2.5.0 release stays unchanged. No push, tag, remote, publication, deployment
or consumer migration follows from this freeze; publication requires a separate
founder authorization.
