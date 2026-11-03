# RP 2.6.0 — gate record

Opened 2026-09-19 on branch `evolution/rp2.6` from the frozen 2.5.0 release commit
`aa55575b614df3ed4454df87f33c8796dc602258`. **State `IN_PROGRESS`**: a candidate no project may pin. Every
figure this record will state is measured by a command a reader can paste, or it is not stated.

## Subject

The release the founder authorised on 2026-09-19 from the read-only audit's decision packet: a declared
N-provider registry with one live new provider and one dormant fixture, billing safety as a route proof,
one normalised capacity observation with first-class freshness, quarantining readers, an adapter
function-probe basis, bounded gate waits with a truthful PAUSED state, the sterile scratch repair, a
read-only-mode oracle over every touched tool, and a rendering-only overview. Design:
`docs/RP2.6.0-DESIGN-P1-provider-registry-and-billing-safety.md` (frozen at the base revision; P0 is the
superseded history). Decisions: `DECISIONS.md` D29–D37.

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
carry `2.6.0` / `IN_PROGRESS`; the manifest digest is recomputed over this tree at every commit.

## Figures, bound rather than typed

    held prose, in-release (skills/core/*.md + policy/*.md) 1921 (1896 at the version cut; +6 routing-table checkpoint lines; current identity-convention prose measured rather than estimated; +1 line, the skills index row for design-falsification.md added by the public edition on 2026-10-16)

measured by `tools/tests/test_release_integrity.py` against the tree, and against the `policy/BUDGETS.md`
target of 2,000 in-release lines; the two installed adapters outside this envelope are counted by the
same rule and disclosed in `PACK_MANIFEST.json` `known_limitations`.

The suite count is not restated here. It lives in `PACK_MANIFEST.json` `tests.passed`, and a test
recomputes it from what the suite collects.

Delta against the frozen baseline: **not stated here.** Any number written in this file is wrong from the
moment the file is edited. Measure it:

    git diff --shortstat aa55575b614df3ed4454df87f33c8796dc602258..HEAD

## The publication adjudication this release still ships

`docs/RP2.4-PUBLICATION-ADJUDICATION.md` remains the adjudication the manifest names, unchanged, and this
record carries its one known exception rather than the conclusion alone: a historical blob at the tiered
tier names a real machine account. Nothing in this release rewrites that history (rows 2 and 4).

## Mechanical gates (run at every canonical commit; results recorded raw at the freeze)

Every gate below except the full suite reads git through the local backend, so it needs `RP_TEMP_ROOT`
and `RP_TEMP_LEDGER` declared (see the CHANGELOG notice); without them it refuses. The suite declares
its own scope for every test.

| Gate | Command |
|---|---|
| release identity | `python3 tools/pack_pin.py . --version 2.6.0 --sha <HEAD> --digest <manifest digest> --state IN_PROGRESS` |
| release delta | `python3 tools/release_delta.py . --baseline aa55575b614df3ed4454df87f33c8796dc602258` |
| design provenance | `python3 tools/design_record.py docs/RP2.6.0-DESIGN-P1-provider-registry-and-billing-safety.md --repository .` |
| surface derivation | `python3 tools/surface_diff.py . aa55575b614df3ed4454df87f33c8796dc602258 HEAD` |
| commit range | `python3 tools/commit_gate.py --range HEAD --baseline aa55575b614df3ed4454df87f33c8796dc602258 --repo .` |
| outgoing scan | `python3 tools/outgoing_scan.py --staged` before every commit |
| full suite | `python3 -m pytest tools/tests/ -q` at closure, on the exact head |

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

## Open items

- Obtain or cite an independent reading of the post-audit routing and capacity changes at the final
  candidate revision.
- The doubled-remaining capacity line is fixed by this line's projection change and its tests; confirm it
  at final qualification.
- Record an explicit disposition for the remaining review-loop labels and design-round references in
  shipped code and tests (routing, capacity, machine admission, artifact contract), either cleanup or
  waiver.
- Extend the read-only oracle to the tools it does not yet run (artifact_lifecycle, machine_admission,
  evidence_put, live_dashboard, mission_control_server), or narrow its stated scope.
- Decide how a consumer obtains an owned temporary scope: a default per-user scope, or declare-or-refuse.
- Adjudicate outgoing-scan findings, including synthetic credential-shaped test values, in the authorised
  closure process.
- Complete the mandatory cross-vendor certification when an eligible vendor-distinct configuration is
  available; it is not established by this record.

Publication, tagging, a remote, consumer migration, qualification and freeze are not authorised. No
certification, qualification or freeze is claimed here.
