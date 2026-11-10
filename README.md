# Runtime Pack 2.6.0

A coordinator-governance layer for AI-delegated engineering: durable structured
context, Skills, and a small stateless toolbelt — no deterministic software
authority. Successor to a Kernel architecture whose stateful authority failed
every audit round while its stateless checkers survived every one
(`DECISIONS.md` D1).

## Release identity

| | |
|---|---|
| Version | **2.6.0** — `VERSION` is the single machine-readable authority |
| State | **QUALIFIED_AND_FROZEN** (`PACK_MANIFEST.json` `state`) — a project may pin this release at its verified freeze revision and digest at its next capability boundary. Its **MINOR** grade rests on the founder's explicit D11/D28 exception (`DECISIONS.md` D38, `2026-11-10`). It adds declared provider manifests, billing proof, capacity freshness, quarantining readers and a rendering-only overview. The founder took `policy/hitl-matrix.md` row 2 on `2026-11-10` against the named pre-freeze candidate. 2.5.0 remains frozen, byte-identical and pinnable at `aa55575b`; existing pins stay there |
| Gate record | `docs/RP2.6.0-GATE.md` |
| Identity | root path **+** version **+** full 40-character revision **+** manifest tree digest. All four, or the pin does not discriminate: the root says *which directory*, the rest say *what is in it* |

Verify a checkout — run it, do not read it:

```bash
python3 tools/pack_pin.py . --version 2.6.0 --sha '<FREEZE_SHA>' \
    --digest '<FREEZE_DIGEST>' --state QUALIFIED_AND_FROZEN
```

Replace the two bracketed values with the actual freeze commit's full revision
and recomputed digest recorded at qualification.

`--state` is the state this checkout actually declares. **A project may only
adopt `QUALIFIED_AND_FROZEN`**, and this release declares it, so the command
above verifies the checkout and establishes that it is adoptable. The pin
answers *is this the tree you named* and *may you pin it*. The freeze commit is
the qualified pre-freeze candidate plus this recorded transition; a consumer
pins the freeze commit's revision and recomputed digest, never the pre-freeze
candidate's.

Qualification of the named pre-freeze candidate recorded 30/30 in the
per-commit integrity battery over `c120f03..d1c24f3` (81 passed, 2 skipped
per commit); the exact-tip full suite collected and ran 5,871, with 0 failures,
0 errors and 2 skips; browser layout checks passed 10/10 with 240 screenshots.
These counts are the pre-freeze candidate's qualification evidence and need
reconfirmation on the freeze commit.
The independent cross-vendor review was static and read-only, on an export;
its findings were proved from code, not executed. A full review of the billing,
routing, capacity, registry and admission code returned NOT_READY with six
findings; a re-check of the four repaired findings (routing, capacity and
admission code) reported READY on unchanged surfaces. Two exceptions remain: no-policy legacy capacity calls may reach
arithmetic despite unproved billing facts, and stale, unknown or unavailable observations
may return `DISPATCH_SERIALLY` with `may_dispatch=True`; the eligibility report
refuses stale/unavailable rows. The founder accepted the `tools/mission_control/`
interface with notes. Browser checks did not establish Safari, real-device or
interaction behavior; the 320 px navigation strip and clipped closed-select
text remain limitations. The read-only oracle covers its enumerated tools.
Publication and consumer migration require separate decisions.

Use the `pack_pin.py` **inside the release being verified**: the digest framing
is release-local and named in the manifest's `digest_algorithm`, so a
cross-release mismatch fails as a version mismatch rather than as tampering.

A project records all four pin fields — **root, version, revision and digest** — in
`PROJECT.yaml` `pack:`
(`templates/PROJECT.yaml.template`). **A frozen release never mutates during a
project run** — verification failing mid-project means the checkout changed, and
that is a stop, not a pin to refresh. Several projects may pin the same release
concurrently, or different qualified releases, provided each version resolves to
its own immutable root. Operational state and Evolution Candidate inboxes stay
project-local; no project run evolves the pack it is pinned to.

**Version bumps** (`DECISIONS.md` D11):

- **PATCH** — backward-compatible fixes, metadata and documentation
  corrections, and enforcement of guarantees the pack already promised.
- **MINOR** — a new backward-compatible policy, tool or capability.
- **MAJOR** — an incompatible authority, contract or migration change.

## Layers

    Coordinator (frontier model, judgement)  — decomposition, routing, diagnosis,
                                                 synthesis, all Git writes
    Skills (procedure)                       — skills/core (public-safe, roles
                                                 only) + project skills
    Durable context (files)                  — project contract, progress,
                                                 decisions, findings, handoff
    Toolbelt (stateless checkers)            — tools/: report and refuse, never
                                                 hold or adjudicate state
    Workers (stateless, replaceable)         — brief in, patch + report out;
                                                 reports are claims until re-run

## Where each authority lives

- **This pack** (`~/.../runtime-pack-2/`): `skills/core/` — public-safe
  procedure, and **no vendor name appears there**. `policy/` — private
  operational policy, where vendor names are expected. `tools/` may name a
  vendor **only** in a module that adapts to one specific documented surface
  (`resource_observation.py` reads one client's status-line contract, and
  `backend_contract.py` quotes a real observation); the rules themselves stay
  vendor-neutral, and a backend is added by writing an observation source, not
  by editing them. `templates/` — pull-on-demand, project-instantiated. `tools/` —
  stateless checkers, import-closed. None of these hold project state.
- **Per-project private root**: `PROJECT.yaml`, `HANDOFF.md`, `ROADMAP.md`,
  `DECISIONS.md`, and each capability's `SCOPE.md`/`PROGRESS.md`/`FINDINGS.md`
  are the actual record — authoritative, never duplicated elsewhere.
- **The project repository**: ordinary engineering artifacts only. Nothing
  orchestration-flavored ever enters it.
- **Installed skills** (`~/.claude/skills/`): **adapters, not authority.** They
  sit outside this release, are covered by no digest, and can change under a
  running project. Where an adapter and the pinned pack disagree, the pinned
  pack wins; an external skill that must be normative is pinned and verified
  under its own dependency contract.

## Repository

Derived from the tracked tree, not maintained by hand
(`templates/repository-layout.template.md`).

    runtime-pack-2/
    ├── .github/                    the public edition: landing page, release notes, provenance
    ├── VERSION                     the single machine-readable version authority
    ├── PACK_MANIFEST.json          release identity: state, digest, test count, gate
    ├── CHANGELOG.md                per-version record, including errata
    ├── DECISIONS.md                pack-level decisions D1–D38, append-only
    ├── skills/core/                13 public-safe skills, roles only, no vendor names
    ├── policy/                     private operational policy
    │   ├── observations.jsonl      append-only routing evidence — the record
    │   ├── routing-table.md        derived view, regenerated from it, never patched
    │   ├── auditor-strategy.md     audit depth and capacity economics
    │   ├── execution-boundaries.md what a harness is, and what it is not
    │   ├── routing-policy.md       role → configuration
    │   ├── hitl-matrix.md          the 17-row blocking taxonomy
    │   ├── BUDGETS.md              frozen counters and bureaucracy budgets
    │   └── private-terms.default.json
    ├── templates/                  pull-on-demand, project-instantiated
    │   ├── PROJECT.yaml.template   the project contract, including the pack pin
    │   ├── RELEASE_INDEX.json.template  the release index, which lives outside every release
    │   ├── audit-brief.template.md
    │   ├── task-brief.template.md
    │   └── …                       scope, progress, findings, handoff, coverage
    ├── tools/                      stateless checkers, stdlib + siblings only
    │   ├── sterile.py              builds the repository a governed read runs against
    │   ├── submodule_no_child.py   compose a submodule answer above the boundary, with no child
    │   ├── gitread.py              read-only Git layer, carries no write verb
    │   ├── publication_gate.py     ref namespace + push form + remote postcondition
    │   ├── pack_pin.py             verifies this release against its own manifest
    │   ├── pack_migration.py       pin class, migration gate, rollback, release index
    │   ├── adapter_pin.py          verifies the executable adapters a project declares
    │   ├── provider_manifest.py    a declared provider manifest; billing safety as a route fingerprint
    │   ├── project_context.py      verifies a project's declared semantic authority
    │   ├── capability_open.py      one readiness path over all of the above, before work starts
    │   ├── backend_contract.py     backend identity and per-family qualification, now prior
    │   ├── qualification.py        per-configuration qualification, keyed on the evidence
    │   ├── model_discovery.py      what a surface offers now; no model vocabulary anywhere
    │   ├── routing.py              availability, vendor-distinct eligibility, the eligibility report and the design-audit route
    │   ├── selector_evidence.py    whether a targeted run is evidence that anything ran
    │   ├── release_delta.py       whether a version's entry accounts for what it changed
    │   ├── evolution_evidence.py  whether new evidence is a recurrence, a new class, or a question
    │   ├── resource_observation.py documented resource truth as routing evidence
    │   ├── evidence_index.py       certification bound to one exact candidate
    │   ├── close_attestation.py    which gates ran, generated from the contract's own declarations
    │   ├── outgoing_scan.py        leak scan over history, staged content and refs
    │   ├── publication_history.py  the complete reachable history, strictly, and who adjudicates it
    │   ├── commit_gate.py          one message, or a whole range
    │   ├── project_contract.py     one contract, read by every gate that enforces it
    │   ├── workspace_report.py     classifies every artifact; unknown is blocking
    │   ├── surface_diff.py         the public Python surface two revisions apart
    │   ├── pathmatch.py            one path-pattern semantics, oracled against git
    │   ├── scope_check.py          one containment rule, for every gate that asks
    │   ├── evidence_put.py         content-addressed, owner-only, write-then-verify
    │   ├── design_record.py        a design frozen before the implementation it governs
    │   ├── projection.py           one read-only view, rebuilt from disk and storing nothing
    │   ├── console.py              many projects, one page; it arranges projections and decides nothing
    │   ├── live_dashboard.py       the live dashboard's transport: loopback HTTP/SSE over derived snapshots
    │   ├── mission_control_git.py          optional local Git readings for configured repositories; no fetching
    │   ├── mission_control_projection.py   additive validated mission and coordination readings
    │   ├── mission_control_server.py      Mission Control's read-only loopback HTTP server and fixed asset routes
    │   ├── mission_control/               browser workspace: REAL by default, with explicitly selected synthetic DEMO
    │   ├── activity.py             two histories: when code changed, and what durable artifacts can date
    │   ├── confine.py              the sandbox profile a dispatched worker runs under
    │   ├── continuation.py         coordinator state derived from artifacts, so silence has a name
    │   ├── progress.py             a disjunction over signals, so a quiet worker is not a dead one
    │   ├── capacity.py             a refusal before a dispatch; never a queue that dispatches
    │   ├── capacity_record.py     the one writer of CAPACITY.json; a reading in, per-element quarantine out
    │   ├── machine_admission.py    admits local work by observed machine capacity; no queue, no daemon
    │   ├── artifact_lifecycle.py   report-only inventory of generated artifacts; deletes nothing
    │   ├── artifact_registry.py    append-only artifact-root registry with integrity status and scoped founder decisions
    │   ├── temp_scope.py           owned temporary scopes, a ledger, verified descriptor-relative removal
    │   ├── storage_contract.py     path-free storage budgets and projections; UNKNOWN stays UNKNOWN
    │   ├── artifact_contract.py    path-free lifecycle states, protections and retention
    │   ├── provider_state.py       adapter-published runtime state of a provider; reads, never probes
    │   ├── history_anchor.py       whether anything still keeps a cited commit reachable
    │   ├── task_output.py          bounded durable output, and the four answers before a retry
    │   ├── instrument.py           what a checker must say about itself to be believed
    │   ├── errors.py               the refusal hierarchy; every refusal names its cause
    │   └── tests/                  the suite; `python3 -m pytest tools/tests/ -q`
    └── docs/                       what happened: gate records, findings, probes
        ├── RP2.3-GATE.md           this release's gate
        ├── RP2.3-ARCHITECTURE.md   what the layering picture gains, and why it is not an authority
        ├── RP2.3-CAPABILITY-MAP.md the plan, and every reproduction behind it
        ├── RP2.3-RELEASE-PACKET.md what a returning release authority reads first
        ├── RP2.3-FAILURE-MODE-CLOSURE.md every verified failure mechanism, and its disposition
        ├── ROUTING-TABLE-HISTORY.md two grades that were wrong, moved out of policy
        ├── RESOURCE-OBSERVATION-SETUP.md the opt-in procedure, pulled on demand
        ├── RP2.2-GATE.md           the previous release's gate
        ├── RP2.2-ARCHITECTURE.md   the authority layers, and what is not one
        ├── RP2.2-RELEASE-PACKET.md what a returning release authority read first
        ├── …                       prior gate records, left as written
        └── acceptance/             drills and injection results

## Artifact registry trust and recovery

Initialize a registry explicitly with `artifact_registry.py init --registry DIR --actor A --hitl-ledger L`. Every authoritative read, write, and proposability check requires the founder decisions ledger. The registry reads that ledger but never creates or writes it. The ledger must be append-only: never rewrite, reformat, or remove a line. Each line is one canonical JSON object encoded with sorted keys, compact separators, ASCII escaping (`json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)`), followed by one newline. A noncanonical unconsumed decision line for this generation is a ledger refusal; reformatting a consumed decision is GAP because its line hash no longer matches the event. If the directory already has a GAP, a noncanonical decision of its generation adds a GAP reason even when its consuming event is damaged or absent. Noncanonical records of other generations that are not needed for the authority decision are ignored with a note. Malformed records, noncanonical anchors of this generation, and noncanonical generation records needed for authority are ledger refusals. Record a `generation` line to name the authoritative generation and its genesis hash. A recorded generation with a damaged genesis is GAP; a different generation ID is `GENERATION_NOT_AUTHORITATIVE`. A successor with a predecessor is refused until its generation record is present. With no generation record, a first generation works in bootstrap and reports `unanchored generation`; bootstrap does not pin which generation is authoritative. `init` requires an exclusive rename (Darwin `renameatx_np` with `RENAME_EXCL`); if the API is unavailable it refuses with `UNSUPPORTED_PLATFORM` before creating files. If the filesystem refuses the rename with ENOTSUP or EINVAL, it reports `UNSUPPORTED_PLATFORM` and names the retained temporary sibling. A target created concurrently is refused and its retained temporary sibling is named. The founder may remove a named temporary sibling after inspecting it.

Ledger record examples (each code line is a complete record):

```jsonl
{"approved_by":"founder","decision_id":"gen-1","generation_id":"00000000000000000000000000000000","genesis_sha256":"0000000000000000000000000000000000000000000000000000000000000000","kind":"generation","predecessor_generation_id":null,"recorded_at":"2026-11-03T00:00:00Z"}
{"approved_by":"founder","decision_id":"anchor-1","generation_id":"00000000000000000000000000000000","kind":"anchor","recorded_at":"2026-11-03T00:01:00Z","seq":0,"sha256":"0000000000000000000000000000000000000000000000000000000000000000"}
{"approved_by":"founder","campaign":"campaign-A","decision_id":"decision-1","generation_id":"00000000000000000000000000000000","kind":"decision","recorded_at":"2026-11-03T00:02:00Z","scope":{"artifact_id":"artifact-1","from":"ACTIVE","generation_id":"00000000000000000000000000000000","identity":{"dev":1,"ino":2},"kind":"transition","to":"ARCHIVE"}}
```

`init` prints `generation_id`, `genesis_sha256`, and `predecessor_generation_id` for the founder's `generation` record. Copy the printed predecessor ID exactly, including 32 zeros if an old directory's generation identity is unknown. An unknown identity means no canonical, validated genesis or other event survived in that directory, including regular segments with unsafe mode or multiple links; it is never inferred from the ledger. Such segments remain GAP and are read only to find identity, never to establish state. The damaged directory remains GAP, and its inspection notes `generation identity unknown` when no identity survives. The all-zero predecessor value is distinct from `null`, which is used only when there is no predecessor.

The event log is a canonical, append-only hash chain. It detects accidental damage and edits whose later hashes are not recomputed. A same-user editor who recomputes the chain can rewrite, truncate, or extend any history after the newest founder anchor. A same-user process can also plant a segment copied from a superseded generation into a damaged directory, causing that directory to report the planted generation ID. With a newer generation record, `view` exits 2 with `GENERATION_NOT_AUTHORITATIVE`, `inspect` reports GAP, and `init --predecessor` records the planted ID. Authority comes only from the founder's generation records. Decisions, anchors and generation records protect consumed transitions, checked history and generation authority **only if processes using the registry cannot write the ledger**. Use `head --hitl-ledger L` to obtain the sequence and hash for an anchor; record an anchor only when `writer_active` is false. Every anchor for the generation must match. A complete event line is folded even if its sync failed; its founder decision counts as consumed. A trailing fragment is reported but is not accepted.

Every verified integrity gap makes authoritative writes read-only. `show` and `view` report GAP and no entries; `inspect` is labelled forensic and can be run without the ledger to examine damaged records. For recovery, preserve the predecessor directory and its diagnostics. Run `inspect`, choose a new path, and run `init --registry NEW --actor A --hitl-ledger L --predecessor OLD`. The founder then appends the successor's `generation` record to the ledger, using the printed `generation_id` and `genesis_sha256`, and re-registers artifacts from scratch. The predecessor's entries, cleanup eligibility, approvals, and consumed decisions do not transfer. Its inspection is untrusted input for the founder's new class choices. The registry never deletes or repairs damaged logs. GAP is recomputed from files: reverting its evidence could make the old generation read as OK until the founder closes it by naming the successor in the ledger.

An authoritative `proposable(id_)` result reflects the registry at load time; reopen immediately before acting. A copied registry directory or rollback past the newest anchor can re-enable decisions consumed after that point, and two copies of one generation can each use a decision until an anchor after divergence. Registering directly in a recoverable class is not HITL-gated. A successor starts with no inherited protections. The on-disk view is a non-authoritative rotation snapshot and carries no integrity verdict. Checkpoints are derived and rebuild from verified logs at rotation or when missing or corrupt; their loss or corruption alone is a note. The public size measurement method is `lstat-root`.

## The stop rule

This pack exists to **start real project work**, not to be the project. If pack
construction is still ongoing with no real project started after its
pre-committed budget, that is a mandatory human escalation recommending ship
as-is. A pack deficiency found mid-project is recorded as a candidate and
worked around with judgement; the project is never stopped to perfect the pack.
