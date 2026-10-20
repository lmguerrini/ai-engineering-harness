# Enabling the resource observation

Moved out of `policy/execution-boundaries.md` in RP2.3. The judgement stayed there; this is
the procedure, and a procedure is pulled on demand rather than held every session
(`policy/BUDGETS.md`). Left exactly as written.

## Enabling the resource observation — explicit, and reversible

`tools/resource_observation.py` reads a Claude Code status-line payload on
stdin and emits a routing observation. It reads nothing else: no credential, no
account, no API. Nothing installs it, because a tool that edits a user's global
configuration to obtain telemetry is doing the thing this pack refuses to do.

To enable, the operator adds a `statusLine` command to their own settings:

    "statusLine": {
      "type": "command",
      "command": "python3 <pack_root>/tools/resource_observation.py --status-line"
    }

To disable, remove that key. There is no other state.

To keep a reading as project-local routing evidence, at a capability boundary:

    … | python3 <pack_root>/tools/resource_observation.py --append <project>/ROUTING_OBSERVATIONS.jsonl

Append-only, and deduplicated against the last line. Not on the status line
itself: that command runs on every render, so an unconditional append records
how often the terminal repainted rather than how much quota moved — and a file
that large stops being read, which is the same as not having one.

`rate_limits` is documented as present only for subscribers and only after a
first API response, so **absent is the ordinary case** and is reported
`UNKNOWN` — never as `0% used`, which reads as room to spend. A reading is
evidence about the moment it was taken: it carries its own age, reports itself
stale, and never licenses a claim about what the next dispatch will cost.

Readings arrive event-driven or by an explicitly authorised observer — never
by a Core daemon. The status line is an event surface: it repaints when the
client renders, so a reading is kept at capability boundaries (`--append`
above), not on a timer. A provider's numbers also move on that provider's own
reset, which has been observed with no dispatch from this pack: a dispatch is
not the only thing that moves a number, so there are moments a refresh is
worth taking. They are not polling for its own sake: a qualified read-only
observer, explicitly approved for that account, can usefully re-read before
a dispatch that is about to spend, and again after a verified reset or an
independent change to the account, within the provider's own limits and a
bounded cadence. An account observer is a separate authorisation: whoever holds the
credential may run a qualified read-only observer, on the provider's own
limits and reset-aware cadence, and refresh the local-state Dashboard — Core
obtains no credential, installs no global hook or background poller, and
invokes no model to refresh a quota. The reading governs: its own provider
timestamps, its independent windows, and UNAVAILABLE/STALE staying
conservative. `policy/execution-boundaries.md` holds the judgement —
undocumented provider internals are never scraped, and a harness authorises
nothing — so no fixed provider interval and no vendor-specific rule is stated
here.

## A provider's own window, and a person's reading — the same shape (2.6.0)

The status line is one source. Two more read into the same observation, and every observation now answers
whether it is still current:

*   **A provider quota document** — the generic shape `runtime-pack-quota-1` an adapter's observer prints
    (provider id, billing pool id, the document's own `observed_at`, and every window the source exposes with
    its native remaining/limit/unit and reset): `python3 tools/resource_observation.py --provider-quota quota.json
    [--append observations.jsonl]`. Percentages are derived only when both natives are present; a window the
    document does not carry is `UNAVAILABLE`; a document that cannot be read is a refusal (exit 2), never a
    reading full of UNKNOWN windows.
*   **A human reading** — `python3 tools/resource_observation.py --human-reading --provider-id P --pool-id Q
    --window weekly=50 --observed-at 2000-01-01T00:00:00Z`: advisory, timestamped, and it says so.

**Freshness is computed when the reading is asked, never stored.** Each source carries a horizon (status line
30 min, provider quota 15 min, human reading 2 h): inside it the reading is `FRESH`, past it `STALE`; a reading
without a moment, with an unknown horizon, or dated in the future is `UNKNOWN`; one whose windows are all
unexposed is `UNAVAILABLE`. A stale figure is shown with its age and is never presented as current.

**One writer of `CAPACITY.json`.** `python3 tools/capacity_record.py write CAPACITY.json --written-by '<who>'
--pool-from quota.json --pool-id <billing pool> --kind independent --window rolling --window-name rolling_5h
--billing-mode subscription [--reserve …] [--keep-existing]` turns a reading into the pool the capacity gate and
the projection read; `capacity_record.py check CAPACITY.json` reports each pool's freshness and quarantines,
per element, any entry it cannot read — the count blocks closure, the rest still derives (D36). Both identifiers
of one subscription draw on one pool: record one pool, never two.

## The operator's side of the contract (2.6.0)

The pack reads documents; the operator holds the credentials. Nothing in this
procedure obtains a key, logs into an account, or calls a provider endpoint:
`resource_observation.py` reads stdin or a file, `capacity_record.py` reads the
observation it is pointed at, and a credential appears only ever as a
**reference** — a provider manifest's `credential.env_file_ref` names the
environment variable that holds a file path, is validated as an identifier, and
its value is never read by anything in this pack.
`provider_manifest.py --environment-from-current-process` inspects this
process's environment variable NAMES only (presence, never a value), and a
caller that supplies no environment gets `UNKNOWN`, never a clean bill.
Whoever runs an adapter's observer turns a credential into a
`runtime-pack-quota-1` document by whatever means that provider documents; this
pack's part begins when the document exists.

**Timestamps and horizons are the source's, not the reader's.** `observed_at`
is the document's own moment — never the clock — and the freshness horizon
travels with the reading (status line 30 min, provider quota 15 min, human
reading 2 h; `--horizon SECONDS` may override the last two, and a non-positive
one is refused). Freshness is computed when a reading is asked for and never
stored: FRESH inside the horizon, STALE past it, UNKNOWN for a reading without
a moment, without a horizon, or dated in the future, UNAVAILABLE when no window
is exposed. **Absent, UNKNOWN and STALE are not zero and not permission**: an
unexposed window is never an empty one, and routing consumes a window as
available only when FRESH — STALE and UNKNOWN stay conservative.

### Exit codes, exactly

*   `resource_observation.py`: `0` a normalised reading with no notes; `1` a
    reading that carries notes; `2` `REFUSED`. The exit status is about the
    normalised output, not the validity of the source payload, and the two
    kinds of source are not equally strict. The legacy status-line reader is
    tolerant: bytes it cannot parse become a normalised observation, with the
    reason in a note — exit `1`, not a refusal. Not every field goes `UNKNOWN`
    in it: `source`, `provenance` and `observed_at` stay known, each documented
    window is recorded `UNAVAILABLE` — not exposed by this payload — with its
    figures `UNKNOWN`, and model, client version, backend family and context
    read `UNKNOWN`. A bool or other non-number percentage inside a parseable
    payload becomes a per-field `UNKNOWN` with no note at all (exit `0`): the
    window was exposed, the figure was not. The strict sources
    (`--provider-quota`, `--human-reading`) refuse instead: a document that
    cannot be read or is not UTF-8, names another schema, carries an unknown
    key, a bool or a non-finite number, an unprintable or repeated window
    name, or is nested or oversized past the reader's stated bounds — all exit
    `2`, as do an invalid `--horizon`/`--window` value and an append target
    that cannot be written. Notes on a legitimate reading: a derivation note
    ("percentages derived from the document's own native remaining and
    limit"), a stated figure kept in a note because the document's own natives
    disagreed with it, or the advisory note every human reading carries for
    life. `--status-line` prints one terse line and exits `0` in the ordinary
    case — including on bytes that could not be parsed — but it is not always
    `0`: an argument the parser refuses, a strict source that cannot be read,
    or a failing append still exits `2`. Exit `0`/`1` says what the reading
    carries, never that quota is available, that permission exists, or that
    spending is wise.
*   `capacity_record.py check`: `0` the schema is right and nothing is
    quarantined; `1` a wrong schema or quarantined entries; `2` `REFUSED`.
    **Staleness never touches the exit status** — a record whose every pool is
    STALE still checks `0`, each verdict printed per pool, so an exit status
    reports readability, never authorisation to spend.
*   `capacity_record.py write`: `0` wrote (or printed, under `--dry-run`);
    `2` `REFUSED`, with an existing file left untouched.

### The unexposed-window rule is shared, and the identities are refused

The divergence this section used to state is closed in the current code,
verified by running the tools. Both readers mark a window the source did not
expose `UNAVAILABLE` — never absent, never zero — so a status-line payload with
no `rate_limits` at all renders `five_hour: UNAVAILABLE (not exposed by the
source)` beside `quota: UNKNOWN` with the reason "the client reported no rate
limits" (the documented ordinary case), and its freshness reads `UNAVAILABLE`
rather than aging on time alone. Both also refuse a window whose name cannot
be read and two windows of one name, at the boundary that owns the field.
`capacity.Pool` refuses a `unit` that is not text, so the record reader is
never asked to quarantine what a constructor accepted. Treat a no-limits
status-line reading as unknown quota, never as an exposed-but-empty window;
that is now what the code says too, not merely advice against it.

### What the writer does, and does not, decide

`write` records ONE pool per invocation — one pool per billing subscription,
with the whole observation (every window the source exposed) travelling onto
the pool, so freshness is judged by that source's own horizon — and a record
cannot carry one pool id twice. `--keep-existing` re-reads the record once and
refuses, without touching the file, if any existing entry is quarantined; it
keeps every other pool as read and replaces the entry with the same pool id — a
refresh, never a duplicate. The reserve already on the record is carried across
as it was read when `--reserve` is omitted under `--keep-existing` — an omitted
flag is silence, not a decision to clear it — while an explicit `--reserve`
states a new one and the public `write(..., reserve=None)` keeps its clearing
contract: saying `None` is a decision, omitting a flag is not. A reserve this
reader cannot read is a refusal, never a silent null; without
`--keep-existing`, an omitted `--reserve` leaves the record with no reserve.
This is the behaviour of the `capacity_record.py` in this pack, verified as
present.

### Where the seams actually are

Providers are project-declared data: a `providers:` block in `PROJECT.yaml`
(id, a locator relative to the contract, the manifest's sha256 digest,
required, note — digest-pinned like an adapter), each manifest validated by
`provider_manifest.py MANIFEST [--authorised-pool ID …]
[--environment-from-current-process] [--json]` (exit `0` ROUTABLE, `1`
otherwise). The cost policy is a `cost_policy:` block in the same contract
(authorised pools plus a disposition for every billing mode), enforced by
`capacity.gate` before any arithmetic when a caller supplies it; the
`capacity.py` command takes no cost-policy flag and judges capacity only, as it
always has — its `--cost`/`--consumption-cost` are dispatch facts, not a
policy, and the API gate and the routing report below are different seams.
The same contract drives one more command: `routing.py --eligibility
--task-class CLASS --project PROJECT.yaml --observations LOG [--capacity
CAPACITY.json] …` renders the eligibility report in project mode: the
contract's digest-pinned `providers:` manifests are joined through
`provider_bindings`, each verified against its declared digest and
`provider_id`, and the contract's cost policy is applied to every row before
any favourable eligibility or capacity verdict. The observation log and the
capacity document stay explicit — `--project` supplies neither, and no project
observations file is read. `--project` is refused without `--eligibility`, and
`--manifest`/`--authorised-pool` are refused beside it, because an override
next to a pinned policy could widen or silently replace it. A contract that
declares no `cost_policy` fails closed in project mode — no pool authorised,
no billing mode allowed, never the legacy flag behaviour — and the report says
which of the two states produced the verdict. Every other eligibility option
and default stands, the report writes nothing, and it stays a read-only
hypothetical: registration alone routes nothing, and exit `0` means it
rendered.
