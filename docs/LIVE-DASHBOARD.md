# The live Dashboard — operator and telemetry-contract guide

`tools/live_dashboard.py` (transport + snapshot adapter) and
`tools/dashboard.html` (the black Mission Control page) are a **read-only
projection of durable artifacts**. The adapter re-derives one cheap question
every second — *where is each registered project's coordinator, and how old is
that reading* — and serves the answer on loopback. It writes no project state
anywhere, starts no engineering worker, dispatches nothing and polls no
provider — the only things it starts are its own observation thread and its
loopback HTTP server when serving — and it cannot make the coordinator do
anything. There is no release qualification, publication, migration or
running-agent control in this UI; unknown counts, progress and ETA stay
unknown rather than being invented.

Everything below is grounded in the two files above plus their owning readers
(`continuation.py`, `capacity_record.py`, `resource_observation.py`) and the
focused tests (`tools/tests/test_live_dashboard.py`,
`test_dashboard_contract.py`, `test_dashboard_ui.py`).

## Run it

From the repository root, no installation, stdlib Python only:

```bash
python3 tools/live_dashboard.py --registry REGISTRY [--port 8787]
                                 [--interval 1] [--stale-after 3600]
                                 [--derive-floor 5] [--html PATH]
python3 tools/live_dashboard.py --once --registry REGISTRY   # offline check
```

* `--port` (default **8787**) — the server binds **127.0.0.1 only**; there is
  no flag that points it anywhere else. Page: `http://127.0.0.1:8787/`.
* `--interval` (default 1 s, 0 < seconds ≤ 60) — source observation cadence;
  `0` is refused, because an observation loop with no pause is not a cadence.
* `--stale-after` (default 3600 s) — age at which a project's *record reading*
  is `STALE`.
* `--derive-floor` (default 5 s) — longest time between full re-derivations of
  one project, so a `process` wait is re-asked at a bounded cadence.
* `--html` — serve a different bundled page (default: sibling `dashboard.html`,
  ≤ 2 MB or 503).
* `--once` — print one snapshot as JSON and exit: **no server, no socket, no
  page**. This is the offline way to verify the data contract.
* Exit status: `0` success, `2` a named refusal (reported, not a traceback).
  Stop the server with INT/TERM (Ctrl-C).

Existing optional Node oracles for the page (Node builtin modules only, no
browser, no socket): `node tools/tests/dashboard_ui_oracles.js` — or through
pytest, which drives the installed Node runtime:

```bash
python3 -m pytest tools/tests/test_dashboard_ui.py -q          # runs the oracles
python3 -m pytest tools/tests/test_live_dashboard.py -q        # adapter contract
```

## The registry

A JSON file, `{"projects": [...]}` — the same shape `console.registry` reads.
Each entry is an object `{id, name, tier, root}` or a bare path string:

| field | meaning | fallback |
|---|---|---|
| `root` | project root directory (required) | none — entry skipped with a warning |
| `id` | stable short name, `^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$` | `p<position>` |
| `name` | display label | the root's directory name |
| `tier` | one of `active`, `legacy`, `reconciliation`, `unknown` | `unknown` |

Bounds: 64 projects, 256 KiB. An unreadable/non-JSON/shapeless registry is a
**refusal** (a dashboard that silently showed nothing would be asserting "no
projects"); a registry naming a *missing directory* is not a refusal — that
entry is shown as `UNKNOWN`. **A tier is a registry classification, never an
observation of activity**; the page labels it exactly that way.

## Where each reading comes from (one project row)

* **State** — `continuation.derive`'s answer, computed from the project's
  `CONTINUATION.json` and its artifacts on every derivation. There is no stored
  `state` field to trust. A malformed record is a reading (`UNKNOWN` + the
  refusal sentence), never a crash; records are read through
  `continuation.load` with a 1 MiB bound, and a FIFO or oversized record is
  refused without blocking.
* **Next action** — the record's first outstanding `actionable` item not
  covered by a blocker; an unscoped blocker (`blocks: []`) covers everything
  (`projection`'s rule, mirrored). Absence is absence, never permission.
* **Work counts** (`work.active/queued/blocked/completed`) — waits and
  authorised items, **not GLM agents**. A wait whose liveness cannot be
  established makes `active` `null` with a warning: *unknown is not zero*.
* **Freshness/age** — computed at read time against the caller's clock, never
  stored. A stale source is a quality attribute shown beside the state; it
  never becomes a paused/terminal state. A future timestamp reads `UNKNOWN`.
* **Events** — only what the record itself can date (`reading written`,
  `wait declared`, plus the derived `deadline passed`), newest first, ≤ 20.
* **Blockers** — as declared, ≤ 32 shown; **verification rows** — every other
  `evidence` key, rendered as bounded name/value text.

## The three optional evidence contracts

All live in `CONTINUATION.json`'s free-form `evidence` object. Each is
validated; every unestablished figure is `null` **with a warning naming why** —
never a guess, never zero.

### `evidence.overview` (or `evidence.overview_artifact`)

`overview` inline, or a **relative** path inside the project root (absolute or
`..` escapes are refused unread; ≤ 64 KiB, JSON object). The named artifact is
not opened by re-resolving its string: every component is opened no-follow,
relative to a descriptor anchored at the root — and the root's own final
component carries that same no-follow — so a symbolic link anywhere in the
name (leaf, intermediate, inside the root, dangling) or a root retargeted to
a link between the record load and the open is a refusal, never a read of
what it points at. The root's *ancestors* are trusted paths this boundary
does not police, and hard-link provenance is not tracked either: this is a
project boundary, not a host-wide operating-system sandbox.

```json
{"label": "…", "completed": 1, "required": 4,
 "started_at": "2026-10-20T12:00:00+00:00",
 "eta_at": "2026-10-20T18:00:00+00:00", "eta_basis": "who computed this and how",
 "stages": [{"id": "s1", "title": "…", "status": "done", "dependency": "s0"}]}
```

* **Progress** needs nonnegative integers with `0 < required`,
  `completed ≤ required`, and a nonempty `label`. No percentage or ETA is ever
  scraped out of prose.
* **ETA** needs a **timezone-bearing** `eta_at` *and* a documented `eta_basis`;
  a forecast nobody can check is not a reading. Without both: `null`, honest.
* **Elapsed** needs a timezone-bearing `started_at` in the past. Unlike record
  fields, zoneless (naive) timestamps are *refused* here, not assumed UTC.
* **Stages** become task rows when each carries `id`, `title` and `status`.

### `evidence.workers`

The coordinator's own declared job evidence — the adapter's **only** worker
source: no process is probed, no account polled, no service asked.

```json
[{"id": "w-1", "label": "…", "state": "running",
  "started_at": "…+00:00", "updated_at": "…+00:00", "finished_at": null,
  "model_requested": "…", "model_observed": "…",
  "provider_requested": "…", "provider_observed": "…"}]
```

`state` ∈ `running|queued|blocked|completed|paused|waiting|unknown`. No
`workers` field → `UNAVAILABLE` (not zero); an explicit `[]` → a known zero;
unreadable/duplicate/overflowing rows (bound 16) → `PARTIAL` with state totals
`null`. Each row ages from **its own** `updated_at`, never the record's rewrite
time; a requested model/provider is never promoted to an observed one. No
progress or ETA is derived from workers.

### `evidence.resource_observations`

The coordinator's publication of the exact native records its qualified
observer derived — `ResourceObservation.as_record()` payloads — read back
**only** through `resource_observation.from_record` (a record with an unknown
key at either level is a refusal, dropped with a warning; a repeated billing
pool keeps the first; bounds: 16 records, 8 windows each, 32 rows). Each
readable observation contributes **one row per window** with its own name,
availability, reset moment and native counters; the pool-intent fields a stored
`capacity.Pool` declares (`kind`, `window`, `unit`) stay `null` — an
observation licenses inventing no pool around its windows. A window the source
does not expose is `UNAVAILABLE` on its own row, never absent and never zero.

## Capacity: authority, refusal, and the one fallback

`CAPACITY.json` (via `capacity_record.read_pools`, 1 MiB bound) is
**authoritative whenever it is present — including when it is refused**. A
malformed, oversized, quarantined, FIFO, dangling-symlink or
unreadable-metadata capacity path yields its refusal warning and **zero rows**;
the record's published native observations are never used to fill the gap,
because a fallback that hid an owning loader's refusal would be a second
authority.

The fallback to `evidence.resource_observations` happens **only on positively
established absence**: one no-follow `lstat` returning `FileNotFoundError`.
`Path.exists`-style "no" is not used, because it collapses `EACCES`/`EIO` into
absence — and any metadata failure other than `ENOENT` is this project's own
named refusal with no rows at all. Fallback rows re-age at read time from each
reading's **own** `observed_at` and horizon — the source's timestamps travel
with the reading; nothing is retimestamped. No synthetic pool allocation,
`active_workers` figure or client-side cost estimate exists anywhere in this
projection.

## Freshness is not connection

The page's connection pill (Live / Reconnecting / Connection lost) is
**transport**. Per-source freshness is its own reading, shown per project
(`FRESH`/`STALE`/`UNKNOWN` against `--stale-after`) and per resource row
(judged by that reading's own source horizon: status line 30 min, provider
quota 15 min, human reading 2 h). A page can be live while a source is stale,
and a fresh source can sit behind a reconnecting stream. If the registry itself
becomes unreadable under a running server, the loop **publishes a degraded
snapshot** naming the failure: last known projects, labelled, aged on the
observation clock, states unchanged — never a frozen healthy-looking page.

## HTTP/SSE surface (read-only)

* Exactly three `GET` routes, byte-exact, no decoding first: `/` (the bundled
  page), `/api/snapshot` (JSON), `/events` (SSE). Everything else is 404; every
  other verb is 405; no path a request names is ever read or served.
* **Host validation**: the `Host` header must be `127.0.0.1:PORT`,
  `localhost:PORT` or `[::1]:PORT` — a DNS-rebinding probe arrives with someone
  else's name and is refused 400. No CORS header is sent anywhere.
* **SSE**: one shared observer behind every client. The stream sends the
  current snapshot immediately (`event: snapshot`, `id:` the content revision),
  then a new frame on every *meaningful* revision change; idle heartbeat is a
  comment (`: keep-alive`) at most every 15 s, so it can never be read as
  state. At most 8 concurrent stream connections (503 beyond). **Reconnect
  behaviour**: a reconnecting client asks for the frame and is caught up in one
  message — there is no incremental history to replay; the snapshot *is* the
  state. The page fetches `/api/snapshot` first, opens `EventSource('/events')`,
  retries with 1 s → 15 s backoff, and on a malformed/oversized payload keeps
  the last valid snapshot and raises a data-quality banner.
* **Revision** — 16 hex chars of SHA-256 over the snapshot with the
  clock-only fields (`observed_at`, ages, elapsed) and the revision itself
  stripped: stable when only observation time moves, new when content does
  (state, freshness verdict, a count, a warning, a sentinel appearing, a
  deadline passing). Recomputing it over a parsed snapshot reproduces it.
* **Observation budget** — one observer thread, one cache for every client.
  Re-derivation happens only on a source-signature change (record, capacity
  file, up to 32 tracked wait paths), a declared deadline crossing, or the
  derive floor. Nothing recursive, no git, no history walk, no `ps` storm.

## The page: controls, verification view, safe rendering

* **Black Mission Control, one self-contained file** — system fonts, no
  external font/library/tracker/network asset; CSP `default-src 'none'`, no
  framing. First viewport: mission state (counts of displayed rows, never an
  engineering verdict), next decision, observed-reading tiles, Data Health.
* **Search & filter** — text search over name/id/capability, plus State, Tier
  and Telemetry (freshness) filters, and Clear. These only hide cards.
* **Project Verification** — each card carries one native `<details>`
  disclosure (keyboard-operable summary): project state and reason, next
  authorised action, tasks & dependencies, declared workers, test & review
  evidence, timestamped events, capacity windows, and the project's own data
  health. Its open state and focus survive snapshot updates by node reuse.
  The controls that exist act only on local view state: the search/filter
  controls above, "Clear filters", "Retry connection", and the one content
  control — "View project verification" in the Next decision panel, which
  opens and focuses that project's disclosure. Nothing navigates away, edits a
  record, approves, pauses or dispatches anything.
* **Data Health** — noncritical source warnings grouped in an expandable
  `<details>` with one aggregate of what is not established; warnings that name
  an owner *refusal* or a whole-project observation failure stay explicit
  critical banners.
* **Secure text rendering** — every untrusted value is rendered through
  `textContent`/text nodes, never markup; the snapshot is validated client-side
  (schema, project shape, prototype-safe id handling, duplicate-id refusal,
  8 MiB cap) and every string clamped. Age/elapsed labels tick locally from the
  received basis and are labelled as creating no state, progress or ETA.
* **Exact counts, and the range that bounds them** — the page accepts a count
  only as an exact nonnegative integer up to 9007199254740991 (`2^53 - 1`, the
  limit of an exactly representable JavaScript number). A count — or a total
  summed across rows — beyond that range renders **unavailable** with a Data
  Health note: never clipped to zero, never rounded into an exact-looking
  figure, never turned into a percentage. The bound governs the page's
  rendering only; the adapter's own counts stay the backend's native
  arbitrary-precision integers, and genuine fractional quota quantities are
  not counts — they keep rendering on their resource rows.

## Credentials: none needed here

The Dashboard itself needs **no credential** and fetches **no provider
quota**: it reads local files only. Native resource facts reach a project's
`evidence.resource_observations` (or its `CAPACITY.json`) because an approved
external observer/coordinator **copied them in, keeping the source's own
timestamps** — the observer holds whatever authorisation its provider requires;
this pack's part begins when the document exists. In the wider pack a private
credential appears only ever as a *reference name* — an environment-variable
name such as `PROVIDER_KEY_FILE` in a provider manifest's
`credential.env_file_ref` — and neither the path it names nor any value is read
by anything in the Dashboard.

## A disposable synthetic example (offline, `--once` only)

The example below is **explicitly synthetic and isolated**: it builds a
throwaway world inside pytest's per-run temp directory using the pack's own
`continuation.ContinuationRecord`/`continuation.save` and one native
`ResourceObservation` record (`from_provider_quota(...).as_record()`), then
runs the real `--once` CLI from the repository root and asserts what comes
back. It never touches a real project, provider, credential or server, and
creates no production progress, ETA or history — the counts are invented for
the demonstration. Its own writes (record, registry) are confined to
`tmp_path`; the one file it causes to exist outside that world is the test
file you yourself save, which belongs outside the pack. Run it with bytecode
and cache writing switched off — a plain `python3 -m pytest` imports the
pack's `tools` modules and would leave `tools/__pycache__/*.pyc` plus a
`.pytest_cache` directory in the checkout, and the demo's `--once` subprocess
inherits the same setting, so the one variable covers both processes:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m pytest path/to/test_live_dashboard_demo.py \
    -q -p no:cacheprovider     # -s also prints the --once JSON
```

That invocation suppresses CPython's and pytest's *own* automatic caches only;
it is not a claim about what some unrelated pytest plugin you have installed
might write.

The whole program — nothing is left for the reader to supply:

```python
"""A disposable, explicitly synthetic demo of the Dashboard's data contract.

Everything here is invented for the demonstration and built inside pytest's
per-run tmp_path: no real project, active record, provider, credential or
server is touched. The program's own writes (record, registry) stay inside
tmp_path; the one file it causes to exist outside that world is this test
file, which you yourself save. Run it from the repository root with bytecode
and cache writing off, so neither this process nor its --once subprocess
leaves tools/__pycache__ or .pytest_cache in the checkout:

    PYTHONDONTWRITEBYTECODE=1 python3 -m pytest \
        path/to/test_live_dashboard_demo.py -q -p no:cacheprovider   # -s shows the JSON
"""
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path


def test_synthetic_demo(tmp_path):
    repo = Path.cwd()                      # this file is run from the repository root
    assert (repo / "tools" / "live_dashboard.py").is_file(), (
        "run me from the repository root of the checkout under test")
    sys.path.insert(0, str(repo / "tools"))
    import continuation, live_dashboard, resource_observation

    now = datetime.now(timezone.utc)
    root = tmp_path / "synthetic-a"; root.mkdir(parents=True)
    quota = resource_observation.from_provider_quota(json.dumps({
        "schema": resource_observation.QUOTA_SCHEMA,
        "provider_id": "synthetic-provider", "billing_pool_id": "synthetic-pool",
        "observed_at": now.timestamp(),
        "windows": [
            {"name": "rolling_5h", "availability": "AVAILABLE", "native_remaining": 18000,
             "native_limit": 28000, "native_unit": "credits", "resets_at": now.timestamp() + 3*3600},
            {"name": "weekend_box", "availability": "UNAVAILABLE"}],
        "notes": []})).as_record()

    continuation.save(continuation.ContinuationRecord(
        capability="synthetic dashboard demo — not a real project",
        updated_at=now.isoformat(timespec="seconds"),
        actionable=("consume the synthetic survey",),
        waits=(continuation.Wait(job_id="demo-survey", kind=continuation.WaitKind.PATH_EXISTS,
                                 path=str(root / "demo-survey.sentinel"),
                                 expects="a synthetic verdict", not_beyond_seconds=3600.0,
                                 declared_at=now.isoformat(timespec="seconds")),),
        evidence={"overview": {"label": "synthetic checklist items", "completed": 1, "required": 4,
                               "started_at": (now - timedelta(hours=1)).isoformat(timespec="seconds")},
                  "workers": [{"id": "w-demo-1", "state": "running",
                               "updated_at": now.isoformat(timespec="seconds"),
                               "model_requested": "synthetic-echo"}],
                  "resource_observations": [quota]}), root / "CONTINUATION.json")
    registry = tmp_path / "registry.json"
    registry.write_text(json.dumps({"projects": [
        {"id": "synth-a", "name": "Synthetic A (demo)", "tier": "active", "root": str(root)}]}),
        encoding="utf-8")

    done = subprocess.run(          # the real CLI, offline: no server, no socket, no page
        [sys.executable, "tools/live_dashboard.py", "--once", "--registry", str(registry)],
        capture_output=True, text=True, cwd=str(repo), timeout=120)
    assert done.returncode == 0, done.stderr
    print(done.stdout)              # with -s: the exact --once JSON this demo produced
    snapshot = json.loads(done.stdout)
    assert snapshot["schema"] == "rp-live-dashboard-1"
    assert snapshot["revision"] == live_dashboard.revision_of(snapshot)
    (project,) = snapshot["projects"]
    assert project["id"] == "synth-a" and project["state"] == "WAITING_ON_IDENTIFIED_JOB"
    assert project["freshness"] == "FRESH"
    assert project["work"] == {"active": 1, "queued": 1, "blocked": 0, "completed": 0}
    assert project["progress"] == {"completed": 1, "required": 4,
                                   "label": "synthetic checklist items"}
    assert project["workers"]["counts"]["running"] == 1
    rows = {row["window_name"]: row for row in project["resources"]}
    assert rows["rolling_5h"]["pool_id"] == "synthetic-pool"
    assert rows["rolling_5h"]["kind"] is None      # an observation invents no pool
    assert rows["rolling_5h"]["native_remaining"] == 18000.0
    assert rows["rolling_5h"]["remaining_percentage"] == 64.29   # 18000/28000, derived
    assert rows["weekend_box"]["freshness"] == "UNAVAILABLE"
    assert rows["weekend_box"]["native_remaining"] is None
```

Then, exactly as an operator would:

```bash
python3 tools/live_dashboard.py --once --registry <tmp>/registry.json   # offline: JSON to stdout
python3 tools/live_dashboard.py --registry <tmp>/registry.json          # serve http://127.0.0.1:8787/
```

Observed `--once` output from a validated run of the program above (abridged
to the readings this guide discusses — run it with `-s` for the full JSON;
clock moments and the revision differ on every run, because source timestamps
are content. The unexposed `weekend_box` window is its own `UNAVAILABLE` row,
and the percentages are the reader's own derivation from the source's
natives):

```json
{"schema": "rp-live-dashboard-1", "observed_at": "2026-10-20T16:14:21+00:00",
 "revision": "9213c614721c1204", "warnings": [],
 "projects": [{
   "id": "synth-a", "name": "Synthetic A (demo)", "tier": "active",
   "state": "WAITING_ON_IDENTIFIED_JOB",
   "state_reason": "1 job(s) still running, each with an observable completion condition",
   "next_action": "consume the synthetic survey", "freshness": "FRESH", "age_seconds": 0,
   "progress": {"completed": 1, "required": 4, "label": "synthetic checklist items"},
   "eta": null, "elapsed_seconds": 3600,
   "work": {"active": 1, "queued": 1, "blocked": 0, "completed": 0},
   "workers": {"availability": "AVAILABLE", "counts": {"running": 1, "queued": 0, "blocked": 0,
     "completed": 0, "paused": 0, "waiting": 0, "unknown": 0}},
   "resources": [
     {"pool_id": "synthetic-pool", "kind": null, "window": null, "unit": null,
      "window_name": "rolling_5h", "remaining": 64.29, "freshness": "FRESH",
      "observed_at": "2026-10-20T16:14:21Z", "resets_at": "2026-10-20T19:14:21Z",
      "native_remaining": 18000.0, "native_limit": 28000.0, "native_unit": "credits",
      "remaining_percentage": 64.29, "availability": "AVAILABLE"},
     {"window_name": "weekend_box", "remaining": null, "freshness": "UNAVAILABLE",
      "availability": "UNAVAILABLE", "resets_at": null, "native_remaining": null}],
   "warnings": []}]}
```

A second synthetic project in the same registry — with a `CAPACITY.json`
containing malformed JSON *and* published `resource_observations` — comes back
with `resources: []` and a warning naming the capacity refusal: the refusal
stays visible and the observations are **not** substituted. Delete that file
(positive absence) and the observation rows appear.

## Troubleshooting source-contract incompatibility

The snapshot is designed to *name* what it could not establish. Read the
project's `warnings` (or the page's Data Health) — every refusal quotes its
cause.

| Symptom | What the source contract is saying | Fix on the source side |
|---|---|---|
| State `UNKNOWN`, "the continuation record cannot be read / is not readable JSON / is larger than this reader will hold" | `CONTINUATION.json` unreadable, not JSON, non-regular (FIFO) or past 1 MiB | repair or shrink the record; a malformed record is a reading, never a crash |
| "no continuation record" | no `CONTINUATION.json` in the registered root | write one with `continuation.save`, or fix the registry `root` |
| `progress` null + "does not state completed and required…" / "required as zero" / "not a position a denominator can hold" / "states no label" | `evidence.overview` counts fail the progress contract | supply nonnegative ints with `0 < required`, `completed ≤ required`, and a label |
| `eta` null + "not a timezone-bearing timestamp" or "no documented basis" | `eta_at` zoneless/unparseable, or `eta_basis` empty | give `eta_at` an offset (`…Z`/`+00:00`) and a checkable basis |
| `elapsed_seconds` null + "not a timezone-bearing timestamp"/"in the future" | `started_at` zoneless or ahead of the clock | timezone-bearing, in the past |
| "the named overview artifact … not read / not a path / must name a path inside the project" | `evidence.overview_artifact` absolute, escaping (`..`), oversized (> 64 KiB), not JSON, not an object, or a symbolic link anywhere in the name — including the project root itself retargeted to one | keep it relative, inside the root, small, a JSON object, and not a link |
| Workers `UNAVAILABLE` with no warning noise | the project declares no `workers` field | that is honest absence, not an error; declare rows if you have job evidence |
| Workers `PARTIAL`, "could not be read / repeats the id / only the first 16 are shown" | rows without printable unique `id`s, duplicates, or past the bound | one printable unique `id` per row; state totals stay unknown otherwise |
| `resources: []` + "the capacity record could not be read…" | `CAPACITY.json` is present and refused — the refusal is authoritative and the native observations are deliberately not substituted | repair or remove the file; removal (positive absence) lets `evidence.resource_observations` supply the rows |
| `resources: []` + "CAPACITY.json's metadata could not be read (… errno) — not absence" | `lstat` failed with e.g. `EACCES`/`EIO`; that is uncertainty, not a missing file | fix the directory's readability; nothing will guess the file away |
| "native observation record N could not be read back through its own reader" | a published record is not an exact `as_record()` shape (unknown key at either level, missing `source`/`observed_at`, duplicate window name) | publish records produced by `ResourceObservation.as_record()` unedited |
| "repeat a billing pool an earlier reading already carries" | two records claim one pool; the first wins | publish one record per billing pool |
| Tier shows `unknown`, id shows `p3` | registry `tier` outside the vocabulary, or `id` not a short stable name | use a listed tier / matching id in the registry |
| Startup refusal, exit 2, "the registry cannot be read / is not readable JSON / declares a projects list" | the registry itself is unreadable or shapeless | fix the registry file; a running server degrades to labelled last-known readings instead |
| Page 503 "dashboard.html is not present" | the UI is delivered independently of the server | pass `--html`, or ship `tools/dashboard.html` beside the tool |
| Browser 400 "this server answers loopback requests only" | `Host` header is not `127.0.0.1`/`localhost`/`[::1]` on the configured port | open the loopback URL exactly; no proxy name will work |
| Page "Data unavailable / ignored a malformed snapshot" | the payload failed `rp-live-dashboard-1` validation | re-run `--once` against the same registry and read the warnings |

For the state vocabulary itself (`ACTIONABLE_WORK_READY`,
`WAITING_ON_IDENTIFIED_JOB`, `COMPLETED_NOT_CONSUMED`, `BLOCKED_ON_HUMAN`,
`BLOCKED_ON_CAPACITY`, `RECOVERY_REQUIRED`, `TERMINAL`, `SILENT_IDLE`) the
authority is `continuation.derive`; `python3 tools/continuation.py
<project>/CONTINUATION.json` renders one project's derivation with exit status
following the state.
